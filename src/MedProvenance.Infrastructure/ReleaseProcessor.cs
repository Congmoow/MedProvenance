using MedProvenance.Application;
using MedProvenance.Chain;
using MedProvenance.Domain;
using MedProvenance.Protocol;

namespace MedProvenance.Infrastructure;

public sealed class ReleaseProcessor(PlatformSession db, History history, Releases releases, ContentStore store,
    ChainServices chain, InstitutionalSigner signer)
{
    private sealed record Frozen(Guid Id, Guid DatasetId, Guid CommitId, Guid RequestedByUserId, string PublisherAddress,
        string NetworkId, string ContractAddress, string SignerKeyId, string TrustProfileDigest, string ContractProfileDigest,
        string Status, Guid? ChainAnchorId, string? CommitmentDigest, string? ErrorCode);
    private const string Current = """
        SELECT q.id,q.dataset_id,q.commit_id,q.requested_by_user_id,q.publisher_address,q.network_id,
            q.contract_address,q.signer_key_id,q.trust_profile_digest,q.contract_profile_digest,q.status,
            r.chain_anchor_id,r.commitment_digest,q.error_code FROM release_requests q JOIN release_records r ON r.release_request_id=q.id
        WHERE q.id=@request
        """;

    private Task<Frozen> LoadAsync(Guid request, bool locked = false) =>
        db.RequiredAsync<Frozen>(Current + (locked ? " FOR UPDATE OF q,r" : ""), new { request });

    private static bool Terminal(Frozen x) => x.Status is "CONFIRMED" or "FAILED" or "ABANDONED" or "RECONCILE_FAILED"
        || x.ErrorCode is "ABANDON_PENDING" or "ABANDONMENT_UNSAFE";

    public async Task<bool> ExecuteAsync(Guid request, Guid commit, int step, CancellationToken ct)
    {
        await db.ConnectWorkerAsync(ct);
        var job = await LoadAsync(request);
        if (Terminal(job)) return false;
        try
        {
            await db.BindJobOwnerAsync(job.RequestedByUserId);
            var profile = chain.Profile;
            if (job.CommitId != commit || job.NetworkId != profile.Root.NetworkId ||
                job.ContractAddress != profile.Root.ContractAddress || job.SignerKeyId != profile.Publisher.KeyId
                || job.PublisherAddress != profile.Publisher.Address || job.TrustProfileDigest != profile.RootDigest ||
                job.ContractProfileDigest != profile.ProfileDigest)
                throw new ChainMismatchException("发布配置与受理时不一致。");
            var detail = await history.ReadAsync(job.DatasetId, commit);
            var commitment = new ReleaseCommitment(job.DatasetId, commit, detail.ParentCommitId, detail.ManifestDigest,
                detail.MerkleRoot, detail.EntryCount, "SHA-256", detail.ManifestSchemaVersion, detail.MerkleSchemaVersion,
                "RFC8785-JCS", job.PublisherAddress);
            if (step == 0 && job.ChainAnchorId != null) return true;
            if (step < 2)
            {
                await releases.RequirePublisherAsync(job.DatasetId);
                await releases.RequireReadyAsync(job.DatasetId, commit);
            }
            if (step == 0)
            {
                await PrepareAsync(job, detail, commitment);
                return true;
            }
            if (job.ChainAnchorId == null || commitment.Digest() != job.CommitmentDigest)
                throw new ChainMismatchException("冻结承诺不一致。");
            if (step == 1) await SubmitAsync(job, ct);
            else await ConfirmAsync(job, commitment, ct);
            return true;
        }
        catch (Exception ex) when (!ct.IsCancellationRequested)
        {
            var reason = ex switch
            {
                MedProvenanceException domain => domain.Code,
                ProtocolException or InvalidDataException => ErrorCodes.ManifestMismatch,
                ChainMismatchException => "CHAIN_MISMATCH",
                _ => ErrorCodes.DependencyUnavailable
            };
            var stopped = await db.TransactionAsync(async () =>
            {
                var now = await LoadAsync(job.Id, true);
                if (Terminal(now)) return true;
                var failed = now.ChainAnchorId == null && reason != ErrorCodes.DependencyUnavailable;
                await db.ExecuteAsync("""
                    UPDATE release_records SET status=@status WHERE release_request_id=@id;
                    UPDATE release_requests SET status=@status,error_code=@reason,updated_at=now() WHERE id=@id
                    """, new { job.Id, reason, status = failed ? "FAILED" : "RETRYABLE" });
                return failed;
            });
            if (stopped) return false;
            throw;
        }
    }

    private async Task PrepareAsync(Frozen job, CommitInfo detail, ReleaseCommitment commitment)
    {
        await db.TransactionAsync(async () =>
        {
            var now = await LoadAsync(job.Id, true);
            if (Terminal(now) || now.ChainAnchorId != null) return false;
            await db.ExecuteAsync("""
                UPDATE release_requests SET status='RUNNING',error_code=NULL,updated_at=now() WHERE id=@id;
                UPDATE release_records SET status='VERIFYING' WHERE release_request_id=@id
                """, new { job.Id });
            return true;
        });
        var ct = db.Cancellation;
        var header = await history.ChangesetAsync(detail.ChangesetId);
        var changes = await store.LoadJsonAsync<Changeset>(await store.InternalFileAsync(header.ChangesetObjectId));
        var manifest = await store.LoadJsonAsync<Manifest>(await store.InternalFileAsync(detail.ManifestObjectId));
        if (CanonicalJson.Digest(changes) != detail.ChangesetDigest || changes.DatasetId != job.DatasetId
            || changes.ParentCommitId != detail.ParentCommitId || changes.AuthorId != detail.CreatedBy
            || CanonicalJson.Digest(manifest) != detail.ManifestDigest || manifest.ChangesetDigest != detail.ChangesetDigest)
            throw Errors.Conflict(ErrorCodes.ManifestMismatch);
        if (detail.ParentCommitId is { } parent)
        {
            var basis = await history.ReadAsync(job.DatasetId, parent);
            if (basis.ManifestDigest != changes.ParentManifestDigest) throw Errors.Conflict(ErrorCodes.ManifestMismatch);
        }
        var states = await SnapshotRows.LoadAsync(db, job.CommitId);
        var entries = ObjectState.ValidateSnapshot(states.Values);
        var snapshot = Snapshot.Build(job.DatasetId, job.CommitId, detail.ParentCommitId,
            changes.ParentManifestDigest, detail.ChangesetDigest, entries);
        if (snapshot.Digest != detail.ManifestDigest || snapshot.Root != detail.MerkleRoot || entries.Length != detail.EntryCount)
            throw Errors.Conflict(ErrorCodes.ManifestMismatch);
        var files = await store.AuthorizedAsync(job.DatasetId, entries.Select(x => x.Sha256).Distinct().ToArray());
        if (files.Count != entries.Select(x => x.Sha256).Distinct().Count()) throw Errors.Conflict(ErrorCodes.ManifestMismatch);
        foreach (var file in files)
        {
            file.RequireReady();
            await using var spool = PrivateSpool.Create();
            await store.ReadVerifiedAsync(file.Blob, spool);
        }
        foreach (var shard in snapshot.Manifest.CaseShards)
        {
            var source = await store.ByDigestAsync(shard.CaseManifestDigest);
            await using var spool = PrivateSpool.Create();
            await store.ReadVerifiedAsync(source.Blob, spool);
        }
        await chain.Node.CheckAsync(ct);
        var body = await store.PutJsonAsync(commitment);
        if (body.Sha256 != commitment.Digest()) throw Errors.Conflict(ErrorCodes.ManifestMismatch);
        await db.TransactionAsync(async () =>
        {
            var current = await LoadAsync(job.Id, true);
            if (Terminal(current) || current.ChainAnchorId != null) return false;
            await releases.RequirePublisherAsync(job.DatasetId);
            await releases.RequireReadyAsync(job.DatasetId, job.CommitId);
            await store.RegisterAsync(body, "application/json");
            var anchor = Guid.CreateVersion7();
            await db.ExecuteAsync("""
                INSERT INTO chain_anchors(id,network_id,contract_address,dataset_id,commit_id,parent_commit_id,
                  manifest_digest,merkle_root,commitment_digest,file_count,hash_algorithm,manifest_schema_version,
                  merkle_schema_version,canonicalization_scheme,publisher_address,status)
                VALUES(@anchor,@networkId,@contractAddress,@datasetId,@commitId,@parentCommitId,@manifestDigest,
                  @merkleRoot,@sha256,@fileCount,'SHA-256',@manifestSchemaVersion,@merkleSchemaVersion,
                  'RFC8785-JCS',@publisherAddress,'PENDING');
                UPDATE release_records SET chain_anchor_id=@anchor,commitment_digest=@sha256,status='READY_TO_ANCHOR'
                  WHERE release_request_id=@id
                """, new
            {
                anchor,
                job.NetworkId,
                job.ContractAddress,
                job.DatasetId,
                job.CommitId,
                detail.ParentCommitId,
                detail.ManifestDigest,
                detail.MerkleRoot,
                body.Sha256,
                commitment.FileCount,
                detail.ManifestSchemaVersion,
                detail.MerkleSchemaVersion,
                job.PublisherAddress,
                job.Id
            });
            await db.AuditAsync("RELEASE_VERIFIED", "COMMIT", job.CommitId,
                new { commitment_digest = body.Sha256, files_read = files.Count }, job.Id);
            return true;
        });
    }

    private async Task SubmitAsync(Frozen job, CancellationToken ct)
    {
        var anchor = job.ChainAnchorId!.Value;
        var context = new SignerCommand(anchor, 1, SignerContext.Digest(chain.Profile, anchor, job.CommitmentDigest!));
        var reservation = await signer.ReserveAsync(context, ct);
        context = context with { AttemptRef = reservation.AttemptRef };
        var transaction = await db.TransactionAsync(async () =>
        {
            var current = await LoadAsync(job.Id, true);
            if (Terminal(current)) return Guid.Empty;
            await db.ExecuteAsync("""
                INSERT INTO chain_transactions(id,chain_anchor_id,idempotency_key,attempt_number,nonce,
                    signer_attempt_ref,receipt_status,prepared_at)
                VALUES(@tx,@anchor,@key,1,@nonce,@attemptRef,'PREPARED',now())
                ON CONFLICT(chain_anchor_id,attempt_number) DO NOTHING;
                UPDATE release_records SET status='ANCHORING' WHERE release_request_id=@id;
                UPDATE release_requests SET status='RUNNING',error_code=NULL,updated_at=now() WHERE id=@id
                """, new { tx = Guid.CreateVersion7(), anchor, key = $"{anchor:D}/1", reservation.Nonce, reservation.AttemptRef, job.Id });
            return await db.RequiredAsync<Guid>("""
                SELECT id FROM chain_transactions WHERE chain_anchor_id=@anchor AND signer_attempt_ref=@attemptRef AND nonce=@nonce
                """, new { anchor, reservation.AttemptRef, reservation.Nonce });
        });
        if (transaction == Guid.Empty) return;
        var signed = await signer.SignAsync(context, ct);
        if (!TrustRoot.Hex(signed.TxHash, 64)) throw new ChainMismatchException("签名器未返回交易哈希。");
        var updated = await db.ExecuteAsync("""
            UPDATE chain_transactions SET tx_hash=@txHash WHERE id=@transaction AND (tx_hash IS NULL OR tx_hash=@txHash)
            """, new { signed.TxHash, transaction });
        if (updated != 1) throw new ChainMismatchException("签名结果与预存哈希不符。");
        var sent = await signer.BroadcastAsync(context, ct);
        if (sent.TxHash != signed.TxHash) throw new ChainMismatchException("广播交易与签名结果不符。");
        await db.TransactionAsync(async () =>
        {
            var now = await LoadAsync(job.Id, true);
            if (Terminal(now)) return false;
            await db.ExecuteAsync("""
                UPDATE chain_transactions SET receipt_status='SUBMITTED',submitted_at=coalesce(submitted_at,now())
                  WHERE id=@transaction AND receipt_status='PREPARED';
                UPDATE chain_anchors SET status='SUBMITTED' WHERE id=@anchor AND status='PENDING'
                """, new { transaction, anchor });
            await db.AuditAsync("ANCHOR_SUBMITTED", "CHAIN_ANCHOR", anchor, new { sent.TxHash }, job.Id);
            return true;
        });
    }

    private async Task ConfirmAsync(Frozen job, ReleaseCommitment commitment, CancellationToken ct)
    {
        var anchor = job.ChainAnchorId!.Value;
        var hash = await db.RequiredAsync<string>("SELECT tx_hash FROM chain_transactions WHERE chain_anchor_id=@anchor AND attempt_number=1",
            new { anchor });
        Confirmation? receipt;
        try
        {
            // 正常等待出块时保持 SUBMITTED。只有实际通信失败才进入可重试状态。
            while ((await chain.Node.RpcAsync("eth_getTransactionReceipt", ct, hash)).ValueKind
                == System.Text.Json.JsonValueKind.Null)
                await Task.Delay(TimeSpan.FromSeconds(1), ct);
            receipt = await chain.Node.VerifyAsync(commitment, hash, ct);
        }
        catch (ChainMismatchException)
        {
            await db.TransactionAsync(async () =>
            {
                var row = await LoadAsync(job.Id, true);
                if (Terminal(row)) return false;
                await db.ExecuteAsync("""
                    UPDATE chain_anchors SET status='RECONCILE_FAILED' WHERE id=@anchor;
                    UPDATE release_records SET status='RECONCILE_FAILED' WHERE release_request_id=@id;
                    UPDATE release_requests SET status='RECONCILE_FAILED',error_code='CHAIN_MISMATCH',updated_at=now()
                    WHERE id=@id
                    """, new { anchor, job.Id });
                await db.AuditAsync("RECONCILE_FAILED", "CHAIN_ANCHOR", anchor, request: job.Id);
                return true;
            });
            return;
        }
        if (receipt == null) throw new HttpRequestException("等待交易回执。");
        await db.TransactionAsync(async () =>
        {
            var row = await LoadAsync(job.Id, true);
            if (Terminal(row)) return false;
            await db.ExecuteAsync("""
                UPDATE chain_transactions SET receipt_status='CONFIRMED',block_number=@number,
                    block_hash=@hash,confirmed_at=now() WHERE tx_hash=@txHash;
                UPDATE chain_anchors SET status='CONFIRMED',anchored_at=now() WHERE id=@anchor;
                UPDATE release_records SET status='RELEASED',released_at=now() WHERE release_request_id=@id;
                UPDATE release_requests SET status='CONFIRMED',error_code=NULL,updated_at=now() WHERE id=@id
                """, new { anchor, job.Id, receipt.Hash, receipt.Number, receipt.TxHash });
            await db.AuditAsync("RELEASE_CONFIRMED", "CHAIN_ANCHOR", anchor,
                new { receipt.TxHash, block_hash = receipt.Hash, block_number = receipt.Number }, job.Id);
            return true;
        });
    }
}
