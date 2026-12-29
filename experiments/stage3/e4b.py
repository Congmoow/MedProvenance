"""将双层抽检与同一版本的 FULL 分开计量，并从历史反查走到撤回后的新版本取件。"""

from __future__ import annotations

import hashlib
import os
import sys
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlencode

import orjson

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bundle_check import archive  # noqa: E402
from common import PLAN, existing, identity, record, require, wall  # noqa: E402
from defense import options  # noqa: E402
from e1e import get_raw, seed  # noqa: E402
from e4 import attempt_log, confirmed, first_input, release, verify, withdraw  # noqa: E402
from live_cache import CachePair  # noqa: E402
from qbft import ResearchChain  # noqa: E402
from run_a4 import edit, revision  # noqa: E402
from run_a5 import submit, verify_commit  # noqa: E402
from run_a8 import download  # noqa: E402
from run_b4 import cross_case  # noqa: E402
from run_b5 import experiment, registration  # noqa: E402
from run_sdk import pinned  # noqa: E402
from services import artifacts, isolated, measurements  # noqa: E402

from medprovenance_sdk import AuthorizedDataset, NativeHashEngine  # noqa: E402
from medprovenance_sdk.proof import Member, canonical, verify_case  # noqa: E402

SPEC = Path(__file__).with_name("e4b-plan.json").read_bytes()
PARAMS = orjson.loads(SPEC)
DESIGN = hashlib.sha256(SPEC).hexdigest()


def proof(c, path, anchor, commit, object_id, rust):
    t = wall()
    digest = commit["manifest_digest"]
    raw = get_raw(
        c,
        path
        + "/proofs/merkle?"
        + urlencode(dict(object_id=object_id, expected_manifest_digest=digest)),
    )
    block = orjson.loads(raw)
    require(
        block["commit_id"] == commit["id"]
        and block["manifest_digest"] == digest
        and block["merkle_root"] == anchor
        and block["merkle_schema_version"] == "2.0"
        and not block["has_more"],
        "证明指向其他发布版本",
    )
    (leaf,) = block["proofs"]
    require(
        leaf["object_id"] == object_id and leaf["entry"]["object_id"] == object_id, "成员不匹配"
    )
    packet = dict(**leaf, merkle_schema_version="2.0", merkle_root=anchor)
    encoded = canonical(packet)
    first = wall()
    require(rust.verify(encoded, anchor), "离线成员证明不匹配")
    checked = wall()
    listing = get_raw(
        c,
        path
        + "/shards?"
        + urlencode(
            dict(
                case_id=leaf["case_id"],
                expected_manifest_digest=digest,
                include_download_urls="true",
            )
        ),
    )
    ref = leaf["case_shard_ref"]
    (item,) = orjson.loads(listing)["items"]
    require(all(item[k] == v for k, v in ref.items()), "分片定位错误")
    shard = download(c, item["download_url"])
    ready = wall()
    verify_case(shard, ref, [Member(**leaf["entry"])])
    stop = wall()
    rejected = 0
    for part in ("entry", "case_siblings", "dataset_siblings"):
        changed = deepcopy(packet)
        if part == "entry":
            changed[part]["size_bytes"] += 1
        else:
            text = changed[part][0]["hash"]
            changed[part][0]["hash"] = ("1" if text[0] == "0" else "0") + text[1:]
        rejected += not rust.verify(canonical(changed), anchor)
    require(rejected == 3, "修改后的证明被接受")
    return dict(
        response_bytes=len(raw),
        case_listing_bytes=len(listing),
        shard_bytes=len(shard),
        proof_jcs_bytes=len(encoded),
        case_members=ref["entry_count"],
        changed_rejected=rejected,
        upper_bytes=len(packet["dataset_siblings"]) * 32,
        lower_bytes=len(packet["case_siblings"]) * 32,
        member_get_encode_ns=first - t,
        offline_proof_ns=checked - first,
        case_get_ns=ready - checked,
        offline_shard_ns=stop - ready,
        total_ns=stop - t,
    )


def size_run(stack, chain, n, repeats):
    c, pin, chosen, files, details = seed(stack, n)
    path = f"/datasets/{pin.dataset_id}/commits/{pin.commit_id}"
    current = c.send(path)
    c.token = stack.login("steward-1")["access_token"]
    row, timing = release(c, path, timeout=2100)
    anchor, _, timing["submitted_ns"] = confirmed(c, chain, current, row)
    require(anchor == pin.merkle_root, "独立事件未确认抽检根")
    rust = NativeHashEngine(os.environ["MVM_HASH_LIBRARY"])
    samples = []
    for r in range(repeats):
        c.token = stack.login("steward-1")["access_token"]
        sample = proof(c, path, anchor, current, chosen[r], rust)
        if n == 100000:
            require(
                sample["upper_bytes"] == 224 and sample["lower_bytes"] == 320, "样本实际树高不符"
            )
        valid, duration = verify(c, path, current, "FULL", timeout=2550)
        require(
            valid["commitment_digest_actual"] == row["commitment_digest"],
            "核验没有绑定相同链上承诺",
        )
        samples.append(dict(repeat=r, full_ns=duration, **sample))
        print("E4b 抽检与全验通过", n, r + 1, flush=True)
    require(len(files) == PARAMS["scale"]["distinct_files"], "物理文件数不符")
    packed = archive(c, path, current, valid["evidence_bundle_digest_actual"])
    require(packed["archive_nodes"] == 1, "根证据包节点数量错误")
    return dict(n=n, publish=timing, samples=samples, archive=packed, **details)


def withdrawal_run(stack, chain, depth):
    cfg = PARAMS["withdrawal"]
    c, p, w, (a, b, d) = cross_case(stack)
    start = wall()
    c.send(w + "/changes:batch", revision(0, items=[edit(x) for x in (a, b, d)]))
    c.send(w + "/staging", revision(1, stage_all=True))
    head = verify_commit(c, p, submit(c, w, "病例历史起点"), [a, b, d])
    for i in range(1, depth):
        b = dict(b, relative_path=f"history/{i}.dcm")
        v = c.send(w)["lock_version"]
        c.send(w + "/changes", revision(v, **edit(b)), status=201)
        c.send(w + "/staging", revision(v + 1, stage_all=True))
        previous = head
        head = verify_commit(c, p, submit(c, w, "推进病例历史"), [a, b, d])
        require(head["parent_commit_id"] == previous["id"], "未沿同一分支提交")
    prep = wall() - start
    path = p + "/commits/" + head["id"]
    row, timing = release(c, path, timeout=600)
    _, _, timing["submitted_ns"] = confirmed(c, chain, head, row)
    frozen, first = first_input(c, head, a)
    related = {frozen["id"]}
    start = wall()
    for i in range(1, cfg["linked"] + cfg["negative"]):
        exp = experiment(c, f"溯源样本 {i}")
        include = i < cfg["linked"]
        data = dict(**registration(head, [b if include else d]), require_chain_anchor=True)
        saved = c.send(exp + "/inputs", data, status=201)
        if include:
            related.add(saved["id"])
    registration_ns = wall() - start
    require(len(related) == cfg["linked"], "关联数量不符")
    child, impact = withdraw(c, p, head, a, [d], related, limit=cfg["limit"])
    require(impact["commits"] == depth and impact["removed"] == 2, "撤回影响的提交数或成员数错误")
    path = p + "/commits/" + child["id"]
    released, redacted_timing = release(c, path, timeout=600)
    _, _, redacted_timing["submitted_ns"] = confirmed(c, chain, child, released)
    renewed, redacted_input = first_input(c, child, d)
    require(
        renewed["object_list"] == [d["object_id"]] and child["id"] != head["id"],
        "后续实验没有使用撤回后的快照",
    )
    with CachePair.trial(stack, "withdrawn") as pair:
        reader = AuthorizedDataset.from_experiment(
            stack.api,
            lambda: c.token,
            renewed,
            pin=pinned(child),
            cache_url=pair.url,
            proof_mode="case",
        )
        reads = []
        for expected in ("ORIGIN", "LOCAL"):
            member, raw, stats = reader.read(0)
            require(
                len(reader) == 1
                and stats.source == expected
                and member.case_id == d["case_id"]
                and hashlib.sha256(raw).hexdigest() == d["sha256"],
                "后续训练集取件不符",
            )
            reads.append([stats.source, stats.file_bytes, stats.elapsed_ns])
    require(chain.event_count(head["dataset_id"], head["id"]) == 1, "原始版本事件异常")
    packed = archive(c, p + "/commits/" + head["id"], head, frozen["evidence_bundle_digest"])
    require(packed["archive_nodes"] == depth, "归档未覆盖撤回前全部版本")
    return dict(
        archive=packed,
        depth=depth,
        history_ns=prep,
        before=timing,
        first=first,
        additional_inputs_ns=registration_ns,
        controls=cfg["negative"],
        impact=impact,
        after=redacted_timing,
        renewal=redacted_input,
        reads=reads,
    )


def cases(pilot):
    reps = 1 if pilot else PARAMS["repeats"]
    for size in [1000] if pilot else PLAN["sizes"]:
        yield f"scale-{size}", size_run, (size, reps)
    for depth in [10] if pilot else PARAMS["withdrawal"]["depths"]:
        for rep in range(reps):
            yield f"history-{depth}-{rep}", withdrawal_run, (depth,)


def run(args):
    out = args.output / ("pilot-e4b.jsonl" if args.pilot else "e4b.jsonl")
    if not args.pilot:
        pilots = existing(args.output / "pilot-e4b.jsonl")
        require(
            len(pilots) == 2 and all(x["design"] == DESIGN for x in pilots),
            "请先完成 1K 与深度 10 的验收",
        )
    previous = existing(out)
    require(all(x["design"] == DESIGN for x in previous), "E4b 方案发生变化，需使用独立输出目录")
    done = {x["run"] for x in previous}
    rev = identity()
    for name, work, params in cases(args.pilot):
        if name in done:
            continue
        print("E4b 启动", name, flush=True)
        with attempt_log(args, "e4b-" + name), isolated(args.output, args.tools) as (stack, trace):
            chain = ResearchChain(stack, args.besu, args.java_home)
            chain.start()
            chain.start_signer()
            stack.worker_settings.update(chain.worker_settings)
            stack.start_worker()
            result = work(stack, chain, *params)
            stats = measurements(trace)
        record(
            out,
            dict(
                run=name,
                revision=rev,
                design=DESIGN,
                binaries=dict(**artifacts(args.tools), besu=chain.node_identity),
                observations=stats,
                **result,
            ),
        )
        print("E4b 通过", name, flush=True)


if __name__ == "__main__":
    run(options(__doc__, pilot=True))
