"""Activity DTOs and spatial alignment helper contracts for deep imaging QC."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class QcFinding:
    code: str
    severity: Literal["INFO", "WARN", "HIGH_RISK_PHI", "SPATIAL_MISMATCH"]
    detail: str


@dataclass(frozen=True)
class QcOutcome:
    file_object_id: str
    passed: bool
    quarantine_required: bool
    findings: tuple[QcFinding, ...] = ()


def select_effective_nifti_affine(
    sform_code: int,
    qform_code: int,
    sform_matrix: Sequence[Sequence[float]],
    qform_matrix: Sequence[Sequence[float]],
) -> tuple[str, Sequence[Sequence[float]]]:
    """Selects effective NIfTI affine per D-089: prefer sform when sform_code > 0, else qform."""
    if sform_code > 0:
        return ("sform", sform_matrix)
    if qform_code > 0:
        return ("qform", qform_matrix)
    return ("fallback", qform_matrix)
