"""仅通过隔离的业务入口和实验代理测量发布、证据校验、回执对账与撤回。"""

from __future__ import annotations

import sys
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PLAN, existing, identity, record, require, wall  # noqa: E402
from defense import laboratory, options  # noqa: E402
from run_a4 import edit, revision  # noqa: E402
from run_a5 import submit, verify_commit  # noqa: E402
from run_a6 import restore  # noqa: E402
from run_a8 import outcome  # noqa: E402
from run_b4 import cross_case  # noqa: E402
from run_b5 import experiment, registration  # noqa: E402
from run_b6 import gather  # noqa: E402
from run_c2 import chain_root  # noqa: E402
from services import artifacts, isolated, measurements  # noqa: E402
from version_control import digest  # noqa: E402


def stop_at(c, job, state="CONFIRMED", timeout=180):
    start = wall()
    events = []
    while wall() - start < timeout * 10**9:
        row = c.send("/release-requests/" + job["release_request_id"])
        if not events or events[-1][0] != row["status"]:
            events.append([row["status"], wall() - start])
        if row["status"] == state:
            return row, events
        require(row["status"] in ("PENDING", "RUNNING", "RETRYABLE"), "发布意外终止")
        time.sleep(0.2)
    raise TimeoutError("发布等待超时")


def release(c, path, **kwargs):
    key = str(uuid.uuid4())
    start = wall()
    job = c.send(path + "/release", {}, status=202, key=key)
    accepted = wall()
    done, transitions = stop_at(c, job, **kwargs)
    elapsed = wall() - start
    duplicate = c.send(path + "/release", {}, status=202, key=key)
    require(
        duplicate["release_request_id"] == job["release_request_id"]
        and duplicate["status"] == done["status"],
        "幂等重试未返回同一发布",
    )
    return done, dict(accept_ns=accepted - start, duration_ns=elapsed, polls=transitions)


def confirmed(c, chain, commit, receipt):
    anchor = chain_root(chain, commit, receipt["tx_hash"])
    raw = chain.rpc("eth_getTransactionReceipt", receipt["tx_hash"])
    (event,) = [row for row in raw["logs"] if row["address"] == chain.address]
    publisher = "0x" + event["topics"][3][-40:]
    payload = event["data"][2:]
    require(int(payload[192:256], 16) == commit["entry_count"], "事件数量字段错误")
    require(publisher == receipt["publisher_address"], "发布机构不匹配")
    commitment = dict(
        dataset_id=commit["dataset_id"],
        dataset_commit_id=commit["id"],
        parent_commit_id=commit["parent_commit_id"],
        manifest_digest=commit["manifest_digest"],
        merkle_root=anchor,
        file_count=commit["entry_count"],
        hash_algorithm="SHA-256",
        manifest_schema_version="4.0",
        merkle_schema_version="2.0",
        canonicalization_scheme="RFC8785-JCS",
        publisher=publisher,
    )
    require(
        digest(commitment) == receipt["commitment_digest"] == payload[128:192],
        "外部事件与独立承诺不符",
    )
    tx = c.send("/chain/transactions/" + receipt["tx_hash"])
    require(tx["receipt_status"] == "CONFIRMED", "交易未定稿")
    pending = datetime.fromisoformat(tx["confirmed_at"]) - datetime.fromisoformat(
        tx["submitted_at"]
    )
    return anchor, commitment, round(pending.total_seconds() * 1e9)


class VerificationFailure(ValueError):
    """只保存已通过响应契约校验的枚举，不记录对象身份、摘要或错误正文。"""

    def __init__(self, row, expected, elapsed):
        self.summary = dict(
            expected=expected,
            observed=row["status"],
            scope=row["verification_scope"],
            availability=row["evidence_availability"],
            replay=row["changeset_replay_status"],
            issues=[[issue["component"], issue["reason"]] for issue in row["evidence_issues"]],
            elapsed_ns=elapsed,
        )
        super().__init__(
            f"核验结果为 {row['status']}，预期 {expected}，可用性 {self.summary['availability']}"
        )


@contextmanager
def attempt_log(args, label):
    try:
        yield
    except Exception as exc:
        details = exc.summary if isinstance(exc, VerificationFailure) else {}
        record(
            args.output / "failures.jsonl",
            dict(
                trial=label,
                revision=identity(),
                pilot=args.pilot,
                error=type(exc).__name__,
                **details,
            ),
        )
        raise


def verify(c, path, commit, scope, expected="PASS", *, timeout=90):
    start = wall()
    job = c.send(
        path + "/verify",
        dict(
            trust_basis="CHAIN_ANCHOR",
            expected_manifest_digest=commit["manifest_digest"],
            verification_scope=scope,
        ),
        status=202,
    )
    row = outcome(c, "/verification/" + job["verification_id"], timeout=timeout)
    ns = wall() - start
    if row["status"] != expected:
        raise VerificationFailure(row, expected, ns)
    if expected == "PASS":
        require(
            row["changeset_replay_status"] == "PASS"
            and row["evidence_availability"] == "AVAILABLE"
            and row["merkle_root_actual"] == commit["merkle_root"]
            and row["manifest_digest_actual"] == commit["manifest_digest"]
            and row["commitment_digest_actual"] == row["commitment_digest_expected"]
            and row["commitment_digest_expected"],
            "核验缺少可信证据",
        )
    return row, ns


def first_input(c, commit, state, *, timeout=180):
    exp = experiment(c, "登记等待计量")
    data = dict(**registration(commit, [state]), require_chain_anchor=True)
    key = str(uuid.uuid4())
    start = wall()
    job = c.send(exp + "/inputs", data, key=key, status=202)
    accepted = wall()
    require(not c.send(exp)["inputs"], "证据未就绪时提前登记")
    result = outcome(c, "/evidence-jobs/" + job["id"], timeout=timeout)
    require(result["status"] == "COMPLETED", "证据构建失败")
    ready = wall()
    saved = c.send(exp + "/inputs", data, key=key, status=201)
    stop = wall()
    require(
        saved["evidence_bundle_digest"] == result["evidence_bundle_digest"],
        "首次登记没有固定已就绪的证据",
    )
    return saved, dict(
        accepted_ns=accepted - start,
        ready_ns=ready - start,
        total_ns=stop - start,
        retry_ns=stop - ready,
    )


@contextmanager
def simulate(harness, key, fault):
    flag = harness.directory / (key + "." + fault)
    flag.touch(exist_ok=False)
    try:
        yield
        if fault == "changed":
            require(flag.with_suffix(".observed").exists(), "未命中目标读取")
    finally:
        flag.unlink(missing_ok=True)
        flag.with_suffix(".observed").unlink(missing_ok=True)


def check_database_copy(db, trusted, event_digest):
    """在本次会话的临时表中修改发布副本，保留业务行及全部约束。"""
    require(digest(trusted) == event_digest, "参照承诺未通过事件核对")
    changes = (
        ("root_changed", "merkle_root", "UPDATE pg_temp.anchor_copy SET merkle_root=%s"),
        ("commitment_changed", "file_count", "UPDATE pg_temp.anchor_copy SET file_count=%s"),
        (
            "parent_changed",
            "parent_commit_id",
            "UPDATE pg_temp.anchor_copy SET parent_commit_id=%s",
        ),
    )
    findings = []
    for label, field, update in changes:
        with db.transaction():
            db.execute(
                """CREATE TEMP TABLE anchor_copy ON COMMIT DROP AS
                SELECT dataset_id,commit_id AS dataset_commit_id,parent_commit_id,manifest_digest,
                       merkle_root,file_count,hash_algorithm,manifest_schema_version,merkle_schema_version,
                       canonicalization_scheme,publisher_address AS publisher
                FROM mvm.chain_anchors WHERE commit_id=%s AND status='CONFIRMED'""",
                (trusted["dataset_commit_id"],),
            )
            query = "SELECT row_to_json(x) FROM pg_temp.anchor_copy x"
            (original,) = db.execute(query).fetchall()
            require(original[0] == trusted, "数据库临时副本与独立参照不一致")
            if field == "merkle_root":
                old = trusted[field]
                value = ("0" if old[0] != "0" else "1") + old[1:]
            elif field == "file_count":
                value = trusted[field] + 1
            else:
                value = None
            require(db.execute(update, (value,)).rowcount == 1, "未命中单条临时副本")
            start = wall()
            changed = db.execute(query).fetchone()[0]
            changed_fields = [key for key in trusted if trusted[key] != changed[key]]
            require(digest(changed) != event_digest, "重算的承诺未能检出变化")
            findings.append(
                dict(
                    case=label,
                    status="OFFLINE_DIGEST_DIFFERENT",
                    located=changed_fields == [field],
                    elapsed_ns=wall() - start,
                )
            )
    return findings


def check_evidence(h, c, path, commit, parent, state, trusted):
    clean, replay = verify(c, path, commit, "EVIDENCE_REPLAY")
    _, full = verify(c, path, commit, "FULL")
    negatives = []
    for label, key, target, component, fault, status in (
        (
            "missing_parent",
            parent["changeset_digest"],
            parent,
            "CHANGESET",
            "missing",
            "INCOMPLETE",
        ),
        (
            "missing_parent_manifest",
            parent["manifest_digest"],
            parent,
            "MANIFEST",
            "missing",
            "INCOMPLETE",
        ),
        (
            "missing_target",
            commit["changeset_digest"],
            commit,
            "CHANGESET",
            "missing",
            "INCOMPLETE",
        ),
        (
            "manifest_changed",
            commit["manifest_digest"],
            commit,
            "MANIFEST",
            "changed",
            "MANIFEST_MISMATCH",
        ),
        (
            "changeset_changed",
            commit["changeset_digest"],
            commit,
            "CHANGESET",
            "changed",
            "CHANGESET_MISMATCH",
        ),
        ("file_changed", state["sha256"], commit, "FILE", "changed", "FILE_MISMATCH"),
    ):
        scope = "FULL" if component == "FILE" else "EVIDENCE_REPLAY"
        with simulate(h, key, fault):
            row, ns = verify(c, path, commit, scope, status)
            located = any(
                i["commit_id"] == target["id"]
                and i["component"] == component
                and i["object_digest"] == key
                for i in row["evidence_issues"]
            )
            if fault == "missing":
                require(
                    row["evidence_availability"] == "MISSING"
                    and all(
                        row[name + "_actual"] is None
                        for name in ("manifest_digest", "merkle_root", "changeset_digest")
                    ),
                    "缺证据时错误填入了实测摘要",
                )
            if component == "FILE":
                require(row["changeset_replay_status"] == "PASS", "文件损坏应与历史核验分别记录")
                verify(c, path, commit, "EVIDENCE_REPLAY")
            negatives.append(dict(case=label, status=row["status"], located=located, elapsed_ns=ns))
    restored, recovery = verify(c, path, commit, "FULL")
    require(
        restored["evidence_bundle_digest_actual"] == clean["evidence_bundle_digest_actual"],
        "恢复后原始证据发生变化",
    )
    negatives.extend(check_database_copy(h.stack.db, trusted, clean["commitment_digest_actual"]))
    return dict(replay_ns=replay, full_ns=full, restored_ns=recovery, controls=3, faults=negatives)


def recover(h, c, path, commit):
    h.apply("rpc_timeout_on", {})
    start = wall()
    key = str(uuid.uuid4())
    job = c.send(path + "/release", {}, key=key, status=202)
    h.apply("await_rpc_timeout_observed", job)
    trigger = wall()
    h.apply("worker_stop", {})
    h.apply("rpc_timeout_off", {})
    h.apply("worker_start", {})
    done, states = stop_at(c, job)
    end = wall()
    require(
        c.send(path + "/release", {}, key=key, status=202)["status"] == "CONFIRMED",
        "重启后相同请求未收敛",
    )
    _, _, pending = confirmed(c, h.chain, commit, done)
    return dict(
        to_fault_ns=trigger - start,
        recovery_ns=end - trigger,
        duration_ns=end - start,
        submitted_ns=pending,
        polls=states,
    )


def reconciliation(h, c, path, commit):
    h.receipt_conflict.set()
    try:
        row, timing = release(c, path, state="RECONCILE_FAILED")
        require(
            h.observed_conflict.is_set() and row["anchor_status"] == "RECONCILE_FAILED",
            "未隔离不一致的回执",
        )
    finally:
        h.receipt_conflict.clear()
    h.stack.stop_worker()
    h.stack.start_worker()
    require(
        c.send(path + "/release", {}, status=409)["code"] == "INVALID_STATE_TRANSITION",
        "不一致的发布被再次发送",
    )
    require(h.chain.event_count(commit["dataset_id"], commit["id"]) == 1, "事件数错误")
    require(
        h.stack.db.execute(
            "SELECT count(*) FROM audit_events WHERE action='RECONCILE_FAILED'"
        ).fetchone()
        == (1,),
        "缺少对账失败审计",
    )
    return dict(**timing, status=row["status"])


def withdraw(c, p, before, removed, kept, related, limit=1):
    subject = next(
        x for x in c.send(p + "/subjects")["items"] if x["subject_code"] == removed["case_id"]
    )
    target = p + "/subjects/" + subject["id"]
    start = wall()
    impact = gather(c, target + "/blast-radius", limit)
    elapsed = wall() - start
    hit = {x["experiment_input_id"] for x in impact["affected_experiments"]}
    misses = len(related - hit)
    extras = len(hit - related)
    require(not misses and not extras, "使用撤回病例的实验定位错误")
    ref = next(x for x in c.send(p + "/refs")["items"] if x["kind"] == "MAIN")
    start = wall()
    result = c.send(
        target + "/redaction-workspace",
        dict(**restore(ref), reason="ETHICS_WITHDRAWAL", mark_files_for_gc_review=True),
        status=201,
    )
    require(result["affected_experiment_count"] == len(hit), "清理时影响集合发生变化")
    w = "/workspaces/" + result["workspace"]["id"]
    child = verify_commit(c, p, submit(c, w, "移除已撤回病例"), kept)
    duration = wall() - start
    require(child["parent_commit_id"] == before["id"], "历史链断裂")
    after = gather(c, target + "/blast-radius", limit)
    require(
        impact["affected_commits"] == after["affected_commits"]
        and after["affected_experiments"] == impact["affected_experiments"]
        and not any(x["head_contains_subject"] for x in after["affected_refs"]),
        "撤回后历史被改写或当前头仍包含病例",
    )
    return child, dict(
        lookup_ns=elapsed,
        redact_ns=duration,
        commits=len(after["affected_commits"]),
        related=len(hit),
        false_positive=extras,
        false_negative=misses,
        removed=result["removed_object_count"],
    )


def trial(h):
    chain = h.chain
    c, p, w, (a, b, d) = cross_case(h.stack)
    c.send(w + "/changes:batch", revision(0, items=[edit(s) for s in (a, b, d)]))
    c.send(w + "/staging", revision(1, object_ids=[a["object_id"], d["object_id"]]))
    parent = verify_commit(c, p, submit(c, w, "恢复发布"), [a, d])
    recovery = recover(h, c, p + "/commits/" + parent["id"], parent)
    print("RPC 超时后重启恢复通过", flush=True)
    c.send(w + "/staging", revision(c.send(w)["lock_version"], stage_all=True))
    height = chain.converge(4, 1)
    start = wall()
    chain.remove(3)
    partial = chain.converge(3, height + 2)
    progress = wall() - start
    work = submit(c, w, "单节点停机时发布")
    current = verify_commit(c, p, work, [a, b, d])
    committed = wall()
    path = p + "/commits/" + current["id"]
    done, timing = release(c, path)
    timing["commit_observed_to_release_ns"] = wall() - committed
    published_at = c.send(path + "/release")["published_at"]
    total = datetime.fromisoformat(published_at) - datetime.fromisoformat(current["created_at"])
    timing["commit_created_to_publish_ns"] = round(total.total_seconds() * 1e9)
    require(timing["commit_created_to_publish_ns"] >= 0, "服务端发布时钟顺序异常")
    _, trusted, timing["submitted_ns"] = confirmed(c, chain, current, done)
    start = wall()
    chain.launch(3)
    last = chain.converge(4, max(partial + 1, int(chain.rpc("eth_blockNumber"), 16)))
    join = wall() - start
    print("三节点发布与重新同步通过", flush=True)
    frozen, registration_time = first_input(c, current, a)
    require(frozen["release_commitment_digest"] == done["commitment_digest"], "输入未绑定真实发布")
    excluded = experiment(c, "对照实验")
    c.send(excluded + "/inputs", registration(current, [d]), status=201)
    validation = check_evidence(h, c, path, current, parent, b, trusted)
    print("完整与历史重放、证据缺失和更改分层核对通过", flush=True)
    child, redaction = withdraw(c, p, current, a, [d], {frozen["id"]})
    require(chain.event_count(current["dataset_id"], current["id"]) == 1, "撤回改写了历史事件")
    failed = reconciliation(h, c, p + "/commits/" + child["id"], child)
    counts = [chain.event_count(row["dataset_id"], row["id"]) for row in (parent, current, child)]
    require(counts == [1, 1, 1], "发现重复事件")
    return dict(
        network=133704,
        validators=4,
        heights=[height, partial, last],
        three_node_progress_ns=progress,
        rejoin_ns=join,
        recovery=recovery,
        publish=timing,
        event_counts=counts,
        registration=registration_time,
        verification=validation,
        withdrawal=redaction,
        reconciliation=failed,
    )


def run(args):
    path = args.output / ("pilot-e4.jsonl" if args.pilot else "e4.jsonl")
    if not args.pilot:
        require(len(existing(args.output / "pilot-e4.jsonl")) == 1, "请先验证四节点故障试跑")
    done = {x["repeat"] for x in existing(path)}
    revision_id = identity()
    for r in range(1 if args.pilot else PLAN["e4"]["repetitions"]):
        if r in done:
            continue
        print("启动四验证者", r + 1, flush=True)
        with attempt_log(args, f"e4-{r}"), isolated(args.output, args.tools) as (stack, trace):
            harness = laboratory(stack, args)
            observation = trial(harness)
            metrics = measurements(trace)
            require(any(key.startswith("Worker.") for key in metrics), "缺少 Worker 观测")
            binaries = artifacts(args.tools)
            binaries["besu"] = harness.chain.node_identity
        record(
            path,
            dict(
                revision=revision_id,
                repeat=r,
                observations=metrics,
                binaries=binaries,
                **observation,
            ),
        )
        print("E4 验收通过", r + 1, flush=True)


if __name__ == "__main__":
    run(options(__doc__, pilot=True))
