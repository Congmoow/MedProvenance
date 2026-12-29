using System.Globalization;
using MedProvenance.Application;
using MedProvenance.Application.Abstractions;
using MedProvenance.Domain;
using MedProvenance.Diagnostics;
using MedProvenance.HashInterop;
using MedProvenance.Protocol;
using Npgsql;

namespace MedProvenance.Infrastructure;

public sealed record CommitCandidate(FrozenRequest Request, Changeset Changeset, ObjectState[] States,
    StoredBlob ChangesetBlob, StoredBlob ManifestBlob, StoredBlob[] Shards);

public sealed class CommitProcessor(PlatformSession db, ContentStore store, Workspaces workspaces, IHashEngine hashes,
    IObjectStoragePort objects, History history)
{
    public async Task<bool> ProcessAsync(Guid request, bool finalize, CancellationToken ct)
    {
        await db.ConnectWorkerAsync(ct);
        var job = await CommitRequests.JobAsync(db, request);
        if (job.Status is "FAILED" or "COMMITTED") return false;
        try
        {
            await db.BindJobOwnerAsync(job.RequestedByUserId);
            if (finalize) await PlatformTrace.Track(Operation.VersionFinalize, () => FinishAsync(job));
            else if (job.Status != "READY") await PlatformTrace.Track(Operation.VersionPrepare, () => PrepareAsync(job));
            return true;
        }
        catch (MedProvenanceException ex) when (ex.HttpStatusCode is >= 400 and < 500)
        {
            await FailAsync(job, ex.Code);
        }
        catch (ProtocolException ex)
        {
            await FailAsync(job, ErrorCodes.All.Contains(ex.Code) ? ex.Code : ErrorCodes.ValidationError);
        }
        catch (InvalidDataException)
        {
            await FailAsync(job, ErrorCodes.ManifestMismatch);
        }
        catch (PostgresException ex) when (ex.SqlState == "23505" && ex.ConstraintName == "dataset_commits_one_root")
        {
            await FailAsync(job, ErrorCodes.RefMoved);
        }
        catch (PostgresException ex) when (ex.MessageText == "FILE_NOT_READY_FOR_COMMIT")
        {
            await FailAsync(job, ErrorCodes.FileQuarantined);
        }
        return false;
    }

    private async Task FailAsync(CommitJob job, string code)
    {
        await db.TransactionAsync(async () =>
        {
            var current = await CommitRequests.JobAsync(db, job.Id, true);
            if (current.Status is "COMMITTED" or "FAILED") return false;
            await db.ExecuteAsync("""
                UPDATE commit_requests SET status='FAILED',error_code=@code,updated_at=now() WHERE id=@id;
                UPDATE workspaces SET status='OPEN',updated_at=now() WHERE id=@workspaceId AND status='COMMITTING';
                INSERT INTO audit_events(id,actor_user_id,action,resource_type,resource_id,request_id,created_at,after_json)
                VALUES (@audit,@requestedByUserId,'COMMIT_FAILED','WORKSPACE',@workspaceId,@id,now(),
                    jsonb_build_object('code',CAST(@code AS text)))
                """, new { job.Id, code, job.WorkspaceId, job.RequestedByUserId, audit = Guid.CreateVersion7() });
            return true;
        });
    }

    private static void CheckWorkspace(Workspace ws, CommitJob job)
    {
        if (ws.Status != "COMMITTING" || ws.LockVersion != job.WorkspaceLockVersion ||
            ws.BaseCommitId != job.ExpectedRefTarget || ws.BaseRefLockVersion != job.ExpectedRefLockVersion ||
            ws.TargetRefId != job.TargetRefId || ws.DatasetId != job.DatasetId || ws.OwnerId != job.RequestedByUserId)
            throw Errors.Conflict(ErrorCodes.WorkspaceMoved);
    }

    private async Task CheckHeadAsync(CommitJob job)
    {
        var head = await workspaces.TargetAsync(job.DatasetId, job.TargetRefId);
        if (head.TargetCommitId != job.ExpectedRefTarget || head.LockVersion != job.ExpectedRefLockVersion)
            throw Errors.Conflict(ErrorCodes.RefMoved);
    }

    private async Task<string?> ManifestDigestAsync(Guid? id) => id is null ? null :
        await db.RequiredAsync<string>("SELECT manifest_digest FROM manifests WHERE commit_id=@id", new { id });

    private sealed record Inherited(CommittedCases? Cases, Dictionary<string, StoredBlob> Blobs,
        (Guid Id, string Digest)? Restore = null);

    private async Task<Inherited> ReadParentAsync(CommitJob job, Changeset changes)
    {
        var blobs = new Dictionary<string, StoredBlob>(StringComparer.Ordinal);
        if (job.ExpectedRefTarget is not { } parent) return new(null, blobs);
        var restoring = changes.RestoredFromCommitId != null;
        var source = changes.RestoredFromCommitId ?? parent;
        var detail = await history.ReadAsync(job.DatasetId, source);
        if (detail.ManifestDigest != (restoring ? changes.RestoredFromManifestDigest : changes.ParentManifestDigest) ||
            parent != changes.ParentCommitId || restoring && await ManifestDigestAsync(parent) != changes.ParentManifestDigest)
            throw Errors.Conflict(ErrorCodes.ManifestMismatch);
        if (detail.ManifestSchemaVersion != "4.0") return new(null, blobs);
        var manifest = await store.LoadJsonAsync<Manifest>(await store.InternalFileAsync(detail.ManifestObjectId));
        var trusted = CommittedCases.Open(manifest, detail.ManifestDigest, detail.MerkleRoot);
        var touched = changes.Items.SelectMany(change => new[] { change.BeforeState?.CaseId, change.AfterState?.CaseId })
            .OfType<string>().ToHashSet(StringComparer.Ordinal);
        foreach (var reference in manifest.CaseShards)
        {
            if (!restoring && touched.Contains(reference.CaseId)) continue;
            var file = await store.ByDigestAsync(reference.CaseManifestDigest);
            file.RequireReady();
            using var raw = new MemoryStream();
            await objects.CopyAsync(file.Blob, raw, db.Cancellation);
            if (raw.Length != file.SizeBytes) throw Errors.Conflict(ErrorCodes.ManifestMismatch);
            trusted.Include(reference.CaseId, raw.GetBuffer().AsSpan(0, checked((int)raw.Length)));
            blobs.Add(reference.CaseManifestDigest, file.Blob);
        }
        return new(trusted, blobs, restoring ? (source, detail.ManifestDigest) : null);
    }

    private async Task PrepareAsync(CommitJob job)
    {
        if (job.Status == "PENDING")
            await db.ExecuteAsync("""
                UPDATE commit_requests SET status='PREPARING',updated_at=now() WHERE id=@id AND status='PENDING'
                """, new { job.Id });
        var ws = await workspaces.GetAsync(job.WorkspaceId, true);
        CheckWorkspace(ws, job);
        await CheckHeadAsync(job);
        var request = await store.LoadJsonAsync<FrozenRequest>(await store.InternalFileAsync(job.PreparedPayloadObjectId));
        if (CanonicalJson.Digest(request) != job.RequestDigest || request.WorkspaceId != ws.Id ||
            request.AuthorId != ws.OwnerId || request.TargetRefId != ws.TargetRefId)
            throw Errors.Conflict(ErrorCodes.ManifestMismatch);
        var index = await SnapshotRows.LoadStageAsync(db, ws);
        if (index.StagingDigest != job.StagingDigest) throw Errors.Conflict(ErrorCodes.ManifestMismatch);
        var changes = new Changeset("1.0", job.DatasetId, ws.BaseCommitId, await ManifestDigestAsync(ws.BaseCommitId),
            ws.OwnerId, job.AuthoredAt.ToString(Changeset.TimeFormat, CultureInfo.InvariantCulture), request.Message,
            ws.RestoredFromCommitId, await ManifestDigestAsync(ws.RestoredFromCommitId), index.Changes());
        var basis = await SnapshotRows.LoadAsync(db, ws.BaseCommitId);
        var states = changes.Replay(basis);
        SplitGuard.Enforce(SplitGuard.Frozen(states.Values));
        if (ws.RestoredFromCommitId is { } source)
        {
            var original = await SnapshotRows.LoadAsync(db, source);
            if (Change.Diff(original, states).Length != 0) throw Errors.Conflict(ErrorCodes.ManifestMismatch);
        }
        var changesBlob = await store.PutJsonAsync(changes);
        var previous = await ReadParentAsync(job, changes);
        var snapshot = Snapshot.Build(job.DatasetId, job.CandidateCommitUuid, ws.BaseCommitId,
            changes.ParentManifestDigest, changesBlob.Sha256, states.Values.Select(s => s.Entry()), hasher: hashes,
            ct: db.Cancellation, persisted: previous.Cases, restoredFrom: previous.Restore);
        if (snapshot.ReusedCaseCount != previous.Blobs.Count) throw Errors.Conflict(ErrorCodes.ManifestMismatch);
        var manifestBlob = await store.PutJsonAsync(snapshot.Manifest);
        var shards = new StoredBlob[snapshot.Shards.Length];
        for (var i = 0; i < shards.Length; i++)
        {
            var digest = snapshot.Manifest.CaseShards[i].CaseManifestDigest;
            shards[i] = previous.Blobs.GetValueOrDefault(digest) ?? await store.PutJsonAsync(snapshot.Shards[i]);
        }
        var prepared = await store.PutJsonAsync(new CommitCandidate(request, changes, states.Values.OrderBy(s => s.ObjectId).ToArray(),
            changesBlob, manifestBlob, shards));
        await db.TransactionAsync(async () =>
        {
            var current = await CommitRequests.JobAsync(db, job.Id, true);
            if (current.Status != "PREPARING") return false;
            var file = await store.RegisterAsync(prepared, "application/json");
            await db.ExecuteAsync("""
                UPDATE commit_requests SET status='READY',prepared_payload_object_id=@fileObjectId,updated_at=now()
                WHERE id=@id
                """, new { job.Id, file.FileObjectId });
            return true;
        });
    }

    private async Task FinishAsync(CommitJob job)
    {
        if (job.Status != "READY") throw new InvalidOperationException("候选还未准备完成。");
        var data = await store.LoadJsonAsync<CommitCandidate>(await store.InternalFileAsync(job.PreparedPayloadObjectId));
        var entries = ObjectState.ValidateSnapshot(data.States);
        SplitGuard.Enforce(SplitGuard.Frozen(data.States));
        var changes = data.Changeset;
        await CheckHeadAsync(job);
        var previous = await ReadParentAsync(job, changes);
        var snapshot = Snapshot.Build(job.DatasetId, job.CandidateCommitUuid, job.ExpectedRefTarget,
            changes.ParentManifestDigest, CanonicalJson.Digest(changes), entries, hasher: hashes,
            ct: db.Cancellation, persisted: previous.Cases, restoredFrom: previous.Restore);
        if (CanonicalJson.Digest(data.Request) != job.RequestDigest || snapshot.Digest != data.ManifestBlob.Sha256 ||
            snapshot.Manifest.ChangesetDigest != data.ChangesetBlob.Sha256 || data.Shards.Length != snapshot.Shards.Length ||
            snapshot.ReusedCaseCount != previous.Blobs.Count ||
            data.Shards.Any(b => previous.Blobs.TryGetValue(b.Sha256, out var existing) && b != existing) ||
            !snapshot.Manifest.CaseShards.Select(x => x.CaseManifestDigest).SequenceEqual(data.Shards.Select(x => x.Sha256)))
            throw Errors.Conflict(ErrorCodes.ManifestMismatch);

        await db.TransactionAsync(async () =>
        {
            var current = await CommitRequests.JobAsync(db, job.Id, true);
            if (current.Status == "COMMITTED" || current.Status == "FAILED") return false;
            if (current.PreparedPayloadObjectId != job.PreparedPayloadObjectId) throw Errors.Conflict(ErrorCodes.ManifestMismatch);
            var ws = await workspaces.GetAsync(job.WorkspaceId, true, true);
            CheckWorkspace(ws, job);
            var stage = await SnapshotRows.LoadStageAsync(db, ws);
            if (stage.StagingDigest != job.StagingDigest || CanonicalJson.Digest(changes.Items) != job.StagingDigest)
                throw Errors.Conflict(ErrorCodes.ManifestMismatch);
            await CheckHeadAsync(job);
            var fileIds = await FilesAsync(data);
            var manifest = await store.RegisterAsync(data.ManifestBlob, "application/json");
            var delta = await store.RegisterAsync(data.ChangesetBlob, "application/json");
            foreach (var blob in data.Shards)
                if (!previous.Blobs.ContainsKey(blob.Sha256)) await store.RegisterAsync(blob, "application/json");
            var changesetId = Guid.CreateVersion7();
            var manifestId = Guid.CreateVersion7();
            var commit = job.CandidateCommitUuid;
            await db.ExecuteAsync("""
                INSERT INTO changesets(id,dataset_id,parent_commit_id,workspace_id,author_id,message,changeset_schema_version,
                    changeset_digest,changeset_object_id,parent_manifest_digest,authored_at,restored_from_commit_id,
                    restored_from_manifest_digest,item_count,created_at)
                VALUES(@changesetId,@datasetId,@expectedRefTarget,@workspaceId,@requestedByUserId,@message,'1.0',
                    @changesetDigest,@changesetObject,@parentManifestDigest,@authoredAt,@restoredFromCommitId,
                    @restoredFromManifestDigest,@itemCount,now());
                INSERT INTO dataset_commits(id,dataset_id,commit_number,label,status,parent_commit_id,
                    changeset_id,manifest_digest,merkle_root,created_by,manifest_object_id,created_at)
                SELECT @commit,@datasetId,n,'V'||n::text,'COMMITTED',@expectedRefTarget,
                    @changesetId,@digest,@root,@requestedByUserId,@manifestObject,now()
                FROM (SELECT nextval('dataset_commit_number_seq') AS n) seq;
                INSERT INTO manifests(id,dataset_id,commit_id,parent_commit_id,parent_manifest_digest,
                    changeset_digest,manifest_digest,canonicalization_scheme,manifest_schema_version,
                    merkle_schema_version,hash_algorithm,entry_count,case_shard_count,case_shards_json,created_at)
                VALUES(@manifestId,@datasetId,@commit,@expectedRefTarget,@parentManifestDigest,
                    @changesetDigest,@digest,'RFC8785-JCS','4.0','2.0','SHA-256',@entryCount,@shardCount,
                    CAST(@refs AS jsonb),now())
                """, new
            {
                changesetId,
                job.DatasetId,
                job.ExpectedRefTarget,
                job.WorkspaceId,
                job.RequestedByUserId,
                changes.Message,
                snapshot.Manifest.ChangesetDigest,
                changesetObject = delta.FileObjectId,
                changes.ParentManifestDigest,
                job.AuthoredAt,
                changes.RestoredFromCommitId,
                changes.RestoredFromManifestDigest,
                itemCount = changes.Items.Length,
                commit,
                snapshot.Digest,
                snapshot.Root,
                manifestObject = manifest.FileObjectId,
                manifestId,
                entryCount = entries.Length,
                shardCount = data.Shards.Length,
                refs = ContractJson.Encode(snapshot.Manifest.CaseShards)
            });
            var writer = new SnapshotWriter((NpgsqlConnection)db.TransactionConnection, db.Cancellation);
            await writer.WriteChangesAsync(changesetId, changes.Items, fileIds);
            await PlatformTrace.Track(Operation.MemberCopy, () => writer.WriteMembersAsync(commit, manifestId, data.States, entries, fileIds));
            await RebaseAsync(ws, data.States, job);

            // 成员表写入完成后才对目标 Ref 做 CAS。未命中时整个版本和剩余编辑一起回滚。
            using (var compare = PlatformTrace.Start(Operation.RefCompare))
            {
                var advanced = await db.ExecuteAsync("""
                UPDATE dataset_refs SET target_commit_id=@commit,lock_version=lock_version+1,
                    updated_by=@requestedByUserId,updated_at=now()
                WHERE dataset_id=@datasetId AND id=@targetRefId AND state='ACTIVE'
                  AND target_commit_id IS NOT DISTINCT FROM @expectedRefTarget AND lock_version=@expectedRefLockVersion
                """, new { commit, job.RequestedByUserId, job.DatasetId, job.TargetRefId, job.ExpectedRefTarget, job.ExpectedRefLockVersion });
                if (advanced != 1)
                {
                    compare?.SetStatus(System.Diagnostics.ActivityStatusCode.Error);
                    throw Errors.Conflict(ErrorCodes.RefMoved);
                }
            }
            await db.ExecuteAsync("""
                UPDATE commit_requests SET status='COMMITTED',commit_id=@commit,updated_at=now() WHERE id=@id
                """, new { commit, job.Id });
            await db.AuditAsync("REF_ADVANCED", "COMMIT", commit,
                new
                {
                    target_ref_id = job.TargetRefId,
                    manifest_digest = snapshot.Digest,
                    engine = hashes.EngineName,
                    reused_case_count = snapshot.ReusedCaseCount,
                    computed_case_count = snapshot.Shards.Length - snapshot.ReusedCaseCount,
                    reused_shard_bytes = previous.Blobs.Values.Sum(x => x.SizeBytes),
                    written_shard_bytes = data.Shards.Where(s => !previous.Blobs.ContainsKey(s.Sha256)).Sum(s => s.SizeBytes)
                }, job.Id);
            return true;
        });
    }

    private sealed record ContentIdentity(Guid Id, string Sha256, string ContentStatus);

    private async Task<Dictionary<string, Guid>> FilesAsync(CommitCandidate candidate)
    {
        var current = candidate.States.Select(s => s.Sha256).ToHashSet();
        var hashes = current.Concat(candidate.Changeset.Items.Where(x => x.BeforeState != null)
            .Select(x => x.BeforeState!.Sha256)).Distinct().ToArray();
        var rows = await db.ManyAsync<ContentIdentity>("""
            SELECT id,sha256,content_status FROM file_objects WHERE sha256=ANY(@hashes) ORDER BY id FOR SHARE
            """, new { hashes });
        if (rows.Count != hashes.Length || rows.Any(r => current.Contains(r.Sha256) && r.ContentStatus != "READY"))
            throw Errors.Conflict(ErrorCodes.FileQuarantined);
        return rows.ToDictionary(r => r.Sha256, r => r.Id);
    }

    private sealed record WorkingRow(Guid Id, Guid ObjectId, string? AfterState, string ActorKind, string SourceLayer, string Provenance);

    private async Task RebaseAsync(Workspace ws, ObjectState[] members, CommitJob job)
    {
        var snapshot = members.ToDictionary(s => s.ObjectId);
        var working = await db.ManyAsync<WorkingRow>("""
            SELECT id,object_id,after_state_json::text AS after_state,actor_kind,source_layer,
                provenance_meta::text AS provenance FROM workspace_changes WHERE workspace_id=@id
            """, new { ws.Id });
        var remaining = new List<WorkspaceChange>();
        foreach (var row in working)
        {
            var before = snapshot.GetValueOrDefault(row.ObjectId);
            var after = row.AfterState == null ? null : CanonicalJson.Decode<ObjectState>(row.AfterState);
            var kind = Change.Classify(before, after);
            if (kind == "UNCHANGED") continue;
            remaining.Add(new(row.Id, ws.Id, row.ObjectId, kind, ws.LockVersion + 1, before, after, row.ActorKind,
                row.SourceLayer, CanonicalJson.Decode<System.Text.Json.JsonElement>(row.Provenance), ws.LockVersion + 1));
        }
        await db.ExecuteAsync("""
            DELETE FROM staging_items WHERE workspace_id=@id;
            DELETE FROM workspace_changes WHERE workspace_id=@id;
            UPDATE workspaces SET status='OPEN',base_commit_id=@commit,base_ref_lock_version=@version,
                restored_from_commit_id=NULL,lock_version=lock_version+1,updated_at=now() WHERE id=@id
            """, new { ws.Id, commit = job.CandidateCommitUuid, version = job.ExpectedRefLockVersion + 1 });
        foreach (var chunk in remaining.Chunk(1000)) await workspaces.SaveChangesAsync(chunk);
    }
}
