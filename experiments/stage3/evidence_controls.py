"""补充验证当前发布与历史证据的边界，故障只作用于隔离 Worker 的读回副本。"""

import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bundle_check import archive  # noqa: E402
from common import identity, record, require  # noqa: E402
from defense import laboratory, options  # noqa: E402
from e4 import confirmed, simulate, stop_at, verify  # noqa: E402
from run_a4 import edit, prepare, revision  # noqa: E402
from run_a5 import submit, verify_commit  # noqa: E402
from run_a8 import outcome  # noqa: E402
from run_b5 import experiment, registration  # noqa: E402
from services import isolated  # noqa: E402


def control(h):
    c, p, w, (a, b) = prepare(h.stack)
    c.send(w + "/changes:batch", revision(0, items=[edit(a), edit(b)]))
    c.send(w + "/staging", revision(1, object_ids=[a["object_id"]]))
    ancestor = verify_commit(c, p, submit(c, w, "远祖"), [a])
    c.send(w + "/staging", revision(c.send(w)["lock_version"], stage_all=True))
    parent = verify_commit(c, p, submit(c, w, "直接父版本"), [a, b])
    v = c.send(w)["lock_version"]
    updated = dict(b, relative_path="moved/frame.dcm")
    c.send(w + "/changes", revision(v, **edit(updated)), status=201)
    c.send(w + "/staging", revision(v + 1, stage_all=True))
    current = verify_commit(c, p, submit(c, w, "当前版本"), [a, updated])
    require(current["parent_commit_id"] == parent["id"], "版本链不连续")
    path = p + "/commits/" + current["id"]

    with simulate(h, current["changeset_digest"], "missing"):
        job = c.send(path + "/release", {}, status=202)
        denied, _ = stop_at(c, job, "RETRYABLE")
        require(
            denied["tx_hash"] is None
            and denied["anchor_status"] is None
            and h.chain.event_count(current["dataset_id"], current["id"]) == 0,
            "缺当次 Changeset 却发生上链",
        )
        h.stack.stop_worker()
    print("当前变更集缺失时没有签发交易", flush=True)

    exp = experiment(c, "远祖未同步")
    inputs = dict(**registration(current, [a]), require_chain_anchor=True)
    key = str(uuid.uuid4())
    with simulate(h, ancestor["changeset_digest"], "missing"):
        h.stack.start_worker()
        done, _ = stop_at(c, job)
        confirmed(c, h.chain, current, done)
        missing, _ = verify(c, path, current, "EVIDENCE_REPLAY", "INCOMPLETE")
        require(
            missing["evidence_availability"] == "MISSING"
            and missing["manifest_digest_actual"] is None
            and missing["evidence_issues"][0]["commit_id"] == ancestor["id"],
            "远祖缺失定位错误",
        )
        pending = c.send(exp + "/inputs", inputs, key=key, status=202)
        error = outcome(c, "/evidence-jobs/" + pending["id"])
        require(
            error["status"] == "FAILED"
            and error["error"]["code"] == "EVIDENCE_UNAVAILABLE"
            and not c.send(exp)["inputs"],
            "历史缺证时实验获准登记",
        )
    print("仅缺远祖时发布已确认，重放和实验登记被阻止", flush=True)

    retry = c.send(exp + "/inputs", inputs, key=key, status=202)
    complete = outcome(c, "/evidence-jobs/" + retry["id"])
    require(complete["status"] == "COMPLETED", "恢复原文后构建失败")
    frozen = c.send(exp + "/inputs", inputs, key=key, status=201)
    sha = frozen["evidence_bundle_digest"]
    require(
        len(c.send(exp)["inputs"]) == 1 and sha == complete["evidence_bundle_digest"],
        "同键重试未绑定唯一证据",
    )
    metrics = archive(c, path, current, sha)
    require(metrics["archive_nodes"] == 3, "下载的历史链不完整")

    tests = []
    for digest, fault, scope, expected, availability in (
        (ancestor["manifest_digest"], "denied", "EVIDENCE_REPLAY", "INCOMPLETE", "ACCESS_DENIED"),
        (sha, "offline", "EVIDENCE_REPLAY", "INCOMPLETE", "UNREACHABLE"),
        (sha, "changed", "EVIDENCE_REPLAY", "EVIDENCE_MISMATCH", None),
        (b["sha256"], "short", "FULL", "FILE_MISMATCH", "AVAILABLE"),
        (b["sha256"], "denied", "FULL", "INCOMPLETE", "ACCESS_DENIED"),
    ):
        with simulate(h, digest, fault):
            answer, _ = verify(c, path, current, scope, expected)
            if availability:
                require(answer["evidence_availability"] == availability, "获取状态与注入条件不符")
            if expected == "INCOMPLETE" and scope == "EVIDENCE_REPLAY":
                require(answer["manifest_digest_actual"] is None, "未取得证据却填入了清单实测值")
            tests.append([scope, fault, answer["status"], answer["evidence_availability"]])
    h.apply("rpc_timeout_on", {})
    try:
        no_chain, _ = verify(c, path, current, "FULL", "INCOMPLETE")
        require(
            h.hit.is_set()
            and no_chain["evidence_availability"] == "UNREACHABLE"
            and no_chain["changeset_replay_status"] == "PASS"
            and any(x["component"] == "CHAIN" for x in no_chain["evidence_issues"]),
            "RPC 暂不可达应与原文缺失分开",
        )
        tests.append(["FULL", "rpc_timeout", no_chain["status"], no_chain["evidence_availability"]])
    finally:
        h.apply("rpc_timeout_off", {})
    final, _ = verify(c, path, current, "FULL")
    require(
        final["evidence_bundle_digest_actual"] == sha
        and h.chain.event_count(current["dataset_id"], current["id"]) == 1,
        "原文恢复后锚点或证据变化",
    )
    return dict(
        missing_current=denied["status"],
        missing_ancestor=missing["status"],
        blocked_input=error["error"]["code"],
        restored_input_count=1,
        archive=metrics,
        checks=tests,
        events=1,
        final=final["status"],
    )


def run(args):
    with isolated(args.output, args.tools) as (stack, _):
        result = control(laboratory(stack, args))
    record(args.output / "evidence-controls.jsonl", dict(revision=identity(), **result))
    print("当前提交与远祖缺失、不可访问、原文短读、包变动与同键恢复通过")


if __name__ == "__main__":
    run(options(__doc__))
