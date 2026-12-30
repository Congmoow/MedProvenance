using System.Diagnostics;
using System.IO.Pipelines;
using System.Runtime.Intrinsics.X86;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;

namespace MedProvenance.Measure;

internal static class Program
{
    internal static long Ns(long elapsed) => (long)Math.Round(elapsed * (1e9 / Stopwatch.Frequency));
    private sealed record Batch(string Algorithm, int Workers, string[] Paths);
    private sealed record Stamp(long Size, long IoNs, long HashNs, long TotalNs, string Digest);

    private static async Task<Stamp> ReadAsync(string file, bool sha, CancellationToken ct)
    {
        long start = Stopwatch.GetTimestamp(), compute = 0, total = 0;
        await using var stream = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.Read, 1,
            FileOptions.Asynchronous | FileOptions.SequentialScan);
        long io = Stopwatch.GetTimestamp() - start;
        var pipe = PipeReader.Create(stream, new StreamPipeReaderOptions(bufferSize: 65536, minimumReadSize: 65536, leaveOpen: true));
        using var standard = sha ? IncrementalHash.CreateHash(HashAlgorithmName.SHA256) : null;
        using var comparison = sha ? null : Blake3.Hasher.New();
        try
        {
            while (true)
            {
                var before = Stopwatch.GetTimestamp();
                var read = await pipe.ReadAsync(ct);
                io += Stopwatch.GetTimestamp() - before;
                var buffer = read.Buffer;
                before = Stopwatch.GetTimestamp();
                foreach (var part in buffer)
                {
                    if (sha) standard!.AppendData(part.Span);
                    else comparison!.Update(part.Span);
                }
                compute += Stopwatch.GetTimestamp() - before;
                total += buffer.Length;
                pipe.AdvanceTo(buffer.End);
                if (read.IsCompleted) break;
            }
        }
        finally { await pipe.CompleteAsync(); }
        var finalize = Stopwatch.GetTimestamp();
        var digest = sha ? standard!.GetHashAndReset() : comparison!.Finalize().AsSpan().ToArray();
        compute += Stopwatch.GetTimestamp() - finalize;
        return new(total, Ns(io), Ns(compute), Ns(Stopwatch.GetTimestamp() - start), Convert.ToHexStringLower(digest));
    }

    private static async Task RunAsync()
    {
        var job = await JsonSerializer.DeserializeAsync<Batch>(Console.OpenStandardInput()) ?? throw new InvalidDataException();
        if (job.Workers < 1 || job.Paths.Length == 0 || job.Algorithm is not ("SHA-256" or "BLAKE3"))
            throw new ArgumentException("测量条件无效。");
        var values = new Stamp[job.Paths.Length];
        using var process = Process.GetCurrentProcess();
        var baseline = process.TotalProcessorTime;
        var start = Stopwatch.GetTimestamp();
        await Parallel.ForEachAsync(Enumerable.Range(0, job.Paths.Length),
            new ParallelOptions { MaxDegreeOfParallelism = job.Workers },
            async (i, ct) => values[i] = await ReadAsync(job.Paths[i], job.Algorithm == "SHA-256", ct));
        var wall = Ns(Stopwatch.GetTimestamp() - start);
        process.Refresh();
        var cpu = (process.TotalProcessorTime - baseline).Ticks * 100;
        var peak = process.PeakWorkingSet64;
        await JsonSerializer.SerializeAsync(Console.OpenStandardOutput(), new { wall, cpu, peak, values });
    }

    public static async Task<int> Main(string[] args)
    {
        try
        {
            if (args is ["machine"])
            {
                bool? shaNi = X86Base.IsSupported ? (X86Base.CpuId(7, 0).Ebx & (1 << 29)) != 0 : null;
                Console.WriteLine(JsonSerializer.Serialize(new
                {
                    sha_ni = shaNi,
                    cpu_count = Environment.ProcessorCount,
                    os = RuntimeInformation.OSDescription,
                    arch = RuntimeInformation.ProcessArchitecture.ToString(),
                    dotnet = Environment.Version.ToString()
                }));
                return 0;
            }
            if (args is not ["hash"]) throw new ArgumentException();
            await RunAsync();
            return 0;
        }
        catch (Exception error)
        {
            // 路径含病例信息，命令行只报告故障类别。
            Console.Error.WriteLine("测量未完成，类别 " + error.GetType().Name);
            return 1;
        }
    }
}
