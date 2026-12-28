# Hyperledger Besu Configuration & Trust-Root Export Guide

Per `docs/contracts/configuration-contract.md`:
- **Never commit fabricated contract addresses, validator private keys, publisher private keys, or fake genesis block hashes to Git.**
- All generated files live under `infra/docker/besu/generated/` (ignored by `.gitignore`).
- Release and on-chain verification services **must refuse to start** until a real `trust-root.json` has been exported from an initialized chain and pinned via out-of-band SHA-256.

## 1. Generate Single-Node Dev QBFT Chain (`chainId = 133701`)

Run from the repository root using PowerShell (`pwsh`) with Docker Desktop running:

```powershell
$BesuDir = (Resolve-Path 'infra/docker/besu').Path
New-Item -ItemType Directory -Force -Path "$BesuDir/generated/dev" | Out-Null

docker run --rm --entrypoint /opt/besu/bin/besu `
  -v "${BesuDir}:/work" `
  hyperledger/besu:24.12.2 `
  operator generate-blockchain-config `
  --config-file=/work/dev-qbft-config.json `
  --to=/work/generated/dev-raw `
  --private-key-file-name=key
```

Copy the generated `genesis.json` and the single node `key` (inside `generated/dev-raw/keys/<validator_addr>/key`) into `infra/docker/besu/generated/dev/`:

```powershell
Copy-Item "$BesuDir/generated/dev-raw/genesis.json" "$BesuDir/generated/dev/genesis.json"
$ValidatorDir = Get-ChildItem -Directory "$BesuDir/generated/dev-raw/keys" | Select-Object -First 1
Copy-Item "$($ValidatorDir.FullName)/key" "$BesuDir/generated/dev/key"
```

Start the dev stack:

```powershell
docker compose -f infra/docker/docker-compose.dev.yml up -d
```

## 2. Generate 4-Node Research QBFT Network (`chainId = 133704`)

```powershell
$BesuDir = (Resolve-Path 'infra/docker/besu').Path
New-Item -ItemType Directory -Force -Path "$BesuDir/generated/research/keys" | Out-Null

docker run --rm --entrypoint /opt/besu/bin/besu `
  -v "${BesuDir}:/work" `
  hyperledger/besu:24.12.2 `
  operator generate-blockchain-config `
  --config-file=/work/research-qbft-config.json `
  --to=/work/generated/research-raw `
  --private-key-file-name=key
```

Map the 4 generated key directories to `generated/research/keys/node1..node4`, copy `genesis.json` to `generated/research/genesis.json`, and build `generated/research/static-nodes.json` using each node's real public key (`key.pub` without `0x`) paired with its static IP in `docker-compose.research.yml` (`172.28.0.11..14:30303`):

```json
[
  "enode://<node1_pubkey_hex>@172.28.0.11:30303",
  "enode://<node2_pubkey_hex>@172.28.0.12:30303",
  "enode://<node3_pubkey_hex>@172.28.0.13:30303",
  "enode://<node4_pubkey_hex>@172.28.0.14:30303"
]
```

Launch the 4-node research overlay (add `--profile monitoring` for optional Prometheus + Grafana):

```powershell
docker compose -f infra/docker/docker-compose.dev.yml -f infra/docker/docker-compose.research.yml up -d
```

> **Methodological boundary:** Running all 4 QBFT validators on one host tests QBFT consensus and single-node fault tolerance only; it does not demonstrate multi-institution physical disaster recovery.

## 3. Deploy `AnchorRegistry` and Export Real `trust-root.json`

1. Create an encrypted institutional publisher keystore (outside Git) and record its lowercase `0x` address and versioned `key_id` (e.g. `inst-pub-dev-v1`).
2. Deploy `packages/contracts/src/AnchorRegistry.sol` with `initialPublishers = [<publisher_address>]` via `packages/contracts/script/Deploy.s.sol` (note: `zeroBaseFee: true` and `--min-gas-price=0` allow zero-fee dev/research transactions).
3. Query the initialized chain via JSON-RPC to collect real, non-fabricated values:
   - `chain_id` & `network_id`: decimal string of `eth_chainId` (`"133701"` for dev, `"133704"` for research; `network_id == chain_id`).
   - `genesis_block_hash`: `eth_getBlockByNumber("0x0", false).hash` (**must be block 0 hash, NOT SHA-256 of `genesis.json`**).
   - `contract_address`: deployed `AnchorRegistry` lowercase `0x` address from the deployment receipt.
   - `contract_code_sha256`: lowercase hex SHA-256 of the raw runtime bytecode bytes returned by `eth_getCode(contract_address, "latest")`.
   - `deployment_block`: integer block number from the deployment receipt.
   - `checkpoint_block` & `checkpoint_hash`: a finalized block `>= deployment_block` and its block hash.
   - `validators`: lowercase `0x` validator addresses returned by `qbft_getValidatorsByBlockNumber("latest")`.
   - `publishers`: `[{"address": "<lowercase_0x>", "key_id": "<key_id>", "from_block": <deployment_block>, "through_block": null}]`.
4. Write `infra/docker/besu/trust-root.json` (gitignored) conforming strictly to `docs/contracts/trust-root.schema.json`.
5. Compute the out-of-band SHA-256 pin and verify offline:

```powershell
$Pin = (Get-FileHash -Algorithm SHA256 infra/docker/besu/trust-root.json).Hash.ToLower()
.venv/Scripts/python.exe -I -B -X utf8 `
  docs/contracts/check_configuration.py infra/docker/besu/trust-root.json --expected-sha256 $Pin
```

6. Set `MVM_TRUST_ROOT_PATH` and `MVM_TRUST_ROOT_SHA256` in your local `.env` (never committed).
