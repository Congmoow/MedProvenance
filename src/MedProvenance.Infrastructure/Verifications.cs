using System.Text.Json;
using MedProvenance.Application;
using MedProvenance.Chain;
using MedProvenance.Domain;
using MedProvenance.Protocol;

namespace MedProvenance.Infrastructure;

public sealed record Verification(Guid Id, Guid CommitId, string ManifestDigestExpected, string? ManifestDigestActual,
    string? ChangesetDigestExpected, string? ChangesetDigestActual, string MerkleRootExpected, string? MerkleRootActual,
    string? CommitmentDigestExpected, string? CommitmentDigestActual, string VerificationScope, string TrustBasis,
    Guid? EvidenceBundleObjectId, string? EvidenceBundleDigestExpected, string? EvidenceBundleDigestActual,
    string EvidenceAvailability, string ChangesetReplayStatus, string Status, DateTime StartedAt,
    DateTime? CompletedAt, Guid? ReportObjectId, EvidenceIssue[] EvidenceIssues)
{
    public string? ReportDownloadUrl { get; init; }
    public DateTimeOffset? ReportExpiresAt { get; init; }
}

public sealed class Verifications(PlatformSession db, History history, EvidenceService evidence, ContentStore store,
    ChainServices chain, Releases releases)
{
    private const string ViewSql = """
        SELECT ((to_jsonb(v)-'evidence_issues_json') || jsonb_build_object('evidence_issues',v.evidence_issues_json))::text
        FROM verification_records v
        JOIN dataset_commits c ON c.id=v.commit_id
        JOIN dataset_members dm ON dm.dataset_id=c.dataset_id AND dm.user_id=@actor

        """;

    public async Task<Verification> GetAsync(Guid id)
    {
        var raw = await db.OneAsync<string>(ViewSql + " WHERE v.id=@id", new { id, actor = db.User.Id }) ?? throw Errors.Hidden();
        return CanonicalJson.Decode<Verification>(raw);
    }

    public async Task<List<Verification>> ListAsync(Guid dataset, Guid commit, Position? after, int take)
    {
        await history.ReadAsync(dataset, commit);
        var rows = await db.ManyAsync<string>(ViewSql + """
            WHERE v.commit_id=@commit AND (CAST(@at AS timestamptz) IS NULL OR (v.started_at,v.id)<(@at,@last))
            ORDER BY v.started_at DESC,v.id DESC LIMIT @take
            """, new { commit, actor = db.User.Id, at = after?.CreatedAt, last = after?.Id, take });
        return rows.Select(CanonicalJson.Decode<Verification>).ToList();
    }

    public Task<VerifyJob> StartAsync(Guid dataset, Guid commit, VerifyInput input, WriteKey key) =>
        db.WriteAsync(key, input, 202, () => BeginAsync(dataset, commit, input), () => db.RequireDatasetAsync(dataset));

    private async Task<VerifyJob> BeginAsync(Guid dataset, Guid commit, VerifyInput input)
    {
        var current = await history.ReadAsync(dataset, commit);
        if (input.VerificationScope is not ("FULL" or "EVIDENCE_REPLAY")
            || input.TrustBasis is not ("LOCAL_SNAPSHOT" or "CHAIN_ANCHOR")) throw Errors.Invalid();
        ProtocolValidation.Hash(input.ExpectedManifestDigest);
        if (input.ExpectedManifestDigest != current.ManifestDigest) throw Errors.Conflict(ErrorCodes.ManifestMismatch);
        if (input.EvidenceBundleDigestExpected != null) ProtocolValidation.Hash(input.EvidenceBundleDigestExpected);
        string? commitment = null;
        if (input.TrustBasis == "CHAIN_ANCHOR")
        {
            var record = await releases.ByCommitAsync(dataset, commit);
            if (record.Status != "RELEASED") throw Errors.Conflict(ErrorCodes.InvalidStateTransition);
            commitment = record.CommitmentDigest;
        }
        var id = Guid.CreateVersion7();
        await db.ExecuteAsync("""
                INSERT INTO verification_records(id,commit_id,manifest_digest_expected,changeset_digest_expected,
                    merkle_root_expected,commitment_digest_expected,verification_scope,trust_basis,
                    evidence_bundle_digest_expected,evidence_availability,changeset_replay_status,status,started_at)
                VALUES (@id,@commit,@manifestDigest,@changesetDigest,@merkleRoot,@commitment,@verificationScope,
                    @trustBasis,@evidenceBundleDigestExpected,'NOT_CHECKED','NOT_RUN','RUNNING',now())
                """, new
        {
            id,
            commit,
            current.ManifestDigest,
            current.ChangesetDigest,
            current.MerkleRoot,
            commitment,
            input.VerificationScope,
            input.TrustBasis,
            input.EvidenceBundleDigestExpected
        });
        await db.AuditAsync("VERIFICATION_STARTED", "VERIFICATION", id, new { dataset_id = dataset }, id);
        return new VerifyJob(id, dataset, commit, $"/api/v1/verification/{id:D}");
    }

    // 在登记事务内创建独立的重放记录。调用者不能提供旧验证 ID。
    internal async Task<(Verification Record, Snapshot? Snapshot)> ReplayForRegistrationAsync(
        Guid dataset, Guid commit, VerifyInput input, EvidenceSource source)
    {
        var job = await BeginAsync(dataset, commit, input);
        var snapshot = await RunAsync(job.VerificationId, source);
        return (await GetAsync(job.VerificationId), snapshot);
    }

    private sealed record Owner(Guid DatasetId, Guid ActorUserId);
    public Task ProcessAsync(Guid id) => RunAsync(id, null);
    private async Task<Snapshot?> RunAsync(Guid id, EvidenceSource? registration)
    {
        var context = await db.RequiredAsync<Owner>("""
            SELECT c.dataset_id,a.actor_user_id FROM verification_records v
            JOIN dataset_commits c ON c.id=v.commit_id
            JOIN audit_events a ON a.resource_id=v.id AND a.action='VERIFICATION_STARTED'
            WHERE v.id=@id
            """, new { id });
        var result = new Result();
        Snapshot? snapshot = null;
        try
        {
            await db.BindJobOwnerAsync(context.ActorUserId);
            var record = await GetAsync(id);
            if (record.Status != "RUNNING") return null;
            var commit = await history.ReadAsync(context.DatasetId, record.CommitId);
            var bundle = await evidence.LoadAsync(commit, registration ?? await evidence.FindAsync(commit.Id));
            snapshot = bundle.Replay.Snapshot;
            result.Bundle = bundle.Source;
            result.Manifest = bundle.Replay.Snapshot.Digest;
            result.Changeset = bundle.Replay.ChangesetDigest;
            result.Root = bundle.Replay.Snapshot.Root;
            result.Availability = "AVAILABLE";
            result.Replay = "PASS";
            if (record.EvidenceBundleDigestExpected != null && record.EvidenceBundleDigestExpected != result.Bundle.Sha256)
                result.Conflict("EVIDENCE_MISMATCH", commit.Id, "BUNDLE", result.Bundle.Sha256);
            if (result.Manifest != record.ManifestDigestExpected)
                result.Conflict("MANIFEST_MISMATCH", commit.Id, "MANIFEST", result.Manifest);
            if (result.Changeset != record.ChangesetDigestExpected)
                result.Conflict("CHANGESET_MISMATCH", commit.Id, "CHANGESET", result.Changeset);
            if (result.Root != record.MerkleRootExpected)
                result.Conflict("MERKLE_MISMATCH", commit.Id, "MANIFEST", result.Root);
            if (record.VerificationScope == "FULL")
            {
                result.Files = await Evidence.CheckFilesAsync(bundle.Replay, x => evidence.OpenAsync(x.Sha256), db.Cancellation);
                foreach (var diff in result.Files)
                {
                    if (diff.IssueCode == "FILE_MISMATCH")
                        result.Conflict("FILE_MISMATCH", commit.Id, "FILE", diff.ExpectedSha256);
                    else result.Unavailable(commit.Id, "FILE", diff.IssueCode, diff.ExpectedSha256);
                }
            }
            if (record.TrustBasis == "CHAIN_ANCHOR")
            {
                var release = await releases.ByCommitAsync(commit.DatasetId, commit.Id);
                var actual = bundle.Replay.Snapshot.Commitment(release.PublisherAddress);
                result.Commitment = actual.Digest();
                if (release.Status != "RELEASED" || result.Commitment != record.CommitmentDigestExpected ||
                    release.TxHash == null)
                    result.Conflict("CHAIN_MISMATCH", commit.Id, "CHAIN", result.Commitment);
                else if (await chain.Node.VerifyAsync(actual, release.TxHash, db.Cancellation) == null)
                    throw new ChainReadException("eth_getTransactionReceipt", "尚未取得回执");
            }
        }
        catch (EvidenceException ex)
        {
            result.Status = ex.Status;
            result.Issues.Add(ex.Issue);
            if (ex.Status == "INCOMPLETE") result.Availability = ex.Issue.Reason;
            else result.Replay = "MISMATCH";
        }
        catch (Exception ex) when (ex is FileNotFoundException or UnauthorizedAccessException or MedProvenanceException
            or HttpRequestException or ChainMismatchException or JsonException or InvalidDataException ||
            ex is OperationCanceledException && !db.Cancellation.IsCancellationRequested)
        {
            var commit = await db.RequiredAsync<Guid>("SELECT commit_id FROM verification_records WHERE id=@id", new { id });
            if (ex is ChainReadException rpc)
                result.Unavailable(commit, "CHAIN", "UNREACHABLE", null, rpc.Message);
            else if (ex is ChainMismatchException) result.Conflict("CHAIN_MISMATCH", commit, "CHAIN", result.Commitment);
            else if (ex is JsonException or InvalidDataException) result.Conflict("EVIDENCE_MISMATCH", commit, "BUNDLE", null);
            else result.Unavailable(commit, result.Replay == "PASS" ? "CHAIN" : "BUNDLE", ex switch
            {
                FileNotFoundException => "MISSING",
                UnauthorizedAccessException or MedProvenanceException { HttpStatusCode: 403 or 404 } => "ACCESS_DENIED",
                _ => "UNREACHABLE"
            }, null);
        }
        await SaveAsync(id, context.ActorUserId, result, registration != null);
        return result.Status == "PASS" ? snapshot : null;
    }

    private sealed class Result
    {
        public string Status = "PASS", Replay = "NOT_RUN", Availability = "NOT_CHECKED";
        public string? Manifest, Changeset, Root, Commitment;
        public FileRow? Bundle;
        public FileDifference[] Files = [];
        public List<EvidenceIssue> Issues = [];
        public void Conflict(string status, Guid commit, string part, string? digest)
        {
            if (Status is "PASS" or "INCOMPLETE") Status = status;
            Issues.Add(new(commit, part, digest, "MISMATCH", "实际内容与预期不一致。"));
        }
        public void Unavailable(Guid commit, string component, string reason, string? digest, string? message = null)
        {
            if (Status == "PASS") Status = "INCOMPLETE";
            if (Availability is "AVAILABLE" or "NOT_CHECKED" or "ACCESS_DENIED" || reason == "MISSING")
                Availability = reason;
            Issues.Add(new(commit, component, digest, reason, message ?? "无法完整读取核验所需内容。"));
        }
    }

    private async Task SaveAsync(Guid id, Guid actor, Result result, bool registering)
    {
        var blob = await store.PutJsonAsync(new
        {
            verification_id = id,
            result.Status,
            result.Replay,
            result.Availability,
            result.Manifest,
            result.Changeset,
            result.Root,
            result.Commitment,
            result.Files,
            result.Issues
        });
        async Task<bool> Save()
        {
            var status = await db.RequiredAsync<string>("SELECT status FROM verification_records WHERE id=@id FOR UPDATE", new { id });
            if (status != "RUNNING") return false;
            var report = await store.RegisterAsync(blob, "application/json");
            foreach (var issue in result.Files)
                await db.ExecuteAsync("""
                    INSERT INTO verification_items(verification_id,object_id,issue_code,expected_sha256,actual_sha256)
                    VALUES(@id,@objectId,@issueCode,@expectedSha256,@actualSha256)
                    """, new { id, issue.ObjectId, issue.IssueCode, issue.ExpectedSha256, issue.ActualSha256 });
            await db.ExecuteAsync("""
                UPDATE verification_records SET manifest_digest_actual=@manifest,changeset_digest_actual=@changeset,
                    merkle_root_actual=@root,commitment_digest_actual=@commitment,evidence_bundle_object_id=@bundle,
                    evidence_bundle_digest_actual=@bundleDigest,evidence_availability=@availability,
                    changeset_replay_status=@replay,evidence_issues_json=CAST(@issues AS jsonb),
                    status=@status,report_object_id=@report,completed_at=clock_timestamp() WHERE id=@id;
                INSERT INTO audit_events(id,actor_user_id,action,resource_type,resource_id,request_id,created_at)
                VALUES (@audit,@actor,'VERIFICATION_COMPLETED','VERIFICATION',@id,@id,now())
                """, new
            {
                id,
                actor,
                audit = Guid.CreateVersion7(),
                result.Manifest,
                result.Changeset,
                result.Root,
                result.Commitment,
                bundle = result.Bundle?.FileObjectId,
                bundleDigest = result.Bundle?.Sha256,
                result.Availability,
                result.Replay,
                issues = ContractJson.Encode(result.Issues),
                result.Status,
                report = report.FileObjectId
            });
            return true;
        }
        if (registering) await Save();
        else await db.TransactionAsync(Save);
    }
}
