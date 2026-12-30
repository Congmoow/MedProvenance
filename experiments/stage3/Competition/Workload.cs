using System.Diagnostics;
using System.Text;
using System.Text.Json;
using MedProvenance.Application;
using MedProvenance.Domain;
using MedProvenance.HashInterop;
using MedProvenance.Infrastructure;
using MedProvenance.Infrastructure.Options;
using MedProvenance.Protocol;
using Microsoft.Extensions.Options;
using Npgsql;
using static MedProvenance.Competition.Program;

namespace MedProvenance.Competition;

internal sealed record Config(int N, int W, int Jobs, int Refs, int Overlap, int Seed, bool Sync, int RetryLimit, int BaseDelayMs,
    int MaxDelayMs, int JitterMs, string Directory, int Port, int PathPadding = 0, int MetadataPadding = 0, int FileBytes = 16);

internal sealed class Session(RuntimeConnections factory, TrialStorage files) : IAsyncDisposable
{
    public PlatformSession Db { get; } = new(factory);
    public ContentStore Store => new(Db, files);
    public Workspaces Work => new(Db, Store, new ImportPolicy(true, new HashSet<string>()));
    public Branches Branch => new(Db, Work, new History(Db));
    public CommitRequests Requests => new(Db, Store, Work);
    public CommitProcessor Processor => new(Db, Store, Work, new ManagedStreamingHashEngine(), files, new History(Db));
    public ValueTask DisposeAsync() => Db.DisposeAsync();
}

internal sealed class Workload(Config cfg, RuntimeConnections factory, TrialStorage storage)
{
    private Guid _owner = Guid.CreateVersion7();
    private Guid _dataset;
    private readonly List<Guid> _refs = [];
    private Guid[] _order = [];
    private readonly int _delta = cfg.N / 100;

    private static Guid KeyFor(int i) => Guid.Parse($"018f2b1c-0000-7000-8000-{i:x12}");
    private static WriteKey Key(string method) => new("POST", "/study/" + method, Guid.NewGuid().ToString("N"));

    private JsonElement Attributes(int revision) => cfg.MetadataPadding == 0
        ? JsonSerializer.SerializeToElement(new { revision })
        : JsonSerializer.SerializeToElement(new { revision, note = new string('m', cfg.MetadataPadding) });

    private async Task<Session> User()
    {
        var session = new Session(factory, storage);
        try
        {
            await session.Db.ConnectWorkerAsync(default);
            await session.Db.BindJobOwnerAsync(_owner);
            return session;
        }
        catch { await session.DisposeAsync(); throw; }
    }

    private async Task<bool> Execute(Guid request, bool finish)
    {
        await using var worker = new Session(factory, storage);
        return await worker.Processor.ProcessAsync(request, finish, default);
    }

    public async Task Prepare()
    {
        if (cfg.PathPadding is < 0 or 1 or > 200 || cfg.MetadataPadding is < 0 or > 2048 || cfg.FileBytes is < 16 or > 8192)
            throw new ArgumentOutOfRangeException(nameof(cfg), "宽度对照参数越界。");
        // 默认值逐字节保留并发实验原负载。补充组只扩展下列三项指定字段。
        var prefix = cfg.PathPadding == 0 ? "" : new string('p', cfg.PathPadding - 1) + "/";
        await using var initial = new Session(factory, storage);
        await initial.Db.ConnectWorkerAsync(default);
        await initial.Db.ExecuteAsync("""
            INSERT INTO users(id,username,display_name,status,platform_role,created_at)
            VALUES(@owner,'study','本地实验','ACTIVE','DATA_STEWARD',now())
            """, new { owner = _owner });
        await using var session = await User();
        var db = session.Db;
        var dataset = await new Datasets(db).CreateAsync(Key("dataset"), new("合成并发试验", "MIXED"));
        _dataset = dataset.Id;
        var main = await session.Work.TargetAsync(_dataset, null);
        _refs.Add(main.Id);
        int cases = Math.Min(111, Math.Max(2, cfg.N / 100));
        var bodies = new string[cases];
        for (int c = 0; c < cases; c++)
        {
            var bytes = Encoding.UTF8.GetBytes($"synthetic-{c:D6}");
            if (cfg.FileBytes != bytes.Length) Array.Resize(ref bytes, cfg.FileBytes);
            string sha = ProtocolConstants.Sha256Hex(bytes);
            bodies[c] = sha;
            var stored = await storage.PutAsync(new MemoryStream(bytes), sha, "application/octet-stream", default);
            await db.TransactionAsync(async () =>
            {
                var file = await session.Store.RegisterAsync(stored, "application/octet-stream");
                await db.ExecuteAsync("""
                    INSERT INTO subjects(id,subject_code,source_system,deidentification_profile,created_at)
                    VALUES(@subject,@code,'STUDY','synthetic-test',now());
                    INSERT INTO dataset_subjects(dataset_id,subject_id,registered_by,created_at)
                    VALUES(@dataset,@subject,@owner,now());
                    INSERT INTO dataset_file_objects(dataset_id,file_object_id,uploaded_by,created_at)
                    VALUES(@dataset,@fileObjectId,@owner,now());
                    INSERT INTO data_objects(id,object_type,subject_id,stable_key,created_at)
                    SELECT ('018f2b1c-0000-7000-8000-'||lpad(to_hex(i),12,'0'))::uuid,
                      'OTHER',@subject,'synthetic-'||i,now()
                    FROM generate_series(@first,@n,@step) AS s(i)
                    """, new
                {
                    first = c + 1,
                    n = cfg.N,
                    step = cases,
                    subject = Guid.CreateVersion7(),
                    code = $"case-{c:D3}",
                    dataset = _dataset,
                    owner = _owner,
                    file.FileObjectId
                });
                return true;
            });
        }
        var meta = Attributes(0);
        var state = Enumerable.Range(1, cfg.N).Select(i => new ObjectState("1.0", KeyFor(i),
            $"case-{(i - 1) % cases:D3}", "other", "OTHER", $"files/{prefix}{i:D6}.bin",
            cfg.FileBytes, bodies[(i - 1) % cases], meta)).ToArray();
        var root = await session.Work.CreateAsync(_dataset, new(main.Id), Key("workspace"));
        // 根版本只作为同一初始条件，不在逻辑提交吞吐中计时。
        var ws = await db.TransactionAsync(() => session.Branch.PopulateWorkspaceAsync(root,
            state.Select(v => new Change(v.ObjectId, "ADDED", null, v)).ToArray(), "initial"));
        var job = await session.Requests.SubmitAsync(ws.Id, new("initial", ws.LockVersion), Key("commit"));
        if (!await Execute(job.Id, false) || !await Execute(job.Id, true)) throw new InvalidDataException("根版本提交失败");
        main = await session.Work.TargetAsync(_dataset, null);
        for (int j = 1; j < cfg.Refs; j++)
        {
            var work = await session.Branch.CreateAsync(_dataset, new(main.Id, main.TargetCommitId!.Value,
                $"WORK/concurrency-{j}", "竞争实验", main.TargetCommitId, main.LockVersion), Key("branch"));
            _refs.Add(work.Id);
        }
        var random = new Random(cfg.Seed);
        _order = state.Select(v => v.ObjectId).ToArray();
        random.Shuffle(_order);
    }

    public async Task<Result> Submit(int index, Barrier? gate)
    {
        var started = Stopwatch.GetTimestamp();
        int common = _delta * cfg.Overlap / 100;
        int unique = _delta - common;
        var ids = _order.Take(common).Concat(_order.Skip(common + unique * index).Take(unique)).ToArray();
        if (ids.Length != _delta) throw new InvalidDataException("请求工作集不足");
        var jitter = new Random(cfg.Seed + index);
        var row = new Result(index, index % _refs.Count);
        try
        {
            await using var session = await User();
            var ws = await session.Work.CreateAsync(_dataset, new(_refs[row.Lane]), Key("workspace"));
            var basis = await SnapshotRows.LoadAsync(session.Db, ws.BaseCommitId, ids);
            var values = ids.Select(id => new Edit(id, basis[id] with
            {
                MetadataSnapshot = Attributes(index + 1)
            })).ToArray();
            var edited = await session.Work.EditAsync(ws.Id, new(ws.LockVersion, values), Key("changes"));
            var stage = await session.Work.StageAsync(ws.Id, new(edited.WorkspaceLockVersion, StageAll: true), Key("stage"));
            var revision = stage.WorkspaceLockVersion;
            for (int attempt = 0; attempt <= cfg.RetryLimit; attempt++)
            {
                var observation = new Attempt { Gate = attempt == 0 ? gate : null };
                row.Attempts.Add(observation);
                TrialContext.Value = observation;
                var start = Stopwatch.GetTimestamp();
                try
                {
                    var job = await session.Requests.SubmitAsync(ws.Id, new($"logical-{index}", revision), Key("commit"));
                    if (await Execute(job.Id, false)) await Execute(job.Id, true);
                    var done = await session.Requests.GetAsync(job.Id);
                    if (done.Status == "COMMITTED")
                    {
                        row.ResultCode = "COMMITTED";
                        return row;
                    }
                    if (done.Status != "FAILED" || done.ErrorCode != ErrorCodes.RefMoved)
                        throw new InvalidOperationException(done.ErrorCode ?? "未定稿");
                }
                catch (MedProvenanceException ex) when (ex.Code == ErrorCodes.RefMoved) { }
                finally
                {
                    observation.ElapsedNs = Elapsed(start);
                    TrialContext.Value = null;
                }
                if (observation.CasCalls == 0) row.StaleDuringPreparation++;
                if (cfg.Sync) { row.ResultCode = "SYNC_MOVED"; return row; }
                if (attempt == cfg.RetryLimit) { row.ResultCode = "EXHAUSTED"; return row; }
                var delay = Math.Min(cfg.BaseDelayMs * (1 << attempt), cfg.MaxDelayMs) + jitter.Next(cfg.JitterMs + 1);
                await Task.Delay(delay);
                try
                {
                    var refresh = await session.Branch.RefreshAsync(ws.Id, new(revision), Key("refresh"));
                    revision = refresh.LockVersion;
                }
                catch (MedProvenanceException ex) when (ex.Code == ErrorCodes.ObjectConflict)
                {
                    row.ResultCode = "OBJECT_CONFLICT";
                    return row;
                }
            }
            throw new InvalidOperationException("无终态");
        }
        finally { row.ElapsedNs = Elapsed(started); }
    }
}
