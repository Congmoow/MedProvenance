//! Stable C ABI surface for .NET 10 P/Invoke (`MedProvenance.HashInterop`) and
//! Python `ctypes`/`cffi` callers (D-086 / D-087).
//!
//! Memory ownership contract:
//! - Fixed-width 32-byte digests are written directly into caller-allocated
//!   buffers (e.g., C# `stackalloc byte[32]`) with zero Rust heap allocation.
//! - Variable-length outputs (`mvm_canonical_jcs`) are allocated by Rust and
//!   MUST be released with [`mvm_free_buffer`] (wrapped by C# `SafeHandle`).
//! - Streaming Merkle builders are opaque handles allocated by
//!   [`mvm_merkle_builder_new`] and released with [`mvm_merkle_builder_free`].
//! - Panics are caught at every `extern "C"` boundary and translated into
//!   `MVM_STATUS_INTERNAL_PANIC`.

use crate::error::HashEngineError;
use crate::hashing::hash_file_sha256_until;
use crate::protocol::{
    canonical_jcs, merkle_leaf_hash_v1_bytes, merkle_tree_summary_v2, sha256_canonical_jcs_bytes,
    verify_merkle_v2_inclusion_proof_bytes, MerkleV1Builder,
};
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::ptr;
use std::slice;

pub const MVM_STATUS_OK: i32 = 0;
pub const MVM_STATUS_NULL_POINTER: i32 = 1;
pub const MVM_STATUS_INVALID_UTF8: i32 = 2;
pub const MVM_STATUS_INVALID_JSON: i32 = 3;
pub const MVM_STATUS_INVALID_MERKLE_INPUT: i32 = 4;
pub const MVM_STATUS_DUPLICATE_OBJECT_ID: i32 = 5;
pub const MVM_STATUS_IO_ERROR: i32 = 6;
pub const MVM_STATUS_INTERNAL_PANIC: i32 = 7;
pub const MVM_STATUS_CANCELLED: i32 = 8;

/// 对即将交付给调用者的同一段字节复核摘要，避免校验路径后再次打开文件。
///
/// # Safety
/// 输入在本次调用中保持只读且长度有效。输出必须至少有 32 个可写字节。
#[no_mangle]
pub unsafe extern "C" fn mvm_sha256_bytes(input: *const u8, len: usize, output: *mut u8) -> i32 {
    use sha2::{Digest, Sha256};
    guarded(|| {
        if output.is_null() || (input.is_null() && len != 0) {
            return MVM_STATUS_NULL_POINTER;
        }
        let raw = if len == 0 {
            &[][..]
        } else {
            unsafe { slice::from_raw_parts(input, len) }
        };
        let value = Sha256::digest(raw);
        unsafe {
            ptr::copy_nonoverlapping(value.as_ptr(), output, 32);
        }
        MVM_STATUS_OK
    })
}

/// E3 的定长测量结构，不向日志返回源路径。
#[repr(C)]
pub struct MvmFileMeasurement {
    pub size: u64,
    pub io_ns: u64,
    pub hash_ns: u64,
    pub elapsed_ns: u64,
    pub digest: [u8; 32],
}

/// 每次只测一种算法。0 代表 SHA-256，1 代表仅供研究的 BLAKE3。
/// 路径按 UTF-8 编码并以单个 NUL 分隔，无末尾分隔符。
///
/// # Safety
/// 输入在本次调用期间须保持有效。output 指向可写入 count 条记录的连续缓冲区。
#[no_mangle]
pub unsafe extern "C" fn mvm_benchmark_hash_files_single(
    input: *const u8,
    len: usize,
    count: usize,
    algorithm: u8,
    workers: usize,
    output: *mut MvmFileMeasurement,
) -> i32 {
    guarded(|| {
        if output.is_null() || input.is_null() {
            return MVM_STATUS_NULL_POINTER;
        }
        let algorithm = match algorithm {
            0 => "SHA-256",
            1 => "BLAKE3",
            _ => return MVM_STATUS_INVALID_MERKLE_INPUT,
        };
        let paths = match unsafe { read_utf8_slice(input, len) } {
            Ok(s) => s.split('\0').collect::<Vec<_>>(),
            Err(status) => return status,
        };
        if count != paths.len() || paths.iter().any(|path| path.is_empty()) || workers == 0 {
            return MVM_STATUS_INVALID_MERKLE_INPUT;
        }
        let rows =
            match crate::hashing::benchmark_hash_files_single(&paths, algorithm, Some(workers)) {
                Ok(rows) => rows,
                Err(error) => return error_to_status(&error),
            };
        for (i, row) in rows.iter().enumerate() {
            let Some(text) = &row.digest else {
                return MVM_STATUS_IO_ERROR;
            };
            let mut digest = [0_u8; 32];
            for (n, slot) in digest.iter_mut().enumerate() {
                let Ok(b) = u8::from_str_radix(&text[2 * n..2 * n + 2], 16) else {
                    return MVM_STATUS_INTERNAL_PANIC;
                };
                *slot = b;
            }
            let measured = MvmFileMeasurement {
                size: row.size_bytes,
                io_ns: (row.io_time_ms * 1e6).round() as u64,
                hash_ns: (row.hash_time_ms * 1e6).round() as u64,
                elapsed_ns: (row.total_time_ms * 1e6).round() as u64,
                digest,
            };
            unsafe {
                output.add(i).write(measured);
            }
        }
        MVM_STATUS_OK
    })
}

/// 缓存取件使用分块更新，避免重新按路径打开已验证的文件。
pub struct MvmSha256State(sha2::Sha256);

#[no_mangle]
pub extern "C" fn mvm_sha256_stream_new() -> *mut MvmSha256State {
    catch_unwind(|| Box::into_raw(Box::new(MvmSha256State(sha2::Sha256::default()))))
        .unwrap_or(ptr::null_mut())
}

/// # Safety
/// state 必须是未释放且无并发访问的上下文，input 指向 len 个可读字节。
#[no_mangle]
pub unsafe extern "C" fn mvm_sha256_stream_update(
    state: *mut MvmSha256State,
    input: *const u8,
    len: usize,
) -> i32 {
    use sha2::Digest;
    guarded(|| {
        if state.is_null() || (input.is_null() && len > 0) {
            return MVM_STATUS_NULL_POINTER;
        }
        if len > 0 {
            unsafe {
                (*state).0.update(slice::from_raw_parts(input, len));
            }
        }
        MVM_STATUS_OK
    })
}

/// # Safety
/// state 须保持有效且独占。output 指向 32 个可写字节。调用完成后仍需释放上下文。
#[no_mangle]
pub unsafe extern "C" fn mvm_sha256_stream_finish(
    state: *mut MvmSha256State,
    output: *mut u8,
) -> i32 {
    use sha2::Digest;
    guarded(|| {
        if state.is_null() || output.is_null() {
            return MVM_STATUS_NULL_POINTER;
        }
        let value = unsafe { (*state).0.finalize_reset() };
        unsafe {
            ptr::copy_nonoverlapping(value.as_ptr(), output, 32);
        }
        MVM_STATUS_OK
    })
}

/// # Safety
/// 仅可传入本库分配且尚未释放的上下文，释放后不得再次调用。
#[no_mangle]
pub unsafe extern "C" fn mvm_sha256_stream_free(state: *mut MvmSha256State) {
    if !state.is_null() {
        let _ = catch_unwind(AssertUnwindSafe(|| unsafe {
            drop(Box::from_raw(state));
        }));
    }
}

/// Opaque handle backing the streaming Merkle v1 C ABI builder.
pub struct MvmMerkleBuilderHandle {
    inner: MerkleV1Builder,
}

fn error_to_status(err: &HashEngineError) -> i32 {
    match err {
        HashEngineError::InvalidJson(_) => MVM_STATUS_INVALID_JSON,
        HashEngineError::InvalidMerkleInput(_) => MVM_STATUS_INVALID_MERKLE_INPUT,
        HashEngineError::DuplicateObjectId(_) => MVM_STATUS_DUPLICATE_OBJECT_ID,
        HashEngineError::InvalidWorkers(_)
        | HashEngineError::UnsupportedAlgorithm(_)
        | HashEngineError::ThreadPoolBuild(_) => MVM_STATUS_INVALID_MERKLE_INPUT,
    }
}

unsafe fn read_utf8_slice<'a>(ptr: *const u8, len: usize) -> Result<&'a str, i32> {
    if len == 0 {
        return Ok("");
    }
    if ptr.is_null() {
        return Err(MVM_STATUS_NULL_POINTER);
    }
    let bytes = unsafe { slice::from_raw_parts(ptr, len) };
    std::str::from_utf8(bytes).map_err(|_| MVM_STATUS_INVALID_UTF8)
}

fn guarded<F: FnOnce() -> i32>(f: F) -> i32 {
    match catch_unwind(AssertUnwindSafe(f)) {
        Ok(code) => code,
        Err(_) => MVM_STATUS_INTERNAL_PANIC,
    }
}

/// Releases a variable-length UTF-8 buffer previously allocated by Rust C ABI
/// functions such as [`mvm_canonical_jcs`]. Passing `null` or `len == 0` is a
/// safe no-op.
///
/// # Safety
/// `ptr` and `len` must originate from a single call to a Rust C ABI allocator
/// in this library and must not be freed more than once.
#[no_mangle]
pub unsafe extern "C" fn mvm_free_buffer(ptr: *mut u8, len: usize) {
    let _ = catch_unwind(AssertUnwindSafe(|| {
        if ptr.is_null() || len == 0 {
            return;
        }
        let slice_ptr = ptr::slice_from_raw_parts_mut(ptr, len);
        unsafe {
            drop(Box::from_raw(slice_ptr));
        }
    }));
}

/// Canonicalizes a UTF-8 JSON buffer into restricted RFC 8785 JCS form.
///
/// On `MVM_STATUS_OK`, writes a newly allocated byte buffer pointer and length
/// into `out_ptr` and `out_len`; caller must free via [`mvm_free_buffer`].
///
/// # Safety
/// `json_ptr` must be valid for `json_len` bytes when `json_len > 0`.
/// `out_ptr` and `out_len` must be valid non-null writable pointers.
#[no_mangle]
pub unsafe extern "C" fn mvm_canonical_jcs(
    json_ptr: *const u8,
    json_len: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    guarded(|| {
        if out_ptr.is_null() || out_len.is_null() {
            return MVM_STATUS_NULL_POINTER;
        }
        unsafe {
            *out_ptr = ptr::null_mut();
            *out_len = 0;
        }
        let input = match unsafe { read_utf8_slice(json_ptr, json_len) } {
            Ok(s) => s,
            Err(code) => return code,
        };
        match canonical_jcs(input) {
            Ok(canonical) => {
                let boxed: Box<[u8]> = canonical.into_bytes().into_boxed_slice();
                let len = boxed.len();
                let raw = if len == 0 {
                    ptr::null_mut()
                } else {
                    Box::into_raw(boxed) as *mut u8
                };
                unsafe {
                    *out_ptr = raw;
                    *out_len = len;
                }
                MVM_STATUS_OK
            }
            Err(err) => error_to_status(&err),
        }
    })
}

/// Computes raw 32-byte `SHA-256(JCS(json))` directly into caller-provided
/// `out_digest_32`.
///
/// # Safety
/// `json_ptr` must be valid for `json_len` bytes when `json_len > 0`.
/// `out_digest_32` must point to at least 32 writable bytes.
#[no_mangle]
pub unsafe extern "C" fn mvm_sha256_canonical_jcs(
    json_ptr: *const u8,
    json_len: usize,
    out_digest_32: *mut u8,
) -> i32 {
    guarded(|| {
        if out_digest_32.is_null() {
            return MVM_STATUS_NULL_POINTER;
        }
        let input = match unsafe { read_utf8_slice(json_ptr, json_len) } {
            Ok(s) => s,
            Err(code) => return code,
        };
        match sha256_canonical_jcs_bytes(input) {
            Ok(digest) => {
                unsafe {
                    ptr::copy_nonoverlapping(digest.as_ptr(), out_digest_32, 32);
                }
                MVM_STATUS_OK
            }
            Err(err) => error_to_status(&err),
        }
    })
}

/// Computes raw 32-byte Merkle v1 leaf hash (`SHA256(0x00 || JCS(entry))`)
/// directly into caller-provided `out_digest_32`.
///
/// # Safety
/// `entry_json_ptr` must be valid for `entry_json_len` bytes when `entry_json_len > 0`.
/// `out_digest_32` must point to at least 32 writable bytes.
#[no_mangle]
pub unsafe extern "C" fn mvm_merkle_leaf_hash_v1(
    entry_json_ptr: *const u8,
    entry_json_len: usize,
    out_digest_32: *mut u8,
) -> i32 {
    guarded(|| {
        if out_digest_32.is_null() {
            return MVM_STATUS_NULL_POINTER;
        }
        let input = match unsafe { read_utf8_slice(entry_json_ptr, entry_json_len) } {
            Ok(s) => s,
            Err(code) => return code,
        };
        match merkle_leaf_hash_v1_bytes(input) {
            Ok(digest) => {
                unsafe {
                    ptr::copy_nonoverlapping(digest.as_ptr(), out_digest_32, 32);
                }
                MVM_STATUS_OK
            }
            Err(err) => error_to_status(&err),
        }
    })
}

/// Streams a single file using the thread-local 64 KiB buffer and writes raw
/// 32-byte SHA-256, file size, and separated I/O & hash nanoseconds into
/// caller-provided pointers (`out_size_bytes`, `out_io_ns`, `out_hash_ns` are optional).
///
/// # Safety
/// `path_ptr` must be valid for `path_len` bytes; `out_digest_32` must point to
/// at least 32 writable bytes.
#[no_mangle]
pub unsafe extern "C" fn mvm_hash_file_sha256(
    path_ptr: *const u8,
    path_len: usize,
    out_digest_32: *mut u8,
    out_size_bytes: *mut u64,
    out_io_ns: *mut u64,
    out_hash_ns: *mut u64,
) -> i32 {
    unsafe {
        mvm_hash_file_sha256_cancelable(
            path_ptr,
            path_len,
            out_digest_32,
            out_size_bytes,
            out_io_ns,
            out_hash_ns,
            None,
        )
    }
}

/// 在打开文件前和每次读取之前同步检查取消。返回 8 时不交付部分摘要。
///
/// # Safety
/// 指针长度与 mvm_hash_file_sha256 一致。回调必须在调用期间有效，不得向外抛出异常。
#[no_mangle]
pub unsafe extern "C" fn mvm_hash_file_sha256_cancelable(
    path_ptr: *const u8,
    path_len: usize,
    out_digest_32: *mut u8,
    out_size_bytes: *mut u64,
    out_io_ns: *mut u64,
    out_hash_ns: *mut u64,
    cancelled: Option<extern "C" fn() -> u8>,
) -> i32 {
    guarded(|| {
        if path_ptr.is_null() || path_len == 0 || out_digest_32.is_null() {
            return MVM_STATUS_NULL_POINTER;
        }
        let path = match unsafe { read_utf8_slice(path_ptr, path_len) } {
            Ok(s) => s,
            Err(code) => return code,
        };
        match hash_file_sha256_until(path, || cancelled.is_some_and(|cb| cb() != 0)) {
            Ok(None) => MVM_STATUS_CANCELLED,
            Ok(Some(outcome)) => {
                unsafe {
                    ptr::copy_nonoverlapping(outcome.digest.as_ptr(), out_digest_32, 32);
                    if !out_size_bytes.is_null() {
                        *out_size_bytes = outcome.size_bytes;
                    }
                    if !out_io_ns.is_null() {
                        *out_io_ns = outcome.io_ns;
                    }
                    if !out_hash_ns.is_null() {
                        *out_hash_ns = outcome.hash_ns;
                    }
                }
                MVM_STATUS_OK
            }
            Err(_) => MVM_STATUS_IO_ERROR,
        }
    })
}

/// Allocates a new streaming Merkle v1 builder handle. Caller must release via
/// [`mvm_merkle_builder_free`].
#[no_mangle]
pub extern "C" fn mvm_merkle_builder_new(capacity: usize) -> *mut MvmMerkleBuilderHandle {
    match catch_unwind(AssertUnwindSafe(|| {
        let handle = Box::new(MvmMerkleBuilderHandle {
            inner: MerkleV1Builder::with_capacity(capacity),
        });
        Box::into_raw(handle)
    })) {
        Ok(ptr) => ptr,
        Err(_) => ptr::null_mut(),
    }
}

/// Validates and appends a single 9-field Manifest entry JSON object into the
/// streaming Merkle v1 builder. If `out_leaf_digest_32` is non-null, writes the
/// computed 32-byte leaf digest into it.
///
/// # Safety
/// `handle` must be a valid pointer returned by [`mvm_merkle_builder_new`].
#[no_mangle]
pub unsafe extern "C" fn mvm_merkle_builder_push_entry_json(
    handle: *mut MvmMerkleBuilderHandle,
    entry_json_ptr: *const u8,
    entry_json_len: usize,
    out_leaf_digest_32: *mut u8,
) -> i32 {
    guarded(|| {
        if handle.is_null() {
            return MVM_STATUS_NULL_POINTER;
        }
        let input = match unsafe { read_utf8_slice(entry_json_ptr, entry_json_len) } {
            Ok(s) => s,
            Err(code) => return code,
        };
        let builder = unsafe { &mut (*handle).inner };
        match builder.push_entry_json(input) {
            Ok(digest) => {
                if !out_leaf_digest_32.is_null() {
                    unsafe {
                        ptr::copy_nonoverlapping(digest.as_ptr(), out_leaf_digest_32, 32);
                    }
                }
                MVM_STATUS_OK
            }
            Err(err) => error_to_status(&err),
        }
    })
}

/// Appends a pre-computed 32-byte Merkle v1 leaf hash (for L0 cached/incremental
/// leaves) into the streaming builder.
///
/// # Safety
/// `handle` must be valid, `object_id_ptr` must be valid for `object_id_len`
/// UTF-8 bytes, and `leaf_digest_32` must point to 32 readable bytes.
#[no_mangle]
pub unsafe extern "C" fn mvm_merkle_builder_push_leaf_hash(
    handle: *mut MvmMerkleBuilderHandle,
    object_id_ptr: *const u8,
    object_id_len: usize,
    leaf_digest_32: *const u8,
) -> i32 {
    guarded(|| {
        if handle.is_null() || leaf_digest_32.is_null() {
            return MVM_STATUS_NULL_POINTER;
        }
        let oid = match unsafe { read_utf8_slice(object_id_ptr, object_id_len) } {
            Ok(s) => s,
            Err(code) => return code,
        };
        let mut digest = [0u8; 32];
        unsafe {
            ptr::copy_nonoverlapping(leaf_digest_32, digest.as_mut_ptr(), 32);
        }
        let builder = unsafe { &mut (*handle).inner };
        match builder.push_prehashed_leaf(oid.to_owned(), digest) {
            Ok(()) => MVM_STATUS_OK,
            Err(err) => error_to_status(&err),
        }
    })
}

/// Sorts leaves by UTF-8 `object_id`, rejects duplicate IDs, and writes the
/// 32-byte Merkle v1 root plus optional `leaf_count` and `tree_height`.
/// Does not free `handle`; caller must still call [`mvm_merkle_builder_free`].
///
/// # Safety
/// `handle` must be valid and `out_root_32` must point to 32 writable bytes.
#[no_mangle]
pub unsafe extern "C" fn mvm_merkle_builder_finalize(
    handle: *mut MvmMerkleBuilderHandle,
    out_root_32: *mut u8,
    out_leaf_count: *mut usize,
    out_tree_height: *mut usize,
) -> i32 {
    guarded(|| {
        if handle.is_null() || out_root_32.is_null() {
            return MVM_STATUS_NULL_POINTER;
        }
        let builder = unsafe { &mut (*handle).inner };
        match builder.compute_root_bytes() {
            Ok((root, leaf_count, tree_height)) => {
                unsafe {
                    ptr::copy_nonoverlapping(root.as_ptr(), out_root_32, 32);
                    if !out_leaf_count.is_null() {
                        *out_leaf_count = leaf_count;
                    }
                    if !out_tree_height.is_null() {
                        *out_tree_height = tree_height;
                    }
                }
                MVM_STATUS_OK
            }
            Err(err) => error_to_status(&err),
        }
    })
}

/// Frees a streaming Merkle v1 builder handle. Passing `null` is a safe no-op.
///
/// # Safety
/// `handle` must be either `null` or a pointer returned by
/// [`mvm_merkle_builder_new`] that has not already been freed.
#[no_mangle]
pub unsafe extern "C" fn mvm_merkle_builder_free(handle: *mut MvmMerkleBuilderHandle) {
    let _ = catch_unwind(AssertUnwindSafe(|| {
        if handle.is_null() {
            return;
        }
        unsafe {
            drop(Box::from_raw(handle));
        }
    }));
}

/// Computes the 32-byte Case-Sharded Hierarchical Merkle v2 root from a JSON
/// array of `CaseShardRef` records (`{case_id, entry_count, case_manifest_digest, case_merkle_root}`).
///
/// # Safety
/// `shards_json_ptr` must be valid for `shards_json_len` bytes when non-zero;
/// `out_root_32` must point to at least 32 writable bytes.
#[no_mangle]
pub unsafe extern "C" fn mvm_merkle_v2_root_from_shards(
    shards_json_ptr: *const u8,
    shards_json_len: usize,
    out_root_32: *mut u8,
    out_case_count: *mut usize,
    out_upper_height: *mut usize,
) -> i32 {
    guarded(|| {
        if out_root_32.is_null() {
            return MVM_STATUS_NULL_POINTER;
        }
        let input = match unsafe { read_utf8_slice(shards_json_ptr, shards_json_len) } {
            Ok(s) => s,
            Err(code) => return code,
        };
        match merkle_tree_summary_v2(input) {
            Ok(summary) => {
                let mut raw = [0u8; 32];
                let hex = summary.root.as_bytes();
                for i in 0..32 {
                    let hi = match hex[2 * i] {
                        b'0'..=b'9' => hex[2 * i] - b'0',
                        b'a'..=b'f' => hex[2 * i] - b'a' + 10,
                        _ => 0,
                    };
                    let lo = match hex[2 * i + 1] {
                        b'0'..=b'9' => hex[2 * i + 1] - b'0',
                        b'a'..=b'f' => hex[2 * i + 1] - b'a' + 10,
                        _ => 0,
                    };
                    raw[i] = (hi << 4) | lo;
                }
                unsafe {
                    ptr::copy_nonoverlapping(raw.as_ptr(), out_root_32, 32);
                    if !out_case_count.is_null() {
                        *out_case_count = summary.case_count;
                    }
                    if !out_upper_height.is_null() {
                        *out_upper_height = summary.upper_tree_height;
                    }
                }
                MVM_STATUS_OK
            }
            Err(err) => error_to_status(&err),
        }
    })
}

/// Independently verifies a two-stage Merkle v2 inclusion proof JSON payload
/// against `expected_root_32`, writing `1` (valid) or `0` (invalid) to `out_valid`.
///
/// # Safety
/// `proof_json_ptr` must be valid for `proof_json_len` bytes, `expected_root_32`
/// must point to 32 readable bytes, and `out_valid` must be a valid writable pointer.
#[no_mangle]
pub unsafe extern "C" fn mvm_verify_merkle_v2_proof(
    proof_json_ptr: *const u8,
    proof_json_len: usize,
    expected_root_32: *const u8,
    out_valid: *mut u8,
) -> i32 {
    guarded(|| {
        if expected_root_32.is_null() || out_valid.is_null() {
            return MVM_STATUS_NULL_POINTER;
        }
        unsafe {
            *out_valid = 0;
        }
        let input = match unsafe { read_utf8_slice(proof_json_ptr, proof_json_len) } {
            Ok(s) => s,
            Err(code) => return code,
        };
        let mut expected = [0u8; 32];
        unsafe {
            ptr::copy_nonoverlapping(expected_root_32, expected.as_mut_ptr(), 32);
        }
        match verify_merkle_v2_inclusion_proof_bytes(input, &expected) {
            Ok(valid) => {
                unsafe {
                    *out_valid = if valid { 1 } else { 0 };
                }
                MVM_STATUS_OK
            }
            Err(err) => error_to_status(&err),
        }
    })
}
