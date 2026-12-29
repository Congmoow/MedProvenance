"""将过短的独立内容复查合批，单独计量客户端的内存摘要及比对。"""

from __future__ import annotations

import argparse
import hashlib
import math
import sys
import tempfile
import time
from pathlib import Path

import orjson

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import existing, identity, record, require, sample_info, scratch, wall  # noqa: E402
from e1e import generate  # noqa: E402
from real_read import PLAN as STUDIES  # noqa: E402
from real_read import select

SPEC = Path(__file__).with_name("checksum-plan.json").read_bytes()
PLAN = orjson.loads(SPEC)
DESIGN = hashlib.sha256(SPEC).hexdigest()


def sample(target, group, count, datasets):
    if group == "synthetic":
        with tempfile.TemporaryDirectory(dir=target, prefix="mvm-checksum-") as tmp:
            folder = Path(tmp) / "dcm"
            generate(folder)
            files = [item.read_bytes() for item in sorted(folder.glob("*.dcm"))[:count]]
            return [(raw, hashlib.sha256(raw).hexdigest()) for raw in files]
    source = next(g for g in STUDIES["groups"] if g["name"] == group)
    selected = select(source, False, datasets)
    originals = [r for r in existing(target / "real-read.jsonl") if r["group"] == group]
    require(
        len(originals) == 1
        and originals[0]["selection_digest"] == sample_info(selected)["selection_digest"],
        "原取件组未完成或输入集合已经变化",
    )
    return [(s.path.read_bytes(), s.sha) for s in selected[:count]]


def measure(contents, minimum):
    size = sum(len(data) for data, _ in contents)
    require(size > 0, "样本为空")
    loops = math.ceil(minimum / size)
    for data, sha in contents:
        require(hashlib.sha256(data).hexdigest() == sha, "输入来源不一致")
    calls = loops * len(contents)
    start = wall()
    cpu = time.process_time_ns()
    for _ in range(loops):
        for data, sha in contents:
            if hashlib.sha256(data).hexdigest() != sha:
                raise ValueError("校验过程中样本变化")
    cost = time.process_time_ns() - cpu
    elapsed = wall() - start
    return dict(
        requests=len(contents),
        bytes=size,
        loops=loops,
        calls=calls,
        processed_bytes=size * loops,
        cpu_ns=cost,
        elapsed_ns=elapsed,
    )


def run(target, datasets=None):
    if datasets is not None:
        require(
            datasets.is_absolute() and not target.is_relative_to(datasets.resolve(strict=True)),
            "请显式指定原始样本的绝对路径，并使用独立的实验输出目录",
        )
    path = target / "checksum.jsonl"
    current = existing(path)
    require(all(r["design"] == DESIGN for r in current), "补测方案发生变化")
    done = {(r["group"], r["repeat"]) for r in current}
    revision = identity()
    for group, count in PLAN["groups"].items():
        required = [i for i in range(PLAN["repeats"]) if (group, i) not in done]
        if not required:
            continue
        data = sample(target, group, count, datasets)
        require(len(data) == count, "独立复查的成员数不足")
        for repeat in required:
            row = measure(data, PLAN["minimum_bytes"])
            require(row["cpu_ns"] > 0, "批次仍未达到时钟精度")
            record(path, dict(revision=revision, design=DESIGN, group=group, repeat=repeat, **row))
            print("内存复查", group, repeat + 1, row["calls"], row["cpu_ns"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--datasets", type=Path, help="仅从此处读取本地样本，不复制或移动原始目录")
    args = parser.parse_args()
    run(scratch(args.output), args.datasets)
