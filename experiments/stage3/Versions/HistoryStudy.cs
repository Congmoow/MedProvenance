using System.Text.Json;
using MedProvenance.Infrastructure;
using MedProvenance.Protocol;

namespace MedProvenance.Versions;

internal static class HistoryStudy
{
    private sealed record Material(string File, IndexRow Index);

    private static HistoryPayload Check(Material saved)
    {
        var raw = Measure.Load(saved.File);
        var digest = ProtocolConstants.Sha256Hex(raw);
        var row = saved.Index;
        Measure.Check(row.BuilderVersion == HistoryPayload.Builder && digest == row.PayloadDigest &&
            row.Identity(digest, row.ParentIndexDigest) == row.IndexDigest, "父索引身份不一致");
        var payload = JsonSerializer.Deserialize<HistoryPayload>(raw, CanonicalJson.Options)!;
        Measure.Check(payload.ParentIndexDigest == row.ParentIndexDigest && payload.CommitId == row.CommitId,
            "历史链引用不一致");
        return payload;
    }

    private static Material Build(VersionTrial trial, EvidenceNode node, string kind, string file, Material? parent)
    {
        if (parent != null) _ = Check(parent);
        var raw = trial.Read(node.ChangesetDigest);
        var delta = JsonSerializer.Deserialize<Changeset>(raw, CanonicalJson.Options)!;
        Measure.Check(delta.ParentCommitId == parent?.Index.CommitId && delta.ParentManifestDigest == parent?.Index.SourceManifestDigest,
            "变更集父承诺失配");
        var prior = parent?.Index.IndexDigest;
        var payload = HistoryPayload.Build(node.CommitId, kind, prior, delta.Items);
        var bytes = CanonicalJson.Bytes(payload);
        var digest = ProtocolConstants.Sha256Hex(bytes);
        var row = new IndexRow(Guid.NewGuid(), trial.Dataset, node.CommitId, kind, node.ManifestDigest, node.ChangesetDigest,
            null, HistoryPayload.Builder, prior, digest, null, "READY", null, null);
        row = row with { IndexDigest = row.Identity(digest, prior) };
        Measure.Write(file, bytes);
        return new(file, row);
    }

    private static List<Material> Extend(VersionTrial trial, List<EvidenceNode> nodes, string kind, string dir,
        IEnumerable<Material> prefix, int n)
    {
        var chain = prefix.ToList();
        for (int i = chain.Count; i < n; i++)
            chain.Add(Build(trial, nodes[i], kind, Path.Combine(dir, i + ".json"), chain.LastOrDefault()));
        return chain;
    }

    private static (string Digest, long[] Times, int Events) Query(List<Material> chain, string kind, string[] queries)
    {
        var history = new Dictionary<string, List<(Guid Commit, HistoryEvent Change)>>(StringComparer.Ordinal);
        string? parent = null;
        int count = 0;
        foreach (var saved in chain)
        {
            var payload = Check(saved);
            Measure.Check(payload.ParentIndexDigest == parent, "索引父链缺失");
            foreach (var change in payload.Events)
            {
                var key = kind == "OBJECT_HISTORY" ? change.ObjectId.ToString("D") : change.CaseId;
                if (!history.TryGetValue(key, out var list)) history[key] = list = [];
                list.Add((payload.CommitId, change));
                count++;
            }
            parent = saved.Index.IndexDigest;
        }
        var durations = new long[queries.Length];
        var all = new List<string>();
        int index = 0;
        foreach (var q in queries)
        {
            var before = Measure.Ticks();
            var events = history.GetValueOrDefault(q) ?? [];
            // 以物化的查询答复计时，含删除及跨病例移动的完整顺序。
            var json = CanonicalJson.Bytes(events.Select(pair => new { pair.Commit, pair.Change }));
            durations[index++] = Measure.Ns(before);
            all.Add(ProtocolConstants.Sha256Hex(json));
        }
        return (CanonicalJson.Digest(all), durations, count);
    }

    internal static List<object> MeasureIndexes(VersionTrial trial, List<EvidenceNode> nodes, List<Change[]> expected, string home)
    {
        var rows = new List<object>();
        foreach (var kind in new[] { "OBJECT_HISTORY", "CASE_HISTORY" })
        {
            var branch = Path.Combine(home, kind);
            string Folder(string id) => Directory.CreateDirectory(Path.Combine(branch, id)).FullName;
            List<Material> full = [], resume = [], warm = [], previous = [];
            var baseline = Measure.Time(kind + "_full", () => full = Extend(trial, nodes, kind, Folder("full"), [], nodes.Count));
            var init = Measure.Time(kind + "_init", () => previous = Extend(trial, nodes, kind, Folder("init"), [], nodes.Count - 1));
            var incremental = Measure.Time(kind + "_warm", () => warm = Extend(trial, nodes, kind, Folder("warm"), previous, nodes.Count));
            var restart = Measure.Time(kind + "_cold", () =>
            {
                var prefix = previous.Take(previous.Count / 2).ToArray();
                foreach (var prior in prefix) _ = Check(prior);
                resume = Extend(trial, nodes, kind, Folder("cold"), prefix, nodes.Count);
            });
            foreach (var candidate in new[] { warm, resume })
            {
                Measure.Check(full.Select(x => x.Index.IndexDigest).SequenceEqual(candidate.Select(x => x.Index.IndexDigest))
                    && full.Select(x => x.Index.PayloadDigest).SequenceEqual(candidate.Select(x => x.Index.PayloadDigest)),
                    "全量与增量索引不一致");
            }
            var keys = expected[0].Select(x => kind == "OBJECT_HISTORY" ? x.ObjectId.ToString("D") : x.AfterState!.CaseId)
                .Distinct().ToArray();
            var random = new Random(12345);
            var wanted = Enumerable.Range(0, 100).Select(i => i % 20 == 0 ? "absent" : keys[random.Next(keys.Length)]).ToArray();
            string? answer = null;
            List<object> results = [];
            foreach (var (name, route) in new[] { ("full", full), ("warm", warm), ("cold", resume) })
            {
                (string Digest, long[] Times, int Events) outcome = default;
                var cost = Measure.Time(kind + "_load_query_" + name, () => outcome = Query(route, kind, wanted));
                answer ??= outcome.Digest;
                Measure.Check(outcome.Digest == answer, "历史查询结果不一致");
                int expectedCount = expected.Sum(batch => batch.Sum(e => kind == "CASE_HISTORY" && e.BeforeState != null &&
                    e.AfterState != null && e.BeforeState.CaseId != e.AfterState.CaseId ? 2 : 1));
                Measure.Check(expectedCount == outcome.Events, "事件数量与变更记录不符");
                results.Add(new
                {
                    mode = name,
                    elapsed_ns = cost.WallNs,
                    query_ns = outcome.Times,
                    events = outcome.Events,
                    query_digest = outcome.Digest
                });
            }
            rows.Add(new
            {
                kind,
                baseline,
                init,
                incremental,
                restart,
                queries = results,
                payload_digest = full[^1].Index.PayloadDigest,
                index_digest = full[^1].Index.IndexDigest
            });
        }
        return rows;
    }
}
