"""在独立进程内测量 E1、E1a、E1c 和 E4 历史重放的交叉轴矩阵。"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import orjson

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import HERE, PLAN, ROOT, existing, identity, record, require, scratch  # noqa: E402

TOOL = HERE / "Versions/bin/Release/net10.0/MedProvenance.Versions.dll"


def settings(pilot):
    if pilot:
        yield 1000, 1, 10, 0, False
        yield 1000, 3, 10, 0, True
        return
    for n in PLAN["sizes"]:
        for rate in PLAN["rates_per_mille"]:
            for depth in PLAN["depths"][str(n)]:
                for r in range(PLAN["repeats"]):
                    yield n, depth, rate, r, False
    for n in PLAN["sizes"]:
        for r in range(PLAN["repeats"]):
            yield n, 10, 10, r, True
    spec = PLAN["stress"]
    yield spec["size"], spec["depth"], spec["rate_per_mille"], 0, False


def validate(row):
    size, depth, rate = row["n"], row["depth"], row["permille"]
    require(len(row["versions"]) == depth + 1, "快照数错误")
    require(
        row["n0"] == size and (row["nt"] > size if row["growth"] else row["nt"] == size),
        "成员规模错误",
    )
    require(row["changed"] == size * rate // 1000 * depth, "变更量错误")
    require(row["read_bytes"] > 0 and row["bundle_bytes"] > row["read_bytes"], "证据边界错误")
    for item in row["index"]:
        require(
            item["incremental"]["write_bytes"] + item["init"]["write_bytes"]
            == item["baseline"]["write_bytes"],
            "基线和增量载荷不一致",
        )
        require(len({q["query_digest"] for q in item["queries"]}) == 1, "历史答复不一致")
        require(all(len(q["query_ns"]) == 100 for q in item["queries"]), "历史请求样本数不足")
    if depth == 1:
        require(len(row["queries"]) == 12, "缺少部分清单对照")
        for x, y in zip(row["queries"][::2], row["queries"][1::2], strict=True):
            require(x["selection_digest"] == y["selection_digest"], "两种表示的子集不等价")
            require(len(x["warm_ns"]) == len(y["warm_ns"]) == 100, "子集请求不足")


def execute(target: Path, pilot: bool, group: str):
    src = identity()
    path = target / ("pilot-versions.jsonl" if pilot else "versions.jsonl")
    done = {row["run"] for row in existing(path)}
    if not pilot:
        require(len(existing(target / "pilot-versions.jsonl")) == 2, "请先通过 1K 预验")
    for n, depth, permille, repeat, growth in settings(pilot):
        if group not in ("all", str(n)):
            continue
        run = f"{n}-{depth}-{permille}-{repeat}-{int(growth)}"
        if run in done:
            continue
        params = dict(
            n=n, depth=depth, permille=permille, growth=growth, seed=PLAN["seed"] + repeat
        )
        print("版本组", run, flush=True)
        with tempfile.TemporaryDirectory(prefix="mvm-versions-", dir=target) as temp:
            result = subprocess.run(
                ["dotnet", str(TOOL)],
                cwd=ROOT,
                input=orjson.dumps({**params, "dir": temp}),
                capture_output=True,
                timeout=14400,
            )
            if result.returncode:
                record(
                    target / "failures.jsonl",
                    dict(
                        trial="versions",
                        run=run,
                        revision=src,
                        error=result.stderr.decode("utf8", errors="replace").split(" ")[0][:48],
                    ),
                )
                raise RuntimeError(result.stderr.decode("utf8", errors="replace")[:350])
            row = json.loads(result.stdout)
            validate(row)
            record(path, {**row, "run": run, "repeat": repeat, "revision": src})
        print(
            run,
            "重放毫秒",
            round(row["replay_ns"] / 1e6, 2),
            "峰值 MiB",
            round(row["peak_bytes"] / 2**20, 1),
            flush=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--group", choices=["all", "1000", "10000", "100000"], default="all")
    args = parser.parse_args()
    execute(scratch(args.output), args.pilot, args.group)
