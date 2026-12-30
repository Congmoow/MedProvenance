"""使用两份合成 DICOM 验证工作区事务和暂存冻结语义。"""

import hashlib
import json
import sys
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_client import Client, synthetic  # noqa: E402
from live_stack import Stack  # noqa: E402


def prepare(stack):
    client = Client(stack)
    prefix, subject = client.new_dataset()
    images = synthetic(stack)
    states = [
        client.upload(prefix, path.read_bytes(), subject, relative_path=path.name)["state"]
        for path in sorted(images.glob("*.dcm"))
    ]
    workspace = client.send(prefix + "/workspaces", {}, status=201)
    return client, prefix, "/workspaces/" + workspace["id"], states


def edit(state, **params):
    return dict(object_id=state["object_id"], after_state=state, **params)


def revision(n, **params):
    return dict(expected_workspace_lock_version=n, **params)


def digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def verify(stack):
    c, prefix, w, (a, b) = prepare(stack)
    assert c.send(w)["lock_version"] == 0
    assert c.send(w + "/staging")["items"] == []
    c.send(w + "/changes", edit(a), status=422)
    c.send(w + "/changes:batch", revision(0, items=[edit(a), edit(a)]), status=422)
    assert (
        c.send(
            w + "/changes:batch",
            revision(0, items=[edit(a), edit({**b, "sha256": "f" * 64})]),
            status=422,
        )["code"]
        == "FILE_NOT_IN_DATASET"
    )
    assert not c.send(w + "/changes")["items"]
    batch = revision(0, items=[edit(a), edit(b, source_layer="review")])
    result = c.send(w + "/changes:batch", batch, key="pair")
    assert result["recorded_count"] == 2 and result["workspace_lock_version"] == 1
    assert c.send(w + "/changes:batch", batch, key="pair") == result
    old = c.send(w + "/changes?limit=1")
    assert old["has_more"]
    assert (
        c.send(w + "/changes?cursor=" + old["next_cursor"])["items"][0]["object_id"]
        != old["items"][0]["object_id"]
    )
    assert (
        c.send(w + "/staging", revision(0, stage_all=True), status=409)["code"] == "WORKSPACE_MOVED"
    )
    stage = c.send(w + "/staging", revision(1, object_ids=[a["object_id"]]))
    assert stage["staging_digest"] == digest(
        [{**edit(a), "change_type": "ADDED", "before_state": None}]
    )
    c.send(w + "/changes?cursor=" + old["next_cursor"], status=422)
    changed = {**a, "relative_path": "renamed.dcm"}
    c.send(w + "/changes", revision(2, **edit(changed)), status=201)
    assert c.send(w + "/staging")["items"][0]["staged_state"] == a
    preview = c.send(w + "/staging/preview")
    assert (
        preview["valid"] and preview["result_entry_count"] == preview["selected_object_count"] == 1
    )
    c.send(w + "/changes", revision(3, object_id=a["object_id"], after_state=None), status=201)
    assert c.send(w + "/staging")["items"][0]["staged_state"] == a
    assert len(c.send(w + "/changes")["items"]) == 1
    waiting = c.send(w + "/staging", revision(4, source_layers=["review"]))
    assert len(waiting["items"]) == 2
    out = c.send(
        w + "/staging/" + a["object_id"] + "?expected_workspace_lock_version=5", method="DELETE"
    )
    assert len(out["items"]) == 1
    assert not c.send(w + "/staging:unstage-batch", revision(6, unstage_all=True))["items"]
    c.send(
        w + "/changes", revision(7, **edit({**a, "relative_path": b["relative_path"]})), status=201
    )
    c.send(w + "/staging", revision(8, stage_all=True))
    assert c.send(w + "/staging/preview")["conflicts"][0]["code"] == "PATH_CONFLICT"
    forged = deepcopy(a)
    forged["metadata_snapshot"]["semantic"]["Rows"] = 999
    c.send(w + "/changes", revision(9, **edit(forged)), status=422)
    assert c.send(w)["lock_version"] == 9
    other, _ = c.new_dataset()
    ws2 = c.send(other + "/workspaces", {}, status=201)
    assert (
        c.send("/workspaces/" + ws2["id"] + "/changes", revision(0, **edit(a)), status=422)["code"]
        == "FILE_NOT_IN_DATASET"
    )
    Client(stack, "sysadmin-1").send(w, status=404)
    stack.db.execute(
        "UPDATE file_objects SET content_status='QUARANTINED' WHERE sha256=%s", (a["sha256"],)
    )
    assert c.send(w + "/changes", revision(9, **edit(a)), status=409)["code"] == "FILE_QUARANTINED"
    assert "FILE_QUARANTINED" in [v["code"] for v in c.send(w + "/staging/preview")["conflicts"]]
    stack.stop_api()
    stack.start_api()
    assert len(c.send(w + "/staging")["items"]) == 2
    print("A4 PASS 部分暂存、撤销、变更原子性、分页、隔离、并发前置条件、重启")


if __name__ == "__main__":
    with Stack() as resources:
        resources.start()
        verify(resources)
