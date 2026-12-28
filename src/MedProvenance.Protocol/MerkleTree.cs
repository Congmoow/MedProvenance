using System.Security.Cryptography;
using static MedProvenance.Protocol.ProtocolValidation;

namespace MedProvenance.Protocol;

public sealed record ProofStep(string Position, string Hash);

public static class MerkleTree
{
    public static byte[] Leaf<T>(T obj, byte domain = ProtocolConstants.MerkleLeafDomain)
    {
        var data = CanonicalJson.Bytes(obj);
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        hash.AppendData([domain]);
        hash.AppendData(data);
        return hash.GetHashAndReset();
    }

    private static byte[] Node(byte[] left, byte[] right)
    {
        Span<byte> input = stackalloc byte[65];
        input[0] = ProtocolConstants.MerkleNodeDomain;
        left.CopyTo(input[1..]);
        right.CopyTo(input[33..]);
        return SHA256.HashData(input);
    }

    private static byte[][] Next(byte[][] level)
    {
        var parents = new byte[(level.Length + 1) / 2][];
        for (var i = 0; i < level.Length; i += 2)
            parents[i / 2] = Node(level[i], level[Math.Min(i + 1, level.Length - 1)]);
        return parents;
    }

    public static string Root<T>(IEnumerable<T> ordered, bool upper = false)
    {
        var domain = upper ? ProtocolConstants.MerkleV2CaseLeafDomain : ProtocolConstants.MerkleLeafDomain;
        var current = ordered.Select(e => Leaf(e, domain)).ToArray();
        if (current.Length == 0) return upper ? ProtocolConstants.ComputeEmptyMerkleV2RootHex()
                                             : ProtocolConstants.ComputeEmptyMerkleV1RootHex();
        while (current.Length > 1) current = Next(current);
        return Convert.ToHexStringLower(current[0]);
    }

    public sealed class Paths
    {
        private readonly List<byte[][]> _levels = [];
        public Paths(byte[][] leaves)
        {
            Require(leaves.Length > 0, "EMPTY_PROOF_TREE");
            _levels.Add(leaves);
            while (_levels[^1].Length > 1) _levels.Add(Next(_levels[^1]));
        }
        public int Height => _levels.Count;
        public string Root => Convert.ToHexStringLower(_levels[^1][0]);
        public ProofStep[] For(int index)
        {
            Require(index >= 0 && index < _levels[0].Length, "INVALID_LEAF_INDEX");
            var steps = new List<ProofStep>();
            foreach (var level in _levels)
            {
                if (level.Length == 1) break;
                var sibling = level[Math.Min(index ^ 1, level.Length - 1)];
                steps.Add(new(index % 2 == 0 ? "RIGHT" : "LEFT", Convert.ToHexStringLower(sibling)));
                index /= 2;
            }
            return steps.ToArray();
        }
    }

    public static ProofStep[] Siblings(byte[][] level, int index) => new Paths(level).For(index);

    public static string Fold(byte[] leaf, int index, int count, IReadOnlyList<ProofStep> path)
    {
        Require(index >= 0 && index < count, "INVALID_LEAF_INDEX");
        foreach (var step in path)
        {
            Require(count > 1 && step.Position == (index % 2 == 0 ? "RIGHT" : "LEFT"), "INVALID_PROOF_POSITION");
            Hash(step.Hash);
            var sibling = Convert.FromHexString(step.Hash);
            if ((index ^ 1) >= count) Require(leaf.AsSpan().SequenceEqual(sibling), "INVALID_DUPLICATE");
            leaf = index % 2 == 0 ? Node(leaf, sibling) : Node(sibling, leaf);
            index /= 2;
            count = count / 2 + count % 2;
        }
        Require(count == 1, "INVALID_PROOF_DEPTH");
        return Convert.ToHexStringLower(leaf);
    }
}
