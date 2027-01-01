use crate::error::HashEngineError;
use rayon::prelude::*;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::cell::RefCell;
use std::collections::HashMap;
use std::fs::File;
use std::io::{self, ErrorKind, Read};
#[cfg(windows)]
use std::path::{Component, Path, PathBuf};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::Instant;

/// Fixed streaming read buffer size (64 KiB) so large medical imaging files
/// are never slurped into RAM.
pub const STREAM_BUFFER_SIZE: usize = 64 * 1024;

thread_local! {
    /// Per-thread reusable 64 KiB read buffer to eliminate per-file heap
    /// allocations across 100K-file batches.
    static THREAD_STREAM_BUFFER: RefCell<Vec<u8>> = RefCell::new(vec![0u8; STREAM_BUFFER_SIZE]);
}

static WORKER_POOLS: OnceLock<Mutex<HashMap<usize, Arc<rayon::ThreadPool>>>> = OnceLock::new();

/// Supported file hashing algorithms.
///
/// Formal version digests use `Sha256` exclusively; `Blake3` is strictly
/// reserved for independent performance benchmarking (`hash_benchmark_runs`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HashAlgorithm {
    Sha256,
    Blake3,
}

impl HashAlgorithm {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Sha256 => "SHA-256",
            Self::Blake3 => "BLAKE3",
        }
    }

    pub fn parse(name: &str) -> Result<Self, HashEngineError> {
        match name {
            "SHA-256" => Ok(Self::Sha256),
            "BLAKE3" => Ok(Self::Blake3),
            other => Err(HashEngineError::UnsupportedAlgorithm(other.to_string())),
        }
    }
}

/// Per-file SHA-256 hashing outcome with separated I/O and hash timings.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct HashResult {
    pub path: String,
    pub size_bytes: u64,
    pub sha256: Option<String>,
    pub io_time_ms: f64,
    pub hash_time_ms: f64,
    pub error: Option<String>,
}

/// Per-file benchmark outcome supporting SHA-256 and BLAKE3.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct HashBenchmarkResult {
    pub path: String,
    pub algorithm: String,
    pub size_bytes: u64,
    pub digest: Option<String>,
    pub io_time_ms: f64,
    pub hash_time_ms: f64,
    pub total_time_ms: f64,
    pub error: Option<String>,
}

/// Raw streaming SHA-256 outcome for zero-hex-allocation C ABI callers.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RawFileSha256Outcome {
    pub digest: [u8; 32],
    pub size_bytes: u64,
    pub io_ns: u64,
    pub hash_ns: u64,
}

struct StreamHashOutcome {
    size_bytes: u64,
    digest_bytes: Option<[u8; 32]>,
    io_ns: u128,
    hash_ns: u128,
    total_ns: u128,
    error: Option<String>,
}

enum StreamHasher {
    Sha256(Sha256),
    Blake3(Box<blake3::Hasher>),
}

impl StreamHasher {
    fn new(algorithm: HashAlgorithm) -> Self {
        match algorithm {
            HashAlgorithm::Sha256 => Self::Sha256(Sha256::new()),
            HashAlgorithm::Blake3 => Self::Blake3(Box::new(blake3::Hasher::new())),
        }
    }

    fn update(&mut self, chunk: &[u8]) {
        match self {
            Self::Sha256(h) => h.update(chunk),
            Self::Blake3(h) => {
                h.update(chunk);
            }
        }
    }

    fn finalize_bytes(self) -> [u8; 32] {
        match self {
            Self::Sha256(h) => h.finalize().into(),
            Self::Blake3(h) => *h.finalize().as_bytes(),
        }
    }
}

pub(crate) fn encode_lower_hex(bytes: &[u8]) -> String {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let mut out = String::with_capacity(bytes.len() * 2);
    for &b in bytes {
        out.push(HEX[(b >> 4) as usize] as char);
        out.push(HEX[(b & 0x0f) as usize] as char);
    }
    out
}

fn ns_to_ms(ns: u128) -> f64 {
    ns as f64 / 1_000_000.0
}

#[cfg(windows)]
fn normalize_lexical_windows_path(abs: &Path) -> PathBuf {
    let mut prefix: Option<std::ffi::OsString> = None;
    let mut has_root = false;
    let mut normals: Vec<std::ffi::OsString> = Vec::new();
    for comp in abs.components() {
        match comp {
            Component::Prefix(p) => prefix = Some(p.as_os_str().to_os_string()),
            Component::RootDir => has_root = true,
            Component::CurDir => {}
            Component::ParentDir => {
                normals.pop();
            }
            Component::Normal(seg) => normals.push(seg.to_os_string()),
        }
    }
    let mut out = PathBuf::new();
    if let Some(p) = prefix {
        out.push(p);
    }
    if has_root {
        out.push(Component::RootDir.as_os_str());
    }
    for seg in normals {
        out.push(seg);
    }
    out
}

#[cfg(windows)]
fn open_file_long_path_aware(path: &str) -> io::Result<File> {
    match File::open(path) {
        Ok(f) => Ok(f),
        Err(err)
            if (err.kind() == ErrorKind::NotFound || err.raw_os_error() == Some(206))
                && !path.starts_with(r"\\?\") =>
        {
            let p = Path::new(path);
            let abs = if p.is_absolute() {
                p.to_path_buf()
            } else {
                std::env::current_dir()?.join(p)
            };
            let cleaned = normalize_lexical_windows_path(&abs);
            let normalized = cleaned.to_string_lossy().replace('/', r"\");
            let extended = if let Some(rest) = normalized.strip_prefix(r"\\") {
                format!(r"\\?\UNC\{rest}")
            } else {
                format!(r"\\?\{normalized}")
            };
            File::open(extended).or(Err(err))
        }
        Err(err) => Err(err),
    }
}

#[cfg(not(windows))]
fn open_file_long_path_aware(path: &str) -> io::Result<File> {
    File::open(path)
}

fn hash_single_file(path: &str, algorithm: HashAlgorithm) -> StreamHashOutcome {
    hash_single_file_until(path, algorithm, || false)
}

fn hash_single_file_until(
    path: &str,
    algorithm: HashAlgorithm,
    mut cancelled: impl FnMut() -> bool,
) -> StreamHashOutcome {
    let total_start = Instant::now();
    let mut io_ns: u128 = 0;
    let mut hash_ns: u128 = 0;

    let open_start = Instant::now();
    let mut file = match open_file_long_path_aware(path) {
        Ok(f) => {
            io_ns += open_start.elapsed().as_nanos();
            f
        }
        Err(err) => {
            io_ns += open_start.elapsed().as_nanos();
            return StreamHashOutcome {
                size_bytes: 0,
                digest_bytes: None,
                io_ns,
                hash_ns: 0,
                total_ns: total_start.elapsed().as_nanos(),
                error: Some(err.to_string()),
            };
        }
    };

    let mut hasher = StreamHasher::new(algorithm);
    let mut size_bytes: u64 = 0;

    let read_err: Option<String> = THREAD_STREAM_BUFFER.with(|cell| {
        let mut buffer = cell.borrow_mut();
        loop {
            if cancelled() {
                return Some("已取消读取".into());
            }
            let read_start = Instant::now();
            let read_res = file.read(&mut buffer);
            io_ns += read_start.elapsed().as_nanos();

            match read_res {
                Ok(0) => return None,
                Ok(n) => {
                    size_bytes = size_bytes.saturating_add(n as u64);
                    let hash_start = Instant::now();
                    hasher.update(&buffer[..n]);
                    hash_ns += hash_start.elapsed().as_nanos();
                }
                Err(err) if err.kind() == ErrorKind::Interrupted => continue,
                Err(err) => return Some(err.to_string()),
            }
        }
    });

    if let Some(err_msg) = read_err {
        return StreamHashOutcome {
            size_bytes: 0,
            digest_bytes: None,
            io_ns,
            hash_ns,
            total_ns: total_start.elapsed().as_nanos(),
            error: Some(err_msg),
        };
    }

    let finalize_start = Instant::now();
    let digest_bytes = hasher.finalize_bytes();
    hash_ns += finalize_start.elapsed().as_nanos();

    StreamHashOutcome {
        size_bytes,
        digest_bytes: Some(digest_bytes),
        io_ns,
        hash_ns,
        total_ns: total_start.elapsed().as_nanos(),
        error: None,
    }
}

/// Streams a single file with a reusable thread-local 64 KiB buffer and returns
/// raw 32-byte SHA-256 plus separated I/O and hash durations in nanoseconds.
pub fn hash_file_sha256_raw(path: &str) -> Result<RawFileSha256Outcome, String> {
    hash_file_sha256_until(path, || false)?.ok_or_else(|| "已取消读取".into())
}

pub(crate) fn hash_file_sha256_until(
    path: &str,
    mut cancelled: impl FnMut() -> bool,
) -> Result<Option<RawFileSha256Outcome>, String> {
    if cancelled() {
        return Ok(None);
    }
    let mut stopped = false;
    let outcome = hash_single_file_until(path, HashAlgorithm::Sha256, || {
        stopped = cancelled();
        stopped
    });
    if stopped {
        return Ok(None);
    }
    match outcome.digest_bytes {
        Some(digest) => Ok(Some(RawFileSha256Outcome {
            digest,
            size_bytes: outcome.size_bytes,
            io_ns: outcome.io_ns.min(u64::MAX as u128) as u64,
            hash_ns: outcome.hash_ns.min(u64::MAX as u128) as u64,
        })),
        None => Err(outcome
            .error
            .unwrap_or_else(|| "unknown file hashing error".to_string())),
    }
}

fn get_or_build_pool(workers: usize) -> Result<Arc<rayon::ThreadPool>, HashEngineError> {
    let cache = WORKER_POOLS.get_or_init(|| Mutex::new(HashMap::new()));
    let mut guard = cache
        .lock()
        .map_err(|e| HashEngineError::ThreadPoolBuild(format!("pool cache poisoned: {e}")))?;
    if let Some(existing) = guard.get(&workers) {
        return Ok(Arc::clone(existing));
    }
    let built = Arc::new(
        rayon::ThreadPoolBuilder::new()
            .num_threads(workers)
            .build()
            .map_err(|e| HashEngineError::ThreadPoolBuild(e.to_string()))?,
    );
    guard.insert(workers, Arc::clone(&built));
    Ok(built)
}

fn run_in_pool<T: Send, F: FnOnce() -> T + Send>(
    workers: Option<usize>,
    f: F,
) -> Result<T, HashEngineError> {
    match workers {
        Some(0) => Err(HashEngineError::InvalidWorkers(0)),
        Some(n) => {
            let pool = get_or_build_pool(n)?;
            Ok(pool.install(f))
        }
        None => Ok(f()),
    }
}

/// Computes SHA-256 digests for `paths` in parallel using a cached Rayon thread
/// pool and thread-local reusable 64 KiB streaming read buffers.
///
/// Output ordering strictly matches input `paths` ordering regardless of thread
/// scheduling. Per-file I/O errors are captured in `HashResult.error` rather
/// than aborting the batch.
pub fn hash_files_sha256<S: AsRef<str> + Sync>(
    paths: &[S],
    workers: Option<usize>,
) -> Result<Vec<HashResult>, HashEngineError> {
    if let Some(0) = workers {
        return Err(HashEngineError::InvalidWorkers(0));
    }
    if paths.is_empty() {
        return Ok(Vec::new());
    }

    run_in_pool(workers, || {
        paths
            .par_iter()
            .map(|p| {
                let path_str = p.as_ref();
                let outcome = hash_single_file(path_str, HashAlgorithm::Sha256);
                HashResult {
                    path: path_str.to_string(),
                    size_bytes: outcome.size_bytes,
                    sha256: outcome.digest_bytes.map(|d| encode_lower_hex(&d)),
                    io_time_ms: ns_to_ms(outcome.io_ns),
                    hash_time_ms: ns_to_ms(outcome.hash_ns),
                    error: outcome.error,
                }
            })
            .collect()
    })
}

/// Benchmarks file hashing for a **single** algorithm (`"SHA-256"` or `"BLAKE3"`)
/// using thread-local 64 KiB streaming buffers and separated I/O vs hash timings.
///
/// Required entry point for E3 cold-read and warm-read experiments (D-087) so
/// each `(implementation, algorithm, cache_state)` pass executes in isolation
/// without cross-algorithm OS page-cache bleed.
pub fn benchmark_hash_files_single<S: AsRef<str> + Sync>(
    paths: &[S],
    algorithm: &str,
    workers: Option<usize>,
) -> Result<Vec<HashBenchmarkResult>, HashEngineError> {
    if let Some(0) = workers {
        return Err(HashEngineError::InvalidWorkers(0));
    }
    let parsed = HashAlgorithm::parse(algorithm)?;
    if paths.is_empty() {
        return Ok(Vec::new());
    }

    run_in_pool(workers, || {
        paths
            .par_iter()
            .map(|p| {
                let path_str = p.as_ref();
                let outcome = hash_single_file(path_str, parsed);
                HashBenchmarkResult {
                    path: path_str.to_string(),
                    algorithm: parsed.as_str().to_string(),
                    size_bytes: outcome.size_bytes,
                    digest: outcome.digest_bytes.map(|d| encode_lower_hex(&d)),
                    io_time_ms: ns_to_ms(outcome.io_ns),
                    hash_time_ms: ns_to_ms(outcome.hash_ns),
                    total_time_ms: ns_to_ms(outcome.total_ns),
                    error: outcome.error,
                }
            })
            .collect()
    })
}

/// Convenience multi-algorithm wrapper around [`benchmark_hash_files_single`].
///
/// **E3 methodology notice (D-087)**: Passing multiple algorithms in one call
/// reads the same `paths` sequentially, causing later algorithms to hit warm OS
/// page cache populated by earlier passes. For cold-read E3 measurements, call
/// [`benchmark_hash_files_single`] once per isolated `(algorithm, cache_state)`
/// run with explicit cache isolation or distinct file copies.
pub fn benchmark_hash_files<S: AsRef<str> + Sync, A: AsRef<str>>(
    paths: &[S],
    algorithms: &[A],
    workers: Option<usize>,
) -> Result<Vec<HashBenchmarkResult>, HashEngineError> {
    if let Some(0) = workers {
        return Err(HashEngineError::InvalidWorkers(0));
    }

    let parsed_algorithms: Vec<HashAlgorithm> = algorithms
        .iter()
        .map(|a| HashAlgorithm::parse(a.as_ref()))
        .collect::<Result<Vec<_>, _>>()?;

    if paths.is_empty() || parsed_algorithms.is_empty() {
        return Ok(Vec::new());
    }

    let mut results = Vec::with_capacity(paths.len() * parsed_algorithms.len());
    for alg in parsed_algorithms {
        let alg_results = benchmark_hash_files_single(paths, alg.as_str(), workers)?;
        results.extend(alg_results);
    }
    Ok(results)
}
