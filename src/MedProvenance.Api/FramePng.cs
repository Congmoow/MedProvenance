using System.Buffers.Binary;
using System.IO.Compression;
using System.IO.Hashing;
using MedProvenance.Imaging;

namespace MedProvenance.Api;

internal static class FramePng
{
    // 直接写入 RGBA 扫描线，避免服务器依赖桌面窗口系统。
    public static byte[] Encode(SlicePreview image)
    {
        if (image.Width <= 0 || image.Height <= 0) throw new InvalidDataException("该对象没有像素帧。");
        using var output = new MemoryStream();
        output.Write([137, 80, 78, 71, 13, 10, 26, 10]);
        Span<byte> header = stackalloc byte[13];
        header.Clear();
        BinaryPrimitives.WriteInt32BigEndian(header, image.Width);
        BinaryPrimitives.WriteInt32BigEndian(header[4..], image.Height);
        header[8] = 8;
        header[9] = 6;
        Write(output, "IHDR"u8, header);
        using var data = new MemoryStream();
        using (var z = new ZLibStream(data, CompressionLevel.Fastest, true))
        {
            for (int y = 0; y < image.Height; y++)
            {
                z.WriteByte(0);
                z.Write(image.Pixels, y * image.Width * 4, image.Width * 4);
            }
        }
        Write(output, "IDAT"u8, data.GetBuffer().AsSpan(0, (int)data.Length));
        Write(output, "IEND"u8, []);
        return output.ToArray();
    }

    private static void Write(Stream target, ReadOnlySpan<byte> type, ReadOnlySpan<byte> data)
    {
        Span<byte> number = stackalloc byte[4];
        BinaryPrimitives.WriteInt32BigEndian(number, data.Length);
        target.Write(number);
        target.Write(type);
        target.Write(data);
        var crc = new Crc32();
        crc.Append(type);
        crc.Append(data);
        BinaryPrimitives.WriteUInt32BigEndian(number, crc.GetCurrentHashAsUInt32());
        target.Write(number);
    }
}
