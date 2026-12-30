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

    // 仅在只读请求取得有效响应之前遇到连接中断时重试一次，两次共用原超时。
    // 广播、RPC 业务错误、有效冲突、取消和已返回的空结果均不在这里重试。
    private async Task<JsonElement> SendRpcAsync(string method, CancellationToken ct, object[] args)
    {
        var canRetry = method is "eth_chainId" or "net_version" or "eth_getBlockByNumber" or "eth_getCode"
            or "qbft_getValidatorsByBlockNumber" or "eth_call" or "eth_getTransactionReceipt"
            or "eth_getTransactionByHash" or "eth_getLogs";
        using var budget = CancellationTokenSource.CreateLinkedTokenSource(ct);
        budget.CancelAfter(Deployment.Timeout);
        try
        {
            try { return await ReadResponseAsync(method, budget.Token, args); }
            catch (Exception ex) when (canRetry && !budget.IsCancellationRequested && Interrupted(ex))
            {
                await Task.Delay(50, budget.Token);
                return await ReadResponseAsync(method, budget.Token, args);
            }
        }
        catch (ChainReadException) { throw; }
        catch (OperationCanceledException) when (!ct.IsCancellationRequested)
        {
            throw new ChainReadException(method, "请求超时");
        }
        catch (HttpRequestException ex)
        {
            throw new ChainReadException(method, ex.StatusCode is { } status
                ? $"HTTP {(int)status}" : $"传输失败 {ex.HttpRequestError}");
        }
        catch (JsonException) { throw new ChainReadException(method, "响应不是有效的 JSON"); }
        catch (IOException) { throw new ChainReadException(method, "响应读取中断"); }
    }

    private static bool Interrupted(Exception ex) => ex is
        HttpRequestException { StatusCode: null, HttpRequestError: HttpRequestError.ConnectionError
            or HttpRequestError.ResponseEnded }
        or HttpRequestException { StatusCode: null, InnerException: IOException }
        or HttpIOException { HttpRequestError: HttpRequestError.ResponseEnded };

    private async Task<JsonElement> ReadResponseAsync(string method, CancellationToken ct, object[] args)
    {
        using var result = await _http.PostAsJsonAsync(Deployment.Rpc,
            new { jsonrpc = "2.0", id = 1, method, @params = args }, ct);
        result.EnsureSuccessStatusCode();
        var data = await result.Content.ReadFromJsonAsync<JsonElement>(cancellationToken: ct);
        return RpcResponse.Result(data, method);
    }

    public static long Number(string? v) => v != null && v.StartsWith("0x", StringComparison.Ordinal)
        ? Convert.ToInt64(v[2..], 16) : throw new InvalidDataException("区块高度格式无效。");

    private async Task<string?> BlockHash(long height, CancellationToken ct)
    {
        var block = await RpcAsync("eth_getBlockByNumber", ct, $"0x{height:x}", false);
        return block.GetProperty("hash").GetString();
    }

    private async Task<string> CallAsync(string data, CancellationToken ct) =>
        (await RpcAsync("eth_call", ct, new { to = Root.ContractAddress, data }, "latest")).GetString()!;

    public async Task CheckAsync(CancellationToken ct)
    {
        if (Number((await RpcAsync("eth_chainId", ct)).GetString()).ToString(CultureInfo.InvariantCulture) != Root.ChainId
            || (await RpcAsync("net_version", ct)).GetString() != Root.NetworkId
            || await BlockHash(0, ct) != Root.GenesisBlockHash
            || await BlockHash(Root.CheckpointBlock, ct) != Root.CheckpointHash)
            throw new ChainMismatchException("链身份或检查点不符。");
        var code = (await RpcAsync("eth_getCode", ct, Root.ContractAddress, "latest")).GetString()!;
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
        if (transaction.ValueKind == JsonValueKind.Null || transaction.GetProperty("blockHash").ValueKind == JsonValueKind.Null)
            throw new ChainReadException("eth_getTransactionByHash", "交易暂不可用");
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
