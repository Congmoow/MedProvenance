# `packages/protocol` (`mvm_protocol`)

Shared Python protocol package for Python imaging/research worker (`services/imaging-worker`) and cross-language verification harnesses.

This package is a Stage 0 compatibility adapter around the current reference files. Its frozen constants still expose the flat Manifest v3/Merkle v1 compatibility profile; the D-091 Manifest v4/CaseShard v1/Merkle v2 implementation is owned by the protocol artifacts and Rust engine until the Stage 1 service integration is completed. It is not an HTTP service or a database adapter.

## Design Rules

- **Zero modification to `docs/reference/` or `docs/contracts/`:** this package loads and re-exports the frozen reference functions (`canonical`, `digest`, `merkle_root`, `validate_state`, `validate_snapshot`, `ContractError`) and Temporal JSON context types (`FrozenCommitContext`, `Stage`, `BlobRef`, `ReceiptRef`, `ReleaseWorkflowInput`) directly from the authoritative contract files.
- **Strict configuration governance (`docs/contracts/configuration-contract.md`):**
  - Frozen protocol constants (`manifest_schema_version="3.0"`, `merkle_schema_version="1.0"`, `hash_algorithm="SHA-256"`, `canonicalization_scheme="RFC8785-JCS"`) are immutable constants.
  - `load_contract_profile()` verifies `docs/contracts/contract-profile.json` and enforces `storage_versioning=True` and `release_verification="FULL_CURRENT_BYTES"`.
  - `load_verified_trust_root()` refuses to activate release/on-chain verification when `trust-root.json` or its out-of-band SHA-256 pin is missing or invalid.
