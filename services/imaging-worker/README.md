# 影像质检与科研加工 Worker

## 固定输入的科研加工

[科研队列](./src/mvm_imaging_worker/research/worker.py)按获准的实验运行执行单次三维裁剪。请按[独立复演说明](../../docs/13-research-pipeline-replay.md)运行。它使用单独的 Temporal 队列和受限镜像，下面的质检命令只启动质检队列。

## Imaging quality control worker

This package runs the `InspectMedicalImage` Temporal activity on `mvm-imaging-qc`. The C# worker coordinates dispatch, writes immutable findings and enforces quarantine. No PostgreSQL credentials or signing keys are needed by this Python process.

From the repository root, use Python 3.12 to install the package into the development environment. Supply credentials through the process environment.

```powershell
.venv/Scripts/python.exe -m pip install -e services/imaging-worker
.venv/Scripts/python.exe -B -m mvm_imaging_worker
```

Set `MVM_TEMPORAL_HOST`, `MVM_TEMPORAL_NAMESPACE`, `MVM_IMAGING_QC_QUEUE`, `MVM_S3_ENDPOINT`, `MVM_S3_BUCKET`, `MVM_S3_ACCESS_KEY` and `MVM_S3_SECRET_KEY` for the target stack. The object store identity only needs versioned reads. Do not commit credentials or real imaging data.

- The worker checks the exact object version and SHA-256 before inspection.
- Secondary Capture, RGB and uncertain burned-in annotation flags trigger pixel text detection. Reports keep counts and finding codes. Detected text requires review and quarantine. A clean result does not certify deidentification.
- NIfTI checks use the effective affine and compare supplied target geometry. Unsupported codecs or unverified geometry require review.
- Run [the live QC regression](../../tests/MedProvenance.Integration.Tests/run_qc.py) against an isolated local deployment to check both queues, image validation and durable state. Use [the sample comparison](../../tests/imaging/run_samples.py) only with authorized local inputs.
