using System.Text;
using static MedProvenance.Protocol.ProtocolValidation;

namespace MedProvenance.Protocol;

public sealed record ShardRef(string CaseId, int EntryCount, string CaseManifestDigest, string CaseMerkleRoot);
public sealed record CaseShard(string CaseShardSchemaVersion, string MerkleSchemaVersion, string CanonicalizationScheme,
    string HashAlgorithm, string CaseId, int EntryCount, ManifestEntry[] Entries);
public sealed record Manifest(string ManifestSchemaVersion, string MerkleSchemaVersion, string CanonicalizationScheme,
    Guid DatasetId, Guid CommitId, Guid? ParentCommitId, string? ParentManifestDigest, string ChangesetDigest,
    string HashAlgorithm, int TotalEntryCount, ShardRef[] CaseShards);
public sealed record FlatManifest(string ManifestSchemaVersion, string MerkleSchemaVersion, string CanonicalizationScheme,
    Guid DatasetId, Guid CommitId, Guid? ParentCommitId, string? ParentManifestDigest, string ChangesetDigest,
    string HashAlgorithm, ManifestEntry[] Files);
public sealed record SubsetManifest(string SubsetManifestSchemaVersion, Guid DatasetId, Guid DatasetCommitId,
    string DatasetManifestDigest, string CanonicalizationScheme, ManifestEntry[] Entries);

public sealed record ReleaseCommitment(Guid DatasetId, Guid DatasetCommitId, Guid? ParentCommitId, string ManifestDigest,
    string MerkleRoot, long FileCount, string HashAlgorithm, string ManifestSchemaVersion, string MerkleSchemaVersion,
    string CanonicalizationScheme, string Publisher)
{
    public string Digest()
    {
        Require(DatasetId != Guid.Empty && DatasetCommitId != Guid.Empty && ParentCommitId != Guid.Empty
            && DatasetCommitId != ParentCommitId && FileCount is >= 0 and <= ProtocolConstants.MaxSafeInteger,
            "INVALID_COMMITMENT");
        Require(ProtocolConstants.IsValidSchemaPair(ManifestSchemaVersion, MerkleSchemaVersion)
            && HashAlgorithm == ProtocolConstants.HashAlgorithm && CanonicalizationScheme == ProtocolConstants.CanonicalizationScheme,
            "INVALID_PROTOCOL");
        Require(Publisher.Length == 42 && Publisher.StartsWith("0x", StringComparison.Ordinal)
            && Publisher[2..].All(char.IsAsciiHexDigitLower), "INVALID_PUBLISHER");
        Hash(ManifestDigest);
        Hash(MerkleRoot);
        return CanonicalJson.Digest(this);
    }

    public static string Bytes32(Guid? value) => "0x" + (value ?? Guid.Empty).ToString("N").PadLeft(64, '0');
}

// 不同实现只替换规范序列化与计算。对象语义、排序、版本选择由协议层统一约束。
public interface ISnapshotHasher
{
    string Digest<T>(T value);
    string CaseRoot(ManifestEntry[] ordered, CancellationToken ct = default);
    string DatasetRoot(ShardRef[] ordered);
}

public sealed record Snapshot(Manifest Manifest, string Digest, string Root, CaseShard[] Shards)
{
    private CommittedCases? _computed;
    [System.Text.Json.Serialization.JsonIgnore]
    public int ReusedCaseCount { get; private init; }

    public static Snapshot Build(Guid datasetId, Guid commitId, Guid? parentId, string? parentDigest,
        string changesetDigest, IEnumerable<ManifestEntry> entries, Snapshot? parent = null,
        ISnapshotHasher? hasher = null, CancellationToken ct = default, CommittedCases? persisted = null,
        (Guid Id, string Digest)? restoredFrom = null)
    {
        Require(datasetId != Guid.Empty && commitId != Guid.Empty && commitId != parentId, "INVALID_COMMIT");
        Pair(parentId, parentDigest);
        Hash(changesetDigest);
        var ids = new HashSet<Guid>();
        var paths = new HashSet<string>(StringComparer.Ordinal);
        var groups = new Dictionary<string, List<ManifestEntry>>(StringComparer.Ordinal);
        foreach (var entry in entries)
        {
            ct.ThrowIfCancellationRequested();
            entry.Validate();
            Require(ids.Add(entry.ObjectId), "DUPLICATE_OBJECT_ID");
            Require(paths.Add(entry.RelativePath), "PATH_CONFLICT");
            if (!groups.TryGetValue(entry.CaseId, out var group)) groups[entry.CaseId] = group = [];
            group.Add(entry);
        }
        var refs = new List<ShardRef>();
        var shards = new List<CaseShard>();
        var reusable = persisted ?? parent?._computed;
        if (reusable != null && !reusable.Matches(datasetId, restoredFrom?.Id ?? parentId, restoredFrom?.Digest ?? parentDigest)) reusable = null;
        int reused = 0;
        // 病例顺序按 UTF-8 比较，不能沿用 JCS 对象键的 UTF-16 顺序。
        foreach (var group in groups.OrderBy(x => Encoding.UTF8.GetBytes(x.Key), Utf8Order.Instance))
        {
            var sorted = group.Value.OrderBy(e => e.ObjectId).ToArray();
            var shard = new CaseShard("1.0", "2.0", "RFC8785-JCS", "SHA-256", group.Key, sorted.Length, sorted);
            shards.Add(shard);
            ct.ThrowIfCancellationRequested();
            if (reusable?.Find(group.Key, sorted) is { } prior)
            {
                refs.Add(prior);
                reused++;
                continue;
            }
            refs.Add(new(group.Key, sorted.Length, hasher?.Digest(shard) ?? CanonicalJson.Digest(shard),
                hasher?.CaseRoot(sorted, ct) ?? MerkleTree.Root(sorted)));
        }
        var manifest = new Manifest("4.0", "2.0", "RFC8785-JCS", datasetId, commitId, parentId, parentDigest,
                                    changesetDigest, "SHA-256", ids.Count, refs.ToArray());
        var snapshot = new Snapshot(manifest, hasher?.Digest(manifest) ?? CanonicalJson.Digest(manifest),
            hasher?.DatasetRoot(manifest.CaseShards) ?? MerkleTree.Root(refs, true), shards.ToArray())
        { ReusedCaseCount = reused };
        snapshot._computed = CommittedCases.Calculated(snapshot);
        return snapshot;
    }

    public SubsetManifest Subset(IEnumerable<Guid> selected)
    {
        var wanted = new HashSet<Guid>();
        foreach (var id in selected) Require(wanted.Add(id), "DUPLICATE_OBJECT_ID");
        var items = Shards.SelectMany(s => s.Entries).Where(e => wanted.Contains(e.ObjectId))
            .OrderBy(e => e.ObjectId).ToArray();
        Require(items.Length == wanted.Count, "OBJECT_NOT_IN_MANIFEST");
        return new("1.0", Manifest.DatasetId, Manifest.CommitId, Digest, Manifest.CanonicalizationScheme, items);
    }

    public ReleaseCommitment Commitment(string publisher) =>
        new(Manifest.DatasetId, Manifest.CommitId, Manifest.ParentCommitId, Digest, Root, Manifest.TotalEntryCount,
            Manifest.HashAlgorithm, Manifest.ManifestSchemaVersion, Manifest.MerkleSchemaVersion,
            Manifest.CanonicalizationScheme, publisher.ToLowerInvariant());

    public InclusionProof Prove(Guid objectId)
    {
        for (var i = 0; i < Shards.Length; ++i)
        {
            var shard = Shards[i];
            var j = Array.FindIndex(shard.Entries, e => e.ObjectId == objectId);
            if (j < 0) continue;
            var lower = shard.Entries.Select(e => MerkleTree.Leaf(e)).ToArray();
            var upper = Manifest.CaseShards.Select(r => MerkleTree.Leaf(r, 3)).ToArray();
            return new("2.0", objectId, shard.CaseId, j, lower.Length, Convert.ToHexStringLower(lower[j]),
                shard.Entries[j], MerkleTree.Siblings(lower, j), Manifest.CaseShards[i], i, upper.Length,
                Convert.ToHexStringLower(upper[i]), MerkleTree.Siblings(upper, i), Root);
        }
        throw new ProtocolException("OBJECT_NOT_IN_MANIFEST");
    }

    private sealed class Utf8Order : IComparer<byte[]>
    {
        public static readonly Utf8Order Instance = new();
        public int Compare(byte[]? x, byte[]? y) => x.AsSpan().SequenceCompareTo(y);
    }
}

public sealed record InclusionProof(string MerkleSchemaVersion, Guid ObjectId, string CaseId, int LeafIndex,
    int CaseLeafCount, string LeafHash, ManifestEntry Entry, ProofStep[] CaseSiblings, ShardRef CaseShardRef,
    int ShardIndex, int CaseShardCount, string ShardLeafHash, ProofStep[] DatasetSiblings, string MerkleRoot)
{
    public bool Verify(string expectedRoot)
    {
        if (Entry == null || CaseShardRef == null || CaseSiblings == null || DatasetSiblings == null ||
            CaseSiblings.Any(s => s == null) || DatasetSiblings.Any(s => s == null) ||
            MerkleSchemaVersion != "2.0" || MerkleRoot != expectedRoot || ObjectId != Entry.ObjectId
            || CaseId != Entry.CaseId || CaseId != CaseShardRef.CaseId || CaseLeafCount != CaseShardRef.EntryCount)
            return false;
        try
        {
            Entry.Validate();
            Hash(CaseShardRef.CaseManifestDigest);
            var leaf = MerkleTree.Leaf(Entry);
            var upper = MerkleTree.Leaf(CaseShardRef, 3);
            return Convert.ToHexStringLower(leaf) == LeafHash && Convert.ToHexStringLower(upper) == ShardLeafHash
                && MerkleTree.Fold(leaf, LeafIndex, CaseLeafCount, CaseSiblings) == CaseShardRef.CaseMerkleRoot
                && MerkleTree.Fold(upper, ShardIndex, CaseShardCount, DatasetSiblings) == expectedRoot;
        }
        catch (ProtocolException) { return false; }
    }
}
