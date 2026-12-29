"""阶段三的固定计划、本地样本选择与脱敏记录。"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import orjson
import psutil

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PLAN = orjson.loads((HERE / "plan.json").read_bytes())
PLAN_SHA = hashlib.sha256((HERE / "plan.json").read_bytes()).hexdigest()
MEASURE = HERE / "Measure/bin/Release/net10.0/MedProvenance.Measure.dll"
PY = [sys.executable, "-I", "-B", "-X", "utf8"]
P = psutil.Process()


def require(condition, code):
    if not condition:
        raise ValueError(code)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def peak_bytes():
    info = P.memory_info()
    if hasattr(info, "peak_wset"):
        return info.peak_wset
    import resource

    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (
        1 if sys.platform == "darwin" else 1024
    )


def rank(samples, percent):
    return sorted(samples)[max(0, math.ceil(len(samples) * percent / 100) - 1)] if samples else None


def identity():
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()


def wall():
    return time.perf_counter_ns()


def machine():
    env = orjson.loads(subprocess.check_output(["dotnet", str(MEASURE), "machine"], cwd=ROOT))
    return {
        **env,
        "python": platform.python_version(),
        "ram": psutil.virtual_memory().total,
        "clock": time.get_clock_info("perf_counter").implementation,
        "cpu_count": os.cpu_count(),
        "physical_cores": psutil.cpu_count(logical=False),
    }


def scratch(folder: Path) -> Path:
    path = folder.expanduser().resolve()
    require(path != Path(path.anchor) and not path.is_relative_to(ROOT), "使用仓库外的独立实验目录")
    path.mkdir(parents=True, exist_ok=True)
    return path


def sample_output(folder: Path, datasets: Path | None) -> Path:
    """先确认输入与输出互不包含，再创建目录，避免在只读来源下留下文件。"""
    source = datasets if datasets is not None else ROOT / "datasets"
    require(source.is_absolute() and source.is_dir(), "请指定现有 datasets 的绝对路径")
    base = source.resolve(strict=True)
    target = folder.expanduser().resolve()
    require(
        not target.is_relative_to(base) and not base.is_relative_to(target),
        "请在只读来源之外使用独立的实验输出目录",
    )
    return scratch(target)


def source_manifest(base: Path, collection: str):
    folder = (base / (collection + "-subset")).resolve(strict=True)
    require(folder.parent == base, "来源目录越界")
    path = (folder / "SOURCE_MANIFEST.json").resolve(strict=True)
    require(path.parent == folder, "清单路径越界")
    return folder, json.loads(path.read_text(encoding="utf-8-sig"))["files"]


def source_file(folder: Path, relative: str) -> Path:
    path = Path(relative)
    require(not path.anchor and ".." not in path.parts, "来源路径越界")
    try:
        actual = (folder / path).resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        raise ValueError("本批来源文件不可用") from None
    require(actual.is_relative_to(folder) and actual.is_file(), "文件实际路径越界或类型不符")
    return actual


def record(target: Path, row: dict) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("ab") as dest:
        dest.write(orjson.dumps({"utc": now(), "plan_sha256": PLAN_SHA, **row}) + b"\n")
        dest.flush()
        os.fsync(dest.fileno())


def existing(target: Path) -> list[dict]:
    if not target.exists():
        return []
    rows = [orjson.loads(line) for line in target.read_bytes().splitlines()]
    require(all(row["plan_sha256"] == PLAN_SHA for row in rows), "运行与原始参数不符")
    return rows


@dataclass(frozen=True, repr=False)
class Source:
    path: Path
    sha: str
    size: int
    case: str
    kind: str


def sources(collection: str, n: int | None = None, datasets: Path | None = None) -> list[Source]:
    base = (datasets if datasets is not None else ROOT / "datasets").resolve(strict=True)
    folder, files = source_manifest(base, collection)
    modalities = PLAN["e3"]["inputs"][collection]
    source = []
    seen = set()
    for item in sorted(files, key=lambda r: r["sha256"]):
        if modalities and item["modality"] not in modalities:
            continue
        if item["sha256"] in seen:
            continue
        seen.add(item["sha256"])
        path = source_file(folder, item["rel_path"])
        source.append(
            Source(
                path,
                item["sha256"],
                item["size_bytes"],
                str(item["patient_id"] if item.get("patient_id") is not None else item["case_id"]),
                item.get("modality") or "NIfTI",
            )
        )
        if n is not None and len(source) >= n:
            break
    require(len(source) > 0 and (n is None or len(source) == n), "本地清单的可用样本不足")
    return source


def sample_info(source: list[Source]) -> dict:
    return dict(
        objects=len(source),
        unique_files=len({s.sha for s in source}),
        cases=len({s.case for s in source}),
        bytes=sum(s.size for s in source),
        selection_digest=hashlib.sha256(b"".join(bytes.fromhex(s.sha) for s in source)).hexdigest(),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="在读取真实样本前检查输出目录和只读来源。")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--datasets", type=Path)
    args = parser.parse_args()
    sample_output(args.output, args.datasets)
