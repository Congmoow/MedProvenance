using System.IO.Compression;
using System.Text.Json;
using MedProvenance.Protocol;

namespace MedProvenance.Chain;

public sealed record PinnedAnchor(string RootDigest, string NetworkId, string ContractAddress,
    ReleaseCommitment Commitment, Confirmation Receipt);

public sealed record OfflineResult(string Status, string Scope, Guid CommitId, string? Root, int CheckedFiles,
    FileDifference[] Differences, EvidenceIssue? EvidenceIssue)
{
    public int? ExpectedFiles { get; init; }
}

public static class OfflineAudit
{
    public static async Task<OfflineResult> VerifyAsync(string bundlePath, string? filesDirectory,
        string anchorPath, string expectedAnchorSha256, string trustRootPath, string expectedRootSha256, CancellationToken ct)
    {
        // 信任根与已核实的交易上下文由外部独立固定，不能从待验证 ZIP 中自行建立信任。
        var root = TrustRoot.Load(await File.ReadAllBytesAsync(trustRootPath, ct), expectedRootSha256);
        var raw = await File.ReadAllBytesAsync(anchorPath, ct);
        if (ProtocolConstants.Sha256Hex(raw) != expectedAnchorSha256) throw new InvalidDataException("锚定材料未通过带外摘要检查。");
        var context = JsonSerializer.Deserialize<PinnedAnchor>(raw, CanonicalJson.Options)
            ?? throw new InvalidDataException("锚定材料不可读。");
        var c = context.Commitment;
        _ = c.Digest();
        if (context.RootDigest != expectedRootSha256 || context.NetworkId != root.NetworkId ||
            context.ContractAddress != root.ContractAddress || context.Receipt.Number < root.DeploymentBlock
            || !TrustRoot.Hex(context.Receipt.TxHash, 64) || !TrustRoot.Hex(context.Receipt.Hash, 64)
            || !root.Publishers.Any(p => p.Address == c.Publisher && p.Allows(context.Receipt.Number)))
            throw new InvalidDataException("机构授权、发布区块或信任根不匹配。");
        var scope = filesDirectory == null ? "EVIDENCE_REPLAY" : "FULL";
        using var archive = ZipFile.OpenRead(bundlePath);
        if (archive.Entries.Count != archive.Entries.Select(e => e.FullName).Distinct(StringComparer.Ordinal).Count())
            throw new InvalidDataException("证据包包含同名对象。");
        async Task<Stream> Load(string name)
        {
            var entry = archive.GetEntry(name) ?? throw new FileNotFoundException();
            if (entry.Length > 512L * 1024 * 1024) throw new InvalidDataException("单个协议对象超出读取限制。");
            var buffer = new MemoryStream();
            await using var source = await entry.OpenAsync(ct);
            var span = new byte[65536];
            int read;
            while ((read = await source.ReadAsync(span, ct)) > 0)
            {
                if (buffer.Length + read > entry.Length) throw new InvalidDataException("压缩对象长度不符。");
                buffer.Write(span, 0, read);
            }
            buffer.Position = 0;
            return buffer;
        }
        try
        {
            await using var stream = await Load("bundle.json");
            var descriptor = await JsonSerializer.DeserializeAsync<BundleDescriptor>(stream, CanonicalJson.Options, ct)
                ?? throw new InvalidDataException("缺少证据描述。");
            var replay = await Evidence.ReplayAsync(descriptor, c.DatasetId, c.DatasetCommitId, c.ManifestDigest,
                digest => Load("objects/" + digest), ct);
            if (replay.Snapshot.Root != c.MerkleRoot || replay.Snapshot.Manifest.TotalEntryCount != c.FileCount ||
                replay.Snapshot.Manifest.ParentCommitId != c.ParentCommitId ||
                replay.Snapshot.Manifest.ManifestSchemaVersion != c.ManifestSchemaVersion)
                return new("CHAIN_MISMATCH", scope, c.DatasetCommitId, replay.Snapshot.Root, 0, [], null);
            if (filesDirectory == null) return new("PASS", scope, c.DatasetCommitId, replay.Snapshot.Root, 0, [], null);
            var (checkedFiles, failures) = await Evidence.CheckFilesWithCountsAsync(replay,
                item => Task.FromResult<Stream>(OpenLocalFile(filesDirectory, item.RelativePath)), ct);
            var status = failures.Length == 0 ? "PASS" : failures.Any(f => f.IssueCode == "FILE_MISMATCH") ? "FILE_MISMATCH" : "INCOMPLETE";
            return new(status, scope, c.DatasetCommitId, replay.Snapshot.Root, checkedFiles, failures, null)
            {
                ExpectedFiles = replay.Snapshot.Manifest.TotalEntryCount
            };
        }
        catch (EvidenceException ex) { return new(ex.Status, scope, c.DatasetCommitId, null, 0, [], ex.Issue); }
        catch (FileNotFoundException)
        {
            return new("INCOMPLETE", scope, c.DatasetCommitId, null, 0, [],
            new(c.DatasetCommitId, "BUNDLE", null, "MISSING", "证据描述文件缺失。"));
        }
    }

    private static Stream OpenLocalFile(string root, string relative)
    {
        var path = Path.GetFullPath(root);
        foreach (var part in relative.Split('/'))
        {
            if (part is "" or "." or ".." || part.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0)
                throw new UnauthorizedAccessException();
            path = Path.Combine(path, part);
            if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) throw new UnauthorizedAccessException();
        }
        return new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 65536, FileOptions.Asynchronous);
    }
}
