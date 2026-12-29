"""在受控物理文件和不同逻辑规模下，实测授权读取及本地、只读和中心路径。"""

from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

import orjson

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PLAN, PY, ROOT, existing, identity, record, require, scratch, wall  # noqa: E402
from services import artifacts, isolated, measurements  # noqa: E402

sys.path.insert(0, str(ROOT / "packages/sdk-python/src"))
from live_cache import CachePair  # noqa: E402
from live_client import Client  # noqa: E402
from run_a5 import poll  # noqa: E402

from medprovenance_sdk import AuthorizedDataset, SnapshotPin  # noqa: E402


def post(c, path, body, status=200):
    request = urllib.request.Request(
        c.stack.api + path,
        data=orjson.dumps(body),
        headers={
            "Authorization": "Bearer " + c.token,
            "Idempotency-Key": str(uuid.uuid4()),
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=900) as response:
        require(response.status == status, "写入请求状态异常")
        return orjson.loads(response.read())


def get_raw(c, path):
    request = urllib.request.Request(
        c.stack.api + path, headers={"Authorization": "Bearer " + c.token}
    )
    with urllib.request.urlopen(request, timeout=900) as response:
        require(response.status == 200, "读取请求状态异常")
        return response.read()


def generate(folder):
    subprocess.run(
        [
            *PY,
            "docs/contracts/validation/generate_imaging.py",
            "--output",
            str(folder),
            "--count",
            "111",
            "--side",
            "160",
            "--seed",
            str(PLAN["seed"]),
        ],
        cwd=ROOT,
        check=True,
        stdout=subprocess.DEVNULL,
    )


def seed(stack, n, *, capture=None):
    folder = stack.temp / f"objects-{n}"
    generate(folder)
    c = Client(stack)
    p, first = c.new_dataset()
    w = "/workspaces/" + c.send(p + "/workspaces", {}, status=201)["id"]
    files = {}
    groups = []
    chosen = []
    before = wall()
    for i, source in enumerate(sorted(folder.glob("*.dcm"))):
        subject = (
            first
            if i == 0
            else c.send(
                p + "/subjects", dict(deidentification_profile="synthetic-test"), status=201
            )
        )
        raw = source.read_bytes()
        item = c.upload(p, raw, subject, relative_path=f"case-{i}/base.dcm")
        files[item["sha256"]] = raw
        groups.append((subject, item))
        if i < PLAN["e1e"]["reads"]:
            chosen.append(item["object_id"])
    require(len(files) == 111, "物理文件应各不相同")
    count = 0
    version = 0

    def edit(states):
        nonlocal version, count
        changes = [
            dict(object_id=s["object_id"], after_state=s, source_layer="raw-imaging")
            for s in states
        ]
        parsed = post(
            c, w + "/changes:batch", dict(expected_workspace_lock_version=version, items=changes)
        )
        require(parsed["recorded_count"] == len(states), "写入量错误")
        if capture is not None:
            capture(w, count, states)
        version = parsed["workspace_lock_version"]
        count += len(states)

    edit([item["state"] for sub, item in groups])
    rows = []
    for index, (subject, item) in enumerate(groups):
        size = n // 111 + int(index < n % 111)
        for j in range(1, size):
            rows.append(
                dict(
                    subject_id=subject["id"],
                    expected_sha256=item["sha256"],
                    file_object_id=item["file_object_id"],
                    role="image",
                    object_type="IMAGE",
                    relative_path=f"case-{index}/{j}.dcm",
                    stable_key=f"m-{index}-{j}",
                )
            )
            if len(rows) == 1000:
                bulk(c, p, rows, edit)
                rows = []
        if index % 10 == 9:
            c.token = stack.login("steward-1")["access_token"]
    if rows:
        bulk(c, p, rows, edit)
    require(count == n, "登记成员数不符")
    prep_ns = wall() - before
    stage = post(c, w + "/staging", dict(expected_workspace_lock_version=version, stage_all=True))
    require(len(stage["items"]) == n, "暂存成员数不符")
    version = stage["workspace_lock_version"]
    del stage
    preview = orjson.loads(get_raw(c, w + "/staging/preview"))
    require(preview["valid"] and preview["result_entry_count"] == n, "暂存预览不符")
    started = wall()
    body = dict(expected_workspace_lock_version=version, message="E1e")
    result = post(c, w + "/commit", body, 202)
    commit = poll(c, result, timeout=1600)
    duration = wall() - started
    detail = c.send(p + "/commits/" + commit["commit_id"])
    require(detail["entry_count"] == n and detail["case_shard_count"] == 111, "快照规模不符")
    pin = SnapshotPin(
        detail["dataset_id"], detail["id"], detail["manifest_digest"], detail["merkle_root"]
    )
    return (
        c,
        pin,
        chosen,
        files,
        dict(
            prepare_ns=prep_ns,
            commit_ns=duration,
            unique_files=len(files),
            unique_bytes=sum(len(v) for v in files.values()),
            cases=111,
            auto_clean=preview["semantic_triage"]["auto_clean_count"],
            needs_review=preview["semantic_triage"]["review_required_count"],
        ),
    )


def bulk(c, p, rows, edit):
    value = post(c, p + "/objects:batch-register", dict(items=rows), 201)
    require(len(value["items"]) == len(rows), "批次不完整")
    edit([x["state"] for x in value["items"]])


def measure(cache, c, pin, chosen, files, tier):
    base = cache.local if tier == "LOCAL" else cache.lab
    if tier != "ORIGIN":
        for key, data in files.items():
            (base / (key + ".blob")).write_bytes(data)
    t = wall()
    ds = AuthorizedDataset(
        c.stack.api,
        lambda: c.token,
        pin,
        filters={"object_ids": chosen},
        cache_url=cache.url,
        proof_mode="object",
    )
    resolve_ns = wall() - t
    require(len(ds) == len(chosen), "授权成员不符")
    samples = []
    independent_sha_cpu_ns = 0
    first_ready_ns = None
    cpu = time.process_time_ns()
    start = wall()
    for i in range(len(ds)):
        member, content, stats = ds.read(i)
        if i == 0:
            first_ready_ns = wall() - t
        require(stats.source == tier and stats.alerts == 0, "缓存实际路径不符")
        before = time.thread_time_ns()
        digest = hashlib.sha256(content).hexdigest()
        independent_sha_cpu_ns += time.thread_time_ns() - before
        require(
            digest == member.sha256 and content == files[member.sha256],
            "文件验证失败",
        )
        samples.append([stats.elapsed_ns, stats.proof_bytes, stats.sibling_bytes, stats.file_bytes])
    elapsed = wall() - start
    return {
        "source": tier,
        "requests": len(ds),
        "view_bytes": ds.view_bytes,
        "resolution_ns": resolve_ns,
        "first_verified_member_ns": first_ready_ns,
        "reader_cpu_ns": time.process_time_ns() - cpu,
        "independent_sha_cpu_ns": independent_sha_cpu_ns,
        "elapsed_ns": elapsed,
        "samples": samples,
        "subset_digest": ds.subset_manifest_digest,
    }


def run(target, tools, pilot):
    output = target / ("pilot-e1e.jsonl" if pilot else "e1e.jsonl")
    done = {r["n"] for r in existing(output)}
    revision = identity()
    if not pilot:
        require(len(existing(target / "pilot-e1e.jsonl")) == 1, "请先通过 1K 稀疏验收")
    for n in [1000] if pilot else PLAN["sizes"]:
        if n in done:
            continue
        print("E1e 快照准备", n, flush=True)
        with isolated(target, tools) as (stack, trace):
            stack.start_worker()
            c, pin, chosen, files, details = seed(stack, n)
            rows = []
            for r in range(1 if pilot else PLAN["repeats"]):
                for tier in PLAN["e1e"]["states"]:
                    with CachePair.trial(stack, str(r) + "-" + tier) as pair:
                        rows.append(dict(repeat=r, **measure(pair, c, pin, chosen, files, tier)))
                        print("E1e 通过", n, r, tier, flush=True)
            require(len({x["subset_digest"] for x in rows}) == 1, "成员选择漂移")
            metrics = measurements(trace)
            record(
                output,
                dict(
                    revision=revision,
                    n=n,
                    synthetic=True,
                    **details,
                    observations=metrics,
                    binaries=artifacts(tools),
                    rows=rows,
                ),
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--tools", type=Path)
    parser.add_argument("--pilot", action="store_true")
    args = parser.parse_args()
    run(scratch(args.output), args.tools, args.pilot)
