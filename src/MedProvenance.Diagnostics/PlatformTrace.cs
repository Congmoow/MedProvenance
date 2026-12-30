using System.Diagnostics;
using System.Text.Json;
using OpenTelemetry;
using OpenTelemetry.Trace;

namespace MedProvenance.Diagnostics;

public enum PlatformService { Api, Worker, Signer, Cache, Study }
public enum Operation
{
    Request, SqlRead, SqlWrite, SqlTransaction, ContentRead, ContentWrite, Digest, QueueWait,
    Signing, SignerRequest, ChainRpc, VersionPrepare, VersionFinalize, MemberCopy, RefCompare,
    ReleaseCheck, ReleaseSend, ReleaseConfirm, EvidenceReplay, CacheRead
}

public static class PlatformTrace
{
    private static readonly ActivitySource Source = new("MedProvenance.Operations");

    // 不自动采集 HTTP 地址、SQL 原文、请求体、主机名或用户身份。
    public static TracerProvider? Enable(PlatformService service, string? directory = null)
    {
        directory ??= Environment.GetEnvironmentVariable("MVM_OTEL_DIRECTORY");
        if (string.IsNullOrWhiteSpace(directory)) return null;
        if (!Path.IsPathFullyQualified(directory)) throw new ArgumentException("观测输出目录须为绝对路径。");
        var target = Directory.CreateDirectory(directory);
        var output = Path.Combine(target.FullName, $"{service}-{Environment.ProcessId}-{Guid.NewGuid():N}.jsonl");
        return Sdk.CreateTracerProviderBuilder().AddSource(Source.Name)
            .SetSampler(new AlwaysOnSampler())
            .AddProcessor(new SimpleActivityExportProcessor(new RestrictedExport(service, output)))
            .Build();
    }

    public static Activity? Start(Operation step) => Source.HasListeners() ? Source.StartActivity(step.ToString()) : null;

    public static async Task<T> Track<T>(Operation step, Func<Task<T>> action)
    {
        using var span = Start(step);
        try { return await action(); }
        catch { span?.SetStatus(ActivityStatusCode.Error); throw; }
    }

    public static async Task Track(Operation step, Func<Task> action)
    {
        using var span = Start(step);
        try { await action(); }
        catch { span?.SetStatus(ActivityStatusCode.Error); throw; }
    }

    public static void Delay(DateTime scheduled, DateTime started)
    {
        if (!Source.HasListeners() || started < scheduled) return;
        using var span = Source.StartActivity(nameof(Operation.QueueWait), ActivityKind.Internal,
            default(ActivityContext), tags: null, links: null, startTime: new DateTimeOffset(scheduled.ToUniversalTime()));
        span?.SetEndTime(started.ToUniversalTime());
    }

    private sealed class RestrictedExport(PlatformService service, string output) : BaseExporter<Activity>
    {
        private readonly StreamWriter _writer = new(new FileStream(output, FileMode.CreateNew, FileAccess.Write,
            FileShare.ReadWrite | FileShare.Delete), new System.Text.UTF8Encoding(false))
        { AutoFlush = true };
        private int _reported;
        public override ExportResult Export(in Batch<Activity> batch)
        {
            try
            {
                lock (_writer)
                {
                    foreach (var span in batch)
                    {
                        if (!Enum.TryParse<Operation>(span.OperationName, out var op) || !Enum.IsDefined(op)) continue;
                        _writer.WriteLine(JsonSerializer.Serialize(new
                        {
                            service = service.ToString(),
                            operation = op.ToString(),
                            started_utc = span.StartTimeUtc,
                            duration_ns = span.Duration.Ticks * 100,
                            error = span.Status == ActivityStatusCode.Error
                        }));
                    }
                }
                return ExportResult.Success;
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ObjectDisposedException)
            {
                if (Interlocked.Exchange(ref _reported, 1) == 0) Console.Error.WriteLine("本地观测文件暂不可写。");
                return ExportResult.Failure;
            }
        }
        protected override void Dispose(bool disposing)
        {
            if (disposing) lock (_writer) _writer.Dispose();
            base.Dispose(disposing);
        }
    }
}
