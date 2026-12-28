# `packages/sdk-python` (`medprovenance-sdk`)

Proof-Carrying Clinical-Sparse Dataset SDK for PyTorch and MONAI pipelines (D-090 / D-091):

The package is currently a Stage 0 SDK skeleton. Its local `ProofCarryingDataset` path reads each selected file once, verifies SHA-256, and returns the verified bytes. It does not yet connect to a live API, object store, cache daemon, or training service. Do not treat the examples below as an available end-to-end workflow.

- Binds training runs to an immutable `commit_id`, `manifest_digest`, and `subset_manifest_digest` resolved by `POST /datasets/{dataset_id}/commits/{commit_id}/views:resolve`.
- Reads imaging bytes on demand through local `mvm-cache-daemon` or authorized API endpoints while verifying streaming `SHA-256` against the frozen manifest entry before exposing data to training transforms.
