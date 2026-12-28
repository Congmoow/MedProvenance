using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using MedProvenance.Imaging;
using Microsoft.Extensions.Options;

namespace MedProvenance.Infrastructure;

public sealed class OrthancOptions
{
    public string Url { get; set; } = "";
    public string Username { get; set; } = "";
    public string Password { get; set; } = "";
}

public sealed class OrthancProjection(IOptions<OrthancOptions> config) : IDisposable
{
    private readonly Lazy<HttpClient> _client = new(() =>
    {
        var value = config.Value;
        var endpoint = new Uri(value.Url.TrimEnd('/') + "/");
        if (!endpoint.IsLoopback && endpoint.Scheme != Uri.UriSchemeHttps)
            throw new InvalidOperationException("远程影像投影须使用 HTTPS。");
        var client = new HttpClient(new HttpClientHandler { AllowAutoRedirect = false })
        { BaseAddress = endpoint, Timeout = TimeSpan.FromSeconds(12) };
        client.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Basic",
            Convert.ToBase64String(Encoding.UTF8.GetBytes(value.Username + ":" + value.Password)));
        return client;
    });

    public bool Enabled => !string.IsNullOrWhiteSpace(config.Value.Url);

    public async Task<bool> ReadyAsync(CancellationToken ct)
    {
        using var response = await _client.Value.GetAsync("system", ct);
        return response.IsSuccessStatusCode;
    }

    public async Task<string?> ProjectAsync(Stream file, string expected, ImagingHeader info, CancellationToken ct)
    {
        if (!Enabled || info.Format != "DICOM") return null;
        var client = _client.Value;
        file.Position = 0;
        using var content = new StreamContent(file);
        content.Headers.ContentType = new MediaTypeHeaderValue("application/dicom");
        using var registered = await client.PostAsync("instances", content, ct);
        registered.EnsureSuccessStatusCode();
        var id = (await registered.Content.ReadFromJsonAsync<JsonElement>(cancellationToken: ct)).GetProperty("ID").GetString();
        if (string.IsNullOrWhiteSpace(id) || !id.All(c => char.IsAsciiHexDigit(c) || c == '-'))
            throw new InvalidDataException("投影身份无效。");
        // 同一 SOP 可出现多个合法版本。投影只有在实际返回字节与冻结版本一致时才允许登记。
        await using var actual = await client.GetStreamAsync("instances/" + id + "/file", ct);
        if (Convert.ToHexStringLower(await SHA256.HashDataAsync(actual, ct)) != expected) return null;
        var url = $"dicom-web/studies/{Uri.EscapeDataString(info.StudyUid!)}/series/{Uri.EscapeDataString(info.SeriesUid!)}" +
            $"/instances/{Uri.EscapeDataString(info.SopUid!)}/metadata";
        using var request = new HttpRequestMessage(HttpMethod.Get, url);
        request.Headers.Accept.ParseAdd("application/dicom+json");
        using var meta = await client.SendAsync(request, ct);
        meta.EnsureSuccessStatusCode();
        var instances = await meta.Content.ReadFromJsonAsync<JsonElement>(cancellationToken: ct);
        if (!instances.EnumerateArray().Any(x => x.TryGetProperty("00080018", out var sop) &&
            sop.GetProperty("Value")[0].GetString() == info.SopUid))
            throw new InvalidDataException("DICOMweb 返回了非目标实例。");
        return id;
    }

    public void Dispose()
    {
        if (_client.IsValueCreated) _client.Value.Dispose();
    }
}
