"""真实 Temporal 工作流、COPY 提交、恢复调度和固定快照查询。"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_stack import ROOT, Stack  # noqa: E402
from run_a4 import edit, prepare, revision  # noqa: E402

sys.path.insert(0, str(ROOT / "docs/reference"))
from manifest_v4 import build_manifest_v4  # noqa: E402
from version_control import digest, entry  # noqa: E402


def poll(c, job, expected="COMMITTED", timeout=60):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        assert c.stack.worker.poll() is None
        result = c.send("/commit-requests/" + job["id"])
        if result["status"] in ("COMMITTED", "FAILED"):
            assert result["status"] == expected, (result["status"], result["error_code"])
            return result
        time.sleep(0.25)
    raise AssertionError(("提交没有进入终态", result["status"]))


def verify_commit(c, prefix, job, states):
    request = poll(c, job)
    path = prefix + "/commits/" + request["commit_id"]
    commit = c.send(path)
    changes = c.send(path + "/changeset")
    raw = {
        k: v
        for k, v in changes.items()
        if k
        not in [
            "id",
            "commit_id",
            "changeset_digest",
            "changeset_object_id",
            "item_count",
            "next_cursor",
            "has_more",
        ]
    }
    raw["authored_at"] = (
        raw["authored_at"].split(".")[0].removesuffix("Z")
        + "."
        + (
            raw["authored_at"].split(".")[1].removesuffix("Z") if "." in raw["authored_at"] else ""
        ).ljust(3, "0")
        + "Z"
    )
    assert digest(raw) == commit["changeset_digest"]
    members = sorted([entry(x) for x in states], key=lambda e: e["object_id"])
    value = build_manifest_v4(
        dataset_id=commit["dataset_id"],
        commit_id=commit["id"],
        parent_commit_id=commit["parent_commit_id"],
        parent_manifest_digest=raw["parent_manifest_digest"],
        changeset_digest=digest(raw),
        entries=members,
    )
    assert value["manifest_digest"] == request["manifest_digest"] == commit["manifest_digest"]
    assert value["merkle_root"] == commit["merkle_root"] == request["merkle_root"]
    objects = c.send(path + "/objects?limit=1")
    items = objects["items"]
    while objects["has_more"]:
        objects = c.send(path + "/objects?limit=1&cursor=" + objects["next_cursor"])
        items += objects["items"]
    assert items == members
    return commit


def submit(c, w, message, key=None, **kw):
    return c.send(
        w + "/commit",
        revision(c.send(w)["lock_version"], message=message),
        key=key,
        status=202,
        **kw,
    )


def verify(stack):
    c, p, w, (a, b) = prepare(stack)
    c.send(w + "/changes:batch", revision(0, items=[edit(a), edit(b)]))
    c.send(w + "/staging", revision(1, object_ids=[a["object_id"]]))
    moved = {**a, "relative_path": "moved.dcm"}
    c.send(w + "/changes", revision(2, **edit(moved)), status=201)
    job = submit(c, w, "first", "stable")
    assert job["status"] == "PENDING" and c.send(w)["status"] == "COMMITTING"
    assert c.send(w + "/changes", revision(3, **edit(a)), status=409)["code"] == "WORKSPACE_BUSY"
    stack.stop_api()
    stack.start_api()
    stack.start_worker()
    v1 = verify_commit(c, p, job, [a])
    assert (
        c.send(w + "/commit", revision(3, message="first"), key="stable", status=202)["id"]
        == job["id"]
    )
    assert (
        c.send(w + "/commit", revision(3, message="other"), key="stable", status=409)["code"]
        == "IDEMPOTENCY_KEY_REUSED"
    )
    assert sorted(x["change_type"] for x in c.send(w + "/changes")["items"]) == ["ADDED", "MOVED"]
    assert not c.send(w + "/staging")["items"]
    print("V1 PASS 受理后重启、部分暂存、固定摘要和剩余修改", flush=True)
    version = c.send(w)["lock_version"]
    c.send(w + "/staging", revision(version, stage_all=True))
    v2 = verify_commit(c, p, submit(c, w, "second"), [moved, b])
    assert v2["parent_commit_id"] == v1["id"]
    diff = c.send(p + "/commits/" + v2["id"] + "/diff?against=" + v1["id"])
    assert sorted(x["change_type"] for x in diff["items"]) == ["ADDED", "MOVED"]
    branch = c.send(p + "/refs")["items"][0]
    path = p + "/commits?ref_id=" + branch["id"] + "&limit=1"
    page = c.send(path)
    assert page["items"][0]["id"] == v2["id"] and page["has_more"]
    print("V2 PASS 双成员、分页、变更重放与跨语言规范摘要", flush=True)
    stack.stop_worker()
    requests = []
    workspaces = []
    for name in ["left", "right"]:
        new = c.send(
            p + "/workspaces",
            {"target_ref_id": branch["id"], "base_commit_id": v2["id"]},
            status=201,
        )
        wid = "/workspaces/" + new["id"]
        c.send(
            wid + "/changes", revision(0, **edit({**b, "relative_path": name + ".dcm"})), status=201
        )
        c.send(wid + "/staging", revision(1, stage_all=True))
        requests.append(submit(c, wid, name))
        workspaces.append(wid)
    stack.start_worker()
    for _ in range(160):
        results = [c.send("/commit-requests/" + r["id"]) for r in requests]
        if all(r["status"] in ("FAILED", "COMMITTED") for r in results):
            break
        time.sleep(0.25)
    assert sorted(r["status"] for r in results) == ["COMMITTED", "FAILED"]
    loser = next(i for i, r in enumerate(results) if r["status"] == "FAILED")
    assert results[loser]["error_code"] == "REF_MOVED"
    assert len(c.send(workspaces[loser] + "/staging")["items"]) == 1
    assert c.send(workspaces[loser])["status"] == "OPEN"
    assert (
        c.send(workspaces[loser] + "/commit", revision(2, message="retry"), status=409)["code"]
        == "REF_MOVED"
    )
    assert stack.db.execute("SELECT count(*) FROM dataset_commits").fetchone() == (3,)
    assert stack.db.execute("SELECT count(*) FROM changesets").fetchone() == (3,)
    assert c.send(path + "&cursor=" + page["next_cursor"])["items"][0]["id"] == v1["id"]
    print("A5 PASS Ref 竞争只推进一次，失败方保留暂存，历史翻页固定原分支头", flush=True)


if __name__ == "__main__":
    with Stack() as resources:
        resources.start()
        resources.start_temporal()
        verify(resources)
