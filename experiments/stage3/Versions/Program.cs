using System.Diagnostics;
using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using MedProvenance.Protocol;

namespace MedProvenance.Versions;

internal record Point(long WallNs, long CpuNs, long ReadBytes, long WriteBytes, long WorkingSet);
internal static class Measure
{
    private static readonly Process Current = Process.GetCurrentProcess();
    private static readonly Dictionary<string, List<Point>> Series = new();
    internal static long Ticks() => Stopwatch.GetTimestamp();
    internal static long Ns(long start) => (long)((Ticks() - start) * (1e9 / Stopwatch.Frequency));
    internal static long Read;
    internal static long Written;
    public static long Peak { get { Current.Refresh(); return Current.PeakWorkingSet64; } }
    public static byte[] Load(string path)
    {
        var bytes = File.ReadAllBytes(path);
        Read += bytes.Length;
        return bytes;
    }
    public static void Write(string path, ReadOnlySpan<byte> value)
    {
        using var stream = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None);
        stream.Write(value);
        Written += value.Length;
    }
    public static Point Time(string key, Action run)
    {
        var before = Current.TotalProcessorTime;
        var read = Read; var wrote = Written;
        var start = Ticks();
        run();
        var elapsed = Ns(start);
        Current.Refresh();
        var row = new Point(elapsed, (Current.TotalProcessorTime - before).Ticks * 100, Read - read, Written - wrote, Current.WorkingSet64);
        if (!Series.TryGetValue(key, out var samples)) Series[key] = samples = [];
        samples.Add(row);
        return row;
    }
    public static object Summary() => Series.ToDictionary(s => s.Key, s => new
    {
        count = s.Value.Count,
        wall_ns = s.Value.Sum(p => p.WallNs),
        cpu_ns = s.Value.Sum(p => p.CpuNs),
        read_bytes = s.Value.Sum(p => p.ReadBytes),
        write_bytes = s.Value.Sum(p => p.WriteBytes),
        max_sampled_rss = s.Value.Max(p => p.WorkingSet),
        samples_ns = s.Value.Select(p => p.WallNs).ToArray()
    });
    internal static void Check(bool condition, string reason)
    {
        if (!condition) throw new InvalidDataException(reason);
    }
}

internal sealed class VersionTrial(int n, int depth, int permille, int seed, string home, bool growth)
{
    public readonly Guid Dataset = Id(1, 1);
    private readonly Random _random = new(seed);
    private readonly Dictionary<string, byte[]> _content = [];
    private readonly HashSet<string> _publishedFiles = [];
    private readonly List<EvidenceNode> _nodes = [];
    private readonly HashSet<string> _objects = [];
    private int _next;
    private int _body;
    private int CaseCount => Math.Max(2, (n + 908) / 909);
    private const int FileSize = 128;
    private static Guid Id(int group, int ordinal) => Guid.Parse($"018f2b1c-{group:x4}-7000-8000-{ordinal:x12}");
    private static string Field(int index) => $"case-{index:D5}";
    private static JsonElement Meta(int revision) => JsonSerializer.SerializeToElement(new { revision });

    private string Body()
    {
        // 固定长度的合成体，前缀保证本轮内文件唯一。
        var data = new byte[FileSize];
        _random.NextBytes(data);
        BitConverter.TryWriteBytes(data.AsSpan(), ++_body);
        var sha = ProtocolConstants.Sha256Hex(data);
        _content.Add(sha, data);
        return sha;
    }

    private ObjectState Make()
    {
        var i = ++_next;
        var code = Field(i % CaseCount);
        return new("1.0", Id(2, i), code, "other", "OTHER", $"{code}/{i:D8}.bin", FileSize, Body(), Meta(0));
    }

    private Dictionary<Guid, ObjectState> Mutate(Dictionary<Guid, ObjectState> previous, int t, int delta)
    {
        var current = new Dictionary<Guid, ObjectState>(previous);
        if (t == 0)
        {
            for (int i = 0; i < n; i++) { var value = Make(); current.Add(value.ObjectId, value); }
            return current;
        }
        var keys = previous.Keys.Order().ToArray();
        for (var j = 0; j < delta; j++)
        {
            var offset = _random.Next(j, keys.Length);
            (keys[j], keys[offset]) = (keys[offset], keys[j]);
        }
        for (var j = 0; j < delta; j++)
        {
            var id = keys[j];
            var entry = current[id];
            var path = $"moved/{t}/{id:D}.bin";
            switch ((j + t - 1) % 6)
            {
                case 0: current[id] = entry with { Sha256 = Body() }; break;
                case 1: current[id] = entry with { RelativePath = path }; break;
                case 2: current[id] = entry with { MetadataSnapshot = Meta(t) }; break;
                case 3: current[id] = entry with { RelativePath = path, Sha256 = Body() }; break;
                case 4 when j + 1 < delta:
                    if (!growth) current.Remove(id);
                    else current[id] = entry with { Sha256 = Body() };
                    var next = Make();
                    current.Add(next.ObjectId, next);
                    j++;
                    break;
                default:
                    // 单个剩余位置用于跨病例变化，覆盖旧、新两个索引事件。
                    current[id] = entry with
                    {
                        CaseId = entry.CaseId == Field(0) ? Field(1) : Field(0),
                        RelativePath = path,
                        MetadataSnapshot = Meta(t)
                    };
                    break;
            }
        }
        return current;
    }

    private void Store(string digest, byte[] data)
    {
        Measure.Check(ProtocolConstants.Sha256Hex(data) == digest, "原文摘要不一致");
        if (_objects.Add(digest)) Measure.Write(Path.Combine(home, digest), data);
    }

    private void Pack(string name, ManifestEntry[] sorted)
    {
        // 连续文件仅测内容复制下限，避免把目录项数量差异混入 CAS 空间比较。
        var file = Path.Combine(home, name);
        using (var output = new FileStream(file, FileMode.CreateNew, FileAccess.Write, FileShare.None, 65536))
        {
            foreach (var entry in sorted) output.Write(_content[entry.Sha256]);
            Measure.Written += output.Length;
        }
        using var input = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.Read, 65536);
        Span<byte> bytes = stackalloc byte[FileSize];
        foreach (var entry in sorted)
        {
            input.ReadExactly(bytes);
            Measure.Check(ProtocolConstants.Sha256Hex(bytes) == entry.Sha256, "复制读回失败");
        }
        Measure.Read += input.Position;
    }

    public byte[] Read(string digest)
    {
        var bytes = Measure.Load(Path.Combine(home, digest));
        Measure.Check(ProtocolConstants.Sha256Hex(bytes) == digest, "读取证据摘要不符");
        return bytes;
    }

    public async Task<object> Run()
    {
        var changes = new List<Change[]>();
        Dictionary<Guid, ObjectState> previous = [];
        Snapshot? parent = null;
        var rows = new List<object>();
        var delta = n * permille / 1000;
        var paths = new List<object>();
        var queryRows = new List<object>();
        var counts = new List<int>();
        int changed = 0;
        for (int t = 0; t <= depth; t++)
        {
            var current = Mutate(previous, t, delta);
            counts.Add(current.Count);
            Change[] events = [];
            Measure.Time("diff", () => events = Change.Diff(previous, current));
            Measure.Check(events.Length == (t == 0 ? n : delta), "变化量偏离计划");
            if (t > 0) changed += events.Length;
            var commit = Id(3, t + 1);
            var next = new Changeset("1.0", Dataset, parent?.Manifest.CommitId, parent?.Digest, Id(4, 1),
                DateTime.UnixEpoch.AddSeconds(t).ToString(Changeset.TimeFormat, CultureInfo.InvariantCulture),
                "study", null, null, events);
            var changeset = CanonicalJson.Bytes(next);
            var changesetDigest = ProtocolConstants.Sha256Hex(changeset);
            ManifestEntry[] entries = [];
            Measure.Time("materialize", () => entries = ObjectState.ValidateSnapshot(current.Values));
            var fresh = entries.Where(e => _publishedFiles.Add(e.Sha256)).ToArray();
            var full = Measure.Time("file_copy", () => Pack("copy-" + t, entries));
            var cas = Measure.Time("file_cas", () => Pack("cas-" + t, fresh));
            Snapshot? shot = null;
            var build = Measure.Time(t == 0 ? "root" : "snapshot", () => shot = Snapshot.Build(Dataset, commit,
                next.ParentCommitId, next.ParentManifestDigest, changesetDigest, entries, parent));
            var version = shot!;
            var flat = new FlatManifest("3.0", "1.0", "RFC8785-JCS", Dataset, commit, next.ParentCommitId,
                next.ParentManifestDigest, changesetDigest, "SHA-256", entries);
            byte[] flatBytes = [];
            var flatTime = Measure.Time("flat_manifest", () =>
            {
                flatBytes = CanonicalJson.Bytes(flat);
                Measure.Write(Path.Combine(home, $"flat-{t}"), flatBytes);
            });
            var manifest = Measure.Time("shard_manifest", () =>
            {
                Store(version.Digest, CanonicalJson.Bytes(version.Manifest));
                for (int i = 0; i < version.Shards.Length; i++)
                {
                    var key = version.Manifest.CaseShards[i].CaseManifestDigest;
                    if (!_objects.Contains(key)) Store(key, CanonicalJson.Bytes(version.Shards[i]));
                }
            });
            Measure.Time("changeset_write", () => Store(changesetDigest, changeset));
            if (t == 1 && !growth && depth == 1)
            {
                queryRows = Lookup.Compare(this, version, flat, flatBytes, home, seed);
                paths = Lookup.Proofs(version);
            }
            rows.Add(new
            {
                t,
                members = current.Count,
                change_count = events.Length,
                added = events.Count(c => c.ChangeType == "ADDED"),
                deleted = events.Count(c => c.ChangeType == "DELETED"),
                full_bytes = full.WriteBytes,
                new_file_bytes = cas.WriteBytes,
                flat_bytes = flatTime.WriteBytes,
                shard_bytes = manifest.WriteBytes,
                changeset_bytes = changeset.Length,
                reused = version.ReusedCaseCount,
                rebuilt = version.Shards.Length - version.ReusedCaseCount,
                snapshot_ns = build.WallNs
            });
            _nodes.Add(new(commit, version.Digest, changesetDigest, next.ParentCommitId, next.ParentManifestDigest));
            changes.Add(events);
            parent = version;
            previous = current;
        }
        var last = parent!;
        var history = HistoryStudy.MeasureIndexes(this, _nodes, changes, home);
        var descriptor = new BundleDescriptor("1.0", "RFC8785-JCS", Dataset, last.Manifest.CommitId, last.Digest, _nodes.ToArray());
        var bundle = CanonicalJson.Bytes(descriptor);
        var bytes = 0L;
        var bundleCost = Measure.Time("bundle", () =>
        {
            Measure.Write(Path.Combine(home, "bundle.json"), bundle);
            foreach (var digest in _objects) bytes += Read(digest).Length;
        });
        var before = Measure.Ticks();
        var ioNs = 0L;
        var readBytes = 0L;
        using var proc = Process.GetCurrentProcess();
        var cpu = proc.TotalProcessorTime;
        var replay = await Evidence.ReplayAsync(descriptor, Dataset, descriptor.DatasetCommitId, last.Digest, key =>
        {
            var start = Measure.Ticks();
            Stream stream = File.OpenRead(Path.Combine(home, key));
            readBytes += stream.Length;
            ioNs += Measure.Ns(start);
            return Task.FromResult(stream);
        });
        var duration = Measure.Ns(before);
        proc.Refresh();
        var cpuNs = (proc.TotalProcessorTime - cpu).Ticks * 100;
        Measure.Check(replay.Snapshot.Root == last.Root && replay.Objects.SetEquals(_objects), "历史证据无法完整复核");
        var fileStart = Measure.Ticks();
        var bad = await Evidence.CheckFilesAsync(replay, entry => Task.FromResult<Stream>(new MemoryStream(_content[entry.Sha256], false)));
        Measure.Check(bad.Length == 0, "文件核对失败");
        var fileNs = Measure.Ns(fileStart);
        return new
        {
            n,
            depth,
            permille,
            seed,
            growth,
            n0 = counts[0],
            nt = counts[^1],
            mean_n = counts.Average(),
            bytes_per_object = FileSize,
            changed,
            versions = rows,
            index = history,
            proofs = paths,
            queries = queryRows,
            root = last.Root,
            digest = last.Digest,
            read_bytes = readBytes,
            replay_ns = duration,
            replay_cpu_ns = cpuNs,
            open_ns = ioNs,
            file_check_ns = fileNs,
            bundle_bytes = bytes + bundle.Length,
            bundle_ns = bundleCost.WallNs,
            totals = Measure.Summary(),
            peak_bytes = Measure.Peak
        };
    }
}

internal static class Program
{
    public static async Task<int> Main(string[] args)
    {
        try
        {
            if (args is ["ids", var mode])
            {
                var clock = DateTimeOffset.FromUnixTimeMilliseconds(1780000000000);
                var identities = Enumerable.Range(0, 1700).Select(i => mode switch
                {
                    "clock" => Guid.CreateVersion7(),
                    "tied" => Guid.CreateVersion7(clock),
                    "rollback" => Guid.CreateVersion7(clock.AddMilliseconds(-i)),
                    "sequential" => Guid.CreateVersion7(clock.AddMilliseconds(i)),
                    _ => throw new ArgumentException("未知生成方式")
                }).ToArray();
                Console.Write(JsonSerializer.Serialize(identities));
                return 0;
            }
            var cfg = JsonSerializer.Deserialize<JsonElement>(await Console.In.ReadToEndAsync());
            var output = cfg.GetProperty("dir").GetString()!;
            if (!Path.IsPathFullyQualified(output) || !Directory.Exists(output) || Directory.EnumerateFileSystemEntries(output).Any())
                throw new InvalidOperationException("测量目录应为本次新建的空目录");
            int Number(string key) => cfg.GetProperty(key).GetInt32();
            var trial = new VersionTrial(Number("n"), Number("depth"), Number("permille"), Number("seed"), output,
                cfg.GetProperty("growth").GetBoolean());
            var outcome = await trial.Run();
            Console.WriteLine(JsonSerializer.Serialize(outcome, new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower }));
            return 0;
        }
        catch (Exception e)
        {
            Console.Error.WriteLine($"{e.GetType().Name} {e.Message}");
            return 1;
        }
    }
}
