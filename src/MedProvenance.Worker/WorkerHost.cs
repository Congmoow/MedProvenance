using MedProvenance.Application;
using MedProvenance.Infrastructure;
using MedProvenance.Infrastructure.Options;

namespace MedProvenance.Worker;

public static class WorkerHost
{
    public static HostApplicationBuilder Create(string[] args)
    {
        var builder = Host.CreateApplicationBuilder(args);
        builder.Services.Configure<DatabaseOptions>(builder.Configuration.GetSection(DatabaseOptions.SectionName));
        builder.Services.Configure<StorageOptions>(builder.Configuration.GetSection(StorageOptions.SectionName));
        builder.Services.Configure<TemporalOptions>(builder.Configuration.GetSection(TemporalOptions.SectionName));
        builder.Services.AddMedProvenanceInfrastructure();
        Dapper.DefaultTypeMap.MatchNamesWithUnderscores = true;
        builder.Services.AddScoped<PlatformSession>();
        builder.Services.AddScoped<ContentStore>();
        builder.Services.AddScoped<Workspaces>();
        builder.Services.AddScoped<CommitProcessor>();
        builder.Services.AddScoped<History>();
        builder.Services.AddScoped<ReleaseProcessor>();
        builder.Services.AddScoped<FenceProcessor>();
        builder.Services.Configure<SignerEndpoint>(builder.Configuration.GetSection("Signer"));
        builder.Services.AddSingleton<InstitutionalSigner>();
        builder.Services.AddSingleton<ReleaseActivities>();
        builder.Services.AddSingleton<EvidenceActivities>();
        builder.Services.AddSingleton<ImagingActivities>();
        builder.Services.AddSingleton(new ImportPolicy(builder.Environment.IsDevelopment() || builder.Environment.IsEnvironment("Test"),
            (builder.Configuration.GetSection("Imports:ApprovedTestReports").Get<string[]>() ?? []).ToHashSet()));
        builder.Services.AddSingleton<CommitActivities>();
        builder.Services.AddHostedService<TemporalWorkerHostService>();
        return builder;
    }
}
