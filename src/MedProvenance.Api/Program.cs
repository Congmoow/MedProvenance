using MedProvenance.Domain;
using MedProvenance.Infrastructure;
using MedProvenance.Infrastructure.Options;
using MedProvenance.Protocol;
using Microsoft.Extensions.Options;

var builder = WebApplication.CreateBuilder(args);

builder.Services.Configure<DatabaseOptions>(builder.Configuration.GetSection(DatabaseOptions.SectionName));
builder.Services.Configure<StorageOptions>(builder.Configuration.GetSection(StorageOptions.SectionName));
builder.Services.Configure<OidcOptions>(builder.Configuration.GetSection(OidcOptions.SectionName));
builder.Services.Configure<TemporalOptions>(builder.Configuration.GetSection(TemporalOptions.SectionName));
builder.Services.AddMedProvenanceInfrastructure();

var app = builder.Build();

IResult FailClosedReadiness(string message) => Results.Json(
    new
    {
        code = ErrorCodes.DependencyUnavailable,
        message,
        request_id = Guid.NewGuid().ToString(),
    },
    statusCode: StatusCodes.Status503ServiceUnavailable);

app.MapGet("/healthz", () => Results.Ok(new
{
    status = "ok",
    service = "MedProvenance.Api",
    manifestSchemaVersion = ProtocolConstants.ManifestV4SchemaVersion,
    merkleSchemaVersion = ProtocolConstants.MerkleV2SchemaVersion,
}));

// Fail-closed readiness endpoint: refuses ready status until database & storage connections are configured and probed.
app.MapGet("/readyz", (IOptions<DatabaseOptions> dbOptions) =>
{
    if (string.IsNullOrWhiteSpace(dbOptions.Value.ConnectionString))
    {
        return FailClosedReadiness(
            "Database connection is not configured; fail-closed readiness gate active.");
    }

    return FailClosedReadiness(
        "Database connection is configured, but readiness probing is not implemented; fail-closed readiness gate active.");
});

app.MapGet("/api/v1/system/protocol", () => Results.Ok(new
{
    primary = new
    {
        manifest = ProtocolConstants.ManifestV4SchemaVersion,
        merkle = ProtocolConstants.MerkleV2SchemaVersion,
        caseShard = ProtocolConstants.CaseShardSchemaVersion,
    },
    legacyFlatBaseline = new
    {
        manifest = ProtocolConstants.ManifestV3SchemaVersion,
        merkle = ProtocolConstants.MerkleV1SchemaVersion,
    },
    canonicalization = ProtocolConstants.CanonicalizationScheme,
    hashAlgorithm = ProtocolConstants.HashAlgorithm,
    errorCodeCount = ErrorCodes.All.Count,
}));

app.Run();

namespace MedProvenance.Api
{
    public sealed class ApiHostMarker;
}
