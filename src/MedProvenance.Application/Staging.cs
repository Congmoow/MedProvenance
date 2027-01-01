using System.Text.Json;
using MedProvenance.Domain;
using MedProvenance.Protocol;

namespace MedProvenance.Application;

public sealed partial class Workspaces
{
    private sealed record CurrentEdit(Guid Id, Guid ObjectId, string? AfterJson,
        long ChangeRevision, string ChangeType);

    private static ObjectState? State(string? raw) => raw == null ? null : CanonicalJson.Decode<ObjectState>(raw);

    public Task<StagingIndex> ReadStageAsync(Guid id) => db.TransactionAsync(async () =>
        await SnapshotRows.LoadStageAsync(db, await GetAsync(id, locked: true)));

    public sealed record RetainedItem(Guid ObjectId, string CaseId, string RelativePath, long SourceChangeRevision,
        [property: System.Text.Json.Serialization.JsonIgnore] DateTime CreatedAt);

    // 净变更撤销后，暂存的旧修订仍会进入提交。只读取当时的路径，避免把后续编辑混入审阅。
    private const string Retained = """
        FROM staging_items s JOIN workspace_changes c
          ON c.workspace_id=s.workspace_id AND c.id=s.change_id AND c.object_id=s.object_id
        WHERE s.workspace_id=@id AND s.selected AND c.change_type='UNCHANGED'
        """;

    public Task<List<RetainedItem>> RetainedAsync(Workspace ws, Position? after, int take) =>
        db.ManyAsync<RetainedItem>($"""
            SELECT s.object_id,
                   coalesce(s.staged_state_json,s.before_state_json)->>'case_id' AS case_id,
                   coalesce(s.staged_state_json,s.before_state_json)->>'relative_path' AS relative_path,
                   s.source_change_revision,s.created_at
            {Retained}
              AND (CAST(@at AS timestamptz) IS NULL OR (s.created_at,s.object_id)<(@at,@last))
            ORDER BY s.created_at DESC,s.object_id DESC LIMIT @take
            """, new { ws.Id, at = after?.CreatedAt, last = after?.Id, take });

    public Task<StagingIndex> StageAsync(Guid id, Stage command, WriteKey key, bool undo = false) =>
        db.WriteAsync(key, command, 200, async () =>
        {
            var ws = await GetAsync(id, true, true);
            CheckOpen(ws, command.ExpectedWorkspaceLockVersion);
            if (ws.RestoredFromCommitId != null) throw Errors.Conflict(ErrorCodes.InvalidStateTransition);
            await TargetAsync(ws.DatasetId, ws.TargetRefId);
            var ids = command.ObjectIds ?? [];
            var layers = command.SourceLayers ?? [];
            var filter = command.ChangeFilter;
            filter?.Validate();
            if ((filter == null && !command.StageAll && ids.Length == 0 && layers.Length == 0) ||
                (filter != null && (command.StageAll || command.ObjectIds != null || command.SourceLayers != null)) ||
                command.ObjectIds is { Length: 0 or > 1000 } || command.SourceLayers is { Length: 0 or > 32 }
                || ids.Contains(Guid.Empty) || ids.Distinct().Count() != ids.Length ||
                layers.Any(l => string.IsNullOrWhiteSpace(l) || l.Length > 64) || layers.Distinct().Count() != layers.Length)
                throw Errors.Invalid();
            if (undo)
            {
                if (filter != null)
                {
                    await db.ExecuteAsync("""
                        DELETE FROM staging_items s USING workspace_changes c
                        WHERE s.workspace_id=c.workspace_id AND s.object_id=c.object_id AND

                        """ + NetChanges, new { id, actor = filter.ActorKind, layer = filter.SourceLayer });
                }
                else
                {
                    await db.ExecuteAsync("""
                        DELETE FROM staging_items WHERE workspace_id=@id AND (@all OR object_id=ANY(@ids))
                        """, new { id, all = command.StageAll, ids });
                }
            }
            else
            {
                const string legacy = "workspace_id=@id AND (@all OR object_id=ANY(@ids) OR source_layer=ANY(@layers))";
                var edits = await db.ManyAsync<CurrentEdit>("""
                    SELECT id,object_id,after_state_json::text AS after_json,
                        change_revision,change_type FROM workspace_changes c WHERE

                    """ + (filter == null ? legacy : NetChanges) + " ORDER BY object_id",
                    new { id, all = command.StageAll, ids, layers, actor = filter?.ActorKind, layer = filter?.SourceLayer });
                if (ids.Except(edits.Select(x => x.ObjectId)).Any()) throw Errors.Invalid("所选对象没有工作区修订。");
                var changed = edits.Where(row => row.ChangeType != "UNCHANGED").ToArray();
                var values = changed.Select(row => State(row.AfterJson)).ToArray();
                await ValidateFilesAsync(ws.DatasetId, values.OfType<ObjectState>().ToArray());

                var removed = edits.Where(row => row.ChangeType == "UNCHANGED").Select(row => row.ObjectId).ToArray();
                if (removed.Length != 0)
                    await db.ExecuteAsync("DELETE FROM staging_items WHERE workspace_id=@id AND object_id=ANY(@removed)",
                        new { id, removed });
                if (changed.Length != 0)
                {
                    // 工作区已加锁。只传修订身份与重新计算的摘要，原始状态在同一事务中从固定修订复制。
                    var written = await db.ExecuteAsync("""
                        INSERT INTO staging_items(workspace_id,object_id,change_id,source_change_revision,
                            before_state_json,staged_state_json,staged_state_digest,selected,created_at)
                        SELECT c.workspace_id,c.object_id,c.id,c.change_revision,c.before_state_json,
                            c.after_state_json,x.digest,true,now()
                        FROM unnest(@changeIds::uuid[],@revisions::bigint[],@digests::text[]) x(change_id,revision,digest)
                        JOIN workspace_changes c ON c.id=x.change_id AND c.change_revision=x.revision
                        WHERE c.workspace_id=@id AND c.change_type<>'UNCHANGED'
                        ON CONFLICT(workspace_id,object_id) DO UPDATE SET
                            source_change_revision=excluded.source_change_revision,before_state_json=excluded.before_state_json,
                            staged_state_json=excluded.staged_state_json,staged_state_digest=excluded.staged_state_digest,
                            selected=true,created_at=excluded.created_at
                        """, new
                    {
                        id,
                        changeIds = changed.Select(row => row.Id).ToArray(),
                        revisions = changed.Select(row => row.ChangeRevision).ToArray(),
                        digests = values.Select(state => CanonicalJson.Digest(state)).ToArray()
                    });
                    if (written != changed.Length) throw Errors.Conflict(ErrorCodes.WorkspaceMoved);
                }
            }
            var next = await NextRevisionAsync(ws, undo ? "STAGING_REMOVED" : "STAGING_UPDATED");
            return await SnapshotRows.LoadStageAsync(db, next);
        }, () => GetAsync(id, true));

    public Task<object> PreviewAsync(Guid id, bool includeSamples = false) => db.TransactionAsync<object>(async () =>
    {
        var ws = await GetAsync(id, locked: true);
        var stage = await SnapshotRows.LoadStageAsync(db, ws);
        var changes = stage.Changes();
        var original = await SnapshotRows.LoadAsync(db, ws.BaseCommitId);
        var states = SnapshotRows.Apply(original, changes);
        var errors = new List<object>();
        void Reject(string code, string message) =>
            errors.Add(new { code, message, request_id = db.RequestId });
        try
        {
            ObjectState.ValidateSnapshot(states.Values);
            if (changes.Length == 0 && ws.BaseCommitId != null && ws.RestoredFromCommitId == null)
                Reject(ErrorCodes.EmptyChangeset, "请先选择要提交的变化。");
        }
        catch (ProtocolException ex)
        {
            Reject(ErrorCodes.All.Contains(ex.Code) ? ex.Code : ErrorCodes.ValidationError, "请检查路径、标注目标及元数据。");
        }
        var files = await store.AuthorizedAsync(ws.DatasetId, states.Values.Select(x => x.Sha256).Distinct().ToArray());
        var blocked = files.Where(x => x.ContentStatus != "READY").Select(x => x.Sha256).ToHashSet();
        if (blocked.Count > 0) Reject(ErrorCodes.FileQuarantined, "候选快照引用了隔离文件。");
        var leakage = SplitGuard.Frozen(states.Values);
        if (leakage.Length > 0) Reject(ErrorCodes.SubjectSplitLeakage, "同一病例或相同文件出现在不同划分。");
        var (summary, guards, samples) = await ReviewAsync(ws, states, files.Select(f => f.FileObjectId).ToArray(), blocked, leakage);
        var branch = await db.RequiredAsync<DatasetRef>("SELECT * FROM dataset_refs WHERE id=@id", new { id = ws.TargetRefId });
        if (branch.State != "ACTIVE") Reject(ErrorCodes.BranchArchived, "目标分支已归档。");
        else if (branch.TargetCommitId != ws.BaseCommitId || branch.LockVersion != ws.BaseRefLockVersion)
            Reject(ErrorCodes.RefMoved, "目标分支已推进，请重新核对。");
        int Count(string kind) => changes.Count(x => x.ChangeType == kind);
        var preview = new
        {
            workspace_id = id,
            workspace_lock_version = ws.LockVersion,
            base_commit_id = ws.BaseCommitId,
            staging_digest = stage.StagingDigest,
            selected_object_count = changes.Length,
            result_entry_count = states.Count,
            added = Count("ADDED"),
            deleted = Count("DELETED"),
            modified = Count("MODIFIED"),
            moved = Count("MOVED"),
            moved_and_modified = Count("MOVED_AND_MODIFIED"),
            valid = errors.Count == 0,
            conflicts = errors,
            semantic_triage = summary,
            domain_guard_checks = guards
        };
        if (!includeSamples) return preview;
        // 异常归属冻结候选，不能用暂存之后的编辑覆盖样本文件名。
        return new
        {
            preview,
            retained_count = await db.RequiredAsync<long>("SELECT count(*) " + Retained, new { id }),
            samples = samples.Order().Select(key =>
            {
                var item = states[key];
                return new { item.ObjectId, item.CaseId, item.RelativePath };
            }).ToArray()
        };
    });
}
