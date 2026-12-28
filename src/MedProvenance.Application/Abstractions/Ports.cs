using System.Data.Common;
using MedProvenance.Domain;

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

public interface IObjectStoragePort
{
    Task<bool> ObjectExistsAsync(string bucket, string objectKey, CancellationToken ct = default);
}

public interface ISignerClientPort
{
    Task<bool> ProbeHealthAsync(CancellationToken ct = default);
}

public sealed record ParsedImagingHeader(
    ObjectFormat Format,
    string SemanticMetadataJson,
    string SemanticMetadataDigest,
    string TechnicalMetadataJson);

public interface IImagingHeaderParser
{
    Task<ParsedImagingHeader> ParseHeaderAsync(Stream stream, string fileName, CancellationToken ct = default);
}
