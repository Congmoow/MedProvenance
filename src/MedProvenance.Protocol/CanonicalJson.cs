using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace MedProvenance.Protocol;

public sealed class ProtocolException(string code) : Exception(code)
{
    public string Code { get; } = code;
}

public static class CanonicalJson
{
    public static readonly JsonSerializerOptions Options = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow,
        AllowDuplicateProperties = false,
        RespectRequiredConstructorParameters = true,
        RespectNullableAnnotations = true
    };
    private static readonly UTF8Encoding Utf8 = new(false, true);

    public static T Decode<T>(string json) =>
        JsonSerializer.Deserialize<T>(json, Options) ?? throw new ProtocolException("INVALID_JSON_TYPE");

    public static byte[] Bytes<T>(T obj)
    {
        var value = obj is JsonElement element ? element : JsonSerializer.SerializeToElement(obj, Options);
        var output = new StringBuilder();
        Append(value, output);
        return Utf8.GetBytes(output.ToString());
    }

    public static string Text<T>(T obj) => Utf8.GetString(Bytes(obj));
    public static string Digest<T>(T obj) => ProtocolConstants.Sha256Hex(Bytes(obj));

    private static void Append(JsonElement node, StringBuilder text)
    {
        switch (node.ValueKind)
        {
            case JsonValueKind.Object:
                text.Append('{');
                string? previous = null;
                foreach (var prop in node.EnumerateObject().OrderBy(p => p.Name, StringComparer.Ordinal))
                {
                    if (previous == prop.Name) throw new ProtocolException("DUPLICATE_KEY");
                    if (previous != null) text.Append(',');
                    Quote(prop.Name, text);
                    text.Append(':');
                    Append(prop.Value, text);
                    previous = prop.Name;
                }
                text.Append('}');
                break;
            case JsonValueKind.Array:
                text.Append('[');
                var first = true;
                foreach (var item in node.EnumerateArray())
                {
                    if (!first) text.Append(',');
                    first = false;
                    Append(item, text);
                }
                text.Append(']');
                break;
            case JsonValueKind.String:
                Quote(node.GetString()!, text);
                break;
            case JsonValueKind.Number:
                if (!node.TryGetInt64(out var n) || n is < -ProtocolConstants.MaxSafeInteger or > ProtocolConstants.MaxSafeInteger)
                    throw new ProtocolException("UNSAFE_INTEGER");
                text.Append(n.ToString(CultureInfo.InvariantCulture));
                break;
            case JsonValueKind.True: text.Append("true"); break;
            case JsonValueKind.False: text.Append("false"); break;
            case JsonValueKind.Null: text.Append("null"); break;
            default: throw new ProtocolException("INVALID_JSON_TYPE");
        }
    }

    // JCS 要求代理对按 UTF-16 排序、最少转义。普通 JSON 编码器还会转义非 ASCII 字符。
    private static void Quote(string value, StringBuilder text)
    {
        text.Append('"');
        foreach (var c in value)
        {
            switch (c)
            {
                case '"': text.Append("\\\""); break;
                case '\\': text.Append("\\\\"); break;
                case '\b': text.Append("\\b"); break;
                case '\f': text.Append("\\f"); break;
                case '\n': text.Append("\\n"); break;
                case '\r': text.Append("\\r"); break;
                case '\t': text.Append("\\t"); break;
                case < ' ': text.Append("\\u").Append(((int)c).ToString("x4", CultureInfo.InvariantCulture)); break;
                default: text.Append(c); break;
            }
        }
        text.Append('"');
    }
}
