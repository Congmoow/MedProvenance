using System.Text.Json;
using MedProvenance.Domain;
using MedProvenance.Protocol;

namespace MedProvenance.Application;

public sealed record Partition(string Name, Guid[] ObjectIds);
public sealed record SplitInput(Guid CommitId, string ExpectedManifestDigest, Partition[] Splits, bool EnforcePixelDisjoint = true);
public sealed record SplitConflict(string Kind, string Key, string[] Splits, Guid[] ObjectIds);
public sealed record PartitionDigest(string Name, int ObjectCount, int CaseCount, string SubsetManifestDigest);
public sealed record SplitReport(Guid DatasetId, Guid CommitId, string ManifestDigest, bool Passed,
    PartitionDigest[] Partitions, SplitConflict[] Conflicts);

public static class SplitGuard
{
    public static string? Tag(ObjectState item)
    {
        if (!item.MetadataSnapshot.TryGetProperty("split_tag", out var tag)) return null;
        if (tag.ValueKind != JsonValueKind.String || string.IsNullOrWhiteSpace(tag.GetString())) throw Errors.Invalid();
        return tag.GetString();
    }

    public static SplitConflict[] Find(IEnumerable<(string Name, ObjectState State)> rows, bool checkContent = true)
    {
        var all = rows.ToArray();
        IEnumerable<SplitConflict> Conflicts(string kind, Func<ObjectState, string> key)
        {
            foreach (var group in all.GroupBy(pair => key(pair.State)))
            {
                var names = group.Select(x => x.Name).Distinct().Order(StringComparer.Ordinal).ToArray();
                if (names.Length > 1) yield return new(kind, group.Key, names, group.Select(x => x.State.ObjectId).Distinct().Order().ToArray());
            }
        }
        return Conflicts("SUBJECT_OVERLAP", s => s.CaseId)
            .Concat(checkContent ? Conflicts("PIXEL_SHA256_OVERLAP", s => s.Sha256) : []).ToArray();
    }

    public static SplitConflict[] Frozen(IEnumerable<ObjectState> states) =>
        Find(states.Select(s => (Tag: Tag(s), State: s)).Where(x => x.Tag != null).Select(x => (x.Tag!, x.State)));

    public static void Enforce(SplitConflict[] conflicts)
    {
        if (conflicts.Length > 0) throw new MedProvenanceException(ErrorCodes.SubjectSplitLeakage, 409,
            "同一病例或相同物理文件跨越互斥划分。", new
            {
                reason = string.Join(",", conflicts.Select(x => x.Kind).Distinct()),
                object_ids = conflicts.SelectMany(x => x.ObjectIds).Distinct().Take(20).ToArray()
            });
    }
}
