"""Read-only verifier for docs/fixtures/archive-v4/ (Manifest v4 / CaseShard v1 / Merkle v2 / Commitment v4).

Never modifies or regenerates expected digests.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "reference"))

import manifest_v4 as m4
from version_control import digest


def main():
    checks = 0
    m_doc = json.loads((HERE / "manifest-v4-test-vectors.json").read_text(encoding="utf-8"))
    k_doc = json.loads((HERE / "merkle-v2-test-vectors.json").read_text(encoding="utf-8"))
    c_doc = json.loads((HERE / "commitment-v4-test-vectors.json").read_text(encoding="utf-8"))

    by_id = {}
    for vec in m_doc["vectors"]:
        mo = vec["manifest_object"]
        all_entries = []
        for cid, shard_obj in vec["case_shard_objects"].items():
            assert shard_obj["case_id"] == cid
            assert digest(shard_obj) == next(
                r["case_manifest_digest"] for r in mo["case_shards"] if r["case_id"] == cid
            ), f"shard digest mismatch in {vec['id']}/{cid}"
            checks += 1
            all_entries.extend(shard_obj["entries"])

        rebuilt = m4.build_manifest_v4(
            dataset_id=mo["dataset_id"],
            commit_id=mo["commit_id"],
            parent_commit_id=mo["parent_commit_id"],
            parent_manifest_digest=mo["parent_manifest_digest"],
            changeset_digest=mo["changeset_digest"],
            entries=all_entries,
        )
        assert rebuilt["manifest_object"] == mo, f"manifest_object mismatch in {vec['id']}"
        assert rebuilt["manifest_digest"] == vec["expected_manifest_digest"], f"manifest_digest mismatch in {vec['id']}"
        assert rebuilt["merkle_root"] == vec["expected_merkle_root"], f"merkle_root mismatch in {vec['id']}"
        checks += 3
        by_id[vec["id"]] = rebuilt

    # Structural sharing & restore invariants across vector chain
    root_shards = {r["case_id"]: r for r in by_id["root"]["manifest_object"]["case_shards"]}
    child_shards = {r["case_id"]: r for r in by_id["child"]["manifest_object"]["case_shards"]}
    del_shards = {r["case_id"]: r for r in by_id["delete_case"]["manifest_object"]["case_shards"]}
    assert child_shards["CASE-0002"] == root_shards["CASE-0002"], "unchanged CASE-0002 shard must be bit-for-bit identical"
    assert del_shards["CASE-0001"] == child_shards["CASE-0001"], "CASE-0001 shard must be untouched after deleting CASE-0002"
    assert by_id["restore"]["manifest_object"]["case_shards"] == by_id["root"]["manifest_object"]["case_shards"]
    assert by_id["restore"]["merkle_root"] == by_id["root"]["merkle_root"]
    assert by_id["restore"]["manifest_digest"] != by_id["root"]["manifest_digest"]
    checks += 5

    # Merkle v2 vectors & two-stage inclusion proofs
    for vec in k_doc["vectors"]:
        summary = m4.compute_merkle_v2_from_shard_refs(vec["case_shards"])
        assert summary["root"] == vec["expected_merkle_root"], f"merkle v2 root mismatch in {vec['id']}"
        assert summary["shard_leaf_hashes"] == vec["expected_shard_leaf_hashes"]
        checks += 2
        for proof in vec.get("inclusion_proofs", []):
            assert m4.verify_merkle_v2_inclusion_proof(proof, vec["expected_merkle_root"]), (
                f"inclusion proof failed for {vec['id']}/{proof['object_id']}"
            )
            checks += 1

    # ReleaseCommitment v4 vectors
    for vec in c_doc["vectors"]:
        co = vec["commitment_object"]
        rebuilt = m4.build_release_commitment_v4(
            dataset_id=co["dataset_id"],
            dataset_commit_id=co["dataset_commit_id"],
            parent_commit_id=co["parent_commit_id"],
            manifest_digest=co["manifest_digest"],
            merkle_root=co["merkle_root"],
            file_count=co["file_count"],
            publisher=co["publisher"],
        )
        assert rebuilt["commitment_object"] == co
        assert rebuilt["expected_commitment_digest"] == vec["expected_commitment_digest"]
        assert rebuilt["chain_encoding"] == vec["chain_encoding"]
        checks += 3

    print(f"Manifest v4 / CaseShard v1 / Merkle v2 / Commitment v4: {checks} checks, 0 failures")


if __name__ == "__main__":
    main()
