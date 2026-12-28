//! High-performance streaming file hashing (SHA-256 / BLAKE3), restricted
//! RFC 8785 JCS canonicalization, Merkle v1 streaming computation, and stable
//! C ABI engine (D-086 / D-087).
//!
//! Pure-Rust and C ABI (`cdylib`) APIs are always available (`cargo test`
//! requires no CPython link libraries). Optional PyO3 bindings remain available
//! under the `extension-module` feature for legacy/reference workflows.

pub mod error;
pub mod ffi;
pub mod hashing;
pub mod protocol;

#[cfg(feature = "python")]
mod python;

pub use error::HashEngineError;
pub use hashing::{
    benchmark_hash_files, benchmark_hash_files_single, hash_file_sha256_raw, hash_files_sha256,
    HashAlgorithm, HashBenchmarkResult, HashResult, RawFileSha256Outcome, STREAM_BUFFER_SIZE,
};
pub use protocol::{
    canonical_jcs, merkle_leaf_hash_v1, merkle_leaf_hash_v1_bytes, merkle_root_v1, merkle_root_v2,
    merkle_shard_leaf_hash_v2_bytes, merkle_tree_summary_v1, merkle_tree_summary_v2,
    sha256_canonical_jcs, sha256_canonical_jcs_bytes, verify_merkle_v2_inclusion_proof,
    verify_merkle_v2_inclusion_proof_bytes, MerkleSummary, MerkleV1Builder, MerkleV2Summary,
    CASE_SHARD_DOMAIN, EMPTY_DOMAIN, EMPTY_MERKLE_LABEL, EMPTY_MERKLE_V2_LABEL, LEAF_DOMAIN,
    MAX_SAFE_INTEGER, MERKLE_SCHEMA_VERSION, MERKLE_V2_SCHEMA_VERSION, NODE_DOMAIN,
};
