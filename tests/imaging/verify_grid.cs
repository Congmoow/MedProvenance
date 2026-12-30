#:project ../../src/MedProvenance.Imaging/MedProvenance.Imaging.csproj
#:property PublishAot=false
#:property JsonSerializerIsReflectionEnabledByDefault=true
using System.Security.Cryptography;
using System.Text.Json;
using MedProvenance.Imaging;

int count = 0, accepted = 0, mismatch = 0, errors = 0;
while (Console.ReadLine() is { } line)
{
    count++;
    try
    {
        using var json = JsonDocument.Parse(line);
        var row = json.RootElement;
        var image = row.GetProperty("source").GetString()!;
        var mask = row.GetProperty("mask").GetString()!;
        var selected = row.GetProperty("segment");
        ushort? segment = selected.ValueKind == JsonValueKind.Number ? selected.GetUInt16() : null;
        var expected = row.GetProperty("expected").GetString();
        if (segment != null && AlignedMask.Open(image, mask, 0, null, true) != null)
            throw new InvalidDataException();
        var layer = AlignedMask.Open(image, mask, 0, segment, true);
        if (layer == null)
        {
            if (expected != null) mismatch++;
            continue;
        }
        var alpha = new byte[checked(layer.Width * layer.Height)];
        for (var i=0; i<alpha.Length; i++) alpha[i] = layer.Pixels[i*4+3] == 0 ? (byte)0 : (byte)1;
        if (layer.Kind != "SEG" || layer.Frame != row.GetProperty("frame").GetInt32()
            || Convert.ToHexStringLower(SHA256.HashData(alpha)) != expected)
            mismatch++;
        else accepted++;
    }
    catch (Exception) { errors++; }
}
Console.WriteLine($"GRID {count} {accepted} {mismatch} {errors}");
return errors == 0 && mismatch == 0 && accepted > 0 ? 0 : 1;
