using System.Globalization;
using System.Numerics;
using System.Security.Cryptography;
using Dapper;
using MedProvenance.Chain;
using MedProvenance.Protocol;
using Microsoft.Data.Sqlite;
using Nethereum.KeyStore;
using Nethereum.Signer;
using Npgsql;

namespace MedProvenance.Signer;

public sealed partial class SigningService : IDisposable
{
    private readonly SigningOptions _settings;
    private readonly Besu _chain;
    private readonly Deployment _deployment;
    private readonly byte[] _privateKey;
    private readonly byte[] _seal;
    private readonly SemaphoreSlim _writer = new(1, 1);
    private readonly FileStream _lease;
    private string Address => _deployment.Publisher.Address;
    private string Network => _deployment.Root.ChainId;

    public SigningService(SigningOptions settings, Deployment deployment)
    {
        _settings = settings;
        _chain = new(deployment);
        _deployment = deployment;
        _privateKey = new KeyStoreService().DecryptKeyStoreFromJson(settings.KeyPassword, File.ReadAllText(settings.KeyStore));
        _seal = Convert.FromHexString(settings.SealKey);
        if (_seal.Length != 32 || new EthECKey(_privateKey, true).GetPublicAddress().ToLowerInvariant() != Address)
            throw new InvalidOperationException("密钥与授权地址不一致。");
        Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(settings.Journal))!);
        _lease = new FileStream(settings.Journal + ".lock", FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None);
    }

    public async Task InitializeAsync(CancellationToken ct)
    {
        var store = new SignerLogStore(_settings.Journal);
        await store.InitializeFromSchemaFileAsync(_settings.SchemaPath, ct);
        await _chain.CheckAsync(ct);
        await using var session = await OpenJournalAsync(ct);
        if (await session.ExecuteScalarAsync<string>("PRAGMA quick_check") != "ok")
            throw new InvalidDataException("签名日志损坏。");
    }

    private async Task<SqliteConnection> OpenJournalAsync(CancellationToken ct)
    {
        var sql = new SqliteConnection(new SqliteConnectionStringBuilder { DataSource = _settings.Journal, Pooling = false }.ToString());
        await sql.OpenAsync(ct);
        await sql.ExecuteAsync("PRAGMA synchronous=FULL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000;");
        return sql;
    }

    private sealed record FrozenAnchor(Guid DatasetId, Guid CommitId, Guid? ParentCommitId, string ManifestDigest,
        string MerkleRoot, string CommitmentDigest, long FileCount, string ManifestSchemaVersion, string MerkleSchemaVersion,
        string PublisherAddress, string NetworkId, string ContractAddress, string SignerKeyId, string TrustProfileDigest,
        string ContractProfileDigest, string AnchorStatus, string ReleaseStatus, string? TxHash, string? SignerAttemptRef, long? Nonce);

    private sealed class Row
    {
        public string Ref { get; set; } = "";
        public long Nonce { get; set; }
        public string State { get; set; } = "";
        public string? TxHash { get; set; }
        public byte[]? SealedRawTx { get; set; }
        public string ContextDigest { get; set; } = "";
        public string? UnsignedTxDigest { get; set; }
        public SignerAttempt Public() => new(Ref, Nonce, State, TxHash);
    }

    private async Task<FrozenAnchor> ReadAsync(SignerCommand input, CancellationToken ct)
    {
        await using var db = new NpgsqlConnection(_settings.ReadConnection);
        await db.OpenAsync(ct);
        var anchor = await db.QuerySingleOrDefaultAsync<FrozenAnchor>(new CommandDefinition("""
            SELECT a.dataset_id,a.commit_id,a.parent_commit_id,a.manifest_digest,a.merkle_root,a.commitment_digest,
                a.file_count,a.manifest_schema_version,a.merkle_schema_version,a.publisher_address,a.network_id,
                a.contract_address,q.signer_key_id,q.trust_profile_digest,q.contract_profile_digest,
                a.status AS anchor_status,q.status AS release_status,t.tx_hash,t.signer_attempt_ref,t.nonce::bigint AS nonce
            FROM mvm.chain_anchors a JOIN mvm.release_records r ON r.chain_anchor_id=a.id
            JOIN mvm.release_requests q ON q.id=r.release_request_id
            LEFT JOIN mvm.chain_transactions t ON t.chain_anchor_id=a.id AND t.attempt_number=@attemptNumber
            WHERE a.id=@anchorId
            """, input, cancellationToken: ct)) ?? throw new InvalidOperationException("锚定不存在。");
        if (anchor.NetworkId != Network || anchor.PublisherAddress != Address ||
            anchor.ContractAddress != _deployment.Root.ContractAddress || anchor.SignerKeyId != _deployment.Publisher.KeyId ||
            anchor.TrustProfileDigest != _deployment.RootDigest || anchor.ContractProfileDigest != _deployment.ProfileDigest ||
            SignerContext.Digest(_deployment, input.AnchorId, anchor.CommitmentDigest) != input.ContextDigest)
            throw new InvalidOperationException("发布上下文不符。");
        return anchor;
    }

    private static ReleaseCommitment Rebuild(FrozenAnchor row)
    {
        var item = new ReleaseCommitment(row.DatasetId, row.CommitId, row.ParentCommitId, row.ManifestDigest, row.MerkleRoot,
            row.FileCount, "SHA-256", row.ManifestSchemaVersion, row.MerkleSchemaVersion, "RFC8785-JCS", row.PublisherAddress);
        if (item.Digest() != row.CommitmentDigest) throw new InvalidOperationException("承诺原文不符。");
        return item;
    }

    public async Task<object> CallAsync(string operation, SignerCommand command, CancellationToken ct)
    {
        if (command.AnchorId == Guid.Empty || command.AttemptNumber < 1) throw new InvalidOperationException("尝试编号无效。");
        await _writer.WaitAsync(ct);
        try
        {
            var anchor = await ReadAsync(command, ct);
            await using var db = await OpenJournalAsync(ct);
            var id = command.AnchorId.ToString("D");
            if (operation == "fence")
            {
                if (anchor.AnchorStatus is not ("PENDING" or "SUBMITTED") || anchor.ReleaseStatus != "RETRYABLE")
                    throw new InvalidOperationException("无法关闭栅栏。");
                await db.ExecuteAsync("""
                    INSERT INTO anchor_fence(anchor_id,generation,closed_at,reason,updated_at)
                    VALUES(@id,1,datetime('now'),'ABANDON_REQUESTED',datetime('now'))
                    ON CONFLICT(anchor_id) DO NOTHING
                    """, new { id });
                var attempts = await db.QueryAsync<Row>("SELECT * FROM attempt WHERE anchor_id=@id ORDER BY number", new { id });
                return new FenceResult(command.AnchorId, 1, attempts.Select(x => x.Public()).ToArray());
            }
            var existing = await db.QuerySingleOrDefaultAsync<Row>(
                "SELECT * FROM attempt WHERE anchor_id=@id AND number=@AttemptNumber", new { id, command.AttemptNumber });
            if (existing != null && (existing.ContextDigest != command.ContextDigest
                || command.AttemptRef != null && existing.Ref != command.AttemptRef))
                throw new InvalidOperationException("尝试身份不符。");
            if (operation == "query") return existing?.Public() ?? throw new InvalidOperationException("无此预留。");
            if (anchor.AnchorStatus is not ("PENDING" or "SUBMITTED") ||
                anchor.ReleaseStatus is not ("RUNNING" or "RETRYABLE") ||
                await db.ExecuteScalarAsync<int>("SELECT count(*) FROM anchor_fence WHERE anchor_id=@id AND closed_at IS NOT NULL", new { id }) != 0)
                throw new InvalidOperationException("签名已关闭。");
            await _chain.CheckAsync(ct);
            var height = Besu.Number((await _chain.RpcAsync("eth_blockNumber", ct)).GetString());
            if (!_deployment.Publisher.Allows(height + 1)) throw new InvalidOperationException("发布窗口已关闭。");
            var data = AnchorAbi.Encode(Rebuild(anchor));
            if (operation == "reserve")
            {
                if (existing != null) return existing.Public();
                if (command.AttemptNumber != 1 || anchor.Nonce != null)
                    throw new InvalidOperationException("预留必须先与已知尝试对账。");
                return await ReserveAsync(db, command, ct);
            }
            if (existing == null || command.AttemptRef != existing.Ref || anchor.SignerAttemptRef != existing.Ref ||
                anchor.Nonce != existing.Nonce) throw new InvalidOperationException("预留尚未写入业务库。");
            if (operation == "sign")
            {
                if (existing.TxHash != null) return existing.Public();
                if (existing.State != "RESERVED" || anchor.TxHash != null)
                    throw new InvalidOperationException("签名状态待人工核对。");
                return await SignAsync(db, existing, data);
            }
            if (operation == "broadcast" && existing.TxHash != null && anchor.TxHash == existing.TxHash &&
                existing.State is "SIGNED" or "BROADCASTED")
                return await BroadcastAsync(db, existing, ct);
            throw new InvalidOperationException("操作不符合发布状态。");
        }
        finally { _writer.Release(); }
    }

    private async Task<SignerAttempt> ReserveAsync(SqliteConnection db, SignerCommand command, CancellationToken ct)
    {
        await ReconcilePreviousAsync(db, ct);
        var pending = await TransactionCountAsync("pending", ct);
        using var tx = db.BeginTransaction();
        var reference = Guid.NewGuid().ToString("N");
        var parameters = new { network = Network, address = Address, key = _deployment.Publisher.KeyId, pending };
        await db.ExecuteAsync("""
            INSERT INTO wallet(chain_id,address,key_id,next_nonce,updated_at)
            VALUES (@network,@address,@key,@pending,datetime('now')) ON CONFLICT(chain_id,address) DO NOTHING
            """, parameters, tx);
        long next = await db.QuerySingleAsync<long>("""
            SELECT next_nonce FROM wallet WHERE chain_id=@network AND address=@address AND key_id=@key
            """, parameters, tx);
        if (next != pending) throw new InvalidOperationException("钱包日志与在途交易不一致。");
        await db.ExecuteAsync("""
            INSERT INTO attempt(anchor_id,number,ref,network,chain_id,address,nonce,context_digest,state,created_at,updated_at)
            VALUES (@id,@AttemptNumber,@reference,@network,@network,@address,@next,@ContextDigest,'RESERVED',
                    datetime('now'),datetime('now'));
            UPDATE wallet SET next_nonce=next_nonce+1,updated_at=datetime('now') WHERE chain_id=@network AND address=@address
            """, new
        {
            id = command.AnchorId.ToString("D"),
            command.AttemptNumber,
            reference,
            network = Network,
            address = Address,
            next,
            command.ContextDigest
        }, tx);
        tx.Commit();
        return new(reference, next, "RESERVED", null);
    }

    private async Task<SignerAttempt> SignAsync(SqliteConnection db, Row row, string data)
    {
        var to = _deployment.Root.ContractAddress;
        const int gas = 1500000;
        var digest = CanonicalJson.Digest(new { network = Network, to, nonce = row.Nonce, data, gas, gas_price = 0 });
        await db.ExecuteAsync("""
            UPDATE attempt SET state='SIGNING',unsigned_tx_digest=@digest,updated_at=datetime('now') WHERE ref=@Ref
            """, new { digest, row.Ref });
        var hex = new LegacyTransactionSigner().SignTransaction(_privateKey, BigInteger.Parse(Network, CultureInfo.InvariantCulture),
            to, 0, row.Nonce, 0, gas, data);
        var raw = Convert.FromHexString(hex.StartsWith("0x", StringComparison.Ordinal) ? hex[2..] : hex);
        try
        {
            var hash = AnchorAbi.TxId(raw);
            var encrypted = Seal(row.Ref, raw);
            await db.ExecuteAsync("""
                UPDATE attempt SET state='SIGNED',sealed_raw_tx=@encrypted,tx_hash=@hash,updated_at=datetime('now')
                WHERE ref=@Ref AND state='SIGNING'
                """, new { row.Ref, encrypted, hash });
            return new(row.Ref, row.Nonce, "SIGNED", hash);
        }
        finally { CryptographicOperations.ZeroMemory(raw); }
    }

    private byte[] Seal(string reference, byte[] raw)
    {
        var encrypted = new byte[12 + 16 + raw.Length];
        RandomNumberGenerator.Fill(encrypted.AsSpan(0, 12));
        using var aes = new AesGcm(_seal, 16);
        aes.Encrypt(encrypted.AsSpan(0, 12), raw, encrypted.AsSpan(28), encrypted.AsSpan(12, 16),
            System.Text.Encoding.UTF8.GetBytes(reference));
        return encrypted;
    }

    private async Task SendSealedAsync(string reference, byte[] encrypted, string expected, CancellationToken ct)
    {
        var bytes = new byte[encrypted.Length - 28];
        try
        {
            using var aes = new AesGcm(_seal, 16);
            aes.Decrypt(encrypted.AsSpan(0, 12), encrypted.AsSpan(28), encrypted.AsSpan(12, 16), bytes,
                System.Text.Encoding.UTF8.GetBytes(reference));
            if (AnchorAbi.TxId(bytes) != expected) throw new InvalidOperationException("待发交易摘要不一致。");
            var result = await _chain.RpcAsync("eth_sendRawTransaction", ct, "0x" + Convert.ToHexStringLower(bytes));
            if (result.GetString() != expected) throw new InvalidOperationException("广播结果不一致。");
        }
        finally { CryptographicOperations.ZeroMemory(bytes); }
    }

    private async Task<SignerAttempt> BroadcastAsync(SqliteConnection db, Row row, CancellationToken ct)
    {
        var known = await _chain.RpcAsync("eth_getTransactionByHash", ct, row.TxHash!);
        if (known.ValueKind == System.Text.Json.JsonValueKind.Null)
        {
            var encrypted = row.SealedRawTx ?? throw new InvalidOperationException("缺失已签原文。");
            await SendSealedAsync(row.Ref, encrypted, row.TxHash!, ct);
        }
        await db.ExecuteAsync("UPDATE attempt SET state='BROADCASTED',updated_at=datetime('now') WHERE ref=@Ref",
            new { row.Ref });
        return new(row.Ref, row.Nonce, "BROADCASTED", row.TxHash);
    }

    public void Dispose()
    {
        _lease.Dispose();
        _writer.Dispose();
        _chain.Dispose();
        CryptographicOperations.ZeroMemory(_privateKey);
        CryptographicOperations.ZeroMemory(_seal);
    }
}
