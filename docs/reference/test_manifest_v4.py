"""Unit tests for Case-Sharded Manifest v4 & Merkle v2 (D-091)."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import manifest_v4 as m4
from version_control import ContractError, digest


def make_entry(oid: str, case_id: str, rel_path: str, role: str = "image", fmt: str = "DICOM", content: str = "x"):
    file_sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
    meta_sha = hashlib.sha256(f"meta:{oid}:{content}".encode("utf-8")).hexdigest()
    sem_sha = hashlib.sha256(f"sem:{oid}".encode("utf-8")).hexdigest() if fmt in {"DICOM", "NIfTI"} else None
    return {
        "object_id": oid,
        "case_id": case_id,
        "role": role,
        "format": fmt,
        "relative_path": rel_path,
        "size_bytes": len(content),
        "sha256": file_sha,
        "metadata_digest": meta_sha,
        "semantic_metadata_digest": sem_sha,
    }


DS = "018f2b1c-0000-7000-8000-000000000001"
C1 = "018f2b1c-0000-7000-8000-0000000000c1"
C2 = "018f2b1c-0000-7000-8000-0000000000c2"
C3 = "018f2b1c-0000-7000-8000-0000000000c3"
C4 = "018f2b1c-0000-7000-8000-0000000000c4"
CS_D = "a" * 64


class ManifestV4Tests(unittest.TestCase):
    def test_empty_dataset_root_domain_separation(self):
        empty = m4.build_manifest_v4(
            dataset_id=DS, commit_id=C1, parent_commit_id=None,
            parent_manifest_digest=None, changeset_digest=CS_D, entries=[],
        )
        expected_empty_root = hashlib.sha256(b"\x02MVM-MERKLE-V2-EMPTY").hexdigest()
        self.assertEqual(empty["merkle_root"], expected_empty_root)
        self.assertEqual(empty["manifest_object"]["total_entry_count"], 0)
        self.assertEqual(empty["manifest_object"]["case_shards"], [])
        self.assertNotEqual(
            expected_empty_root,
            hashlib.sha256(b"\x02MVM-MERKLE-V1-EMPTY").hexdigest(),
        )

    def test_structural_sharing_on_edit_and_delete(self):
        e1 = make_entry("018f2b1c-0000-7000-8000-000000000101", "CASE-0001", "c1/a.dcm", content="v1")
        e2 = make_entry("018f2b1c-0000-7000-8000-000000000102", "CASE-0001", "c1/b.dcm", content="v1b")
        e3 = make_entry("018f2b1c-0000-7000-8000-000000000201", "CASE-0002", "c2/a.dcm", content="c2v1")
        e4 = make_entry("018f2b1c-0000-7000-8000-000000000301", "CASE-0003", "c3/a.nii.gz", role="annotation", fmt="NIfTI", content="c3v1")

        root = m4.build_manifest_v4(
            dataset_id=DS, commit_id=C1, parent_commit_id=None,
            parent_manifest_digest=None, changeset_digest=CS_D,
            entries=[e4, e2, e3, e1],  # intentionally unsorted input
        )
        self.assertEqual(
            [s["case_id"] for s in root["manifest_object"]["case_shards"]],
            ["CASE-0001", "CASE-0002", "CASE-0003"],
        )

        # Edit only CASE-0001; CASE-0002 and CASE-0003 must be structurally reused unchanged
        e1_v2 = make_entry("018f2b1c-0000-7000-8000-000000000101", "CASE-0001", "c1/a.dcm", content="v2")
        child = m4.build_manifest_v4(
            dataset_id=DS, commit_id=C2, parent_commit_id=C1,
            parent_manifest_digest=root["manifest_digest"], changeset_digest="b" * 64,
            entries=[e1_v2, e2, e3, e4],
            reusable_shards=root["case_shards"],
        )
        self.assertEqual(child["reused_case_ids"], ["CASE-0002", "CASE-0003"])
        self.assertEqual(child["recomputed_case_ids"], ["CASE-0001"])

        # Full cold rebuild of child MUST match incremental shard reuse bit-for-bit
        child_full = m4.build_manifest_v4(
            dataset_id=DS, commit_id=C2, parent_commit_id=C1,
            parent_manifest_digest=root["manifest_digest"], changeset_digest="b" * 64,
            entries=[e1_v2, e2, e3, e4],
        )
        self.assertEqual(child["manifest_digest"], child_full["manifest_digest"])
        self.assertEqual(child["merkle_root"], child_full["merkle_root"])

        # Delete CASE-0002 entirely (middle deletion!): CASE-0001 and CASE-0003 stay bit-for-bit reused!
        deleted = m4.build_manifest_v4(
            dataset_id=DS, commit_id=C3, parent_commit_id=C2,
            parent_manifest_digest=child["manifest_digest"], changeset_digest="c" * 64,
            entries=[e1_v2, e2, e4],
            reusable_shards=child["case_shards"],
        )
        self.assertEqual(deleted["reused_case_ids"], ["CASE-0001", "CASE-0003"])
        self.assertEqual(deleted["recomputed_case_ids"], [])

    def test_restore_preserves_shards_and_merkle_root_but_recomputes_manifest_digest(self):
        e1 = make_entry("018f2b1c-0000-7000-8000-000000000101", "CASE-0001", "c1/a.dcm", content="v1")
        e2 = make_entry("018f2b1c-0000-7000-8000-000000000201", "CASE-0002", "c2/a.dcm", content="v1")
        root = m4.build_manifest_v4(
            dataset_id=DS, commit_id=C1, parent_commit_id=None,
            parent_manifest_digest=None, changeset_digest="1" * 64, entries=[e1, e2],
        )
        child = m4.build_manifest_v4(
            dataset_id=DS, commit_id=C2, parent_commit_id=C1,
            parent_manifest_digest=root["manifest_digest"], changeset_digest="2" * 64, entries=[e1],
        )
        restore = m4.build_manifest_v4(
            dataset_id=DS, commit_id=C3, parent_commit_id=C2,
            parent_manifest_digest=child["manifest_digest"], changeset_digest="3" * 64, entries=[e1, e2],
        )
        self.assertEqual(restore["manifest_object"]["case_shards"], root["manifest_object"]["case_shards"])
        self.assertEqual(restore["merkle_root"], root["merkle_root"])
        self.assertNotEqual(restore["manifest_digest"], root["manifest_digest"])

    def test_two_stage_merkle_v2_inclusion_proof_and_tamper_detection(self):
        entries = [
            make_entry(f"018f2b1c-0000-7000-8000-000000000{c}{i:02d}", f"CASE-000{c}", f"c{c}/{i}.dcm", content=f"{c}-{i}")
            for c in range(1, 6)
            for i in range(1, c + 1)
        ]
        built = m4.build_manifest_v4(
            dataset_id=DS, commit_id=C1, parent_commit_id=None,
            parent_manifest_digest=None, changeset_digest=CS_D, entries=entries,
        )
        for e in entries:
            proof = m4.generate_merkle_v2_inclusion_proof(built, e["object_id"])
            self.assertTrue(m4.verify_merkle_v2_inclusion_proof(proof, built["merkle_root"]))
            # Tamper entry sha256 -> must fail
            bad = deepcopy(proof)
            bad["entry"]["size_bytes"] += 1
            self.assertFalse(m4.verify_merkle_v2_inclusion_proof(bad, built["merkle_root"]))
            # Tamper shard ref entry_count -> must fail
            bad2 = deepcopy(proof)
            bad2["case_shard_ref"]["entry_count"] += 1
            self.assertFalse(m4.verify_merkle_v2_inclusion_proof(bad2, built["merkle_root"]))
            # Tamper upper sibling -> must fail
            if proof["dataset_siblings"]:
                bad3 = deepcopy(proof)
                h = bad3["dataset_siblings"][0]["hash"]
                bad3["dataset_siblings"][0]["hash"] = ("0" if h[0] != "0" else "1") + h[1:]
                self.assertFalse(m4.verify_merkle_v2_inclusion_proof(bad3, built["merkle_root"]))

    def test_rejects_cross_shard_duplicates(self):
        e1 = make_entry("018f2b1c-0000-7000-8000-000000000101", "CASE-0001", "same.dcm")
        e2 = make_entry("018f2b1c-0000-7000-8000-000000000101", "CASE-0002", "other.dcm")
        with self.assertRaises(ContractError):
            m4.build_manifest_v4(
                dataset_id=DS, commit_id=C1, parent_commit_id=None,
                parent_manifest_digest=None, changeset_digest=CS_D, entries=[e1, e2],
            )
        e3 = make_entry("018f2b1c-0000-7000-8000-000000000102", "CASE-0002", "same.dcm")
        with self.assertRaises(ContractError):
            m4.build_manifest_v4(
                dataset_id=DS, commit_id=C1, parent_commit_id=None,
                parent_manifest_digest=None, changeset_digest=CS_D, entries=[e1, e3],
            )

    def test_release_commitment_v4_chain_encoding(self):
        c = m4.build_release_commitment_v4(
            dataset_id=DS, dataset_commit_id=C1, parent_commit_id=None,
            manifest_digest="1" * 64, merkle_root="2" * 64, file_count=100633,
            publisher="0x5F3A9C2D1E8B7A6C4D5E6F708192A3B4C5D6E7F8",
        )
        self.assertEqual(c["commitment_object"]["manifest_schema_version"], "4.0")
        self.assertEqual(c["commitment_object"]["merkle_schema_version"], "2.0")
        self.assertEqual(c["chain_encoding"]["manifestSchemaVersion"], 1024)
        self.assertEqual(c["chain_encoding"]["merkleSchemaVersion"], 512)
        self.assertEqual(c["expected_commitment_digest"], digest(c["commitment_object"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
