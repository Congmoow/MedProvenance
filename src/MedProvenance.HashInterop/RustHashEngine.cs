using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;
using MedProvenance.Protocol;
using static MedProvenance.HashInterop.NativeMethods;

namespace MedProvenance.HashInterop;

public sealed record FileHashTiming(string Sha256Hex, long SizeBytes, ulong IoNanoseconds, ulong HashNanoseconds);

public sealed unsafe class RustHashEngine : IHashEngine
{
    internal RustHashEngine() { }
    public string EngineName => "RUST_C_ABI";

    public string Sha256(ReadOnlySpan<byte> bytes)
    {
        Span<byte> hash = stackalloc byte[32];
        fixed (byte* p = bytes, d = hash) Check(mvm_sha256_bytes(p, (nuint)bytes.Length, d));
        return Convert.ToHexStringLower(hash);
    }

    internal static void Check(int code)
    {
        switch ((MvmStatusCode)code)
        {
            case MvmStatusCode.Ok: return;
            case MvmStatusCode.IoError: throw new IOException("无法完整读取待校验的文件。");
            case MvmStatusCode.DuplicateObjectId: throw new ProtocolException("DUPLICATE_OBJECT_ID");
            case MvmStatusCode.InvalidJson or MvmStatusCode.InvalidUtf8: throw new ProtocolException("INVALID_JSON_TYPE");
            case MvmStatusCode.InvalidMerkleInput: throw new ProtocolException("INVALID_MERKLE_INPUT");
            default: throw new InvalidOperationException($"原生校验失败，状态 {code}。");
        }
    }

    public Task<(string Sha256Hex, long SizeBytes)> HashFileSha256Async(string filePath, CancellationToken ct = default)
        => Task.Run(() =>
        {
            var value = MeasureFile(filePath, ct);
            return (value.Sha256Hex, value.SizeBytes);
        }, ct);

    public FileHashTiming MeasureFile(string filePath, CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        ArgumentException.ThrowIfNullOrWhiteSpace(filePath);
        var path = new UTF8Encoding(false, true).GetBytes(Path.GetFullPath(filePath));
        Span<byte> hash = stackalloc byte[32];
        ulong size, io, ticks;
        fixed (byte* p = path, d = hash)
        {
            var rc = ct.CanBeCanceled ?
                mvm_hash_file_sha256_cancelable(p, (nuint)path.Length, d, &size, &io, &ticks,
                    () => ct.IsCancellationRequested ? (byte)1 : (byte)0) :
                mvm_hash_file_sha256(p, (nuint)path.Length, d, &size, &io, &ticks);
            if (rc == (int)MvmStatusCode.Cancelled) throw new OperationCanceledException(ct);
            Check(rc);
        }
        ct.ThrowIfCancellationRequested();
        return new(Convert.ToHexStringLower(hash), checked((long)size), io, ticks);
    }

    public byte[] Canonicalize(ReadOnlySpan<byte> json)
    {
        fixed (byte* p = json)
        {
            Check(mvm_canonical_jcs(p, (nuint)json.Length, out var result, out var size));
            using var buffer = new NativeBuffer(result, size);
            return buffer.Copy();
        }
    }

    public string Digest<T>(T value)
    {
        var raw = JsonSerializer.SerializeToUtf8Bytes(value, CanonicalJson.Options);
        Span<byte> hash = stackalloc byte[32];
        fixed (byte* p = raw, d = hash) Check(mvm_sha256_canonical_jcs(p, (nuint)raw.Length, d));
        return Convert.ToHexStringLower(hash);
    }

    public string CaseRoot(ManifestEntry[] ordered, CancellationToken ct = default)
    {
        HashEngines.CheckOrder(ordered, ct);
        using var tree = NewTree(ordered.Length);
        foreach (var entry in ordered)
        {
            ct.ThrowIfCancellationRequested();
            tree.Push(JsonSerializer.SerializeToUtf8Bytes(entry, CanonicalJson.Options));
        }
        return tree.Finish().Root;
    }

    public NativeMerkleTree NewTree(int capacity = 0) => new(capacity);

    public string DatasetRoot(ShardRef[] ordered)
    {
        HashEngines.CheckOrder(ordered);
        var raw = JsonSerializer.SerializeToUtf8Bytes(ordered, CanonicalJson.Options);
        Span<byte> hash = stackalloc byte[32];
        nuint count, height;
        fixed (byte* p = raw, d = hash) Check(mvm_merkle_v2_root_from_shards(p, (nuint)raw.Length, d, &count, &height));
        if (count != (nuint)ordered.Length) throw new ProtocolException("INVALID_CASE_COUNT");
        return Convert.ToHexStringLower(hash);
    }

    public bool Verify(InclusionProof proof, string trustedRoot)
    {
        ProtocolValidation.Hash(trustedRoot);
        var root = Convert.FromHexString(trustedRoot);
        var raw = JsonSerializer.SerializeToUtf8Bytes(proof, CanonicalJson.Options);
        fixed (byte* p = raw, r = root)
        {
            var status = mvm_verify_merkle_v2_proof(p, (nuint)raw.Length, r, out var valid);
            if (status == (int)MvmStatusCode.InvalidMerkleInput) return false;
            Check(status);
            return valid == 1;
        }
    }

    private sealed class NativeBuffer : SafeHandle
    {
        private readonly nuint _length;
        internal NativeBuffer(nint address, nuint length) : base(nint.Zero, true)
        {
            SetHandle(address);
            _length = length;
        }
        public override bool IsInvalid => handle == nint.Zero;
        internal byte[] Copy()
        {
            if (IsInvalid || _length == 0) throw new InvalidDataException("原生模块未生成规范字节。");
            var bytes = new byte[checked((int)_length)];
            Marshal.Copy(handle, bytes, 0, bytes.Length);
            GC.KeepAlive(this);
            return bytes;
        }
        protected override bool ReleaseHandle()
        {
            mvm_free_buffer(handle, _length);
            return true;
        }
    }
}

public sealed unsafe class NativeMerkleTree : IDisposable
{
    private readonly SafeMerkleBuilderHandle _handle;
    private readonly object _sync = new();
    private bool _finished;
    internal NativeMerkleTree(int capacity)
    {
        ArgumentOutOfRangeException.ThrowIfNegative(capacity);
        _handle = CreateBuilder((nuint)capacity);
        if (_handle.IsInvalid) throw new InvalidOperationException("无法初始化原生树。");
    }

    public byte[] Push(ReadOnlySpan<byte> entry)
    {
        lock (_sync)
        {
            EnsureOpen();
            var leaf = new byte[32];
            fixed (byte* p = entry, d = leaf)
                RustHashEngine.Check(mvm_merkle_builder_push_entry_json(_handle, p, (nuint)entry.Length, d));
            return leaf;
        }
    }

    public void PushHash(string objectId, ReadOnlySpan<byte> digest)
    {
        if (digest.Length != 32 || string.IsNullOrEmpty(objectId)) throw new ArgumentException("需要对象 ID 及 32 字节摘要。");
        var id = new UTF8Encoding(false, true).GetBytes(objectId);
        lock (_sync)
        {
            EnsureOpen();
            fixed (byte* p = id, d = digest)
                RustHashEngine.Check(mvm_merkle_builder_push_leaf_hash(_handle, p, (nuint)id.Length, d));
        }
    }

    public (string Root, int Count, int Height) Finish()
    {
        lock (_sync)
        {
            EnsureOpen();
            _finished = true;
            nuint count, height;
            Span<byte> output = stackalloc byte[32];
            fixed (byte* d = output) RustHashEngine.Check(mvm_merkle_builder_finalize(_handle, d, &count, &height));
            return (Convert.ToHexStringLower(output), checked((int)count), checked((int)height));
        }
    }

    private void EnsureOpen()
    {
        ObjectDisposedException.ThrowIf(_handle.IsClosed, this);
        if (_finished) throw new InvalidOperationException("树已定稿。");
    }

    public void Dispose()
    {
        lock (_sync) _handle.Dispose();
    }
}
