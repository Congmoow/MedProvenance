using System.Text.Json;
using MedProvenance.Api;
using MedProvenance.Diagnostics;
using MedProvenance.Domain;
using MedProvenance.Infrastructure;
using MedProvenance.Infrastructure.Options;
using MedProvenance.Protocol;

var builder = WebApplication.CreateBuilder(args);
using var diagnostics = PlatformTrace.Enable(PlatformService.Api);

builder.Services.Configure<DatabaseOptions>(builder.Configuration.GetSection(DatabaseOptions.SectionName));
builder.Services.Configure<StorageOptions>(builder.Configuration.GetSection(StorageOptions.SectionName));
builder.Services.Configure<OidcOptions>(builder.Configuration.GetSection(OidcOptions.SectionName));
builder.Services.Configure<TemporalOptions>(builder.Configuration.GetSection(TemporalOptions.SectionName));
builder.Services.AddMedProvenanceInfrastructure();
builder.AddPlatformApi();

var app = builder.Build();
app.Use(async (ctx, next) =>
{
    using var span = PlatformTrace.Start(Operation.Request);
    try { await next(ctx); }
    catch { span?.SetStatus(System.Diagnostics.ActivityStatusCode.Error); throw; }
    if (ctx.Response.StatusCode >= 400) span?.SetStatus(System.Diagnostics.ActivityStatusCode.Error);
});
app.Use(HttpContract.HandleAsync);
app.UseAuthentication();
app.UseAuthorization();
app.MapPlatformApi();
app.MapGet("/healthz", () => Results.Json(new
{
    status = "ok",
    service = "MedProvenance.Api",
    manifestSchemaVersion = ProtocolConstants.ManifestV4SchemaVersion,
    merkleSchemaVersion = ProtocolConstants.MerkleV2SchemaVersion,
}, JsonSerializerOptions.Web));

app.MapGet("/readyz", async (PlatformReadiness readiness, HttpContext http) =>
{
    if (await readiness.CheckAsync(http.RequestAborted))
        await http.Response.WriteAsJsonAsync(new { status = "ready" });
    else
        await HttpContract.ErrorAsync(http, 503, ErrorCodes.DependencyUnavailable, "数据库或对象存储未就绪。");
});

app.MapGet("/api/v1/system/protocol", () => Results.Json(new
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
}, JsonSerializerOptions.Web));

app.Run();

namespace MedProvenance.Api
{
    public sealed class ApiHostMarker;
}
