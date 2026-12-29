using System.Globalization;
using System.Net.Http.Json;
using System.Text.Json;
using MedProvenance.Protocol;
using MedProvenance.Diagnostics;
using Nethereum.Util;

namespace MedProvenance.Chain;

public static class AnchorAbi
{
    private const string Signature =
        "anchorVersion(bytes32,bytes32,bytes32,bytes32,bytes32,bytes32,uint64,bytes32,uint16,uint16,bytes32,address)";
    public const string Event =
        "VersionAnchored(bytes32,bytes32,bytes32,bytes32,bytes32,uint64,address,uint16,uint16,bytes32)";
    public static string Selector(string signature) => "0x" + Sha3Keccack.Current.CalculateHash(signature)[..8];
    public static string Word(long n) => n.ToString("x64", CultureInfo.InvariantCulture);
    public static string Id(Guid? id) => ReleaseCommitment.Bytes32(id)[2..];
    public static string Address(string address) => address[2..].PadLeft(64, '0');
    public static string Fields(ReleaseCommitment item) => string.Concat(
        Id(item.DatasetId), Id(item.DatasetCommitId), Id(item.ParentCommitId), item.ManifestDigest, item.MerkleRoot,
        item.Digest(), Word(item.FileCount), Sha3Keccack.Current.CalculateHash(item.HashAlgorithm),
        Word(item.ManifestSchemaVersion == "4.0" ? 1024 : 768), Word(item.MerkleSchemaVersion == "2.0" ? 512 : 256),
        Sha3Keccack.Current.CalculateHash(item.CanonicalizationScheme), Address(item.Publisher));
    public static string Encode(ReleaseCommitment item) => Selector(Signature) + Fields(item);
    public static string TxId(byte[] bytes) => "0x" + Convert.ToHexStringLower(Sha3Keccack.Current.CalculateHash(bytes));
}

public sealed record Confirmation(long Number, string Hash, string TxHash);
public sealed class ChainMismatchException(string detail) : Exception(detail);

public sealed class Besu(Deployment deployment) : IDisposable
{
    private readonly HttpClient _http = new(new HttpClientHandler { AllowAutoRedirect = false }) { Timeout = deployment.Timeout };
    public Deployment Deployment { get; } = deployment;
    private TrustRoot Root => Deployment.Root;

    public Task<JsonElement> RpcAsync(string method, CancellationToken ct, params object[] args) =>
        PlatformTrace.Track(Operation.ChainRpc, () => SendRpcAsync(method, ct, args));

    private async Task<JsonElement> SendRpcAsync(string method, CancellationToken ct, object[] args)
    {
        using var result = await _http.PostAsJsonAsync(Deployment.Rpc, new { jsonrpc = "2.0", id = 1, method, @params = args }, ct);
        result.EnsureSuccessStatusCode();
        JsonElement data;
        try { data = await result.Content.ReadFromJsonAsync<JsonElement>(cancellationToken: ct); }
        catch (JsonException ex) { throw new HttpRequestException("节点响应无法解析。", ex); }
        if (data.ValueKind != JsonValueKind.Object || data.TryGetProperty("error", out _)
            || !data.TryGetProperty("result", out var value))
            throw new HttpRequestException($"节点未完成 {method}。");
        return value;
    }

    private static string ContractData(JsonElement value)
    {
        // 交易或回执仍在等待时可以返回 null，查询合约代码及执行结果必须取得字节串。
        if (value.ValueKind != JsonValueKind.String || value.GetString() is not { } hex
            || !hex.StartsWith("0x", StringComparison.Ordinal) || hex.Length % 2 != 0
            || hex.AsSpan(2).ContainsAnyExcept("0123456789abcdefABCDEF"))
            throw new HttpRequestException("节点未返回有效的合约数据。");
        return hex;
    }

    public static long Number(string? v) => v != null && v.StartsWith("0x", StringComparison.Ordinal)
        ? Convert.ToInt64(v[2..], 16) : throw new InvalidDataException("区块高度格式无效。");

    private async Task<string?> BlockHash(long height, CancellationToken ct)
    {
        var block = await RpcAsync("eth_getBlockByNumber", ct, $"0x{height:x}", false);
        if (block.ValueKind == JsonValueKind.Null) throw new HttpRequestException("区块不可用。");
        return block.GetProperty("hash").GetString();
    }

    private async Task<string> CallAsync(string data, CancellationToken ct) =>
        ContractData(await RpcAsync("eth_call", ct, new { to = Root.ContractAddress, data }, "latest"));

    public async Task CheckAsync(CancellationToken ct)
    {
        if (Number((await RpcAsync("eth_chainId", ct)).GetString()).ToString(CultureInfo.InvariantCulture) != Root.ChainId
            || (await RpcAsync("net_version", ct)).GetString() != Root.NetworkId
            || await BlockHash(0, ct) != Root.GenesisBlockHash
            || await BlockHash(Root.CheckpointBlock, ct) != Root.CheckpointHash)
            throw new ChainMismatchException("链身份或检查点不符。");
        var code = ContractData(await RpcAsync("eth_getCode", ct, Root.ContractAddress, "latest"));
        if (code.Length <= 2 || ProtocolConstants.Sha256Hex(Convert.FromHexString(code.AsSpan(2))) != Root.ContractCodeSha256)
            throw new ChainMismatchException("合约代码不符。");
        var authorities = (await RpcAsync("qbft_getValidatorsByBlockNumber", ct, $"0x{Root.CheckpointBlock:x}"))
            .EnumerateArray().Select(e => e.GetString()).ToHashSet(StringComparer.OrdinalIgnoreCase);
        if (!authorities.SetEquals(Root.Validators)) throw new ChainMismatchException("验证者集合不符。");
        var authorized = await CallAsync(AnchorAbi.Selector("authorizedPublishers(address)") +
            AnchorAbi.Address(Deployment.Publisher.Address), ct);
        if (authorized != "0x" + AnchorAbi.Word(1)) throw new ChainMismatchException("发布地址未获合约授权。");
    }

    public async Task<bool> HasAnchorAsync(Guid dataset, Guid commit, CancellationToken ct)
    {
        var row = await ReadAnchorAsync(dataset, commit, ct);
        return row.EndsWith(AnchorAbi.Word(1), StringComparison.Ordinal);
    }

    private async Task<string> ReadAnchorAsync(Guid dataset, Guid commit, CancellationToken ct)
    {
        var row = await CallAsync(AnchorAbi.Selector("getAnchor(bytes32,bytes32)") +
            AnchorAbi.Id(dataset) + AnchorAbi.Id(commit), ct);
        if (row.Length != 2 + 14 * 64) throw new ChainMismatchException("合约返回形状不符。");
        return row;
    }

    public async Task<Confirmation?> VerifyAsync(ReleaseCommitment commitment, string txHash, CancellationToken ct)
    {
        await CheckAsync(ct);
        var receipt = await RpcAsync("eth_getTransactionReceipt", ct, txHash);
        if (receipt.ValueKind == JsonValueKind.Null) return null;
        var height = Number(receipt.GetProperty("blockNumber").GetString());
        var hash = receipt.GetProperty("blockHash").GetString()!;
        if (height < Root.DeploymentBlock || !Root.Publishers.Any(p => p.Address == commitment.Publisher && p.Allows(height))
            || await BlockHash(height, ct) != hash || receipt.GetProperty("status").GetString() != "0x1"
            || receipt.GetProperty("transactionHash").GetString() != txHash
            || receipt.GetProperty("from").GetString() != commitment.Publisher
            || receipt.GetProperty("to").GetString() != Root.ContractAddress)
            throw new ChainMismatchException("回执与预期交易或区块不一致。");
        var transaction = await RpcAsync("eth_getTransactionByHash", ct, txHash);
        if (transaction.ValueKind == JsonValueKind.Null) throw new HttpRequestException("交易暂不可用。");
        if (transaction.GetProperty("input").GetString() != AnchorAbi.Encode(commitment)
            || transaction.GetProperty("blockHash").GetString() != hash)
            throw new ChainMismatchException("交易载荷与承诺不一致。");
        var row = await ReadAnchorAsync(commitment.DatasetId, commitment.DatasetCommitId, ct);
        if (!row.StartsWith("0x" + AnchorAbi.Fields(commitment), StringComparison.Ordinal)
            || !row.EndsWith(AnchorAbi.Word(1), StringComparison.Ordinal))
            throw new ChainMismatchException("链上锚定与冻结承诺不一致。");
        var topics = new[] { "0x"+Sha3Keccack.Current.CalculateHash(AnchorAbi.Event),
            ReleaseCommitment.Bytes32(commitment.DatasetId),ReleaseCommitment.Bytes32(commitment.DatasetCommitId),
            "0x"+AnchorAbi.Address(commitment.Publisher) };
        var events = await RpcAsync("eth_getLogs", ct, new
        {
            address = Root.ContractAddress,
            fromBlock = $"0x{Root.DeploymentBlock:x}",
            toBlock = $"0x{height:x}",
            topics
        });
        if (events.GetArrayLength() != 1) throw new ChainMismatchException("未定位到唯一发布事件。");
        var expected = "0x" + commitment.ManifestDigest + commitment.MerkleRoot + commitment.Digest() +
            AnchorAbi.Word(commitment.FileCount) + AnchorAbi.Word(commitment.ManifestSchemaVersion == "4.0" ? 1024 : 768) +
            AnchorAbi.Word(commitment.MerkleSchemaVersion == "2.0" ? 512 : 256) + Sha3Keccack.Current.CalculateHash(commitment.CanonicalizationScheme);
        if (events[0].GetProperty("data").GetString() != expected)
            throw new ChainMismatchException("发布事件字段不一致。");
        return new(height, hash, txHash);
    }

    public void Dispose() => _http.Dispose();
}
