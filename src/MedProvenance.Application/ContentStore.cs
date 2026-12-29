using System.Security.Cryptography;
using MedProvenance.Application.Abstractions;
using MedProvenance.Diagnostics;
using MedProvenance.Domain;
using MedProvenance.Protocol;

namespace MedProvenance.Application;

public sealed record FileRow(Guid FileObjectId, string ContentStatus, string MediaType,
    string Bucket, string ObjectKey, string VersionId, string Sha256, long SizeBytes, string? Etag)
{
    public StoredBlob Blob => new(Bucket, ObjectKey, VersionId, Sha256, SizeBytes, Etag);

    public void RequireReady()
    {
        if (ContentStatus == "QUARANTINED") throw Errors.Conflict(ErrorCodes.FileQuarantined);
        if (ContentStatus != "READY") throw Errors.Invalid();
    }
}

public static class PrivateSpool
{
    public static FileStream Create()
    {
        var path = Path.Combine(Path.GetTempPath(), Path.GetRandomFileName());
        var options = new FileStreamOptions
        {
            Access = FileAccess.ReadWrite,
            Mode = FileMode.CreateNew,
            Share = FileShare.None,
            BufferSize = 65536,
            Options = FileOptions.Asynchronous | FileOptions.DeleteOnClose | FileOptions.SequentialScan
        };
        if (!OperatingSystem.IsWindows()) options.UnixCreateMode = UnixFileMode.UserRead | UnixFileMode.UserWrite;
        return new FileStream(path, options);
    }
}

public sealed class ContentStore(PlatformSession db, IObjectStoragePort objects)
{
    private const string Columns = """
        SELECT f.id AS file_object_id, f.content_status, f.media_type, s.bucket, s.object_key,
               s.storage_version_id AS version_id, f.sha256, f.size_bytes, s.etag
        FROM file_objects f JOIN storage_objects s ON s.file_object_id=f.id
        """;

    // 只凭摘要不能获得访问权。必须先在当前数据集的绑定或已提交成员中定位物理文件。
    private const string Scope = """
        WITH allowed AS (
            SELECT file_object_id FROM dataset_file_objects WHERE dataset_id=@dataset
            UNION
            SELECT i.file_object_id FROM dataset_commits c JOIN commit_items i ON i.commit_id=c.id
            WHERE c.dataset_id=@dataset
        )

        """;

    public Task<List<FileRow>> AuthorizedAsync(Guid dataset, string[] hashes) =>
        db.ManyAsync<FileRow>(Scope + Columns + """

            JOIN allowed a ON a.file_object_id=f.id WHERE f.sha256=ANY(@hashes)
            """, new { dataset, hashes });

    public static async Task<string> DigestAsync(Stream stream, CancellationToken ct)
    {
        stream.Position = 0;
        var sha = Convert.ToHexStringLower(await PlatformTrace.Track(Operation.Digest, () => SHA256.HashDataAsync(stream, ct).AsTask()));
        stream.Position = 0;
        return sha;
    }

    public async Task ReadVerifiedAsync(StoredBlob blob, Stream destination)
    {
        await objects.CopyAsync(blob, destination, db.Cancellation);
        if (destination.Length != blob.SizeBytes || await DigestAsync(destination, db.Cancellation) != blob.Sha256)
            throw new InvalidDataException("存储字节校验失败。");
    }

    public async Task<StoredBlob> PutJsonAsync<T>(T value)
    {
        var bytes = CanonicalJson.Bytes(value);
        using var stream = new MemoryStream(bytes, false);
        return await objects.PutAsync(stream, ProtocolConstants.Sha256Hex(bytes), "application/json", db.Cancellation);
    }

    public Task<FileRow> InternalFileAsync(Guid id) =>
        db.RequiredAsync<FileRow>(Columns + " WHERE f.id=@id", new { id });

    public Task<FileRow> ByDigestAsync(string digest) =>
        db.RequiredAsync<FileRow>(Columns + " WHERE f.sha256=@digest", new { digest });

    public async Task<T> LoadJsonAsync<T>(FileRow row)
    {
        row.RequireReady();
        await using var contents = PrivateSpool.Create();
        await ReadVerifiedAsync(row.Blob, contents);
        return await System.Text.Json.JsonSerializer.DeserializeAsync<T>(contents, CanonicalJson.Options, db.Cancellation)
            ?? throw new InvalidDataException("协议对象内容为空。");
    }

    public async Task<FileRow> RegisterAsync(StoredBlob blob, string mediaType)
    {
        var id = Guid.CreateVersion7();
        await db.ExecuteAsync("""
            INSERT INTO file_objects(id,media_type,size_bytes,sha256,content_status,created_at)
            VALUES (@id,@mediaType,@sizeBytes,@sha256,'READY',now()) ON CONFLICT(sha256) DO NOTHING
            """, new { id, mediaType, blob.SizeBytes, blob.Sha256 });
        var actualId = await db.RequiredAsync<Guid>("SELECT id FROM file_objects WHERE sha256=@sha256 FOR SHARE",
            new { blob.Sha256 });
        if (actualId == id)
        {
            await db.ExecuteAsync("""
                INSERT INTO storage_objects(id,file_object_id,bucket,object_key,etag,storage_version_id,checksum_sha256,created_at)
                VALUES (@storageId,@id,@bucket,@objectKey,@etag,@versionId,@sha256,now())
                """, new
            {
                storageId = Guid.CreateVersion7(),
                id,
                blob.Bucket,
                blob.ObjectKey,
                blob.Etag,
                blob.VersionId,
                blob.Sha256
            });
        }
        var row = await db.RequiredAsync<FileRow>(Columns + " WHERE f.id=@actualId", new { actualId });
        row.RequireReady();
        if (row.SizeBytes != blob.SizeBytes || row.VersionId != blob.VersionId || row.Bucket != blob.Bucket
            || row.ObjectKey != blob.ObjectKey)
            throw new MedProvenanceException(ErrorCodes.DependencyUnavailable, 503, "存储定位或版本不一致。");
        return row;
    }
}
