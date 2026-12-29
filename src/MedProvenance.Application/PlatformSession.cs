using System.Data.Common;
using System.Text.Json;
using System.Text.Json.Serialization;
using Dapper;
using MedProvenance.Application.Abstractions;
using MedProvenance.Diagnostics;
using MedProvenance.Domain;
using MedProvenance.Protocol;

namespace MedProvenance.Application;

public sealed record UserProfile(Guid Id, string DisplayName, string PlatformRole);
public sealed record WriteKey(string Method, string Route, string Key);
public sealed record Page<T>(IReadOnlyList<T> Items, string? NextCursor, bool HasMore);
public sealed record Position(DateTime CreatedAt, Guid Id);
public sealed record Access(string Role, string Status);

public static class ContractJson
{
    public static readonly JsonSerializerOptions Options = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow,
        AllowDuplicateProperties = false
    };

    public static string Encode<T>(T value) => JsonSerializer.Serialize(value, Options);
}

public static class Errors
{
    public static MedProvenanceException Invalid(string message = "请求字段不符合契约。") =>
        new(ErrorCodes.ValidationError, 422, message);
    public static MedProvenanceException Hidden() => new(ErrorCodes.NotFound, 404, "资源不存在或不可见。");
    public static MedProvenanceException Denied() => new(ErrorCodes.Forbidden, 403, "当前账号无权执行此操作。");
    public static MedProvenanceException Conflict(string code) => new(code, 409, "操作与当前状态冲突。");
}

// 每个请求使用一条受限连接。事务和幂等响应共同提交，异常时由事务释放回滚。
public sealed class PlatformSession(ISqlConnectionFactory factory) : IAsyncDisposable
{
    private DbConnection? _connection;
    private DbTransaction? _transaction;
    private UserProfile? _user;
    public UserProfile User => _user ?? throw Errors.Denied();
    public Guid RequestId { get; } = Guid.CreateVersion7();
    public CancellationToken Cancellation { get; private set; }
    private DbConnection Db => _connection ?? throw new InvalidOperationException("必须先绑定用户。");
    public DbConnection TransactionConnection => _transaction?.Connection ??
        throw new InvalidOperationException("批量写入必须在当前事务中执行。");

    public async Task ConnectWorkerAsync(CancellationToken ct)
    {
        if (_connection != null) throw new InvalidOperationException("当前会话已连接。");
        Cancellation = ct;
        _connection = await factory.OpenRuntimeConnectionAsync(ct);
    }

    public async Task BindJobOwnerAsync(Guid owner)
    {
        if (_user != null && _user.Id != owner) throw Errors.Denied();
        _user = await OneAsync<UserProfile>("""
            SELECT id,display_name,platform_role FROM users WHERE id=@owner AND status='ACTIVE'
            """, new { owner }) ?? throw Errors.Denied();
    }

    public async Task IdentifyAsync(string issuer, string subject, CancellationToken ct)
    {
        Cancellation = ct;
        _connection = await factory.OpenRuntimeConnectionAsync(ct);
        _user = await OneAsync<UserProfile>("""
            SELECT id, display_name, platform_role FROM users
            WHERE oidc_issuer=@issuer AND oidc_subject=@subject AND status='ACTIVE'
            """, new { issuer, subject }) ?? throw Errors.Denied();
    }

    public CommandDefinition Command(string sql, object? args = null) =>
        new(sql, args, transaction: _transaction, cancellationToken: Cancellation);

    public Task<T?> OneAsync<T>(string sql, object? args = null) =>
        PlatformTrace.Track(Operation.SqlRead, () => Db.QuerySingleOrDefaultAsync<T>(Command(sql, args)));

    public Task<T> RequiredAsync<T>(string sql, object? args = null) =>
        PlatformTrace.Track(Operation.SqlRead, () => Db.QuerySingleAsync<T>(Command(sql, args)));

    public async Task<List<T>> ManyAsync<T>(string sql, object? args = null) =>
        (await PlatformTrace.Track(Operation.SqlRead, () => Db.QueryAsync<T>(Command(sql, args)))).AsList();

    public Task<int> ExecuteAsync(string sql, object? args = null) =>
        PlatformTrace.Track(Operation.SqlWrite, () => Db.ExecuteAsync(Command(sql, args)));

    public async Task<Access> RequireDatasetAsync(Guid dataset, bool edit = false, bool owner = false)
    {
        if (dataset == Guid.Empty) throw Errors.Invalid();
        var access = await OneAsync<Access>("""
            SELECT m.role,d.status FROM dataset_members m JOIN datasets d ON d.id=m.dataset_id
            WHERE m.dataset_id=@dataset AND m.user_id=@actor
            """ + (_transaction is null ? "" : " FOR SHARE OF m,d"), new { dataset, actor = User.Id })
            ?? throw Errors.Hidden();
        if (owner && access.Role != "OWNER") throw Errors.Denied();
        if (edit && (access.Role is not ("OWNER" or "EDITOR") || User.PlatformRole == "REVIEWER"))
            throw Errors.Denied();
        if (edit && access.Status != "ACTIVE") throw Errors.Conflict(ErrorCodes.InvalidStateTransition);
        return access;
    }

    public Task AuditAsync(string action, string resourceType, Guid resourceId, object? details = null, Guid? request = null) =>
        ExecuteAsync("""
            INSERT INTO audit_events(id,actor_user_id,action,resource_type,resource_id,request_id,created_at,after_json)
            VALUES (@id,@actor,@action,@resourceType,@resourceId,@requestId,now(),CAST(@details AS jsonb))
            """, new
        {
            id = Guid.CreateVersion7(),
            actor = User.Id,
            action,
            resourceType,
            resourceId,
            requestId = request ?? RequestId,
            details = details is null ? null : ContractJson.Encode(details)
        });

    public Task<T> TransactionAsync<T>(Func<Task<T>> operation) =>
        PlatformTrace.Track(Operation.SqlTransaction, () => RunTransactionAsync(operation));

    private async Task<T> RunTransactionAsync<T>(Func<Task<T>> operation)
    {
        if (_transaction is not null) throw new InvalidOperationException("事务不可嵌套。");
        await using var tx = await Db.BeginTransactionAsync(Cancellation);
        _transaction = tx;
        try
        {
            var value = await operation();
            await tx.CommitAsync(Cancellation);
            return value;
        }
        finally { _transaction = null; }
    }

    private sealed record Previous(string Digest, string Body);

    public async Task<T> WriteAsync<T>(WriteKey key, object payload, int status, Func<Task<T>> perform,
        Func<Task>? authorize = null, Func<T, bool>? remember = null)
    {
        var digest = ProtocolConstants.Sha256Hex(JsonSerializer.SerializeToUtf8Bytes(payload, ContractJson.Options));
        var identity = new { actor = User.Id, key.Method, key.Route, key.Key };
        return await TransactionAsync(async () =>
        {
            // 唯一键只保护同一用户、方法和资源。先串行化并发重试，再检查权限和历史结果。
            await ExecuteAsync("SELECT pg_advisory_xact_lock(hashtextextended(@scope,0))",
                new { scope = ContractJson.Encode(identity) });
            if (authorize != null) await authorize();
            var prior = await OneAsync<Previous>("""
                SELECT request_digest AS digest,response_json::text AS body FROM idempotency_records
                WHERE actor_user_id=@actor AND method=@method AND route_key=@route AND idempotency_key=@key
                """, identity);
            if (prior is not null)
            {
                if (prior.Digest != digest) throw Errors.Conflict(ErrorCodes.IdempotencyKeyReused);
                return JsonSerializer.Deserialize<T>(prior.Body, ContractJson.Options)!;
            }

            var response = await perform();
            // 证据包准备中的登记只提交任务和审计。最终响应才占用本次幂等键。
            if (remember != null && !remember(response)) return response;
            await ExecuteAsync("""
                INSERT INTO idempotency_records
                  (id,actor_user_id,method,route_key,idempotency_key,request_digest,status_code,response_json,created_at)
                VALUES (@id,@actor,@method,@route,@key,@digest,@status,CAST(@json AS jsonb),now())
                """, new
            {
                id = Guid.CreateVersion7(),
                identity.actor,
                key.Method,
                key.Route,
                key.Key,
                digest,
                status,
                json = ContractJson.Encode(response)
            });
            return response;
        });
    }

    public async ValueTask DisposeAsync()
    {
        if (_connection != null) await _connection.DisposeAsync();
    }
}
