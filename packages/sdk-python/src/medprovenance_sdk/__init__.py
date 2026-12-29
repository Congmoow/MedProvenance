"""Proof-Carrying Dataset SDK for verifiable medical imaging ML pipelines."""

from .dataset import IntegrityMismatchError, ProofCarryingDataset, ProofCarryingEntry, sha256_file
from .native import FileDigest, NativeError, NativeHashEngine, configured_engine
from .proof import Member
from .remote import AuthorizedDataset, ReadStats, SnapshotPin

__all__ = [
    "AuthorizedDataset",
    "Member",
    "ReadStats",
    "SnapshotPin",
    "IntegrityMismatchError",
    "ProofCarryingDataset",
    "ProofCarryingEntry",
    "sha256_file",
    "FileDigest",
    "NativeError",
    "NativeHashEngine",
    "configured_engine",
]
