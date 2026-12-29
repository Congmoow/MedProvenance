"""E1b 在新建的原生 PostgreSQL 实例上驱动正式 CommitProcessor 的准备及定稿。"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import orjson
import psutil

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import HERE, PLAN, ROOT, existing, identity, record, require, scratch  # noqa: E402
from native_pg import cluster  # noqa: E402

TOOL = HERE / "Competition/bin/Release/net10.0/MedProvenance.Competition.dll"
LIMIT = PLAN["e1b"]


def series(pilot):
    if pilot:
        for w, overlap, refs, sync in (
            (1, 0, 1, False),
            (4, 0, 1, True),
            (4, 10, 1, False),
            (4, 0, 4, True),
        ):
            yield dict(
                N=1000, W=w, Jobs=w if sync else 8, Refs=refs, Overlap=overlap, Sync=sync, repeat=0
            )
        return
    for n, workers, k, repeats in [
        (LIMIT["main_size"], LIMIT["main_workers"], LIMIT["main_jobs"], PLAN["repeats"]),
        (
            LIMIT["boundary_size"],
            LIMIT["boundary_workers"],
            LIMIT["boundary_jobs"],
            LIMIT["boundary_repeats"],
        ),
    ]:
        for w in workers:
            for refs in LIMIT["parallel_refs"]:
                if w == 1 and refs != 1:
                    continue
                for overlap in LIMIT["overlap_percent"]:
                    for sync in (True, False):
                        if sync and w == 1:
                            continue
                        rounds = (
                            LIMIT["synchronized_rounds"]
                            if sync and n == LIMIT["main_size"]
                            else repeats
                        )
                        for repeat in range(rounds):
                            yield dict(
                                N=n,
                                W=w,
                                Jobs=w if sync else k,
                                Refs=refs,
                                Overlap=overlap,
                                Sync=sync,
                                repeat=repeat,
                            )


def measure(folder, db, port, password, parameters):
    path = folder / "content"
    path.mkdir()
    settings = {k: v for k, v in parameters.items() if k != "repeat"}
    payload = dict(
        **settings,
        Port=port,
        Directory=str(path),
        Seed=PLAN["seed"] + parameters["repeat"],
        RetryLimit=LIMIT["extra_attempts"],
        BaseDelayMs=LIMIT["backoff_ms"],
        MaxDelayMs=LIMIT["max_backoff_ms"],
        JitterMs=LIMIT["jitter_ms"],
    )
    postmaster = int((folder / "pg-data/postmaster.pid").read_text("ascii").splitlines()[0])
    master = psutil.Process(postmaster)
    resources = {}
    peak = 0
    count = 0
    deadline = time.monotonic() + 6 * 3600
    require(db.execute("SHOW fsync").fetchone() == ("on",), "数据库未启用持久化")
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(
            ("MVM_", "PG", "OIDC__", "STORAGE__", "DATABASE__", "CHAIN__", "SIGNER__")
        )
    }
    env["MVM_STUDY_APP_PASSWORD"] = password
    # 采样进程的 CPU 与工作集包含根版本初始化，另行保存提交时间窗的客户端数据。
    with tempfile.TemporaryFile(dir=folder) as raw, tempfile.TemporaryFile(dir=folder) as failures:
        with subprocess.Popen(
            ["dotnet", str(TOOL)],
            cwd=ROOT,
            env=env,
            stdin=subprocess.PIPE,
            stdout=raw,
            stderr=failures,
        ) as p:
            try:
                p.stdin.write(orjson.dumps(payload))
                p.stdin.close()
                while p.poll() is None:
                    if time.monotonic() > deadline:
                        raise TimeoutError("并发实验超出单组预算")
                    rss = 0
                    for server in [master, *master.children()]:
                        try:
                            with server.oneshot():
                                cpu = server.cpu_times()
                                counters = server.io_counters()
                                rss += server.memory_info().rss
                                resources[server.pid] = (
                                    cpu.user + cpu.system,
                                    counters.read_bytes,
                                    counters.write_bytes,
                                )
                        except (psutil.AccessDenied, psutil.NoSuchProcess):
                            continue
                    peak = max(peak, rss)
                    count += 1
                    time.sleep(0.25)
            finally:
                if p.poll() is None:
                    p.terminate()
                    p.wait(30)
            if p.returncode != 0:
                failures.seek(0)
                issues = failures.read().decode("utf8", errors="replace").splitlines()
                for issue in issues:
                    if issue.startswith("并发试验失败 "):
                        print(issue, flush=True)
                raise RuntimeError("并发试验子进程未正常完成")
        raw.seek(0)
        result = orjson.loads(raw.read())
    expected = result["successes"] + 1
    commits, ids = db.execute("SELECT count(*),count(DISTINCT id) FROM dataset_commits").fetchone()
    require(ids == commits == expected, "并发提交计数不符")
    require(
        db.execute("SELECT count(*) FROM audit_events WHERE action='REF_ADVANCED'").fetchone()[0]
        == expected,
        "缺少分支推进审计",
    )
    require(len(result["rows"]) == parameters["Jobs"], "逻辑请求未排空")
    return {
        **result,
        "pg_cpu_seconds": sum(x[0] for x in resources.values()),
        "pg_read_bytes": sum(x[1] for x in resources.values()),
        "pg_write_bytes": sum(x[2] for x in resources.values()),
        "pg_rss_sum_peak": peak,
        "pg_process_samples": count,
    }


def run(target, pilot, group):
    file = target / ("pilot-competition.jsonl" if pilot else "competition.jsonl")
    if not pilot:
        require(len(existing(target / "pilot-competition.jsonl")) == 4, "先完成 1K 并发预验")
    revision = identity()
    done = {r["run"] for r in existing(file)}
    for spec in series(pilot):
        if group != "all" and group != str(spec["N"]):
            continue
        run_id = "-".join(map(str, spec.values()))
        if run_id in done:
            continue
        require(shutil.disk_usage(target).free > 20 * 1024**3, "本轮需要至少 20 GiB 可用空间")
        print("并发组", run_id, flush=True)
        try:
            with tempfile.TemporaryDirectory(prefix="mvm-competition-", dir=target) as workspace:
                folder = Path(workspace)
                with cluster(folder) as (conn, port, secret):
                    result = measure(folder, conn, port, secret, spec)
            record(file, dict(revision=revision, run=run_id, config=spec, **result))
            print(
                "并发组通过",
                run_id,
                result["successes"],
                result["attempts"],
                result["elapsed_ns"],
                flush=True,
            )
        except Exception as error:
            record(
                target / "failures.jsonl",
                dict(
                    trial="competition", run=run_id, revision=revision, error=type(error).__name__
                ),
            )
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--group", choices=("all", "10000", "100000"), default="all")
    args = parser.parse_args()
    run(scratch(args.output), args.pilot, args.group)
