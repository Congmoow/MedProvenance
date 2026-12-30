using System.Text.Json;
using MedProvenance.Protocol;

namespace MedProvenance.Versions;

internal static class Lookup
{
    private static long[] LookupTimes(IReadOnlyDictionary<Guid, ManifestEntry> index, Guid[] selected)
    {
        var result = new long[100];
        var values = new ManifestEntry[selected.Length];
        for (int i = 0; i < result.Length; i++)
        {
            var before = Measure.Ticks();
            for (int j = 0; j < selected.Length; j++) values[j] = index[selected[j]];
            result[i] = Measure.Ns(before);
            GC.KeepAlive(values);
        }
        return result;
    }

    internal static List<object> Compare(VersionTrial trial, Snapshot shot, FlatManifest flat, byte[] original, string home, int seed)
    {
        List<object> rows = [];
        var random = new Random(seed);
        var scattered = flat.Files.OrderBy(_ => random.Next()).ToArray();
        var concentrated = flat.Files.OrderBy(e => e.CaseId, StringComparer.Ordinal).ThenBy(e => e.ObjectId).ToArray();
        var flatDigest = ProtocolConstants.Sha256Hex(original);
        var baseline = Measure.Time("flat_full_verify", () =>
        {
            var raw = Measure.Load(Path.Combine(home, "flat-1"));
            var manifest = JsonSerializer.Deserialize<FlatManifest>(raw, CanonicalJson.Options)!;
            foreach (var member in manifest.Files) member.Validate();
            Measure.Check(CanonicalJson.Digest(manifest) == flatDigest && manifest.Files.SequenceEqual(flat.Files),
                "扁平原文校验失败");
            _ = MerkleTree.Root(manifest.Files);
        });
        var hierarchy = Measure.Time("case_full_verify", () =>
        {
            var top = JsonSerializer.Deserialize<Manifest>(trial.Read(shot.Digest), CanonicalJson.Options)!;
            Measure.Check(CanonicalJson.Digest(top) == shot.Digest && MerkleTree.Root(top.CaseShards, true) == shot.Root,
                "分片清单根不符");
            var entries = new List<ManifestEntry>();
            foreach (var c in top.CaseShards)
            {
                var shard = JsonSerializer.Deserialize<CaseShard>(trial.Read(c.CaseManifestDigest), CanonicalJson.Options)!;
                Measure.Check(CanonicalJson.Digest(shard) == c.CaseManifestDigest &&
                    MerkleTree.Root(shard.Entries) == c.CaseMerkleRoot, "分片原文校验失败");
                foreach (var member in shard.Entries) member.Validate();
                entries.AddRange(shard.Entries);
            }
            Measure.Check(entries.OrderBy(e => e.ObjectId).SequenceEqual(flat.Files), "清单未等价");
        });
        foreach (var q in new[] { 1, 10, 100 })
            foreach (var (scope, population) in new[] { ("random", scattered), ("case", concentrated) })
            {
                var sorted = population.Take(flat.Files.Length * q / 1000).OrderBy(e => e.ObjectId).ToArray();
                var size = CanonicalJson.Bytes(sorted).Length;
                var caseIds = sorted.Select(x => x.CaseId).ToHashSet(StringComparer.Ordinal);
                var ids = sorted.Select(x => x.ObjectId).ToArray();
                foreach (var mode in new[] { "flat", "shards" })
                {
                    byte[] bytes = [];
                    ManifestEntry[] members = [];
                    long lookup = 0, decode = 0, read = 0;
                    Dictionary<Guid, ManifestEntry> index = [];
                    var cost = Measure.Time("locate_" + mode, () =>
                    {
                        var start = Measure.Ticks();
                        if (mode == "flat")
                        {
                            var body = Measure.Load(Path.Combine(home, "flat-1"));
                            read += Measure.Ns(start);
                            start = Measure.Ticks();
                            var decoded = JsonSerializer.Deserialize<FlatManifest>(body, CanonicalJson.Options)!;
                            Measure.Check(ProtocolConstants.Sha256Hex(body) == flatDigest, "来源清单不符");
                            members = decoded.Files;
                            decode += Measure.Ns(start);
                        }
                        else
                        {
                            // 调用者已授权病例和对象，由事先固定的顶层身份核对相关分片。
                            var top = trial.Read(shot.Digest);
                            read += Measure.Ns(start);
                            start = Measure.Ticks();
                            var decoded = JsonSerializer.Deserialize<Manifest>(top, CanonicalJson.Options)!;
                            var selected = decoded.CaseShards.Where(c => caseIds.Contains(c.CaseId)).ToArray();
                            Measure.Check(MerkleTree.Root(decoded.CaseShards, true) == shot.Root, "顶层根不符");
                            decode += Measure.Ns(start);
                            var all = new List<ManifestEntry>();
                            foreach (var c in selected)
                            {
                                start = Measure.Ticks();
                                var raw = trial.Read(c.CaseManifestDigest);
                                read += Measure.Ns(start);
                                start = Measure.Ticks();
                                all.AddRange(JsonSerializer.Deserialize<CaseShard>(raw, CanonicalJson.Options)!.Entries);
                                decode += Measure.Ns(start);
                            }
                            members = all.ToArray();
                        }
                        start = Measure.Ticks();
                        foreach (var member in members) member.Validate();
                        decode += Measure.Ns(start);
                        start = Measure.Ticks();
                        index = members.ToDictionary(e => e.ObjectId);
                        var found = ids.Select(id => index[id]).ToArray();
                        lookup = Measure.Ns(start);
                        Measure.Check(found.SequenceEqual(sorted), "子集定位与已授权清单不一致");
                        bytes = CanonicalJson.Bytes(found);
                    });
                    var warm = LookupTimes(index, ids);
                    rows.Add(new
                    {
                        scope,
                        q_per_mille = q,
                        mode,
                        cases = caseIds.Count,
                        selected = sorted.Length,
                        selected_bytes = size,
                        read_ns = read,
                        decode_ns = decode,
                        lookup_ns = lookup,
                        cold_ns = cost.WallNs,
                        read_bytes = cost.ReadBytes,
                        warm_ns = warm,
                        verification_ns = mode == "flat" ? baseline.WallNs : hierarchy.WallNs,
                        selection_digest = ProtocolConstants.Sha256Hex(bytes)
                    });
                }
            }
        return rows;
    }

    internal static List<object> Proofs(Snapshot shot)
    {
        var rows = new List<object>();
        foreach (var shard in shot.Shards)
        {
            var entry = shard.Entries[0];
            var proof = shot.Prove(entry.ObjectId);
            var raw = CanonicalJson.Bytes(shard);
            var upper = CaseProof.From(proof);
            var start = Measure.Ticks();
            Measure.Check(proof.Verify(shot.Root), "成员路径错误");
            long member = Measure.Ns(start);
            start = Measure.Ticks();
            Measure.Check(upper.Verify(raw, shot.Root), "病例路径错误");
            long whole = Measure.Ns(start);
            rows.Add(new
            {
                case_size = shard.EntryCount,
                member_ns = member,
                case_ns = whole,
                lower_bytes = proof.CaseSiblings.Length * 32,
                upper_bytes = proof.DatasetSiblings.Length * 32,
                proof_bytes = CanonicalJson.Bytes(proof).Length,
                case_proof_bytes = CanonicalJson.Bytes(upper).Length,
                shard_bytes = raw.Length
            });
        }
        return rows;
    }
}
