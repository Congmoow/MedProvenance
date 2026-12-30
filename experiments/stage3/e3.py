"""E3 按每个算法与实现使用全新的本地副本，随后立即复读。"""

from __future__ import annotations

import argparse
import ctypes as c
import hashlib
import os
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import orjson

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    HERE,
    MEASURE,
    PLAN,
    PY,
    ROOT,
    existing,
    identity,
    machine,
    rank,
    record,
    require,
    sample_info,
    sample_output,
    sources,
    wall,
)

E3 = PLAN["e3"]
if os.name == "nt":
    copy_file = c.WinDLL("kernel32", use_last_error=True).CopyFileExW
    copy_file.argtypes = [c.c_wchar_p, c.c_wchar_p, c.c_void_p, c.c_void_p, c.c_void_p, c.c_uint32]
    copy_file.restype = c.c_int


def duplicate(source, destination):
    if os.name == "nt":
        # COPY_FILE_FAIL_IF_EXISTS 与 COPY_FILE_NO_BUFFERING。每次独立复制，不清理系统缓存。
        def full_path(path):
            return "\\\\?\\" + str(path).replace("/", "\\")

        if not copy_file(full_path(source), full_path(destination), None, None, None, 0x1001):
            raise OSError(c.get_last_error(), "本地隔离副本创建失败")
    else:
        shutil.copyfile(source, destination)
        if hasattr(os, "posix_fadvise"):
            with destination.open("rb") as fp:
                os.fsync(fp.fileno())
                os.posix_fadvise(fp.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)


def copy_batch(folder, items):
    count = (len(items) + 999) // 1000
    for j in range(count):
        (folder / str(j)).mkdir()
    files = [folder / str(i // 1000) / (str(i) + ".dat") for i in range(len(items))]
    with ThreadPoolExecutor(E3["workers"]) as pool:
        list(pool.map(duplicate, (x.path for x in items), files))
    return list(map(str, files))


def measure(files, algorithm, engine):
    argv = (
        ["dotnet", str(MEASURE), "hash"]
        if engine == "CSHARP_PIPELINES"
        else [*PY, str(HERE / "hash_worker.py"), engine]
    )
    body = orjson.dumps(dict(Algorithm=algorithm, Paths=files, Workers=E3["workers"]))
    child = subprocess.run(argv, input=body, cwd=ROOT, capture_output=True, timeout=3600)
    require(child.returncode == 0, "测量进程失败")
    raw = orjson.loads(child.stdout)
    if engine == "CSHARP_PIPELINES":
        raw["values"] = [
            (s["Size"], s["IoNs"], s["HashNs"], s["TotalNs"], s["Digest"]) for s in raw["values"]
        ]
    return raw


def summarize(raw, sample, algorithm):
    values = raw["values"]
    require(len(values) == len(sample), "数量不符")
    aggregate = hashlib.sha256()
    for origin, (length, _io, _hash, _total, digest) in zip(sample, values, strict=True):
        require(origin.size == length, "字节数不符")
        if algorithm == "SHA-256":
            require(origin.sha == digest, "文件摘要与固定来源不符")
        aggregate.update(bytes.fromhex(digest))
    elapsed = [x[3] for x in values]
    count = len(elapsed)
    group_bytes = sum(row[0] for row in values)
    indices = sorted(
        random.Random(PLAN["seed"]).sample(range(count), min(E3["sample_times"], count))
    )
    return dict(
        wall_ns=raw["wall"],
        cpu_ns=raw["cpu"],
        peak_bytes=raw["peak"],
        file_p50_ns=rank(elapsed, 50),
        file_p95_ns=rank(elapsed, 95),
        file_p99_ns=rank(elapsed, 99),
        io_ns=sum(row[1] for row in values),
        hash_ns=sum(row[2] for row in values),
        files_per_second=round(count * 1e9 / raw["wall"], 4),
        mib_per_second=round(group_bytes * 1e9 / (2**20 * raw["wall"]), 4),
        cpu_core_equivalents=round(raw["cpu"] / raw["wall"], 4),
        output_digest=aggregate.hexdigest(),
        sampled_ns=[elapsed[i] for i in indices],
        file_mean_ns=round(statistics.mean(elapsed)),
    )


def phase(target, collection, n, repeats, trial, datasets=None):
    sample = sources(collection, n, datasets)
    info = sample_info(sample)
    label = f"{collection}/{info['objects']}"
    require(shutil.disk_usage(target).free > info["bytes"] + 2 * 1024**3, "临时目录空间不足")
    path = target / ("pilot-e3.jsonl" if trial else "e3.jsonl")
    history = existing(path)
    known = {}
    done = set()
    for item in history:
        if item["sample"] != label:
            continue
        require(item["selection_digest"] == info["selection_digest"], "抽样发生变化")
        known[item["algorithm"]] = item["output_digest"]
        done.add((item["repeat"], item["engine"], item["algorithm"]))
    worker = machine()
    revision = identity()
    for repeat in range(repeats):
        jobs = [(e, a) for e in E3["engines"] for a in E3["algorithms"]]
        random.Random(PLAN["seed"] + repeat).shuffle(jobs)
        for engine, algorithm in jobs:
            if (repeat, engine, algorithm) in done:
                continue
            base = dict(
                revision=revision,
                sample=label,
                repeat=repeat,
                engine=engine,
                algorithm=algorithm,
                workers=E3["workers"],
                host=worker,
                **info,
            )
            print(label, repeat + 1, engine, algorithm, "创建独立副本", flush=True)
            try:
                with tempfile.TemporaryDirectory(prefix="mvm-e3-", dir=target) as temp:
                    before = wall()
                    files = copy_batch(Path(temp), sample)
                    prep = wall() - before
                    cold = measure(files, algorithm, engine)
                    warm = measure(files, algorithm, engine)
                    one = summarize(cold, sample, algorithm)
                    two = summarize(warm, sample, algorithm)
                    require(
                        one["output_digest"]
                        == two["output_digest"]
                        == known.setdefault(algorithm, one["output_digest"]),
                        "两轮或跨语言摘要不一致",
                    )
                    del cold, warm
                record(
                    path,
                    {
                        **base,
                        "prep_ns": prep,
                        "output_digest": one["output_digest"],
                        "isolation": "COPY_FILE_NO_BUFFERING"
                        if os.name == "nt"
                        else "separate_copy",
                        "independent_copy": one,
                        "immediate_reread": two,
                    },
                )
                print(
                    label,
                    repeat + 1,
                    engine,
                    algorithm,
                    "完成",
                    one["wall_ns"],
                    two["wall_ns"],
                    flush=True,
                )
            except Exception as failure:
                record(
                    target / "failures.jsonl",
                    {"trial": "E3", "error": type(failure).__name__, **base},
                )
                raise RuntimeError("测量失败，已记录实验条件和错误类别") from None


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--datasets", type=Path, help="只读来源目录的绝对路径")
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--group", choices=["all", "1000", "10000", "100000", "ct"], default="all")
    args = parser.parse_args()
    target = sample_output(args.output, args.datasets)
    if args.pilot:
        phase(target, "prostatex", 1000, 1, True, args.datasets)
        return
    pilot = existing(target / "pilot-e3.jsonl")
    require(len({(r["algorithm"], r["engine"]) for r in pilot}) == 6, "请先完成 1K 预验")
    for n in PLAN["sizes"]:
        if args.group in ("all", str(n)):
            phase(target, "prostatex", n, PLAN["repeats"], False, args.datasets)
    if args.group in ("all", "ct"):
        phase(target, "lung-pet-ct-dx", 1000, PLAN["repeats"], False, args.datasets)
        phase(target, "ct-org", None, PLAN["repeats"], False, args.datasets)


if __name__ == "__main__":
    run()
