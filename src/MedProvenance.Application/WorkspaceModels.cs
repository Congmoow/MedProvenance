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

    public static async Task<StagingIndex> LoadStageAsync(PlatformSession db, Workspace ws)
    {
        var raw = await db.ManyAsync<string>("""
            SELECT jsonb_build_object('object_id',object_id,'source_change_revision',source_change_revision,
              'before_state',before_state_json,'staged_state',staged_state_json,
              'staged_state_digest',staged_state_digest,'selected',selected)::text
            FROM staging_items WHERE workspace_id=@id ORDER BY object_id
            """, new { ws.Id });
        var items = raw.Select(CanonicalJson.Decode<Staged>).ToArray();
        foreach (var item in items)
            if (CanonicalJson.Digest(item.StagedState) != item.StagedStateDigest)
                throw Errors.Conflict(Domain.ErrorCodes.ManifestMismatch);
        var changes = items.Where(x => x.Selected).Select(x => x.AsChange()).ToArray();
        return new(ws.Id, ws.LockVersion, CanonicalJson.Digest(changes), items);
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
