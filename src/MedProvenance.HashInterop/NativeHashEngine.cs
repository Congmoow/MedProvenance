using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using MedProvenance.Protocol;

namespace MedProvenance.HashInterop;

public enum MvmStatusCode
{
    Ok = 0,
    NullPointer = 1,
    InvalidUtf8 = 2,
    InvalidJson = 3,
    InvalidMerkleInput = 4,
    DuplicateObjectId = 5,
    IoError = 6,
    InternalPanic = 7,
    Cancelled = 8,
}

/// <summary>
/// SafeHandle wrapper around Rust's opaque streaming MvmMerkleBuilderHandle.
/// </summary>
public sealed class SafeMerkleBuilderHandle : SafeHandle
{
    public SafeMerkleBuilderHandle()
        : base(nint.Zero, ownsHandle: true)
    {
    }

    public SafeMerkleBuilderHandle(nint handle)
        : base(nint.Zero, ownsHandle: true)
    {
        SetHandle(handle);
    }

    public override bool IsInvalid => handle == nint.Zero;

    protected override bool ReleaseHandle()
    {
        NativeMethods.mvm_merkle_builder_free(handle);
        return true;
    }
}

/// <summary>
/// Exact P/Invoke declarations matching crates/hash-engine/src/ffi.rs (C ABI).
/// Native cdylib is loaded dynamically when available; Stage 1A runs standalone on pure C#.
/// </summary>
public static unsafe class NativeMethods
{
    public const string LibraryName = "mvm_hash_engine";

    [DllImport(LibraryName, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    internal static extern int mvm_sha256_bytes(byte* input, nuint length, byte* output);

    [DllImport(LibraryName, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    public static extern void mvm_free_buffer(nint ptr, nuint len);

    [DllImport(LibraryName, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    public static extern int mvm_canonical_jcs(byte* jsonPtr, nuint jsonLen, out nint outPtr, out nuint outLen);

    [DllImport(LibraryName, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    public static extern int mvm_sha256_canonical_jcs(byte* jsonPtr, nuint jsonLen, byte* outDigest32);

    [DllImport(LibraryName, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    public static extern int mvm_merkle_leaf_hash_v1(byte* entryJsonPtr, nuint entryJsonLen, byte* outDigest32);

    [DllImport(LibraryName, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    public static extern int mvm_hash_file_sha256(
        byte* pathPtr,
        nuint pathLen,
        byte* outDigest32,
        ulong* outSizeBytes,
        ulong* outIoNs,
        ulong* outHashNs);

    [DllImport(LibraryName, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    public static extern nint mvm_merkle_builder_new(nuint capacity);

    [DllImport(LibraryName, EntryPoint = "mvm_merkle_builder_new", CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    internal static extern SafeMerkleBuilderHandle CreateBuilder(nuint capacity);

    // 保留底层 C ABI 对照入口。托管调用使用下面的 SafeHandle 重载，防止并发释放。
    [DllImport(LibraryName, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    public static extern int mvm_merkle_builder_push_entry_json(nint handle, byte* entryJsonPtr, nuint entryJsonLen, byte* outLeafDigest32);

    [DllImport(LibraryName, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    public static extern int mvm_merkle_builder_push_leaf_hash(nint handle, byte* objectIdPtr, nuint objectIdLen, byte* leafDigest32);

    [DllImport(LibraryName, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    public static extern int mvm_merkle_builder_finalize(nint handle, byte* outRoot32, nuint* outLeafCount, nuint* outTreeHeight);

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    internal delegate byte IsCancelled();

    [DllImport(LibraryName, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    internal static extern int mvm_hash_file_sha256_cancelable(byte* pathPtr, nuint pathLen, byte* outDigest32,
        ulong* outSizeBytes, ulong* outIoNs, ulong* outHashNs, IsCancelled isCancelled);

    [DllImport(LibraryName, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    public static extern int mvm_merkle_builder_push_entry_json(
        SafeMerkleBuilderHandle handle,
        byte* entryJsonPtr,
        nuint entryJsonLen,
        byte* outLeafDigest32);

    [DllImport(LibraryName, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    public static extern int mvm_merkle_builder_push_leaf_hash(
        SafeMerkleBuilderHandle handle,
        byte* objectIdPtr,
        nuint objectIdLen,
        byte* leafDigest32);

    [DllImport(LibraryName, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    public static extern int mvm_merkle_builder_finalize(
        SafeMerkleBuilderHandle handle,
        byte* outRoot32,
        nuint* outLeafCount,
        nuint* outTreeHeight);

    [DllImport(LibraryName, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    public static extern void mvm_merkle_builder_free(nint handle);

    [DllImport(LibraryName, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    public static extern int mvm_merkle_v2_root_from_shards(
        byte* shardsJsonPtr,
        nuint shardsJsonLen,
        byte* outRoot32,
        nuint* outCaseCount,
        nuint* outUpperHeight);

    [DllImport(LibraryName, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    public static extern int mvm_verify_merkle_v2_proof(
        byte* proofJsonPtr,
        nuint proofJsonLen,
        byte* expectedRoot32,
        out byte outValid);
}

public interface IHashEngine : ISnapshotHasher
{
    string EngineName { get; }
    Task<(string Sha256Hex, long SizeBytes)> HashFileSha256Async(string filePath, CancellationToken ct = default);
    byte[] Canonicalize(ReadOnlySpan<byte> json);
    string Sha256(ReadOnlySpan<byte> bytes);
    bool Verify(InclusionProof proof, string trustedRoot);
}

/// <summary>
/// 纯托管实现，可在没有 Rust 动态库的主机运行。
/// </summary>
public sealed class ManagedStreamingHashEngine : IHashEngine
{
    private const int BufferSize = 64 * 1024;

    public string EngineName => "CSHARP_PIPELINES";
    public string Sha256(ReadOnlySpan<byte> bytes) => ProtocolConstants.Sha256Hex(bytes);

    public string Digest<T>(T value) => CanonicalJson.Digest(value);
    public byte[] Canonicalize(ReadOnlySpan<byte> json) =>
        CanonicalJson.Bytes(JsonSerializer.Deserialize<JsonElement>(json, CanonicalJson.Options));
    public bool Verify(InclusionProof proof, string trustedRoot) => proof.Verify(trustedRoot);

    public string CaseRoot(ManifestEntry[] ordered, CancellationToken ct = default)
    {
        HashEngines.CheckOrder(ordered, ct);
        return MerkleTree.Root(ordered);
    }

    public string DatasetRoot(ShardRef[] ordered)
    {
        HashEngines.CheckOrder(ordered);
        return MerkleTree.Root(ordered, true);
    }

    public async Task<(string Sha256Hex, long SizeBytes)> HashFileSha256Async(string filePath, CancellationToken ct = default)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(filePath);
        using var hasher = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        var buffer = new byte[BufferSize];
        long total = 0;

        await using var stream = new FileStream(
            filePath,
            FileMode.Open,
            FileAccess.Read,
            FileShare.Read,
            BufferSize,
            FileOptions.Asynchronous | FileOptions.SequentialScan);

        int read;
        while ((read = await stream.ReadAsync(buffer.AsMemory(0, buffer.Length), ct).ConfigureAwait(false)) > 0)
        {
            hasher.AppendData(buffer, 0, read);
            total += read;
        }

        Span<byte> digest = stackalloc byte[32];
        hasher.GetHashAndReset(digest);
        return (Convert.ToHexStringLower(digest), total);
    }
}
