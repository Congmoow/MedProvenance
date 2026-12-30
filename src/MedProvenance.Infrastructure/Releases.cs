using MedProvenance.Application;
using MedProvenance.Domain;
using MedProvenance.Protocol;

namespace MedProvenance.Infrastructure;

public sealed record ReleaseInput(string? ReleaseNote = null);
public sealed record ReleaseRequest(Guid ReleaseRequestId, Guid DatasetCommitId, string ManifestDigest,
    string MerkleRoot, string? CommitmentDigest, string PublisherAddress, Guid PublishedByUserId,
    string? TxHash, string? AnchorStatus, string Status, string PollUrl, string? ReleaseNote, string? ErrorCode,
    DateTime CreatedAt, DateTime UpdatedAt);
public sealed record ReleaseRecord(Guid Id, Guid ReleaseRequestId, Guid DatasetCommitId, string ManifestDigest,
    string MerkleRoot, string? CommitmentDigest, string PublisherAddress, Guid PublishedByUserId,
    string? TxHash, string? AnchorStatus, Guid? ChainAnchorId, string Status, DateTime? PublishedAt);
public sealed record ChainTransaction(Guid Id, Guid ChainAnchorId, string NetworkId, string? TxHash,
    string ReceiptStatus, long? BlockNumber, string? BlockHash, DateTime PreparedAt, DateTime? SubmittedAt,
    DateTime? ConfirmedAt, string? ErrorMessage);

public sealed class Releases(PlatformSession db, History history, ChainServices chain)
{
    private const string Join = """

        FROM release_requests q JOIN release_records r ON r.release_request_id=q.id
        JOIN dataset_commits c ON c.id=q.commit_id
        LEFT JOIN chain_anchors a ON a.id=r.chain_anchor_id
        LEFT JOIN LATERAL (SELECT tx_hash FROM chain_transactions WHERE chain_anchor_id=a.id
            ORDER BY attempt_number DESC LIMIT 1) t ON true

        """;
    private const string RequestSql = """
        SELECT q.id AS release_request_id,q.commit_id AS dataset_commit_id,c.manifest_digest,c.merkle_root,
            r.commitment_digest,q.publisher_address,q.requested_by_user_id AS published_by_user_id,t.tx_hash,
            a.status AS anchor_status,q.status,'/api/v1/release-requests/'||q.id::text AS poll_url,
            q.release_note,q.error_code,q.created_at,q.updated_at
        """ + Join;

    public async Task<ReleaseRequest> GetAsync(Guid id) =>
        await db.OneAsync<ReleaseRequest>(RequestSql + """
            JOIN dataset_members dm ON dm.dataset_id=q.dataset_id
            WHERE q.id=@id AND dm.user_id=@actor
            """, new { id, actor = db.User.Id }) ?? throw Errors.Hidden();

    public async Task<ReleaseRecord> ByCommitAsync(Guid dataset, Guid commit)
    {
        await db.RequireDatasetAsync(dataset);
        return await db.OneAsync<ReleaseRecord>("""
            SELECT r.id,q.id AS release_request_id,q.commit_id AS dataset_commit_id,c.manifest_digest,c.merkle_root,
                r.commitment_digest,r.publisher_address,r.published_by_user_id,t.tx_hash,a.status AS anchor_status,
                r.chain_anchor_id,r.status,r.released_at AS published_at
            """ + Join + " WHERE q.dataset_id=@dataset AND q.commit_id=@commit ORDER BY q.created_at DESC LIMIT 1",
            new { dataset, commit }) ?? throw Errors.Hidden();
    }

    public async Task<ChainTransaction> TransactionAsync(string hash)
    {
        if (!Chain.TrustRoot.Hex(hash, 64)) throw Errors.Invalid();
        return await db.OneAsync<ChainTransaction>("""
            SELECT t.id,t.chain_anchor_id,a.network_id,t.tx_hash,t.receipt_status,t.block_number,t.block_hash,
                t.prepared_at,t.submitted_at,t.confirmed_at,t.error_message FROM chain_transactions t
            JOIN chain_anchors a ON a.id=t.chain_anchor_id JOIN dataset_members m ON m.dataset_id=a.dataset_id
            WHERE t.tx_hash=@hash AND m.user_id=@actor
            """, new { hash, actor = db.User.Id }) ?? throw Errors.Hidden();
    }

    public async Task RequirePublisherAsync(Guid dataset)
    {
        var access = await db.RequireDatasetAsync(dataset);
        if (access.Role == "VIEWER" || access.Status != "ACTIVE") throw Errors.Denied();
    }

    public async Task RequireReadyAsync(Guid dataset, Guid commit)
    {
        var blocked = await db.RequiredAsync<bool>("""
            SELECT EXISTS (
                SELECT 1 FROM commit_items i JOIN file_objects f ON f.id=i.file_object_id
                WHERE i.commit_id=@commit AND (f.content_status<>'READY' OR NOT EXISTS(
                    SELECT 1 FROM audit_events e WHERE e.resource_type='FILE_OBJECT' AND e.resource_id=f.id
                    AND e.after_json->>'dataset_id'=CAST(@dataset AS text)
                    AND ((e.action='IMPORT_CHECK' AND e.after_json->>'outcome'='READY'
                        AND e.after_json->>'pending_deep_check'='false')
                      OR (e.action='QC_COMPLETED' AND e.after_json->>'outcome'='PASS'
                        AND e.after_json->>'sha256'=f.sha256))
                ))
            )
            """, new { dataset = dataset.ToString(), commit });
        if (blocked) throw Errors.Conflict(ErrorCodes.FileQuarantined);
    }

    public Task<ReleaseRequest> SubmitAsync(Guid dataset, Guid commit, ReleaseInput input, WriteKey key) =>
        db.TransactionAsync(async () =>
        {
            await RequirePublisherAsync(dataset);
            var actor = db.User.Id;
            await db.ExecuteAsync("SELECT pg_advisory_xact_lock(hashtextextended(@scope,4))",
                new { scope = $"{dataset:D}/{actor:D}/{key.Key}" });
            var prior = await db.OneAsync<ReleaseRequest>(RequestSql + """
                WHERE q.dataset_id=@dataset AND q.requested_by_user_id=@actor AND q.idempotency_key=@key
                """, new { dataset, actor, key.Key });
            if (prior != null)
            {
                if (prior.DatasetCommitId != commit || prior.ReleaseNote != input.ReleaseNote)
                    throw Errors.Conflict(ErrorCodes.IdempotencyKeyReused);
                return prior;
            }
            await history.ReadAsync(dataset, commit);
            await RequireReadyAsync(dataset, commit);
            var deploy = chain.Profile;
            var request = Guid.CreateVersion7();
            var parameters = new
            {
                request,
                dataset,
                commit,
                actor,
                key.Key,
                input.ReleaseNote,
                publisher = deploy.Publisher.Address,
                network = deploy.Root.NetworkId,
                contract = deploy.Root.ContractAddress,
                deploy.Publisher.KeyId,
                deploy.RootDigest,
                deploy.ProfileDigest,
                record = Guid.CreateVersion7(),
                outbox = Guid.CreateVersion7()
            };
            var inserted = await db.ExecuteAsync("""
                INSERT INTO release_requests(id,dataset_id,commit_id,idempotency_key,release_note,requested_by_user_id,
                    publisher_address,status,network_id,contract_address,signer_key_id,trust_profile_digest,contract_profile_digest,
                    created_at,updated_at)
                VALUES(@request,@dataset,@commit,@key,@releaseNote,@actor,@publisher,'PENDING',@network,@contract,@keyId,
                    @rootDigest,@profileDigest,now(),now())
                ON CONFLICT(commit_id) WHERE status<>'FAILED' DO NOTHING
                """, parameters);
            if (inserted == 0) throw Errors.Conflict(ErrorCodes.InvalidStateTransition);
            await db.ExecuteAsync("""
                INSERT INTO release_records(id,release_request_id,dataset_id,commit_id,publisher_address,
                    published_by_user_id,status,created_at)
                VALUES(@record,@request,@dataset,@commit,@publisher,@actor,'PENDING',now());
                INSERT INTO outbox_events(id,aggregate_type,aggregate_id,event_type,payload_json,
                    status,attempts,available_at,created_at)
                VALUES(@outbox,'release_request',@request,'ReleaseRequested',
                    jsonb_build_object('release_request_id',@request::uuid,'dataset_commit_id',@commit::uuid),
                    'PENDING',0,now(),now())
                """, parameters);
            await db.AuditAsync("RELEASE_REQUESTED", "COMMIT", commit, request: request);
            return await GetAsync(request);
        });
}
