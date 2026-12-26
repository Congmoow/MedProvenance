"""Read-only loader wrapping frozen reference implementations in docs/."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from types import ModuleType

from .config import resolve_repo_root


MANIFEST_SCHEMA_VERSION = "3.0"
MERKLE_SCHEMA_VERSION = "1.0"
CHANGESET_SCHEMA_VERSION = "1.0"
OBJECT_STATE_SCHEMA_VERSION = "1.0"
SUBSET_MANIFEST_SCHEMA_VERSION = "1.0"
HASH_ALGORITHM = "SHA-256"
CANONICALIZATION_SCHEME = "RFC8785-JCS"


def _load_readonly_module(module_name: str, file_path: Path) -> ModuleType:
    existing = sys.modules.get(module_name)
    if existing is not None:
        return existing
    if not file_path.is_file():
        raise FileNotFoundError(f"Authoritative protocol file not found: {file_path}")
    spec = importlib.util.spec_from_file_location(module_name, file_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Failed to create module spec for {file_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


_REPO_ROOT = resolve_repo_root()
_VC = _load_readonly_module(
    "_mvm_frozen_version_control",
    _REPO_ROOT / "docs" / "reference" / "version_control.py",
)
_WT = _load_readonly_module(
    "_mvm_frozen_workflow_types",
    _REPO_ROOT / "docs" / "contracts" / "workflow_types.py",
)

ContractError = _VC.ContractError
canonical = _VC.canonical
digest = _VC.digest
merkle_root = _VC.merkle_root
validate_state = _VC.validate_state
validate_snapshot = _VC.validate_snapshot

Stage = _WT.Stage
ReleaseWorkflowInput = _WT.ReleaseWorkflowInput
BlobRef = _WT.BlobRef
ReceiptRef = _WT.ReceiptRef
FrozenCommitContext = _WT.FrozenCommitContext
to_json = _WT.to_json
from_json = _WT.from_json
validate_context = _WT.validate_context
