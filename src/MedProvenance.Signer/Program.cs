using System.Net;
using System.Security.Cryptography.X509Certificates;
using MedProvenance.Chain;
using MedProvenance.Diagnostics;
using MedProvenance.Protocol;
using MedProvenance.Signer;
using Microsoft.AspNetCore.Server.Kestrel.Https;

var builder = WebApplication.CreateBuilder(args);
using var diagnostics = PlatformTrace.Enable(PlatformService.Signer);
Dapper.DefaultTypeMap.MatchNamesWithUnderscores = true;
var settings = builder.Configuration.GetSection("Signer").Get<SigningOptions>() ?? new();
var configured = settings.Port > 0;
if (configured)
{
    var deployment = Deployment.Load(builder.Configuration.GetSection("Chain").Get<ChainOptions>() ?? new());
    if (settings.EnableTestNonceRecovery && (!builder.Environment.IsEnvironment("Test")
        || deployment.Root.ChainId != "133701" || !deployment.Rpc.IsLoopback))
        throw new InvalidOperationException("序号处置仅允许在本机隔离测试链中显式启用。");
    ProtocolValidation.Hash(settings.ClientPin);
    var server = X509CertificateLoader.LoadPkcs12FromFile(settings.Certificate, settings.CertificatePassword,
        OperatingSystem.IsWindows() ? X509KeyStorageFlags.DefaultKeySet : X509KeyStorageFlags.EphemeralKeySet);
    builder.WebHost.ConfigureKestrel(k => k.Listen(IPAddress.Loopback, settings.Port, listener => listener.UseHttps(tls =>
    {
        tls.ServerCertificate = server;
        tls.ClientCertificateMode = ClientCertificateMode.RequireCertificate;
        tls.ClientCertificateValidation = (client, _, _) => SignerContext.Matches(client, settings.ClientPin);
    })));
    builder.Services.AddSingleton(_ => new SigningService(settings, deployment));
}
var app = builder.Build();
if (configured)
{
    var service = app.Services.GetRequiredService<SigningService>();
    await service.InitializeAsync(app.Lifetime.ApplicationStopping);
    app.MapPost("/internal/signer/{operation}", async (string operation, HttpContext http, CancellationToken ct) =>
    {
        if (!SignerContext.Matches(await http.Connection.GetClientCertificateAsync(ct), settings.ClientPin))
            return Results.StatusCode(403);
        try
        {
            var command = await http.Request.ReadFromJsonAsync<SignerCommand>(CanonicalJson.Options, ct);
            if (command == null) return Results.BadRequest();
            return Results.Json(await PlatformTrace.Track(Operation.Signing, () => service.CallAsync(operation, command, ct)), CanonicalJson.Options);
        }
        catch (NonceRecoveryException ex)
        {
            app.Logger.LogWarning("签名器暂缓预留，序号处置状态 {State}", ex.Message);
            return Results.Json(new { code = "SIGNING_REFUSED" }, statusCode: 409);
        }
        catch (Exception ex) when (!ct.IsCancellationRequested)
        {
            var frame = new System.Diagnostics.StackTrace(ex, true).GetFrames()
                .FirstOrDefault(f => f.GetMethod()?.DeclaringType?.Assembly == typeof(SigningService).Assembly);
            app.Logger.LogWarning("签名操作未完成，类型 {Type}，SQL 状态 {Code}，来源 {Site}，位置 {Line}",
                ex.GetType().Name, (ex as Npgsql.PostgresException)?.SqlState,
                ex.TargetSite?.Name, frame?.GetFileLineNumber());
            return Results.Json(new { code = "SIGNING_REFUSED" }, statusCode: ex is InvalidOperationException ? 409 : 503);
        }
    });
}
else
{
    app.MapPost("/internal/signer/{operation}", () => Results.Json(new { code = "SIGNER_NOT_CONFIGURED" }, statusCode: 503));
}
app.MapGet("/healthz", () => Results.Ok(new { status = "ok", service = "MedProvenance.Signer", signingEnabled = configured }));
app.Run();
