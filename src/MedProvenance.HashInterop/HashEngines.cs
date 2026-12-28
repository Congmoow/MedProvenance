using System.Runtime.InteropServices;
using System.Text;
using MedProvenance.Protocol;

namespace MedProvenance.HashInterop;

public static class HashEngines
{
    private static readonly object Sync = new();
    private static string? _library;
    private static readonly string[] Exports = [
        "mvm_sha256_bytes","mvm_canonical_jcs","mvm_free_buffer","mvm_hash_file_sha256","mvm_hash_file_sha256_cancelable",
        "mvm_sha256_canonical_jcs","mvm_merkle_leaf_hash_v1","mvm_merkle_builder_new","mvm_merkle_builder_free",
        "mvm_merkle_builder_push_entry_json","mvm_merkle_builder_push_leaf_hash","mvm_merkle_builder_finalize",
        "mvm_merkle_v2_root_from_shards","mvm_verify_merkle_v2_proof",
        "mvm_sha256_stream_new","mvm_sha256_stream_update","mvm_sha256_stream_finish","mvm_sha256_stream_free"
    ];

    public static IHashEngine Configured() => Create(Environment.GetEnvironmentVariable("MVM_HASH_ENGINE"),
        Environment.GetEnvironmentVariable("MVM_HASH_LIBRARY"));

    public static IHashEngine Create(string? mode, string? library)
    {
        mode = mode?.Trim().ToLowerInvariant();
        if (mode is null or "" or "managed") return new ManagedStreamingHashEngine();
        if (mode is not ("native" or "auto")) throw new ArgumentException("MVM_HASH_ENGINE 仅支持 managed、native 或 auto。");
        if (string.IsNullOrEmpty(library) || !File.Exists(library))
        {
            if (mode == "auto") return new ManagedStreamingHashEngine();
            throw new DllNotFoundException("请用 MVM_HASH_LIBRARY 指定受信任的哈希动态库绝对路径。");
        }
        if (!Path.IsPathFullyQualified(library)) throw new ArgumentException("原生库必须使用绝对路径。");
        var path = Path.GetFullPath(library);
        lock (Sync)
        {
            if (_library == null)
            {
                var address = NativeLibrary.Load(path);
                try
                {
                    foreach (var entry in Exports) _ = NativeLibrary.GetExport(address, entry);
                    // 同一进程只绑定同一份 ABI。句柄释放函数必须来自分配它的模块。
                    NativeLibrary.SetDllImportResolver(typeof(NativeMethods).Assembly, (name, _, _) =>
                        name == NativeMethods.LibraryName ? address : nint.Zero);
                    _library = path;
                }
                catch
                {
                    NativeLibrary.Free(address);
                    throw;
                }
            }
            if (!string.Equals(_library, path, OperatingSystem.IsWindows() ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal))
                throw new InvalidOperationException("不能在同一进程替换已加载的校验库。");
            return new RustHashEngine();
        }
    }

    internal static void CheckOrder(ManifestEntry[] items, CancellationToken ct)
    {
        Guid previous = default;
        foreach (var item in items)
        {
            ct.ThrowIfCancellationRequested();
            item.Validate();
            if (item.ObjectId.CompareTo(previous) <= 0) throw new ProtocolException("INVALID_LEAF_ORDER");
            previous = item.ObjectId;
        }
    }

    internal static void CheckOrder(ShardRef[] items)
    {
        var previous = Array.Empty<byte>();
        long total = 0;
        foreach (var item in items)
        {
            var id = Encoding.UTF8.GetBytes(item.CaseId);
            if (id.AsSpan().SequenceCompareTo(previous) <= 0 || item.EntryCount <= 0 ||
                (total += item.EntryCount) > ProtocolConstants.MaxSafeInteger) throw new ProtocolException("INVALID_CASE_ORDER");
            ProtocolValidation.Hash(item.CaseManifestDigest);
            ProtocolValidation.Hash(item.CaseMerkleRoot);
            previous = id;
        }
    }
}
