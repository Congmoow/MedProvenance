using System.Buffers.Binary;
using System.Text;
using FellowOakDicom;
using FellowOakDicom.Imaging;

namespace MedProvenance.Imaging;

public sealed record SlicePreview(int Width, int Height, int Frame, int FrameCount, string Kind, byte[] Pixels,
    string? Outline = null, double? Minimum = null, double? Maximum = null)
{
    public bool Reindexed { get; init; }

    public static SlicePreview Open(string file, int? requested = null, double? center = null, double? width = null)
    {
        using var source = File.OpenRead(file);
        return Open(source, requested, center, width);
    }

    public static SlicePreview Open(Stream source, int? requested = null, double? center = null, double? width = null,
        bool mask = false)
    {
        source.Position = 0;
        Span<byte> magic = stackalloc byte[4];
        source.ReadExactly(magic);
        source.Position = 0;
        if (NiftiHeader.Matches(magic) || magic[0] == 31 && magic[1] == 139)
        {
            using var input = NiftiHeader.Open(source);
            return Volume(input, requested, center, width, mask);
        }
        var dataset = DicomFile.Open(source, FileReadOption.ReadLargeOnDemand).Dataset;
        return Image(dataset, requested, center, width);
    }

    public SlicePreview Overlay(SlicePreview mask)
    {
        if (mask.Width != Width || mask.Height != Height || Pixels.Length == 0 ||
            mask.Kind != "SEG" || mask.Pixels.Length != Pixels.Length)
            throw new InvalidDataException("掩码与当前切片不匹配。");
        var blended = (byte[])Pixels.Clone();
        for (var i = 0; i < blended.Length; i += 4)
        {
            if (mask.Pixels[i + 3] == 0) continue;
            for (int c = 0; c < 3; c++) blended[i + c] = (byte)((blended[i + c] + mask.Pixels[i + c]) / 2);
        }
        return this with { Pixels = blended };
    }

    private static int Length(int width, int height)
    {
        if (width < 1 || height < 1 || (long)width * height > 16777216)
            throw new InvalidDataException("切片尺寸超出本地预览范围。");
        return width * height;
    }

    private static SlicePreview Grayscale(int w, int h, int frame, int count, string kind, double[] values,
        double? center, double? width, bool invert = false)
    {
        var lo = values.Min();
        var hi = values.Max();
        var range = width is > 0 ? width.Value : Math.Max(1, hi - lo);
        var start = (center ?? ((hi + lo) / 2)) - range / 2;
        var rgba = new byte[values.Length * 4];
        for (var i = 0; i < values.Length; i++)
        {
            var v = (byte)Math.Clamp((values[i] - start) * 255 / range, 0, 255);
            if (invert) v = (byte)(255 - v);
            rgba[4 * i] = rgba[4 * i + 1] = rgba[4 * i + 2] = v;
            rgba[4 * i + 3] = 255;
        }
        return new(w, h, frame, count, kind, rgba, null, lo, hi);
    }

    private static SlicePreview Image(DicomDataset ds, int? requested, double? center, double? width)
    {
        var modality = ds.GetSingleValueOrDefault(DicomTag.Modality, "DICOM");
        if (modality == "SR")
        {
            var result = new StringBuilder();
            OutlineItems(ds, result, 0);
            return new(0, 0, 0, 1, "SR", [], result.ToString());
        }
        var pixels = DicomPixelData.Create(ds);
        int w = pixels.Width, h = pixels.Height, count = pixels.NumberOfFrames;
        var length = Length(w, h);
        var index = Math.Clamp(requested ?? 0, 0, count - 1);
        if (ds.InternalTransferSyntax.IsEncapsulated)
            throw new InvalidDataException("此压缩传输语法需要解码器。");
        if (pixels.BitsAllocated == 1)
        {
            // 原生单比特帧连续排列，第二帧可能从前一帧最后一个字节的中间开始。
            if (pixels.SamplesPerPixel != 1 || ds.InternalTransferSyntax == DicomTransferSyntax.ExplicitVRBigEndian)
                throw new InvalidDataException("不支持该单比特像素布局。");
            var buffer = ds.GetDicomItem<DicomElement>(DicomTag.PixelData)?.Buffer;
            if (buffer == null || buffer.Size < ((long)length * count + 7) / 8)
                throw new InvalidDataException("单比特像素数据不完整。");
            var start = (long)index * length;
            int offset = (int)(start % 8);
            var packed = new byte[(offset + length + 7) / 8];
            buffer.GetByteRange(start / 8, packed.Length, packed);
            var mask = new byte[length * 4];
            for (int i = 0; i < length; i++)
            {
                var bit = offset + i;
                if ((packed[bit >> 3] & (1 << (bit & 7))) == 0) continue;
                mask[4 * i] = 12;
                mask[4 * i + 1] = 211;
                mask[4 * i + 2] = 168;
                mask[4 * i + 3] = 255;
            }
            return new(w, h, index, count, "SEG", mask);
        }
        var data = pixels.GetFrame(index).Data;
        if (pixels.SamplesPerPixel == 3 && pixels.BitsAllocated == 8
            && ds.GetSingleValueOrDefault(DicomTag.PhotometricInterpretation, "") == "RGB")
        {
            var output = new byte[length * 4];
            bool planar = ds.GetSingleValueOrDefault<ushort>(DicomTag.PlanarConfiguration, 0) == 1;
            for (int i = 0; i < length; i++)
            {
                for (int c = 0; c < 3; c++) output[4 * i + c] = data[planar ? c * length + i : 3 * i + c];
                output[4 * i + 3] = 255;
            }
            return new(w, h, index, count, "RGB", output);
        }
        if (pixels.SamplesPerPixel != 1 || pixels.BitsAllocated is not (8 or 16))
            throw new InvalidDataException("不支持该像素布局。");
        var values = new double[length];
        var slope = ds.GetSingleValueOrDefault(DicomTag.RescaleSlope, 1.0);
        var intercept = ds.GetSingleValueOrDefault(DicomTag.RescaleIntercept, 0.0);
        var sign = ds.GetSingleValueOrDefault<ushort>(DicomTag.PixelRepresentation, 0) == 1;
        var bits = (int)pixels.BitsStored;
        if (bits < 1 || bits > pixels.BitsAllocated) throw new InvalidDataException("有效位数错误。");
        for (int i = 0; i < length; i++)
        {
            var value = (int)(pixels.BitsAllocated == 8 ? data[i] :
                BinaryPrimitives.ReadUInt16LittleEndian(data.AsSpan(i * 2)));
            value &= (1 << bits) - 1;
            if (sign && (value & (1 << (bits - 1))) != 0) value -= 1 << bits;
            values[i] = value * slope + intercept;
        }
        return Grayscale(w, h, index, count, modality, values, center, width,
            ds.GetSingleValueOrDefault(DicomTag.PhotometricInterpretation, "") == "MONOCHROME1");
    }

    private static void OutlineItems(DicomDataset ds, StringBuilder result, int depth)
    {
        if (depth > 16 || !ds.TryGetSequence(DicomTag.ContentSequence, out var children)) return;
        foreach (var item in children.Items)
        {
            if (result.Length >= 16000) return;
            result.Append(' ', depth * 2).Append(item.GetSingleValueOrDefault(DicomTag.ValueType, "ITEM"));
            // 仅展示结构和编码，不回显可能携带身份信息的自由文本。
            if (item.TryGetSequence(DicomTag.ConceptNameCodeSequence, out var names) && names.Items.Count > 0)
                result.Append("  ").Append(names.Items[0].GetSingleValueOrDefault(DicomTag.CodeMeaning, ""));
            result.AppendLine();
            OutlineItems(item, result, depth + 1);
        }
    }

    private static SlicePreview Volume(Stream input, int? requested, double? center, double? width, bool mask)
    {
        var header = NiftiHeader.Read(input);
        if (header.Dimensions.Length < 2) throw new InvalidDataException("当前数据没有二维切片。");
        int w = header.Dimensions[0], h = header.Dimensions[1];
        var length = Length(w, h);
        int count = header.Dimensions.Length > 2 ? header.Dimensions[2] : 1;
        int i = Math.Clamp(requested ?? (count / 2), 0, count - 1);
        var offset = checked(header.Offset + (long)i * length * header.BytesPerVoxel);
        if (input.CanSeek) input.Position = offset;
        else
        {
            // 头部已经消费 348 或 540 字节，压缩体仅向前跳过未选切片。
            var skip = offset - header.HeaderLength;
            var scratch = new byte[65536];
            while (skip > 0)
            {
                var step = (int)Math.Min(skip, scratch.Length);
                input.ReadExactly(scratch, 0, step);
                skip -= step;
            }
        }
        var raw = new byte[length * header.BytesPerVoxel];
        input.ReadExactly(raw);
        var values = new double[length];
        for (int p = 0; p < length; p++)
        {
            var b = raw.AsSpan(p * header.BytesPerVoxel, header.BytesPerVoxel);
            if (header.BigEndian) b.Reverse();
            double v = header.Datatype switch
            {
                2 => b[0],
                256 => (sbyte)b[0],
                4 => BinaryPrimitives.ReadInt16LittleEndian(b),
                512 => BinaryPrimitives.ReadUInt16LittleEndian(b),
                8 => BinaryPrimitives.ReadInt32LittleEndian(b),
                768 => BinaryPrimitives.ReadUInt32LittleEndian(b),
                16 => BinaryPrimitives.ReadSingleLittleEndian(b),
                64 => BinaryPrimitives.ReadDoubleLittleEndian(b),
                1024 => BinaryPrimitives.ReadInt64LittleEndian(b),
                1280 => BinaryPrimitives.ReadUInt64LittleEndian(b),
                _ => throw new InvalidDataException("体素格式不支持。")
            };
            values[p] = double.IsFinite(v) ? v * header.Scale + header.Intercept : 0;
        }
        if (mask)
        {
            var rgba = new byte[length * 4];
            for (var p = 0; p < length; p++)
            {
                if (values[p] == 0) continue;
                rgba[p * 4] = 28;
                rgba[p * 4 + 1] = 231;
                rgba[p * 4 + 2] = 193;
                rgba[p * 4 + 3] = 255;
            }
            return new(w, h, i, count, "SEG", rgba);
        }
        return Grayscale(w, h, i, count, "NIfTI", values, center, width);
    }
}
