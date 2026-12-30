using MedProvenance.Worker;
using MedProvenance.Diagnostics;

using var diagnostics = PlatformTrace.Enable(PlatformService.Worker);
using var host = WorkerHost.Create(args).Build();
await host.RunAsync();
