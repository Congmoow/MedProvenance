"""Verify frozen v3 vectors without regenerating expected values."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


v = load_module("version_control", HERE.parent.parent / "reference/version_control.py")
old = load_module("legacy_vectors", HERE.parent / "archive-v1/verify_vectors.py")


def load(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))["vectors"]


def main():
    check = old.Checker()
    changes = {x["id"]: x for x in load("changeset-v1-test-vectors.json")}
    records, by_commit = {}, {}
    for vector in load("manifest-v3-test-vectors.json"):
        name, manifest = vector["id"], vector["manifest_object"]
        cs = changes[name]["changeset_object"]
        parent = by_commit.get(manifest["parent_commit_id"])
        restore = by_commit.get(cs["restored_from_commit_id"])
        rebuilt = v.build_commit(manifest["commit_id"], cs, parent, restore)
        check.eq(name + " replayed manifest", rebuilt["manifest"], manifest)
        check.eq(name + " changeset digest", v.digest(cs), changes[name]["expected_changeset_digest"])
        check.eq(name + " changeset binding", manifest["changeset_digest"], changes[name]["expected_changeset_digest"])
        # Independent legacy encoder/algorithm: fixture keys are ASCII; new encoder handles UTF-16 generally.
        check.eq(name + " independent JCS", v.canonical(manifest), old.jcs(manifest))
        check.eq(name + " independent changeset JCS", v.canonical(cs), old.jcs(cs))
        check.eq(name + " manifest digest", hashlib.sha256(old.jcs(manifest)).hexdigest(), vector["expected_manifest_digest"])
        check.eq(name + " independent merkle", old.merkle_root(manifest["files"]).hex(), vector["expected_merkle_root"])
        check.eq(name + " reference merkle", rebuilt["merkle_root"], vector["expected_merkle_root"])
        check.eq(name + " file count", len(manifest["files"]), vector["expected_file_count"])
        for e in manifest["files"]:
            snap = vector["metadata_snapshots"][e["object_id"]]
            check.eq(name + " metadata snapshot", rebuilt["states"][e["object_id"]]["metadata_snapshot"], snap)
            check.eq(name + " metadata digest", old.sha256_hex(old.jcs(snap)), e["metadata_digest"])
        check.eq(name + " full verification", v.verify_commit(rebuilt, vector["expected_manifest_digest"], parent, restore), True)
        records[name] = vector
        by_commit[manifest["commit_id"]] = rebuilt
    check.eq("restore file entries", records["restore"]["manifest_object"]["files"], records["root"]["manifest_object"]["files"])
    check.eq("restore parent is child", records["restore"]["manifest_object"]["parent_commit_id"], records["child"]["manifest_object"]["commit_id"])
    check.eq("restore merkle", records["restore"]["expected_merkle_root"], records["root"]["expected_merkle_root"])
    check.eq("restore identity differs", records["restore"]["expected_manifest_digest"] != records["root"]["expected_manifest_digest"], True)
    for vector in load("commitment-v3-test-vectors.json"):
        obj, encoded = vector["commitment_object"], vector["chain_encoding"]
        check.eq("commitment exact fields", set(obj), {"dataset_id", "dataset_commit_id", "parent_commit_id",
            "manifest_digest", "merkle_root", "file_count", "hash_algorithm", "manifest_schema_version",
            "merkle_schema_version", "canonicalization_scheme", "publisher"})
        check.eq("manifest version", obj["manifest_schema_version"], "3.0")
        check.eq("merkle version", obj["merkle_schema_version"], "1.0")
        check.eq(vector["id"] + " commitment digest", old.sha256_hex(old.jcs(obj)), vector["expected_commitment_digest"])
        for source, target in (("dataset_id", "datasetId"), ("dataset_commit_id", "datasetCommitId"), ("parent_commit_id", "parentCommitId")):
            check.eq(target, encoded[target], old.uuid_to_bytes32(obj[source]) if obj[source] else "0x" + "00" * 32)
        for source, target in (("manifest_digest", "manifestDigest"), ("merkle_root", "merkleRoot")):
            check.eq(target, encoded[target], "0x" + obj[source])
        check.eq("commitmentDigest", encoded["commitmentDigest"], "0x" + vector["expected_commitment_digest"])
        check.eq("fileCount", encoded["fileCount"], obj["file_count"])
        check.eq("manifestSchemaVersion", encoded["manifestSchemaVersion"], 768)
        check.eq("merkleSchemaVersion", encoded["merkleSchemaVersion"], 256)
        check.eq("hashAlgorithmId", encoded["hashAlgorithmId"], "0x" + old.keccak256(b"SHA-256").hex())
        check.eq("canonicalizationSchemeId", encoded["canonicalizationSchemeId"], "0x" + old.keccak256(b"RFC8785-JCS").hex())
        check.eq("publisher", encoded["commitmentPublisher"], obj["publisher"])
        check.eq("frozen manifest", obj["manifest_digest"], records[vector["id"]]["expected_manifest_digest"])
        check.eq("frozen merkle", obj["merkle_root"], records[vector["id"]]["expected_merkle_root"])
        check.eq("frozen count", obj["file_count"], records[vector["id"]]["expected_file_count"])
    root = records["root"]
    for vector in load("subset-manifest-v1-test-vectors.json"):
        obj = vector["subset_manifest_object"]
        check.eq("subset exact fields", set(obj), {"subset_manifest_schema_version", "canonicalization_scheme",
            "dataset_id", "dataset_commit_id", "dataset_manifest_digest", "entries"})
        check.eq("subset digest", old.sha256_hex(old.jcs(obj)), vector["expected_subset_manifest_digest"])
        check.eq("subset parent", obj["dataset_manifest_digest"], root["expected_manifest_digest"])
        check.eq("subset schema", obj["subset_manifest_schema_version"], "1.0")
        check.eq("subset dataset", obj["dataset_id"], root["manifest_object"]["dataset_id"])
        check.eq("subset commit", obj["dataset_commit_id"], root["manifest_object"]["commit_id"])
        sources = {e["object_id"]: e for e in root["manifest_object"]["files"]}
        for e in obj["entries"]:
            check.eq("subset entry copied", e, sources[e["object_id"]])
    print(f"Manifest v3 / Changeset v1: {check.checks} checks, {len(check.failures)} failures")
    for failure in check.failures:
        print(failure)
    return bool(check.failures)


if __name__ == "__main__":
    sys.exit(main())
