using System.Runtime.InteropServices;
using System.Security.Cryptography;

namespace MedProvenance.HashInterop;

/// <summary>在同一条字节流上增量计算并定稿，仅供一个读取操作独占。</summary>
public sealed unsafe class StreamingDigest : IDisposable
{
    private readonly IncrementalHash? _managed;
    private readonly State? _rust;
    private bool _done;

    public StreamingDigest(IHashEngine engine)
    {
        if (engine is RustHashEngine)
        {
            _rust = mvm_sha256_stream_new();
            if (_rust.IsInvalid) throw new InvalidOperationException("无法初始化原生摘要。");
        }
        else _managed = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
    }

    public void Add(ReadOnlySpan<byte> block)
    {
        ObjectDisposedException.ThrowIf(_done, this);
        if (_managed != null) _managed.AppendData(block);
        else fixed (byte* input = block) RustHashEngine.Check(mvm_sha256_stream_update(_rust!, input, (nuint)block.Length));
    }

    public string Finish()
    {
        ObjectDisposedException.ThrowIf(_done, this);
        _done = true;
        Span<byte> output = stackalloc byte[32];
        if (_managed != null) _managed.GetHashAndReset(output);
        else fixed (byte* bytes = output) RustHashEngine.Check(mvm_sha256_stream_finish(_rust!, bytes));
        return Convert.ToHexStringLower(output);
    }

    public void Dispose()
    {
        _done = true;
        _rust?.Dispose();
        _managed?.Dispose();
    }

    private sealed class State : SafeHandle
    {
        public State() : base(nint.Zero, true) { }
        public override bool IsInvalid => handle == nint.Zero;
        protected override bool ReleaseHandle() { mvm_sha256_stream_free(handle); return true; }
    }

    [DllImport(NativeMethods.LibraryName, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    private static extern State mvm_sha256_stream_new();
    [DllImport(NativeMethods.LibraryName, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    private static extern int mvm_sha256_stream_update(State state, byte* input, nuint length);
    [DllImport(NativeMethods.LibraryName, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    private static extern int mvm_sha256_stream_finish(State state, byte* output);
    [DllImport(NativeMethods.LibraryName, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    private static extern void mvm_sha256_stream_free(nint state);
}
