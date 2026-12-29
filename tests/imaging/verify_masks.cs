#:project ../../src/MedProvenance.Imaging/MedProvenance.Imaging.csproj
#:property PublishAot=false
#:property JsonSerializerIsReflectionEnabledByDefault=true
using System.Security.Cryptography;
using System.Text.Json;
using MedProvenance.Imaging;

var summaries = new SortedDictionary<string, (int Cases, int NoReference, int Multiple, int Matched, int Errors)>();
while (Console.ReadLine() is { } line)
{
    using var json = JsonDocument.Parse(line);
    var row = json.RootElement;
    var group = row.GetProperty("group").GetString()!;
    if (group is not ("hcc-tace-seg" or "lidc-idri" or "lung-pet-ct-dx" or "prostatex" or "remind")) return 1;
    var count = summaries.GetValueOrDefault(group);
    count.Cases++;
    try
    {
        var expected = row.GetProperty("expected").GetString();
        if (!row.GetProperty("references").GetBoolean()) count.NoReference++;
        else if (expected == null) count.Multiple++;
        var layer = AlignedMask.Open(row.GetProperty("source").GetString()!, row.GetProperty("mask").GetString()!, 0);
        if (layer != null)
        {
            if (expected == null || row.GetProperty("frame").GetInt32() != layer.Frame || layer.Kind != "SEG")
                throw new InvalidDataException();
            var alpha = new byte[checked(layer.Width * layer.Height)];
            for (int i = 0; i < alpha.Length; i++) alpha[i] = layer.Pixels[i * 4 + 3] == 0 ? (byte)0 : (byte)1;
            if (Convert.ToHexStringLower(SHA256.HashData(alpha)) != expected) throw new InvalidDataException();
            count.Matched++;
        }
    }
    catch (Exception) { count.Errors++; }
    summaries[group] = count;
}
foreach (var (group, s) in summaries)
    Console.WriteLine($"{group} 样本 {s.Cases} 无直接来源 {s.NoReference} 多重 {s.Multiple} 一致 {s.Matched} 待复核 {s.Cases - s.Matched - s.Errors} 异常 {s.Errors}");
return summaries.Values.Any(v => v.Errors > 0) || summaries.Values.Sum(v => v.Matched) == 0 ? 1 : 0;
