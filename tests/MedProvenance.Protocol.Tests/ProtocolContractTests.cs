using System.Text;
using System.Text.Json;
using MedProvenance.Domain;
using MedProvenance.HashInterop;
using MedProvenance.Protocol;
using Xunit;

namespace MedProvenance.Protocol.Tests;

public sealed class ProtocolContractTests
{
    private static string LocateRepoFile(params string[] parts)
    {
        var dir = new DirectoryInfo(AppContext.BaseDirectory);
        while (dir is not null)
        {
            var candidate = Path.Combine([dir.FullName, .. parts]);
            if (File.Exists(candidate))
            {
                return candidate;
            }
            dir = dir.Parent;
        }

        throw new FileNotFoundException($"Could not locate repo file: {Path.Combine(parts)}");
    }

    [Fact]
    public void SchemaPairs_AllowOnlyV4M2AndV3M1()
    {
        Assert.True(ProtocolConstants.IsValidSchemaPair("4.0", "2.0"));
        Assert.True(ProtocolConstants.IsValidSchemaPair("3.0", "1.0"));
        Assert.False(ProtocolConstants.IsValidSchemaPair("4.0", "1.0"));
        Assert.False(ProtocolConstants.IsValidSchemaPair("3.0", "2.0"));

        Assert.True(ProtocolConstants.IsValidOnChainSchemaPair(0x0400, 0x0200));
        Assert.True(ProtocolConstants.IsValidOnChainSchemaPair(0x0300, 0x0100));
        Assert.False(ProtocolConstants.IsValidOnChainSchemaPair(0x0400, 0x0100));
        Assert.False(ProtocolConstants.IsValidOnChainSchemaPair(0x0300, 0x0200));
    }

    [Fact]
    public void EmptyMerkleRoots_MatchFrozenV1AndV4Fixtures()
    {
        using var v1Doc = JsonDocument.Parse(File.ReadAllText(LocateRepoFile("docs", "fixtures", "archive-v1", "merkle-v1-test-vectors.json")));
        var v1Empty = v1Doc.RootElement.GetProperty("vectors")
            .EnumerateArray()
            .First(v => v.GetProperty("id").GetString() == "empty-tree")
            .GetProperty("expected_root").GetString();
        Assert.Equal(v1Empty, ProtocolConstants.ComputeEmptyMerkleV1RootHex());

        using var v4Doc = JsonDocument.Parse(File.ReadAllText(LocateRepoFile("docs", "fixtures", "archive-v4", "merkle-v2-test-vectors.json")));
        var v2Empty = v4Doc.RootElement.GetProperty("vectors")
            .EnumerateArray()
            .First(v => v.GetProperty("id").GetString() == "empty")
            .GetProperty("expected_merkle_root").GetString();
        Assert.Equal(v2Empty, ProtocolConstants.ComputeEmptyMerkleV2RootHex());
    }

    [Fact]
    public void ErrorCodes_MatchAll35AuthoritativeCodesWithoutDuplicates()
    {
        Assert.Equal(35, ErrorCodes.All.Count);
        Assert.Equal(35, ErrorCodes.All.Distinct(StringComparer.Ordinal).Count());
    }

    [Fact]
    public async Task ManagedStreamingHashEngine_MatchesSha256Hex()
    {
        var tempFile = Path.Combine(Path.GetTempPath(), $"mvm-hash-smoke-{Guid.NewGuid():N}.bin");
        try
        {
            var payload = Encoding.UTF8.GetBytes("MedProvenance-Greenfield-Stage1A-Smoke");
            await File.WriteAllBytesAsync(tempFile, payload);

            var engine = new ManagedStreamingHashEngine();
            var (sha, size) = await engine.HashFileSha256Async(tempFile);
            Assert.Equal(payload.Length, size);
            Assert.Equal(ProtocolConstants.Sha256Hex(payload), sha);
        }
        finally
        {
            if (File.Exists(tempFile))
            {
                File.Delete(tempFile);
            }
        }
    }
}
