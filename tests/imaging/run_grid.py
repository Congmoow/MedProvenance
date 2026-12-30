"""在授权子集内核对分割候选。只发布集合级计数，逐帧路径与摘要只走本机管道。"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import warnings
from collections import Counter
from pathlib import Path

import numpy as np
import pydicom

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_masks import GROUPS, ROOT, checked  # noqa: E402


def single(seq):
    return seq[0] if seq and len(seq) == 1 else None


def field(ds, frame, macro, key):
    shared = single(ds.get("SharedFunctionalGroupsSequence"))
    if frame and macro in frame:
        if shared and macro in shared:
            raise ValueError("功能组重复")
        owner = single(frame[macro].value)
    elif shared and macro in shared:
        owner = single(shared[macro].value)
    else:
        owner = ds
    return owner.get(key) if owner else None


def geometry(ds, frame):
    spacing = np.asarray(field(ds, frame, "PixelMeasuresSequence", "PixelSpacing"), float)
    position = np.asarray(field(ds, frame, "PlanePositionSequence", "ImagePositionPatient"), float)
    orientation = np.asarray(
        field(ds, frame, "PlaneOrientationSequence", "ImageOrientationPatient"), float
    ).reshape(2, 3)
    if (
        spacing.shape != (2,)
        or position.shape != (3,)
        or min(spacing) <= 0
        or not all(np.isfinite(t).all() for t in (spacing, position, orientation))
        or np.max(np.abs(orientation @ orientation.T - np.eye(2))) >= 1e-4
    ):
        raise ValueError("几何字段不完整")
    return position, orientation.T * spacing[::-1]


def expected_alpha(image, labels, group, array):
    # 用最小二乘独立求解物理坐标到标注索引的变换，不调用桌面端的置换枚举。
    a, source = geometry(image, None)
    b, target = geometry(labels, group)
    shape = np.array([image.Columns, image.Rows])
    grid = np.array([labels.Columns, labels.Rows])
    transform = np.linalg.lstsq(target, np.column_stack([source, a - b]), rcond=None)[0]
    matrix = np.rint(transform[:, :2]).astype(int)
    offset = np.rint(transform[:, 2]).astype(int)
    if not np.array_equal(matrix.T @ matrix, np.eye(2)) or not np.array_equal(
        np.abs(matrix) @ shape, grid
    ):
        return None, "non_bijective"
    corners = np.array([[0, 0], [1, 0], [0, 1], [1, 1]]).T * (shape - 1)[:, None]
    mapped = matrix @ corners + offset[:, None]
    if not (np.all(mapped >= 0) and np.all(mapped < grid[:, None])):
        return None, "outside"
    residual = (a - b)[:, None] + source @ corners - target @ mapped
    bound = min(
        1e-4,
        0.001 * np.linalg.norm(source, axis=0).min(),
        0.001 * np.linalg.norm(target, axis=0).min(),
    )
    if np.max(np.linalg.norm(residual, axis=0)) > bound:
        return None, "position"
    y, x = np.ogrid[: image.Rows, : image.Columns]
    u = matrix[0, 0] * x + matrix[0, 1] * y + offset[0]
    v = matrix[1, 0] * x + matrix[1, 1] * y + offset[1]
    alpha = np.asarray(array[v, u] != 0, dtype=np.uint8)
    name = "identity" if np.array_equal(matrix, np.eye(2)) else "reindexed"
    return hashlib.sha256(alpha.tobytes()).hexdigest(), name


def evaluate(folder, rows, all_frames):
    targets = {
        row["sop_uid"]: row
        for row in rows
        if row.get("modality") in ("MR", "PT", "CT", "US", "CR", "DX")
    }
    for row in rows:
        if row.get("modality") != "SEG":
            continue
        path = checked(folder, row)
        labels = pydicom.dcmread(path)
        groups = labels.PerFrameFunctionalGroupsSequence
        refs = []
        for index, plane in enumerate(groups):
            derivation = single(plane.get("DerivationImageSequence"))
            origin = single(derivation.get("SourceImageSequence")) if derivation else None
            target = targets.get(origin.get("ReferencedSOPInstanceUID")) if origin else None
            if not target or target["patient_id"] != row["patient_id"]:
                refs.append((index, None, None))
                continue
            segment = field(
                labels, plane, "SegmentIdentificationSequence", "ReferencedSegmentNumber"
            )
            refs.append((index, target["sop_uid"], int(segment) if segment else None))
        counts = Counter(uid for _, uid, _ in refs if uid)
        combinations = Counter((uid, segment) for _, uid, segment in refs if uid)
        chosen = next((ref for ref in refs if ref[1] and counts[ref[1]] == 1), None)
        if chosen is None:
            chosen = next((ref for ref in refs if ref[1]), refs[0])
        for index, uid, segment in refs if all_frames else [chosen]:
            if not uid:
                yield None, "no_source"
                continue
            target = checked(folder, targets[uid])
            image = pydicom.dcmread(target, stop_before_pixels=True)
            multi = counts[uid] > 1
            if multi and (not segment or combinations[uid, segment] != 1):
                yield None, "ambiguous"
                continue
            if int(image.get("NumberOfFrames", 1)) != 1 or image.get(
                "FrameOfReferenceUID"
            ) != labels.get("FrameOfReferenceUID"):
                yield None, "source_frame"
                continue
            pixels = pydicom.pixels.pixel_array(path, index=index)
            digest, classification = expected_alpha(image, labels, groups[index], pixels)
            if digest and multi:
                classification = "explicit_segment"
            yield (
                dict(
                    source=str(target),
                    mask=str(path),
                    segment=segment if multi else None,
                    frame=index,
                    expected=digest,
                ),
                classification,
            )


def run(args):
    source = args.datasets.resolve(strict=True)
    stats, payload = {}, []
    warnings.filterwarnings("ignore", category=UserWarning, module="pydicom")
    for group in GROUPS:
        folder = (source / (group + "-subset")).resolve(strict=True)
        manifest = (folder / "SOURCE_MANIFEST.json").resolve(strict=True)
        if folder.parent != source or manifest.parent != folder:
            raise ValueError("清单越界")
        rows = json.loads(manifest.read_text("utf-8-sig"))["files"]
        counts = Counter()
        for item, code in evaluate(folder, rows, args.all_frames):
            counts[code] += 1
            if item is not None:
                payload.append(json.dumps(item))
        stats[group] = dict(counts)
    if not payload:
        raise ValueError("没有可复核的来源")
    process = subprocess.run(
        ["dotnet", "run", "--file", "tests/imaging/verify_grid.cs", "-c", "Release"],
        cwd=ROOT,
        input="\n".join(payload) + "\n",
        encoding="utf8",
        capture_output=True,
        timeout=2400,
    )
    # 验收器只允许输出固定的数字统计。禁止把检查输入、外部诊断或文件路径透传出去。
    lines = [line for line in process.stdout.splitlines() if line.startswith("GRID ")]
    if len(lines) != 1:
        raise RuntimeError("未得到可核对的摘要")
    checked_count, accepted, wrong, errors = map(int, lines[0].split()[1:])
    print("核对数量", checked_count, "允许", accepted, "不一致", wrong, "异常", errors, flush=True)
    expected = sum(
        v.get(k, 0) for v in stats.values() for k in ("identity", "reindexed", "explicit_segment")
    )
    if (
        process.returncode
        or checked_count != len(payload)
        or accepted != expected
        or errors
        or wrong
    ):
        raise ValueError("配对检查未通过")
    result = dict(
        scope="frames" if args.all_frames else "one_per_file",
        groups=stats,
        checked=checked_count,
        accepted=accepted,
        errors=errors,
        total=sum(sum(v.values()) for v in stats.values()),
    )
    if args.output:
        with args.output.open("x", encoding="utf8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--datasets", type=Path, default=ROOT / "datasets")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--all-frames", action="store_true")
    try:
        run(parser.parse_args())
    except Exception as error:
        import traceback

        lines = [
            f.lineno for f in traceback.extract_tb(error.__traceback__) if f.filename == __file__
        ]
        sys.exit(f"配对复核中断 {type(error).__name__}，阶段行号 {lines}")
