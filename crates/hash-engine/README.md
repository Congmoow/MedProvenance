# `crates/hash-engine` — Rust C ABI + Rayon Hash & Protocol Engine

High-performance streaming file hashing (`SHA-256` & `BLAKE3`), restricted RFC 8785 JCS canonicalization, streaming Merkle v1 computation, and stable C ABI crate (`cdylib` + `rlib`) for the Medical Imaging Dataset Version Management & Traceability Platform (D-086 / D-087).

## Specification Alignment

- Rust C ABI integration boundary: `docs/02-system-overall-design.md` §8 & `docs/09-target-architecture-and-transition-plan.md` §4.2
- Restricted RFC 8785 JCS (safe integers `±(2^53 - 1)`, no floats, UTF-16 key sort, duplicate-key & lone-surrogate rejection): `docs/03-data-model-and-version-specification.md` §6
- Merkle v1 (domain separation `0x00` / `0x01` / `0x02`, empty root `MVM-MERKLE-V1-EMPTY`, odd-node duplication, UTF-8 `object_id` sorting): `docs/06-merkle-tree-specification.md`
- Frozen vectors verified directly in `tests/protocol_vectors.rs`:
  - `docs/fixtures/archive-v1/merkle-v1-test-vectors.json`
  - `docs/fixtures/archive-v3/manifest-v3-test-vectors.json`
  - `docs/fixtures/archive-v3/commitment-v3-test-vectors.json`
  - `docs/fixtures/archive-v3/changeset-v1-test-vectors.json`
  - `docs/fixtures/archive-v3/subset-manifest-v1-test-vectors.json`

> Formal version digests (`file_objects.sha256`, `manifests`, `merkle_root`, `ReleaseCommitment`) use **SHA-256 exclusively**. `BLAKE3` is exposed only through `benchmark_hash_files_single` / `benchmark_hash_files` for independent E3 performance experiments (`hash_benchmark_runs` / `hash_benchmark_results`).

## Exported API

### 1. Stable C ABI (`src/ffi.rs` — target for .NET 10 P/Invoke & Python `ctypes`/`cffi`)

- Fixed-width 32-byte digests write directly into caller-allocated buffers (e.g., C# `stackalloc byte[32]`):
  - `mvm_sha256_canonical_jcs(json_ptr, json_len, out_digest_32) -> i32`
  - `mvm_merkle_leaf_hash_v1(entry_json_ptr, entry_json_len, out_digest_32) -> i32`
  - `mvm_hash_file_sha256(path_ptr, path_len, out_digest_32, out_size_bytes, out_io_ns, out_hash_ns) -> i32`
- Variable-length UTF-8 outputs allocated by Rust and released via `mvm_free_buffer` (paired with C# `SafeHandle`):
  - `mvm_canonical_jcs(json_ptr, json_len, out_ptr, out_len) -> i32`
  - `mvm_free_buffer(ptr, len)`
- Streaming Merkle v1 builder handle (eliminates 100K-entry multi-megabyte JSON marshalling across FFI and supports L0 pre-hashed leaves):
  - `mvm_merkle_builder_new(capacity) -> *mut MvmMerkleBuilderHandle`
  - `mvm_merkle_builder_push_entry_json(handle, entry_json_ptr, entry_json_len, out_leaf_digest_32) -> i32`
  - `mvm_merkle_builder_push_leaf_hash(handle, object_id_ptr, object_id_len, leaf_digest_32) -> i32`
  - `mvm_merkle_builder_finalize(handle, out_root_32, out_leaf_count, out_tree_height) -> i32`
  - `mvm_merkle_builder_free(handle)`

### 2. Pure Rust & Optional Legacy PyO3 (`mvm_hash_engine`)

- `hash_files_sha256(paths, workers=None)` — uses cached Rayon thread pools and thread-local reusable 64 KiB streaming buffers (`STREAM_BUFFER_SIZE`), eliminating per-file heap allocations and per-call thread-pool recreation across 100K-file batches.
- `benchmark_hash_files_single(paths, algorithm, workers=None)` — **required entry point for E3 cold-read & warm-read benchmarks** so each `(implementation, algorithm, cache_state)` pass executes in isolation without cross-algorithm OS page-cache bleed.
- `benchmark_hash_files(paths, algorithms, workers=None)` — convenience multi-algorithm wrapper (warm-cache / functional smoke checks only; do not use for cold-read E3 runs).
- `MerkleV1Builder` / `canonical_jcs` / `sha256_canonical_jcs` / `merkle_leaf_hash_v1` / `merkle_root_v1` / `merkle_tree_summary_v1`.

## Feature Layout

- `default = []`: Pure-Rust + stable C ABI library (`rlib` + `cdylib`) with zero CPython link dependency.
- `python = ["dep:pyo3"]` / `extension-module = ["python", "pyo3/extension-module"]`: Optional legacy PyO3 Python extension feature preserved for Stage 0 compatibility; target architecture (D-086 / D-087) uses the stable C ABI via .NET 10 P/Invoke and Python `ctypes`/`cffi`.

## Running Rust & C ABI Tests

```powershell
$env:CARGO_TARGET_DIR = Join-Path $env:TEMP 'mvm-hash-engine-target'
cargo test --offline --manifest-path crates/hash-engine/Cargo.toml -- --nocapture
```

缓存服务对交付流使用 `mvm_sha256_stream_new`、`mvm_sha256_stream_update`、`mvm_sha256_stream_finish` 和 `mvm_sha256_stream_free`。句柄只由一个取件操作持有，finish 写入 32 字节摘要并重置内部状态，free 仅调用一次。[托管端](../../src/MedProvenance.HashInterop/StreamingDigest.cs)在定稿后拒绝继续追加。

## Stage 2 双端接入

C# [引擎选择](../../src/MedProvenance.HashInterop/HashEngines.cs)与 [Python 绑定](../../packages/sdk-python/src/medprovenance_sdk/native.py)读取相同设置。默认 `MVM_HASH_ENGINE=managed`。选择 `native` 时需要通过 `MVM_HASH_LIBRARY` 提供本机受信动态库的绝对路径。`auto` 只在未配置或找不到库时回退，已加载库的 ABI 不匹配、输入错误、校验失败和取消都会传给调用方。C# 进程固定绑定首次加载的路径，切换动态库须重启。不要将下载链接、数据目录中的文件名或请求参数用作库路径。

- `mvm_hash_file_sha256_cancelable` 在原有六个参数后增加可空 C 调用约定回调 `uint8_t (*cancelled)(void)`，在调用线程打开文件前和每次 64 KiB 读取前执行。返回非零会终止本次检查并返回状态 8，输出缓冲区保持不变。回调不得抛异常，不会被保存到函数返回之后。
- `mvm_sha256_bytes(ptr, len, out_digest_32)` 对同一段已读取字节计算 SHA-256，供 SDK 在交付前核验。输入为空时长度为零，摘要仍须写入 32 字节的目标缓冲区。
- `mvm_merkle_builder_finalize` 只计算结果，释放由 `mvm_merkle_builder_free` 负责。两端包装均限制定稿一次，C# 使用 SafeHandle，Python 使用上下文管理器和异常退出清理。树构建器拒绝重复对象。
- 在 Merkle v2 验证时还检查病例标识、叶位置、节点方向、树高和奇数末项。调用方应从独立可信材料取得期望根。测试读取已有 archive-v1、archive-v3、archive-v4 与 l0-v1 向量。

Build the native dynamic library (`mvm_hash_engine.dll` / `libmvm_hash_engine.so`) for .NET P/Invoke & Python `ctypes`:

```powershell
$env:CARGO_TARGET_DIR = Join-Path $env:TEMP 'mvm-hash-engine-target'
cargo build --release --offline --manifest-path crates/hash-engine/Cargo.toml
```
