"""同一合成根上的 16 个工作区。比较独立调用与按 Ref 排队，保留相同刷新上限。"""

import argparse
import json
import sys
import threading
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_client import Client  # noqa: E402
from live_stack import ROOT, Stack  # noqa: E402
from run_a4 import edit, revision  # noqa: E402
from run_a5 import submit, verify_commit  # noqa: E402
from run_review import seed  # noqa: E402

sys.path.insert(0, str(ROOT / "packages/sdk-python/src"))
from medprovenance_sdk import StagedCommit, submit_staged  # noqa: E402

COUNT = 16


def prepare(c, prefix, branch, state, ordinal):
    row = c.send(prefix + "/workspaces", {"target_ref_id": branch["id"]}, status=201)
    path = "/workspaces/" + row["id"]
    new_path = f"updated/{ordinal:03d}.dcm"
    c.send(path + "/changes", revision(0, **edit({**state, "relative_path": new_path})), status=201)
    staged = c.send(path + "/staging", revision(1, stage_all=True))
    identity = uuid.uuid5(uuid.NAMESPACE_URL, f"mvm/s5/{branch['name']}/{ordinal}")
    return StagedCommit(
        str(identity),
        row["dataset_id"],
        branch["id"],
        row["id"],
        staged["workspace_lock_version"],
        staged["staging_digest"],
        f"提交合成对象 {ordinal}",
    )


def verify_group(c, prefix, branch, states, coordinated):
    plans = [prepare(c, prefix, branch, item, i) for i, item in enumerate(states)]
    start = time.monotonic_ns()
    if coordinated:
        results = submit_staged(c.api, lambda: c.token, plans, refresh_disjoint=True)
    else:
        gate = threading.Barrier(COUNT, timeout=20)

        def submit_one(plan):
            gate.wait()
            return submit_staged(c.api, lambda: c.token, [plan], refresh_disjoint=True, workers=1)[
                0
            ]

        with ThreadPoolExecutor(max_workers=COUNT) as pool:
            results = list(pool.map(submit_one, plans))
    elapsed = time.monotonic_ns() - start
    statuses = Counter(r.status for r in results)
    print("有序" if coordinated else "独立", dict(statuses), flush=True)
    assert set(statuses) <= {"COMMITTED", "REF_MOVED"}
    assert all(r.refreshes <= 5 and r.submissions <= 6 for r in results)
    successes = [r for r in results if r.status == "COMMITTED"]
    assert len({r.commit_id for r in successes}) == len(successes)
    assert len(successes) >= 1
    if coordinated:
        assert len(successes) == COUNT
    head = next(b for b in c.send(prefix + "/refs")["items"] if b["id"] == branch["id"])
    parent = head["target_commit_id"]
    expected = {r.commit_id for r in successes}
    while parent in expected:
        expected.remove(parent)
        parent = c.send(prefix + "/commits/" + parent)["parent_commit_id"]
    assert not expected and parent == branch["target_commit_id"]
    items = c.send(prefix + "/commits/" + head["target_commit_id"] + "/objects")["items"]
    paths = {item["relative_path"] for item in items}
    for i, (plan, outcome) in enumerate(zip(plans, results, strict=True)):
        if outcome.status == "COMMITTED":
            assert f"updated/{i:03d}.dcm" in paths
        else:
            saved = c.send("/workspaces/" + plan.workspace_id + "/staging")
            assert saved["staging_digest"] == plan.staging_digest
    return dict(
        counts=dict(statuses),
        elapsed_ns=elapsed,
        submissions=sum(r.submissions for r in results),
        refreshes=sum(r.refreshes for r in results),
        budget_exhausted=sum(r.status == "REF_MOVED" and r.refreshes == 5 for r in results),
    )


def verify(stack):
    c, p, w, changes = seed(stack, count=COUNT)
    stack.start_worker()
    c.send(w + "/staging", revision(1, stage_all=True))
    states = [row["after_state"] for row in changes]
    root = verify_commit(c, p, submit(c, w, "共同基准"), states)
    main = c.send(p + "/refs")["items"][0]

    def fork(name):
        return c.send(
            p + "/branches",
            dict(
                name="WORK/" + name,
                purpose="定向并发补测",
                source_ref_id=main["id"],
                base_commit_id=root["id"],
                expected_source_head=root["id"],
                expected_source_lock_version=main["lock_version"],
            ),
            status=201,
        )

    before = verify_group(c, p, fork("independent"), states, False)
    after = verify_group(c, p, fork("queued"), states, True)
    branch = fork("overlap")
    first, second = [prepare(c, p, branch, states[0], i) for i in (20, 21)]
    (rejected,) = submit_staged(c.api, lambda: c.token, [replace(first, staging_digest="0" * 64)])
    assert rejected.status == "STAGING_CHANGED" and rejected.submissions == 0
    one, two = submit_staged(c.api, lambda: c.token, [first, second], refresh_disjoint=True)
    assert one.status == "COMMITTED" and two.status == "OBJECT_CONFLICT"
    denied = Client(stack, "sysadmin-1")
    (hidden,) = submit_staged(denied.api, lambda: denied.token, [second])
    assert hidden.status == "ACCESS_DENIED"
    remaining = c.send("/workspaces/" + second.workspace_id + "/staging")
    assert remaining["staging_digest"] == second.staging_digest
    assert main in c.send(p + "/refs")["items"]
    return dict(
        requests_per_group=COUNT,
        objects=COUNT,
        independent=before,
        queued=after,
        overlap=two.status,
        digest=rejected.status,
        access=hidden.status,
        preserved=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with Stack() as resources:
        resources.start()
        resources.start_temporal()
        summary = verify(resources)
    if args.output:
        with args.output.open("x", encoding="utf8") as out:
            json.dump(summary, out, ensure_ascii=False, indent=2)
    print("提交协调 PASS 两组历史与工作区已核对，冲突、错配及失权均未覆盖", flush=True)
