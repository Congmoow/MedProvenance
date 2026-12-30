using MedProvenance.Domain;
using MedProvenance.Protocol;

namespace MedProvenance.Application;

public sealed record CommitInput(string Message, long ExpectedWorkspaceLockVersion);
public sealed record FrozenRequest(Guid WorkspaceId, Guid TargetRefId, Guid AuthorId, string Message, long ExpectedWorkspaceLockVersion);
public sealed record CommitJob(Guid Id, Guid DatasetId, Guid WorkspaceId, Guid TargetRefId, Guid RequestedByUserId,
    string RequestDigest, long WorkspaceLockVersion, Guid? ExpectedRefTarget, long ExpectedRefLockVersion,
    string StagingDigest, Guid CandidateCommitUuid, DateTime AuthoredAt, Guid PreparedPayloadObjectId, string Status);

public sealed record CommitRequest(Guid Id, Guid DatasetId, Guid WorkspaceId, Guid TargetRefId, Guid CandidateCommitUuid,
    Guid? CommitId, string? ChangesetDigest, string? ManifestDigest, string? MerkleRoot, string Status, string? ErrorCode,
    string PollUrl, DateTime CreatedAt, DateTime UpdatedAt);

public sealed class CommitRequests(PlatformSession db, ContentStore store, Workspaces workspaces)
{
    private const string Select = """
        SELECT r.id,r.dataset_id,r.workspace_id,r.target_ref_id,r.candidate_commit_uuid,r.commit_id,
               m.changeset_digest,c.manifest_digest,c.merkle_root,r.status,r.error_code,
               '/api/v1/commit-requests/'||r.id::text AS poll_url,r.created_at,r.updated_at
        FROM commit_requests r LEFT JOIN dataset_commits c ON c.id=r.commit_id
        LEFT JOIN manifests m ON m.commit_id=c.id
        """;

    public async Task<CommitRequest> GetAsync(Guid request)
    {
        var row = await db.OneAsync<CommitRequest>(Select + " WHERE r.id=@request AND r.requested_by_user_id=@actor",
            new { request, actor = db.User.Id }) ?? throw Errors.Hidden();
        await db.RequireDatasetAsync(row.DatasetId);
        return row;
    }

    public static Task<CommitJob> JobAsync(PlatformSession db, Guid request, bool locked = false) =>
        db.RequiredAsync<CommitJob>("""
            SELECT id,dataset_id,workspace_id,target_ref_id,requested_by_user_id,request_digest,workspace_lock_version,
                expected_ref_target,expected_ref_lock_version,staging_digest,candidate_commit_uuid,authored_at,
                prepared_payload_object_id,status FROM commit_requests WHERE id=@request
            """ + (locked ? " FOR UPDATE" : ""), new { request });

    public async Task<CommitRequest> SubmitAsync(Guid workspace, CommitInput input, WriteKey key)
    {
        if (input.Message == null || input.ExpectedWorkspaceLockVersion < 0) throw Errors.Invalid();
        var ws = await workspaces.GetAsync(workspace, true);
        var frozen = new FrozenRequest(workspace, ws.TargetRefId, db.User.Id, input.Message, input.ExpectedWorkspaceLockVersion);
        var digest = CanonicalJson.Digest(frozen);
        async Task<CommitRequest?> Prior()
        {
            var job = await db.OneAsync<(Guid Id, string Digest)?>("""
                SELECT id,request_digest FROM commit_requests
                WHERE dataset_id=@datasetId AND requested_by_user_id=@authorId AND idempotency_key=@key
                """, new { ws.DatasetId, frozen.AuthorId, key.Key });
            if (job == null) return null;
            if (job.Value.Digest != digest) throw Errors.Conflict(ErrorCodes.IdempotencyKeyReused);
            return await GetAsync(job.Value.Id);
        }

        if (await Prior() is { } prior) return prior;
        // 先保存不可变请求原文，允许服务在数据库确认后立即退出。原文只存引用，不传给工作流。
        var blob = await store.PutJsonAsync(frozen);
        return await db.TransactionAsync(async () =>
        {
            await db.ExecuteAsync("SELECT pg_advisory_xact_lock(hashtextextended(@scope,2))",
                new { scope = $"{ws.DatasetId:D}/{db.User.Id:D}/{key.Key}" });
            if (await Prior() is { } existing) return existing;
            var current = await workspaces.GetAsync(workspace, true, true);
            Workspaces.CheckOpen(current, input.ExpectedWorkspaceLockVersion);
            var target = await workspaces.TargetAsync(ws.DatasetId, current.TargetRefId);
            if (target.TargetCommitId != current.BaseCommitId || target.LockVersion != current.BaseRefLockVersion)
                throw Errors.Conflict(ErrorCodes.RefMoved);
            var stage = await SnapshotRows.LoadStageAsync(db, current);
            if (!stage.Items.Any(x => x.Selected) && current.BaseCommitId != null && current.RestoredFromCommitId == null)
                throw new MedProvenanceException(ErrorCodes.EmptyChangeset, 422, "非根提交必须存在变化。");
            var basis = await SnapshotRows.LoadAsync(db, current.BaseCommitId);
            SplitGuard.Enforce(SplitGuard.Frozen(SnapshotRows.Apply(basis, stage.Changes()).Values));
            var body = await store.RegisterAsync(blob, "application/json");
            var id = Guid.CreateVersion7();
            await db.ExecuteAsync("""
                INSERT INTO commit_requests(id,dataset_id,workspace_id,target_ref_id,requested_by_user_id,
                    idempotency_key,request_digest,workspace_lock_version,expected_ref_target,expected_ref_lock_version,
                    staging_digest,candidate_commit_uuid,authored_at,prepared_payload_object_id,status,created_at,updated_at)
                VALUES(@id,@datasetId,@workspace,@targetRefId,@authorId,@key,@digest,@lockVersion,@baseCommitId,
                    @baseRefLockVersion,@stagingDigest,@candidate,date_trunc('milliseconds',now()),@fileId,'PENDING',now(),now());
                UPDATE workspaces SET status='COMMITTING',updated_at=now() WHERE id=@workspace
                """, new
            {
                id,
                current.DatasetId,
                workspace,
                current.TargetRefId,
                frozen.AuthorId,
                key.Key,
                digest,
                current.LockVersion,
                current.BaseCommitId,
                current.BaseRefLockVersion,
                stage.StagingDigest,
                candidate = Guid.CreateVersion7(),
                fileId = body.FileObjectId
            });
            await db.AuditAsync("COMMIT_REQUESTED", "WORKSPACE", workspace, new { request_id = id });
            return await GetAsync(id);
        });
    }
}
