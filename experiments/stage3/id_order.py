"""用生产端相同的 Guid.CreateVersion7 检查追加资格，不假定同毫秒单调。"""

from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PLAN, ROOT, existing, identity, record, require, scratch, wall  # noqa: E402
from versions import TOOL  # noqa: E402

sys.path.insert(0, str(ROOT / "docs/reference"))
from l0_acceleration import MerkleCache  # noqa: E402
from test_l0_acceleration import entry_at  # noqa: E402
from version_control import merkle_root  # noqa: E402


def generate(mode):
    return json.loads(subprocess.check_output(["dotnet", str(TOOL), "ids", mode]))


def ordering(mode, seed):
    rng = random.Random(seed)
    if mode == "multiple":
        # 同一毫秒的四个独立进程，交错合并各自新建的对象。
        with ThreadPoolExecutor(4) as pool:
            ids = [
                key
                for batch in zip(*pool.map(generate, ["tied"] * 4), strict=True)
                for key in batch
            ][:1700]
    elif mode in ("queue", "mixed", "cold", "sequential"):
        ids = generate("sequential")
        if mode == "queue":
            for offset in range(100, len(ids), 64):
                block = ids[offset : offset + 64]
                rng.shuffle(block)
                ids[offset : offset + 64] = block
    else:
        ids = generate(mode)
    require(len(ids) == len(set(ids)) == 1700, "出现重复 UUID")
    return ids


def observe(mode, seed):
    ids = ordering(mode, seed)
    entries = {key: {**entry_at(i), "object_id": key} for i, key in enumerate(ids)}
    prior = [entries[k] for k in ids[:100]]
    cache = MerkleCache(prior)
    eligible = []
    paths = []
    latency = []
    for i in range(100):
        new = [entries[k] for k in ids[100 + 16 * i : 116 + 16 * i]]
        if mode == "mixed":
            new.append({**prior[0], "relative_path": f"edited/{i}.bin"})
        qualifies = all(v["object_id"] > max(row["object_id"] for row in prior) for v in new)
        eligible.append(int(qualifies))
        before = wall()
        if mode == "cold":
            cache = MerkleCache([*prior, *new])
            kind = "COLD"
        else:
            stats = cache.update(new, [], expected_parent_root=cache.root)
            kind = stats.mode
        latency.append(wall() - before)
        paths.append(kind)
        if mode == "mixed":
            prior[0] = new.pop()
        prior.extend(new)
        require((kind == "APPEND") == bool(qualifies and mode != "cold"), "排序资格和实际路径不符")
    require(cache.root == merkle_root(prior), "追加测试的最终根与参考根不一致")
    return {
        "eligible": sum(eligible),
        "append": paths.count("APPEND"),
        "observations": len(paths),
        "eligible_flags": eligible,
        "paths": paths,
        "latency_ns": latency,
        "root_equal": True,
        "n0": 100,
        "nt": len(prior),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    dest = scratch(args.output) / "id-order.jsonl"
    known = {(r["mode"], r["repeat"]) for r in existing(dest)}
    revision = identity()
    for repeat in range(PLAN["repeats"]):
        for mode in ("sequential", "clock", "multiple", "rollback", "queue", "mixed", "cold"):
            if (mode, repeat) in known:
                continue
            row = observe(mode, PLAN["seed"] + repeat)
            record(dest, {"revision": revision, "mode": mode, "repeat": repeat, **row})
            print("UUIDv7", mode, repeat, row["eligible"], row["append"], flush=True)
