"""影像语义白名单。仅在调用时加载影像依赖，绝不输出患者标签。"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from pathlib import Path
from typing import Any


def canonical_number(value: Any, *, matrix: bool = False) -> str:
    exact = Decimal.from_float(float(value)) if matrix else Decimal(str(value))
    if not exact.is_finite():
        raise ValueError("数值必须有限")
    if matrix:
        exact = exact.quantize(Decimal("0.000001"))
    if exact.is_zero():
        return "0"
    text = format(exact, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def dicom_semantic(dataset: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"Modality": dataset.get("Modality") or None}
    for key in ("Rows", "Columns", "NumberOfFrames"):
        n = dataset.get(key)
        result[key] = int(n) if n is not None and n != "" else None
    thickness = dataset.get("SliceThickness")
    result["SliceThickness"] = (
        canonical_number(thickness) if thickness is not None and thickness != "" else None
    )
    for key in ("PixelSpacing", "ImageOrientationPatient", "ImagePositionPatient"):
        values = dataset.get(key)
        result[key] = [canonical_number(n) for n in values] if values else None
    return result


def nifti_semantic(header: Any) -> dict[str, Any]:
    def matrix(form: Any) -> list[str] | None:
        return None if form is None else [canonical_number(n, matrix=True) for n in form.flat]

    qform, qcode = header.get_qform(coded=True)
    sform, scode = header.get_sform(coded=True)
    return {
        "dimensions": [int(v) for v in header.get_data_shape()],
        "datatype": header.get_data_dtype().name,
        "voxel_sizes": [canonical_number(n, matrix=True) for n in header.get_zooms()],
        "qform_code": int(qcode),
        "sform_code": int(scode),
        "qform_matrix": matrix(qform),
        "sform_matrix": matrix(sform),
    }


def extract(path: Path) -> dict[str, Any]:
    if path.name.lower().endswith((".nii", ".nii.gz")):
        import nibabel

        return nifti_semantic(nibabel.load(str(path)).header)

    import pydicom

    return dicom_semantic(pydicom.dcmread(path, stop_before_pixels=True))


def semantic_digest(value: dict[str, Any]) -> str:
    raw = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
