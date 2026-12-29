using System.Buffers.Binary;
using System.Globalization;
using System.IO.Compression;
using System.Text.Json;
using MedProvenance.Protocol;

namespace MedProvenance.Imaging;

public sealed record NiftiHeader(int[] Dimensions, int Datatype, int BytesPerVoxel, bool BigEndian,
    long Offset, double Scale, double Intercept, JsonElement Semantic, int HeaderLength)
{
    // 空间单位仅用于本机叠加检查，不改变冻结的语义字段与摘要。
    [System.Text.Json.Serialization.JsonIgnore]
    public int SpatialUnits { get; init; }

    public static bool Matches(ReadOnlySpan<byte> start) => start.Length >= 4 &&
        (BinaryPrimitives.ReadInt32LittleEndian(start) is 348 or 540
        || BinaryPrimitives.ReadInt32BigEndian(start) is 348 or 540);

    public static NiftiHeader Read(Stream stream)
    {
        byte[] header = new byte[540];
        stream.ReadExactly(header, 0, 348);
        if (!Matches(header)) throw new InvalidDataException("无效 NIfTI 头。");
        var be = BinaryPrimitives.ReadInt32BigEndian(header) is 348 or 540;
        short I16(int n) => be ? BinaryPrimitives.ReadInt16BigEndian(header.AsSpan(n))
                               : BinaryPrimitives.ReadInt16LittleEndian(header.AsSpan(n));
        int I32(int n) => be ? BinaryPrimitives.ReadInt32BigEndian(header.AsSpan(n))
                             : BinaryPrimitives.ReadInt32LittleEndian(header.AsSpan(n));
        long I64(int n) => be ? BinaryPrimitives.ReadInt64BigEndian(header.AsSpan(n))
                              : BinaryPrimitives.ReadInt64LittleEndian(header.AsSpan(n));
        var v2 = I32(0) == 540;
        if (v2) stream.ReadExactly(header, 348, 192);
        if (v2 ? !header.AsSpan(4, 8).SequenceEqual("n+2\0\r\n\u001a\n"u8)
               : !header.AsSpan(344, 4).SequenceEqual("n+1\0"u8))
            throw new InvalidDataException("仅支持单文件 NIfTI。");

        double Real(int one, int two, int index = 0) => v2
            ? BitConverter.Int64BitsToDouble(I64(two + 8 * index))
            : BitConverter.Int32BitsToSingle(I32(one + 4 * index));
        int Dim(int i) => v2 ? checked((int)I64(16 + 8 * i)) : I16(40 + 2 * i);
        int rank = Dim(0);
        if (rank is < 1 or > 7) throw new InvalidDataException("维度错误。");
        var dims = Enumerable.Range(1, rank).Select(Dim).ToArray();
        var pix = Enumerable.Range(0, 8).Select(i => Real(76, 104, i)).ToArray();
        if (dims.Any(d => d <= 0) || pix.Skip(1).Take(rank).Any(d => !double.IsFinite(d) || d <= 0))
            throw new InvalidDataException("体素尺寸错误。");
        int code = I16(v2 ? 12 : 70);
        var (type, bytes) = code switch
        {
            2 => ("uint8", 1),
            4 => ("int16", 2),
            8 => ("int32", 4),
            16 => ("float32", 4),
            64 => ("float64", 8),
            256 => ("int8", 1),
            512 => ("uint16", 2),
            768 => ("uint32", 4),
            1024 => ("int64", 8),
            1280 => ("uint64", 8),
            _ => throw new InvalidDataException("暂不支持该体素类型。")
        };
        if (I16(v2 ? 14 : 72) != bytes * 8) throw new InvalidDataException("位深不匹配。");
        var q = v2 ? I32(344) : I16(252);
        var s = v2 ? I32(348) : I16(254);
        if (q < 0 || s < 0) throw new InvalidDataException("空间编码错误。");
        var offset = v2 ? I64(168) : checked((long)Real(108, 0));
        if (offset < (v2 ? 544 : 352)) throw new InvalidDataException("数据偏移错误。");
        var minSize = checked(offset + dims.Aggregate((long)bytes, (n, d) => checked(n * d)));
        if (stream.CanSeek && stream.Length < minSize) throw new InvalidDataException("体素数据截断。");
        double slope = Real(112, 176), intercept = Real(116, 184);
        if (slope == 0 || double.IsNaN(slope)) (slope, intercept) = (1, 0);
        if (!double.IsFinite(slope) || !double.IsFinite(intercept)) throw new InvalidDataException("缩放错误。");

        string[]? sform = s == 0 ? null : Enumerable.Range(0, 12)
            .Select(i => Number(Real(280, 400, i))).Concat(["0", "0", "0", "1"]).ToArray();
        string[]? qform = null;
        if (q > 0)
        {
            var b = Real(256, 352);
            var c = Real(260, 360);
            var d = Real(264, 368);
            var square = 1 - b * b - c * c - d * d;
            var tolerance = v2 ? 6.661338147750939e-16 : 3.5762786865234375e-7;
            if (square < -tolerance || pix[0] is not (-1 or 1 or 0))
                throw new InvalidDataException("四元数错误。");
            var a = square < tolerance ? 0 : Math.Sqrt(square);
            var k = 2 / (a * a + b * b + c * c + d * d);
            var x = pix[1];
            var y = pix[2];
            var z = pix[3] * (pix[0] < 0 ? -1 : 1);
            double[] matrix =
            [
                x*(1-k*(c*c+d*d)), y*k*(b*c-a*d), z*k*(b*d+a*c), Real(268,376),
                x*k*(b*c+a*d), y*(1-k*(b*b+d*d)), z*k*(c*d-a*b), Real(272,384),
                x*k*(b*d-a*c), y*k*(c*d+a*b), z*(1-k*(b*b+c*c)), Real(276,392),
                0,0,0,1
            ];
            qform = matrix.Select(Number).ToArray();
        }
        var semantic = JsonSerializer.SerializeToElement(new
        {
            dimensions = dims,
            datatype = type,
            voxel_sizes = pix.Skip(1).Take(rank).Select(Number),
            qform_code = q,
            sform_code = s,
            qform_matrix = qform,
            sform_matrix = sform
        });
        return new(dims, code, bytes, be, offset, slope, intercept, semantic, v2 ? 540 : 348)
        {
            SpatialUnits = (v2 ? I32(500) : header[123]) & 7
        };
    }

    private static string Number(double value)
    {
        if (!double.IsFinite(value)) throw new InvalidDataException("非有限数值。");
        var n = Math.Round(value, 6, MidpointRounding.ToEven);
        return n == 0 ? "0" : n.ToString("0.######", CultureInfo.InvariantCulture);
    }

    public static Stream Open(Stream source)
    {
        source.Position = 0;
        var compressed = source.ReadByte() == 31 && source.ReadByte() == 139;
        source.Position = 0;
        return compressed ? new GZipStream(source, CompressionMode.Decompress, leaveOpen: true) : source;
    }
}
