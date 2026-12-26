# `packages/sdk-python` (`medprovenance-sdk`)

Proof-Carrying Clinical-Sparse Dataset SDK for PyTorch and MONAI pipelines (D-090 / D-091):

- Binds training runs to an immutable `commit_id`, `manifest_digest`, and `subset_manifest_digest` resolved by `POST /datasets/{dataset_id}/commits/{commit_id}/views:resolve`.
- Reads imaging bytes on demand through local `mvm-cache-daemon` or authorized API endpoints while verifying streaming `SHA-256` against the frozen manifest entry before exposing data to training transforms.
