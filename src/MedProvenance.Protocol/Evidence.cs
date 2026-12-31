using System.Buffers;
using System.Security.Cryptography;
using System.Text.Json;

namespace MedProvenance.Protocol;

public sealed record EvidenceNode(Guid CommitId, string ManifestDigest, string ChangesetDigest,
    Guid? ParentCommitId, string? ParentManifestDigest);
public sealed record BundleDescriptor(string EvidenceBundleSchemaVersion, string CanonicalizationScheme, Guid DatasetId,
    Guid DatasetCommitId, string ManifestDigest, EvidenceNode[] Nodes);
public sealed record ReplayResult(Snapshot Snapshot, string ChangesetDigest, HashSet<string> Objects);
public sealed record EvidenceIssue(Guid CommitId, string Component, string? ObjectDigest, string Reason, string Message);
public sealed record FileDifference(Guid ObjectId, string IssueCode, string ExpectedSha256, string? ActualSha256);

public sealed class EvidenceException(string status, EvidenceIssue issue) : Exception(issue.Message)
{
    public string Status { get; } = status;
    public EvidenceIssue Issue { get; } = issue;
}

public static class Evidence
{
    public static async Task<ReplayResult> ReplayAsync(BundleDescriptor descriptor, Guid dataset, Guid target,
        string expectedManifest, Func<string, Task<Stream>> open, CancellationToken ct = default)
    {
        var objects = new HashSet<string>(StringComparer.Ordinal);
        var seen = new Dictionary<Guid, (string Digest, string Root)>();
        var states = new Dictionary<Guid, ObjectState>();
        var current = target;
        string? dependency = null;
        var component = "BUNDLE";
        var status = "EVIDENCE_MISMATCH";
        void Check(bool valid)
        {
            if (!valid) throw new EvidenceException(status, new(current, component, dependency, "MISMATCH", "冻结内容与重放结果不符。"));
        }
        async Task<T> Load<T>(string digest)
        {
            ProtocolValidation.Hash(digest);
            dependency = digest;
            await using var stream = await open(digest);
            Check(Convert.ToHexStringLower(await SHA256.HashDataAsync(stream, ct)) == digest);
            stream.Position = 0;
            var value = await JsonSerializer.DeserializeAsync<T>(stream, CanonicalJson.Options, ct);
            Check(value != null && CanonicalJson.Digest(value) == digest);
            objects.Add(digest);
            return value!;
        }

        try
        {
            Check(descriptor.EvidenceBundleSchemaVersion == "1.0" &&
                descriptor.CanonicalizationScheme == ProtocolConstants.CanonicalizationScheme &&
                descriptor.DatasetId == dataset && descriptor.DatasetCommitId == target &&
                descriptor.ManifestDigest == expectedManifest && descriptor.Nodes is { Length: > 0 } &&
                Array.TrueForAll(descriptor.Nodes, node => node != null) &&
                descriptor.Nodes[^1].CommitId == target && descriptor.Nodes[^1].ManifestDigest == expectedManifest);
            Guid? previous = null;
            Snapshot? snapshot = null;
            foreach (var node in descriptor.Nodes)
            {
                ct.ThrowIfCancellationRequested();
                current = node.CommitId;
                component = "BUNDLE";
                status = "EVIDENCE_MISMATCH";
                dependency = null;
                Check(!seen.ContainsKey(current) && node.ParentCommitId == previous &&
                    node.ParentManifestDigest == snapshot?.Digest);
                component = "MANIFEST";
                status = "MANIFEST_MISMATCH";
                var manifest = await Load<Manifest>(node.ManifestDigest);
                Check(manifest.DatasetId == dataset && manifest.CommitId == current && manifest.ManifestSchemaVersion == "4.0"
                    && manifest.MerkleSchemaVersion == "2.0" && manifest.ChangesetDigest == node.ChangesetDigest
                    && manifest.ParentCommitId == previous && manifest.ParentManifestDigest == node.ParentManifestDigest);
                component = "CHANGESET";
                status = "CHANGESET_MISMATCH";
                var delta = await Load<Changeset>(node.ChangesetDigest);
                Check(delta.Items != null && Array.TrueForAll(delta.Items, item => item != null) &&
                    delta.DatasetId == dataset && delta.ParentCommitId == previous &&
                    delta.ParentManifestDigest == node.ParentManifestDigest);
                states = delta.Replay(states);
                component = "MANIFEST";
                status = "MANIFEST_MISMATCH";
                dependency = node.ManifestDigest;
                snapshot = Snapshot.Build(dataset, current, previous, node.ParentManifestDigest, node.ChangesetDigest,
                    states.Values.Select(value => value.Entry()), snapshot);
                Check(snapshot.Digest == node.ManifestDigest);
                foreach (var reference in manifest.CaseShards)
                {
                    if (objects.Contains(reference.CaseManifestDigest)) continue;
                    var shard = await Load<CaseShard>(reference.CaseManifestDigest);
                    Check(shard.CaseId == reference.CaseId && shard.EntryCount == reference.EntryCount
                          && MerkleTree.Root(shard.Entries) == reference.CaseMerkleRoot);
                }
                if (delta.RestoredFromCommitId is { } source)
                {
                    component = "CHANGESET";
                    status = "CHANGESET_MISMATCH";
                    dependency = node.ChangesetDigest;
                    Check(seen.TryGetValue(source, out var ancestor) &&
                        ancestor.Digest == delta.RestoredFromManifestDigest && ancestor.Root == snapshot.Root);
                }
                previous = current;
                seen.Add(current, (snapshot.Digest, snapshot.Root));
            }
            return new(snapshot!, descriptor.Nodes[^1].ChangesetDigest, objects);
        }
        catch (Exception e) when (e is FileNotFoundException or DirectoryNotFoundException or UnauthorizedAccessException)
        {
            throw new EvidenceException("INCOMPLETE", new(current, component, dependency,
                e is UnauthorizedAccessException ? "ACCESS_DENIED" : "MISSING", "缺少可读取的原始证据对象。"));
        }
        catch (Exception e) when (e is ProtocolException or JsonException or InvalidDataException or ArgumentException)
        {
            throw new EvidenceException(status, new(current, component, dependency, "INVALID_SCHEMA", "证据结构或状态重放无效。"));
        }
    }

    private static async Task<(string Digest, long Bytes)> ReadFileAsync(Stream file, CancellationToken ct)
    {
        if (file.CanSeek)
        {
            if (file.Position != 0) file.Position = 0;
            var digest = await SHA256.HashDataAsync(file, ct);
            return (Convert.ToHexStringLower(digest), file.Length);
        }

        // 前向流没有 Length。计量真正交给摘要器的字节，避免另起一次读取。
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        var buffer = ArrayPool<byte>.Shared.Rent(65536);
        long size = 0;
        try
        {
            int read;
            while ((read = await file.ReadAsync(buffer.AsMemory(), ct)) > 0)
            {
                hash.AppendData(buffer, 0, read);
                size += read;
            }
            return (Convert.ToHexStringLower(hash.GetHashAndReset()), size);
        }
        finally { ArrayPool<byte>.Shared.Return(buffer, clearArray: true); }
    }

    public static async Task<FileDifference[]> CheckFilesAsync(ReplayResult proof, Func<ManifestEntry, Task<Stream>> open,
        CancellationToken ct = default) => (await CheckFilesWithCountsAsync(proof, open, ct)).Differences;

    public static async Task<(int CheckedFiles, FileDifference[] Differences)> CheckFilesWithCountsAsync(
        ReplayResult proof, Func<ManifestEntry, Task<Stream>> open, CancellationToken ct = default)
    {
        var issues = new List<FileDifference>();
        var checkedFiles = 0;
        foreach (var item in proof.Snapshot.Shards.SelectMany(s => s.Entries))
        {
            ct.ThrowIfCancellationRequested();
            try
            {
                string actual;
                long size;
                await using (var file = await open(item))
                    (actual, size) = await ReadFileAsync(file, ct);
                // 完整读回才计数。摘要或长度不符的文件也已经读完。
                checkedFiles++;
                if (item.Sha256 != actual || size != item.SizeBytes)
                    issues.Add(new(item.ObjectId, "FILE_MISMATCH", item.Sha256, actual));
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or HttpRequestException)
            {
                var code = ex switch
                {
                    FileNotFoundException or DirectoryNotFoundException => "MISSING",
                    UnauthorizedAccessException => "ACCESS_DENIED",
                    _ => "UNREACHABLE"
                };
                issues.Add(new(item.ObjectId, code, item.Sha256, null));
            }
        }
        return (checkedFiles, issues.ToArray());
    }
}
