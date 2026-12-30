using System.Data.Common;
using System.Security.Cryptography;
using Dapper;
using MedProvenance.Application.Abstractions;
using MedProvenance.Diagnostics;
using MedProvenance.Domain;
using MedProvenance.Infrastructure.Options;
using MedProvenance.Protocol;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Options;
using Amazon.S3;
using Amazon.S3.Model;
using Npgsql;

namespace MedProvenance.Infrastructure;

public sealed class RuntimeConnections(IOptions<DatabaseOptions> config) : ISqlConnectionFactory
{
    public async ValueTask<DbConnection> OpenRuntimeConnectionAsync(CancellationToken ct = default)
    {
        if (string.IsNullOrWhiteSpace(config.Value.ConnectionString))
            throw new MedProvenanceException(ErrorCodes.DependencyUnavailable, 503, "数据库尚未配置。");

        var settings = new NpgsqlConnectionStringBuilder(config.Value.ConnectionString)
        {
            SearchPath = "mvm,pg_catalog",
            IncludeErrorDetail = false,
            PersistSecurityInfo = false
        };
        var connection = new NpgsqlConnection(settings.ConnectionString);
        try
        {
            await connection.OpenAsync(ct);
            // 每条租用连接都必须属于应用角色，且不得以建库所有者身份执行业务。
            var valid = await connection.ExecuteScalarAsync<bool>(new CommandDefinition("""
                SELECT pg_has_role(current_user, 'mvm_runtime', 'USAGE')
                   AND NOT (rolsuper OR rolcreaterole OR rolcreatedb OR rolbypassrls)
                   AND NOT has_schema_privilege(current_user, 'mvm', 'CREATE')
                   AND NOT has_table_privilege(current_user, 'mvm.datasets', 'TRUNCATE')
                   AND has_table_privilege(current_user, 'mvm.datasets', 'SELECT')
                FROM pg_roles WHERE rolname=current_user
                """, cancellationToken: ct));
            if (!valid)
                throw new MedProvenanceException(ErrorCodes.DependencyUnavailable, 503, "数据库运行角色不符合要求。");
            return connection;
        }
        catch
        {
            await connection.DisposeAsync();
            throw;
        }
    }
}

public sealed class ObjectStorage : IObjectStoragePort, IDisposable
{
    private readonly StorageOptions _options;
    private readonly Lazy<IAmazonS3> _client;
    public IAmazonS3 Client => _client.Value;
    public string Bucket => _options.DatasetsBucket;
    public string StagingBucket => _options.StagingBucket;

    public ObjectStorage(IOptions<StorageOptions> options)
    {
        _options = options.Value;
        _client = new Lazy<IAmazonS3>(() =>
        {
            if (string.IsNullOrEmpty(_options.AccessKey) || string.IsNullOrEmpty(_options.SecretKey)
                || _options.DatasetsBucket == _options.StagingBucket)
                throw new MedProvenanceException(ErrorCodes.DependencyUnavailable, 503, "存储配置不完整。");
            var endpoint = new Uri(_options.Endpoint);
            if (endpoint.Scheme != Uri.UriSchemeHttps && !(endpoint.IsLoopback && endpoint.Scheme == Uri.UriSchemeHttp))
                throw new MedProvenanceException(ErrorCodes.DependencyUnavailable, 503, "远程存储必须使用 HTTPS。");
            return new AmazonS3Client(_options.AccessKey, _options.SecretKey, new AmazonS3Config
            {
                ServiceURL = endpoint.GetLeftPart(UriPartial.Authority),
                AuthenticationRegion = "us-east-1",
                ForcePathStyle = true,
                MaxErrorRetry = 1
            });
        });
    }

    public async Task<bool> ProbeAsync(CancellationToken ct)
    {
        var version = await Client.GetBucketVersioningAsync(new GetBucketVersioningRequest { BucketName = Bucket }, ct);
        if (version.VersioningConfig?.Status != VersionStatus.Enabled) return false;
        await Client.HeadBucketAsync(new HeadBucketRequest { BucketName = StagingBucket }, ct);
        return true;
    }

    public Task<StoredBlob> PutAsync(Stream input, string sha256, string mediaType, CancellationToken ct) =>
        PlatformTrace.Track(Operation.ContentWrite, () => PutContentAsync(input, sha256, mediaType, ct));

    private async Task<StoredBlob> PutContentAsync(Stream input, string sha256, string mediaType, CancellationToken ct)
    {
        ProtocolValidation.Hash(sha256);
        var key = $"sha256/{sha256[..2]}/{sha256}";
        var length = input.Length;
        input.Position = 0;
        try
        {
            await Client.PutObjectAsync(new PutObjectRequest
            {
                BucketName = Bucket,
                Key = key,
                ContentType = mediaType,
                InputStream = input,
                IfNoneMatch = "*",
                AutoCloseStream = false,
                AutoResetStreamPosition = true
            }, ct);
        }
        catch (AmazonS3Exception ex) when (ex.StatusCode == System.Net.HttpStatusCode.PreconditionFailed)
        {
            // 已有内容也必须验证字节，不能将重复键视为数据可信的证明。
        }
        using var actual = await Client.GetObjectAsync(Bucket, key, ct);
        var digest = await SHA256.HashDataAsync(actual.ResponseStream, ct);
        if (actual.ContentLength != length || Convert.ToHexStringLower(digest) != sha256 ||
            string.IsNullOrWhiteSpace(actual.VersionId) || actual.VersionId == "null")
            throw new MedProvenanceException(ErrorCodes.DependencyUnavailable, 503, "内容读回或版本校验未通过。");
        return new(Bucket, key, actual.VersionId, sha256, length, actual.ETag);
    }

    public Task CopyAsync(StoredBlob blob, Stream output, CancellationToken ct) =>
        PlatformTrace.Track(Operation.ContentRead, () => CopyContentAsync(blob, output, ct));

    private async Task CopyContentAsync(StoredBlob blob, Stream output, CancellationToken ct)
    {
        if (blob.Bucket != Bucket || string.IsNullOrWhiteSpace(blob.VersionId))
            throw new InvalidDataException("存储定位不符合部署配置。");
        using var content = await Client.GetObjectAsync(new GetObjectRequest
        {
            BucketName = Bucket,
            Key = blob.ObjectKey,
            VersionId = blob.VersionId
        }, ct);
        await content.ResponseStream.CopyToAsync(output, 65536, ct);
    }

    public void Dispose()
    {
        if (_client.IsValueCreated) _client.Value.Dispose();
    }
}

public sealed class PlatformReadiness(ISqlConnectionFactory connections, ObjectStorage storage, OrthancProjection projection,
    ILogger<PlatformReadiness> logger)
{
    public async Task<bool> CheckAsync(CancellationToken cancellation)
    {
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
        deadline.CancelAfter(TimeSpan.FromSeconds(4));
        var component = "PostgreSQL";
        try
        {
            await using var db = await connections.OpenRuntimeConnectionAsync(deadline.Token);
            await db.ExecuteAsync(new CommandDefinition("""
                SELECT 1 FROM users LIMIT 0;
                SELECT 1 FROM datasets LIMIT 0;
                SELECT 1 FROM dataset_members LIMIT 0;
                SELECT 1 FROM dataset_refs LIMIT 0;
                SELECT 1 FROM audit_events LIMIT 0;
                SELECT 1 FROM idempotency_records LIMIT 0;
                """, cancellationToken: deadline.Token));
            component = "MinIO";
            if (!await storage.ProbeAsync(deadline.Token))
            {
                logger.LogWarning("MinIO 版本控制或暂存桶检查失败");
                return false;
            }
            component = "Orthanc";
            return !projection.Enabled || await projection.ReadyAsync(deadline.Token);
        }
        catch (Exception ex) when (!cancellation.IsCancellationRequested)
        {
            logger.LogWarning("{Component} 不可用，错误类型 {FailureType}，状态 {SqlState}",
                component, ex.GetType().Name, (ex as PostgresException)?.SqlState);
            return false;
        }
    }
}
