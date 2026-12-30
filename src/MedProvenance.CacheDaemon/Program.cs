using System.Net.Http.Headers;
using System.Text.Json;
using MedProvenance.CacheDaemon;
using MedProvenance.Diagnostics;
using MedProvenance.HashInterop;
using MedProvenance.Protocol;

var builder = WebApplication.CreateBuilder(args);
using var diagnostics = PlatformTrace.Enable(PlatformService.Cache);
var settings = new Settings(builder.Configuration);
builder.WebHost.UseUrls(settings.Listen.AbsoluteUri);
builder.Logging.AddFilter("Microsoft.AspNetCore.Hosting.Diagnostics", LogLevel.Warning);
builder.Services.ConfigureHttpJsonOptions(o =>
{
    o.SerializerOptions.PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower;
    o.SerializerOptions.UnmappedMemberHandling = System.Text.Json.Serialization.JsonUnmappedMemberHandling.Disallow;
    o.SerializerOptions.PropertyNameCaseInsensitive = false;
    o.SerializerOptions.RespectRequiredConstructorParameters = true;
    o.SerializerOptions.RespectNullableAnnotations = true;
    o.SerializerOptions.AllowDuplicateProperties = false;
});
builder.Services.AddSingleton(settings);
builder.Services.AddSingleton(HashEngines.Configured());
builder.Services.AddSingleton<VerifiedStorage>();
builder.Services.AddSingleton<CacheDaemonService>();
var app = builder.Build();

app.Use(async (ctx, next) =>
{
    ctx.Response.Headers.CacheControl = "private, no-store";
    ctx.Response.Headers.XContentTypeOptions = "nosniff";
    if (!settings.IsLab && ctx.Connection.RemoteIpAddress is { } remote &&
       !System.Net.IPAddress.IsLoopback(remote))
    {
        ctx.Response.StatusCode = 403;
        return;
    }
    try { await next(ctx); }
    catch (OperationCanceledException) when (ctx.RequestAborted.IsCancellationRequested) { }
    catch (Exception ex) when (!ctx.Response.HasStarted)
    {
        var error = ex switch
        {
            CacheFailure failure => failure,
            ProtocolException or BadHttpRequestException => new CacheFailure(422, "VALIDATION_ERROR"),
            InvalidDataException => new CacheFailure(409, "INTEGRITY_MISMATCH"),
            _ => new CacheFailure(503, "DEPENDENCY_UNAVAILABLE")
        };
        if (error.Status >= 500 || ex is InvalidDataException)
            app.Logger.LogWarning("本次取件被拒绝，类型 {Reason}。", ex.GetType().Name);
        ctx.Response.StatusCode = error.Status;
        await ctx.Response.WriteAsJsonAsync(new { code = error.Code, request_id = Guid.CreateVersion7() });
    }
});

static AuthenticationHeaderValue Bearer(HttpRequest request)
{
    if (request.Headers.Authorization.Count != 1 ||
       !AuthenticationHeaderValue.TryParse(request.Headers.Authorization.ToString(), out var bearer)
       || !bearer.Scheme.Equals("Bearer", StringComparison.OrdinalIgnoreCase) ||
       string.IsNullOrWhiteSpace(bearer.Parameter)) throw new CacheFailure(401, "UNAUTHENTICATED");
    return bearer;
}

app.MapGet("/healthz", (VerifiedStorage store) => Results.Ok(new
{
    mode = settings.IsLab ? "lab" : "edge",
    engine = store.Engine
}));
if (settings.IsLab)
{
    app.MapGet("/blobs/{hash}", async (string hash, HttpRequest request, VerifiedStorage storage, CancellationToken ct) =>
    {
        if (!settings.AuthorizedLab(Bearer(request).Parameter)) throw new CacheFailure(403, "FORBIDDEN");
        var stream = await storage.ReadAsync(hash, null, ct) ?? throw new CacheFailure(404, "NOT_FOUND");
        return Results.Stream(stream, "application/octet-stream");
    });
}
else
{
    app.MapPost("/cache/v1/read", async (ReadRequest item, HttpContext ctx, CacheDaemonService service) =>
    {
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(ctx.RequestAborted);
        deadline.CancelAfter(TimeSpan.FromMinutes(10));
        var result = await PlatformTrace.Track(Operation.CacheRead, () => service.ReadAsync(item, Bearer(ctx.Request), deadline.Token));
        ctx.Response.Headers["X-MVM-Cache"] = result.Source;
        ctx.Response.Headers["X-MVM-Alerts"] = result.Alerts.ToString(System.Globalization.CultureInfo.InvariantCulture);
        return Results.Stream(result.Bytes, "application/octet-stream");
    });
}
await app.RunAsync();
