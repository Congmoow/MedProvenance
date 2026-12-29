"""只读本机 MR 来源复演审阅和单病例抽检，禁止发布待复核影像或输出样本身份。"""

from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import orjson

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import existing, identity, record, require, sample_info, scratch  # noqa: E402
from e4b import proof  # noqa: E402
from live_cache import CachePair  # noqa: E402
from live_portal import WEB, browser_env, portal  # noqa: E402
from real_read import PLAN, ingest, select  # noqa: E402
from services import isolated  # noqa: E402

from medprovenance_sdk import AuthorizedDataset, NativeHashEngine  # noqa: E402


def choose_case(samples, pilot):
    groups = defaultdict(list)
    for item in samples:
        groups[item.case].append(item)
    for members in groups.values():
        if (pilot and len(members) >= 2) or (not pilot and 513 <= len(members) <= 1024):
            return members
    raise ValueError("缺少符合预定树高的病例")


def browser(stack, dataset, workspace, preview):
    url = portal(stack, "")
    summary = preview["semantic_triage"]
    payload = dict(
        url=url,
        issuer=stack.issuer,
        workspace=workspace.split("/")[-1],
        dataset=dataset.split("/")[-1],
        rows=preview["result_entry_count"],
        approved=summary["auto_clean_count"],
        pending=summary["review_required_count"],
    )
    run = subprocess.run(
        ["node", str(Path(__file__).with_suffix(".mjs"))],
        cwd=WEB,
        env=browser_env(),
        input=orjson.dumps(payload),
        capture_output=True,
        timeout=840,
    )
    require(run.returncode == 0, "门户实际请求或页面汇总不符")
    return orjson.loads(run.stdout)


def authorized_case(c, pin, refs, selected, pilot):
    obj = refs[selected[0].sha]
    parent = f"/datasets/{pin.dataset_id}"
    path = parent + "/commits/" + pin.commit_id
    commit = c.send(path)
    require(
        commit["merkle_root"] == pin.merkle_root
        and commit["manifest_digest"] == pin.manifest_digest,
        "提交身份变化",
    )
    # 两个不同对象来自同一病例。只验证划分，不创建实验或提交发布请求。
    denied = c.send(
        parent + "/splits:validate",
        dict(
            commit_id=pin.commit_id,
            expected_manifest_digest=pin.manifest_digest,
            splits=[
                dict(name=name, object_ids=[refs[s.sha]])
                for name, s in zip(("train", "test"), selected[:2], strict=True)
            ],
        ),
        status=409,
    )
    require(denied["code"] == "SUBJECT_SPLIT_LEAKAGE", "同病例划分未被阻断")
    rust = NativeHashEngine(os.environ["MVM_HASH_LIBRARY"])
    point = proof(c, path, pin.merkle_root, commit, obj, rust)
    if not pilot:
        require(point["upper_bytes"] == 224 and point["lower_bytes"] == 320, "抽检路径结构错误")
    raw = c.send(
        path + f"/proofs/merkle?object_id={obj}&expected_manifest_digest={pin.manifest_digest}"
    )
    code = raw["proofs"][0]["case_id"]
    require(point["case_members"] == len(selected), "病例成员数不符")
    expected = {refs[s.sha]: s for s in selected}
    transferred = 0
    with CachePair.trial(c.stack, "one-case") as cache:
        ds = AuthorizedDataset(
            c.stack.api,
            lambda: c.token,
            pin,
            cache_url=cache.url,
            filters={"case_ids": [code]},
            proof_mode="case",
            timeout=600,
        )
        require(len(ds) == len(expected), "未能解析完整单病例")
        for i in range(len(ds)):
            member, data, stats = ds.read(i)
            source = expected.pop(member.object_id)
            require(
                member.case_id == code
                and member.sha256 == source.sha
                and len(data) == source.size
                and hashlib.sha256(data).hexdigest() == source.sha
                and stats.source == "ORIGIN"
                and stats.alerts == 0,
                "实际读回成员不一致",
            )
            transferred += len(data)
        require(not expected, "部分成员未取回")
    return dict(
        checked_files=len(ds),
        file_bytes=transferred,
        leakage=denied["code"],
        lower_bytes=point["lower_bytes"],
        upper_bytes=point["upper_bytes"],
        changed_rejected=point["changed_rejected"],
        shard_bytes=point["shard_bytes"],
    )


def run(args):
    require(
        args.datasets.is_absolute()
        and not args.output.is_relative_to(args.datasets.resolve(strict=True)),
        "请分开只读来源与运行目录",
    )
    group = next(x for x in PLAN["groups"] if x["name"] == "mr")
    source = select(group, args.pilot, args.datasets)
    expected = sample_info(source)
    records = existing(
        args.measurements / ("pilot-real-read.jsonl" if args.pilot else "real-read.jsonl")
    )
    require(
        any(
            r["group"] == "mr" and r["selection_digest"] == expected["selection_digest"]
            for r in records
        ),
        "与已经核对过的授权输入集合不符",
    )
    selected = choose_case(source, args.pilot)
    observed = {}

    def inspect(*params):
        observed.update(browser(*params))
        print("门户已核对汇总与两页请求", flush=True)

    with isolated(args.output, args.tools, tracing=False) as (stack, _):
        c, pin, refs, totals = ingest(stack, group, source, review=inspect)
        results = authorized_case(c, pin, refs, selected, args.pilot)
        require(
            stack.db.execute("SELECT count(*) FROM release_requests").fetchone() == (0,),
            "本轮不允许提交发布请求",
        )
    target = args.output / ("pilot-large-review.jsonl" if args.pilot else "large-review.jsonl")
    record(
        target,
        dict(
            revision=identity(),
            trust_basis="LOCAL_SNAPSHOT",
            release_requests=0,
            **expected,
            **observed,
            **results,
            **totals,
        ),
    )
    print("只读来源复演通过", len(source), "单病例字节已核对", results["file_bytes"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--datasets", type=Path, required=True)
    parser.add_argument("--tools", type=Path)
    parser.add_argument("--measurements", type=Path, required=True)
    parser.add_argument("--pilot", action="store_true")
    args = parser.parse_args()
    args.output = scratch(args.output)
    try:
        run(args)
    except Exception as exc:
        raise RuntimeError("复演未通过，错误类别 " + type(exc).__name__) from None
