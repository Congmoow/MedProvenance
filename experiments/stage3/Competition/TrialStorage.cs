using MedProvenance.Application.Abstractions;
using MedProvenance.Protocol;

namespace MedProvenance.Competition;

/// <summary>为 PostgreSQL 并发实验提供同一台机器上的私有临时对象存储。每个内容地址只登记一次。</summary>
internal sealed class TrialStorage(string root) : IObjectStoragePort
{
    private long _wire;
    private long _disk;
    private long _read;
    public long AttemptedBytes => Interlocked.Read(ref _wire);
    public long StoredBytes => Interlocked.Read(ref _disk);
    public long ReadBytes => Interlocked.Read(ref _read);

    public async Task<StoredBlob> PutAsync(Stream stream, string sha256, string mediaType, CancellationToken ct)
    {
        ProtocolValidation.Hash(sha256);
        var final = Path.Combine(root, sha256);
        var temporary = Path.Combine(root, Guid.NewGuid().ToString("N") + ".tmp");
        var size = stream.Length;
        Interlocked.Add(ref _wire, size);
        if (!File.Exists(final))
        {
            await using (var output = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                stream.Position = 0;
                await stream.CopyToAsync(output, ct);
            }
            try
            {
                File.Move(temporary, final);
                Interlocked.Add(ref _disk, size);
            }
            catch (IOException) when (File.Exists(final)) { File.Delete(temporary); }
        }
        await using var check = File.OpenRead(final);
        var digest = Convert.ToHexStringLower(await System.Security.Cryptography.SHA256.HashDataAsync(check, ct));
        if (digest != sha256 || check.Length != size) throw new InvalidDataException("临时对象存储读回不符");
        return new("trial", sha256, sha256, sha256, size, null);
    }

    public async Task CopyAsync(StoredBlob blob, Stream output, CancellationToken ct)
    {
        ProtocolValidation.Hash(blob.Sha256);
        if (blob.Bucket != "trial" || blob.ObjectKey != blob.Sha256 || blob.VersionId != blob.Sha256)
            throw new InvalidDataException("实验存储身份不符");
        await using var file = File.OpenRead(Path.Combine(root, blob.Sha256));
        Interlocked.Add(ref _read, file.Length);
        await file.CopyToAsync(output, ct);
    }
}
