using System.Globalization;
using System.Text.Json;
using static MedProvenance.Protocol.ProtocolValidation;

namespace MedProvenance.Protocol;

public sealed record Change(Guid ObjectId, string ChangeType, ObjectState? BeforeState, ObjectState? AfterState)
{
    public static string Classify(ObjectState? before, ObjectState? after)
    {
        if (before == null) return after == null ? "UNCHANGED" : "ADDED";
        if (after == null) return "DELETED";
        Require(before.ObjectId == after.ObjectId, "OBJECT_ID_MISMATCH");
        var moved = before.RelativePath != after.RelativePath;
        var modified = !Equal(before with { RelativePath = after.RelativePath }, after);
        return (moved, modified) switch
        {
            (true, true) => "MOVED_AND_MODIFIED",
            (true, false) => "MOVED",
            (false, true) => "MODIFIED",
            _ => "UNCHANGED"
        };
    }

    public static bool Equal(ObjectState? a, ObjectState? b) =>
        a == null || b == null ? a == b :
        (a with { MetadataSnapshot = b.MetadataSnapshot }) == b &&
        JsonElement.DeepEquals(a.MetadataSnapshot, b.MetadataSnapshot);

    public static Change[] Diff(IReadOnlyDictionary<Guid, ObjectState> before, IReadOnlyDictionary<Guid, ObjectState> after)
    {
        var changes = new List<Change>();
        foreach (var id in before.Keys.Union(after.Keys).Order())
        {
            var left = before.GetValueOrDefault(id);
            var right = after.GetValueOrDefault(id);
            var kind = Classify(left, right);
            if (kind != "UNCHANGED") changes.Add(new(id, kind, left, right));
        }
        return changes.ToArray();
    }
}

public sealed record Changeset(string ChangesetSchemaVersion, Guid DatasetId, Guid? ParentCommitId,
    string? ParentManifestDigest, Guid AuthorId, string AuthoredAt, string Message,
    Guid? RestoredFromCommitId, string? RestoredFromManifestDigest, Change[] Items)
{
    public const string TimeFormat = "yyyy-MM-dd'T'HH:mm:ss.fff'Z'";

    public Dictionary<Guid, ObjectState> Replay(IReadOnlyDictionary<Guid, ObjectState> parent)
    {
        Require(ChangesetSchemaVersion == "1.0" && DatasetId != Guid.Empty && AuthorId != Guid.Empty
                && Message != null, "INVALID_CHANGESET_SCHEMA");
        Pair(ParentCommitId, ParentManifestDigest);
        Pair(RestoredFromCommitId, RestoredFromManifestDigest);
        Require(DateTime.TryParseExact(AuthoredAt, TimeFormat, CultureInfo.InvariantCulture,
            DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out _), "INVALID_TIMESTAMP");
        Require(ParentCommitId != null || parent.Count == 0, "PARENT_MISMATCH");
        Require(Items.Length != 0 || ParentCommitId == null || RestoredFromCommitId != null, "EMPTY_CHANGESET");
        var result = new Dictionary<Guid, ObjectState>(parent);
        Guid previous = default;
        foreach (var item in Items)
        {
            Require(item.ObjectId.CompareTo(previous) > 0, "INVALID_CHANGE_ORDER");
            previous = item.ObjectId;
            Require((item.BeforeState == null || item.BeforeState.ObjectId == item.ObjectId)
                && (item.AfterState == null || item.AfterState.ObjectId == item.ObjectId), "OBJECT_ID_MISMATCH");
            Require(Change.Equal(parent.GetValueOrDefault(item.ObjectId), item.BeforeState), "BEFORE_STATE_MISMATCH");
            Require(item.ChangeType != "UNCHANGED" && item.ChangeType == Change.Classify(item.BeforeState, item.AfterState),
                "INVALID_CHANGE_TYPE");
            if (item.AfterState == null) result.Remove(item.ObjectId);
            else result[item.ObjectId] = item.AfterState;
        }
        // 所有变更应用完才校验，支持同批次交换路径和更新标注目标。
        ObjectState.ValidateSnapshot(result.Values);
        return result;
    }
}
