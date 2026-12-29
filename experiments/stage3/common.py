"""阶段三的固定计划、本地样本选择与脱敏记录。"""

from __future__ import annotations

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


def sources(collection: str, n: int | None = None) -> list[Source]:
    base = (ROOT / "datasets" / (collection + "-subset")).resolve()
    data = json.loads((base / "SOURCE_MANIFEST.json").read_text(encoding="utf-8-sig"))
    modalities = PLAN["e3"]["inputs"][collection]
    source = []
    seen = set()
    for item in sorted(data["files"], key=lambda r: r["sha256"]):
        if modalities and item["modality"] not in modalities:
            continue
        if item["sha256"] in seen:
            continue
        seen.add(item["sha256"])
        path = base / item["rel_path"]
        require(
            not Path(item["rel_path"]).is_absolute()
            and ".." not in path.parts
            and path.is_relative_to(base),
            "来源路径越界",
        )
        source.append(
            Source(
                path,
                item["sha256"],
                item["size_bytes"],
                item.get("patient_id") or item["case_id"],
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
