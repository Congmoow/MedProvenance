"""Zero-trust streaming SHA-256 dataset wrapper bound to a frozen Commit/Subset Manifest."""

from __future__ import annotations

import hashlib
import io
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path


class IntegrityMismatchError(ValueError):
    """Raised when file bytes fail SHA-256 verification against the frozen manifest."""


@dataclass(frozen=True)
class ProofCarryingEntry:
    object_id: str
    case_id: str
    relative_path: str
    expected_sha256: str
    local_path: Path


def sha256_file(path: Path, chunk_size: int = 65536) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as fp:
        while chunk := fp.read(chunk_size):
            hasher.update(chunk)
    return hasher.hexdigest()


class ProofCarryingDataset:
    """Minimal PyTorch/MONAI-compatible sequence verifying SHA-256 on every read."""

    def __init__(
        self,
        commit_id: str,
        manifest_digest: str,
        subset_manifest_digest: str,
        entries: Sequence[ProofCarryingEntry],
    ) -> None:
        self.commit_id = commit_id
        self.manifest_digest = manifest_digest
        self.subset_manifest_digest = subset_manifest_digest
        self._entries = tuple(entries)

    def __len__(self) -> int:
        return len(self._entries)

    def __getitem__(self, index: int) -> tuple[ProofCarryingEntry, bytes]:
        entry = self._entries[index]
        hasher = hashlib.sha256()
        payload = io.BytesIO()
        with entry.local_path.open("rb") as fp:
            while chunk := fp.read(65536):
                hasher.update(chunk)
                payload.write(chunk)
        actual = hasher.hexdigest()
        if actual != entry.expected_sha256:
            raise IntegrityMismatchError(
                f"SHA-256 mismatch for object {entry.object_id}: "
                f"expected {entry.expected_sha256}, got {actual}"
            )
        return entry, payload.getvalue()
