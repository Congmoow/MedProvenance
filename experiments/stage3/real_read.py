"""仅在本机隔离服务中导入获准子集。保留真实质控状态，只输出整组统计。"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import shutil
import sys
import tempfile
import time
import traceback
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import nibabel
import numpy as np
import orjson
import pydicom

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    ROOT,
    Source,
    existing,
    identity,
    record,
    require,
    sample_info,
    scratch,
    wall,
)
from e3 import phase  # noqa: E402
from services import artifacts, isolated  # noqa: E402
from transport import LocalTransport, get, post  # noqa: E402

sys.path.insert(0, str(ROOT / "packages/sdk-python/src"))
from live_cache import CachePair  # noqa: E402
from live_client import Client  # noqa: E402
from run_a5 import poll  # noqa: E402

from medprovenance_sdk import AuthorizedDataset, SnapshotPin  # noqa: E402

SPEC = Path(__file__).with_name("real-read-plan.json").read_bytes()
PLAN = orjson.loads(SPEC)
DESIGN = hashlib.sha256(SPEC).hexdigest()


def select(group, pilot, datasets=None):
    chosen = {}
    base = (datasets if datasets is not None else ROOT / "datasets").resolve(strict=True)
    for collection, kinds in group["sources"].items():
        name = (base / (collection + "-subset")).resolve(strict=True)
        require(name.parent == base, "来源目录越界")
        manifest_path = (name / "SOURCE_MANIFEST.json").resolve(strict=True)
        require(manifest_path.parent == name, "清单路径越界")
        manifest = orjson.loads(manifest_path.read_bytes().removeprefix(b"\xef\xbb\xbf"))
        for row in manifest["files"]:
            kind = row.get("modality") or row.get("kind")
            if kind not in kinds:
                continue
            path = name / row["rel_path"]
            require(
                not Path(row["rel_path"]).is_absolute()
                and ".." not in path.parts
                and path.is_relative_to(name),
                "来源路径越界",
            )
            path = path.resolve(strict=True)
            require(path.is_relative_to(name), "文件实际路径超出本批来源")
            key = row.get("patient_id")
            if key is None:
                key = row["case_id"]
            require(type(key) in (int, str) and str(key).strip(), "病例身份缺失")
            case = f"{collection}-{key}"
            item = Source(path, row["sha256"], row["size_bytes"], case, kind)
            chosen.setdefault(item.sha, item)
    n = group["objects"]
    if pilot and group["name"] == "mr":
        n = PLAN["preflight_count"]
    require(len(chosen) >= n, "授权输入数量不足")
    return [chosen[key] for key in sorted(chosen)[:n]]


def decode(raw, kind):
    if kind == "MR":
        pixels = pydicom.dcmread(io.BytesIO(raw)).pixel_array
        require(pixels.ndim >= 2 and pixels.size, "DICOM 解码失败")
    else:
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
            header = nibabel.FileHolder(fileobj=stream)
            volume = nibabel.Nifti1Image.from_file_map({"image": header})
            pixels = np.asanyarray(volume.dataobj[:, :, volume.shape[2] // 2])
            require(pixels.ndim == 2 and pixels.size, "NIfTI 解码失败")
    return wall()


def ingest(stack, group, source, *, review=None):
    transport = LocalTransport(stack.api)
    stack.callback(transport.close)
    c = Client(stack, transport=transport)
    p, first = c.new_dataset(True)
    cases = {}
    w = "/workspaces/" + c.send(p + "/workspaces", {}, status=201)["id"]
    for sample in source:
        if sample.case not in cases:
            cases[sample.case] = (
                first
                if not cases
                else c.send(
                    p + "/subjects", dict(deidentification_profile="tcia-idc-ps315-v1"), status=201
                )
            )
    size = PLAN["preflight_count"]
    refs = {}
    before = wall()
    version = 0

    def upload(pair):
        number, sample = pair
        raw = sample.path.read_bytes()
        require(
            len(raw) == sample.size and hashlib.sha256(raw).hexdigest() == sample.sha, "原文变化"
        )
        suffix = ".dcm" if sample.kind == "MR" else ".nii.gz"
        result = c.upload(p, raw, cases[sample.case], relative_path=f"study/{number:07d}" + suffix)
        require(
            result["sha256"] == sample.sha and sample.size == result["size_bytes"], "导入结果不符"
        )
        return result["state"]

    workers = PLAN["ingestion_workers"] if group["name"] == "mr" else 1
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for offset in range(0, len(source), size):
            batch = source[offset : offset + size]
            c.token = stack.login("steward-1")["access_token"]
            resp = post(
                c,
                p + "/files/preflight",
                dict(files=[dict(sha256=s.sha, size_bytes=s.size) for s in batch]),
            )
            require(
                len(resp["missing_in_dataset"]) == len(batch) and not resp["existing_in_dataset"],
                "新建数据集预检结果不符",
            )
            states = list(pool.map(upload, enumerate(batch, offset)))
            for state in states:
                refs[state["sha256"]] = state["object_id"]
            edit = post(
                c,
                w + "/changes:batch",
                dict(
                    expected_workspace_lock_version=version,
                    items=[
                        dict(object_id=k["object_id"], after_state=k, source_layer="raw-imaging")
                        for k in states
                    ],
                ),
            )
            require(edit["recorded_count"] == len(batch), "编辑写入数量不足")
            version = edit["workspace_lock_version"]
            print("已登记", len(refs), "/", len(source), flush=True)
    uploaded = wall() - before
    require(len(refs) == len(source), "对象身份不唯一")
    t = wall()
    result = post(c, w + "/staging", dict(expected_workspace_lock_version=version, stage_all=True))
    version = result["workspace_lock_version"]
    require(len(result["items"]) == len(source), "暂存数量不符")
    del result
    preview = get(c, w + "/staging/preview")
    require(preview["valid"] and preview["result_entry_count"] == len(source), "预览结果不符")
    triage = preview["semantic_triage"]
    elapsed = wall() - t
    if review is not None:
        review(stack, p, w, preview)
        c.token = stack.login("steward-1")["access_token"]
    stack.start_worker()
    t = wall()
    job = post(
        c, w + "/commit", dict(expected_workspace_lock_version=version, message="授权取件对照"), 202
    )
    commit = poll(c, job, timeout=2400)
    committed = wall() - t
    path = p + "/commits/" + commit["commit_id"]
    detail = c.send(path)
    pin = SnapshotPin(
        detail["dataset_id"], detail["id"], detail["manifest_digest"], detail["merkle_root"]
    )
    require(
        detail["entry_count"] == len(refs) and detail["case_shard_count"] == len(cases),
        "快照规模偏移",
    )
    pending = stack.db.execute("""SELECT count(*) FROM audit_events
        WHERE action='IMPORT_CHECK' AND after_json->>'pending_deep_check'='true'""").fetchone()[0]
    return (
        c,
        pin,
        refs,
        dict(
            upload_ns=uploaded,
            stage_ns=elapsed,
            commit_ns=committed,
            pending_at_import=pending,
            auto_clean=triage["auto_clean_count"],
            needs_review=triage["review_required_count"],
        ),
    )


def export(c, pin, refs, by_sha):
    c.token = c.stack.login("steward-1")["access_token"]
    path = f"/datasets/{pin.dataset_id}/commits/{pin.commit_id}/exports"
    before = wall()
    job = post(
        c,
        path,
        dict(expected_manifest_digest=pin.manifest_digest, object_ids=list(refs.values())),
        202,
    )
    accepted = wall()
    while True:
        row = get(c, "/exports/" + job["id"])
        if row["status"] == "COMPLETED":
            break
        require(row["status"] in ("RUNNING", "PENDING"), "服务端导出未完成")
        require(wall() - before < 3200 * 10**9, "服务端导出等待超时")
        time.sleep(2 if len(refs) > 1000 else 0.4)
    ready = wall()
    require(
        row["download_url"].startswith("/api/v1/downloads/")
        and row["manifest_digest"] == pin.manifest_digest,
        "导出绑定错误",
    )
    req = urllib.request.Request(
        c.stack.origin + row["download_url"], headers={"Authorization": "Bearer " + c.token}
    )
    with tempfile.TemporaryFile(dir=c.stack.temp) as archive:
        with urllib.request.urlopen(req, timeout=1800) as stream:
            first = stream.read(1)
            ttfb = wall()
            require(first, "导出正文为空")
            archive.write(first)
            shutil.copyfileobj(stream, archive, 1 << 20)
        size = archive.tell()
        downloaded = wall()
        seen = set()
        first_frame = None
        with zipfile.ZipFile(archive) as bundle:
            raw = bundle.read("subset.json")
            require(
                hashlib.sha256(raw).hexdigest() == row["subset_manifest_digest"], "导出清单摘要变化"
            )
            entries = orjson.loads(raw)["entries"]
            require(len(entries) + 1 == len(bundle.filelist) == len(refs) + 1, "导出数量不符")
            for entry in entries:
                sha = entry["sha256"]
                require(sha not in seen and refs[sha] == entry["object_id"], "导出成员被替换")
                content = bundle.read("files/" + entry["relative_path"])
                require(
                    len(content) == by_sha[sha].size and hashlib.sha256(content).hexdigest() == sha,
                    "导出原文不符",
                )
                if first_frame is None:
                    first_frame = decode(content, by_sha[sha].kind)
                seen.add(sha)
            require(len(seen) == len(refs), "导出不完整")
        end = wall()
    return dict(
        archive_bytes=size,
        accepted_ns=accepted - before,
        ready_ns=ready - before,
        download_ttfb_ns=ttfb - ready,
        transfer_ns=downloaded - ready,
        first_frame_ns=first_frame - before,
        unpack_verify_ns=end - downloaded,
        elapsed_ns=end - before,
        checked=len(seen),
    )


def trial(c, pin, chosen, refs, mode, repeat):
    c.token = c.stack.login("steward-1")["access_token"]
    by_sha = {item.sha: item for item in chosen}
    with CachePair.trial(c.stack, str(repeat) + "-" + mode.replace("_", "-")) as pair:
        if mode != "ORIGIN":
            where = pair.lab if mode == "LAN" else pair.local
            for sample in chosen:
                item = where / (sample.sha + ".blob")
                shutil.copyfile(sample.path, item)
                if mode == "DAMAGED_LOCAL":
                    with item.open("rb+") as stream:
                        first = stream.read(1)
                        stream.seek(0)
                        stream.write(bytes([first[0] ^ 1]))
        start = wall()
        ds = AuthorizedDataset(
            c.stack.api,
            lambda: c.token,
            pin,
            filters={"object_ids": [refs[s.sha] for s in chosen]},
            cache_url=pair.url,
            proof_mode="object",
            timeout=600,
        )
        resolution = wall() - start
        require(len(ds) == len(chosen), "待取集合规模不符")
        seen = set()
        rows = []
        first_frame = None
        cpu = time.process_time_ns()
        for i in range(len(ds)):
            member, data, stats = ds.read(i)
            sha = member.sha256
            require(sha not in seen and member.object_id == refs[sha], "返回了意外成员")
            require(sha in by_sha and len(data) == by_sha[sha].size, "取件大小不符")
            begin = time.thread_time_ns()
            actual = hashlib.sha256(data).hexdigest()
            hash_ns = time.thread_time_ns() - begin
            require(actual == sha, "客户端独立摘要不一致")
            if first_frame is None:
                first_frame = decode(data, by_sha[sha].kind)
            if mode == "DAMAGED_LOCAL":
                require(stats.alerts == 1 and stats.source == "ORIGIN", "缓存损坏却未阻断并回源")
            else:
                require(stats.alerts == 0 and stats.source == mode, "缓存层级不符")
            seen.add(sha)
            rows.append(
                [
                    stats.elapsed_ns,
                    stats.proof_bytes,
                    stats.sibling_bytes,
                    stats.file_bytes,
                    hash_ns,
                    stats.alerts,
                ]
            )
        return dict(
            mode=mode,
            repeat=repeat,
            resolution_ns=resolution,
            view_bytes=ds.view_bytes,
            checked=len(seen),
            first_frame_ns=first_frame - start,
            elapsed_ns=wall() - start,
            cpu_ns=time.process_time_ns() - cpu,
            samples=rows,
        )


def group_run(args, group):
    dest = args.output / ("pilot-real-read.jsonl" if args.pilot else "real-read.jsonl")
    saved = existing(dest)
    require(all(x["design"] == DESIGN for x in saved), "取件对照方案发生变化")
    if any(x["group"] == group["name"] for x in saved):
        return
    if not args.pilot:
        require(
            any(
                x["group"] == group["name"] and x["design"] == DESIGN
                for x in existing(args.output / "pilot-real-read.jsonl")
            ),
            "请先执行取件预验",
        )
    selection = select(group, args.pilot)
    info = sample_info(selection)
    count = group["reads"]
    require(
        shutil.disk_usage(args.output).free > max(8 * 10**9, info["bytes"] * 6),
        "独立试验目录容量不足",
    )
    revision = identity()
    with isolated(args.output, args.tools, tracing=False) as (stack, _):
        c, pin, refs, details = ingest(stack, group, selection)
        print("已完成成员和暂存预览核对", info["objects"], flush=True)
        full = export(c, pin, refs, {s.sha: s for s in selection})
        print("全量导出解包核验通过", full["checked"], flush=True)
        observations = []
        for r in range(1 if args.pilot else PLAN["repeats"]):
            for mode in PLAN["modes"]:
                observations.append(trial(c, pin, selection[:count], refs, mode, r))
                print("取件通过", r + 1, mode, count, flush=True)
    record(
        dest,
        dict(
            revision=revision,
            design=DESIGN,
            binaries=artifacts(args.tools),
            group=group["name"],
            **info,
            **details,
            full=full,
            transport_retries=c.transport.retries,
            reads=observations,
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--tools", type=Path)
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--group", choices=("all", "mr", "mixed", "sensitivity"), default="all")
    args = parser.parse_args()
    args.output = scratch(args.output)
    require(__debug__, "验收必须启用断言")
    if args.group == "sensitivity":
        spec = PLAN["e3_sensitivity"]
        phase(
            scratch(args.output / "sensitivity"),
            spec["collection"],
            spec["size"],
            spec["repeats"],
            False,
        )
    else:
        for group in PLAN["groups"]:
            if args.group not in ("all", group["name"]):
                continue
            try:
                group_run(args, group)
            except Exception as e:
                # 只显示脚本内的失败位置，避免打印原始影像路径、接口正文和临时链接。
                failed = [
                    x.lineno
                    for x in traceback.extract_tb(e.__traceback__)
                    if x.filename == __file__
                ]
                print("取件脚本行号", failed, flush=True)
                record(
                    args.output / "failures.jsonl",
                    dict(
                        trial="real_read",
                        group=group["name"],
                        revision=identity(),
                        pilot=args.pilot,
                        error=type(e).__name__,
                    ),
                )
                raise RuntimeError("授权取件未通过，错误类别 " + type(e).__name__) from None
