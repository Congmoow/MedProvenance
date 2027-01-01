using System.Net;
using System.Text.Json;
using System.Text.RegularExpressions;
using MedProvenance.Api;
using MedProvenance.Infrastructure;
using MedProvenance.Signer;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.AspNetCore.Routing;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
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
    public void EndpointsMatchOpenApiOperations()
    {
        var actual = new Dictionary<string, string>(StringComparer.Ordinal);
        var routes = _factory.Services.GetRequiredService<EndpointDataSource>();
        foreach (var route in routes.Endpoints.OfType<RouteEndpoint>())
        {
            var path = route.RoutePattern.RawText!;
            if (!path.StartsWith("/api/v1/", StringComparison.Ordinal)) continue;
            var name = route.Metadata.GetMetadata<IEndpointNameMetadata>()?.EndpointName;
            var isPublic = path is "/api/v1/auth/configuration" or "/api/v1/system/protocol";
            Assert.Equal(!isPublic, route.Metadata.GetOrderedMetadata<IAuthorizeData>().Count > 0);
            if (name == null)
            {
                Assert.True(path is "/api/v1/system/protocol" or "/api/v1/downloads/{token}", path);
                continue;
            }
            var method = Assert.Single(route.Metadata.GetMetadata<IHttpMethodMetadata>()!.HttpMethods);
            actual.Add(name, method + " " + Regex.Replace(path["/api/v1".Length..].TrimEnd('/'), @"\{[^}]+\}", "{}"));
        }
        Assert.Equal(69, actual.Count);
        if (Environment.GetEnvironmentVariable("MVM_EXPECTED_ROUTES") is not { } json) return;
        var expected = JsonSerializer.Deserialize<Dictionary<string, string>>(json)!;
        Assert.Equal(actual.Count, expected.Count);
        foreach (var (name, route) in expected) Assert.Equal(route, actual[name]);
        if (Environment.GetEnvironmentVariable("MVM_ROUTE_RESULT") is { } receipt)
            File.WriteAllText(receipt, expected.Count.ToString(System.Globalization.CultureInfo.InvariantCulture));
    }

    [Fact]
    public async Task DiscoveryReturnsOnlyPublicSettings()
    {
        using var client = _factory.CreateClient();
        using var response = await client.GetAsync("/api/v1/auth/configuration");
        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        using var data = JsonDocument.Parse(await response.Content.ReadAsStringAsync());
        Assert.Equal(["audience", "client_id", "issuer"], data.RootElement.EnumerateObject().Select(x => x.Name).Order());
    }

    [Theory]
    [InlineData("/api/v1/users/me")]
    [InlineData("/api/v1/datasets")]
    [InlineData("/api/v1/datasets/018f2b1c-0000-7000-8000-000000000001")]
    [InlineData("/api/v1/datasets/018f2b1c-0000-7000-8000-000000000001/refs")]
    public async Task MissingIdentityIsRejectedBeforeOpeningStorage(string path)
    {
        using var client = _factory.CreateClient();
        using var response = await client.GetAsync(path);
        Assert.Equal(HttpStatusCode.Unauthorized, response.StatusCode);
        using var data = JsonDocument.Parse(await response.Content.ReadAsStringAsync());
        Assert.Equal("UNAUTHENTICATED", data.RootElement.GetProperty("code").GetString());
        Assert.True(Guid.TryParse(data.RootElement.GetProperty("request_id").GetString(), out _));
    }

    [Fact]
    public async Task ProductionDoesNotTrustAnHttpMockOrBreakPublicHealth()
    {
        using var factory = _factory.WithWebHostBuilder(builder =>
            builder.UseSetting("environment", "Production"));
        using var client = factory.CreateClient();
        Assert.Equal(HttpStatusCode.OK, (await client.GetAsync("/healthz")).StatusCode);
        client.DefaultRequestHeaders.Authorization = new("Bearer", "invalid");
        Assert.Equal(HttpStatusCode.Unauthorized, (await client.GetAsync("/api/v1/users/me")).StatusCode);
        Assert.Equal(HttpStatusCode.Unauthorized, (await client.PostAsync("/api/v1/datasets", null)).StatusCode);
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
            Assert.Equal(["anchor_fence", "attempt", "nonce_recovery", "wallet"], tables);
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
