using System.Data.Common;

namespace MedProvenance.Application.Abstractions;

public interface IPlatformClock
{
    DateTimeOffset UtcNow { get; }
}

public sealed class SystemPlatformClock : IPlatformClock
{
    public DateTimeOffset UtcNow => DateTimeOffset.UtcNow;
}

public interface ISqlConnectionFactory
{
    ValueTask<DbConnection> OpenRuntimeConnectionAsync(CancellationToken ct = default);
}

public sealed record StoredBlob(string Bucket, string ObjectKey, string VersionId,
    string Sha256, long SizeBytes, string? Etag);

public interface IObjectStoragePort
{
    Task<StoredBlob> PutAsync(Stream input, string sha256, string mediaType, CancellationToken ct);
    Task CopyAsync(StoredBlob blob, Stream output, CancellationToken ct);
}

public interface ISignerClientPort
{
    Task<bool> ProbeHealthAsync(CancellationToken ct = default);
}
