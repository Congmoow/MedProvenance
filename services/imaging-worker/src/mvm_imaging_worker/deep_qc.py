"""独立 QC 活动。结果只包含检查结论、数量与摘要，不带识别出的文字。"""

from __future__ import annotations

import gzip
import hashlib
import io
import math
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


# 存储对象上限另由取件检查。这里约束解压后的文件，避免扩展区或维度导致无界分配。
_MAX_NIFTI_BYTES = 2 * 1024**3
_NIFTI_PROFILE = "nifti-qc-v2"


def _nifti(path: Path, *, payload: bool) -> Any:
    with path.open("rb") as source:
        compressed = source.read(2) == b"\x1f\x8b"
        source.seek(0)
        stream = gzip.GzipFile(fileobj=source) if compressed else source
        with stream:
            prefix = stream.read(4)
            size = int.from_bytes(prefix, "little")
            if size not in (348, 540):
                size = int.from_bytes(prefix, "big")
            if size not in (348, 540):
                raise ValueError("无效的 NIfTI 头")
            # 只解析固定头，不依据未经验证的偏移量读取扩展区。
            cls = nib.Nifti1Header if size == 348 else nib.Nifti2Header
            header = cls(binaryblock=prefix + stream.read(size - 4))
            if not payload:
                return header
            shape = header.get_data_shape()
            if not shape or any(n <= 0 for n in shape) or math.prod(shape[:2]) > 16777216:
                raise ValueError("体素矩阵无效或过大")
            offset = int(header["vox_offset"])
            needed = offset + math.prod(int(n) for n in shape) * header.get_data_dtype().itemsize
            if offset < size + 4 or needed > _MAX_NIFTI_BYTES:
                raise ValueError("体素偏移或解压长度超限")
            # 读至 EOF，既核实最后一个时间点的载荷，也让 gzip 检查尾部。
            count = size
            while block := stream.read(1024 * 1024):
                count += len(block)
                if count > _MAX_NIFTI_BYTES:
                    raise ValueError("解压长度超限")
                if activity.in_activity():
                    activity.heartbeat(count)
            if count < needed:
                raise ValueError("NIfTI 体素数据截断")
            return header


def _geometry(mask: Any, image: Any) -> bool:
    def transform(header):
        affine, code = header.get_sform(coded=True)
        if not code:
            affine, code = header.get_qform(coded=True)
        return affine, code

    unit = image.get_xyzt_units()[0]
    if (
        unit not in ("meter", "mm", "micron")
        or mask.get_xyzt_units()[0] != unit
        or len(image.get_data_shape()) != 3
        or mask.get_data_shape() != image.get_data_shape()
        or mask.get_data_dtype().kind not in "iu"
        or mask.get_slope_inter() not in ((None, None), (1.0, 0.0))
    ):
        return False
    a, code = transform(image)
    b, other = transform(mask)
    if not code or code != other:
        return False
    # 与桌面和查看器的冻结语义精度一致，不对未知单位或退化网格猜测配准。
    a, b = np.round(a, 6), np.round(b, 6)
    return bool(np.array_equal(a, b) and np.isfinite(a).all() and np.linalg.det(a[:3, :3]) != 0)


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
        image = _nifti(path, payload=True)
        semantic = semantic_digest(nifti_semantic(image))
        if image.get_sform(coded=True)[1] == 0 and image.get_qform(coded=True)[1] == 0:
            issues.add("SPATIAL_REFERENCE_UNKNOWN")
        shape = image.get_data_shape()
        if len(shape) < 3:
            issues.add("SPATIAL_MISMATCH")
        else:
            # 每帧是一个二维平面，包含所有时间点和其他高维索引。
            frames = math.prod(int(n) for n in shape[2:])
        for candidate in targets:
            if not _geometry(image, _nifti(candidate, payload=False)):
                issues.add("SPATIAL_MISMATCH")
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
        "profile": _NIFTI_PROFILE if kind == "NIfTI" else "imaging-qc-v1",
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
                "profile": _NIFTI_PROFILE if task["file"]["format"] == "NIfTI" else "imaging-qc-v1",
            }
