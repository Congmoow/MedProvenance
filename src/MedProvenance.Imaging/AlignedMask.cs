using System.Globalization;
using System.Text.Json;
using FellowOakDicom;

namespace MedProvenance.Imaging;

/// <summary>只接受能直接逐像素对应的本地掩码。没有足够依据时交由用户复核。</summary>
public static class AlignedMask
{
    public static SlicePreview? Open(string imagePath, string maskPath, int frame)
    {
        using var source = File.OpenRead(imagePath);
        using var mask = File.OpenRead(maskPath);
        var volume = IsVolume(source);
        if (frame < 0 || volume != IsVolume(mask)) return null;
        if (volume)
        {
            using var left = NiftiHeader.Open(source);
            using var right = NiftiHeader.Open(mask);
            var imageHeader = NiftiHeader.Read(left);
            var labelHeader = NiftiHeader.Read(right);
            if (!Compatible(imageHeader, labelHeader, frame)) return null;
            return SlicePreview.Open(mask, frame, mask: true);
        }

        var image = DicomFile.Open(source, FileReadOption.SkipLargeTags).Dataset;
        var labels = DicomFile.Open(mask, FileReadOption.SkipLargeTags).Dataset;
        var index = Match(image, labels, frame);
        return index.HasValue ? SlicePreview.Open(mask, index.Value) : null;
    }

    private static bool IsVolume(Stream stream)
    {
        Span<byte> bytes = stackalloc byte[4];
        stream.ReadExactly(bytes);
        stream.Position = 0;
        return NiftiHeader.Matches(bytes) || bytes[0] == 31 && bytes[1] == 139;
    }

    private static bool Compatible(NiftiHeader image, NiftiHeader label, int frame)
    {
        if (image.Dimensions.Length != 3 || !image.Dimensions.SequenceEqual(label.Dimensions) ||
            frame >= image.Dimensions[2] || image.SpatialUnits is not (1 or 2 or 3) ||
            image.SpatialUnits != label.SpatialUnits || label.Datatype is 16 or 64 ||
            label.Scale != 1 || label.Intercept != 0) return false;
        static (int Code, JsonElement Matrix) Transform(JsonElement raw)
        {
            var key = raw.GetProperty("sform_code").GetInt32() > 0 ? "sform" : "qform";
            return (raw.GetProperty(key + "_code").GetInt32(), raw.GetProperty(key + "_matrix"));
        }
        var a = Transform(image.Semantic);
        var b = Transform(label.Semantic);
        if (a.Code == 0 || a.Code != b.Code || !JsonElement.DeepEquals(a.Matrix, b.Matrix)) return false;
        var m = a.Matrix.EnumerateArray().Select(x => double.Parse(x.GetString()!, CultureInfo.InvariantCulture)).ToArray();
        var det = m[0] * (m[5] * m[10] - m[6] * m[9]) - m[1] * (m[4] * m[10] - m[6] * m[8]) +
                  m[2] * (m[4] * m[9] - m[5] * m[8]);
        return double.IsFinite(det) && det != 0;
    }

    private static DicomDataset? Single(DicomDataset? data, DicomTag tag) =>
        data != null && data.TryGetSequence(tag, out var seq) && seq.Items.Count == 1 ? seq.Items[0] : null;

    private static string Text(DicomDataset ds, DicomTag tag) => ds.GetSingleValueOrDefault(tag, "");

    private static int? Match(DicomDataset image, DicomDataset mask, int frame)
    {
        var sop = Text(image, DicomTag.SOPInstanceUID);
        var space = Text(image, DicomTag.FrameOfReferenceUID);
        var frames = image.GetSingleValueOrDefault(DicomTag.NumberOfFrames, 1);
        if (frame >= frames || string.IsNullOrWhiteSpace(sop) || string.IsNullOrWhiteSpace(space) ||
            Text(mask, DicomTag.FrameOfReferenceUID) != space ||
            Text(mask, DicomTag.Modality) != "SEG" || Text(mask, DicomTag.SegmentationType) != "BINARY" ||
            mask.GetSingleValueOrDefault<ushort>(DicomTag.BitsAllocated, 0) != 1 ||
            !mask.TryGetSequence(DicomTag.PerFrameFunctionalGroupsSequence, out var planes) ||
            planes.Items.Count != mask.GetSingleValueOrDefault(DicomTag.NumberOfFrames, 1)) return null;
        foreach (var tag in new[] { DicomTag.Rows, DicomTag.Columns })
            if (!image.TryGetSingleValue<ushort>(tag, out var size) || size == 0 ||
                mask.GetSingleValueOrDefault<ushort>(tag, 0) != size) return null;

        DicomDataset? plane = null;
        if (image.TryGetSequence(DicomTag.PerFrameFunctionalGroupsSequence, out var sourcePlanes))
        {
            if (sourcePlanes.Items.Count != frames) return null;
            plane = sourcePlanes.Items[frame];
        }
        var shared = Single(mask, DicomTag.SharedFunctionalGroupsSequence);
        int? found = null;
        for (int i = 0; i < planes.Items.Count; i++)
        {
            var candidate = planes.Items[i];
            var derived = candidate.Contains(DicomTag.DerivationImageSequence) ? candidate : shared;
            var origin = Single(Single(derived, DicomTag.DerivationImageSequence), DicomTag.SourceImageSequence);
            if (origin == null || Text(origin, DicomTag.ReferencedSOPInstanceUID) != sop) continue;
            var sourceClass = Text(origin, DicomTag.ReferencedSOPClassUID);
            if (sourceClass.Length == 0 || sourceClass != Text(image, DicomTag.SOPClassUID) ||
                Text(origin, DicomTag.SpatialLocationsPreserved) is not ("" or "YES")) return null;
            if (origin.Contains(DicomTag.ReferencedFrameNumber))
            {
                if (!origin.TryGetSingleValue<int>(DicomTag.ReferencedFrameNumber, out var n)) return null;
                if (n != frame + 1) continue;
            }
            else if (frames > 1) return null;
            // 同一影像可能具有多个分割层，未选择具体分割段时不能猜测第一帧。
            if (found.HasValue || !SamePlane(image, plane, mask, candidate)) return null;
            found = i;
        }
        return found;
    }

    private static bool SamePlane(DicomDataset image, DicomDataset? frame, DicomDataset mask, DicomDataset label)
    {
        static double[] Read(DicomDataset ds, DicomDataset? plane, DicomTag sequence, DicomTag field)
        {
            var common = Single(ds, DicomTag.SharedFunctionalGroupsSequence);
            var local = plane?.Contains(sequence) == true;
            var shared = common?.Contains(sequence) == true;
            if (local && shared) return [];
            var values = local ? Single(plane, sequence) : shared ? Single(common, sequence) : ds;
            return values != null && values.TryGetValues<double>(field, out var data) ? data : [];
        }
        foreach (var (sequence, field, length) in new[]
        {
            (DicomTag.PixelMeasuresSequence, DicomTag.PixelSpacing, 2),
            (DicomTag.PlanePositionSequence, DicomTag.ImagePositionPatient, 3),
            (DicomTag.PlaneOrientationSequence, DicomTag.ImageOrientationPatient, 6)
        })
        {
            var a = Read(image, frame, sequence, field);
            var b = Read(mask, label, sequence, field);
            if (a.Length != length || b.Length != length || !a.Zip(b).All(p =>
                double.IsFinite(p.First) && double.IsFinite(p.Second) && Math.Abs(p.First - p.Second) <= 1e-5))
                return false;
            if (length == 2 && (a.Any(x => x <= 0) || b.Any(x => x <= 0))) return false;
            if (length == 6 && (!ValidDirections(a) || !ValidDirections(b))) return false;
        }
        return true;
    }

    private static bool ValidDirections(double[] v)
    {
        double Dot(int i, int j) => v[i] * v[j] + v[i + 1] * v[j + 1] + v[i + 2] * v[j + 2];
        return Math.Abs(Dot(0, 0) - 1) < 1e-4 && Math.Abs(Dot(3, 3) - 1) < 1e-4 && Math.Abs(Dot(0, 3)) < 1e-4;
    }
}
