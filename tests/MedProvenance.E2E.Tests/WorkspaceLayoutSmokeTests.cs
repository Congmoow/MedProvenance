using MedProvenance.Infrastructure;
using Xunit;

namespace MedProvenance.E2E.Tests;

public sealed class WorkspaceLayoutSmokeTests
{
    [Fact]
    public void AuthoritativeContractsAndFrozenFixtures_ArePresentInWorkspace()
    {
        var required = new[]
        {
            Path.Combine("docs", "contracts", "greenfield-baseline.sql"),
            Path.Combine("docs", "contracts", "signer-sqlite-schema.sql"),
            Path.Combine("docs", "contracts", "openapi.yaml"),
            Path.Combine("docs", "fixtures", "archive-v4", "manifest-v4-test-vectors.json"),
            Path.Combine("docs", "fixtures", "archive-v3", "manifest-v3-test-vectors.json"),
            Path.Combine("docs", "fixtures", "archive-v1", "merkle-v1-test-vectors.json"),
        };

        foreach (var relativePath in required)
        {
            var resolved = GreenfieldSchemaLocator.LocateFile(relativePath);
            Assert.True(File.Exists(resolved), $"Missing authoritative artifact: {relativePath}");
        }
    }
}
