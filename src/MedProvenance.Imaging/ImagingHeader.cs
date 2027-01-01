using System.Globalization;
using System.Text.Json;
using System.Text.RegularExpressions;
using FellowOakDicom;
using FellowOakDicom.IO;
using MedProvenance.Protocol;

namespace MedProvenance.Imaging;

public sealed record ImagingHeader(string Format, string MediaType, string? RequiredRole, JsonElement? Semantic,
    string? StudyUid = null, string? SeriesUid = null, string? SopUid = null, string? SopClass = null,
    string? PixelFormat = null, string Check = "HEADER_CHECKED", bool NeedsDeepCheck = false)
{
    // 单位只用于对齐检查，不进入已冻结的语义摘要。
    [System.Text.Json.Serialization.JsonIgnore]
    public NiftiHeader? Volume { get; init; }

    public string? SemanticDigest => Semantic == null ? null : CanonicalJson.Digest(Semantic.Value);

    private static readonly Regex PublicCode = new(
        @"^(?:LIDC-IDRI-|HCC_|ReMIND-|Lung_Dx-|ProstateX-)[a-zA-Z0-9_-]{1,40}$",
        RegexOptions.CultureInvariant | RegexOptions.NonBacktracking);

    public static async Task<ImagingHeader> ReadAsync(Stream source, bool allowSynthetic = false,
        bool approvedTestReport = false, CancellationToken ct = default)
    {
        var header = new byte[540];
        source.Position = 0;
        var read = await source.ReadAtLeastAsync(header, header.Length, false, ct);
        source.Position = 0;
        if (read == 0) throw new InvalidDataException("空文件。");
        if (read >= 132 && header.AsSpan(128, 4).SequenceEqual("DICM"u8))
        {
            var file = await DicomFile.OpenAsync(source, FileReadOption.SkipLargeTags, 65536);
            ct.ThrowIfCancellationRequested();
            return Dicom(file.Dataset, allowSynthetic, approvedTestReport);
        }
        if (NiftiHeader.Matches(header) || header[0] == 31 && header[1] == 139)
        {
            var input = NiftiHeader.Open(source);
            try
            {
                var volume = NiftiHeader.Read(input);
                return new("NIfTI", "application/nifti", null, volume.Semantic, NeedsDeepCheck: true)
                    { Volume = volume };
            }
            finally { if (input != source) await input.DisposeAsync(); }
        }
        if (header.AsSpan(0, 8).SequenceEqual(new byte[] { 137, 80, 78, 71, 13, 10, 26, 10 }))
            return new("PNG", "image/png", null, null, NeedsDeepCheck: true);
        if (header.AsSpan(0, 4).SequenceEqual("PK\u0003\u0004"u8) ||
            header.AsSpan(0, 8).SequenceEqual(new byte[] { 208, 207, 17, 224, 161, 177, 26, 225 }))
            return new("OTHER", "application/octet-stream", "metadata", null, NeedsDeepCheck: true);
        if (header.AsSpan(0, read).Contains((byte)0)) throw new InvalidDataException("文件格式无法识别。");
        var start = System.Text.Encoding.UTF8.GetString(header, 0, read).TrimStart();
        if (start.StartsWith('{') || start.StartsWith('['))
        {
            if (source.Length > 8 * 1024 * 1024) throw new InvalidDataException("JSON 元数据过大。");
            using var doc = await JsonDocument.ParseAsync(source, cancellationToken: ct);
            return new("JSON", "application/json", null, null, NeedsDeepCheck: true);
        }
        if (!start.StartsWith('<') && start.Split('\n', 2)[0].Contains(','))
            return new("CSV", "text/csv", null, null, NeedsDeepCheck: true);
        return new("OTHER", "text/plain", "metadata", null, NeedsDeepCheck: true);
    }

    private static ImagingHeader Dicom(DicomDataset ds, bool allowSynthetic, bool approvedTestReport)
    {
        string? Tag(DicomTag tag) => ds.TryGetString(tag, out var value) && !string.IsNullOrWhiteSpace(value)
            ? value.Trim() : null;
        int? Integer(DicomTag tag) => ds.TryGetSingleValue<int>(tag, out var n) ? n : null;
        string[]? Values(DicomTag tag) => Tag(tag)?.Split('\\').Select(DecimalString).ToArray();

        var id = Tag(DicomTag.PatientID);
        var name = Tag(DicomTag.PatientName);
        var modality = Tag(DicomTag.Modality);
        var removed = Tag(DicomTag.PatientIdentityRemoved);
        var manufacturer = Tag(DicomTag.Manufacturer);
        var sopClass = Tag(DicomTag.SOPClassUID);
        var profile = "tcia-idc-ps315-v1";
        if (Tag(DicomTag.PatientBirthDate) != null || Tag(DicomTag.InstitutionName) != null ||
            Tag(DicomTag.ReferringPhysicianName) != null || Tag(DicomTag.PatientAddress) != null ||
            Tag(DicomTag.PatientTelephoneNumbers) != null)
            throw new InvalidDataException("高风险头字段未清理。");
        if (allowSynthetic && id == "SYNTHETIC" && name == "SYNTHETIC^ONLY" && modality == "OT"
            && sopClass == DicomUID.SecondaryCaptureImageStorage.UID)
            profile = "synthetic-test";
        else
        {
            if (id == null || !PublicCode.IsMatch(id) || (name != null && name != id))
                throw new InvalidDataException("未通过去标识编码检查。");
            if (removed == null && modality == "SEG" && manufacturer == "QIICR" &&
                sopClass == DicomUID.SegmentationStorage.UID) profile = "DERIVED_SEG_PIR_ABSENT_ALLOWED";
            else if (approvedTestReport && modality == "SR" && removed == null && manufacturer == "QIICR")
                profile = "TEST_ALLOWLISTED_SR";
            else if (removed != "YES") throw new InvalidDataException("未通过去标识声明检查。");
        }
        var semantic = JsonSerializer.SerializeToElement(new
        {
            Modality = modality,
            Rows = Integer(DicomTag.Rows),
            Columns = Integer(DicomTag.Columns),
            NumberOfFrames = Integer(DicomTag.NumberOfFrames),
            PixelSpacing = Values(DicomTag.PixelSpacing),
            SliceThickness = Tag(DicomTag.SliceThickness) is { } t ? DecimalString(t) : null,
            ImageOrientationPatient = Values(DicomTag.ImageOrientationPatient),
            ImagePositionPatient = Values(DicomTag.ImagePositionPatient)
        });
        string Uid(DicomTag tag) => Tag(tag) ?? throw new InvalidDataException("DICOM 必需 UID 缺失。");
        return new("DICOM", "application/dicom", modality switch
        {
            "SEG" => "annotation",
            "SR" => "metadata",
            _ => "image"
        }, semantic, Uid(DicomTag.StudyInstanceUID), Uid(DicomTag.SeriesInstanceUID),
           Uid(DicomTag.SOPInstanceUID), Uid(DicomTag.SOPClassUID),
           Tag(DicomTag.PhotometricInterpretation), profile, profile != "synthetic-test"
             || Tag(DicomTag.BurnedInAnnotation) == "YES" || Tag(DicomTag.PhotometricInterpretation) == "RGB");
    }

    public static string DecimalString(string value)
    {
        if (!decimal.TryParse(value, NumberStyles.Float, CultureInfo.InvariantCulture, out var n))
            throw new InvalidDataException("无效的 DICOM 十进制字段。");
        return n == 0 ? "0" : n.ToString("0.############################", CultureInfo.InvariantCulture);
    }
}
