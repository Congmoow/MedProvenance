using System.Diagnostics;
using System.Text.Json;
using System.Text.Json.Serialization;
using Dapper;
using MedProvenance.Diagnostics;
using MedProvenance.Infrastructure;
using MedProvenance.Infrastructure.Options;
using Microsoft.Extensions.Options;
using Npgsql;

namespace MedProvenance.Competition;

internal sealed class Attempt
{
    [JsonIgnore] public Barrier? Gate;
    [JsonIgnore] public long CasStart;
    public int CasCalls { get; set; }
    public long CasNs { get; set; }
    public long CopyNs { get; set; }
    public long PrepareNs { get; set; }
    public long FinalNs { get; set; }
    public int StaleAtCas { get; set; }
    public long ElapsedNs { get; set; }
}

internal sealed class Result(int number, int lane)
{
    public int Number { get; } = number;
    public int Lane { get; } = lane;
    public long ElapsedNs { get; set; }
    public int StaleDuringPreparation { get; set; }
    public string ResultCode { get; set; } = "IN_PROGRESS";
    public List<Attempt> Attempts { get; } = [];
}

internal static class Program
{
    internal static AsyncLocal<Attempt?> TrialContext = new();
    internal static long Elapsed(long start) => (long)((Stopwatch.GetTimestamp() - start) * (1e9 / Stopwatch.Frequency));

    private static ActivityListener Listen()
    {
        var listener = new ActivityListener
        {
            ShouldListenTo = source => source.Name == "MedProvenance.Operations",
            Sample = (ref ActivityCreationOptions<ActivityContext> options) => ActivitySamplingResult.AllData,
            ActivityStarted = activity =>
            {
                if (TrialContext.Value is not { } row || activity.OperationName != nameof(Operation.RefCompare)) return;
                // 屏障只存在于实验进程。先汇集已写齐成员的首次请求，再单独计时最终 CAS。
                if (row.Gate != null && !row.Gate.SignalAndWait(TimeSpan.FromMinutes(10)))
                    throw new TimeoutException("同步竞争未到齐");
                row.CasStart = Stopwatch.GetTimestamp();
                row.CasCalls++;
            },
            ActivityStopped = activity =>
            {
                if (TrialContext.Value is not { } row) return;
                switch (activity.OperationName)
                {
                    case nameof(Operation.RefCompare):
                        row.CasNs += Elapsed(row.CasStart);
                        if (activity.Status == ActivityStatusCode.Error) row.StaleAtCas++;
                        break;
                    case nameof(Operation.MemberCopy): row.CopyNs += activity.Duration.Ticks * 100; break;
                    case nameof(Operation.VersionPrepare): row.PrepareNs += activity.Duration.Ticks * 100; break;
                    case nameof(Operation.VersionFinalize): row.FinalNs += activity.Duration.Ticks * 100; break;
                }
            }
        };
        ActivitySource.AddActivityListener(listener);
        return listener;
    }

    private static async Task<(long SampledNs, int Polls)> Monitor(NpgsqlConnection sql, CancellationToken ct)
    {
        long total = 0, last = Stopwatch.GetTimestamp();
        int polls = 0;
        while (!ct.IsCancellationRequested)
        {
            int waiting = await sql.ExecuteScalarAsync<int>("""
                SELECT count(*)::integer FROM pg_stat_activity
                WHERE datname=current_database() AND application_name='mvm-study' AND wait_event_type='Lock'
                """);
            total += Elapsed(last) * waiting;
            last = Stopwatch.GetTimestamp();
            polls++;
            await Task.Delay(20);
        }
        return (total, polls);
    }

    private static async Task<object> Run(Config cfg)
    {
        ThreadPool.GetMinThreads(out var threads, out var io);
        ThreadPool.SetMinThreads(Math.Max(threads, 48), io);
        if (cfg.Jobs > 100 || cfg.N < 100 || cfg.N % 100 != 0 || cfg.W < 1 || cfg.W > 16 || (cfg.Sync && cfg.Jobs != cfg.W))
            throw new InvalidOperationException("无效工作负载");
        var home = Path.GetFullPath(cfg.Directory);
        if (!Directory.Exists(home) || Directory.EnumerateFileSystemEntries(home).Any())
            throw new InvalidOperationException("工作目录不为空");
        var settings = new NpgsqlConnectionStringBuilder
        {
            Host = "127.0.0.1",
            Port = cfg.Port,
            Database = "mvm",
            Username = "mvm_app",
            Password = Environment.GetEnvironmentVariable("MVM_STUDY_APP_PASSWORD") ?? throw new InvalidOperationException(),
            CommandTimeout = 1200,
            Timeout = 30,
            MaxPoolSize = 64,
            SearchPath = "mvm,pg_catalog",
            ApplicationName = "mvm-study",
            IncludeErrorDetail = false
        };
        DefaultTypeMap.MatchNamesWithUnderscores = true;
        var factory = new RuntimeConnections(Options.Create(new DatabaseOptions { ConnectionString = settings.ConnectionString }));
        var storage = new TrialStorage(home);
        var job = new Workload(cfg, factory, storage);
        using var listener = Listen();
        await using var sql = new NpgsqlConnection(settings.ConnectionString);
        await sql.OpenAsync();
        if (await sql.ExecuteScalarAsync<int>("SELECT count(*) FROM datasets") != 0)
            throw new InvalidOperationException("测量只面向独立空库");
        var start = Stopwatch.GetTimestamp();
        await job.Prepare();
        var preparation = Elapsed(start);
        var before = await sql.ExecuteScalarAsync<long>("SELECT pg_database_size(current_database())");
        string lsn = await sql.ExecuteScalarAsync<string>("SELECT pg_current_wal_insert_lsn()::text") ?? throw new InvalidDataException();
        var attempted = storage.AttemptedBytes;
        var saved = storage.StoredBytes;
        var read = storage.ReadBytes;
        var rows = new Result[cfg.Jobs];
        using var watch = new CancellationTokenSource();
        await using var sampler = new NpgsqlConnection(settings.ConnectionString);
        await sampler.OpenAsync();
        var monitoring = Monitor(sampler, watch.Token);
        using var process = Process.GetCurrentProcess();
        var cpu = process.TotalProcessorTime;
        var wall = Stopwatch.GetTimestamp();
        try
        {
            if (cfg.Sync)
            {
                using var gate = new Barrier(cfg.W);
                var tasks = Enumerable.Range(0, cfg.W).Select(i => Task.Run(async () =>
                {
                    try { rows[i] = await job.Submit(i, gate); }
                    catch { gate.RemoveParticipant(); throw; }
                })).ToArray();
                await Task.WhenAll(tasks);
            }
            else
            {
                int number = -1;
                await Task.WhenAll(Enumerable.Range(0, cfg.W).Select(async _ =>
                {
                    while (true)
                    {
                        int next = Interlocked.Increment(ref number);
                        if (next >= cfg.Jobs) break;
                        rows[next] = await job.Submit(next, null);
                    }
                }));
            }
        }
        finally { watch.Cancel(); }
        var elapsed = Elapsed(wall);
        process.Refresh();
        var cpuNs = (process.TotalProcessorTime - cpu).Ticks * 100;
        var (sampled, polls) = await monitoring;
        var wal = await sql.ExecuteScalarAsync<long>("SELECT pg_wal_lsn_diff(pg_current_wal_insert_lsn(),CAST(@lsn AS pg_lsn))::bigint", new { lsn });
        var after = await sql.ExecuteScalarAsync<long>("SELECT pg_database_size(current_database())");
        var successes = rows.Count(r => r.ResultCode == "COMMITTED");
        var attempts = rows.Sum(row => row.Attempts.Count);
        var comparisons = rows.Sum(r => r.Attempts.Sum(x => x.CasCalls));
        var stale = rows.Sum(r => r.Attempts.Sum(x => x.StaleAtCas));
        var committed = await sql.ExecuteScalarAsync<int>("SELECT count(*)-1 FROM dataset_commits");
        var count = await sql.ExecuteScalarAsync<long>("SELECT (SELECT count(*) FROM commit_items)+(SELECT count(*) FROM manifest_entries)");
        var unique = await sql.ExecuteScalarAsync<int>("SELECT count(distinct message) FROM changesets WHERE message LIKE 'logical-%'");
        if (committed != successes || unique != successes || count != (successes + 1) * cfg.N * 2L ||
           comparisons != stale + successes || rows.Any(x => x.ResultCode == "IN_PROGRESS"))
            throw new InvalidDataException("提交、物化行数、CAS 与逻辑请求不一致。");
        if (cfg.Sync && (comparisons != cfg.W || successes != Math.Min(cfg.W, cfg.Refs)))
            throw new InvalidDataException("首轮竞争未复现同基准条件。");
        return new
        {
            setup_ns = preparation,
            elapsed_ns = elapsed,
            client_cpu_ns = cpuNs,
            peak_bytes = process.PeakWorkingSet64,
            attempted_store_bytes = storage.AttemptedBytes - attempted,
            persisted_store_bytes = storage.StoredBytes - saved,
            read_store_bytes = storage.ReadBytes - read,
            wal_bytes = wal,
            db_growth_bytes = after - before,
            sampled_lock_ns = sampled,
            lock_polls = polls,
            successes,
            attempts,
            cas_calls = comparisons,
            stale_at_cas = stale,
            attempts_materialized = rows.Sum(x => x.Attempts.Count(a => a.CopyNs != 0)),
            committed_member_rows = count - 2L * cfg.N,
            successful_per_second = successes * 1e9 / elapsed,
            rows
        };
    }

    public static async Task<int> Main()
    {
        try
        {
            var cfg = JsonSerializer.Deserialize<Config>(await Console.In.ReadToEndAsync()) ?? throw new ArgumentException();
            var result = await Run(cfg);
            Console.WriteLine(JsonSerializer.Serialize(result, new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower }));
            return 0;
        }
        catch (Exception error)
        {
            var frame = new StackTrace(error, true).GetFrames().FirstOrDefault(f => f.GetMethod()?.DeclaringType?.Assembly == typeof(Program).Assembly);
            Console.Error.WriteLine($"并发试验失败 {error.GetType().Name} {(error as PostgresException)?.SqlState} {frame?.GetFileLineNumber()}");
            return 1;
        }
        finally { NpgsqlConnection.ClearAllPools(); }
    }
}
