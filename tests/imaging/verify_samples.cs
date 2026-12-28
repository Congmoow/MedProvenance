#:project ../../src/MedProvenance.Imaging/MedProvenance.Imaging.csproj
#:property PublishAot=false
#:property JsonSerializerIsReflectionEnabledByDefault=true
using System.Text.Json;
using MedProvenance.Imaging;

var kinds = new Dictionary<string,int>();
var failed = 0;
while (Console.ReadLine() is { } line)
{
    using var input = JsonDocument.Parse(line);
    var item = input.RootElement;
    var label = item.GetProperty("label").GetString();
    try
    {
        var path = item.GetProperty("path").GetString()!;
        using var stream = File.OpenRead(path);
        var header = await ImagingHeader.ReadAsync(stream, true, item.GetProperty("test_report").GetBoolean());
        if (header.SemanticDigest != item.GetProperty("digest").GetString())
        {
            var expected = item.GetProperty("semantic");
            foreach (var p in header.Semantic!.Value.EnumerateObject())
                if (!JsonElement.DeepEquals(p.Value, expected.GetProperty(p.Name)))
                    Console.WriteLine($"{label} 字段差异 {p.Name}");
            throw new InvalidDataException("跨语言语义摘要不一致。");
        }
        if (!item.GetProperty("render").GetBoolean()) continue;
        var preview = SlicePreview.Open(path);
        if (preview.Kind=="SR")
        {
            if (string.IsNullOrEmpty(preview.Outline)) throw new InvalidDataException("结构化报告缺少内容。");
        }
        else
        {
            if (preview.Width*preview.Height*4 != preview.Pixels.Length || preview.Pixels.Length==0)
                throw new InvalidDataException("显示缓冲区尺寸错误。");
            if (preview.FrameCount>1 && preview.Kind=="US")
            {
                var last=SlicePreview.Open(path,preview.FrameCount-1);
                if (preview.Pixels.SequenceEqual(last.Pixels)) throw new InvalidDataException("多帧播放错误。");
            }
            if (item.TryGetProperty("minimum",out var min) &&
                (Math.Abs(preview.Minimum!.Value - min.GetDouble()) > 1e-4 ||
                 Math.Abs(preview.Maximum!.Value - item.GetProperty("maximum").GetDouble()) > 1e-4))
                throw new InvalidDataException("强度缩放错误。");
        }
        kinds[preview.Kind]=kinds.GetValueOrDefault(preview.Kind)+1;
    }
    catch (Exception ex)
    {
        Console.WriteLine($"{label} {ex.GetType().Name} " +
            (ex is InvalidDataException ? ex.Message : "无法处理样本"));
        ++failed;
    }
}
Console.WriteLine(JsonSerializer.Serialize(kinds));
return failed==0 && kinds.Count>0 ? 0 : 1;
