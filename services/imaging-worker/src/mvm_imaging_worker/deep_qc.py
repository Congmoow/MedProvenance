"""独立 QC 活动。结果只包含检查结论、数量与摘要，不带识别出的文字。"""

from __future__ import annotations

import hashlib
import io
import os
import tempfile
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from typing import Any

import boto3
import nibabel as nib
import numpy as np
import pydicom
from botocore.config import Config
from temporalio import activity

from .semantics import dicom_semantic, nifti_semantic, semantic_digest


@lru_cache(maxsize=1)
def _ocr():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)


@lru_cache(maxsize=1)
def _client():
    return boto3.client(
        "s3",
        endpoint_url=os.environ["MVM_S3_ENDPOINT"],
        aws_access_key_id=os.environ["MVM_S3_ACCESS_KEY"],
        aws_secret_access_key=os.environ["MVM_S3_SECRET_KEY"],
        region_name="us-east-1",
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            connect_timeout=5,
            read_timeout=60,
        ),
    )


def _retrieve(info: dict[str, Any], folder: Path) -> Path:
    digest = info["sha256"]
    if len(digest) != 64 or set(digest) - set("0123456789abcdef") or not info["version"]:
        raise ValueError("无效文件身份")
    expected = info["size"]
    if not 0 < expected <= 512 * 1024 * 1024:
        raise ValueError("文件大小不在导入契约范围内")
    key = f"sha256/{digest[:2]}/{digest}"
    response = _client().get_object(
        Bucket=os.environ["MVM_S3_BUCKET"], Key=key, VersionId=info["version"]
    )
    checksum = hashlib.sha256()
    path = folder / digest
    with closing(response["Body"]) as stream, path.open("wb") as output:
        for chunk in stream.iter_chunks(1024 * 1024):
            if output.tell() + len(chunk) > expected:
                raise ValueError("实际字节超出约定")
            output.write(chunk)
            checksum.update(chunk)
            activity.heartbeat(output.tell())
    if checksum.hexdigest() != digest or path.stat().st_size != expected:
        raise ValueError("读回摘要不匹配")
    if info["format"] == "NIfTI":
        with path.open("rb") as raw:
            suffix = ".nii.gz" if raw.read(2) == b"\x1f\x8b" else ".nii"
        return path.replace(path.with_suffix(suffix))
    return path


def _geometry(image: Any, other: Any) -> bool:
    return bool(
        image.shape[:3] == other.shape[:3]
        and np.allclose(image.affine, other.affine, atol=0.0001, rtol=0.00001)
    )


def inspect_file(path: Path | io.BytesIO, kind: str, targets: list[Path]) -> dict[str, Any]:
    issues: set[str] = set()
    frames = 0
    regions = 0
    semantic = None
    if kind == "DICOM":
        ds = pydicom.dcmread(path)
        semantic = semantic_digest(dicom_semantic(ds))
        modality = ds.get("Modality")
        if modality == "SR":
            issues.add("REPORT_REVIEW")
        else:
            rgb = ds.get("PhotometricInterpretation") == "RGB"
            priority = (
                rgb
                or ds.get("SOPClassUID") == pydicom.uid.SecondaryCaptureImageStorage
                or ds.get("BurnedInAnnotation") != "NO"
            )
            if ds.get("BurnedInAnnotation") == "YES":
                issues.add("DECLARED_BURNED_IN")
            if int(ds.Rows) * int(ds.Columns) > 16777216:
                raise ValueError("像素矩阵过大")
            for matrix in pydicom.pixels.iter_pixels(ds):
                frames += 1
                if activity.in_activity():
                    activity.heartbeat(frames)
                if not priority or modality == "SEG":
                    continue
                if rgb:
                    pixels = np.ascontiguousarray(matrix[:, :, ::-1])
                else:
                    low, high = np.percentile(matrix, (0, 100))
                    if high <= low:
                        continue
                    pixels = np.asarray(
                        (matrix.astype(np.float32) - low) * (255 / (high - low)), dtype=np.uint8
                    )
                result, _ = _ocr()(pixels)
                if result:
                    regions += len(result)
                    issues.add("PIXEL_TEXT")
            if modality == "SEG":
                if not targets:
                    issues.add("TARGET_REVIEW")
                for candidate in targets:
                    image = pydicom.dcmread(candidate, stop_before_pixels=True)
                    if (ds.Rows, ds.Columns) != (image.Rows, image.Columns) or (
                        ds.get("FrameOfReferenceUID")
                        and image.get("FrameOfReferenceUID")
                        and ds.FrameOfReferenceUID != image.FrameOfReferenceUID
                    ):
                        issues.add("SPATIAL_MISMATCH")
    elif kind == "NIfTI":
        if not isinstance(path, Path):
            raise ValueError("NIfTI 需要文件路径")
        image = nib.load(str(path))
        semantic = semantic_digest(nifti_semantic(image.header))
        if (
            image.header.get_sform(coded=True)[1] == 0
            and image.header.get_qform(coded=True)[1] == 0
        ):
            issues.add("SPATIAL_REFERENCE_UNKNOWN")
        if len(image.shape) < 3:
            issues.add("SPATIAL_MISMATCH")
        if int(np.prod(image.shape[:2], dtype=object)) > 16777216:
            raise ValueError("体素矩阵过大")
        for candidate in targets:
            if not _geometry(image, nib.load(str(candidate))):
                issues.add("SPATIAL_MISMATCH")
        if len(image.shape) == 3:
            _ = np.asarray(image.dataobj[:, :, -1])
            frames = int(image.shape[2])
    else:
        issues.add("MANUAL_REVIEW")
    return {
        "outcome": "QUARANTINED"
        if issues.intersection({"PIXEL_TEXT", "DECLARED_BURNED_IN"})
        else "REVIEW"
        if issues
        else "PASS",
        "findings": sorted(issues),
        "frames": frames,
        "regions": regions,
        "semantic": semantic,
    }


@activity.defn(name="InspectMedicalImage")
def inspect_activity(task: dict[str, Any]) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="mvm-qc-") as temp:
        try:
            path = _retrieve(task["file"], Path(temp))
            sources = [_retrieve(t, Path(temp)) for t in task["targets"]]
        except Exception as exc:
            raise RuntimeError(f"质检输入暂不可读取，错误类型 {type(exc).__name__}") from None
        try:
            return inspect_file(path, task["file"]["format"], sources)
        except Exception:
            # 解码器不得把文件路径、DICOM 值或识别原文写入 Temporal 历史。
            return {
                "outcome": "REVIEW",
                "findings": ["DECODE_OR_GEOMETRY_ERROR"],
                "frames": 0,
                "regions": 0,
                "semantic": None,
            }
