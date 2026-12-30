using System.Security.Cryptography;
using System.Text.Json;
using System.Text.Json.Serialization;
using MedProvenance.Protocol;

namespace MedProvenance.Application;

public sealed record NewWorkspace(Guid? TargetRefId = null, Guid? BaseCommitId = null);
public sealed record Workspace(Guid Id, Guid DatasetId, Guid TargetRefId, Guid? BaseCommitId, Guid OwnerId,
    string Status, long LockVersion, long BaseRefLockVersion, Guid? RestoredFromCommitId,
    DateTime CreatedAt, DateTime UpdatedAt);

public sealed record Edit(Guid ObjectId, ObjectState? AfterState, string ActorKind = "HUMAN",
    string SourceLayer = "default", JsonElement? ProvenanceMeta = null);

public sealed record EditRequest(long ExpectedWorkspaceLockVersion, Guid ObjectId, ObjectState? AfterState,
    string ActorKind = "HUMAN", string SourceLayer = "default", JsonElement? ProvenanceMeta = null);

public sealed record BatchEdit(long ExpectedWorkspaceLockVersion, Edit[] Items);

public sealed record WorkspaceChange(Guid Id, Guid WorkspaceId, Guid ObjectId, string ChangeType, long ChangeRevision,
    ObjectState? BeforeState, ObjectState? AfterState, string ActorKind, string SourceLayer,
    JsonElement ProvenanceMeta, long WorkspaceLockVersion);

public sealed record ChangePageItem(Guid Id, DateTime CreatedAt, string Value);
public sealed record ChangeFilter(string? ActorKind = null, string? SourceLayer = null, bool AllChanges = false)
{
    public void Validate()
    {
        if (AllChanges != (ActorKind == null && SourceLayer == null)
            || ActorKind is not (null or "HUMAN" or "QC_WORKER" or "AI_AGENT")
            || SourceLayer is not null && (string.IsNullOrWhiteSpace(SourceLayer) || SourceLayer.Length > 64))
            throw Errors.Invalid("请选择有效的变更来源或逻辑层，或仅指定全部净变更。");
    }
}
public sealed record BatchChanges(Guid WorkspaceId, long WorkspaceLockVersion, int RecordedCount, WorkspaceChange[] Items);
public sealed record Stage(long ExpectedWorkspaceLockVersion, Guid[]? ObjectIds = null,
    bool StageAll = false, string[]? SourceLayers = null,
    [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] ChangeFilter? ChangeFilter = null);
public sealed record Unstage(long ExpectedWorkspaceLockVersion, Guid[]? ObjectIds = null, bool UnstageAll = false,
    [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] ChangeFilter? ChangeFilter = null);
public sealed record Staged(Guid ObjectId, long SourceChangeRevision, ObjectState? BeforeState,
    ObjectState? StagedState, string StagedStateDigest, bool Selected)
{
    public Change AsChange() => new(ObjectId, Change.Classify(BeforeState, StagedState), BeforeState, StagedState);
}

public sealed record StagingIndex(Guid WorkspaceId, long WorkspaceLockVersion, string StagingDigest, Staged[] Items)
{
    // 逐项写入规范数组的分隔符与元素，避免为十万条目同时分配整个 JSON 树、字符串和 UTF-8 副本。
    public static string Digest(IEnumerable<Change> ordered)
    {
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        hash.AppendData("["u8);
        var first = true;
        foreach (var item in ordered)
        {
            if (!first) hash.AppendData(","u8);
            hash.AppendData(CanonicalJson.Bytes(item));
            first = false;
        }
        hash.AppendData("]"u8);
        return Convert.ToHexStringLower(hash.GetHashAndReset());
    }

    public Change[] Changes() => Items.Where(x => x.Selected).OrderBy(x => x.ObjectId).Select(x => x.AsChange()).ToArray();
}

public static class SnapshotRows
{
    public static async Task<Dictionary<Guid, ObjectState>> LoadAsync(PlatformSession db, Guid? commitId,
        Guid[]? selected = null)
    {
        if (commitId is null) return [];
        var rows = await db.ManyAsync<string>("""
            SELECT jsonb_build_object('object_state_schema_version','1.0','object_id',i.object_id,
                'case_id',i.case_id,'role',lower(i.role),'format',i.format,'relative_path',i.relative_path,
                'size_bytes',f.size_bytes,'sha256',f.sha256,'metadata_snapshot',i.metadata_snapshot)::text
            FROM commit_items i JOIN file_objects f ON f.id=i.file_object_id
            WHERE i.commit_id=@commitId AND (CAST(@selected AS uuid[]) IS NULL OR i.object_id=ANY(@selected))
            """, new { commitId, selected });
        return rows.Select(CanonicalJson.Decode<ObjectState>).ToDictionary(s => s.ObjectId);
    }

    private sealed record StagedRow(Guid ObjectId, long SourceChangeRevision, string? BeforeJson, string? StagedJson,
        string StagedStateDigest, bool Selected);

    public static async Task<StagingIndex> LoadStageAsync(PlatformSession db, Workspace ws)
    {
        var rows = await db.ManyAsync<StagedRow>("""
            SELECT object_id,source_change_revision,before_state_json::text AS before_json,
                   staged_state_json::text AS staged_json,staged_state_digest,selected
            FROM staging_items WHERE workspace_id=@id ORDER BY object_id
            """, new { ws.Id });
        static ObjectState? Parse(string? json) => json == null ? null : CanonicalJson.Decode<ObjectState>(json);
        var items = new Staged[rows.Count];
        for (var i = 0; i < rows.Count; i++)
        {
            var row = rows[i];
            var state = Parse(row.StagedJson);
            if (CanonicalJson.Digest(state) != row.StagedStateDigest)
                throw Errors.Conflict(Domain.ErrorCodes.ManifestMismatch);
            items[i] = new(row.ObjectId, row.SourceChangeRevision, Parse(row.BeforeJson), state,
                row.StagedStateDigest, row.Selected);
        }
        var changes = items.Where(x => x.Selected).Select(x => x.AsChange());
        return new(ws.Id, ws.LockVersion, StagingIndex.Digest(changes), items);
    }

    public static Dictionary<Guid, ObjectState> Apply(IReadOnlyDictionary<Guid, ObjectState> basis,
        IEnumerable<Change> changes)
    {
        var states = new Dictionary<Guid, ObjectState>(basis);
        foreach (var item in changes)
        {
            if (!Change.Equal(basis.GetValueOrDefault(item.ObjectId), item.BeforeState))
                throw Errors.Conflict(Domain.ErrorCodes.ObjectConflict);
            if (item.AfterState is null) states.Remove(item.ObjectId);
            else states[item.ObjectId] = item.AfterState;
        }
        return states;
    }
}
