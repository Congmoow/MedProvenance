using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using MedProvenance.Protocol;

namespace MedProvenance.Desktop.Services;

public sealed class PortalClient : IDisposable
{
    private readonly HttpClient _http;
    public PortalClient(string apiUrl)
    {
        var uri = new Uri(apiUrl.TrimEnd('/') + "/");
        if (!uri.IsLoopback && uri.Scheme != Uri.UriSchemeHttps) throw new ArgumentException("远程 API 必须使用 HTTPS。");
        _http = new(new HttpClientHandler { AllowAutoRedirect = false })
        {
            BaseAddress = uri,
            Timeout = TimeSpan.FromMinutes(10)
        };
    }

    public async Task<JsonElement> ConnectAsync(string? devUser, CancellationToken ct)
    {
        var token = Environment.GetEnvironmentVariable("MVM_DESKTOP_ACCESS_TOKEN");
        if (string.IsNullOrWhiteSpace(token))
        {
            var cfg = await GetAsync("auth/configuration", ct);
            var issuer = new Uri(cfg.GetProperty("issuer").GetString()!);
            if (!issuer.IsLoopback || !_http.BaseAddress!.IsLoopback || devUser == null)
                throw new InvalidOperationException("请通过机构身份服务提供桌面访问令牌。");
            using var auth = new HttpClient(new HttpClientHandler { AllowAutoRedirect = false }) { BaseAddress = issuer };
            var metadata = await auth.GetFromJsonAsync<JsonElement>("/.well-known/openid-configuration", ct);
            if (!metadata.TryGetProperty("mvm_mock_env", out var env) || env.GetString() is not ("dev" or "test"))
                throw new InvalidOperationException("仅开发身份服务支持测试账号登录。");
            var clientId = cfg.GetProperty("client_id").GetString()!;
            var verifier = Base64Url(RandomNumberGenerator.GetBytes(48));
            var state = Base64Url(RandomNumberGenerator.GetBytes(24));
            const string redirect = "http://127.0.0.1/desktop";
            using var query = new FormUrlEncodedContent(new Dictionary<string, string>
            {
                ["client_id"] = clientId,
                ["state"] = state,
                ["response_type"] = "code",
                ["redirect_uri"] = redirect,
                ["code_challenge"] = Base64Url(SHA256.HashData(Encoding.ASCII.GetBytes(verifier))),
                ["code_challenge_method"] = "S256",
                ["format"] = "json",
                ["dev_user"] = devUser
            });
            var code = await auth.GetFromJsonAsync<JsonElement>("/oauth/authorize?" + await query.ReadAsStringAsync(ct), ct);
            if (code.GetProperty("state").GetString() != state) throw new InvalidOperationException("登录状态无效。");
            using var exchange = await auth.PostAsync("/oauth/token", new FormUrlEncodedContent(
                new Dictionary<string, string>
                {
                    ["grant_type"] = "authorization_code",
                    ["code_verifier"] = verifier,
                    ["client_id"] = clientId,
                    ["code"] = code.GetProperty("code").GetString()!,
                    ["redirect_uri"] = redirect
                }), ct);
            exchange.EnsureSuccessStatusCode();
            token = (await exchange.Content.ReadFromJsonAsync<JsonElement>(ct)).GetProperty("access_token").GetString();
        }
        _http.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Bearer", token);
        return await GetAsync("users/me", ct);
    }

    private static string Base64Url(byte[] value) =>
        Convert.ToBase64String(value).TrimEnd('=').Replace('+', '-').Replace('/', '_');

    public Task<JsonElement> GetAsync(string path, CancellationToken ct) => SendAsync(path, null, null, ct);

    public async Task DownloadAsync(string path, string targetFile, CancellationToken ct)
    {
        var url = new Uri(_http.BaseAddress!, path);
        if (!_http.BaseAddress!.IsBaseOf(url)) throw new InvalidOperationException("下载地址与 API 不同源。");
        using var response = await _http.GetAsync(url, HttpCompletionOption.ResponseHeadersRead, ct);
        response.EnsureSuccessStatusCode();
        await using var file = new FileStream(targetFile, FileMode.CreateNew, FileAccess.Write, FileShare.None, 65536, true);
        await response.Content.CopyToAsync(file, ct);
    }

    public Task<JsonElement> PostAsync(string path, object value, CancellationToken ct, string? key = null) =>
        SendAsync(path, JsonContent.Create(value, options: CanonicalJson.Options), key ?? Guid.NewGuid().ToString(), ct);

    public async Task<List<JsonElement>> ListAsync(string path, CancellationToken ct)
    {
        var list = new List<JsonElement>();
        string? next = null;
        do
        {
            var page = await GetAsync(path + (next == null ? "" : (path.Contains('?') ? "&" : "?") + "cursor=" + Uri.EscapeDataString(next)), ct);
            list.AddRange(page.GetProperty("items").EnumerateArray());
            next = page.GetProperty("next_cursor").GetString();
        } while (next != null);
        return list;
    }

    public async Task<JsonElement> UploadAsync(Guid dataset, LocalFile item, Guid subject, string stable,
        object? metadata, CancellationToken ct)
    {
        using var multipart = new MultipartFormDataContent();
        multipart.Add(new StringContent(subject.ToString()), "subject_id");
        multipart.Add(new StringContent(item.Role.ToUpperInvariant()), "object_type");
        multipart.Add(new StringContent(item.RelativePath), "relative_path");
        multipart.Add(new StringContent(item.Role), "role");
        multipart.Add(new StringContent(stable), "stable_key");
        if (metadata != null) multipart.Add(JsonContent.Create(metadata, options: CanonicalJson.Options), "metadata_snapshot");
        await using var stream = File.OpenRead(item.Path);
        if (stream.Length != item.Size || File.GetLastWriteTimeUtc(item.Path) != item.LastWrite)
            throw new InvalidDataException("扫描后文件已变更，请重新扫描。");
        multipart.Add(new StreamContent(stream), "file", "input.bin");
        var result = await SendAsync($"datasets/{dataset}/objects", multipart, stable, ct);
        if (result.GetProperty("sha256").GetString() != item.Hash)
            throw new InvalidDataException("提交的文件与扫描结果不一致，请重新扫描。");
        return result;
    }

    private async Task<JsonElement> SendAsync(string path, HttpContent? body, string? key, CancellationToken ct)
    {
        var target = new Uri(_http.BaseAddress!, path);
        if (!_http.BaseAddress!.IsBaseOf(target)) throw new InvalidOperationException("拒绝向其他地址发送令牌。");
        using var request = new HttpRequestMessage(body == null ? HttpMethod.Get : HttpMethod.Post, target) { Content = body };
        if (key != null) request.Headers.Add("Idempotency-Key", key);
        using var response = await _http.SendAsync(request, ct);
        var data = await response.Content.ReadFromJsonAsync<JsonElement>(ct);
        if (!response.IsSuccessStatusCode)
            throw new InvalidOperationException(data.GetProperty("code").GetString() + " · " + data.GetProperty("message").GetString());
        return data;
    }

    public void Dispose() => _http.Dispose();
}
