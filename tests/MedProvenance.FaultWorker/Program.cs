using MedProvenance.Application.Abstractions;
using MedProvenance.Diagnostics;
using MedProvenance.Infrastructure;
using MedProvenance.Worker;

var builder = WorkerHost.Create(args);
if (!builder.Environment.IsEnvironment("Test")) throw new InvalidOperationException("故障适配器仅在 Test 环境运行。");
using var diagnostics = PlatformTrace.Enable(PlatformService.Worker);
var marker = Environment.GetEnvironmentVariable("MVM_TEST_FAULT_DIR") ?? throw new InvalidOperationException();
builder.Services.AddSingleton<IObjectStoragePort>(sp => new TestReads(sp.GetRequiredService<ObjectStorage>(), marker));
using var host = builder.Build();
await host.RunAsync();

// 仅改变指定测试请求读回的副本。正式 Worker 没有此装饰器，MinIO 的版本化原文保持不变。
internal sealed class TestReads(ObjectStorage source, string marker) : IObjectStoragePort
{
    public Task<StoredBlob> PutAsync(Stream stream, string sha256, string mediaType, CancellationToken ct)
    {
        if (File.Exists(Path.Combine(marker, sha256 + ".observe-writes")))
            File.WriteAllText(Path.Combine(marker, sha256 + ".written"), "1");
        return source.PutAsync(stream, sha256, mediaType, ct);
    }

    public async Task CopyAsync(StoredBlob blob, Stream output, CancellationToken ct)
    {
        if (File.Exists(Path.Combine(marker, blob.Sha256 + ".missing"))) throw new FileNotFoundException();
        if (File.Exists(Path.Combine(marker, blob.Sha256 + ".denied"))) throw new UnauthorizedAccessException();
        if (File.Exists(Path.Combine(marker, blob.Sha256 + ".offline"))) throw new HttpRequestException();
        await source.CopyAsync(blob, output, ct);
        if (File.Exists(Path.Combine(marker, blob.Sha256 + ".short")))
        {
            if (output.Length == 0) throw new InvalidDataException();
            output.SetLength(output.Length - 1);
            output.Position = output.Length;
        }
        if (File.Exists(Path.Combine(marker, blob.Sha256 + ".changed")))
        {
            output.Position = 0;
            int first = output.ReadByte();
            if (first < 0) throw new InvalidDataException();
            output.Position = 0;
            output.WriteByte((byte)(first ^ 1));
            output.Position = output.Length;
            await File.WriteAllTextAsync(Path.Combine(marker, blob.Sha256 + ".observed"), "1", ct);
        }
    }
}
