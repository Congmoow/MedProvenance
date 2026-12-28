using System.Net.Http.Headers;
using System.Security.Cryptography;
using System.Text;
using MedProvenance.Protocol;

namespace MedProvenance.CacheDaemon;

internal sealed class Settings
{
    internal bool IsLab { get; }
    internal Uri Listen { get; }
    internal Uri Api { get; }
    internal Uri? Lab { get; }
    internal string DirectoryPath { get; }
    private readonly string? _credential;
    internal Settings(IConfiguration config)
    {
        var mode = config["MVM_CACHE_MODE"] ?? "edge";
        if (mode is not ("lab" or "edge")) throw new InvalidOperationException("MVM_CACHE_MODE 必须是 edge 或 lab。");
        IsLab = mode == "lab";
        Listen = Endpoint(config["MVM_CACHE_LISTEN"] ?? (IsLab ? "http://127.0.0.1:8097/" : "http://127.0.0.1:8096/"));
        if (Listen.AbsolutePath != "/" || (!IsLab && !Listen.IsLoopback))
            throw new InvalidOperationException("客户端缓存只允许监听回环地址。");
        Api = Endpoint(config["MVM_API_URL"] ?? "http://127.0.0.1:8000/api/v1/");
        if (!Api.AbsolutePath.EndsWith("/api/v1/", StringComparison.Ordinal)) throw new InvalidOperationException("API 地址须指向 /api/v1/。");
        if (!IsLab && !string.IsNullOrEmpty(config["MVM_CACHE_LAN_URL"])) Lab = Endpoint(config["MVM_CACHE_LAN_URL"]!);
        if (IsLab || Lab != null)
        {
            _credential = config["MVM_CACHE_LAN_TOKEN"];
            if (_credential is not { Length: >= 32 } || !_credential.All(ch => char.IsAsciiLetterOrDigit(ch) || ch is '-' or '_'))
                throw new InvalidOperationException("请为只读缓存单独注入至少 32 字符的随机服务令牌。");
        }
        var path = config["MVM_CACHE_DIRECTORY"];
        if (string.IsNullOrWhiteSpace(path) || !Path.IsPathFullyQualified(path))
            throw new InvalidOperationException("请为独立缓存配置专用绝对路径 MVM_CACHE_DIRECTORY。");
        DirectoryPath = Path.GetFullPath(path);
        if (IsLab && !Directory.Exists(DirectoryPath)) throw new DirectoryNotFoundException("只读缓存目录不存在。");
        if (!IsLab) Directory.CreateDirectory(DirectoryPath);
        if (File.GetAttributes(DirectoryPath).HasFlag(FileAttributes.ReparsePoint))
            throw new InvalidOperationException("缓存根目录不能是重解析点。");
    }

    private static Uri Endpoint(string input)
    {
        var uri = new Uri(input.TrimEnd('/') + "/", UriKind.Absolute);
        if (!string.IsNullOrEmpty(uri.UserInfo + uri.Query + uri.Fragment) ||
           !(uri.Scheme == "https" || uri.Scheme == "http" && uri.IsLoopback))
            throw new InvalidOperationException("回环地址以外必须使用 HTTPS。地址不能带凭据、查询参数或片段。");
        return uri;
    }

    internal string Blob(string hash)
    {
        ProtocolValidation.Hash(hash);
        return Path.Combine(DirectoryPath, hash + ".blob");
    }

    internal bool AuthorizedLab(string? value) => IsLab && _credential != null && value != null &&
        CryptographicOperations.FixedTimeEquals(Encoding.ASCII.GetBytes(value), Encoding.ASCII.GetBytes(_credential));

    internal AuthenticationHeaderValue LabAuth() => new("Bearer", _credential!);
}

internal sealed record ReadRequest(Guid DatasetId, Guid CommitId, string ManifestDigest, string MerkleRoot,
    Guid ObjectId, string Sha256, long SizeBytes)
{
    public void Validate()
    {
        if (DatasetId == Guid.Empty || CommitId == Guid.Empty || ObjectId == Guid.Empty ||
            SizeBytes is < 0 or > ProtocolConstants.MaxSafeInteger) throw new CacheFailure(422, "VALIDATION_ERROR");
        ProtocolValidation.Hash(ManifestDigest);
        ProtocolValidation.Hash(MerkleRoot);
        ProtocolValidation.Hash(Sha256);
    }
}

internal sealed class CacheFailure(int status, string code) : Exception(code)
{
    public int Status { get; } = status;
    public string Code { get; } = code;
}
