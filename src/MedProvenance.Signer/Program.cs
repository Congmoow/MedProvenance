var builder = WebApplication.CreateBuilder(args);
var app = builder.Build();

app.MapGet("/healthz", () => Results.Ok(new
{
    status = "ok",
    service = "MedProvenance.Signer",
    signingEnabled = false,
    note = "Fail-closed until verified trust-root.json, SHA-256 pin, encrypted keystore, and Worker mTLS are configured.",
}));

app.MapPost("/internal/signer/{operation}", (string operation) => Results.Json(
    new
    {
        code = "SIGNER_NOT_CONFIGURED",
        operation,
        message = "Refusing signing operation: trust-root.json, keystore, and mTLS credentials are not yet configured.",
    },
    statusCode: StatusCodes.Status503ServiceUnavailable));

app.Run();
