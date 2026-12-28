using System.Text.Json;
using MedProvenance.Chain;
using MedProvenance.Protocol;

namespace MedProvenance.Desktop.Services;

public sealed record AuditMaterial(string Directory, string AnchorPin, string RootPin);

public sealed class ReleaseClient(PortalClient api, Guid dataset, Guid commit)
{
    private string Prefix => $"datasets/{dataset}/commits/{commit}";

    public async Task<JsonElement> ReleaseAsync(string key, string? note, IProgress<string> progress, CancellationToken ct)
    {
        var row = await api.PostAsync(Prefix + "/release", new { release_note = note }, ct, key);
        var id = row.GetProperty("release_request_id").GetGuid();
        while (true)
        {
            var status = row.GetProperty("status").GetString();
            progress.Report($"{status} · {id:D}");
            if (status == "CONFIRMED") return await api.GetAsync(Prefix + "/release", ct);
            if (status is "FAILED" or "ABANDONED" or "RECONCILE_FAILED")
                throw new InvalidOperationException($"发布已停止，状态为 {status}。");
            await Task.Delay(800, ct);
            row = await api.GetAsync($"release-requests/{id}", ct);
        }
    }

    public async Task<JsonElement> VerifyAsync(string manifest, string scope, string basis, CancellationToken ct)
    {
        var job = await api.PostAsync(Prefix + "/verify", new
        {
            expected_manifest_digest = manifest,
            verification_scope = scope,
            trust_basis = basis
        }, ct);
        var id = job.GetProperty("verification_id").GetGuid();
        while (true)
        {
            var record = await api.GetAsync($"verification/{id}", ct);
            if (record.GetProperty("status").GetString() != "RUNNING") return record;
            await Task.Delay(600, ct);
        }
    }

    public async Task<AuditMaterial> ExportAsync(string directory, ChainOptions options, CancellationToken ct)
    {
        var profile = Deployment.Load(options);
        using var chain = new Besu(profile);
        var snapshot = await api.GetAsync(Prefix, ct);
        var record = await api.GetAsync(Prefix + "/release", ct);
        if (record.GetProperty("status").GetString() != "RELEASED") throw new InvalidOperationException("当前快照尚未完成发布。");
        var digest = snapshot.GetProperty("manifest_digest").GetString()!;
        var payload = new ReleaseCommitment(dataset, commit,
            snapshot.GetProperty("parent_commit_id").Deserialize<Guid?>(), digest, snapshot.GetProperty("merkle_root").GetString()!,
            snapshot.GetProperty("entry_count").GetInt64(), "SHA-256", snapshot.GetProperty("manifest_schema_version").GetString()!,
            snapshot.GetProperty("merkle_schema_version").GetString()!, "RFC8785-JCS",
            record.GetProperty("publisher_address").GetString()!);
        var tx = record.GetProperty("tx_hash").GetString()!;
        if (record.GetProperty("commitment_digest").GetString() != payload.Digest())
            throw new InvalidDataException("承诺摘要不一致。");
        var proof = await chain.VerifyAsync(payload, tx, ct) ?? throw new InvalidOperationException("交易尚未确认。");
        var anchor = new PinnedAnchor(profile.RootDigest, profile.Root.NetworkId, profile.Root.ContractAddress, payload, proof);
        var bundle = await api.GetAsync(Prefix + "/evidence?expected_manifest_digest=" + digest, ct);
        if (bundle.TryGetProperty("poll_url", out var poll))
        {
            while (true)
            {
                var job = await api.GetAsync(poll.GetString()!, ct);
                var status = job.GetProperty("status").GetString();
                if (status == "FAILED") throw new InvalidOperationException("证据包构建失败。");
                if (status == "COMPLETED")
                {
                    bundle = await api.GetAsync(Prefix + "/evidence/" + job.GetProperty("evidence_bundle_digest").GetString(), ct);
                    break;
                }
                await Task.Delay(600, ct);
            }
        }
        var target = Path.Combine(directory, $"evidence-{commit:N}-{Guid.NewGuid():N}");
        Directory.CreateDirectory(target);
        var path = Path.Combine(target, "evidence.zip");
        await api.DownloadAsync(bundle.GetProperty("bundle_download_url").GetString()!, path, ct);
        var bytes = CanonicalJson.Bytes(anchor);
        var pin = ProtocolConstants.Sha256Hex(bytes);
        var file = Path.Combine(target, "anchor.json");
        await File.WriteAllBytesAsync(file, bytes, ct);
        var result = await OfflineAudit.VerifyAsync(path, null, file, pin, options.TrustRootPath, profile.RootDigest, ct);
        if (result.Status != "PASS") throw new InvalidDataException("包内容未通过独立重放。");
        return new(target, pin, profile.RootDigest);
    }
}
