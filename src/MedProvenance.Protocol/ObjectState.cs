using System.Text;
using System.Text.Json;
using static MedProvenance.Protocol.ProtocolValidation;

namespace MedProvenance.Protocol;

public static class ProtocolValidation
{
    public static void Require(bool valid, string code)
    {
        if (!valid) throw new ProtocolException(code);
    }

    public static void Hash(string? value) =>
        Require(value is { Length: 64 } && value.All(char.IsAsciiHexDigitLower), "INVALID_DIGEST");

    public static void Pair(Guid? id, string? digest)
    {
        Require(id.HasValue == (digest != null) && id != Guid.Empty, "INVALID_PARENT_PAIR");
        if (digest != null) Hash(digest);
    }

    public static void ValidateIdentity(Guid objectId, string caseId, string role, string format,
        string relativePath, long sizeBytes, string sha256)
    {
        Require(objectId != Guid.Empty && !string.IsNullOrEmpty(caseId), "INVALID_OBJECT_ID");
        Require(role is "image" or "annotation" or "metadata" or "other", "INVALID_ROLE");
        Require(format is "DICOM" or "NIfTI" or "JSON" or "CSV" or "PNG" or "OTHER", "INVALID_FORMAT");
        Require(!string.IsNullOrEmpty(relativePath) && relativePath.IsNormalized(NormalizationForm.FormC)
            && relativePath.IndexOfAny(['\\', ':', '\0']) == -1
            && relativePath.Split('/').All(p => p is not ("" or "." or "..")), "INVALID_PATH");
        Require(sizeBytes is >= 0 and <= ProtocolConstants.MaxSafeInteger, "INVALID_SIZE");
        Hash(sha256);
    }
}

public sealed record ManifestEntry(Guid ObjectId, string CaseId, string Role, string Format,
    string RelativePath, long SizeBytes, string Sha256, string MetadataDigest, string? SemanticMetadataDigest)
{
    public void Validate()
    {
        ValidateIdentity(ObjectId, CaseId, Role, Format, RelativePath, SizeBytes, Sha256);
        Hash(MetadataDigest);
        Require((Format is "DICOM" or "NIfTI") == (SemanticMetadataDigest != null), "INVALID_SEMANTIC_DIGEST");
        if (SemanticMetadataDigest is not null) Hash(SemanticMetadataDigest);
    }
}

public sealed record AnnotationTarget(Guid ObjectId, string FileSha256, string? SemanticMetadataDigest);

public sealed record ObjectState(string ObjectStateSchemaVersion, Guid ObjectId, string CaseId, string Role,
    string Format, string RelativePath, long SizeBytes, string Sha256, JsonElement MetadataSnapshot)
{
    private static readonly string[] DicomKeys = ["Modality","Rows","Columns","NumberOfFrames","PixelSpacing",
        "SliceThickness","ImageOrientationPatient","ImagePositionPatient"];
    private static readonly string[] NiftiKeys = ["dimensions","datatype","voxel_sizes","qform_code","sform_code",
        "qform_matrix","sform_matrix"];

    public ManifestEntry Entry()
    {
        Require(ObjectStateSchemaVersion == "1.0", "INVALID_STATE_SCHEMA");
        ValidateIdentity(ObjectId, CaseId, Role, Format, RelativePath, SizeBytes, Sha256);
        Require(MetadataSnapshot.ValueKind == JsonValueKind.Object, "INVALID_METADATA");
        string? semanticDigest = null;
        if (Format is "DICOM" or "NIfTI")
        {
            Require(MetadataSnapshot.TryGetProperty("semantic", out var semantic)
                && semantic.ValueKind == JsonValueKind.Object, "INVALID_SEMANTIC_METADATA");
            var keys = semantic.EnumerateObject().Select(k => k.Name).ToHashSet(StringComparer.Ordinal);
            Require(keys.SetEquals(Format == "DICOM" ? DicomKeys : NiftiKeys), "INVALID_SEMANTIC_METADATA");
            semanticDigest = CanonicalJson.Digest(semantic);
        }
        if (Role != "annotation")
            Require(!MetadataSnapshot.TryGetProperty("annotation_targets", out _), "UNEXPECTED_ANNOTATION_TARGETS");
        else
        {
            Require(MetadataSnapshot.TryGetProperty("annotation_targets", out var targets)
                && targets.ValueKind == JsonValueKind.Array && targets.GetArrayLength() > 0, "ANNOTATION_TARGET_REQUIRED");
            Guid previous = default;
            foreach (var item in targets.EnumerateArray())
            {
                var target = item.Deserialize<AnnotationTarget>(CanonicalJson.Options)
                    ?? throw new ProtocolException("INVALID_ANNOTATION_TARGET");
                Require(previous.CompareTo(target.ObjectId) < 0, "INVALID_TARGET_ORDER");
                previous = target.ObjectId;
                Hash(target.FileSha256);
                if (target.SemanticMetadataDigest != null) Hash(target.SemanticMetadataDigest);
            }
        }
        return new(ObjectId, CaseId, Role, Format, RelativePath, SizeBytes, Sha256,
            CanonicalJson.Digest(MetadataSnapshot), semanticDigest);
    }

    public static ManifestEntry[] ValidateSnapshot(IEnumerable<ObjectState> objects)
    {
        var entries = new Dictionary<Guid, ManifestEntry>();
        var annotations = new List<ObjectState>();
        var paths = new HashSet<string>(StringComparer.Ordinal);
        foreach (var item in objects)
        {
            Require(entries.TryAdd(item.ObjectId, item.Entry()), "DUPLICATE_OBJECT_ID");
            Require(paths.Add(item.RelativePath), "PATH_CONFLICT");
            if (item.Role == "annotation") annotations.Add(item);
        }
        foreach (var item in annotations)
        {
            foreach (var t in item.MetadataSnapshot.GetProperty("annotation_targets").EnumerateArray())
            {
                var target = t.Deserialize<AnnotationTarget>(CanonicalJson.Options) ??
                    throw new ProtocolException("INVALID_ANNOTATION_TARGET");
                Require(entries.TryGetValue(target.ObjectId, out var image) && image.CaseId == item.CaseId
                    && image.Role == "image", "ANNOTATION_TARGET_MISSING");
                Require(target.FileSha256 == image!.Sha256 && target.SemanticMetadataDigest == image.SemanticMetadataDigest,
                    "ANNOTATION_TARGET_STALE");
            }
        }
        return entries.Values.OrderBy(e => e.ObjectId).ToArray();
    }
}
