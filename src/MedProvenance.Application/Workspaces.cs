using System.Text.Json;
using MedProvenance.Domain;
using MedProvenance.Imaging;
using MedProvenance.Protocol;

namespace MedProvenance.Application;

public sealed partial class Workspaces(PlatformSession db, ContentStore store, ImportPolicy policy)
{
    public async Task<Workspace> GetAsync(Guid id, bool edit = false, bool locked = false)
    {
        var workspace = await db.OneAsync<Workspace>("SELECT * FROM workspaces WHERE id=@id" +
            (locked ? " FOR UPDATE" : ""), new { id }) ?? throw Errors.Hidden();
        var access = await db.RequireDatasetAsync(workspace.DatasetId, edit);
        if (workspace.OwnerId != db.User.Id && (edit || access.Role is not ("OWNER" or "REVIEWER")))
            throw Errors.Denied();
        return workspace;
    }

    public static void CheckOpen(Workspace ws, long expected)
    {
        if (expected < 0) throw Errors.Invalid();
        if (ws.Status == "COMMITTING") throw Errors.Conflict(ErrorCodes.WorkspaceBusy);
        if (ws.Status != "OPEN") throw Errors.Conflict(ErrorCodes.InvalidStateTransition);
        if (ws.LockVersion != expected) throw Errors.Conflict(ErrorCodes.WorkspaceMoved);
    }

    public async Task<DatasetRef> TargetAsync(Guid dataset, Guid? target, bool locked = false)
    {
        var query = target.HasValue ?
            "SELECT * FROM dataset_refs WHERE dataset_id=@dataset AND id=@target" :
            "SELECT * FROM dataset_refs WHERE dataset_id=@dataset AND kind='MAIN'";
        var branch = await db.OneAsync<DatasetRef>(query + (locked ? " FOR SHARE" : ""), new { dataset, target })
            ?? throw Errors.Hidden();
        if (branch.State != "ACTIVE") throw Errors.Conflict(ErrorCodes.BranchArchived);
        return branch;
    }

    public async Task<Workspace> InsertAsync(DatasetRef branch, Guid? restoreId = null)
    {
        var ws = await db.RequiredAsync<Workspace>("""
            INSERT INTO workspaces(id,dataset_id,target_ref_id,base_commit_id,owner_id,status,
                lock_version,base_ref_lock_version,restored_from_commit_id,created_at,updated_at)
            VALUES (@id,@datasetId,@target,@targetCommitId,@actor,'OPEN',0,@lockVersion,@restoreId,now(),now())
            RETURNING *
            """, new
        {
            id = Guid.CreateVersion7(),
            branch.DatasetId,
            target = branch.Id,
            branch.TargetCommitId,
            actor = db.User.Id,
            branch.LockVersion,
            restoreId
        });
        await db.AuditAsync("WORKSPACE_CREATED", "WORKSPACE", ws.Id, new { dataset_id = branch.DatasetId });
        return ws;
    }

    public Task<Workspace> CreateAsync(Guid dataset, NewWorkspace command, WriteKey key) =>
        db.WriteAsync(key, command, 201, async () =>
        {
            var branch = await TargetAsync(dataset, command.TargetRefId, true);
            if (command.BaseCommitId.HasValue && command.BaseCommitId != branch.TargetCommitId)
                throw Errors.Conflict(ErrorCodes.RefMoved);
            return await InsertAsync(branch);
        }, () => db.RequireDatasetAsync(dataset, edit: true));

    private const string NetChanges = """
        c.workspace_id=@id AND c.change_type<>'UNCHANGED'
        AND (CAST(@actor AS text) IS NULL OR c.actor_kind=@actor)
        AND (CAST(@layer AS text) IS NULL OR c.source_layer=@layer)
        """;

    private const string ChangePageScope = NetChanges + """

        AND (CAST(@objectId AS uuid) IS NULL OR c.object_id=@objectId)
        """;

    public Task<long> ChangeCountAsync(Workspace ws, ChangeFilter filter, Guid? objectId) =>
        db.RequiredAsync<long>("SELECT count(*) FROM workspace_changes c WHERE " + ChangePageScope,
            new { ws.Id, actor = filter.ActorKind, layer = filter.SourceLayer, objectId });

    public Task<List<ChangePageItem>> ChangesAsync(Workspace ws, Position? after, int take, ChangeFilter filter,
        Guid? objectId, bool review)
    {
        // 先取一页再投影，避免在大工作区传送全部前后状态。筛选和计数共用同一修订及条件。
        const string page = "WITH listed AS (SELECT c.* FROM workspace_changes c WHERE " + ChangePageScope + """

            AND (CAST(@at AS timestamptz) IS NULL OR (c.created_at,c.id)<(@at,@last))
            ORDER BY c.created_at DESC,c.id DESC LIMIT @take)

            """;
        const string summary = """
            SELECT c.id,c.created_at,jsonb_build_object('id',c.id,'object_id',c.object_id,
                'change_type',c.change_type,'change_revision',c.change_revision,
                'case_id',coalesce(c.after_state_json,c.before_state_json)->>'case_id',
                'relative_path',coalesce(c.after_state_json,c.before_state_json)->>'relative_path',
                'actor_kind',c.actor_kind,'source_layer',c.source_layer,
                'staged_change_revision',s.source_change_revision)::text AS value
            FROM listed c LEFT JOIN staging_items s ON s.workspace_id=c.workspace_id AND s.object_id=c.object_id
            ORDER BY c.created_at DESC,c.id DESC
            """;
        const string full = """
            SELECT id,created_at,jsonb_build_object('id',id,'workspace_id',workspace_id,'object_id',object_id,
                'change_type',change_type,'change_revision',change_revision,'before_state',before_state_json,
                'after_state',after_state_json,'actor_kind',actor_kind,'source_layer',source_layer,
                'provenance_meta',provenance_meta,'workspace_lock_version',@lockVersion::bigint)::text AS value
            FROM listed ORDER BY created_at DESC,id DESC
            """;
        return db.ManyAsync<ChangePageItem>(page + (review ? summary : full),
            new
            {
                ws.Id,
                ws.LockVersion,
                actor = filter.ActorKind,
                layer = filter.SourceLayer,
                objectId,
                at = after?.CreatedAt,
                last = after?.Id,
                take
            });
    }

    private sealed record ObjectLink(Guid Id, string ObjectType, string SubjectCode, Guid SubjectId);

    public async Task ValidateFilesAsync(Guid dataset, IReadOnlyList<ObjectState> states)
    {
        if (states.Count == 0) return;
        var links = (await db.ManyAsync<ObjectLink>("""
            SELECT o.id,o.object_type,s.subject_code,s.id AS subject_id FROM data_objects o
            JOIN subjects s ON s.id=o.subject_id JOIN dataset_subjects d ON d.subject_id=s.id
            WHERE d.dataset_id=@dataset AND o.id=ANY(@ids)
            """, new { dataset, ids = states.Select(s => s.ObjectId).ToArray() })).ToDictionary(x => x.Id);
        var files = (await store.AuthorizedAsync(dataset, states.Select(s => s.Sha256).Distinct().ToArray()))
            .ToDictionary(x => x.Sha256);
        var dicom = await db.ManyAsync<ImageSemantic>("""
            SELECT file_object_id, metadata_json::text AS semantic FROM image_instances
            WHERE file_object_id=ANY(@ids)
            """, new { ids = files.Values.Select(x => x.FileObjectId).ToArray() });
        var semantics = dicom.ToDictionary(x => x.FileObjectId, x => CanonicalJson.Digest(CanonicalJson.Decode<JsonElement>(x.Semantic)));
        foreach (var state in states)
        {
            var entry = state.Entry();
            _ = SplitGuard.Tag(state);
            if (!files.TryGetValue(state.Sha256, out var file))
                throw new MedProvenanceException(ErrorCodes.FileNotInDataset, 422, "文件未登记至当前数据集。");
            file.RequireReady();
            if (!links.TryGetValue(state.ObjectId, out var obj) || obj.SubjectCode != state.CaseId
                || (obj.ObjectType == "CASE" ? "metadata" : obj.ObjectType.ToLowerInvariant()) != state.Role
                || state.SizeBytes != file.SizeBytes)
                throw Errors.Invalid("对象身份、病例或文件大小不符。");
            var format = file.MediaType switch
            {
                "application/dicom" => "DICOM",
                "application/nifti" => "NIfTI",
                "application/json" => "JSON",
                "image/png" => "PNG",
                "text/csv" => "CSV",
                _ => "OTHER"
            };
            if (state.Format != format) throw Errors.Invalid("格式不符。");
            if (entry.SemanticMetadataDigest == null) continue;
            if (!semantics.TryGetValue(file.FileObjectId, out var digest))
            {
                await using var temp = PrivateSpool.Create();
                await store.ReadVerifiedAsync(file.Blob, temp);
                var header = await ImagingHeader.ReadAsync(temp, policy.IsTest,
                    policy.IsTest && policy.ApprovedReportHashes.Contains(file.Sha256), db.Cancellation);
                // 经 files 上传时还没有病例。绑定到已授权的逻辑对象后补齐实例目录。
                if (header.Format == "DICOM")
                    await Imports.ProjectAsync(db, obj.SubjectId, header, file.FileObjectId);
                semantics[file.FileObjectId] = digest = header.SemanticDigest!;
            }
            if (entry.SemanticMetadataDigest != digest) throw Errors.Invalid("语义摘要与文件不一致。");
        }
    }

    private sealed record ImageSemantic(Guid FileObjectId, string Semantic);

    public Task<BatchChanges> EditAsync(Guid id, BatchEdit input, WriteKey key, bool single = false) =>
        db.WriteAsync(key, input, single ? 201 : 200, async () =>
        {
            var ws = await GetAsync(id, true, true);
            CheckOpen(ws, input.ExpectedWorkspaceLockVersion);
            if (input.Items is not { Length: >= 1 and <= 1000 } ||
                input.Items.Any(x => x == null || x.ObjectId == Guid.Empty) ||
                input.Items.Select(x => x.ObjectId).Distinct().Count() != input.Items.Length) throw Errors.Invalid();
            if (ws.RestoredFromCommitId != null) throw Errors.Conflict(ErrorCodes.InvalidStateTransition);
            await TargetAsync(ws.DatasetId, ws.TargetRefId);
            var ids = input.Items.Select(x => x.ObjectId).ToArray();
            var basis = await SnapshotRows.LoadAsync(db, ws.BaseCommitId, ids);
            var states = input.Items.Select(x => x.AfterState).OfType<ObjectState>().ToArray();
            await ValidateFilesAsync(ws.DatasetId, states);
            var existing = (await db.ManyAsync<ExistingChange>("""
                SELECT id,object_id FROM workspace_changes WHERE workspace_id=@id AND object_id=ANY(@ids)
                """, new { id, ids })).ToDictionary(x => x.ObjectId);
            var next = ws.LockVersion + 1;
            var changes = input.Items.Select(item =>
            {
                if ((item.AfterState != null && item.ObjectId != item.AfterState.ObjectId) ||
                    item.ActorKind is not ("HUMAN" or "QC_WORKER" or "AI_AGENT") ||
                    string.IsNullOrWhiteSpace(item.SourceLayer) || item.SourceLayer.Length > 64 ||
                    item.ProvenanceMeta is { ValueKind: not JsonValueKind.Object }) throw Errors.Invalid();
                var before = basis.GetValueOrDefault(item.ObjectId);
                var old = existing.GetValueOrDefault(item.ObjectId);
                if (before == null && old == null && item.AfterState == null) throw Errors.Hidden();
                return new WorkspaceChange(old?.Id ?? Guid.CreateVersion7(), id, item.ObjectId,
                    Change.Classify(before, item.AfterState), next, before, item.AfterState, item.ActorKind, item.SourceLayer,
                    item.ProvenanceMeta ?? JsonSerializer.SerializeToElement(new { }), next);
            }).ToArray();
            await SaveChangesAsync(changes);
            await NextRevisionAsync(ws, "WORKSPACE_EDITED");
            return new BatchChanges(id, next, changes.Length, changes);
        }, () => GetAsync(id, true));

    private sealed record ExistingChange(Guid Id, Guid ObjectId);

    public Task<int> SaveChangesAsync(WorkspaceChange[] changes) => db.ExecuteAsync("""
        INSERT INTO workspace_changes(id,workspace_id,object_id,change_type,change_revision,before_state_json,
            after_state_json,actor_kind,source_layer,provenance_meta,detected_at,created_at)
        SELECT id,workspace_id,object_id,change_type,change_revision,before_state,after_state,
            actor_kind,source_layer,provenance_meta,now(),now()
        FROM jsonb_to_recordset(CAST(@rows AS jsonb)) x(id uuid,workspace_id uuid,object_id uuid,
            change_type text,change_revision bigint,before_state jsonb,after_state jsonb,
            actor_kind text,source_layer text,provenance_meta jsonb)
        ON CONFLICT(workspace_id,object_id) DO UPDATE SET
            change_type=excluded.change_type,change_revision=excluded.change_revision,
            before_state_json=excluded.before_state_json,after_state_json=excluded.after_state_json,
            actor_kind=excluded.actor_kind,source_layer=excluded.source_layer,
            provenance_meta=excluded.provenance_meta,detected_at=excluded.detected_at
        """, new { rows = ContractJson.Encode(changes) });

    private async Task<Workspace> NextRevisionAsync(Workspace ws, string action)
    {
        await db.ExecuteAsync("""
            DELETE FROM workspace_changes c WHERE c.workspace_id=@id AND c.change_type='UNCHANGED'
            AND NOT EXISTS(SELECT 1 FROM staging_items s WHERE s.change_id=c.id)
            """, new { ws.Id });
        var updated = await db.RequiredAsync<Workspace>("""
            UPDATE workspaces SET lock_version=lock_version+1,updated_at=now()
            WHERE id=@id AND lock_version=@lockVersion RETURNING *
            """, new { ws.Id, ws.LockVersion });
        await db.AuditAsync(action, "WORKSPACE", ws.Id, new { revision = updated.LockVersion });
        return updated;
    }
}
