"""可复跑的合成算法核实验；不测 Commit、文件 I/O 或数据库。

输出新文件，拒绝覆盖已有记录。默认 3 个规模、每组 5 次重复。
仅输入生成在计时外；父缓存初建单列，暖更新不包含初建；全量对照含 JCS。
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import platform
import statistics
import sys
import time
import tracemalloc
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from l0_acceleration import MerkleCache
from test_l0_acceleration import materialize_case
import version_control as full


def timed(fn):
    wall, cpu = time.perf_counter(), time.process_time()
    value = fn()
    return value, {"wall_seconds": time.perf_counter() - wall,
                   "process_cpu_seconds": time.process_time() - cpu}


def measured_full(entries):
    real_sha, calls = hashlib.sha256, 0
    def counted(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_sha(*args, **kwargs)
    with patch.object(full.hashlib, "sha256", counted):
        root, timing = timed(lambda: full.merkle_root(entries))
    return root, {**timing, "sha256_calls": calls}


def fit(xs, ys):
    xm, ym = statistics.mean(xs), statistics.mean(ys)
    slope = sum((x-xm)*(y-ym) for x,y in zip(xs,ys)) / sum((x-xm)**2 for x in xs)
    intercept = ym - slope*xm
    residuals = [y - (intercept+slope*x) for x,y in zip(xs,ys)]
    total = sum((y-ym)**2 for y in ys)
    return {"slope": slope, "intercept": intercept,
            "r_squared": 1-sum(r*r for r in residuals)/total if total else None,
            "residuals": residuals, "points": len(xs)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sizes", type=int, nargs="+", default=[1000, 10000, 100000])
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    if args.output.exists() or args.repeats < 1 or any(n < 3 for n in args.sizes):
        ap.error("输出必须为新文件，规模至少 3，重复次数至少 1")
    started_at = datetime.now(timezone.utc).isoformat()
    sources = [HERE / name for name in ("version_control.py", "l0_acceleration.py",
                                        "test_l0_acceleration.py", "run_l0_benchmark.py")]
    source_hashes = {p.relative_to(HERE.parents[1]).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in sources}
    rows = []
    for n in args.sizes:
        for group, extra in (("A", {"replace_indices": [0,n//2,n-1]}),
                             ("B", {"append_count": 3}), ("C", {"insert_at_front": True})):
            before, updates, deletes, after = materialize_case({"initial_count": n, **extra})
            samples = []
            for repeat in range(args.repeats):
                cache, init = timed(lambda: MerkleCache(before))
                stats, warm = timed(lambda: cache.update(updates, deletes, expected_parent_root=cache.root))
                expected, baseline = measured_full(after)
                if cache.root != expected:
                    raise AssertionError(f"root mismatch {n} {group} {repeat}")
                total_internal = stats.internal_hash_calls + stats.reused_internal_nodes
                samples.append({"repeat": repeat, "cache_initialization": init,
                                "full_rebuild": baseline, "warm_update": warm,
                                "mode": stats.mode, "leaf_hash_calls": stats.leaf_hash_calls,
                                "internal_hash_calls": stats.internal_hash_calls,
                                "incremental_sha256_calls": stats.sha256_calls,
                                "node_reuse_rate": stats.reused_internal_nodes/total_internal if total_internal else None,
                                "root_equal": True})
                del cache
            # 内存单独一轮，避免 tracemalloc 插桩污染上面的耗时。
            tracemalloc.start()
            cache = MerkleCache(before)
            cached_bytes, init_peak = tracemalloc.get_traced_memory()
            tracemalloc.reset_peak()
            cache.update(updates, deletes, expected_parent_root=cache.root)
            _, warm_peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            rows.append({"group": group, "parent_member_count": n, "current_member_count": len(after),
                         "delta": len(updates)+len(deletes), "root": cache.root, "samples": samples,
                         "python_allocations": {"cache_resident_bytes": cached_bytes,
                             "initialization_peak_bytes": init_peak, "warm_total_peak_bytes": warm_peak,
                             "warm_extra_peak_bytes": max(0,warm_peak-cached_bytes)},
                         "commit_p95_seconds": None, "file_io_seconds": None})
            del cache
            print(f"N_parent={n} group={group}: roots agree in {args.repeats} repeats", flush=True)
    fits = []
    if len(set(args.sizes)) >= 3:
        for group in ("A","B","C"):
            points = [r for r in rows if r["group"] == group]
            for metric in ("sha256_calls", "wall_seconds"):
                xs = [r["current_member_count"] for r in points]
                ys = [statistics.median(s["full_rebuild"][metric] for s in r["samples"]) for r in points]
                fits.append({"group":group,"path":"full_rebuild","x":"current_member_count","y":metric,**fit(xs,ys)})
            xs = [math.log2(r["current_member_count"]) if group in {"A","B"} else r["current_member_count"] for r in points]
            ys = [statistics.median(s["incremental_sha256_calls"] for s in r["samples"]) for r in points]
            fits.append({"group":group,"path":"warm_update","x":"log2(current_member_count)" if group in {"A","B"} else "current_member_count","y":"sha256_calls",**fit(xs,ys)})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if any(hashlib.sha256((HERE.parents[1]/p).read_bytes()).hexdigest() != digest
           for p, digest in source_hashes.items()):
        raise RuntimeError("测量期间源码发生变化，不能发布此结果")
    result = {"scope":"合成算法核；不代表 Commit、真实文件 I/O、Rust 或服务性能", "python":sys.version,
              "started_at_utc":started_at,"completed_at_utc":datetime.now(timezone.utc).isoformat(),
              "source_sha256":source_hashes,
              "platform":platform.platform(),"sizes":args.sizes,"repeats":args.repeats,
              "measurement_notes":["全量路径用未修改的 merkle_root；SHA 计数包装器有插桩成本。",
                  "暖更新使用独占可变内存缓存；初建、持久化和历史缓存复制不在暖时间内，初建单列。",
                  "输入为内存合成元数据，未测文件 I/O；没有 Commit p95。",
                  "tracemalloc 单独测 Python 分配，不等于进程 RSS，也不包含已在测量前生成的输入对象。",
                  "每点重复的中位数用于三点拟合；高 R² 不证明渐近复杂度。"],
              "rows":rows,"fits":fits}
    with args.output.open("x",encoding="utf-8") as f:
        json.dump(result,f,ensure_ascii=False,indent=2);f.write("\n")
    print(f"Saved {len(rows)} groups to {args.output}",flush=True)


if __name__ == "__main__":
    main()
