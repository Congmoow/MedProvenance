using System.Text.Json;

namespace MedProvenance.Protocol;

/// <summary>病例抽检只需要原始分片和上层路径，期望根必须独立固定。</summary>
public sealed record CaseProof(ShardRef Reference, int ShardIndex, int CaseShardCount, ProofStep[] DatasetSiblings)
{
    public bool Verify(ReadOnlySpan<byte> original, string trustedRoot, ISnapshotHasher? engine = null)
    {
        if (Reference == null || DatasetSiblings == null || DatasetSiblings.Any(step => step == null) ||
            ProtocolConstants.Sha256Hex(original) != Reference.CaseManifestDigest) return false;
        try
        {
            var shard = JsonSerializer.Deserialize<CaseShard>(original, CanonicalJson.Options);
            if (shard is not
                {
                    CaseShardSchemaVersion: "1.0", MerkleSchemaVersion: "2.0", HashAlgorithm: "SHA-256",
                    CanonicalizationScheme: "RFC8785-JCS"
                } || shard.CaseId != Reference.CaseId ||
                shard.EntryCount != Reference.EntryCount || shard.EntryCount < 1 ||
                shard.Entries.Length != shard.EntryCount || !original.SequenceEqual(CanonicalJson.Bytes(shard))) return false;
            Guid previous = default;
            HashSet<string> paths = new(StringComparer.Ordinal);
            foreach (var entry in shard.Entries)
            {
                if (entry == null || entry.CaseId != shard.CaseId || entry.ObjectId.CompareTo(previous) <= 0 ||
                    !paths.Add(entry.RelativePath)) return false;
                entry.Validate();
                previous = entry.ObjectId;
            }
            var lower = engine?.CaseRoot(shard.Entries) ?? MerkleTree.Root(shard.Entries);
            if (lower != Reference.CaseMerkleRoot) return false;
            return MerkleTree.Fold(MerkleTree.Leaf(Reference, ProtocolConstants.MerkleV2CaseLeafDomain),
                ShardIndex, CaseShardCount, DatasetSiblings) == trustedRoot;
        }
        catch (Exception ex) when (ex is ProtocolException or JsonException or ArgumentException) { return false; }
    }

    public static CaseProof From(InclusionProof proof) =>
        new(proof.CaseShardRef, proof.ShardIndex, proof.CaseShardCount, proof.DatasetSiblings);
}
