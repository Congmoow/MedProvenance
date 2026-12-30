using System.Text.Json;
using static MedProvenance.Protocol.ProtocolValidation;

namespace MedProvenance.Protocol;

/// <summary>只允许复用与父提交的固定清单、存储字节和候选成员三者均一致的病例。</summary>
public sealed class CommittedCases
{
    private readonly Guid _dataset;
    private readonly Guid _commit;
    private readonly string _digest;
    private readonly Dictionary<string, ShardRef> _references;
    private readonly Dictionary<string, ManifestEntry[]> _checked = new(StringComparer.Ordinal);

    private CommittedCases(Manifest manifest, string digest)
    {
        (_dataset, _commit, _digest) = (manifest.DatasetId, manifest.CommitId, digest);
        _references = manifest.CaseShards.ToDictionary(c => c.CaseId, StringComparer.Ordinal);
    }

    public static CommittedCases Open(Manifest manifest, string expectedDigest, string expectedRoot)
    {
        Require(manifest is
        {
            ManifestSchemaVersion: "4.0", MerkleSchemaVersion: "2.0", HashAlgorithm: "SHA-256",
            CanonicalizationScheme: "RFC8785-JCS"
        } && manifest.TotalEntryCount == manifest.CaseShards.Sum(c => (long)c.EntryCount)
            && CanonicalJson.Digest(manifest) == expectedDigest && MerkleTree.Root(manifest.CaseShards, true) == expectedRoot,
            "MANIFEST_MISMATCH");
        return new(manifest, expectedDigest);
    }

    public void Include(string caseId, ReadOnlySpan<byte> original)
    {
        Require(_references.TryGetValue(caseId, out var reference) &&
            ProtocolConstants.Sha256Hex(original) == reference.CaseManifestDigest, "MANIFEST_MISMATCH");
        var shard = JsonSerializer.Deserialize<CaseShard>(original, CanonicalJson.Options);
        Require(shard is
        {
            CaseShardSchemaVersion: "1.0", MerkleSchemaVersion: "2.0", HashAlgorithm: "SHA-256",
            CanonicalizationScheme: "RFC8785-JCS"
        } && shard.CaseId == caseId && shard.EntryCount == reference!.EntryCount &&
            shard.EntryCount == shard.Entries.Length, "MANIFEST_MISMATCH");
        _checked[caseId] = shard!.Entries;
    }

    internal static CommittedCases Calculated(Snapshot snapshot)
    {
        var index = new CommittedCases(snapshot.Manifest, snapshot.Digest);
        foreach (var shard in snapshot.Shards)
            index._checked.Add(shard.CaseId, (ManifestEntry[])shard.Entries.Clone());
        return index;
    }

    internal bool Matches(Guid dataset, Guid? parent, string? digest) =>
        dataset == _dataset && parent == _commit && digest == _digest;

    internal ShardRef? Find(string caseId, ManifestEntry[] members) =>
        _checked.TryGetValue(caseId, out var entries) && entries.AsSpan().SequenceEqual(members) ?
            _references[caseId] : null;
}
