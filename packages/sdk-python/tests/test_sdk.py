"""Unit tests for ProofCarryingDataset streaming SHA-256 verification."""

import hashlib
from pathlib import Path

import pytest

from medprovenance_sdk import IntegrityMismatchError, ProofCarryingDataset, ProofCarryingEntry


def test_proof_carrying_dataset_verifies_and_detects_tamper(tmp_path: Path) -> None:
    payload = b"synthetic-dicom-bytes"
    file_path = tmp_path / "case001.dcm"
    file_path.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()

    entry = ProofCarryingEntry(
        object_id="018f2b1c-0000-7000-8000-000000000001",
        case_id="CASE-001",
        relative_path="cases/CASE-001/case001.dcm",
        expected_sha256=digest,
        local_path=file_path,
    )
    ds = ProofCarryingDataset("commit-1", "a" * 64, "b" * 64, [entry])
    assert len(ds) == 1
    got_entry, got_bytes = ds[0]
    assert got_entry.object_id == entry.object_id
    assert got_bytes == payload

    file_path.write_bytes(b"tampered-dicom-bytes")
    with pytest.raises(IntegrityMismatchError):
        _ = ds[0]
