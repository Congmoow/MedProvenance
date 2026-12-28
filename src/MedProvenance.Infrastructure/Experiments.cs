using MedProvenance.Application;
using MedProvenance.Domain;
using MedProvenance.Protocol;

namespace MedProvenance.Infrastructure;

public sealed record NewExperiment(string Name, string Purpose);
public sealed record Experiment(Guid Id, string Name, string Purpose, Guid OwnerId, DateTime CreatedAt);
public sealed record InputRequest(Guid DatasetId, Guid DatasetCommitId, string ExpectedManifestDigest,
    Guid[] ObjectIds, string PreprocessConfigDigest, string CodeCommitId, string? ExpectedEvidenceBundleDigest = null,
    bool RequireChainAnchor = false);
public sealed record ExperimentInput(Guid Id, Guid ExperimentId, Guid DatasetId, Guid DatasetCommitId,
    Guid ChangesetId, string ChangesetDigest, string DatasetManifestDigest, string DatasetMerkleRoot,
    string? ReleaseCommitmentDigest, Guid EvidenceBundleObjectId, string EvidenceBundleDigest,
    Guid EvidenceVerificationId, string[] CaseList, Guid[] ObjectList, string SubsetManifestDigest,
    string PreprocessConfigDigest, string CodeCommitId);
public sealed record Registration(ExperimentInput? Input = null, BundleJob? Job = null, string? Failure = null);

public sealed partial class Experiments(PlatformSession db, History history, EvidenceService evidence,
    Verifications verifications, Releases releases, ContentStore store)
{
    // 未登记输入的草稿只对所有者可见。已有输入时，所有数据集都要再次核对权限。
    private const string Visible = """
        SELECT e.id,e.name,e.purpose,e.owner_id,e.created_at FROM experiments e
        WHERE (e.owner_id=@actor OR EXISTS(SELECT 1 FROM experiment_inputs i WHERE i.experiment_id=e.id))
          AND NOT EXISTS(SELECT 1 FROM experiment_inputs i
            LEFT JOIN dataset_members m ON m.dataset_id=i.dataset_id AND m.user_id=@actor
            WHERE i.experiment_id=e.id AND (m.user_id IS NULL OR
                (e.owner_id<>@actor AND m.role NOT IN ('OWNER','REVIEWER'))))

        """;

    private static void RequireResearcher(UserProfile user)
    {
        if (user.PlatformRole == "REVIEWER") throw Errors.Denied();
    }

    private async Task<Experiment> RequireAsync(Guid experiment, bool edit)
    {
        var item = await db.OneAsync<Experiment>(Visible + " AND e.id=@experiment" + (edit ? " FOR UPDATE OF e" : ""),
            new { actor = db.User.Id, experiment }) ?? throw Errors.Hidden();
        if (edit)
        {
            RequireResearcher(db.User);
            if (item.OwnerId != db.User.Id) throw Errors.Denied();
            var ids = await db.ManyAsync<Guid>("SELECT DISTINCT dataset_id FROM experiment_inputs WHERE experiment_id=@experiment",
                new { experiment });
            foreach (var id in ids) await db.RequireDatasetAsync(id);
        }
        return item;
    }

    public Task<List<Experiment>> ListAsync(Position? position, int take) =>
        db.ManyAsync<Experiment>(Visible + """
            AND (CAST(@at AS timestamptz) IS NULL OR (e.created_at,e.id)<(@at,@last))
            ORDER BY e.created_at DESC,e.id DESC LIMIT @take
            """, new { actor = db.User.Id, at = position?.CreatedAt, last = position?.Id, take });

    public Task<Experiment> CreateAsync(NewExperiment input, WriteKey key)
    {
        RequireResearcher(db.User);
        return db.WriteAsync(key, input, 201, async () =>
        {
            if (string.IsNullOrWhiteSpace(input.Name) || input.Purpose == null) throw Errors.Invalid();
            var item = await db.RequiredAsync<Experiment>("""
                INSERT INTO experiments(id,name,owner_id,purpose,created_at) VALUES(@id,@name,@actor,@purpose,now())
                RETURNING id,name,purpose,owner_id,created_at
                """, new { id = Guid.CreateVersion7(), input.Name, actor = db.User.Id, input.Purpose });
            await db.AuditAsync("EXPERIMENT_CREATED", "EXPERIMENT", item.Id);
            return item;
        }, async () =>
        {
            var prior = await db.OneAsync<Guid?>("""
                SELECT (response_json->>'id')::uuid FROM idempotency_records
                WHERE actor_user_id=@actor AND method=@method AND route_key=@route AND idempotency_key=@key
                """, new { actor = db.User.Id, key.Method, key.Route, key.Key });
            if (prior != null) await RequireAsync(prior.Value, false);
        });
    }

    private const string Inputs = """
        SELECT ((to_jsonb(i)-'case_list_json'-'object_list_json')||
            jsonb_build_object('case_list',case_list_json,'object_list',object_list_json))::text
        FROM experiment_inputs i WHERE experiment_id=@experiment

        """;

    public async Task<object> DetailAsync(Guid experiment)
    {
        var e = await RequireAsync(experiment, false);
        var inputs = await db.ManyAsync<string>(Inputs + " ORDER BY i.id", new { experiment });
        var runs = await db.ManyAsync<string>(Runs + " ORDER BY r.id", new { experiment });
        _ = await RequireAsync(experiment, false);
        return new
        {
            e.Id,
            e.Name,
            e.Purpose,
            e.OwnerId,
            e.CreatedAt,
            inputs = inputs.Select(CanonicalJson.Decode<ExperimentInput>).ToArray(),
            runs = runs.Select(CanonicalJson.Decode<ExperimentRun>).ToArray()
        };
    }

    private Task<string?> AnchorAsync(Guid commit) => db.OneAsync<string>("""
        SELECT commitment_digest FROM release_records WHERE commit_id=@commit AND status='RELEASED' FOR SHARE
        """, new { commit });

    public Task<Registration> RegisterAsync(Guid experiment, InputRequest input, WriteKey key) =>
        db.WriteAsync<Registration>(key, input, 201, async () =>
        {
            if (input.ObjectIds == null || input.ObjectIds.Any(x => x == Guid.Empty)
                || input.ObjectIds.Distinct().Count() != input.ObjectIds.Length
                || string.IsNullOrWhiteSpace(input.CodeCommitId)) throw Errors.Invalid();
            ProtocolValidation.Hash(input.ExpectedManifestDigest);
            ProtocolValidation.Hash(input.PreprocessConfigDigest);
            if (input.ExpectedEvidenceBundleDigest != null) ProtocolValidation.Hash(input.ExpectedEvidenceBundleDigest);
            var current = await history.ReadAsync(input.DatasetId, input.DatasetCommitId);
            if (input.ExpectedManifestDigest != current.ManifestDigest) throw Errors.Conflict(ErrorCodes.ManifestMismatch);
            var existing = await db.RequiredAsync<bool>("""
                SELECT EXISTS(SELECT 1 FROM experiment_inputs WHERE experiment_id=@experiment AND dataset_commit_id=@commit)
                """, new { experiment, commit = current.Id });
            if (existing) throw Errors.Conflict(ErrorCodes.ObjectConflict);
            var anchor = await AnchorAsync(current.Id);
            if (input.RequireChainAnchor && anchor == null) throw Errors.Conflict(ErrorCodes.InvalidStateTransition);
            await releases.RequireReadyAsync(current.DatasetId, current.Id);

            // 仅记录待重试请求的摘要，既不写输入占位，也不把 202 当作成功结果重放。
            var token = CanonicalJson.Digest(key);
            var payload = CanonicalJson.Digest(input);
            var pending = await db.OneAsync<string>("""
                SELECT after_json->>'payload' FROM audit_events
                WHERE resource_type='EXPERIMENT' AND resource_id=@experiment AND action='EXPERIMENT_EVIDENCE_REQUESTED'
                AND actor_user_id=@actor AND after_json->>'token'=@token LIMIT 1
                """, new { experiment, actor = db.User.Id, token });
            if (pending != null && pending != payload) throw Errors.Conflict(ErrorCodes.IdempotencyKeyReused);
            var source = await evidence.FindAsync(current.Id);
            if (source == null)
            {
                var job = await evidence.QueueAsync(current);
                if (pending == null) await db.AuditAsync("EXPERIMENT_EVIDENCE_REQUESTED", "EXPERIMENT", experiment,
                    new { current.DatasetId, token, payload, job_id = job.Id });
                return new Registration(Job: job);
            }
            if (input.ExpectedEvidenceBundleDigest != null && input.ExpectedEvidenceBundleDigest != source.Digest)
                throw Errors.Conflict(ErrorCodes.ManifestMismatch);
            var request = new VerifyInput(current.ManifestDigest, anchor == null ? "LOCAL_SNAPSHOT" : "CHAIN_ANCHOR",
                "EVIDENCE_REPLAY", source.Digest);
            var (record, snapshot) = await verifications.ReplayForRegistrationAsync(current.DatasetId, current.Id, request, source);
            if (record.Status != "PASS" || record.ChangesetReplayStatus != "PASS" || record.EvidenceAvailability != "AVAILABLE"
                || record.ReportObjectId == null || snapshot == null)
                return new Registration(Failure: record.Status);
            var subset = snapshot.Subset(input.ObjectIds);
            var row = new ExperimentInput(Guid.CreateVersion7(), experiment, current.DatasetId, current.Id, current.ChangesetId,
                current.ChangesetDigest, current.ManifestDigest, current.MerkleRoot, anchor, source.ObjectId, source.Digest,
                record.Id, subset.Entries.Select(x => x.CaseId).Distinct().Order(StringComparer.Ordinal).ToArray(),
                subset.Entries.Select(x => x.ObjectId).ToArray(), CanonicalJson.Digest(subset),
                input.PreprocessConfigDigest, input.CodeCommitId);

            // 冻结前重新确认文件仍可用，防止重放期间发生隔离或发布。
            await db.ExecuteAsync("""
                SELECT f.id FROM file_objects f JOIN commit_items m ON m.file_object_id=f.id
                WHERE m.commit_id=@id ORDER BY f.id FOR SHARE OF f
                """, new { current.Id });
            await releases.RequireReadyAsync(current.DatasetId, current.Id);
            if (await AnchorAsync(current.Id) != anchor) throw Errors.Conflict(ErrorCodes.InvalidStateTransition);
            await db.ExecuteAsync("""
                INSERT INTO experiment_inputs(id,experiment_id,dataset_id,dataset_commit_id,changeset_id,changeset_digest,
                    dataset_manifest_digest,dataset_merkle_root,release_commitment_digest,evidence_bundle_object_id,
                    evidence_bundle_digest,evidence_verification_id,case_list_json,object_list_json,
                    subset_manifest_digest,preprocess_config_digest,code_commit_id)
                VALUES (@id,@experimentId,@datasetId,@datasetCommitId,@changesetId,@changesetDigest,@datasetManifestDigest,
                    @datasetMerkleRoot,@releaseCommitmentDigest,@evidenceBundleObjectId,@evidenceBundleDigest,
                    @evidenceVerificationId,CAST(@cases AS jsonb),CAST(@objects AS jsonb),@subsetManifestDigest,
                    @preprocessConfigDigest,@codeCommitId)
                """, new
            {
                row.Id,
                row.ExperimentId,
                row.DatasetId,
                row.DatasetCommitId,
                row.ChangesetId,
                row.ChangesetDigest,
                row.DatasetManifestDigest,
                row.DatasetMerkleRoot,
                row.ReleaseCommitmentDigest,
                row.EvidenceBundleObjectId,
                row.EvidenceBundleDigest,
                row.EvidenceVerificationId,
                cases = ContractJson.Encode(row.CaseList),
                objects = ContractJson.Encode(row.ObjectList),
                row.SubsetManifestDigest,
                row.PreprocessConfigDigest,
                row.CodeCommitId
            });
            await db.AuditAsync("EXPERIMENT_INPUT_FROZEN", "EXPERIMENT", experiment,
                new { row.DatasetId, row.DatasetCommitId, input_id = row.Id, row.EvidenceVerificationId, row.SubsetManifestDigest });
            return new Registration(Input: row);
        }, async () =>
        {
            await RequireAsync(experiment, true);
            var access = await db.RequireDatasetAsync(input.DatasetId);
            if (access.Status != "ACTIVE" || access.Role == "REVIEWER") throw Errors.Denied();
        }, result => result.Input != null);
}
