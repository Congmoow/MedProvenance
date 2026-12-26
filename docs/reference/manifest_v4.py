"""Executable reference implementation for Case-Sharded Manifest v4 & Merkle v2 (D-091).

Standard-library reference matching docs/03-data-model-and-version-specification.md §6/§8/§9
and docs/06-merkle-tree-specification.md (Merkle v2).

Key properties:
- Content-addressed CaseShard v1 blobs (per case_id, commit-independent) enable O(Δ_cases + log C)
  updates with true structural sharing across commits, deletions, middle insertions, and restores.
- Two-level Merkle v2 tree with explicit domain separation:
  * 0x00: entry leaf hash        SHA256(0x00 || JCS(entry))
  * 0x01: internal node hash     SHA256(0x01 || left_32B || right_32B)
  * 0x02: empty dataset root     SHA256(0x02 || UTF8("MVM-MERKLE-V2-EMPTY"))
  * 0x03: upper case-shard leaf  SHA256(0x03 || JCS(case_shard_ref))
- Two-stage inclusion proof (lower case siblings + upper dataset siblings) verifies any single
  object or full case directly against the on-chain Merkle v2 root without full-dataset download.
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
import hashlib
import uuid

from version_control import ContractError, canonical, digest, require, valid_hash, valid_uuid

MANIFEST_V4_SCHEMA_VERSION = "4.0"
CASE_SHARD_V1_SCHEMA_VERSION = "1.0"
MERKLE_V2_SCHEMA_VERSION = "2.0"

LEAF_DOMAIN = b"\x00"
NODE_DOMAIN = b"\x01"
EMPTY_DOMAIN = b"\x02"
CASE_SHARD_DOMAIN = b"\x03"
EMPTY_MERKLE_V2_LABEL = b"MVM-MERKLE-V2-EMPTY"

MANIFEST_SCHEMA_V4_UINT16 = 0x0400  # 1024
MERKLE_SCHEMA_V2_UINT16 = 0x0200    # 512

HASH_ALGORITHM_SHA256_ID = "0xa43c6e9e5e4663c93fbf7aac5f84be0879b278e0ceb5bc67aed93230075257aa"
CANONICALIZATION_RFC8785_JCS_ID = "0xc096a9253eefaa488186a87da0d65d45bef954bfb5ff31b94af44e975332cbaf"

ENTRY_KEYS = {
    "object_id",
    "case_id",
    "role",
    "format",
    "relative_path",
    "size_bytes",
    "sha256",
    "metadata_digest",
    "semantic_metadata_digest",
}
CASE_SHARD_REF_KEYS = {"case_id", "entry_count", "case_manifest_digest", "case_merkle_root"}


def validate_manifest_entry(entry: dict) -> None:
    require(isinstance(entry, dict) and set(entry) == ENTRY_KEYS, "INVALID_MANIFEST_ENTRY")
    valid_uuid(entry["object_id"])
    require(isinstance(entry["case_id"], str) and bool(entry["case_id"]), "INVALID_CASE")
    require(entry["role"] in {"image", "annotation", "metadata", "other"}, "INVALID_ROLE")
    require(entry["format"] in {"DICOM", "NIfTI", "JSON", "CSV", "PNG", "OTHER"}, "INVALID_FORMAT")
    require(isinstance(entry["relative_path"], str) and bool(entry["relative_path"]), "INVALID_PATH")
    require(type(entry["size_bytes"]) is int and 0 <= entry["size_bytes"] <= 2**53 - 1, "INVALID_SIZE")
    valid_hash(entry["sha256"])
    valid_hash(entry["metadata_digest"])
    sem = entry["semantic_metadata_digest"]
    if entry["format"] in {"DICOM", "NIfTI"}:
        valid_hash(sem)
    else:
        require(sem is None, "INVALID_SEMANTIC_DIGEST")


def merkle_leaf_hash_bytes(entry: dict) -> bytes:
    validate_manifest_entry(entry)
    return hashlib.sha256(LEAF_DOMAIN + canonical(entry)).digest()


def merkle_shard_leaf_hash_bytes(shard_ref: dict) -> bytes:
    require(isinstance(shard_ref, dict) and set(shard_ref) == CASE_SHARD_REF_KEYS, "INVALID_CASE_SHARD_REF")
    require(isinstance(shard_ref["case_id"], str) and bool(shard_ref["case_id"]), "INVALID_CASE")
    require(type(shard_ref["entry_count"]) is int and 1 <= shard_ref["entry_count"] <= 2**53 - 1, "INVALID_ENTRY_COUNT")
    valid_hash(shard_ref["case_manifest_digest"])
    valid_hash(shard_ref["case_merkle_root"])
    return hashlib.sha256(CASE_SHARD_DOMAIN + canonical(shard_ref)).digest()


def merkle_empty_v2_root_bytes() -> bytes:
    return hashlib.sha256(EMPTY_DOMAIN + EMPTY_MERKLE_V2_LABEL).digest()


def _node_hash(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(NODE_DOMAIN + left + right).digest()


def _build_binary_tree_levels(leaves: list[bytes]) -> list[list[bytes]]:
    if not leaves:
        return []
    levels: list[list[bytes]] = [list(leaves)]
    current = list(leaves)
    while len(current) > 1:
        padded = list(current)
        if len(padded) % 2 == 1:
            padded.append(padded[-1])
        next_level = [_node_hash(padded[i], padded[i + 1]) for i in range(0, len(padded), 2)]
        levels.append(next_level)
        current = next_level
    return levels


def _extract_proof_steps(levels: list[list[bytes]], leaf_index: int) -> list[dict]:
    require(bool(levels) and 0 <= leaf_index < len(levels[0]), "INVALID_LEAF_INDEX")
    steps: list[dict] = []
    idx = leaf_index
    for level in levels[:-1]:
        if idx % 2 == 0:
            sibling_idx = idx + 1 if idx + 1 < len(level) else idx
            steps.append({"position": "RIGHT", "hash": level[sibling_idx].hex()})
        else:
            steps.append({"position": "LEFT", "hash": level[idx - 1].hex()})
        idx //= 2
    return steps


def _fold_proof_steps(start_hash: bytes, steps: list[dict]) -> bytes:
    cur = start_hash
    for step in steps:
        pos = step["position"]
        valid_hash(step["hash"])
        sib = bytes.fromhex(step["hash"])
        if pos == "LEFT":
            cur = _node_hash(sib, cur)
        elif pos == "RIGHT":
            cur = _node_hash(cur, sib)
        else:
            raise ContractError("INVALID_PROOF_POSITION")
    return cur


def build_case_shard_v1(case_id: str, entries: list[dict]) -> dict:
    """Builds an immutable CaseShard v1 object, its digest, and its Merkle subtree."""
    require(isinstance(case_id, str) and bool(case_id), "INVALID_CASE")
    require(isinstance(entries, list) and len(entries) >= 1, "EMPTY_CASE_SHARD")
    copied = [deepcopy(e) for e in entries]
    for e in copied:
        validate_manifest_entry(e)
        require(e["case_id"] == case_id, "CASE_ID_MISMATCH")
    sorted_entries = sorted(copied, key=lambda e: e["object_id"].encode("utf-8"))
    for i in range(1, len(sorted_entries)):
        require(sorted_entries[i]["object_id"] != sorted_entries[i - 1]["object_id"], "DUPLICATE_OBJECT_ID")
    paths = [e["relative_path"] for e in sorted_entries]
    require(len(paths) == len(set(paths)), "DUPLICATE_RELATIVE_PATH")

    shard_obj = {
        "case_shard_schema_version": CASE_SHARD_V1_SCHEMA_VERSION,
        "merkle_schema_version": MERKLE_V2_SCHEMA_VERSION,
        "canonicalization_scheme": "RFC8785-JCS",
        "hash_algorithm": "SHA-256",
        "case_id": case_id,
        "entry_count": len(sorted_entries),
        "entries": sorted_entries,
    }
    shard_digest = digest(shard_obj)
    leaf_bytes = [merkle_leaf_hash_bytes(e) for e in sorted_entries]
    levels = _build_binary_tree_levels(leaf_bytes)
    case_root = levels[-1][0].hex()
    shard_ref = {
        "case_id": case_id,
        "entry_count": len(sorted_entries),
        "case_manifest_digest": shard_digest,
        "case_merkle_root": case_root,
    }
    return {
        "shard_object": shard_obj,
        "shard_ref": shard_ref,
        "case_manifest_digest": shard_digest,
        "case_merkle_root": case_root,
        "leaf_hashes": [b.hex() for b in leaf_bytes],
        "tree_height": len(levels),
    }


def compute_merkle_v2_from_shard_refs(shard_refs: list[dict]) -> dict:
    """Computes the upper Merkle v2 dataset tree from CaseShardRef records."""
    if not shard_refs:
        return {
            "merkle_schema_version": MERKLE_V2_SCHEMA_VERSION,
            "case_count": 0,
            "total_entry_count": 0,
            "upper_tree_height": 0,
            "root": merkle_empty_v2_root_bytes().hex(),
            "shard_leaf_hashes": [],
        }
    sorted_refs = sorted((deepcopy(r) for r in shard_refs), key=lambda r: r["case_id"].encode("utf-8"))
    for i in range(1, len(sorted_refs)):
        require(sorted_refs[i]["case_id"] != sorted_refs[i - 1]["case_id"], "DUPLICATE_CASE_ID")
    shard_leaves = [merkle_shard_leaf_hash_bytes(r) for r in sorted_refs]
    levels = _build_binary_tree_levels(shard_leaves)
    return {
        "merkle_schema_version": MERKLE_V2_SCHEMA_VERSION,
        "case_count": len(sorted_refs),
        "total_entry_count": sum(r["entry_count"] for r in sorted_refs),
        "upper_tree_height": len(levels),
        "root": levels[-1][0].hex(),
        "shard_leaf_hashes": [b.hex() for b in shard_leaves],
    }


def build_manifest_v4(
    *,
    dataset_id: str,
    commit_id: str,
    parent_commit_id: str | None,
    parent_manifest_digest: str | None,
    changeset_digest: str,
    entries: list[dict],
    reusable_shards: dict[str, dict] | None = None,
) -> dict:
    """Builds Manifest v4 + CaseShard v1 blobs + Merkle v2 root.

    When `reusable_shards` maps unchanged `case_id -> prior build_case_shard_v1(...)`,
    those shards are structurally reused with zero re-hashing if their entries are identical.
    """
    valid_uuid(dataset_id)
    valid_uuid(commit_id)
    require((parent_commit_id is None) == (parent_manifest_digest is None), "INVALID_PARENT_PAIR")
    if parent_commit_id is not None:
        valid_uuid(parent_commit_id)
        valid_hash(parent_manifest_digest)
    valid_hash(changeset_digest)

    seen_oids: set[str] = set()
    seen_paths: set[str] = set()
    by_case: dict[str, list[dict]] = defaultdict(list)
    for e in entries:
        validate_manifest_entry(e)
        require(e["object_id"] not in seen_oids, "DUPLICATE_OBJECT_ID")
        require(e["relative_path"] not in seen_paths, "DUPLICATE_RELATIVE_PATH")
        seen_oids.add(e["object_id"])
        seen_paths.add(e["relative_path"])
        by_case[e["case_id"]].append(e)

    sorted_case_ids = sorted(by_case.keys(), key=lambda c: c.encode("utf-8"))
    case_shards_map: dict[str, dict] = {}
    shard_refs: list[dict] = []
    reused_case_ids: list[str] = []
    recomputed_case_ids: list[str] = []

    for cid in sorted_case_ids:
        sorted_case_entries = sorted(by_case[cid], key=lambda e: e["object_id"].encode("utf-8"))
        prior = reusable_shards.get(cid) if reusable_shards else None
        if prior is not None and prior["shard_object"]["entries"] == sorted_case_entries:
            built = deepcopy(prior)
            reused_case_ids.append(cid)
        else:
            built = build_case_shard_v1(cid, sorted_case_entries)
            recomputed_case_ids.append(cid)
        case_shards_map[cid] = built
        shard_refs.append(built["shard_ref"])

    merkle_summary = compute_merkle_v2_from_shard_refs(shard_refs)
    manifest_obj = {
        "manifest_schema_version": MANIFEST_V4_SCHEMA_VERSION,
        "merkle_schema_version": MERKLE_V2_SCHEMA_VERSION,
        "canonicalization_scheme": "RFC8785-JCS",
        "dataset_id": dataset_id,
        "commit_id": commit_id,
        "parent_commit_id": parent_commit_id,
        "parent_manifest_digest": parent_manifest_digest,
        "changeset_digest": changeset_digest,
        "hash_algorithm": "SHA-256",
        "total_entry_count": len(entries),
        "case_shards": shard_refs,
    }
    return {
        "manifest_object": manifest_obj,
        "manifest_digest": digest(manifest_obj),
        "merkle_summary": merkle_summary,
        "merkle_root": merkle_summary["root"],
        "case_shards": case_shards_map,
        "reused_case_ids": reused_case_ids,
        "recomputed_case_ids": recomputed_case_ids,
    }


def generate_merkle_v2_inclusion_proof(built_v4: dict, target_object_id: str) -> dict:
    """Generates a two-stage Merkle v2 inclusion proof (lower case tree + upper dataset tree)."""
    shard_refs = built_v4["manifest_object"]["case_shards"]
    upper_leaves = [merkle_shard_leaf_hash_bytes(r) for r in shard_refs]
    upper_levels = _build_binary_tree_levels(upper_leaves)

    for shard_idx, ref in enumerate(shard_refs):
        cid = ref["case_id"]
        entries = built_v4["case_shards"][cid]["shard_object"]["entries"]
        for leaf_idx, entry in enumerate(entries):
            if entry["object_id"] == target_object_id:
                lower_leaves = [merkle_leaf_hash_bytes(e) for e in entries]
                lower_levels = _build_binary_tree_levels(lower_leaves)
                return {
                    "merkle_schema_version": MERKLE_V2_SCHEMA_VERSION,
                    "object_id": target_object_id,
                    "case_id": cid,
                    "leaf_index": leaf_idx,
                    "case_leaf_count": len(entries),
                    "leaf_hash": lower_leaves[leaf_idx].hex(),
                    "entry": deepcopy(entry),
                    "case_siblings": _extract_proof_steps(lower_levels, leaf_idx),
                    "case_shard_ref": deepcopy(ref),
                    "shard_index": shard_idx,
                    "case_shard_count": len(shard_refs),
                    "shard_leaf_hash": upper_leaves[shard_idx].hex(),
                    "dataset_siblings": _extract_proof_steps(upper_levels, shard_idx),
                    "merkle_root": built_v4["merkle_root"],
                }
    raise ContractError("OBJECT_NOT_IN_MANIFEST")


def verify_merkle_v2_inclusion_proof(proof: dict, expected_merkle_root: str) -> bool:
    """Independently verifies a two-stage Merkle v2 inclusion proof against an expected root."""
    try:
        if proof.get("merkle_schema_version") != MERKLE_V2_SCHEMA_VERSION:
            return False
        valid_hash(expected_merkle_root)
        entry = proof["entry"]
        ref = proof["case_shard_ref"]
        if entry["object_id"] != proof["object_id"] or entry["case_id"] != ref["case_id"]:
            return False
        computed_leaf = merkle_leaf_hash_bytes(entry)
        if computed_leaf.hex() != proof["leaf_hash"]:
            return False
        computed_case_root = _fold_proof_steps(computed_leaf, proof["case_siblings"])
        if computed_case_root.hex() != ref["case_merkle_root"]:
            return False
        computed_shard_leaf = merkle_shard_leaf_hash_bytes(ref)
        if computed_shard_leaf.hex() != proof["shard_leaf_hash"]:
            return False
        computed_root = _fold_proof_steps(computed_shard_leaf, proof["dataset_siblings"])
        return computed_root.hex() == expected_merkle_root
    except Exception:
        return False


def uuid_to_bytes32(value: str | None) -> str:
    if value is None:
        return "0x" + ("00" * 32)
    valid_uuid(value)
    return "0x" + ("00" * 16) + uuid.UUID(value).hex


def build_release_commitment_v4(
    *,
    dataset_id: str,
    dataset_commit_id: str,
    parent_commit_id: str | None,
    manifest_digest: str,
    merkle_root: str,
    file_count: int,
    publisher: str,
) -> dict:
    """Builds ReleaseCommitment JSON and on-chain AnchorRegistry v4/v2 encoding."""
    valid_uuid(dataset_id)
    valid_uuid(dataset_commit_id)
    if parent_commit_id is not None:
        valid_uuid(parent_commit_id)
    valid_hash(manifest_digest)
    valid_hash(merkle_root)
    pub = publisher.lower()
    require(len(pub) == 42 and pub.startswith("0x"), "INVALID_PUBLISHER")

    commitment_obj = {
        "dataset_id": dataset_id,
        "dataset_commit_id": dataset_commit_id,
        "parent_commit_id": parent_commit_id,
        "manifest_digest": manifest_digest,
        "merkle_root": merkle_root,
        "file_count": file_count,
        "hash_algorithm": "SHA-256",
        "manifest_schema_version": MANIFEST_V4_SCHEMA_VERSION,
        "merkle_schema_version": MERKLE_V2_SCHEMA_VERSION,
        "canonicalization_scheme": "RFC8785-JCS",
        "publisher": pub,
    }
    commitment_digest = digest(commitment_obj)
    chain_encoding = {
        "datasetId": uuid_to_bytes32(dataset_id),
        "datasetCommitId": uuid_to_bytes32(dataset_commit_id),
        "parentCommitId": uuid_to_bytes32(parent_commit_id),
        "manifestDigest": "0x" + manifest_digest,
        "merkleRoot": "0x" + merkle_root,
        "commitmentDigest": "0x" + commitment_digest,
        "fileCount": file_count,
        "hashAlgorithmId": HASH_ALGORITHM_SHA256_ID,
        "manifestSchemaVersion": MANIFEST_SCHEMA_V4_UINT16,
        "merkleSchemaVersion": MERKLE_SCHEMA_V2_UINT16,
        "canonicalizationSchemeId": CANONICALIZATION_RFC8785_JCS_ID,
        "commitmentPublisher": pub,
    }
    return {
        "commitment_object": commitment_obj,
        "expected_commitment_digest": commitment_digest,
        "chain_encoding": chain_encoding,
    }
