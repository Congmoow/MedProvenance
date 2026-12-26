# `packages/contracts` — `AnchorRegistry` Smart Contract (Foundry)

Immutable on-chain anchor registry for the Medical Imaging Dataset Version Management & Traceability Platform.

## Specification Alignment

- Contract ABI, `Anchor` struct, mappings, and `VersionAnchored` event: `docs/02-system-overall-design.md` §9.2
- Off-chain RFC 8785 JCS ↔ on-chain `bytes32` / `uint16` / `uint64` encoding contract: `docs/03-data-model-and-version-specification.md` §9
- Constructor-pinned `authorizedPublishers` allowlist, validation order (0 → 5), custom errors, and 14 Foundry test assertions: `docs/contracts/contract-branches.md`
- Frozen test vectors read directly at test runtime (`fs_permissions`): `docs/fixtures/archive-v3/commitment-v3-test-vectors.json`

## Files

| Path | Description |
|---|---|
| `foundry.toml` | Foundry configuration (`solc 0.8.28`, `evm_version = "paris"` for Hyperledger Besu compatibility, read permission on `../../docs/fixtures`) |
| `src/AnchorRegistry.sol` | Immutable `AnchorRegistry` contract (no proxy, constructor-pinned `authorizedPublishers`, exact 6 custom errors) |
| `test/AnchorRegistry.t.sol` | Full 14-test Foundry suite (12 baseline + 2 publisher allowlist tests, JCS `sha256(bytes)` preimage verification, fuzz & stateful invariant) |
| `script/Deploy.s.sol` | Foundry deployment script reading `INITIAL_PUBLISHERS` from environment (no hardcoded secrets/addresses) |

## Prerequisites & Dependency Setup

Install Foundry (`forge`, `cast`, `anvil`) via `foundryup`:

- **Linux / macOS / WSL2:**
  ```bash
  curl -L https://foundry.paradigm.xyz | bash
  foundryup
  ```
- **Windows (PowerShell):** install Foundry via WSL2 (recommended) or prebuilt Windows binaries from the official Foundry releases and add `forge.exe` to `PATH`.

Install `forge-std` inside `packages/contracts/`:

```powershell
Set-Location packages/contracts
forge install foundry-rs/forge-std --no-commit
```

## Build & Test

```powershell
Set-Location packages/contracts
forge --version
forge build
forge test -vv
```

> **Verification Status on Current Windows Host (`2026-12-26`, D-091)**:
> Foundry `forge Version: 1.11.0` (`D:\DevCache\foundry\bin\forge.exe`) and `Solc 0.8.28` are installed and verified on this workstation. `AnchorRegistry.sol` enforces paired schema validation `(0x0400, 0x0200) | (0x0300, 0x0100)` with zero change to the 12-parameter ABI. `forge build` and `forge test -vv` execute cleanly with **15 passed, 0 failed, 0 skipped** (covering both `archive-v3` and `archive-v4` vectors, mismatched pair rejection, 256 fuzz runs, and 64×32 stateful invariant calls).

## Deployment (Hyperledger Besu)

1. Export the institutional publisher addresses matching `trust-root.json` (never commit private keys to git):
   ```powershell
   $env:INITIAL_PUBLISHERS = "0x<publisher_1>,0x<publisher_2>"
   ```
2. Deploy with a Foundry keystore (`--account`) or hardware/external signer against your Besu RPC:
   ```powershell
   forge script script/Deploy.s.sol:DeployAnchorRegistry `
     --rpc-url http://127.0.0.1:8545 `
     --account <deployer_keystore_name> `
     --broadcast
   ```
3. Record the deployed contract address, runtime bytecode SHA-256 (`code_sha256`), deployment block number/hash, and `chainId` into your deployment's `trust-root.json` per `docs/contracts/configuration-contract.md`.
