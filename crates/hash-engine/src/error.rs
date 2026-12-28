use std::fmt;

/// Error type for all pure-Rust hash-engine and protocol operations.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum HashEngineError {
    InvalidWorkers(usize),
    UnsupportedAlgorithm(String),
    ThreadPoolBuild(String),
    InvalidJson(String),
    InvalidMerkleInput(String),
    DuplicateObjectId(String),
}

impl fmt::Display for HashEngineError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::InvalidWorkers(n) => {
                write!(f, "workers must be at least 1 when specified, got {n}")
            }
            Self::UnsupportedAlgorithm(alg) => {
                write!(
                    f,
                    "unsupported hash algorithm '{alg}'; expected 'SHA-256' or 'BLAKE3'"
                )
            }
            Self::ThreadPoolBuild(msg) => write!(f, "failed to build rayon thread pool: {msg}"),
            Self::InvalidJson(msg) => write!(f, "invalid restricted JCS JSON: {msg}"),
            Self::InvalidMerkleInput(msg) => write!(f, "invalid Merkle v1 input: {msg}"),
            Self::DuplicateObjectId(id) => write!(f, "duplicate object_id in Merkle entries: {id}"),
        }
    }
}

impl std::error::Error for HashEngineError {}
