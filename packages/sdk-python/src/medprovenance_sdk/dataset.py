"""Zero-trust streaming SHA-256 dataset wrapper bound to a frozen Commit/Subset Manifest."""

from __future__ import annotations

import hashlib
import io
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .native import configured_engine


class IntegrityMismatchError(ValueError):
    """Raised when file bytes fail SHA-256 verification against the frozen manifest."""


@dataclass(frozen=True)
class ProofCarryingEntry:
    object_id: str
    case_id: str
    relative_path: str
    expected_sha256: str
    local_path: Path


def _local_path(path: Path) -> Path:
    if os.name != "nt":
        return path
    name = os.path.abspath(path)
    if len(name) < 248 or name.startswith(("\\\\?\\", "\\\\.\\")):
        return path
    if name.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + name[2:])
    return Path("\\\\?\\" + name)


def sha256_file(path: Path, chunk_size: int = 65536) -> str:
    if chunk_size <= 0:
        raise ValueError("读取块大小必须为正数")
    engine = configured_engine()
    if engine and chunk_size == 65536:
        return engine.hash_file(path).sha256
    hasher = hashlib.sha256()
    with _local_path(path).open("rb") as fp:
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
        engine = configured_engine()
        hasher = hashlib.sha256() if engine is None else None
        payload = io.BytesIO()
        with _local_path(entry.local_path).open("rb") as fp:
            while chunk := fp.read(65536):
                if hasher is not None:
                    hasher.update(chunk)
                payload.write(chunk)
        raw = payload.getvalue()
        if engine is None:
            assert hasher is not None
            actual = hasher.hexdigest()
        else:
            actual = engine.sha256(raw)
        if actual != entry.expected_sha256:
            raise IntegrityMismatchError(
                f"SHA-256 mismatch for object {entry.object_id}: "
                f"expected {entry.expected_sha256}, got {actual}"
            )
        return entry, raw
