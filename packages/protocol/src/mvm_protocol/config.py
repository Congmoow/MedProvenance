"""Authoritative contract-profile and trust-root loaders per configuration-contract.md."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class ProtocolConfigError(ValueError):
    """Raised when contract-profile or trust-root configuration violates contract rules."""


class TrustRootUnavailableError(ProtocolConfigError):
    """Raised when release or on-chain verification is attempted without a verified trust-root."""


def resolve_repo_root(start: Path | None = None) -> Path:
    """Locate the repository root containing docs/contracts/contract-profile.json."""
    env_root = os.environ.get("MVM_REPO_ROOT")
    if env_root:
        candidate = Path(env_root).resolve()
        if (candidate / "docs" / "contracts" / "contract-profile.json").is_file():
            return candidate
    current = (start or Path(__file__).resolve()).resolve()
    for parent in (current, *current.parents):
        if (parent / "docs" / "contracts" / "contract-profile.json").is_file():
            return parent
    raise FileNotFoundError(
        "Could not locate repository root containing docs/contracts/contract-profile.json"
    )


def _parse_json_unique(raw: bytes) -> dict[str, Any]:
    def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ProtocolConfigError(f"Duplicate JSON key: {key!r}")
            result[key] = value
        return result

    parsed = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    if not isinstance(parsed, dict):
        raise ProtocolConfigError("Configuration JSON root must be an object")
    return parsed


@dataclass(frozen=True)
class ContractProfile:
    raw_sha256: str
    profile_schema_version: str
    builder_version: str
    index_schema_version: str
    evidence_bundle_schema_version: str
    context_schema_version: str
    storage_versioning: bool
    object_lock_mode: str
    release_verification: str


def load_contract_profile(
    profile_path: Path | str | None = None,
    expected_sha256: str | None = None,
) -> ContractProfile:
    """Load and validate static docs/contracts/contract-profile.json."""
    path = Path(profile_path) if profile_path else (
        resolve_repo_root() / "docs" / "contracts" / "contract-profile.json"
    )
    if not path.is_file():
        raise ProtocolConfigError(f"Contract profile not found: {path}")
    raw = path.read_bytes()
    actual_sha256 = hashlib.sha256(raw).hexdigest()
    if expected_sha256:
        pin = expected_sha256.strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", pin) or actual_sha256 != pin:
            raise ProtocolConfigError(
                f"Contract profile SHA-256 mismatch: expected={pin!r}, actual={actual_sha256}"
            )
    data = _parse_json_unique(raw)
    if data.get("storage_versioning") is not True:
        raise ProtocolConfigError("contract-profile must require storage_versioning=true")
    if data.get("release_verification") != "FULL_CURRENT_BYTES":
        raise ProtocolConfigError(
            "contract-profile must require release_verification=FULL_CURRENT_BYTES"
        )
    return ContractProfile(
        raw_sha256=actual_sha256,
        profile_schema_version=str(data["profile_schema_version"]),
        builder_version=str(data["builder_version"]),
        index_schema_version=str(data["index_schema_version"]),
        evidence_bundle_schema_version=str(data["evidence_bundle_schema_version"]),
        context_schema_version=str(data["context_schema_version"]),
        storage_versioning=bool(data["storage_versioning"]),
        object_lock_mode=str(data["object_lock_mode"]),
        release_verification=str(data["release_verification"]),
    )


@dataclass(frozen=True)
class VerifiedTrustRoot:
    raw_sha256: str
    payload: dict[str, Any]

    @property
    def network_id(self) -> str:
        return str(self.payload["network_id"])

    @property
    def chain_id(self) -> str:
        return str(self.payload["chain_id"])

    @property
    def contract_address(self) -> str:
        return str(self.payload["contract_address"])


def load_verified_trust_root(
    trust_root_path: Path | str | None,
    expected_sha256: str | None,
) -> VerifiedTrustRoot:
    """Strictly verify deployment trust-root.json against out-of-band SHA-256 and schema."""
    if not trust_root_path or not str(trust_root_path).strip():
        raise TrustRootUnavailableError(
            "MVM_TRUST_ROOT_PATH is not configured; release and on-chain verification "
            "refuse to start."
        )
    if not expected_sha256 or not str(expected_sha256).strip():
        raise TrustRootUnavailableError(
            "MVM_TRUST_ROOT_SHA256 out-of-band pin is not configured; refusing unpinned trust-root."
        )
    path = Path(trust_root_path)
    if not path.is_file():
        raise TrustRootUnavailableError(f"Trust-root file does not exist: {path}")

    raw = path.read_bytes()
    pin = str(expected_sha256).strip().lower()
    check_script = resolve_repo_root() / "docs" / "contracts" / "check_configuration.py"
    spec = importlib.util.spec_from_file_location("_mvm_check_configuration", check_script)
    if spec is None or spec.loader is None:
        raise ProtocolConfigError(f"Cannot load configuration validator: {check_script}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    try:
        validated = mod.validate(raw, pin)
    except Exception as exc:
        raise ProtocolConfigError(f"Trust-root validation failed: {exc}") from exc

    return VerifiedTrustRoot(
        raw_sha256=hashlib.sha256(raw).hexdigest(),
        payload=validated,
    )
