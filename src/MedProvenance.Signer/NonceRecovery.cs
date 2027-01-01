using System.Globalization;
using System.Numerics;
using System.Security.Cryptography;
using System.Text.Json;
using Dapper;
using MedProvenance.Chain;
using Microsoft.Data.Sqlite;
using Nethereum.Signer;
using Npgsql;

namespace MedProvenance.Signer;

internal sealed class NonceRecoveryException(string state) : InvalidOperationException(state);

public sealed partial class SigningService
{
    private sealed record Gap(string AnchorId, string Ref, long Nonce, string State, string ContextDigest,
        long Generation, long CanRecover);

    private sealed record Maintenance(long FenceGeneration, string TxHash, byte[] SealedRawTx, long? ConfirmedBlock);

    private async Task<long> TransactionCountAsync(string tag, CancellationToken ct) =>
        Besu.Number((await _chain.RpcAsync("eth_getTransactionCount", ct, Address, tag)).GetString());

    // 只由已完成发布上下文验证的新预留触发。沿用签名器独占写锁，不开放维护接口。
    private async Task ReconcilePreviousAsync(SqliteConnection db, CancellationToken ct)
    {
        var gap = await db.QuerySingleOrDefaultAsync<Gap>("""
            SELECT a.anchor_id,a.ref,a.nonce,a.state,a.context_digest,coalesce(f.generation,0) AS generation,
                CASE WHEN f.closed_at IS NOT NULL AND f.reason='ABANDON_REQUESTED'
                    AND a.number=1 AND a.unsigned_tx_digest IS NULL AND a.sealed_raw_tx IS NULL
                    AND NOT EXISTS(SELECT 1 FROM attempt b WHERE b.anchor_id=a.anchor_id AND b.ref<>a.ref)
                THEN 1 ELSE 0 END AS can_recover
            FROM wallet w JOIN attempt a ON a.chain_id=w.chain_id AND a.address=w.address
                AND a.nonce=w.next_nonce-1
            LEFT JOIN anchor_fence f ON f.anchor_id=a.anchor_id
            WHERE w.chain_id=@network AND w.address=@address AND w.key_id=@key AND a.tx_hash IS NULL
            """, new { network = Network, address = Address, key = _deployment.Publisher.KeyId });
        if (gap == null) return;
        if (gap.CanRecover != 1 || gap.State is not ("RESERVED" or "FENCED_UNUSED"))
            throw new NonceRecoveryException("PREVIOUS_ATTEMPT_UNRESOLVED");

        var repair = await db.QuerySingleOrDefaultAsync<Maintenance>("""
            SELECT fence_generation,tx_hash,sealed_raw_tx,confirmed_block
            FROM nonce_recovery WHERE attempt_ref=@Ref
            """, gap);
        if ((repair != null && repair.FenceGeneration != gap.Generation) ||
            (repair == null) != (gap.State == "RESERVED"))
            throw new NonceRecoveryException("JOURNAL_CONFLICT");
        if (repair?.ConfirmedBlock != null) return;
        // 关闭开关禁止创建和广播，但中断前已经发出的交易仍须只读核对链上确认。
        if ((repair == null && !_settings.EnableTestNonceRecovery) ||
            Network != "133701" || !_deployment.Rpc.IsLoopback)
            throw new NonceRecoveryException("RECOVERY_DISABLED");

        var anchor = await VerifyAbandonmentAsync(gap, ct);
        if (await _chain.HasAnchorAsync(anchor.DatasetId, anchor.CommitId, ct) ||
            (await _chain.RpcAsync("eth_getCode", ct, Address, "latest")).GetString() != "0x")
            throw new NonceRecoveryException("CHAIN_CONFLICT");

        var pending = await TransactionCountAsync("pending", ct);
        var latest = await TransactionCountAsync("latest", ct);
        if (repair == null)
        {
            if (latest != gap.Nonce || pending != gap.Nonce)
                throw new NonceRecoveryException("NONCE_CONFLICT");
            repair = await PrepareMaintenanceAsync(db, gap);
        }

        var tx = await _chain.RpcAsync("eth_getTransactionByHash", ct, repair.TxHash);
        if (tx.ValueKind == JsonValueKind.Null)
        {
            if (!_settings.EnableTestNonceRecovery)
                throw new NonceRecoveryException("RECOVERY_DISABLED");
            if (latest != gap.Nonce || pending != gap.Nonce)
                throw new NonceRecoveryException("AWAITING_RECONCILIATION");
            await SendSealedAsync("recovery/" + gap.Ref, repair.SealedRawTx, repair.TxHash, ct);
            // 确认前不允许后继预留。由原发布的下一次重试核对已落盘交易。
            throw new NonceRecoveryException("AWAITING_CONFIRMATION");
        }

        var receipt = await _chain.RpcAsync("eth_getTransactionReceipt", ct, repair.TxHash);
        if (receipt.ValueKind == JsonValueKind.Null || tx.GetProperty("blockHash").ValueKind == JsonValueKind.Null)
            throw new NonceRecoveryException("AWAITING_CONFIRMATION");
        var height = receipt.GetProperty("blockNumber").GetString()!;
        var hash = receipt.GetProperty("blockHash").GetString();
        var block = await _chain.RpcAsync("eth_getBlockByNumber", ct, height, false);
        if (tx.GetProperty("hash").GetString() != repair.TxHash ||
            tx.GetProperty("from").GetString() != Address || tx.GetProperty("to").GetString() != Address ||
            tx.GetProperty("input").GetString() != "0x" || tx.GetProperty("value").GetString() != "0x0" ||
            tx.GetProperty("gasPrice").GetString() != "0x0" ||
            Besu.Number(tx.GetProperty("nonce").GetString()) != gap.Nonce ||
            Besu.Number(tx.GetProperty("gas").GetString()) != 21000 ||
            tx.GetProperty("blockHash").GetString() != hash || block.GetProperty("hash").GetString() != hash ||
            receipt.GetProperty("transactionHash").GetString() != repair.TxHash ||
            receipt.GetProperty("from").GetString() != Address || receipt.GetProperty("to").GetString() != Address ||
            receipt.GetProperty("status").GetString() != "0x1" || receipt.GetProperty("logs").GetArrayLength() != 0 ||
            latest != gap.Nonce + 1 || pending != latest)
            throw new NonceRecoveryException("CONFIRMATION_CONFLICT");
        if (await db.ExecuteAsync("""
            UPDATE nonce_recovery SET confirmed_block=@height,block_hash=@hash,confirmed_at=datetime('now')
            WHERE attempt_ref=@Ref AND tx_hash=@TxHash AND confirmed_block IS NULL
            """, new { height = Besu.Number(height), hash, gap.Ref, repair.TxHash }) != 1)
            throw new NonceRecoveryException("JOURNAL_CONFLICT");
    }

    private async Task<FrozenAnchor> VerifyAbandonmentAsync(Gap gap, CancellationToken ct)
    {
        var id = Guid.ParseExact(gap.AnchorId, "D");
        var anchor = await ReadAsync(new SignerCommand(id, 1, gap.ContextDigest), ct);
        _ = Rebuild(anchor);
        if (anchor.Nonce != gap.Nonce || anchor.SignerAttemptRef != gap.Ref || anchor.TxHash != null)
            throw new NonceRecoveryException("ATTEMPT_CONFLICT");
        await using var sql = new NpgsqlConnection(_settings.ReadConnection);
        await sql.OpenAsync(ct);
        var valid = await sql.ExecuteScalarAsync<bool>(new CommandDefinition("""
            SELECT EXISTS (
                SELECT 1 FROM mvm.chain_anchors a JOIN mvm.release_records r ON r.chain_anchor_id=a.id
                JOIN mvm.release_requests q ON q.id=r.release_request_id
                JOIN mvm.chain_transactions t ON t.chain_anchor_id=a.id
                WHERE a.id=@id AND a.status='ABANDONED' AND r.status='ABANDONED' AND q.status='ABANDONED'
                  AND t.attempt_number=1 AND t.signer_attempt_ref=@Ref AND t.nonce=@Nonce
                  AND t.tx_hash IS NULL AND t.receipt_status='PREPARED' AND t.submitted_at IS NULL
                  AND NOT EXISTS (SELECT 1 FROM mvm.chain_transactions b WHERE b.chain_anchor_id=a.id AND b.id<>t.id)
                  AND q.abandon_evidence_json=r.abandon_evidence_json AND r.abandon_evidence_json=a.abandon_evidence_json
                  AND a.abandon_evidence_json->>'proof_kind'='ALL_ATTEMPTS_NON_EXECUTABLE'
                  AND a.abandon_evidence_json->>'anchor_id'=a.id::text
                  AND a.abandon_evidence_json->>'request_id'=q.id::text
                  AND a.abandon_evidence_json->>'context_digest'=@ContextDigest
                  AND a.abandon_evidence_json->>'generation'=CAST(@Generation AS text)
                  AND a.abandon_evidence_json->>'signer_fenced'='true'
                  AND a.abandon_evidence_json->>'operator_checked_chain'='true'
                  AND jsonb_array_length(a.abandon_evidence_json->'attempts')=1
                  AND a.abandon_evidence_json->'attempts'->0->>'transaction_id'=t.id::text
                  AND a.abandon_evidence_json->'attempts'->0->>'resolution'='NEVER_SIGNED_FENCED'
            )
            """, new { id, gap.Ref, gap.Nonce, gap.ContextDigest, gap.Generation }, cancellationToken: ct));
        if (!valid) throw new NonceRecoveryException("ABANDONMENT_UNPROVEN");
        return anchor;
    }

    private async Task<Maintenance> PrepareMaintenanceAsync(SqliteConnection db, Gap gap)
    {
        // 所有交易字段均来自本机已固定的测试钱包和原预留，调用方无法指定地址、数据或金额。
        var hex = new LegacyTransactionSigner().SignTransaction(_privateKey,
            BigInteger.Parse(Network, CultureInfo.InvariantCulture), Address, 0, gap.Nonce, 0, 21000, "0x");
        var bytes = Convert.FromHexString(hex.StartsWith("0x", StringComparison.Ordinal) ? hex[2..] : hex);
        try
        {
            var repair = new Maintenance(gap.Generation, AnchorAbi.TxId(bytes), Seal("recovery/" + gap.Ref, bytes), null);
            using var transaction = db.BeginTransaction();
            if (await db.ExecuteAsync("""
                UPDATE attempt SET state='FENCED_UNUSED',updated_at=datetime('now')
                WHERE ref=@Ref AND state='RESERVED' AND tx_hash IS NULL AND sealed_raw_tx IS NULL
                  AND unsigned_tx_digest IS NULL
                """, gap, transaction) != 1)
                throw new NonceRecoveryException("JOURNAL_CONFLICT");
            await db.ExecuteAsync("""
                INSERT INTO nonce_recovery(attempt_ref,fence_generation,tx_hash,sealed_raw_tx,created_at)
                VALUES (@Ref,@Generation,@TxHash,@SealedRawTx,datetime('now'))
                """, new { gap.Ref, gap.Generation, repair.TxHash, repair.SealedRawTx }, transaction);
            transaction.Commit();
            return repair;
        }
        finally { CryptographicOperations.ZeroMemory(bytes); }
    }
}
