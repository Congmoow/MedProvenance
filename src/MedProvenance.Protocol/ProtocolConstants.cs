using System.Security.Cryptography;
using System.Text;

namespace MedProvenance.Protocol;

/// <summary>
/// Authoritative protocol constants aligned with docs/03-data-model-and-version-specification.md,
/// docs/06-merkle-tree-specification.md, and packages/contracts/src/AnchorRegistry.sol (D-091).
/// </summary>
public static class ProtocolConstants
{
    public const string CanonicalizationScheme = "RFC8785-JCS";
    public const string HashAlgorithm = "SHA-256";
    public const string ObjectStateSchemaVersion = "1.0";
    public const string ChangesetSchemaVersion = "1.0";
    public const string SubsetManifestSchemaVersion = "1.0";
    public const string CaseShardSchemaVersion = "1.0";

    // Current formal baseline (D-091: Case-Sharded Manifest v4 + Merkle v2)
    public const string ManifestV4SchemaVersion = "4.0";
    public const string MerkleV2SchemaVersion = "2.0";
    public const uint OnChainManifestV4Code = 0x0400; // 1024
    public const uint OnChainMerkleV2Code = 0x0200;   // 512

    // Retained flat comparison baseline (Manifest v3 + Merkle v1)
    public const string ManifestV3SchemaVersion = "3.0";
    public const string MerkleV1SchemaVersion = "1.0";
    public const uint OnChainManifestV3Code = 0x0300; // 768
    public const uint OnChainMerkleV1Code = 0x0100;   // 256

    // Merkle domain separation prefixes (aligned with docs/06-merkle-tree-specification.md)
    public const byte MerkleLeafDomain = 0x00;
    public const byte MerkleNodeDomain = 0x01;
    public const byte MerkleEmptyDomain = 0x02;
    public const byte MerkleV2CaseLeafDomain = 0x03;

    public const string MerkleV1EmptySentinel = "MVM-MERKLE-V1-EMPTY";
    public const string MerkleV2EmptySentinel = "MVM-MERKLE-V2-EMPTY";

    public const long MaxSafeInteger = 9_007_199_254_740_991L; // 2^53 - 1

    public static bool IsValidSchemaPair(string manifestSchemaVersion, string merkleSchemaVersion) =>
        (manifestSchemaVersion == ManifestV4SchemaVersion && merkleSchemaVersion == MerkleV2SchemaVersion) ||
        (manifestSchemaVersion == ManifestV3SchemaVersion && merkleSchemaVersion == MerkleV1SchemaVersion);

    public static bool IsValidOnChainSchemaPair(uint manifestSchemaCode, uint merkleSchemaCode) =>
        (manifestSchemaCode == OnChainManifestV4Code && merkleSchemaCode == OnChainMerkleV2Code) ||
        (manifestSchemaCode == OnChainManifestV3Code && merkleSchemaCode == OnChainMerkleV1Code);

    public static string Sha256Hex(ReadOnlySpan<byte> payload)
    {
        Span<byte> hash = stackalloc byte[32];
        SHA256.HashData(payload, hash);
        return Convert.ToHexStringLower(hash);
    }

    public static string ComputeEmptyMerkleV1RootHex()
    {
        var sentinel = Encoding.UTF8.GetBytes(MerkleV1EmptySentinel);
        var buf = new byte[1 + sentinel.Length];
        buf[0] = MerkleEmptyDomain;
        sentinel.CopyTo(buf, 1);
        return Sha256Hex(buf);
    }

    public static string ComputeEmptyMerkleV2RootHex()
    {
        var sentinel = Encoding.UTF8.GetBytes(MerkleV2EmptySentinel);
        var buf = new byte[1 + sentinel.Length];
        buf[0] = MerkleEmptyDomain;
        sentinel.CopyTo(buf, 1);
        return Sha256Hex(buf);
    }
}
