namespace MedProvenance.Domain;

/// <summary>
/// All 35 authoritative HTTP/domain error codes aligned with docs/contracts/errors.md and OpenAPI 3.1.
/// </summary>
public static class ErrorCodes
{
    public const string Unauthenticated = "UNAUTHENTICATED";
    public const string Forbidden = "FORBIDDEN";
    public const string NotFound = "NOT_FOUND";
    public const string RefMoved = "REF_MOVED";
    public const string WorkspaceMoved = "WORKSPACE_MOVED";
    public const string WorkspaceBusy = "WORKSPACE_BUSY";
    public const string ObjectConflict = "OBJECT_CONFLICT";
    public const string PathConflict = "PATH_CONFLICT";
    public const string VersionImmutable = "VERSION_IMMUTABLE";
    public const string RestoreRestartRequired = "RESTORE_RESTART_REQUIRED";
    public const string IdempotencyKeyReused = "IDEMPOTENCY_KEY_REUSED";
    public const string InvalidStateTransition = "INVALID_STATE_TRANSITION";
    public const string ManifestMismatch = "MANIFEST_MISMATCH";
    public const string BranchNameExists = "BRANCH_NAME_EXISTS";
    public const string SourceRefMoved = "SOURCE_REF_MOVED";
    public const string BranchArchived = "BRANCH_ARCHIVED";
    public const string MainArchiveForbidden = "MAIN_ARCHIVE_FORBIDDEN";
    public const string AbandonmentUnsafe = "ABANDONMENT_UNSAFE";
    public const string FileQuarantined = "FILE_QUARANTINED";
    public const string SubjectSplitLeakage = "SUBJECT_SPLIT_LEAKAGE";
    public const string IdempotencyKeyRequired = "IDEMPOTENCY_KEY_REQUIRED";
    public const string AnnotationTargetRequired = "ANNOTATION_TARGET_REQUIRED";
    public const string AnnotationTargetMissing = "ANNOTATION_TARGET_MISSING";
    public const string AnnotationTargetStale = "ANNOTATION_TARGET_STALE";
    public const string InvalidTargetOrder = "INVALID_TARGET_ORDER";
    public const string EmptyChangeset = "EMPTY_CHANGESET";
    public const string BranchNameInvalid = "BRANCH_NAME_INVALID";
    public const string BaseCommitNotReady = "BASE_COMMIT_NOT_READY";
    public const string SourceCommitNotReachable = "SOURCE_COMMIT_NOT_REACHABLE";
    public const string RestoreOutsideBranchHistory = "RESTORE_OUTSIDE_BRANCH_HISTORY";
    public const string FileNotInDataset = "FILE_NOT_IN_DATASET";
    public const string ValidationError = "VALIDATION_ERROR";
    public const string InternalError = "INTERNAL_ERROR";
    public const string DependencyUnavailable = "DEPENDENCY_UNAVAILABLE";
    public const string EvidenceUnavailable = "EVIDENCE_UNAVAILABLE";

    public static readonly IReadOnlyList<string> All =
    [
        Unauthenticated, Forbidden, NotFound, RefMoved, WorkspaceMoved, WorkspaceBusy,
        ObjectConflict, PathConflict, VersionImmutable, RestoreRestartRequired,
        IdempotencyKeyReused, InvalidStateTransition, ManifestMismatch, BranchNameExists,
        SourceRefMoved, BranchArchived, MainArchiveForbidden, AbandonmentUnsafe,
        FileQuarantined, SubjectSplitLeakage, IdempotencyKeyRequired, AnnotationTargetRequired,
        AnnotationTargetMissing, AnnotationTargetStale, InvalidTargetOrder, EmptyChangeset,
        BranchNameInvalid, BaseCommitNotReady, SourceCommitNotReachable,
        RestoreOutsideBranchHistory, FileNotInDataset, ValidationError, InternalError,
        DependencyUnavailable, EvidenceUnavailable,
    ];
}
