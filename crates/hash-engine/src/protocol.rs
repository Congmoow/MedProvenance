use crate::error::HashEngineError;
use crate::hashing::encode_lower_hex;
use rayon::prelude::*;
use serde::de::{self, Deserialize, Deserializer, MapAccess, SeqAccess, Visitor};
use serde::{Deserialize as DeriveDeserialize, Serialize};
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::fmt;

/// Maximum safe IEEE-754 integer (`2^53 - 1`), frozen across Python, JS, Rust, and Solidity.
pub const MAX_SAFE_INTEGER: u64 = 9_007_199_254_740_991;

/// Merkle v1 & v2 domain separation constants (docs/06-merkle-tree-specification.md).
pub const MERKLE_SCHEMA_VERSION: &str = "1.0";
pub const MERKLE_V2_SCHEMA_VERSION: &str = "2.0";
pub const LEAF_DOMAIN: u8 = 0x00;
pub const NODE_DOMAIN: u8 = 0x01;
pub const EMPTY_DOMAIN: u8 = 0x02;
pub const CASE_SHARD_DOMAIN: u8 = 0x03;
pub const EMPTY_MERKLE_LABEL: &[u8] = b"MVM-MERKLE-V1-EMPTY";
pub const EMPTY_MERKLE_V2_LABEL: &[u8] = b"MVM-MERKLE-V2-EMPTY";

const CASE_SHARD_REF_KEYS: [&str; 4] = [
    "case_id",
    "case_manifest_digest",
    "case_merkle_root",
    "entry_count",
];

/// Metadata summary produced when building a Case-Sharded Hierarchical Merkle v2 tree (D-091).
#[derive(Debug, Clone, Serialize, DeriveDeserialize, PartialEq, Eq)]
pub struct MerkleV2Summary {
    pub merkle_schema_version: String,
    pub case_count: usize,
    pub total_entry_count: u64,
    pub upper_tree_height: usize,
    pub root: String,
    pub shard_leaf_hashes: Vec<String>,
}

const PARALLEL_LEAF_THRESHOLD: usize = 256;

const MERKLE_LEAF_KEYS: [&str; 9] = [
    "case_id",
    "format",
    "metadata_digest",
    "object_id",
    "relative_path",
    "role",
    "semantic_metadata_digest",
    "sha256",
    "size_bytes",
];

/// Metadata summary produced when building a Merkle v1 tree (docs/06 §8).
#[derive(Debug, Clone, Serialize, DeriveDeserialize, PartialEq, Eq)]
pub struct MerkleSummary {
    pub merkle_schema_version: String,
    pub leaf_count: usize,
    pub tree_height: usize,
    pub root: String,
    pub leaf_hashes: Vec<String>,
}

/// Restricted JSON AST visitor enforcing:
/// - No floating-point numbers (rejects decimals and exponents)
/// - Integers strictly within `[-(2^53 - 1), +(2^53 - 1)]`
/// - Duplicate object keys rejected anywhere in the document
/// - Valid UTF-8 strings (lone UTF-16 surrogates rejected by serde_json)
struct StrictValue(Value);

impl<'de> Deserialize<'de> for StrictValue {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct StrictVisitor;

        impl<'de> Visitor<'de> for StrictVisitor {
            type Value = StrictValue;

            fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
                formatter.write_str("restricted RFC 8785 JCS JSON value")
            }

            fn visit_unit<E: de::Error>(self) -> Result<Self::Value, E> {
                Ok(StrictValue(Value::Null))
            }

            fn visit_bool<E: de::Error>(self, v: bool) -> Result<Self::Value, E> {
                Ok(StrictValue(json!(v)))
            }

            fn visit_i64<E: de::Error>(self, v: i64) -> Result<Self::Value, E> {
                if v.unsigned_abs() > MAX_SAFE_INTEGER {
                    Err(E::custom("integer exceeds safe range ±(2^53 - 1)"))
                } else {
                    Ok(StrictValue(json!(v)))
                }
            }

            fn visit_u64<E: de::Error>(self, v: u64) -> Result<Self::Value, E> {
                if v > MAX_SAFE_INTEGER {
                    Err(E::custom("integer exceeds safe range ±(2^53 - 1)"))
                } else {
                    Ok(StrictValue(json!(v)))
                }
            }

            fn visit_f64<E: de::Error>(self, _v: f64) -> Result<Self::Value, E> {
                Err(E::custom("floating-point numbers are forbidden"))
            }

            fn visit_str<E: de::Error>(self, v: &str) -> Result<Self::Value, E> {
                Ok(StrictValue(json!(v)))
            }

            fn visit_string<E: de::Error>(self, v: String) -> Result<Self::Value, E> {
                Ok(StrictValue(json!(v)))
            }

            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
                let mut out = Vec::new();
                while let Some(StrictValue(elem)) = seq.next_element()? {
                    out.push(elem);
                }
                Ok(StrictValue(Value::Array(out)))
            }

            fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
                let mut out = Map::new();
                while let Some((k, StrictValue(v))) = map.next_entry::<String, StrictValue>()? {
                    if out.insert(k.clone(), v).is_some() {
                        return Err(de::Error::custom(format!("duplicate JSON key: {k}")));
                    }
                }
                Ok(StrictValue(Value::Object(out)))
            }
        }

        deserializer.deserialize_any(StrictVisitor)
    }
}

pub(crate) fn parse_strict_json(json_str: &str) -> Result<Value, HashEngineError> {
    let StrictValue(v) = serde_json::from_str::<StrictValue>(json_str)
        .map_err(|e| HashEngineError::InvalidJson(e.to_string()))?;
    Ok(v)
}

fn encode_canonical_value(v: &Value, out: &mut String) {
    match v {
        Value::Null => out.push_str("null"),
        Value::Bool(true) => out.push_str("true"),
        Value::Bool(false) => out.push_str("false"),
        Value::Number(n) => {
            // StrictValue guarantees only safe integers reach here.
            out.push_str(&n.to_string());
        }
        Value::String(s) => {
            // serde_json emits RFC 8785 §3.2.2.2 compliant escapes (\b, \t, \n, \f, \r,
            // \", \\, lowercase \u00xx for other control chars, raw UTF-8 otherwise).
            let encoded = serde_json::to_string(s).expect("string serialization cannot fail");
            out.push_str(&encoded);
        }
        Value::Array(arr) => {
            out.push('[');
            for (idx, item) in arr.iter().enumerate() {
                if idx > 0 {
                    out.push(',');
                }
                encode_canonical_value(item, out);
            }
            out.push(']');
        }
        Value::Object(map) => {
            let mut keys: Vec<&String> = map.keys().collect();
            // RFC 8785 §3.2.3: sort object keys by UTF-16 code units (not UTF-8 / code points).
            keys.sort_by(|a, b| a.encode_utf16().cmp(b.encode_utf16()));
            out.push('{');
            for (idx, key) in keys.iter().enumerate() {
                if idx > 0 {
                    out.push(',');
                }
                let encoded_key =
                    serde_json::to_string(*key).expect("key serialization cannot fail");
                out.push_str(&encoded_key);
                out.push(':');
                encode_canonical_value(&map[*key], out);
            }
            out.push('}');
        }
    }
}

fn canonical_string_from_value(v: &Value) -> String {
    let mut out = String::new();
    encode_canonical_value(v, &mut out);
    out
}

/// Serializes a JSON string into canonical restricted RFC 8785 JCS form.
///
/// Enforces safe integers (`±(2^53 - 1)`), forbids floats/exponents, rejects
/// duplicate object keys and lone surrogates, and sorts keys by UTF-16 code units.
pub fn canonical_jcs(json_str: &str) -> Result<String, HashEngineError> {
    let value = parse_strict_json(json_str)?;
    Ok(canonical_string_from_value(&value))
}

/// Computes raw 32-byte SHA-256 of the restricted RFC 8785 JCS bytes of `json_str`.
pub fn sha256_canonical_jcs_bytes(json_str: &str) -> Result<[u8; 32], HashEngineError> {
    let canonical = canonical_jcs(json_str)?;
    Ok(Sha256::digest(canonical.as_bytes()).into())
}

/// Computes lowercase hex SHA-256 of the restricted RFC 8785 JCS bytes of `json_str`.
pub fn sha256_canonical_jcs(json_str: &str) -> Result<String, HashEngineError> {
    Ok(encode_lower_hex(&sha256_canonical_jcs_bytes(json_str)?))
}

fn is_lower_hex_sha256(s: &str) -> bool {
    s.len() == 64
        && s.bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

fn validate_merkle_leaf_entry(value: &Value) -> Result<&str, HashEngineError> {
    let obj = value.as_object().ok_or_else(|| {
        HashEngineError::InvalidMerkleInput("each Merkle entry must be a JSON object".into())
    })?;

    if obj.len() != MERKLE_LEAF_KEYS.len() {
        return Err(HashEngineError::InvalidMerkleInput(format!(
            "leaf entry must have exactly {} fields, found {}",
            MERKLE_LEAF_KEYS.len(),
            obj.len()
        )));
    }
    for key in MERKLE_LEAF_KEYS {
        if !obj.contains_key(key) {
            return Err(HashEngineError::InvalidMerkleInput(format!(
                "missing required leaf field '{key}'"
            )));
        }
    }

    let object_id = obj["object_id"]
        .as_str()
        .ok_or_else(|| HashEngineError::InvalidMerkleInput("object_id must be a string".into()))?;
    if object_id.is_empty() {
        return Err(HashEngineError::InvalidMerkleInput(
            "object_id must not be empty".into(),
        ));
    }

    let case_id = obj["case_id"]
        .as_str()
        .ok_or_else(|| HashEngineError::InvalidMerkleInput("case_id must be a string".into()))?;
    if case_id.is_empty() {
        return Err(HashEngineError::InvalidMerkleInput(
            "case_id must not be empty".into(),
        ));
    }

    let role = obj["role"]
        .as_str()
        .ok_or_else(|| HashEngineError::InvalidMerkleInput("role must be a string".into()))?;
    if !matches!(role, "image" | "annotation" | "metadata" | "other") {
        return Err(HashEngineError::InvalidMerkleInput(format!(
            "invalid role '{role}'"
        )));
    }

    let format = obj["format"]
        .as_str()
        .ok_or_else(|| HashEngineError::InvalidMerkleInput("format must be a string".into()))?;
    if !matches!(format, "DICOM" | "NIfTI" | "JSON" | "CSV" | "PNG" | "OTHER") {
        return Err(HashEngineError::InvalidMerkleInput(format!(
            "invalid format '{format}'"
        )));
    }

    let relative_path = obj["relative_path"].as_str().ok_or_else(|| {
        HashEngineError::InvalidMerkleInput("relative_path must be a string".into())
    })?;
    if relative_path.is_empty() {
        return Err(HashEngineError::InvalidMerkleInput(
            "relative_path must not be empty".into(),
        ));
    }

    let size_bytes = obj["size_bytes"].as_i64().ok_or_else(|| {
        HashEngineError::InvalidMerkleInput("size_bytes must be a safe integer".into())
    })?;
    if size_bytes < 0 {
        return Err(HashEngineError::InvalidMerkleInput(
            "size_bytes must be non-negative".into(),
        ));
    }

    let sha256 = obj["sha256"]
        .as_str()
        .ok_or_else(|| HashEngineError::InvalidMerkleInput("sha256 must be a string".into()))?;
    if !is_lower_hex_sha256(sha256) {
        return Err(HashEngineError::InvalidMerkleInput(
            "sha256 must be 64 lowercase hex characters".into(),
        ));
    }

    let metadata_digest = obj["metadata_digest"].as_str().ok_or_else(|| {
        HashEngineError::InvalidMerkleInput("metadata_digest must be a string".into())
    })?;
    if !is_lower_hex_sha256(metadata_digest) {
        return Err(HashEngineError::InvalidMerkleInput(
            "metadata_digest must be 64 lowercase hex characters".into(),
        ));
    }

    match &obj["semantic_metadata_digest"] {
        Value::Null => {
            if matches!(format, "DICOM" | "NIfTI") {
                return Err(HashEngineError::InvalidMerkleInput(format!(
                    "semantic_metadata_digest must not be null for format '{format}'"
                )));
            }
        }
        Value::String(sem) => {
            if !matches!(format, "DICOM" | "NIfTI") {
                return Err(HashEngineError::InvalidMerkleInput(format!(
                    "semantic_metadata_digest must be null for format '{format}'"
                )));
            }
            if !is_lower_hex_sha256(sem) {
                return Err(HashEngineError::InvalidMerkleInput(
                    "semantic_metadata_digest must be 64 lowercase hex characters".into(),
                ));
            }
        }
        _ => {
            return Err(HashEngineError::InvalidMerkleInput(
                "semantic_metadata_digest must be a 64-hex string or null".into(),
            ));
        }
    }

    Ok(object_id)
}

fn compute_leaf_digest(entry: &Value) -> [u8; 32] {
    let canonical = canonical_string_from_value(entry);
    let mut hasher = Sha256::new();
    hasher.update([LEAF_DOMAIN]);
    hasher.update(canonical.as_bytes());
    hasher.finalize().into()
}

fn compute_empty_root() -> [u8; 32] {
    let mut hasher = Sha256::new();
    hasher.update([EMPTY_DOMAIN]);
    hasher.update(EMPTY_MERKLE_LABEL);
    hasher.finalize().into()
}

fn compute_node_digest(left: &[u8; 32], right: &[u8; 32]) -> [u8; 32] {
    let mut hasher = Sha256::new();
    hasher.update([NODE_DOMAIN]);
    hasher.update(left);
    hasher.update(right);
    hasher.finalize().into()
}

/// Computes raw 32-byte Merkle v1 leaf hash (`SHA256(0x00 || JCS(entry))`) for a single entry JSON object.
pub fn merkle_leaf_hash_v1_bytes(entry_json: &str) -> Result<[u8; 32], HashEngineError> {
    let value = parse_strict_json(entry_json)?;
    validate_merkle_leaf_entry(&value)?;
    Ok(compute_leaf_digest(&value))
}

/// Computes the Merkle v1 leaf hash (`SHA256(0x00 || JCS(entry))`) for a single entry JSON object.
pub fn merkle_leaf_hash_v1(entry_json: &str) -> Result<String, HashEngineError> {
    Ok(encode_lower_hex(&merkle_leaf_hash_v1_bytes(entry_json)?))
}

fn reduce_merkle_levels(mut level: Vec<[u8; 32]>) -> ([u8; 32], usize) {
    if level.is_empty() {
        return (compute_empty_root(), 0);
    }
    let mut tree_height: usize = 1;
    while level.len() > 1 {
        if level.len() % 2 == 1 {
            let last = *level.last().expect("non-empty level");
            level.push(last);
        }
        level = level
            .chunks(2)
            .map(|pair| compute_node_digest(&pair[0], &pair[1]))
            .collect();
        tree_height += 1;
    }
    (level[0], tree_height)
}

/// Streaming Merkle v1 builder designed for 100K-scale C ABI / P/Invoke callers
/// and L0 pre-hashed leaf reuse without marshalling a giant multi-megabyte JSON
/// array across the FFI boundary.
#[derive(Debug, Default, Clone)]
pub struct MerkleV1Builder {
    leaves: Vec<(String, [u8; 32])>,
}

impl MerkleV1Builder {
    pub fn new() -> Self {
        Self { leaves: Vec::new() }
    }

    pub fn with_capacity(capacity: usize) -> Self {
        Self {
            leaves: Vec::with_capacity(capacity),
        }
    }

    pub fn len(&self) -> usize {
        self.leaves.len()
    }

    pub fn is_empty(&self) -> bool {
        self.leaves.is_empty()
    }

    /// Validates a single 9-field Manifest entry JSON object, computes its
    /// Merkle v1 leaf hash, appends `(object_id, leaf_hash)`, and returns the
    /// raw 32-byte leaf digest.
    pub fn push_entry_json(&mut self, entry_json: &str) -> Result<[u8; 32], HashEngineError> {
        let value = parse_strict_json(entry_json)?;
        let oid = validate_merkle_leaf_entry(&value)?.to_owned();
        let digest = compute_leaf_digest(&value);
        self.leaves.push((oid, digest));
        Ok(digest)
    }

    /// Appends a pre-computed 32-byte Merkle v1 leaf hash (e.g. from L0 entry
    /// cache or parallel pre-hashing). `object_id` must be non-empty.
    pub fn push_prehashed_leaf(
        &mut self,
        object_id: String,
        leaf_digest: [u8; 32],
    ) -> Result<(), HashEngineError> {
        if object_id.is_empty() {
            return Err(HashEngineError::InvalidMerkleInput(
                "object_id must not be empty".into(),
            ));
        }
        self.leaves.push((object_id, leaf_digest));
        Ok(())
    }

    /// Sorts pushed leaves by UTF-8 `object_id` byte order, rejects duplicates,
    /// and computes `(root_bytes, leaf_count, tree_height)`. Non-consuming so
    /// FFI `SafeHandle` disposal remains separate and idempotent.
    pub fn compute_root_bytes(&mut self) -> Result<([u8; 32], usize, usize), HashEngineError> {
        if self.leaves.is_empty() {
            return Ok((compute_empty_root(), 0, 0));
        }
        self.leaves
            .sort_by(|a, b| a.0.as_bytes().cmp(b.0.as_bytes()));
        for pair in self.leaves.windows(2) {
            if pair[0].0 == pair[1].0 {
                return Err(HashEngineError::DuplicateObjectId(pair[0].0.clone()));
            }
        }
        let leaf_count = self.leaves.len();
        let level: Vec<[u8; 32]> = self.leaves.iter().map(|(_, d)| *d).collect();
        let (root, tree_height) = reduce_merkle_levels(level);
        Ok((root, leaf_count, tree_height))
    }

    /// Finalizes the builder into a full [`MerkleSummary`] bit-identical to
    /// [`merkle_tree_summary_v1`].
    pub fn finalize(mut self) -> Result<MerkleSummary, HashEngineError> {
        let (root_bytes, leaf_count, tree_height) = self.compute_root_bytes()?;
        let leaf_hashes: Vec<String> = self
            .leaves
            .iter()
            .map(|(_, d)| encode_lower_hex(d))
            .collect();
        Ok(MerkleSummary {
            merkle_schema_version: MERKLE_SCHEMA_VERSION.to_string(),
            leaf_count,
            tree_height,
            root: encode_lower_hex(&root_bytes),
            leaf_hashes,
        })
    }
}

/// Builds a Merkle v1 tree from a JSON array of Manifest file entries and returns
/// full tree metadata (`merkle_schema_version`, `leaf_count`, `tree_height`, `root`, `leaf_hashes`).
pub fn merkle_tree_summary_v1(entries_json: &str) -> Result<MerkleSummary, HashEngineError> {
    let value = parse_strict_json(entries_json)?;
    let arr = value.as_array().ok_or_else(|| {
        HashEngineError::InvalidMerkleInput("entries_json must be a JSON array".into())
    })?;

    if arr.is_empty() {
        return Ok(MerkleSummary {
            merkle_schema_version: MERKLE_SCHEMA_VERSION.to_string(),
            leaf_count: 0,
            tree_height: 0,
            root: encode_lower_hex(&compute_empty_root()),
            leaf_hashes: Vec::new(),
        });
    }

    let mut keyed: Vec<(&str, &Value)> = Vec::with_capacity(arr.len());
    for entry in arr {
        let oid = validate_merkle_leaf_entry(entry)?;
        keyed.push((oid, entry));
    }

    // Sort by raw UTF-8 byte order of object_id (docs/06 §4).
    keyed.sort_by(|a, b| a.0.as_bytes().cmp(b.0.as_bytes()));

    // Duplicate object_id is strictly forbidden (docs/06 §3-§4).
    for pair in keyed.windows(2) {
        if pair[0].0 == pair[1].0 {
            return Err(HashEngineError::DuplicateObjectId(pair[0].0.to_string()));
        }
    }

    let level: Vec<[u8; 32]> = if keyed.len() >= PARALLEL_LEAF_THRESHOLD {
        keyed
            .par_iter()
            .map(|(_, entry)| compute_leaf_digest(entry))
            .collect()
    } else {
        keyed
            .iter()
            .map(|(_, entry)| compute_leaf_digest(entry))
            .collect()
    };

    let leaf_hashes: Vec<String> = level.iter().map(|d| encode_lower_hex(d)).collect();
    let leaf_count = level.len();
    let (root_bytes, tree_height) = reduce_merkle_levels(level);

    Ok(MerkleSummary {
        merkle_schema_version: MERKLE_SCHEMA_VERSION.to_string(),
        leaf_count,
        tree_height,
        root: encode_lower_hex(&root_bytes),
        leaf_hashes,
    })
}

/// Computes the Merkle v1 root hex digest for a JSON array of Manifest file entries
/// following `docs/06-merkle-tree-specification.md`.
pub fn merkle_root_v1(entries_json: &str) -> Result<String, HashEngineError> {
    Ok(merkle_tree_summary_v1(entries_json)?.root)
}

fn compute_empty_root_v2() -> [u8; 32] {
    let mut hasher = Sha256::new();
    hasher.update([EMPTY_DOMAIN]);
    hasher.update(EMPTY_MERKLE_V2_LABEL);
    hasher.finalize().into()
}

fn validate_case_shard_ref(value: &Value) -> Result<(&str, u64), HashEngineError> {
    let obj = value.as_object().ok_or_else(|| {
        HashEngineError::InvalidMerkleInput("each CaseShardRef must be a JSON object".into())
    })?;
    if obj.len() != CASE_SHARD_REF_KEYS.len() {
        return Err(HashEngineError::InvalidMerkleInput(format!(
            "CaseShardRef must have exactly {} fields, found {}",
            CASE_SHARD_REF_KEYS.len(),
            obj.len()
        )));
    }
    for key in CASE_SHARD_REF_KEYS {
        if !obj.contains_key(key) {
            return Err(HashEngineError::InvalidMerkleInput(format!(
                "missing required CaseShardRef field '{key}'"
            )));
        }
    }
    let case_id = obj["case_id"]
        .as_str()
        .ok_or_else(|| HashEngineError::InvalidMerkleInput("case_id must be a string".into()))?;
    if case_id.is_empty() {
        return Err(HashEngineError::InvalidMerkleInput(
            "case_id must not be empty".into(),
        ));
    }
    let entry_count = obj["entry_count"].as_u64().ok_or_else(|| {
        HashEngineError::InvalidMerkleInput("entry_count must be a positive safe integer".into())
    })?;
    if entry_count == 0 || entry_count > MAX_SAFE_INTEGER {
        return Err(HashEngineError::InvalidMerkleInput(
            "entry_count must be in [1, 2^53 - 1]".into(),
        ));
    }
    for key in ["case_manifest_digest", "case_merkle_root"] {
        let hex_val = obj[key].as_str().ok_or_else(|| {
            HashEngineError::InvalidMerkleInput(format!("{key} must be a string"))
        })?;
        if !is_lower_hex_sha256(hex_val) {
            return Err(HashEngineError::InvalidMerkleInput(format!(
                "{key} must be 64 lowercase hex characters"
            )));
        }
    }
    Ok((case_id, entry_count))
}

fn compute_shard_leaf_digest(shard_ref: &Value) -> [u8; 32] {
    let canonical = canonical_string_from_value(shard_ref);
    let mut hasher = Sha256::new();
    hasher.update([CASE_SHARD_DOMAIN]);
    hasher.update(canonical.as_bytes());
    hasher.finalize().into()
}

/// Computes raw 32-byte Merkle v2 upper-tree leaf hash (`SHA256(0x03 || JCS(case_shard_ref))`).
pub fn merkle_shard_leaf_hash_v2_bytes(shard_ref_json: &str) -> Result<[u8; 32], HashEngineError> {
    let value = parse_strict_json(shard_ref_json)?;
    validate_case_shard_ref(&value)?;
    Ok(compute_shard_leaf_digest(&value))
}

/// Builds the upper-level Case-Sharded Hierarchical Merkle v2 tree from a JSON array of
/// `CaseShardRef` objects (`{case_id, entry_count, case_manifest_digest, case_merkle_root}`).
pub fn merkle_tree_summary_v2(case_shards_json: &str) -> Result<MerkleV2Summary, HashEngineError> {
    let value = parse_strict_json(case_shards_json)?;
    let arr = value.as_array().ok_or_else(|| {
        HashEngineError::InvalidMerkleInput("case_shards_json must be a JSON array".into())
    })?;

    if arr.is_empty() {
        return Ok(MerkleV2Summary {
            merkle_schema_version: MERKLE_V2_SCHEMA_VERSION.to_string(),
            case_count: 0,
            total_entry_count: 0,
            upper_tree_height: 0,
            root: encode_lower_hex(&compute_empty_root_v2()),
            shard_leaf_hashes: Vec::new(),
        });
    }

    let mut keyed: Vec<(&str, u64, &Value)> = Vec::with_capacity(arr.len());
    let mut total_entry_count: u64 = 0;
    for shard in arr {
        let (cid, count) = validate_case_shard_ref(shard)?;
        total_entry_count = total_entry_count
            .checked_add(count)
            .filter(|&v| v <= MAX_SAFE_INTEGER)
            .ok_or_else(|| {
                HashEngineError::InvalidMerkleInput("total_entry_count exceeds safe integer".into())
            })?;
        keyed.push((cid, count, shard));
    }

    keyed.sort_by(|a, b| a.0.as_bytes().cmp(b.0.as_bytes()));
    for pair in keyed.windows(2) {
        if pair[0].0 == pair[1].0 {
            return Err(HashEngineError::InvalidMerkleInput(format!(
                "duplicate case_id in Merkle v2 shards: {}",
                pair[0].0
            )));
        }
    }

    let level: Vec<[u8; 32]> = keyed
        .iter()
        .map(|(_, _, shard)| compute_shard_leaf_digest(shard))
        .collect();
    let shard_leaf_hashes: Vec<String> = level.iter().map(|d| encode_lower_hex(d)).collect();
    let case_count = level.len();
    let (root_bytes, upper_tree_height) = reduce_merkle_levels(level);

    Ok(MerkleV2Summary {
        merkle_schema_version: MERKLE_V2_SCHEMA_VERSION.to_string(),
        case_count,
        total_entry_count,
        upper_tree_height,
        root: encode_lower_hex(&root_bytes),
        shard_leaf_hashes,
    })
}

/// Computes the Merkle v2 root hex digest from a JSON array of `CaseShardRef` objects.
pub fn merkle_root_v2(case_shards_json: &str) -> Result<String, HashEngineError> {
    Ok(merkle_tree_summary_v2(case_shards_json)?.root)
}

fn decode_hex_32(hex_str: &str) -> Result<[u8; 32], HashEngineError> {
    if !is_lower_hex_sha256(hex_str) {
        return Err(HashEngineError::InvalidMerkleInput(
            "expected 64 lowercase hex characters".into(),
        ));
    }
    let mut out = [0u8; 32];
    let bytes = hex_str.as_bytes();
    for i in 0..32 {
        let hi = match bytes[2 * i] {
            b'0'..=b'9' => bytes[2 * i] - b'0',
            b'a'..=b'f' => bytes[2 * i] - b'a' + 10,
            _ => unreachable!(),
        };
        let lo = match bytes[2 * i + 1] {
            b'0'..=b'9' => bytes[2 * i + 1] - b'0',
            b'a'..=b'f' => bytes[2 * i + 1] - b'a' + 10,
            _ => unreachable!(),
        };
        out[i] = (hi << 4) | lo;
    }
    Ok(out)
}

fn fold_proof_steps(
    mut cur: [u8; 32],
    steps: &[Value],
    mut index: u64,
    mut count: u64,
) -> Result<Option<[u8; 32]>, HashEngineError> {
    if count > MAX_SAFE_INTEGER || index >= count {
        return Ok(None);
    }
    for step in steps {
        let obj = step.as_object().ok_or_else(|| {
            HashEngineError::InvalidMerkleInput("proof step must be a JSON object".into())
        })?;
        let pos = obj.get("position").and_then(Value::as_str).ok_or_else(|| {
            HashEngineError::InvalidMerkleInput("missing proof step position".into())
        })?;
        let sib_hex = obj
            .get("hash")
            .and_then(Value::as_str)
            .ok_or_else(|| HashEngineError::InvalidMerkleInput("missing proof step hash".into()))?;
        let sib = decode_hex_32(sib_hex)?;
        if count <= 1
            || obj.len() != 2
            || (index & 1 == 0) != (pos == "RIGHT")
            || ((index ^ 1) >= count && sib != cur)
        {
            return Ok(None);
        }
        cur = match pos {
            "LEFT" => compute_node_digest(&sib, &cur),
            "RIGHT" => compute_node_digest(&cur, &sib),
            other => {
                return Err(HashEngineError::InvalidMerkleInput(format!(
                    "invalid proof step position '{other}'"
                )))
            }
        };
        index /= 2;
        count = count.div_ceil(2);
    }
    Ok((count == 1).then_some(cur))
}

/// Independently verifies a two-stage Merkle v2 inclusion proof JSON payload
/// (lower case subtree siblings + upper dataset shard siblings) against an
/// expected 32-byte Merkle v2 root.
pub fn verify_merkle_v2_inclusion_proof_bytes(
    proof_json: &str,
    expected_root: &[u8; 32],
) -> Result<bool, HashEngineError> {
    let value = parse_strict_json(proof_json)?;
    let obj = value
        .as_object()
        .ok_or_else(|| HashEngineError::InvalidMerkleInput("proof must be a JSON object".into()))?;
    if obj.get("merkle_schema_version").and_then(Value::as_str) != Some(MERKLE_V2_SCHEMA_VERSION) {
        return Ok(false);
    }
    let entry = obj
        .get("entry")
        .ok_or_else(|| HashEngineError::InvalidMerkleInput("proof missing entry".into()))?;
    let entry_oid = validate_merkle_leaf_entry(entry)?;
    let shard_ref = obj.get("case_shard_ref").ok_or_else(|| {
        HashEngineError::InvalidMerkleInput("proof missing case_shard_ref".into())
    })?;
    let (shard_cid, case_count) = validate_case_shard_ref(shard_ref)?;

    if obj.get("object_id").and_then(Value::as_str) != Some(entry_oid)
        || entry["case_id"].as_str() != Some(shard_cid)
        || value["case_id"].as_str() != Some(shard_cid)
        || value["case_leaf_count"].as_u64() != Some(case_count)
        || obj
            .get("merkle_root")
            .is_some_and(|s| s != &encode_lower_hex(expected_root))
    {
        return Ok(false);
    }

    let computed_leaf = compute_leaf_digest(entry);
    if value["leaf_hash"] != encode_lower_hex(&computed_leaf) {
        return Ok(false);
    }
    let case_siblings = obj
        .get("case_siblings")
        .and_then(Value::as_array)
        .ok_or_else(|| HashEngineError::InvalidMerkleInput("proof missing case_siblings".into()))?;
    let Some(computed_case_root) = fold_proof_steps(
        computed_leaf,
        case_siblings,
        value["leaf_index"].as_u64().unwrap_or(u64::MAX),
        case_count,
    )?
    else {
        return Ok(false);
    };
    if encode_lower_hex(&computed_case_root) != shard_ref["case_merkle_root"].as_str().unwrap_or("")
    {
        return Ok(false);
    }

    let computed_shard_leaf = compute_shard_leaf_digest(shard_ref);
    if value["shard_leaf_hash"] != encode_lower_hex(&computed_shard_leaf) {
        return Ok(false);
    }
    let dataset_siblings = obj
        .get("dataset_siblings")
        .and_then(Value::as_array)
        .ok_or_else(|| {
            HashEngineError::InvalidMerkleInput("proof missing dataset_siblings".into())
        })?;
    let computed_root = fold_proof_steps(
        computed_shard_leaf,
        dataset_siblings,
        value["shard_index"].as_u64().unwrap_or(u64::MAX),
        value["case_shard_count"].as_u64().unwrap_or(0),
    )?;
    Ok(computed_root.as_ref() == Some(expected_root))
}

/// Verifies a two-stage Merkle v2 inclusion proof against a 64-hex expected root.
pub fn verify_merkle_v2_inclusion_proof(
    proof_json: &str,
    expected_root_hex: &str,
) -> Result<bool, HashEngineError> {
    let expected = decode_hex_32(expected_root_hex)?;
    verify_merkle_v2_inclusion_proof_bytes(proof_json, &expected)
}
