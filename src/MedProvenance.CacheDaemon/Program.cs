using MedProvenance.CacheDaemon;
using MedProvenance.HashInterop;

var builder = Host.CreateApplicationBuilder(args);
builder.Services.AddSingleton<IHashEngine, ManagedStreamingHashEngine>();
builder.Services.AddHostedService<CacheDaemonService>();

var host = builder.Build();
await host.RunAsync();
