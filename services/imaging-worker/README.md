# `services/imaging-worker` (`mvm_imaging_worker`)

Dedicated Python Temporal Worker for heavy/scientific medical imaging activities (D-087 / D-089):

The package is a Stage 0 activity skeleton. The queue names and activity responsibilities below are the target boundary. Temporal execution, durable business state, and live image ingestion remain Stage 1 implementation work.

- **`mvm-imaging-qc`**: pixel-level burned-in PHI scanning (prioritizing Secondary Capture / RGB DICOM), complex compressed transfer-syntax validation (`pydicom` / `pylibjpeg`), and 3D NIfTI voxel/affine alignment checks (`nibabel` / `SimpleITK`, enforcing `sform_code > 0` priority with `qform` fallback).
- **`mvm-research-pipeline`**: deterministic MONAI / SimpleITK preprocessing jobs bound to immutable Commit / Subset Manifest inputs.

> Business state, synchronous header extraction, RBAC, PostgreSQL writes, and Besu release anchoring remain owned by `.NET 10` (`src/MedProvenance.*`).
