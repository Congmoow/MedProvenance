"""一次导入、同一工作区的两次独立暂存。保留原计划与已有实测，绝不调用发布接口。"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "experiments/stage3"))

from common import existing, identity, require, sample_info, sample_output, wall  # noqa: E402
from large_review import browser  # noqa: E402
from live_client import Client  # noqa: E402
from native_services import NativeStack  # noqa: E402
from real_read import DESIGN, PLAN, prepare_workspace, select  # noqa: E402
from transport import LocalTransport, get, post  # noqa: E402


def mark(name: str, value: dict, folder: Path):
    with (folder / (name + ".json")).open("x", encoding="utf8", newline="\n") as out:
        json.dump(value, out, ensure_ascii=False, indent=2, sort_keys=True)
        out.write("\n")


def reference_server(stack, directory):
    stack.stop_api()
    stack.process = subprocess.Popen(
        ["dotnet", "MedProvenance.Api.dll"],
        cwd=directory,
        env=stack.appenv,
    )
    stack.wait_for("/healthz")


def exercise(stack, workspace, n):
    transport = LocalTransport(stack.api)
    stack.callback(transport.close)
    client = Client(stack, transport=transport)
    version = get(client, workspace)["lock_version"]
    t0 = wall()
    response = post(
        client,
        workspace + "/staging",
        dict(
            expected_workspace_lock_version=version,
            stage_all=True,
        ),
    )
    t1 = wall()
    require(len(response["items"]) == n, "暂存数量不符")
    staging_digest = response["staging_digest"]
    del response
    preview = get(client, workspace + "/staging/preview")
    t2 = wall()
    require(
        preview["valid"]
        and preview["result_entry_count"] == preview["selected_object_count"] == n
        and preview["staging_digest"] == staging_digest
        and preview["workspace_lock_version"] == version + 1,
        "候选成员或冻结修订不符",
    )
    memory = psutil.Process(stack.process.pid).memory_info()
    return (
        client,
        preview,
        {
            "stage_ns": t1 - t0,
            "preview_ns": t2 - t1,
            "total_ns": t2 - t0,
            "api_peak_bytes": getattr(memory, "peak_wset", None),
            "retries": transport.retries,
        },
    )


def save_semantics(stack, samples, digest, folder):
    # 只在本地按固定位置保留同步语义摘要，供独立的像素质检结果比对，禁止随报告提交。
    pairs = stack.db.execute("""
        SELECT after_json->>'sha256', after_json->>'semantic_digest' FROM audit_events
        WHERE action='IMPORT_CHECK' AND resource_type='FILE_OBJECT'
          AND after_json->>'pending_deep_check'='true'
    """).fetchall()
    values = dict(pairs)
    require(len(pairs) == len(values) == len(samples), "同步头检查数量不符")
    with (folder / "header-digests.bin").open("xb") as output:
        output.write(bytes.fromhex(digest))
        for item in samples:
            encoded = bytes.fromhex(values[item.sha])
            require(len(encoded) == 32, "头摘要长度错误")
            output.write(encoded)


def run(args):
    folder = sample_output(args.output, args.datasets)
    require(not any(folder.iterdir()), "本次补测需要独立空目录")
    before = args.control.resolve(strict=True)
    baseline = before / "MedProvenance.Application.dll"
    require(
        hashlib.sha256(baseline.read_bytes()).hexdigest() == args.control_sha256, "对照程序有变"
    )
    group = next(g for g in PLAN["groups"] if g["name"] == "mr")
    source = select(group, args.pilot, args.datasets)
    info = sample_info(source)
    if not args.pilot:
        records = existing(ROOT / "docs/reviews/stage3/raw/real-read.jsonl")
        require(
            any(
                r["design"] == DESIGN
                and r["group"] == "mr"
                and all(r[k] == v for k, v in info.items())
                for r in records
            ),
            "输入选集不符",
        )
    n = len(source)
    print("已核对输入", n, "份", flush=True)
    with NativeStack(folder, args.tools.resolve(strict=True)) as stack:
        stack.start()
        c, p, w, _, refs, _, elapsed = prepare_workspace(stack, group, source)
        require(len(refs) == n, "导入对象数量不符")
        c.transport.close()
        del refs
        save_semantics(stack, source, info["selection_digest"], folder)
        gc.collect()
        reference_server(stack, before)
        control, old, left = exercise(stack, w, n)
        print("修改前暂存与预览秒", round(left["total_ns"] / 1e9, 3), flush=True)
        # 用正式撤销接口清空选择，不改变待审修订或原始对象。
        reset = post(
            control,
            w + "/staging:unstage-batch",
            dict(
                expected_workspace_lock_version=old["workspace_lock_version"],
                unstage_all=True,
            ),
        )
        require(not reset["items"], "对照暂存未复位")
        control.transport.close()
        stack.stop_api()
        gc.collect()
        stack.start_api()
        _, new, right = exercise(stack, w, n)
        print("修改后暂存与预览秒", round(right["total_ns"] / 1e9, 3), flush=True)
        require(new["workspace_lock_version"] == old["workspace_lock_version"] + 2, "修订数量错误")
        require(
            {**old, "workspace_lock_version": new["workspace_lock_version"]} == new, "预览内容变化"
        )
        view = browser(stack, p, w, new)
        require(
            stack.db.execute("SELECT count(*) FROM release_requests").fetchone() == (0,), "意外发布"
        )
        mark(
            "stage-review",
            dict(
                revision=identity(),
                design=DESIGN,
                pilot=args.pilot,
                **info,
                import_ns=elapsed,
                control_application_sha256=args.control_sha256,
                control=left,
                candidate=right,
                same_candidate=True,
                release_requests=0,
                portal=view,
            ),
            folder,
        )
    print("暂存对照 PASS 冻结摘要、候选与汇总一致，网页翻页核对通过", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("datasets", "output", "tools", "control"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--control-sha256", required=True)
    parser.add_argument("--pilot", action="store_true")
    try:
        run(parser.parse_args())
    except Exception as exc:
        import traceback

        lines = [
            f.lineno for f in traceback.extract_tb(exc.__traceback__) if f.filename == __file__
        ]
        raise SystemExit(f"补测中止 {type(exc).__name__}，阶段行号 {lines}") from None
