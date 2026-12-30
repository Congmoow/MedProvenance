using Microsoft.Extensions.DependencyInjection;
using MedProvenance.Application.Abstractions;
using MedProvenance.HashInterop;

namespace MedProvenance.Infrastructure;

public static class GreenfieldSchemaLocator
{
    public static string LocateFile(string relativePathFromRepoRoot)
    {
        var dir = new DirectoryInfo(AppContext.BaseDirectory);
        while (dir is not null)
        {
            var candidate = Path.Combine(dir.FullName, relativePathFromRepoRoot);
            if (File.Exists(candidate))
            {
                return candidate;
            }
            dir = dir.Parent;
        }

        throw new FileNotFoundException(
            $"Unable to locate '{relativePathFromRepoRoot}' walking upward from '{AppContext.BaseDirectory}'.");
    }

    public static string LocateGreenfieldBaselineSql() =>
        LocateFile(Path.Combine("docs", "contracts", "greenfield-baseline.sql"));

    public static string LocateSignerSqliteSchemaSql() =>
        LocateFile(Path.Combine("docs", "contracts", "signer-sqlite-schema.sql"));
}

public static class DependencyInjection
{
    public static IServiceCollection AddMedProvenanceInfrastructure(this IServiceCollection services)
    {
        services.AddSingleton<IPlatformClock, SystemPlatformClock>();
        services.AddSingleton<ISqlConnectionFactory, RuntimeConnections>();
        services.AddSingleton<ObjectStorage>();
        services.AddSingleton<IObjectStoragePort>(sp => sp.GetRequiredService<ObjectStorage>());
        services.AddSingleton<PlatformReadiness>();
        services.AddOptions<OrthancOptions>().BindConfiguration("Orthanc");
        services.AddSingleton<OrthancProjection>();
        services.AddOptions<Chain.ChainOptions>().BindConfiguration("Chain");
        services.AddSingleton<ChainServices>();
        services.AddScoped<Releases>();
        services.AddScoped<Abandonment>();
        services.AddScoped<EvidenceService>();
        services.AddScoped<Verifications>();
        services.AddScoped<Experiments>();
        services.AddScoped<Withdrawals>();
        services.AddScoped<Exports>();
        services.AddScoped<VersionIndexes>();
        services.AddSingleton<IHashEngine>(_ => HashEngines.Configured());
        return services;
    }
}
