using System.Net;
using System.Text.Json;
using MedProvenance.Api;
using MedProvenance.Infrastructure;
using MedProvenance.Signer;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.Extensions.Configuration;
using Xunit;

namespace MedProvenance.Integration.Tests;

public sealed class HostAndSchemaSmokeTests : IClassFixture<WebApplicationFactory<ApiHostMarker>>
{
    private readonly WebApplicationFactory<ApiHostMarker> _factory;

    public HostAndSchemaSmokeTests(WebApplicationFactory<ApiHostMarker> factory)
    {
        _factory = factory;
    }

    [Fact]
    public async Task ApiHealthzAndFailClosedReadyz_BehavePerContract()
    {
        using var client = _factory.CreateClient();

        var healthRes = await client.GetAsync("/healthz");
        Assert.Equal(HttpStatusCode.OK, healthRes.StatusCode);
        using var healthJson = JsonDocument.Parse(await healthRes.Content.ReadAsStringAsync());
        Assert.Equal("4.0", healthJson.RootElement.GetProperty("manifestSchemaVersion").GetString());
        Assert.Equal("2.0", healthJson.RootElement.GetProperty("merkleSchemaVersion").GetString());

        var readyRes = await client.GetAsync("/readyz");
        Assert.Equal(HttpStatusCode.ServiceUnavailable, readyRes.StatusCode);
        using var readyJson = JsonDocument.Parse(await readyRes.Content.ReadAsStringAsync());
        Assert.Equal("DEPENDENCY_UNAVAILABLE", readyJson.RootElement.GetProperty("code").GetString());

        var protoRes = await client.GetAsync("/api/v1/system/protocol");
        Assert.Equal(HttpStatusCode.OK, protoRes.StatusCode);
        using var protoJson = JsonDocument.Parse(await protoRes.Content.ReadAsStringAsync());
        Assert.Equal(35, protoJson.RootElement.GetProperty("errorCodeCount").GetInt32());
    }

    [Fact]
    public async Task SignerLogStore_InitializesWalDatabaseFromContractSchema()
    {
        var greenfieldSql = GreenfieldSchemaLocator.LocateGreenfieldBaselineSql();
        var signerSql = GreenfieldSchemaLocator.LocateSignerSqliteSchemaSql();
        Assert.True(File.Exists(greenfieldSql));
        Assert.True(File.Exists(signerSql));

        var tempDir = Path.Combine(Path.GetTempPath(), $"mvm-signer-test-{Guid.NewGuid():N}");
        var dbPath = Path.Combine(tempDir, "signer.sqlite");
        try
        {
            var store = new SignerLogStore(dbPath);
            await store.InitializeFromSchemaFileAsync(signerSql);
            var (journalMode, tables) = await store.InspectAsync();
            Assert.Equal("wal", journalMode, ignoreCase: true);
            Assert.Equal(["anchor_fence", "attempt", "wallet"], tables);
        }
        finally
        {
            if (Directory.Exists(tempDir))
            {
                Directory.Delete(tempDir, recursive: true);
            }
        }
    }

    [Fact]
    public async Task Readyz_RemainsFailClosed_WhenConnectionStringIsOnlyConfigured()
    {
        using var factory = _factory.WithWebHostBuilder(builder =>
            builder.ConfigureAppConfiguration((_, configuration) =>
                configuration.AddInMemoryCollection(new Dictionary<string, string?>
                {
                    ["Database:ConnectionString"] = "Host=unreachable;Database=not-used",
                })));
        using var client = factory.CreateClient();

        var response = await client.GetAsync("/readyz");

        Assert.Equal(HttpStatusCode.ServiceUnavailable, response.StatusCode);
        using var json = JsonDocument.Parse(await response.Content.ReadAsStringAsync());
        Assert.Equal("DEPENDENCY_UNAVAILABLE", json.RootElement.GetProperty("code").GetString());
        Assert.DoesNotContain("unreachable", json.RootElement.GetProperty("message").GetString());
    }
}
