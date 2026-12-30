using System.Buffers;
using MedProvenance.HashInterop;

namespace MedProvenance.CacheDaemon;

/// <summary>在交付前检查同一条流。缓存文件替换、删除或截断都不会改变已核对的响应。</summary>
internal sealed class VerifiedStorage(Settings settings, IHashEngine engine)
{
    internal string Engine => engine.EngineName;

    private static Stream Spool(long length)
    {
        if (length <= 4 * 1024 * 1024) return new MemoryStream(checked((int)length));
        var options = new FileStreamOptions
        {
            Mode = FileMode.CreateNew,
            Access = FileAccess.ReadWrite,
            Share = FileShare.None,
            Options = FileOptions.DeleteOnClose | FileOptions.Asynchronous | FileOptions.SequentialScan
        };
        if (!OperatingSystem.IsWindows()) options.UnixCreateMode = UnixFileMode.UserRead | UnixFileMode.UserWrite;
        return new FileStream(Path.Combine(Path.GetTempPath(), Path.GetRandomFileName()), options);
    }

    internal async Task<Stream> VerifyAsync(Stream source, string hash, long expected, CancellationToken ct)
    {
        var buffer = ArrayPool<byte>.Shared.Rent(65536);
        var output = Spool(expected);
        try
        {
            using var digest = new StreamingDigest(engine);
            while (true)
            {
                var n = await source.ReadAsync(buffer.AsMemory(0, 65536), ct);
                if (n == 0) break;
                if (n > expected - output.Length) throw new InvalidDataException();
                digest.Add(buffer.AsSpan(0, n));
                await output.WriteAsync(buffer.AsMemory(0, n), ct);
            }
            if (output.Length != expected || digest.Finish() != hash) throw new InvalidDataException();
            output.Position = 0;
            return output;
        }
        catch
        {
            await output.DisposeAsync();
            throw;
        }
        finally { ArrayPool<byte>.Shared.Return(buffer, true); }
    }

    internal async Task<Stream?> ReadAsync(string hash, long? expected, CancellationToken ct)
    {
        var path = settings.Blob(hash);
        try
        {
            if ((File.GetAttributes(path) & (FileAttributes.ReparsePoint | FileAttributes.Directory)) != 0)
                throw new InvalidDataException();
            await using var file = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read | FileShare.Delete, 65536,
                FileOptions.Asynchronous | FileOptions.SequentialScan);
            if (expected.HasValue && file.Length != expected) throw new InvalidDataException();
            return await VerifyAsync(file, hash, file.Length, ct);
        }
        catch (FileNotFoundException) { return null; }
        catch (DirectoryNotFoundException) { return null; }
    }

    internal async Task SaveAsync(Stream content, string hash, CancellationToken ct)
    {
        if (settings.IsLab) throw new InvalidOperationException("实验室只读服务不接受写入。");
        var destination = settings.Blob(hash);
        var path = Path.Combine(settings.DirectoryPath, "." + Guid.NewGuid().ToString("N") + ".partial");
        bool created = false;
        try
        {
            var options = new FileStreamOptions
            {
                Access = FileAccess.Write,
                Mode = FileMode.CreateNew,
                Share = FileShare.None,
                Options = FileOptions.Asynchronous | FileOptions.SequentialScan
            };
            if (!OperatingSystem.IsWindows()) options.UnixCreateMode = UnixFileMode.UserRead | UnixFileMode.UserWrite;
            await using (var file = new FileStream(path, options))
            {
                created = true;
                await content.CopyToAsync(file, 65536, ct);
                await file.FlushAsync(ct);
            }
            ct.ThrowIfCancellationRequested();
            File.Move(path, destination, true);
            created = false;
        }
        finally
        {
            content.Position = 0;
            if (created) File.Delete(path);
        }
    }
}
