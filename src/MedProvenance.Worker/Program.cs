using MedProvenance.Infrastructure;
using MedProvenance.Infrastructure.Options;
using MedProvenance.Worker;

var builder = Host.CreateApplicationBuilder(args);

builder.Services.Configure<DatabaseOptions>(builder.Configuration.GetSection(DatabaseOptions.SectionName));
builder.Services.Configure<StorageOptions>(builder.Configuration.GetSection(StorageOptions.SectionName));
builder.Services.Configure<TemporalOptions>(builder.Configuration.GetSection(TemporalOptions.SectionName));
builder.Services.AddMedProvenanceInfrastructure();
builder.Services.AddHostedService<TemporalWorkerHostService>();

var host = builder.Build();
await host.RunAsync();
