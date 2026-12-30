using System.Net.Security;
using System.Net.Http.Json;
using System.Security.Cryptography.X509Certificates;
using MedProvenance.Chain;
using MedProvenance.Diagnostics;
using MedProvenance.Domain;
using MedProvenance.Protocol;
using Microsoft.Extensions.Options;

namespace MedProvenance.Infrastructure;

public sealed class ChainServices(IOptions<ChainOptions> options) : IDisposable
{
    private readonly Lazy<Besu> _node = new(() =>
    {
        try { return new Besu(Deployment.Load(options.Value)); }
        catch (Exception e) when (e is not OutOfMemoryException)
        {
            throw new MedProvenanceException(ErrorCodes.DependencyUnavailable, 503, "发布网络未配置或信任根校验失败。");
        }
    });

    public Besu Node => _node.Value;
    public Deployment Profile => Node.Deployment;
    public void Dispose()
    {
        if (_node.IsValueCreated) _node.Value.Dispose();
    }
}

public sealed class SignerEndpoint
{
    public string Url { get; set; } = "";
    public string ClientCertificate { get; set; } = "";
    public string CertificatePassword { get; set; } = "";
    public string ServerPin { get; set; } = "";
}

public sealed class InstitutionalSigner(IOptions<SignerEndpoint> config) : IDisposable
{
    private readonly Lazy<HttpClient> _http = new(() =>
    {
        var endpoint = config.Value;
        var uri = new Uri(endpoint.Url);
        if (uri.Scheme != Uri.UriSchemeHttps) throw new InvalidOperationException("签名服务必须使用双向 TLS。");
        ProtocolValidation.Hash(endpoint.ServerPin);
        var handler = new HttpClientHandler { AllowAutoRedirect = false, ClientCertificateOptions = ClientCertificateOption.Manual };
        handler.ClientCertificates.Add(X509CertificateLoader.LoadPkcs12FromFile(endpoint.ClientCertificate,
            endpoint.CertificatePassword, OperatingSystem.IsWindows() ? X509KeyStorageFlags.DefaultKeySet :
            X509KeyStorageFlags.EphemeralKeySet));
        handler.ServerCertificateCustomValidationCallback = (_, cert, _, errors) =>
            (errors & SslPolicyErrors.RemoteCertificateNameMismatch) == 0 && SignerContext.Matches(cert, endpoint.ServerPin);
        return new HttpClient(handler) { BaseAddress = uri, Timeout = TimeSpan.FromSeconds(20) };
    });

    private Task<T> CallAsync<T>(string method, SignerCommand input, CancellationToken ct) =>
        PlatformTrace.Track(Operation.SignerRequest, () => SendAsync<T>(method, input, ct));

    private async Task<T> SendAsync<T>(string method, SignerCommand input, CancellationToken ct)
    {
        using var result = await _http.Value.PostAsJsonAsync("internal/signer/" + method, input, CanonicalJson.Options, ct);
        result.EnsureSuccessStatusCode();
        return await result.Content.ReadFromJsonAsync<T>(CanonicalJson.Options, ct) ?? throw new InvalidDataException();
    }

    public Task<SignerAttempt> ReserveAsync(SignerCommand input, CancellationToken ct) => CallAsync<SignerAttempt>("reserve", input, ct);
    public Task<SignerAttempt> SignAsync(SignerCommand input, CancellationToken ct) => CallAsync<SignerAttempt>("sign", input, ct);
    public Task<SignerAttempt> BroadcastAsync(SignerCommand input, CancellationToken ct) => CallAsync<SignerAttempt>("broadcast", input, ct);
    public Task<SignerAttempt> QueryAsync(SignerCommand input, CancellationToken ct) => CallAsync<SignerAttempt>("query", input, ct);
    public Task<FenceResult> FenceAsync(SignerCommand input, CancellationToken ct) => CallAsync<FenceResult>("fence", input, ct);

    public void Dispose()
    {
        if (_http.IsValueCreated) _http.Value.Dispose();
    }
}
