using System.Globalization;
using System.Text.Json;
using MedProvenance.Protocol;
using static MedProvenance.Protocol.ProtocolValidation;

namespace MedProvenance.Chain;

public sealed class ChainOptions
{
    public string RpcUrl { get; set; } = "";
    public string TrustRootPath { get; set; } = "";
    public string TrustRootSha256 { get; set; } = "";
    public string ProfilePath { get; set; } = "";
    public string KeyId { get; set; } = "";
    public int TimeoutSeconds { get; set; } = 8;
}

public sealed record Publisher(string Address, string KeyId, long FromBlock, long? ThroughBlock)
{
    public bool Allows(long block) => block >= FromBlock && (ThroughBlock == null || block <= ThroughBlock);
}

public sealed record TrustRoot(string SchemaVersion, string NetworkId, string ChainId, string GenesisBlockHash,
    string ContractAddress, string ContractCodeSha256, long DeploymentBlock, long CheckpointBlock,
    string CheckpointHash, string Consensus, string[] Validators, Publisher[] Publishers)
{
    public static bool Hex(string? value, int size) => value != null && value.StartsWith("0x", StringComparison.Ordinal)
        && value.Length == size + 2 && value[2..].All(char.IsAsciiHexDigitLower) && value[2..].Any(c => c != '0');

    public static TrustRoot Load(byte[] bytes, string pin)
    {
        Require(ProtocolConstants.Sha256Hex(bytes) == pin, "TRUST_ROOT_PIN_MISMATCH");
        var root = JsonSerializer.Deserialize<TrustRoot>(bytes, CanonicalJson.Options) ??
            throw new InvalidDataException("信任根无法读取。");
        Require(root.SchemaVersion == "1.0" && root.Consensus == "QBFT" && root.NetworkId == root.ChainId
            && long.TryParse(root.ChainId, NumberStyles.None, CultureInfo.InvariantCulture, out var id)
            && id > 0 && root.ChainId[0] != '0', "INVALID_NETWORK");
        Hash(root.ContractCodeSha256);
        Require(Hex(root.ContractAddress, 40) && Hex(root.GenesisBlockHash, 64) && Hex(root.CheckpointHash, 64)
            && root.DeploymentBlock >= 0 && root.CheckpointBlock >= root.DeploymentBlock, "INVALID_DEPLOYMENT");
        Require(root.Validators.Length > 0 && root.Validators.All(v => Hex(v, 40))
            && root.Validators.Distinct().Count() == root.Validators.Length, "INVALID_VALIDATORS");
        Require(root.Publishers.Length > 0 && root.Publishers.All(p => p != null && Hex(p.Address, 40)
            && !string.IsNullOrWhiteSpace(p.KeyId) && p.FromBlock >= 0 && p.Allows(p.FromBlock))
            && root.Publishers.Select(p => p.KeyId).Distinct().Count() == root.Publishers.Length, "INVALID_PUBLISHERS");
        return root;
    }
}

public sealed record Deployment(TrustRoot Root, Publisher Publisher, string RootDigest, string ProfileDigest, Uri Rpc,
    TimeSpan Timeout)
{
    public static Deployment Load(ChainOptions options)
    {
        var root = TrustRoot.Load(File.ReadAllBytes(options.TrustRootPath), options.TrustRootSha256);
        var profile = File.ReadAllBytes(options.ProfilePath);
        using var json = JsonDocument.Parse(profile, new JsonDocumentOptions { AllowDuplicateProperties = false });
        Require(json.RootElement.GetProperty("storage_versioning").GetBoolean()
            && json.RootElement.GetProperty("release_verification").GetString() == "FULL_CURRENT_BYTES"
            && json.RootElement.GetProperty("object_lock_mode").GetString() == "DISABLED", "INVALID_CONTRACT_PROFILE");
        var publisher = root.Publishers.Single(p => p.KeyId == options.KeyId);
        var endpoint = new Uri(options.RpcUrl);
        Require(endpoint.Scheme == Uri.UriSchemeHttps || (endpoint.IsLoopback && endpoint.Scheme == Uri.UriSchemeHttp),
            "INVALID_RPC");
        return new(root, publisher, options.TrustRootSha256, ProtocolConstants.Sha256Hex(profile), endpoint,
            TimeSpan.FromSeconds(Math.Clamp(options.TimeoutSeconds, 1, 60)));
    }
}

public sealed record SignerCommand(Guid AnchorId, int AttemptNumber, string ContextDigest, string? AttemptRef = null);
public sealed record SignerAttempt(string AttemptRef, long Nonce, string State, string? TxHash);
public sealed record FenceResult(Guid AnchorId, long Generation, SignerAttempt[] Attempts);
