"""Smoke tests for mvm-imaging-worker skeleton."""

from mvm_imaging_worker import ImagingWorkerConfig, select_effective_nifti_affine


def test_default_task_queues() -> None:
    cfg = ImagingWorkerConfig()
    assert cfg.qc_task_queue == "mvm-imaging-qc"
    assert cfg.research_task_queue == "mvm-research-pipeline"


def test_nifti_affine_priority_prefers_sform_and_falls_back_to_qform() -> None:
    sform = [[1.0, 0.0, 0.0, 0.0]]
    qform = [[2.0, 0.0, 0.0, 0.0]]
    source, mat = select_effective_nifti_affine(1, 1, sform, qform)
    assert source == "sform" and mat == sform

    # Mirrors BraTS2021_00012_seg (sform_code=0, qform_code=1)
    source_fb, mat_fb = select_effective_nifti_affine(0, 1, sform, qform)
    assert source_fb == "qform" and mat_fb == qform
