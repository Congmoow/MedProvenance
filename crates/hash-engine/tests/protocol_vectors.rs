use mvm_hash_engine::{
    benchmark_hash_files, benchmark_hash_files_single, canonical_jcs, ffi, hash_files_sha256,
    merkle_leaf_hash_v1, merkle_root_v1, merkle_root_v2, merkle_tree_summary_v1,
    merkle_tree_summary_v2, sha256_canonical_jcs, verify_merkle_v2_inclusion_proof,
    HashEngineError, MerkleV1Builder, STREAM_BUFFER_SIZE,
};
use serde_json::Value;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

fn fixtures_dir() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("docs")
        .join("fixtures")
}

#[test]
fn benchmark_c_abi_preserves_order_and_keeps_algorithms_separate() {
    let dir = TempDirGuard::new("single-benchmark");
    let first = dir.path().join("first");
    let second = dir.path().join("second");
    fs::write(&first, b"abc").unwrap();
    fs::write(&second, b"").unwrap();
    let names = format!("{}\0{}", first.display(), second.display());
    let mut rows = std::mem::MaybeUninit::<[ffi::MvmFileMeasurement; 2]>::uninit();
    let measure = |tag: u8, workers: usize, dst: *mut ffi::MvmFileMeasurement| unsafe {
        ffi::mvm_benchmark_hash_files_single(names.as_ptr(), names.len(), 2, tag, workers, dst)
    };
    assert_eq!(
        measure(2, 1, rows.as_mut_ptr().cast()),
        ffi::MVM_STATUS_INVALID_MERKLE_INPUT
    );
    assert_eq!(
        measure(0, 0, rows.as_mut_ptr().cast()),
        ffi::MVM_STATUS_INVALID_MERKLE_INPUT
    );
    for tag in [0, 1] {
        assert_eq!(
            measure(tag, 2, rows.as_mut_ptr().cast()),
            ffi::MVM_STATUS_OK
        );
        let result = unsafe { rows.assume_init_ref() };
        assert_eq!((result[0].size, result[1].size), (3, 0));
        let expected = if tag == 0 {
            use sha2::Digest;
            <[u8; 32]>::from(sha2::Sha256::digest(b"abc"))
        } else {
            *blake3::hash(b"abc").as_bytes()
        };
        assert_eq!(result[0].digest, expected);
    }
}

#[test]
fn ffi_cancellation_does_not_return_a_partial_digest() {
    use std::sync::atomic::{AtomicUsize, Ordering};
    static CALLS: AtomicUsize = AtomicUsize::new(0);
    extern "C" fn cancel() -> u8 {
        u8::from(CALLS.fetch_add(1, Ordering::SeqCst) >= 2)
    }
    let dir = TempDirGuard::new("cancel");
    let file = dir.path().join("合成.bin");
    fs::write(&file, vec![5_u8; 200_000]).unwrap();
    let path = file.to_str().unwrap();
    let mut digest = [0x7b_u8; 32];
    let mut size = 123_u64;
    let status = unsafe {
        ffi::mvm_hash_file_sha256_cancelable(
            path.as_ptr(),
            path.len(),
            digest.as_mut_ptr(),
            &mut size,
            std::ptr::null_mut(),
            std::ptr::null_mut(),
            Some(cancel),
        )
    };
    assert_eq!(status, ffi::MVM_STATUS_CANCELLED);
    assert_eq!(size, 123);
    assert_eq!(digest, [0x7b_u8; 32]);
    assert_eq!(CALLS.load(Ordering::SeqCst), 3);
}

fn read_json_fixture(rel: &str) -> Value {
    let path = fixtures_dir().join(rel);
    let text = fs::read_to_string(&path)
        .unwrap_or_else(|e| panic!("failed to read fixture {}: {e}", path.display()));
    serde_json::from_str(&text)
        .unwrap_or_else(|e| panic!("failed to parse fixture {}: {e}", path.display()))
}

struct TempDirGuard(PathBuf);

impl TempDirGuard {
    fn new(prefix: &str) -> Self {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!(
            "mvm_hash_engine_{prefix}_{}_{nanos}",
            std::process::id()
        ));
        fs::create_dir_all(&dir).expect("create temp test dir");
        Self(dir)
    }

    fn path(&self) -> &Path {
        &self.0
    }
}

impl Drop for TempDirGuard {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
fn merkle_v1_frozen_vectors_match() {
    let fixture = read_json_fixture("archive-v1/merkle-v1-test-vectors.json");
    let vectors = fixture["vectors"].as_array().expect("vectors array");
    assert_eq!(vectors.len(), 5, "expected 5 frozen Merkle v1 vectors");

    for vec in vectors {
        let id = vec["id"].as_str().unwrap();
        let entries_json = serde_json::to_string(&vec["entries"]).unwrap();
        let expected_root = vec["expected_root"].as_str().unwrap();

        let summary = merkle_tree_summary_v1(&entries_json)
            .unwrap_or_else(|e| panic!("vector '{id}' failed: {e}"));
        assert_eq!(summary.merkle_schema_version, "1.0");
        assert_eq!(summary.root, expected_root, "root mismatch for '{id}'");
        assert_eq!(
            merkle_root_v1(&entries_json).unwrap(),
            expected_root,
            "merkle_root_v1 mismatch for '{id}'"
        );

        if let Some(expected_leaves) = vec.get("expected_leaf_hashes").and_then(|v| v.as_array()) {
            let expected_vec: Vec<&str> = expected_leaves
                .iter()
                .map(|x| x.as_str().unwrap())
                .collect();
            let actual_vec: Vec<&str> = summary.leaf_hashes.iter().map(|s| s.as_str()).collect();
            assert_eq!(actual_vec, expected_vec, "leaf hashes mismatch for '{id}'");

            for (entry, expected_leaf) in vec["entries"]
                .as_array()
                .unwrap()
                .iter()
                .zip(expected_vec.iter())
            {
                let leaf_json = serde_json::to_string(entry).unwrap();
                assert_eq!(
                    merkle_leaf_hash_v1(&leaf_json).unwrap(),
                    *expected_leaf,
                    "single leaf hash mismatch in '{id}'"
                );
            }
        }
    }
}

#[test]
fn merkle_v1_order_independence_and_duplicate_rejection() {
    let fixture = read_json_fixture("archive-v1/merkle-v1-test-vectors.json");
    let three = fixture["vectors"]
        .as_array()
        .unwrap()
        .iter()
        .find(|v| v["id"] == "three-leaves-duplicate-last")
        .unwrap();
    let expected_root = three["expected_root"].as_str().unwrap();
    let entries = three["entries"].as_array().unwrap();

    // Reverse order must produce identical root.
    let reversed: Vec<Value> = entries.iter().rev().cloned().collect();
    let reversed_json = serde_json::to_string(&reversed).unwrap();
    assert_eq!(merkle_root_v1(&reversed_json).unwrap(), expected_root);

    // Duplicate object_id must be rejected.
    let dup = vec![entries[0].clone(), entries[0].clone()];
    let dup_json = serde_json::to_string(&dup).unwrap();
    let err = merkle_root_v1(&dup_json).unwrap_err();
    assert!(
        matches!(err, HashEngineError::DuplicateObjectId(ref id) if id == "OBJ001"),
        "expected DuplicateObjectId(OBJ001), got {err:?}"
    );
}

#[test]
fn manifest_v3_and_commitment_v3_frozen_vectors_match() {
    let manifest_fixture = read_json_fixture("archive-v3/manifest-v3-test-vectors.json");
    let vectors = manifest_fixture["vectors"].as_array().unwrap();
    assert_eq!(vectors.len(), 3, "expected root/child/restore vectors");

    for vec in vectors {
        let id = vec["id"].as_str().unwrap();
        let manifest_json = serde_json::to_string(&vec["manifest_object"]).unwrap();
        let files_json = serde_json::to_string(&vec["manifest_object"]["files"]).unwrap();

        assert_eq!(
            sha256_canonical_jcs(&manifest_json).unwrap(),
            vec["expected_manifest_digest"].as_str().unwrap(),
            "manifest digest mismatch for '{id}'"
        );
        assert_eq!(
            merkle_root_v1(&files_json).unwrap(),
            vec["expected_merkle_root"].as_str().unwrap(),
            "manifest merkle root mismatch for '{id}'"
        );

        let snapshots = vec["metadata_snapshots"].as_object().unwrap();
        for file_entry in vec["manifest_object"]["files"].as_array().unwrap() {
            let oid = file_entry["object_id"].as_str().unwrap();
            let snap_json = serde_json::to_string(&snapshots[oid]).unwrap();
            assert_eq!(
                sha256_canonical_jcs(&snap_json).unwrap(),
                file_entry["metadata_digest"].as_str().unwrap(),
                "metadata_digest mismatch for '{id}/{oid}'"
            );
            let sem_json = serde_json::to_string(&snapshots[oid]["semantic"]).unwrap();
            assert_eq!(
                sha256_canonical_jcs(&sem_json).unwrap(),
                file_entry["semantic_metadata_digest"].as_str().unwrap(),
                "semantic_metadata_digest mismatch for '{id}/{oid}'"
            );
        }
    }

    let commitment_fixture = read_json_fixture("archive-v3/commitment-v3-test-vectors.json");
    for vec in commitment_fixture["vectors"].as_array().unwrap() {
        let id = vec["id"].as_str().unwrap();
        let obj_json = serde_json::to_string(&vec["commitment_object"]).unwrap();
        assert_eq!(
            sha256_canonical_jcs(&obj_json).unwrap(),
            vec["expected_commitment_digest"].as_str().unwrap(),
            "commitment digest mismatch for '{id}'"
        );
    }

    let changeset_fixture = read_json_fixture("archive-v3/changeset-v1-test-vectors.json");
    for vec in changeset_fixture["vectors"].as_array().unwrap() {
        let id = vec["id"].as_str().unwrap();
        let cs_json = serde_json::to_string(&vec["changeset_object"]).unwrap();
        assert_eq!(
            sha256_canonical_jcs(&cs_json).unwrap(),
            vec["expected_changeset_digest"].as_str().unwrap(),
            "changeset digest mismatch for '{id}'"
        );
    }

    let subset_fixture = read_json_fixture("archive-v3/subset-manifest-v1-test-vectors.json");
    for vec in subset_fixture["vectors"].as_array().unwrap() {
        let id = vec["id"].as_str().unwrap();
        let subset_json = serde_json::to_string(&vec["subset_manifest_object"]).unwrap();
        assert_eq!(
            sha256_canonical_jcs(&subset_json).unwrap(),
            vec["expected_subset_manifest_digest"].as_str().unwrap(),
            "subset manifest digest mismatch for '{id}'"
        );
    }
}

#[test]
fn merkle_v1_parallel_leaf_threshold_is_deterministic() {
    // 300 leaves triggers the Rayon parallel leaf hashing branch (>= 256).
    let mut entries = Vec::with_capacity(300);
    for i in 0..300u64 {
        entries.push(serde_json::json!({
            "object_id": format!("018f2b1c-0000-7000-8000-{i:012x}"),
            "case_id": "CASE-PAR",
            "role": "image",
            "format": "OTHER",
            "relative_path": format!("cases/CASE-PAR/slice-{i:04}.bin"),
            "size_bytes": 4096 + i,
            "sha256": format!("{i:064x}"),
            "metadata_digest": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "semantic_metadata_digest": Value::Null
        }));
    }
    let forward_json = serde_json::to_string(&entries).unwrap();
    entries.reverse();
    let reverse_json = serde_json::to_string(&entries).unwrap();

    let summary_fwd = merkle_tree_summary_v1(&forward_json).unwrap();
    let summary_rev = merkle_tree_summary_v1(&reverse_json).unwrap();
    assert_eq!(summary_fwd.leaf_count, 300);
    assert_eq!(summary_fwd.tree_height, 10); // ceil(log2(300)) + 1 = 9 + 1 = 10
    assert_eq!(summary_fwd.root, summary_rev.root);
    assert_eq!(summary_fwd.leaf_hashes, summary_rev.leaf_hashes);
}

#[test]
fn canonical_jcs_utf16_sort_and_strict_rejections() {
    // U+10000 (UTF-16: D800 DC00) MUST sort before U+E000 (UTF-16: E000), unlike UTF-8 order.
    let input =
        "{\"\u{e000}\":0,\"\u{10000}\":1,\"中\":[null,true,false,\"\\n\\t\\\"\\\\\"],\"z\":9007199254740991,\"a\":-9007199254740991}";
    let expected =
        "{\"a\":-9007199254740991,\"z\":9007199254740991,\"中\":[null,true,false,\"\\n\\t\\\"\\\\\"],\"\u{10000}\":1,\"\u{e000}\":0}";
    assert_eq!(canonical_jcs(input).unwrap(), expected);

    // Every invalid restricted-JCS input from run_cross_language.py must be rejected.
    let rejected_inputs = [
        "1.5",
        "1.0",
        "1e0",
        "NaN",
        "Infinity",
        "9007199254740992",
        "-9007199254740992",
        "\"\\ud800\"",
        "\"\\udfff\"",
        "{\"x\":1,\"x\":2}",
        "{\"x\":{\"a\":0,\"a\":1}}",
        "[1,]",
        "{\"x\":0} garbage",
    ];
    for raw in rejected_inputs {
        assert!(
            canonical_jcs(raw).is_err(),
            "expected restricted JCS rejection for: {raw}"
        );
    }
}

#[test]
fn merkle_v1_rejects_malformed_entries() {
    // Missing field
    let missing_field = r#"[{"object_id":"OBJ001","case_id":"CASE001"}]"#;
    assert!(merkle_root_v1(missing_field).is_err());

    // Uppercase hex sha256
    let uppercase_digest = r#"[{
        "object_id":"OBJ001",
        "case_id":"CASE001",
        "role":"image",
        "format":"DICOM",
        "relative_path":"a.dcm",
        "size_bytes":10,
        "sha256":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "metadata_digest":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "semantic_metadata_digest":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    }]"#;
    assert!(merkle_root_v1(uppercase_digest).is_err());

    // Float size_bytes
    let float_size = r#"[{
        "object_id":"OBJ001",
        "case_id":"CASE001",
        "role":"image",
        "format":"OTHER",
        "relative_path":"a.bin",
        "size_bytes":10.0,
        "sha256":"1111111111111111111111111111111111111111111111111111111111111111",
        "metadata_digest":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "semantic_metadata_digest":null
    }]"#;
    assert!(merkle_root_v1(float_size).is_err());

    // Negative size_bytes
    let negative_size = r#"[{
        "object_id":"OBJ001",
        "case_id":"CASE001",
        "role":"image",
        "format":"OTHER",
        "relative_path":"a.bin",
        "size_bytes":-1,
        "sha256":"1111111111111111111111111111111111111111111111111111111111111111",
        "metadata_digest":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "semantic_metadata_digest":null
    }]"#;
    assert!(merkle_root_v1(negative_size).is_err());
}

#[test]
fn streaming_file_hashing_sha256_blake3_errors_and_parallel_determinism() {
    let dir = TempDirGuard::new("streaming");

    // 1. Empty file
    let empty_path = dir.path().join("empty.bin");
    fs::write(&empty_path, b"").unwrap();

    // 2. Small ASCII file ("abc")
    let small_path = dir.path().join("small.txt");
    fs::write(&small_path, b"abc").unwrap();

    // 3. Multi-chunk file (> 3 * STREAM_BUFFER_SIZE) to exercise streaming loop thoroughly.
    let multi_chunk_len = STREAM_BUFFER_SIZE * 3 + 137;
    let multi_chunk_bytes: Vec<u8> = (0..multi_chunk_len).map(|i| (i % 251) as u8).collect();
    let large_path = dir.path().join("multi_chunk.dcm");
    fs::write(&large_path, &multi_chunk_bytes).unwrap();

    // 4. Non-existent file (must report error cleanly without failing the batch)
    let missing_path = dir.path().join("does_not_exist.dcm");

    let paths: Vec<String> = vec![
        empty_path.to_string_lossy().into_owned(),
        small_path.to_string_lossy().into_owned(),
        large_path.to_string_lossy().into_owned(),
        missing_path.to_string_lossy().into_owned(),
    ];

    // Expected standard test vectors for empty and "abc"
    let empty_sha256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";
    let abc_sha256 = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";
    let empty_blake3 = "af1349b9f5f9a1a6a0404dea36dcc9499bcb25c9adc112b7cc9a93cae41f3262";
    let abc_blake3 = "6437b3ac38465133ffb63b75273a8db548c558465d79db03fd359c6cd5bd9d85";
    let large_blake3 = blake3::hash(&multi_chunk_bytes).to_hex().to_string();

    // Run with workers=1 and workers=4 and assert deterministic digests & ordering.
    let res_1 = hash_files_sha256(&paths, Some(1)).unwrap();
    let res_4 = hash_files_sha256(&paths, Some(4)).unwrap();

    assert_eq!(res_1.len(), 4);
    assert_eq!(res_4.len(), 4);

    assert_eq!(res_1[0].size_bytes, 0);
    assert_eq!(res_1[0].sha256.as_deref(), Some(empty_sha256));
    assert!(res_1[0].error.is_none());

    assert_eq!(res_1[1].size_bytes, 3);
    assert_eq!(res_1[1].sha256.as_deref(), Some(abc_sha256));
    assert!(res_1[1].error.is_none());

    assert_eq!(res_1[2].size_bytes, multi_chunk_len as u64);
    assert!(res_1[2].sha256.is_some());
    assert!(res_1[2].error.is_none());
    assert!(res_1[2].io_time_ms >= 0.0);
    assert!(res_1[2].hash_time_ms >= 0.0);

    assert_eq!(res_1[3].size_bytes, 0);
    assert!(res_1[3].sha256.is_none());
    assert!(res_1[3].error.is_some());

    for (a, b) in res_1.iter().zip(res_4.iter()) {
        assert_eq!(a.path, b.path);
        assert_eq!(a.size_bytes, b.size_bytes);
        assert_eq!(a.sha256, b.sha256);
        assert_eq!(a.error.is_some(), b.error.is_some());
    }

    // Isolated single-algorithm benchmark (required for cold-read E3 runs)
    let bench_sha_only = benchmark_hash_files_single(&paths, "SHA-256", Some(2)).unwrap();
    let bench_b3_only = benchmark_hash_files_single(&paths, "BLAKE3", Some(2)).unwrap();
    assert_eq!(bench_sha_only.len(), 4);
    assert_eq!(bench_b3_only.len(), 4);
    assert_eq!(bench_sha_only[0].digest.as_deref(), Some(empty_sha256));
    assert_eq!(bench_sha_only[1].digest.as_deref(), Some(abc_sha256));
    assert_eq!(bench_b3_only[0].digest.as_deref(), Some(empty_blake3));
    assert_eq!(
        bench_b3_only[2].digest.as_deref(),
        Some(large_blake3.as_str())
    );

    // Benchmark both SHA-256 and BLAKE3 (convenience wrapper)
    let bench = benchmark_hash_files(&paths, &["SHA-256", "BLAKE3"], Some(2)).unwrap();
    assert_eq!(bench.len(), 8);

    // First 4 entries: SHA-256
    assert_eq!(bench[0].algorithm, "SHA-256");
    assert_eq!(bench[0].digest.as_deref(), Some(empty_sha256));
    assert_eq!(bench[1].digest.as_deref(), Some(abc_sha256));
    assert_eq!(bench[2].digest, res_1[2].sha256);
    assert!(bench[3].error.is_some());

    // Next 4 entries: BLAKE3
    assert_eq!(bench[4].algorithm, "BLAKE3");
    assert_eq!(bench[4].digest.as_deref(), Some(empty_blake3));
    assert_eq!(bench[5].digest.as_deref(), Some(abc_blake3));
    assert_eq!(bench[6].digest.as_deref(), Some(large_blake3.as_str()));
    assert_eq!(bench[6].size_bytes, multi_chunk_len as u64);
    assert!(bench[6].total_time_ms >= 0.0);
    assert!(bench[7].error.is_some());

    // Invalid workers & unsupported algorithm rejections
    assert!(matches!(
        hash_files_sha256(&paths, Some(0)),
        Err(HashEngineError::InvalidWorkers(0))
    ));
    assert!(matches!(
        benchmark_hash_files(&paths, &["MD5"], Some(1)),
        Err(HashEngineError::UnsupportedAlgorithm(_))
    ));
    assert!(matches!(
        benchmark_hash_files_single(&paths, "MD5", Some(1)),
        Err(HashEngineError::UnsupportedAlgorithm(_))
    ));
}

fn to_hex(bytes: &[u8; 32]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

#[test]
fn streaming_merkle_builder_matches_frozen_vectors_and_l0_prehashed_leaves() {
    let fixture = read_json_fixture("archive-v1/merkle-v1-test-vectors.json");
    for vec in fixture["vectors"].as_array().unwrap() {
        let id = vec["id"].as_str().unwrap();
        let expected_root = vec["expected_root"].as_str().unwrap();
        let entries = vec["entries"].as_array().unwrap();

        // 1. Streaming entry-by-entry push (in reverse order to confirm UTF-8 sort)
        let mut builder = MerkleV1Builder::with_capacity(entries.len());
        let mut prehashed = MerkleV1Builder::with_capacity(entries.len());
        for entry in entries.iter().rev() {
            let entry_json = serde_json::to_string(entry).unwrap();
            let oid = entry["object_id"].as_str().unwrap().to_owned();
            let leaf_bytes = builder.push_entry_json(&entry_json).unwrap();
            prehashed.push_prehashed_leaf(oid, leaf_bytes).unwrap();
        }
        assert_eq!(builder.len(), entries.len());

        let summary = builder.finalize().unwrap();
        let prehashed_summary = prehashed.finalize().unwrap();
        assert_eq!(
            summary.root, expected_root,
            "streaming builder root mismatch for '{id}'"
        );
        assert_eq!(
            prehashed_summary, summary,
            "prehashed L0 builder mismatch for '{id}'"
        );
    }

    // Duplicate object_id rejected on finalize
    let mut dup_builder = MerkleV1Builder::new();
    dup_builder
        .push_prehashed_leaf("OBJ001".to_owned(), [0x11; 32])
        .unwrap();
    dup_builder
        .push_prehashed_leaf("OBJ001".to_owned(), [0x22; 32])
        .unwrap();
    assert!(matches!(
        dup_builder.finalize(),
        Err(HashEngineError::DuplicateObjectId(ref id)) if id == "OBJ001"
    ));
}

#[test]
fn c_abi_matches_frozen_vectors_and_enforces_boundary_safety() {
    // 1. mvm_canonical_jcs + mvm_free_buffer + mvm_sha256_canonical_jcs on archive-v3 manifest vector
    let manifest_fixture = read_json_fixture("archive-v3/manifest-v3-test-vectors.json");
    let vec0 = &manifest_fixture["vectors"][0];
    let manifest_json = serde_json::to_string(&vec0["manifest_object"]).unwrap();
    let expected_manifest_digest = vec0["expected_manifest_digest"].as_str().unwrap();
    let expected_merkle_root = vec0["expected_merkle_root"].as_str().unwrap();

    unsafe {
        let mut out_ptr: *mut u8 = std::ptr::null_mut();
        let mut out_len: usize = 0;
        let status = ffi::mvm_canonical_jcs(
            manifest_json.as_ptr(),
            manifest_json.len(),
            &mut out_ptr,
            &mut out_len,
        );
        assert_eq!(status, ffi::MVM_STATUS_OK);
        assert!(!out_ptr.is_null());
        assert!(out_len > 0);
        let canonical_slice = std::slice::from_raw_parts(out_ptr, out_len);
        let canonical_str = std::str::from_utf8(canonical_slice).unwrap();
        assert_eq!(canonical_str, canonical_jcs(&manifest_json).unwrap());
        ffi::mvm_free_buffer(out_ptr, out_len);
        // Null/zero free must be a safe no-op
        ffi::mvm_free_buffer(std::ptr::null_mut(), 0);

        let mut digest = [0u8; 32];
        let digest_status = ffi::mvm_sha256_canonical_jcs(
            manifest_json.as_ptr(),
            manifest_json.len(),
            digest.as_mut_ptr(),
        );
        assert_eq!(digest_status, ffi::MVM_STATUS_OK);
        assert_eq!(to_hex(&digest), expected_manifest_digest);

        // 2. Streaming Merkle v1 builder over C ABI
        let files = vec0["manifest_object"]["files"].as_array().unwrap();
        let handle = ffi::mvm_merkle_builder_new(files.len());
        assert!(!handle.is_null());
        for entry in files.iter().rev() {
            let entry_json = serde_json::to_string(entry).unwrap();
            let mut leaf_out = [0u8; 32];
            let push_rc = ffi::mvm_merkle_builder_push_entry_json(
                handle,
                entry_json.as_ptr(),
                entry_json.len(),
                leaf_out.as_mut_ptr(),
            );
            assert_eq!(push_rc, ffi::MVM_STATUS_OK);
            assert_eq!(to_hex(&leaf_out), merkle_leaf_hash_v1(&entry_json).unwrap());
        }
        let mut root_out = [0u8; 32];
        let mut leaf_count = 0usize;
        let mut tree_height = 0usize;
        let fin_rc = ffi::mvm_merkle_builder_finalize(
            handle,
            root_out.as_mut_ptr(),
            &mut leaf_count,
            &mut tree_height,
        );
        assert_eq!(fin_rc, ffi::MVM_STATUS_OK);
        assert_eq!(leaf_count, files.len());
        assert!(tree_height >= 1);
        assert_eq!(to_hex(&root_out), expected_merkle_root);
        ffi::mvm_merkle_builder_free(handle);
        ffi::mvm_merkle_builder_free(std::ptr::null_mut());

        // 3. Single-file streaming SHA-256 C ABI
        let dir = TempDirGuard::new("ffi_file");
        let file_path = dir.path().join("abc.txt");
        fs::write(&file_path, b"abc").unwrap();
        let path_str = file_path.to_string_lossy();
        let mut file_digest = [0u8; 32];
        let mut size_bytes = 0u64;
        let mut io_ns = 0u64;
        let mut hash_ns = 0u64;
        let f_rc = ffi::mvm_hash_file_sha256(
            path_str.as_ptr(),
            path_str.len(),
            file_digest.as_mut_ptr(),
            &mut size_bytes,
            &mut io_ns,
            &mut hash_ns,
        );
        assert_eq!(f_rc, ffi::MVM_STATUS_OK);
        assert_eq!(size_bytes, 3);
        assert_eq!(
            to_hex(&file_digest),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );

        // 4. Error & null-pointer boundary checks
        assert_eq!(
            ffi::mvm_sha256_canonical_jcs(std::ptr::null(), 5, digest.as_mut_ptr()),
            ffi::MVM_STATUS_NULL_POINTER
        );
        let invalid_utf8: [u8; 2] = [0xff, 0xfe];
        assert_eq!(
            ffi::mvm_sha256_canonical_jcs(
                invalid_utf8.as_ptr(),
                invalid_utf8.len(),
                digest.as_mut_ptr()
            ),
            ffi::MVM_STATUS_INVALID_UTF8
        );
        let float_json = b"1.5";
        assert_eq!(
            ffi::mvm_sha256_canonical_jcs(
                float_json.as_ptr(),
                float_json.len(),
                digest.as_mut_ptr()
            ),
            ffi::MVM_STATUS_INVALID_JSON
        );
        let dup_handle = ffi::mvm_merkle_builder_new(2);
        let oid = b"OBJ001";
        let leaf = [0x42u8; 32];
        assert_eq!(
            ffi::mvm_merkle_builder_push_leaf_hash(
                dup_handle,
                oid.as_ptr(),
                oid.len(),
                leaf.as_ptr()
            ),
            ffi::MVM_STATUS_OK
        );
        assert_eq!(
            ffi::mvm_merkle_builder_push_leaf_hash(
                dup_handle,
                oid.as_ptr(),
                oid.len(),
                leaf.as_ptr()
            ),
            ffi::MVM_STATUS_OK
        );
        assert_eq!(
            ffi::mvm_merkle_builder_finalize(
                dup_handle,
                root_out.as_mut_ptr(),
                std::ptr::null_mut(),
                std::ptr::null_mut()
            ),
            ffi::MVM_STATUS_DUPLICATE_OBJECT_ID
        );
        ffi::mvm_merkle_builder_free(dup_handle);
    }
}

#[test]
fn streaming_file_hashing_handles_deep_paths() {
    let dir = TempDirGuard::new("deeppath");
    // Mirror real DICOM UID paths observed in lung-pet-ct-dx-subset (~198+ rel chars)
    let nested = dir
        .path()
        .join("Lung_Dx-A0243")
        .join("CT_1.3.6.1.4.1.14519.5.2.1.6655.2359.124500451454145634324270530340")
        .join("nested_series_segment_padding_0123456789_abcdefghijklmnopqrstuvwxyz")
        .join("extra_segment_to_exceed_legacy_260_char_windows_max_path_boundary_012345");
    #[cfg(windows)]
    let create_root = {
        let s = nested.to_string_lossy().replace('/', r"\");
        PathBuf::from(format!(r"\\?\{s}"))
    };
    #[cfg(not(windows))]
    let create_root = nested.clone();

    fs::create_dir_all(&create_root).expect("create deep directory");
    let file_for_write = create_root.join("0210b080-17d5-413f-944a-d405aaf81c47.dcm");
    fs::write(&file_for_write, b"abc").expect("write deep file");

    let unprefixed_path = nested
        .join("0210b080-17d5-413f-944a-d405aaf81c47.dcm")
        .to_string_lossy()
        .into_owned();
    assert!(
        unprefixed_path.len() > 260,
        "expected >260 char path, got {}",
        unprefixed_path.len()
    );

    let res = hash_files_sha256(&[unprefixed_path], Some(1)).unwrap();
    assert_eq!(res.len(), 1);
    assert!(
        res[0].error.is_none(),
        "deep path error: {:?}",
        res[0].error
    );
    assert_eq!(
        res[0].sha256.as_deref(),
        Some("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
    );
}

#[test]
fn streaming_file_hashing_handles_deep_paths_with_relative_segments() {
    let dir = TempDirGuard::new("deeppath_rel");
    let nested = dir
        .path()
        .join("ProstateX-0002")
        .join("MR_1.3.6.1.4.1.14519.5.2.1.7311.5101.143335094404952999156276867436")
        .join("nested_series_segment_padding_0123456789_abcdefghijklmnopqrstuvwxyz")
        .join("extra_segment_to_exceed_legacy_260_char_windows_max_path_boundary_012345");
    #[cfg(windows)]
    let create_root = {
        let s = nested.to_string_lossy().replace('/', r"\");
        PathBuf::from(format!(r"\\?\{s}"))
    };
    #[cfg(not(windows))]
    let create_root = nested.clone();

    fs::create_dir_all(&create_root).expect("create deep directory");
    let file_for_write = create_root.join("0210b080-17d5-413f-944a-d405aaf81c47.dcm");
    fs::write(&file_for_write, b"abc").expect("write deep file");

    // Linux 解析 .. 前必须先进入 dummy_rel，Windows 保留原来的长路径规范化用例。
    #[cfg(not(windows))]
    fs::create_dir(create_root.join("dummy_rel")).expect("创建相对路径的中间目录");
    let raw_with_rel = format!(
        "{}/./dummy_rel/../0210b080-17d5-413f-944a-d405aaf81c47.dcm",
        nested.to_string_lossy().replace('\\', "/")
    );
    assert!(
        raw_with_rel.len() > 260,
        "expected >260 char path, got {}",
        raw_with_rel.len()
    );

    let res = hash_files_sha256(std::slice::from_ref(&raw_with_rel), Some(1)).unwrap();
    assert_eq!(res.len(), 1);
    assert!(
        res[0].error.is_none(),
        "deep rel path error: {:?}",
        res[0].error
    );
    assert_eq!(
        res[0].sha256.as_deref(),
        Some("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
    );

    // Also verify the C ABI entry point handles the same deep relative path.
    let mut digest = [0u8; 32];
    let mut size_bytes = 0u64;
    let rc = unsafe {
        ffi::mvm_hash_file_sha256(
            raw_with_rel.as_ptr(),
            raw_with_rel.len(),
            digest.as_mut_ptr(),
            &mut size_bytes,
            std::ptr::null_mut(),
            std::ptr::null_mut(),
        )
    };
    assert_eq!(rc, ffi::MVM_STATUS_OK);
    assert_eq!(size_bytes, 3);
    assert_eq!(
        to_hex(&digest),
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    );
}

#[test]
fn manifest_v4_and_merkle_v2_frozen_vectors_and_c_abi_match() {
    let manifest_doc = read_json_fixture("archive-v4/manifest-v4-test-vectors.json");
    let merkle_doc = read_json_fixture("archive-v4/merkle-v2-test-vectors.json");
    let commit_doc = read_json_fixture("archive-v4/commitment-v4-test-vectors.json");

    for vec in manifest_doc["vectors"].as_array().unwrap() {
        let id = vec["id"].as_str().unwrap();
        let manifest_json = serde_json::to_string(&vec["manifest_object"]).unwrap();
        let expected_md = vec["expected_manifest_digest"].as_str().unwrap();
        let expected_mr = vec["expected_merkle_root"].as_str().unwrap();
        assert_eq!(
            sha256_canonical_jcs(&manifest_json).unwrap(),
            expected_md,
            "v4 manifest_digest mismatch for '{id}'"
        );

        let shards_json = serde_json::to_string(&vec["manifest_object"]["case_shards"]).unwrap();
        assert_eq!(
            merkle_root_v2(&shards_json).unwrap(),
            expected_mr,
            "v2 merkle_root mismatch for '{id}'"
        );

        let shard_objs = vec["case_shard_objects"].as_object().unwrap();
        for ref_item in vec["manifest_object"]["case_shards"].as_array().unwrap() {
            let cid = ref_item["case_id"].as_str().unwrap();
            let shard_obj = &shard_objs[cid];
            let shard_json = serde_json::to_string(shard_obj).unwrap();
            assert_eq!(
                sha256_canonical_jcs(&shard_json).unwrap(),
                ref_item["case_manifest_digest"].as_str().unwrap(),
                "CaseShard v1 digest mismatch for '{id}/{cid}'"
            );
            let entries_json = serde_json::to_string(&shard_obj["entries"]).unwrap();
            assert_eq!(
                merkle_root_v1(&entries_json).unwrap(),
                ref_item["case_merkle_root"].as_str().unwrap(),
                "CaseShard v1 subtree root mismatch for '{id}/{cid}'"
            );
        }

        let mut root_buf = [0u8; 32];
        let mut case_count = 0usize;
        let mut upper_height = 0usize;
        let rc = unsafe {
            ffi::mvm_merkle_v2_root_from_shards(
                shards_json.as_ptr(),
                shards_json.len(),
                root_buf.as_mut_ptr(),
                &mut case_count,
                &mut upper_height,
            )
        };
        assert_eq!(rc, ffi::MVM_STATUS_OK);
        assert_eq!(to_hex(&root_buf), expected_mr);
        assert_eq!(
            case_count,
            vec["manifest_object"]["case_shards"]
                .as_array()
                .unwrap()
                .len()
        );
    }

    for vec in merkle_doc["vectors"].as_array().unwrap() {
        let id = vec["id"].as_str().unwrap();
        let shards_json = serde_json::to_string(&vec["case_shards"]).unwrap();
        let summary = merkle_tree_summary_v2(&shards_json).unwrap();
        let expected_mr = vec["expected_merkle_root"].as_str().unwrap();
        assert_eq!(
            summary.root, expected_mr,
            "summary root mismatch for '{id}'"
        );
        let expected_leaves: Vec<String> = vec["expected_shard_leaf_hashes"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap().to_string())
            .collect();
        assert_eq!(summary.shard_leaf_hashes, expected_leaves);

        let mut expected_root_bytes = [0u8; 32];
        for i in 0..32 {
            expected_root_bytes[i] =
                u8::from_str_radix(&expected_mr[2 * i..2 * i + 2], 16).unwrap();
        }

        for proof in vec["inclusion_proofs"].as_array().unwrap() {
            for field in [
                "leaf_index",
                "shard_index",
                "case_leaf_count",
                "case_shard_count",
                "case_id",
                "merkle_root",
            ] {
                let mut inconsistent = proof.clone();
                inconsistent[field] = if field == "case_id" || field == "merkle_root" {
                    serde_json::json!("inconsistent")
                } else {
                    serde_json::json!(-1)
                };
                assert!(
                    !verify_merkle_v2_inclusion_proof(&inconsistent.to_string(), expected_mr)
                        .unwrap()
                );
            }
            let proof_json = serde_json::to_string(proof).unwrap();
            assert!(
                verify_merkle_v2_inclusion_proof(&proof_json, expected_mr).unwrap(),
                "Rust inclusion proof failed for '{id}'"
            );
            let mut valid_flag = 0u8;
            let rc = unsafe {
                ffi::mvm_verify_merkle_v2_proof(
                    proof_json.as_ptr(),
                    proof_json.len(),
                    expected_root_bytes.as_ptr(),
                    &mut valid_flag,
                )
            };
            assert_eq!(rc, ffi::MVM_STATUS_OK);
            assert_eq!(valid_flag, 1);

            let mut tampered = proof.clone();
            let orig_size = tampered["entry"]["size_bytes"].as_u64().unwrap();
            tampered["entry"]["size_bytes"] = serde_json::json!(orig_size + 1);
            let tampered_json = serde_json::to_string(&tampered).unwrap();
            assert!(!verify_merkle_v2_inclusion_proof(&tampered_json, expected_mr).unwrap());
            let mut bad_flag = 1u8;
            let rc_bad = unsafe {
                ffi::mvm_verify_merkle_v2_proof(
                    tampered_json.as_ptr(),
                    tampered_json.len(),
                    expected_root_bytes.as_ptr(),
                    &mut bad_flag,
                )
            };
            assert_eq!(rc_bad, ffi::MVM_STATUS_OK);
            assert_eq!(bad_flag, 0);
        }
    }

    for vec in commit_doc["vectors"].as_array().unwrap() {
        let obj_json = serde_json::to_string(&vec["commitment_object"]).unwrap();
        assert_eq!(
            sha256_canonical_jcs(&obj_json).unwrap(),
            vec["expected_commitment_digest"].as_str().unwrap()
        );
    }
}
