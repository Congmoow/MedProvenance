using MedProvenance.Worker;

using var host = WorkerHost.Create(args).Build();
await host.RunAsync();
