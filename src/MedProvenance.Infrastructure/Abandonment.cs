using MedProvenance.Application;
using MedProvenance.Chain;
using MedProvenance.Domain;
using MedProvenance.Protocol;

namespace MedProvenance.Infrastructure;

public sealed record AbandonInput(string Reason, string ExpectedStatus, string? OperatorNotes = null);
public sealed record AbandonIntent(Guid RequestId, Guid AnchorId, Guid DatasetId, Guid CommitId,
    Guid Actor, string ContextDigest, AbandonInput Input);

public sealed class Abandonment(PlatformSession db, Releases releases, ChainServices chain)
{
    private sealed record State(Guid DatasetId, Guid CommitId, Guid? ChainAnchorId, string? CommitmentDigest, string Status);
    private Task<State?> TargetAsync(Guid id, bool locked = false) =>
        db.OneAsync<State>("""
            SELECT dataset_id,commit_id,chain_anchor_id,commitment_digest,status
            FROM release_records WHERE release_request_id=@id
            """ + (locked ? " FOR UPDATE" : ""), new { id });

    public async Task AuthorizeAsync(Guid dataset)
    {
        var role = await db.RequireDatasetAsync(dataset);
        if (db.User.PlatformRole != "SYS_ADMIN" &&
            !(db.User.PlatformRole == "REVIEWER" && role.Role is "REVIEWER" or "OWNER"))
            throw Errors.Denied();
    }

    public async Task<ReleaseRequest> RequestAsync(Guid id, AbandonInput command, WriteKey key)
    {
        if (string.IsNullOrWhiteSpace(command.Reason) || command.ExpectedStatus is not
            ("READY_TO_ANCHOR" or "ANCHORING" or "RETRYABLE")) throw Errors.Invalid();
        var target = await TargetAsync(id) ?? throw Errors.Hidden();
        await AuthorizeAsync(target.DatasetId);
        if (target.Status == "ABANDONED") return await releases.GetAsync(id);

        var job = await db.WriteAsync(key, command, 200, async () =>
        {
            await db.ExecuteAsync("SELECT id FROM release_requests WHERE id=@id FOR UPDATE", new { id });
            var row = await TargetAsync(id, true) ?? throw Errors.Hidden();
            if (row.Status != command.ExpectedStatus || row.ChainAnchorId == null || row.CommitmentDigest == null)
                throw Errors.Conflict(ErrorCodes.AbandonmentUnsafe);
            var intent = new AbandonIntent(id, row.ChainAnchorId.Value, row.DatasetId, row.CommitId, db.User.Id,
                SignerContext.Digest(chain.Profile, row.ChainAnchorId.Value, row.CommitmentDigest), command);
            var ticket = Guid.CreateVersion7();
            await db.ExecuteAsync("""
                UPDATE release_records SET status='RETRYABLE' WHERE release_request_id=@id;
                UPDATE release_requests SET status='RETRYABLE',error_code='ABANDON_PENDING',updated_at=now() WHERE id=@id
                """, new { id });
            await db.AuditAsync("ABANDON_REQUESTED", "CHAIN_ANCHOR", intent.AnchorId, intent, ticket);
            return ticket;
        }, () => AuthorizeAsync(target.DatasetId));

        var deadline = DateTimeOffset.UtcNow.AddSeconds(25);
        while (DateTimeOffset.UtcNow < deadline)
        {
            var row = await releases.GetAsync(id);
            if (row.Status == "ABANDONED") return row;
            var denied = await db.RequiredAsync<bool>("""
                SELECT EXISTS(SELECT 1 FROM audit_events WHERE action='ABANDON_DENIED' AND request_id=@job)
                """, new { job });
            if (denied) throw Errors.Conflict(ErrorCodes.AbandonmentUnsafe);
            await Task.Delay(250, db.Cancellation);
        }
        throw new MedProvenanceException(ErrorCodes.DependencyUnavailable, 503, "尚未完成签名围栏与核对，请保留原请求键。");
    }
}

// 仅注册在 Worker 进程。API 无权访问签名器的 mTLS 凭据。
public sealed class FenceProcessor(PlatformSession db, Abandonment service, InstitutionalSigner signer,
    ChainServices chain, ContentStore store)
{
    private sealed record Attempt(Guid Id, string SignerAttemptRef, long Nonce, string? TxHash, string ReceiptStatus);
    private sealed record Resolution(Guid TransactionId, string ResolutionCode, long? Height, string? BlockHash, string? Hash);
    public async Task ProcessAsync(Guid ticket)
    {
        var data = await db.RequiredAsync<string>("""
            SELECT after_json::text FROM audit_events WHERE action='ABANDON_REQUESTED' AND request_id=@ticket
            """, new { ticket });
        var job = CanonicalJson.Decode<AbandonIntent>(data);
        var ct = db.Cancellation;
        await db.BindJobOwnerAsync(job.Actor);
        try
        {
            await service.AuthorizeAsync(job.DatasetId);
            var command = new SignerCommand(job.AnchorId, 1, job.ContextDigest);
            var fence = await signer.FenceAsync(command, ct);
            if (fence.AnchorId != job.AnchorId || fence.Generation < 1) throw Errors.Conflict(ErrorCodes.AbandonmentUnsafe);
            await chain.Node.CheckAsync(ct);
            if (await chain.Node.HasAnchorAsync(job.DatasetId, job.CommitId, ct)) throw Errors.Conflict(ErrorCodes.AbandonmentUnsafe);
            var attempts = await db.ManyAsync<Attempt>("""
                SELECT id,signer_attempt_ref,nonce::bigint AS nonce,tx_hash,receipt_status
                FROM chain_transactions WHERE chain_anchor_id=@anchorId
                """, job);
            if (attempts.Any(a => fence.Attempts.All(s => s.AttemptRef != a.SignerAttemptRef)))
                throw Errors.Conflict(ErrorCodes.AbandonmentUnsafe);
            var completed = new List<Resolution>();
            foreach (var local in fence.Attempts)
            {
                var attempt = attempts.SingleOrDefault(a => a.SignerAttemptRef == local.AttemptRef);
                if (attempt == null && local.State == "RESERVED" && local.TxHash == null && fence.Attempts.Length == 1)
                {
                    attempt = new(Guid.CreateVersion7(), local.AttemptRef, local.Nonce, null, "PREPARED");
                    await db.ExecuteAsync("""
                        INSERT INTO chain_transactions(id,chain_anchor_id,idempotency_key,attempt_number,nonce,
                            signer_attempt_ref,receipt_status,prepared_at)
                        VALUES (@id,@anchorId,@key,1,@nonce,@attemptRef,'PREPARED',now())
                        """, new { attempt.Id, job.AnchorId, key = $"{job.AnchorId:D}/1", local.Nonce, local.AttemptRef });
                }
                if (attempt == null || attempt.Nonce != local.Nonce || attempt.TxHash != local.TxHash)
                    throw Errors.Conflict(ErrorCodes.AbandonmentUnsafe);
                if (local.State == "RESERVED" && local.TxHash == null && attempt.ReceiptStatus == "PREPARED")
                    completed.Add(new(attempt.Id, "NEVER_SIGNED_FENCED", null, null, null));
                else if (local.TxHash != null)
                {
                    var receipt = await chain.Node.RpcAsync("eth_getTransactionReceipt", ct, local.TxHash);
                    if (receipt.ValueKind != System.Text.Json.JsonValueKind.Object ||
                        receipt.GetProperty("status").GetString() != "0x0" ||
                        receipt.GetProperty("transactionHash").GetString() != local.TxHash ||
                        receipt.GetProperty("from").GetString() != chain.Profile.Publisher.Address)
                        throw Errors.Conflict(ErrorCodes.AbandonmentUnsafe);
                    var n = receipt.GetProperty("blockNumber").GetString()!;
                    var block = await chain.Node.RpcAsync("eth_getBlockByNumber", ct, n, false);
                    var hash = block.GetProperty("hash").GetString();
                    if (hash != receipt.GetProperty("blockHash").GetString()) throw Errors.Conflict(ErrorCodes.AbandonmentUnsafe);
                    completed.Add(new(attempt.Id, "REVERTED_FINAL", Besu.Number(n), hash, local.TxHash));
                }
                else throw Errors.Conflict(ErrorCodes.AbandonmentUnsafe);
            }
            var evidence = new
            {
                proof_kind = "ALL_ATTEMPTS_NON_EXECUTABLE",
                operator_checked_chain = true,
                signer_fenced = true,
                job.AnchorId,
                job.RequestId,
                job.ContextDigest,
                fence.Generation,
                attempts = completed.Select(x => new
                {
                    transaction_id = x.TransactionId,
                    resolution = x.ResolutionCode,
                    block_number = x.Height,
                    block_hash = x.BlockHash,
                    tx_hash = x.Hash
                }).ToArray()
            };
            var blob = await store.PutJsonAsync(evidence);
            await db.TransactionAsync(async () =>
            {
                var row = await db.RequiredAsync<string>("SELECT status FROM release_requests WHERE id=@requestId FOR UPDATE", job);
                if (row == "ABANDONED") return false;
                if (row != "RETRYABLE") throw Errors.Conflict(ErrorCodes.AbandonmentUnsafe);
                await service.AuthorizeAsync(job.DatasetId);
                var file = await store.RegisterAsync(blob, "application/json");
                await db.ExecuteAsync("""
                    UPDATE chain_anchors SET status='ABANDONED',abandoned_at=now(),abandoned_by_user_id=@actor,
                        abandon_reason=@reason,abandon_evidence_json=CAST(@evidence AS jsonb) WHERE id=@anchorId;
                    UPDATE release_records SET status='ABANDONED',abandoned_at=now(),abandoned_by_user_id=@actor,
                        abandon_reason=@reason,abandon_evidence_json=CAST(@evidence AS jsonb) WHERE release_request_id=@requestId;
                    UPDATE release_requests SET status='ABANDONED',abandoned_at=now(),abandoned_by_user_id=@actor,
                        abandon_reason=@reason,abandon_evidence_json=CAST(@evidence AS jsonb),updated_at=now(),error_code=NULL
                        WHERE id=@requestId
                    """, new { job.RequestId, job.AnchorId, job.Actor, job.Input.Reason, evidence = ContractJson.Encode(evidence) });
                await db.AuditAsync("RELEASE_ABANDONED", "CHAIN_ANCHOR", job.AnchorId, new { file.Sha256, ticket }, job.RequestId);
                return true;
            });
        }
        catch (MedProvenanceException e) when (e.HttpStatusCode < 500)
        {
            await db.TransactionAsync(async () =>
            {
                await db.ExecuteAsync("""
                    UPDATE release_requests SET error_code='ABANDONMENT_UNSAFE',updated_at=now()
                    WHERE id=@requestId AND status='RETRYABLE'
                    """, job);
                await db.AuditAsync("ABANDON_DENIED", "CHAIN_ANCHOR", job.AnchorId, request: ticket);
                return true;
            });
        }
    }
}
