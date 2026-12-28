namespace MedProvenance.Infrastructure.Options;

public sealed class DatabaseOptions
{
    public const string SectionName = "Database";
    public string ConnectionString { get; set; } = string.Empty;
    public string RuntimeRole { get; set; } = "mvm_runtime";
}

public sealed class StorageOptions
{
    public const string SectionName = "Storage";
    public string Endpoint { get; set; } = "http://127.0.0.1:9000";
    public string DatasetsBucket { get; set; } = "mvm-datasets";
    public string StagingBucket { get; set; } = "mvm-staging";
    public string AccessKey { get; set; } = string.Empty;
    public string SecretKey { get; set; } = string.Empty;
    public bool RequireVersioning { get; set; } = true;
}

public sealed class OidcOptions
{
    public const string SectionName = "Oidc";
    public string Issuer { get; set; } = "http://127.0.0.1:8090";
    public string Audience { get; set; } = "mvm-platform";
    public string ClientId { get; set; } = "mvm-web-dev";
}

public sealed class TemporalOptions
{
    public const string SectionName = "Temporal";
    public string TargetHost { get; set; } = "127.0.0.1:7233";
    public string Namespace { get; set; } = "default";
    public string DefaultTaskQueue { get; set; } = "mvm-default";
    public string ImagingQcTaskQueue { get; set; } = "mvm-imaging-qc";
    public bool EnableImagingQc { get; set; } = true;
}
