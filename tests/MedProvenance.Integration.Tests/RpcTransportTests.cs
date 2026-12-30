using System.Net;
using MedProvenance.Chain;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Http;
using Microsoft.Extensions.Logging;
using Xunit;

namespace MedProvenance.Integration.Tests;

public sealed class RpcTransportTests
{
    [Theory]
    [InlineData("eth_chainId", 1, 2, true)]
    [InlineData("eth_chainId", 2, 2, false)]
    [InlineData("eth_sendRawTransaction", 1, 1, false)]
    [InlineData("unlisted", 1, 1, false)]
    public async Task RetriesOnlyInterruptedReads(string method, int failures, int attempts, bool succeeds)
    {
        // 只测试回环传输边界。端点不连接链，不使用交易原文或任何签名材料。
        var builder = WebApplication.CreateSlimBuilder();
        builder.Logging.ClearProviders();
        builder.WebHost.ConfigureKestrel(server => server.Listen(IPAddress.Loopback, 0));
        await using var app = builder.Build();
        var received = 0;
        app.MapPost("/", async context =>
        {
            await context.Request.Body.CopyToAsync(Stream.Null);
            if (Interlocked.Increment(ref received) <= failures)
            {
                context.Response.ContentLength = 100;
                await context.Response.WriteAsync("{");
                await context.Response.Body.FlushAsync();
                context.Abort();
                return;
            }
            await context.Response.WriteAsJsonAsync(new { jsonrpc = "2.0", id = 1, result = "0x1" });
        });
        await app.StartAsync();
        try
        {
            using var node = new Besu(new Deployment(null!, null!, "", "",
                new Uri(Assert.Single(app.Urls)), TimeSpan.FromSeconds(8)));
            if (succeeds)
                Assert.Equal("0x1", (await node.RpcAsync(method, CancellationToken.None)).GetString());
            else
                Assert.Equal(method, (await Assert.ThrowsAsync<ChainReadException>(
                    () => node.RpcAsync(method, CancellationToken.None))).Operation);
            Assert.Equal(attempts, received);
        }
        finally { await app.StopAsync(); }
    }
}
