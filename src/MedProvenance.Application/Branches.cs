using System.Text.Json;
using MedProvenance.Domain;
using MedProvenance.Protocol;

namespace MedProvenance.Application;

public sealed record BranchInput(Guid SourceRefId, Guid BaseCommitId, string Name, string Purpose,
    Guid? ExpectedSourceHead = null, long? ExpectedSourceLockVersion = null);
public sealed record ArchiveInput(long ExpectedRefLockVersion);
public sealed record RestoreInput(Guid TargetRefId, Guid? ExpectedRefTarget, long ExpectedRefLockVersion);
public sealed record RefreshInput(long ExpectedWorkspaceLockVersion);

public sealed class Branches(PlatformSession db, Workspaces workspaces, History history)
{
    private sealed record BranchResult(string RequestDigest, Guid ResultRefId);
    private Task<bool> Includes(Guid dataset, Guid? head, Guid ancestor) =>
        db.RequiredAsync<bool>("""
            WITH RECURSIVE versions AS (
                SELECT id,parent_commit_id FROM dataset_commits WHERE id=@head AND dataset_id=@dataset
                UNION ALL
                SELECT c.id,c.parent_commit_id FROM dataset_commits c
                JOIN versions v ON c.id=v.parent_commit_id WHERE c.dataset_id=@dataset AND v.id<>@ancestor
            )
            SELECT EXISTS(SELECT 1 FROM versions WHERE id=@ancestor)
            """, new { dataset, head, ancestor });

    public async Task<List<DatasetRef>> ListAsync(Guid dataset, Position? after, int take, string? name, string? purpose, string? state)
    {
        await db.RequireDatasetAsync(dataset);
        if (state is not (null or "ACTIVE" or "ARCHIVED")) throw Errors.Invalid();
        return await db.ManyAsync<DatasetRef>("""
            SELECT * FROM dataset_refs WHERE dataset_id=@dataset AND kind='WORK'
              AND (CAST(@name AS text) IS NULL OR name=@name)
              AND (CAST(@purpose AS text) IS NULL OR purpose=@purpose)
              AND (CAST(@state AS text) IS NULL OR state=@state)
              AND (CAST(@at AS timestamptz) IS NULL OR (created_at,id)<(@at,@last))
            ORDER BY created_at DESC,id DESC LIMIT @take
            """, new { dataset, name, purpose, state, at = after?.CreatedAt, last = after?.Id, take });
    }

    public Task<DatasetRef> CreateAsync(Guid dataset, BranchInput input, WriteKey key) => db.TransactionAsync(async () =>
    {
        await db.RequireDatasetAsync(dataset, edit: true);
        if (string.IsNullOrWhiteSpace(input.Name) || input.Name.Length > 128 || input.Name == "main")
            throw new MedProvenanceException(ErrorCodes.BranchNameInvalid, 422, "分支名称无效。");
        if (string.IsNullOrWhiteSpace(input.Purpose) || input.ExpectedSourceLockVersion < 0)
            throw Errors.Invalid();
        var actor = db.User.Id;
        var digest = CanonicalJson.Digest(new
        {
            input.SourceRefId,
            input.BaseCommitId,
            input.Name,
            input.Purpose,
            author_id = actor,
            input.ExpectedSourceHead,
            input.ExpectedSourceLockVersion
        });
        await db.ExecuteAsync("SELECT pg_advisory_xact_lock(hashtextextended(@scope,3))",
            new { scope = $"{dataset:D}/{actor:D}/{key.Key}" });
        var prior = await db.OneAsync<BranchResult>("""
            SELECT request_digest,result_ref_id FROM branch_requests
            WHERE dataset_id=@dataset AND requested_by_user_id=@actor AND idempotency_key=@key
            """, new { dataset, actor, key.Key });
        if (prior != null)
        {
            if (prior.RequestDigest != digest) throw Errors.Conflict(ErrorCodes.IdempotencyKeyReused);
            return await db.RequiredAsync<DatasetRef>("SELECT * FROM dataset_refs WHERE id=@resultRefId", prior);
        }
        var source = await workspaces.TargetAsync(dataset, input.SourceRefId, true);
        if (source.TargetCommitId == null)
            throw new MedProvenanceException(ErrorCodes.BaseCommitNotReady, 422, "来源分支还没有已提交版本。");
        if ((input.ExpectedSourceHead != null && input.ExpectedSourceHead != source.TargetCommitId) ||
            (input.ExpectedSourceLockVersion != null && input.ExpectedSourceLockVersion != source.LockVersion))
            throw Errors.Conflict(ErrorCodes.SourceRefMoved);
        if (!await Includes(dataset, source.TargetCommitId, input.BaseCommitId))
            throw new MedProvenanceException(ErrorCodes.SourceCommitNotReachable, 422, "基点不在来源历史中。");
        var basis = await history.ReadAsync(dataset, input.BaseCommitId);
        var args = new
        {
            id = Guid.CreateVersion7(),
            dataset,
            input.Name,
            input.BaseCommitId,
            actor,
            basis.ManifestDigest,
            input.SourceRefId,
            source.TargetCommitId,
            source.LockVersion,
            input.Purpose,
            key.Key,
            digest,
            request = Guid.CreateVersion7()
        };
        var row = await db.OneAsync<DatasetRef>("""
            INSERT INTO dataset_refs(id,dataset_id,name,target_commit_id,updated_by,lock_version,updated_at,
              kind,state,fork_commit_id,fork_manifest_digest,origin_ref_id,origin_head_commit_id,origin_ref_lock_version,
              purpose,created_by,created_at)
            VALUES (@id,@dataset,@name,@baseCommitId,@actor,0,now(),'WORK','ACTIVE',@baseCommitId,
              @manifestDigest,@sourceRefId,@targetCommitId,@lockVersion,@purpose,@actor,now())
            ON CONFLICT(dataset_id,name) DO NOTHING RETURNING *
            """, args) ?? throw Errors.Conflict(ErrorCodes.BranchNameExists);
        await db.ExecuteAsync("""
            INSERT INTO branch_requests(id,dataset_id,requested_by_user_id,idempotency_key,request_digest,
                source_ref_id,base_commit_id,result_ref_id,branch_name,purpose,status,created_at,updated_at)
            VALUES(@request,@dataset,@actor,@key,@digest,@sourceRefId,@baseCommitId,@id,@name,@purpose,'COMMITTED',now(),now())
            """, args);
        await db.AuditAsync("BRANCH_CREATED", "REF", row.Id, new { dataset_id = dataset });
        return row;
    });

    public Task<DatasetRef> ArchiveAsync(Guid dataset, Guid id, ArchiveInput input, WriteKey key) =>
        db.WriteAsync(key, input, 200, async () =>
        {
            var branch = await db.OneAsync<DatasetRef>("SELECT * FROM dataset_refs WHERE id=@id AND dataset_id=@dataset FOR UPDATE",
                new { id, dataset }) ?? throw Errors.Hidden();
            if (branch.Kind == "MAIN") throw Errors.Conflict(ErrorCodes.MainArchiveForbidden);
            if (branch.State != "ACTIVE") throw Errors.Conflict(ErrorCodes.BranchArchived);
            if (branch.LockVersion != input.ExpectedRefLockVersion) throw Errors.Conflict(ErrorCodes.RefMoved);
            var result = await db.RequiredAsync<DatasetRef>("""
                UPDATE dataset_refs SET state='ARCHIVED',updated_by=@actor,archived_by=@actor,
                  archived_at=now(),updated_at=now(),lock_version=lock_version+1 WHERE id=@id RETURNING *
                """, new { id, actor = db.User.Id });
            await db.AuditAsync("BRANCH_ARCHIVED", "REF", id);
            return result;
        }, () => db.RequireDatasetAsync(dataset, edit: true));

    public Task<Workspace> RestoreAsync(Guid dataset, Guid source, RestoreInput input, WriteKey key) =>
        db.WriteAsync(key, input, 201, async () =>
        {
            var branch = await workspaces.TargetAsync(dataset, input.TargetRefId, true);
            if (branch.TargetCommitId != input.ExpectedRefTarget || branch.LockVersion != input.ExpectedRefLockVersion)
                throw Errors.Conflict(ErrorCodes.RefMoved);
            if (!await Includes(dataset, branch.TargetCommitId, source) ||
                branch.ForkCommitId is { } fork && !await Includes(dataset, source, fork))
                throw new MedProvenanceException(ErrorCodes.RestoreOutsideBranchHistory, 422, "恢复来源超出本分支历史。");
            var old = await SnapshotRows.LoadAsync(db, branch.TargetCommitId);
            var target = await SnapshotRows.LoadAsync(db, source);
            ObjectState.ValidateSnapshot(target.Values);
            var ws = await workspaces.InsertAsync(branch, source);
            return await PopulateWorkspaceAsync(ws, Change.Diff(old, target), "restore");
        }, () => db.RequireDatasetAsync(dataset, edit: true));

    public async Task<Workspace> PopulateWorkspaceAsync(Workspace ws, Change[] changes, string layer)
    {
        var meta = JsonSerializer.SerializeToElement(new { });
        foreach (var chunk in changes.Chunk(1000))
        {
            var edits = chunk.Select(change => new WorkspaceChange(Guid.CreateVersion7(), ws.Id, change.ObjectId,
                change.ChangeType, 1, change.BeforeState, change.AfterState, "HUMAN", layer, meta, 1)).ToArray();
            await workspaces.SaveChangesAsync(edits);
            var items = edits.Select(e => new { change_id = e.Id, digest = CanonicalJson.Digest(e.AfterState) });
            await db.ExecuteAsync("""
                INSERT INTO staging_items(workspace_id,object_id,change_id,source_change_revision,
                    before_state_json,staged_state_json,staged_state_digest,selected,created_at)
                SELECT c.workspace_id,c.object_id,c.id,1,c.before_state_json,c.after_state_json,x.digest,true,now()
                FROM workspace_changes c JOIN jsonb_to_recordset(CAST(@items AS jsonb))
                    x(change_id uuid,digest text) ON c.id=x.change_id WHERE c.workspace_id=@id
                """, new { ws.Id, items = ContractJson.Encode(items) });
        }
        return await db.RequiredAsync<Workspace>("""
            UPDATE workspaces SET lock_version=1,updated_at=now() WHERE id=@id RETURNING *
            """, new { ws.Id });
    }

    public Task<Workspace> RefreshAsync(Guid id, RefreshInput input, WriteKey key) =>
        db.WriteAsync(key, input, 200, async () =>
        {
            var ws = await workspaces.GetAsync(id, true, true);
            Workspaces.CheckOpen(ws, input.ExpectedWorkspaceLockVersion);
            if (ws.RestoredFromCommitId != null) throw Errors.Conflict(ErrorCodes.RestoreRestartRequired);
            var head = await workspaces.TargetAsync(ws.DatasetId, ws.TargetRefId, true);
            var edits = (await db.ManyAsync<string>("""
                SELECT jsonb_build_object('object_id',object_id,'change_type',change_type,
                   'before_state',before_state_json,'after_state',after_state_json)::text
                FROM workspace_changes WHERE workspace_id=@id
                """, new { id })).Select(CanonicalJson.Decode<Change>).ToArray();
            // 旧基准仅用于逐项检测编辑冲突，新基准仍需全量校验路径、标注和暂存。
            var before = await SnapshotRows.LoadAsync(db, ws.BaseCommitId, edits.Select(x => x.ObjectId).ToArray());
            var after = await SnapshotRows.LoadAsync(db, head.TargetCommitId);
            var staged = await SnapshotRows.LoadStageAsync(db, ws);
            foreach (var item in edits)
                if (!Change.Equal(before.GetValueOrDefault(item.ObjectId), after.GetValueOrDefault(item.ObjectId)))
                    throw Errors.Conflict(ErrorCodes.ObjectConflict);
            ObjectState.ValidateSnapshot(SnapshotRows.Apply(after, edits).Values);
            ObjectState.ValidateSnapshot(SnapshotRows.Apply(after, staged.Changes()).Values);
            var result = await db.RequiredAsync<Workspace>("""
                UPDATE workspaces SET base_commit_id=@targetCommitId,base_ref_lock_version=@lockVersion,
                    lock_version=lock_version+1,updated_at=now() WHERE id=@id RETURNING *
                """, new { id, head.TargetCommitId, head.LockVersion });
            await db.AuditAsync("WORKSPACE_REFRESHED", "WORKSPACE", id);
            return result;
        }, () => workspaces.GetAsync(id, true));
}
