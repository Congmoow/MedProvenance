namespace MedProvenance.Domain;

/// <summary>
/// Core domain enums mirroring the 42-table PostgreSQL greenfield-baseline.sql constraints.
/// </summary>
public enum PlatformRole
{
    Researcher,
    DataSteward,
    Reviewer,
    SysAdmin,
}

public enum FileContentStatus
{
    Uploading,
    Ready,
    Quarantined,
    Purged,
}

public enum ObjectType
{
    Case,
    Image,
    Annotation,
    Metadata,
    Other,
}

public enum ObjectFormat
{
    Dicom,
    NIfTI,
    Json,
    Csv,
    Png,
    Other,
}

public enum ChangeType
{
    Added,
    Modified,
    Deleted,
    Moved,
    MovedAndModified,
    Unchanged,
}

public enum ActorKind
{
    Human,
    QcWorker,
    AiAgent,
}

public enum RefKind
{
    Main,
    Work,
}

public enum RefState
{
    Active,
    Archived,
}

public enum DerivedIndexType
{
    ObjectHistory,
    CaseHistory,
    Diff,
    Stats,
    MerkleTree,
}

public enum ReleaseStatus
{
    Pending,
    ReadyToAnchor,
    Submitted,
    Confirmed,
    Released,
    Retryable,
    Failed,
    ReconcileFailed,
    Abandoned,
}

public enum VerificationScope
{
    Full,
    EvidenceReplay,
}

public sealed class MedProvenanceException(string code, int httpStatusCode, string message, object? details = null)
    : Exception(message)
{
    public string Code { get; } = code;
    public int HttpStatusCode { get; } = httpStatusCode;
    public object? Details { get; } = details;
}
