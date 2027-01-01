using System.Globalization;
using System.Text.Json;
using FellowOakDicom;

namespace MedProvenance.Imaging;

/// <summary>只接受能直接逐像素对应的本地掩码。没有足够依据时交由用户复核。</summary>
public static class AlignedMask
{
    public static SlicePreview? Open(string imagePath, string maskPath, int frame) =>
        Open(imagePath, maskPath, frame, null, false);

    public static SlicePreview? Open(string imagePath, string maskPath, int frame, ushort? segment, bool allowReindex)
    {
        using var source = File.OpenRead(imagePath);
        using var mask = File.OpenRead(maskPath);
        var volume = IsVolume(source);
        if (frame < 0 || volume != IsVolume(mask)) return null;
        if (volume)
        {
            if (segment.HasValue) return null;
            using var left = NiftiHeader.Open(source);
            using var right = NiftiHeader.Open(mask);
            var imageHeader = NiftiHeader.Read(left);
            var labelHeader = NiftiHeader.Read(right);
            if (!NiftiCompatible(imageHeader, labelHeader, frame)) return null;
            return SlicePreview.Open(mask, frame, mask: true);
        }

        var image = DicomFile.Open(source, FileReadOption.SkipLargeTags).Dataset;
        var labels = DicomFile.Open(mask, FileReadOption.SkipLargeTags).Dataset;
        var match = Match(image, labels, frame, segment, allowReindex);
        if (match is not { } value) return null;
        return value.Order.Align(SlicePreview.Open(mask, value.Index));
    }

    public static ushort[] SegmentNumbers(DicomDataset dataset)
    {
        if (!dataset.TryGetSequence(DicomTag.SegmentSequence, out var sequence)) return [];
        var numbers = sequence.Items.Select(item =>
            item.GetSingleValueOrDefault<ushort>(DicomTag.SegmentNumber, 0)).ToArray();
        return numbers.Contains((ushort)0) || numbers.Distinct().Count() != numbers.Length
            ? [] : numbers.Order().ToArray();
    }

    private static bool IsVolume(Stream stream)
    {
        Span<byte> bytes = stackalloc byte[4];
        stream.ReadExactly(bytes);
        stream.Position = 0;
        return NiftiHeader.Matches(bytes) || bytes[0] == 31 && bytes[1] == 139;
    }

    public static bool NiftiCompatible(NiftiHeader image, NiftiHeader label, int frame)
    {
        if (image.Dimensions.Length != 3 || !image.Dimensions.SequenceEqual(label.Dimensions) ||
            frame < 0 || frame >= image.Dimensions[2] || image.SpatialUnits is not (1 or 2 or 3) ||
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

    private static (int Index, PixelOrder Order)? Match(DicomDataset image, DicomDataset mask, int frame,
        ushort? segment, bool allowReindex)
    {
        var sop = Text(image, DicomTag.SOPInstanceUID);
        var space = Text(image, DicomTag.FrameOfReferenceUID);
        var frames = image.GetSingleValueOrDefault(DicomTag.NumberOfFrames, 1);
        if (frame >= frames || string.IsNullOrWhiteSpace(sop) || string.IsNullOrWhiteSpace(space) ||
            Text(mask, DicomTag.FrameOfReferenceUID) != space ||
            Text(mask, DicomTag.SOPClassUID) != DicomUID.SegmentationStorage.UID ||
            Text(mask, DicomTag.Modality) != "SEG" || Text(mask, DicomTag.SegmentationType) != "BINARY" ||
            mask.GetSingleValueOrDefault<ushort>(DicomTag.BitsAllocated, 0) != 1 ||
            !mask.TryGetSequence(DicomTag.PerFrameFunctionalGroupsSequence, out var planes) ||
            planes.Items.Count != mask.GetSingleValueOrDefault(DicomTag.NumberOfFrames, 1)) return null;
        if (segment.HasValue && !SegmentNumbers(mask).Contains(segment.Value)) return null;

        DicomDataset? plane = null;
        if (image.TryGetSequence(DicomTag.PerFrameFunctionalGroupsSequence, out var sourcePlanes))
        {
            if (sourcePlanes.Items.Count != frames) return null;
            plane = sourcePlanes.Items[frame];
        }
        var shared = Single(mask, DicomTag.SharedFunctionalGroupsSequence);
        (int Index, PixelOrder Order)? found = null;
        for (int i = 0; i < planes.Items.Count; i++)
        {
            var candidate = planes.Items[i];
            if (segment.HasValue)
            {
                var local = candidate.Contains(DicomTag.SegmentIdentificationSequence);
                if (local && shared?.Contains(DicomTag.SegmentIdentificationSequence) == true) return null;
                var identity = Single(local ? candidate : shared, DicomTag.SegmentIdentificationSequence);
                if (identity == null || !identity.TryGetSingleValue<ushort>(DicomTag.ReferencedSegmentNumber, out var n))
                    return null;
                if (n != segment.Value) continue;
            }
            if (candidate.Contains(DicomTag.DerivationImageSequence) &&
                shared?.Contains(DicomTag.DerivationImageSequence) == true) return null;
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
            if (found.HasValue) return null;
            var order = PixelOrder.Match(image, plane, mask, candidate, allowReindex);
            if (!order.HasValue) return null;
            found = (i, order.Value);
        }
        return found;
    }
}
