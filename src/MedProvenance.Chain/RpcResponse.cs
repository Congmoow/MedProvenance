using System.Globalization;
using System.Text.Json;

namespace MedProvenance.Chain;

// 只传递调用方预先确定的操作名和原因，不透传节点响应、原文、请求参数或异常正文。
public sealed class ChainReadException(string operation, string reason)
    : HttpRequestException($"节点操作 {operation} 未完成（{reason}）。")
{
    public string Operation { get; } = operation;
}

internal static class RpcResponse
{
    internal static JsonElement Result(JsonElement data, string method)
    {
        if (data.ValueKind != JsonValueKind.Object || data.TryGetProperty("error", out _)
            || !data.TryGetProperty("jsonrpc", out var version) || version.ValueKind != JsonValueKind.String
            || version.GetString() != "2.0" || !data.TryGetProperty("id", out var id)
            || id.ValueKind != JsonValueKind.Number || !id.TryGetInt32(out var value) || value != 1
            || !data.TryGetProperty("result", out var result))
            throw new ChainReadException(method, "响应缺失或请求标识不符");

        bool valid = method switch
        {
            "eth_chainId" or "eth_blockNumber" or "eth_getTransactionCount" => Quantity(result),
            "net_version" => Text(result) && !result.GetString()!.AsSpan().ContainsAnyExcept("0123456789"),
            "eth_getCode" or "eth_call" => Hex(result),
            "qbft_getValidatorsByBlockNumber" => result.ValueKind == JsonValueKind.Array
                && result.EnumerateArray().All(address => Hex(address, 20)),
            "eth_getBlockByNumber" => HasHex(result, "hash", 32),
            // 交易未出块时允许未取得回执，不能把字段残缺的回执当作确认或链上冲突。
            "eth_getTransactionReceipt" => result.ValueKind == JsonValueKind.Null ||
                HasHex(result, "blockHash", 32) && HasHex(result, "transactionHash", 32)
                && HasHex(result, "from", 20) && HasHex(result, "to", 20)
                && result.TryGetProperty("blockNumber", out var height) && Quantity(height)
                && result.TryGetProperty("status", out var status) && Quantity(status),
            "eth_getTransactionByHash" => result.ValueKind == JsonValueKind.Null ||
                HasHex(result, "input") && result.TryGetProperty("blockHash", out var hash)
                && (hash.ValueKind == JsonValueKind.Null || Hex(hash, 32)),
            "eth_getLogs" => result.ValueKind == JsonValueKind.Array &&
                result.EnumerateArray().All(log => HasHex(log, "data")),
            "eth_sendRawTransaction" => Hex(result, 32),
            _ => true
        };
        return valid ? result : throw new ChainReadException(method, "结果为空、缺字段或格式无效");
    }

    private static bool Text(JsonElement value) =>
        value.ValueKind == JsonValueKind.String && !string.IsNullOrEmpty(value.GetString());

    private static bool HasHex(JsonElement item, string property, int? bytes = null) =>
        item.ValueKind == JsonValueKind.Object && item.TryGetProperty(property, out var value) && Hex(value, bytes);

    private static bool Hex(JsonElement value, int? bytes = null) =>
        value.ValueKind == JsonValueKind.String && value.GetString() is { } text
        && text.StartsWith("0x", StringComparison.Ordinal) && text.Length % 2 == 0
        && (bytes == null || text.Length == 2 + bytes * 2)
        && !text.AsSpan(2).ContainsAnyExcept("0123456789abcdefABCDEF");

    private static bool Quantity(JsonElement value) =>
        value.ValueKind == JsonValueKind.String && value.GetString() is { } text
        && text.StartsWith("0x", StringComparison.Ordinal)
        && text.Length is >= 3 and <= 18 && (text.Length == 3 || text[2] != '0')
        && long.TryParse(text.AsSpan(2), NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture, out var n)
        && n >= 0;
}
