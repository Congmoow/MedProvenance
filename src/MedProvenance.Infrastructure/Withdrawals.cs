using System.Text.Json;
using MedProvenance.Application;
using MedProvenance.Domain;
using MedProvenance.Protocol;

namespace MedProvenance.Infrastructure;

public sealed record AffectedCommit(Guid CommitId, int CommitNumber, string ManifestDigest, long ObjectCount,
    bool Released, string? ReleaseCommitmentDigest);
public sealed record AffectedRef(Guid RefId, string Name, string Kind, bool HeadContainsSubject);
public sealed record AffectedExperiment(Guid ExperimentId, Guid ExperimentInputId, Guid DatasetCommitId,
    string SubsetManifestDigest, Guid[] RunIds, long ArtifactCount);
public sealed record Impact(string CaseId, List<AffectedCommit> Commits, List<AffectedRef> Refs,
    AffectedExperiment[] Experiments);
public sealed record RedactionRequest(Guid TargetRefId, Guid? ExpectedRefTarget, long ExpectedRefLockVersion,
    string Reason, string? OperatorNotes = null, bool MarkFilesForGcReview = false);
public sealed record RedactionWorkspace(Workspace Workspace, int RemovedObjectCount, int AffectedCommitCount,
    int AffectedExperimentCount);

public sealed class Withdrawals(PlatformSession db, Workspaces workspaces, Branches branches,
    VersionIndexes indexes, ContentStore store)
{
    private async Task<string> RequireAsync(Guid dataset, Guid subject, bool edit)
    {
        var permission = await db.RequireDatasetAsync(dataset, edit);
        if (permission.Role != "OWNER" && !(permission.Role == "EDITOR" && db.User.PlatformRole == "DATA_STEWARD")
            && !(permission.Role == "REVIEWER" && !edit)) throw Errors.Denied();
        return await db.OneAsync<string>("""
            SELECT s.subject_code FROM subjects s JOIN dataset_subjects d ON d.subject_id=s.id
            WHERE d.dataset_id=@dataset AND s.id=@subject
            """, new { dataset, subject }) ?? throw Errors.Hidden();
    }

    // 历史索引存的是变化事件。锁定源摘要并重查成员表，才能覆盖未发生变化的继承版本。
    private async Task<HashSet<Guid>> CaseChangesAsync(Guid dataset, Guid head, string code)
    {
        await indexes.QueueAsync(dataset, head, "CASE_HISTORY");
        var list = await indexes.ListAsync(head, "CASE_HISTORY", null, 1);
        if (list.Count == 0) return [];
        var current = list[0];
        var file = await store.InternalFileAsync(current.PayloadObjectId!.Value);
        if (file.Sha256 != current.PayloadDigest || current.DatasetId != dataset) throw Errors.Conflict(ErrorCodes.ManifestMismatch);
        var payload = await store.LoadJsonAsync<JsonElement>(file);
        if (CanonicalJson.Digest(payload) != current.PayloadDigest || payload.GetProperty("commit_id").GetGuid() != head
            || payload.GetProperty("parent_index_digest").GetString() != current.ParentIndexDigest)
            throw Errors.Conflict(ErrorCodes.ManifestMismatch);
        return payload.GetProperty("events").EnumerateArray()
            .Where(x => x.GetProperty("case_id").GetString() == code && x.GetProperty("change_type").GetString() != "DELETED")
            .Select(x => x.GetProperty("object_id").GetGuid()).ToHashSet();
    }

    public async Task<Impact> InspectAsync(Guid dataset, Guid subject, bool checkIndex = true)
    {
        var code = await RequireAsync(dataset, subject, false);
        var commits = await db.ManyAsync<AffectedCommit>("""
            SELECT c.id AS commit_id,c.commit_number,c.manifest_digest,count(*) AS object_count,
                r.id IS NOT NULL AS released,r.commitment_digest AS release_commitment_digest
            FROM dataset_commits c JOIN commit_items m ON m.commit_id=c.id
            LEFT JOIN release_records r ON r.commit_id=c.id AND r.status='RELEASED'
            WHERE c.dataset_id=@dataset AND m.case_id=@code
            GROUP BY c.id,r.id ORDER BY c.commit_number DESC,c.id
            """, new { dataset, code });
        if (commits.Count == 0) return new(code, [], [], []);
        var ids = commits.Select(x => x.CommitId).ToArray();
        var heads = await db.ManyAsync<DatasetRef>("""
            WITH RECURSIVE path AS (
              SELECT id AS ref_id,target_commit_id AS commit_id FROM dataset_refs WHERE dataset_id=@dataset
              UNION ALL
              SELECT p.ref_id,c.parent_commit_id FROM path p JOIN dataset_commits c ON c.id=p.commit_id
              WHERE c.dataset_id=@dataset AND c.parent_commit_id IS NOT NULL
            )
            SELECT r.* FROM dataset_refs r
            WHERE r.id IN (SELECT ref_id FROM path WHERE commit_id=ANY(@ids))
            ORDER BY r.kind,r.name,r.id
            """, new { dataset, ids });
        var includes = ids.ToHashSet();
        if (checkIndex)
        {
            foreach (var head in heads.Select(x => x.TargetCommitId!.Value).Distinct())
            {
                var events = await CaseChangesAsync(dataset, head, code);
                if (events.Count == 0) continue;
                var n = await db.RequiredAsync<long>("""
                    SELECT count(*) FROM commit_items WHERE commit_id=@head AND case_id=@code AND object_id=ANY(@changed)
                    """, new { head, code, changed = events.ToArray() });
                if (n != events.Count) throw Errors.Conflict(ErrorCodes.ManifestMismatch);
            }
        }
        var refs = heads.Select(r => new AffectedRef(r.Id, r.Name, r.Kind, includes.Contains(r.TargetCommitId!.Value))).ToList();
        var rows = await db.ManyAsync<string>("""
            SELECT jsonb_build_object(
                'experiment_id',i.experiment_id,'experiment_input_id',i.id,
                'dataset_commit_id',i.dataset_commit_id,'subset_manifest_digest',i.subset_manifest_digest,
                'run_ids',COALESCE((SELECT jsonb_agg(r.id ORDER BY r.id) FROM experiment_runs r
                    WHERE r.experiment_input_id=i.id),'[]'::jsonb),
                'artifact_count',(SELECT count(*) FROM experiment_runs r JOIN experiment_artifacts a ON a.run_id=r.id
                    WHERE r.experiment_input_id=i.id))::text
            FROM experiment_inputs i
            WHERE i.dataset_id=@dataset AND i.dataset_commit_id=ANY(@ids)
              AND i.case_list_json ? @code
              AND EXISTS(SELECT 1 FROM commit_items m WHERE m.commit_id=i.dataset_commit_id AND m.case_id=@code
                  AND i.object_list_json ? m.object_id::text)
              AND NOT EXISTS(SELECT 1 FROM experiment_inputs j LEFT JOIN dataset_members d
                  ON d.dataset_id=j.dataset_id AND d.user_id=@actor
                  WHERE j.experiment_id=i.experiment_id AND d.user_id IS NULL)
            ORDER BY i.experiment_id,i.id
            """, new { dataset, code, ids, actor = db.User.Id });
        await RequireAsync(dataset, subject, false);
        return new(code, commits, refs, rows.Select(CanonicalJson.Decode<AffectedExperiment>).ToArray());
    }

    public Task<RedactionWorkspace> CreateAsync(Guid dataset, Guid subject, RedactionRequest input, WriteKey key) =>
        db.WriteAsync(key, input, 201, async () =>
        {
            if (input.ExpectedRefLockVersion < 0 || input.TargetRefId == Guid.Empty ||
                input.Reason is not ("ETHICS_WITHDRAWAL" or "PHI_CONTAMINATION" or "CORRUPTED_ANNOTATION" or "OTHER"))
                throw Errors.Invalid();
            var branch = await workspaces.TargetAsync(dataset, input.TargetRefId, true);
            if (branch.LockVersion != input.ExpectedRefLockVersion || branch.TargetCommitId != input.ExpectedRefTarget)
                throw Errors.Conflict(ErrorCodes.RefMoved);
            var impact = await InspectAsync(dataset, subject, false);
            var ids = await db.ManyAsync<Guid>("""
                SELECT object_id FROM commit_items WHERE commit_id=@targetCommitId AND case_id=@caseId ORDER BY object_id
                """, new { branch.TargetCommitId, impact.CaseId });
            if (ids.Count == 0) throw Errors.Conflict(ErrorCodes.EmptyChangeset);
            var current = await SnapshotRows.LoadAsync(db, branch.TargetCommitId, ids.ToArray());
            var changes = ids.Select(id => new Change(id, "DELETED", current[id], null)).ToArray();
            var ws = await branches.PopulateWorkspaceAsync(await workspaces.InsertAsync(branch), changes, "curation");
            var result = new RedactionWorkspace(ws, changes.Length, impact.Commits.Count,
                impact.Experiments.Select(x => x.ExperimentId).Distinct().Count());
            await db.AuditAsync("SUBJECT_REDACTION_INITIATED", "SUBJECT", subject,
                new
                {
                    dataset_id = dataset,
                    workspace_id = ws.Id,
                    input.TargetRefId,
                    input.Reason,
                    ws.BaseCommitId,
                    input.MarkFilesForGcReview,
                    result.RemovedObjectCount,
                    result.AffectedCommitCount,
                    result.AffectedExperimentCount,
                    notes_digest = input.OperatorNotes == null ? null : CanonicalJson.Digest(input.OperatorNotes)
                });
            if (input.MarkFilesForGcReview)
                await db.AuditAsync("FILE_GC_REVIEW_REQUESTED", "SUBJECT", subject, new
                {
                    dataset_id = dataset,
                    workspace_id = ws.Id,
                    source_commit_id = ws.BaseCommitId,
                    object_ids = ids
                });
            return result;
        }, () => RequireAsync(dataset, subject, true));
}
