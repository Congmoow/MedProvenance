using System.Net;
using System.Net.Http.Headers;
using System.Text.Json;
using MedProvenance.Protocol;

namespace MedProvenance.CacheDaemon;

internal sealed record Delivery(Stream Bytes, string Source, int Alerts);

internal sealed class CacheDaemonService(Settings settings, VerifiedStorage storage, ILogger<CacheDaemonService> logger) : IDisposable
{
    private readonly HttpClient _http = new(new SocketsHttpHandler
    {
        AllowAutoRedirect = false,
        UseCookies = false,
        AutomaticDecompression = DecompressionMethods.None,
        PooledConnectionLifetime = TimeSpan.FromMinutes(3),
        ConnectTimeout = TimeSpan.FromSeconds(5)
    })
    { Timeout = TimeSpan.FromMinutes(10) };

    // 只按文件摘要合并本机并发写入。权限始终由队列中的每个调用者单独申请。
    private readonly SemaphoreSlim[] _gates = Enumerable.Range(0, 64).Select(_ => new SemaphoreSlim(1, 1)).ToArray();

    private async Task<Uri> AuthorizeAsync(ReadRequest item, AuthenticationHeaderValue auth, CancellationToken ct)
    {
        var path = $"datasets/{item.DatasetId:D}/commits/{item.CommitId:D}/views:resolve";
        var payload = new
        {
            expected_manifest_digest = item.ManifestDigest,
            filters = new { object_ids = new[] { item.ObjectId } },
            include_download_urls = true
        };
        using var query = new HttpRequestMessage(HttpMethod.Post, new Uri(settings.Api, path)) { Content = JsonContent.Create(payload) };
        query.Headers.Authorization = auth;
        query.Headers.Add("Idempotency-Key", "cache-v1-" + CanonicalJson.Digest(payload));
        using var response = await _http.SendAsync(query, ct);
        if (!response.IsSuccessStatusCode) throw Failure(response.StatusCode);
        using var json = JsonDocument.Parse(await response.Content.ReadAsStreamAsync(ct));
        var view = json.RootElement;
        if (view.GetProperty("dataset_id").GetGuid() != item.DatasetId ||
            view.GetProperty("commit_id").GetGuid() != item.CommitId ||
            view.GetProperty("manifest_digest").GetString() != item.ManifestDigest ||
            view.GetProperty("merkle_root").GetString() != item.MerkleRoot)
            throw new CacheFailure(409, "MANIFEST_MISMATCH");
        var entries = view.GetProperty("entries");
        if (view.GetProperty("excluded_quarantined_count").GetInt32() > 0) throw new CacheFailure(409, "FILE_QUARANTINED");
        if (entries.GetArrayLength() != 1 || view.GetProperty("has_more").GetBoolean() ||
            entries[0].GetProperty("object_id").GetGuid() != item.ObjectId ||
            entries[0].GetProperty("content_status").GetString() != "READY") throw new CacheFailure(404, "NOT_FOUND");
        if (entries[0].GetProperty("sha256").GetString() != item.Sha256 ||
            entries[0].GetProperty("size_bytes").GetInt64() != item.SizeBytes)
            throw new CacheFailure(409, "MANIFEST_MISMATCH");
        var link = entries[0].GetProperty("download_url").GetString();
        const string prefix = "/api/v1/downloads/";
        if (link == null || !link.StartsWith(prefix, StringComparison.Ordinal) || link.Length <= prefix.Length ||
            !link[prefix.Length..].All(ch => char.IsAsciiLetterOrDigit(ch) || ch is '-' or '_'))
            throw new CacheFailure(502, "INVALID_TICKET");
        return new Uri(settings.Api, "downloads/" + link[prefix.Length..]);
    }

    private static CacheFailure Failure(HttpStatusCode status) => status switch
    {
        HttpStatusCode.Unauthorized => new(401, "UNAUTHENTICATED"),
        HttpStatusCode.Forbidden => new(403, "FORBIDDEN"),
        HttpStatusCode.NotFound => new(404, "NOT_FOUND"),
        HttpStatusCode.Conflict => new(409, "MANIFEST_MISMATCH"),
        HttpStatusCode.UnprocessableEntity => new(422, "VALIDATION_ERROR"),
        _ => new(503, "DEPENDENCY_UNAVAILABLE")
    };

    private async Task<Stream?> FetchAsync(Uri url, ReadRequest item, AuthenticationHeaderValue auth,
        bool laboratory, CancellationToken ct)
    {
        using var query = new HttpRequestMessage(HttpMethod.Get, url);
        query.Headers.Authorization = auth;
        using var response = await _http.SendAsync(query, HttpCompletionOption.ResponseHeadersRead, ct);
        if (laboratory && response.StatusCode == HttpStatusCode.NotFound) return null;
        if (response.StatusCode != HttpStatusCode.OK)
        {
            if (laboratory) throw new InvalidDataException();
            throw Failure(response.StatusCode);
        }
        if (response.Content.Headers.ContentLength is { } n && n != item.SizeBytes) throw new InvalidDataException();
        await using var input = await response.Content.ReadAsStreamAsync(ct);
        return await storage.VerifyAsync(input, item.Sha256, item.SizeBytes, ct);
    }

    public async Task<Delivery> ReadAsync(ReadRequest item, AuthenticationHeaderValue auth, CancellationToken ct)
    {
        item.Validate();
        var gate = _gates[Convert.ToInt32(item.Sha256[..2], 16) % _gates.Length];
        await gate.WaitAsync(ct);
        try
        {
            var link = await AuthorizeAsync(item, auth, ct);
            int alerts = 0;
            async Task<Stream?> TryAsync(string tier, Func<Task<Stream?>> read)
            {
                try { return await read(); }
                catch (Exception ex) when (ex is IOException or InvalidDataException or HttpRequestException or UnauthorizedAccessException
                    || ex is OperationCanceledException && !ct.IsCancellationRequested)
                {
                    alerts++;
                    logger.LogWarning("缓存 {Tier} 读取失败，类型 {Reason}。尝试下一层。", tier, ex.GetType().Name);
                    return null;
                }
            }
            var local = await TryAsync("LOCAL", () => storage.ReadAsync(item.Sha256, item.SizeBytes, ct));
            if (local != null) return new(local, "LOCAL", alerts);
            Stream? content = null;
            var tier = "LAN";
            if (settings.Lab != null)
            {
                using var deadline = CancellationTokenSource.CreateLinkedTokenSource(ct);
                deadline.CancelAfter(TimeSpan.FromSeconds(30));
                content = await TryAsync(tier, () => FetchAsync(new Uri(settings.Lab, "blobs/" + item.Sha256),
                    item, settings.LabAuth(), true, deadline.Token));
            }
            if (content == null)
            {
                tier = "ORIGIN";
                content = await FetchAsync(link, item, auth, false, ct) ?? throw new CacheFailure(503, "DEPENDENCY_UNAVAILABLE");
            }
            try
            {
                try { await storage.SaveAsync(content, item.Sha256, ct); }
                catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
                {
                    alerts++;
                    logger.LogWarning("已核对数据，但无法保存缓存，类型 {Reason}。", ex.GetType().Name);
                }
                return new(content, tier, alerts);
            }
            catch
            {
                await content.DisposeAsync();
                throw;
            }
        }
        finally { gate.Release(); }
    }

    public void Dispose()
    {
        _http.Dispose();
        foreach (var gate in _gates) gate.Dispose();
    }
}
