"""main 与 WORK 独立推进、历史恢复、刷新和归档。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_stack import Stack  # noqa: E402
from run_a4 import edit, prepare, revision  # noqa: E402
from run_a5 import submit, verify_commit  # noqa: E402


def restore(ref):
    return {
        "target_ref_id": ref["id"],
        "expected_ref_target": ref["target_commit_id"],
        "expected_ref_lock_version": ref["lock_version"],
    }


def verify(stack):
    stack.start_worker()
    c, p, w, (a, b) = prepare(stack)
    c.send(w + "/changes", revision(0, **edit(a)), status=201)
    c.send(w + "/staging", revision(1, stage_all=True))
    root = verify_commit(c, p, submit(c, w, "root"), [a])
    main = c.send(p + "/refs")["items"][0]
    current = main["target_commit_id"]
    branch_spec = {
        "name": "WORK/val",
        "purpose": "验证",
        "source_ref_id": main["id"],
        "base_commit_id": current,
        "expected_source_head": current,
        "expected_source_lock_version": main["lock_version"],
    }
    fork = c.send(p + "/branches", branch_spec, status=201, key="work")
    assert c.send(p + "/branches", branch_spec, status=201, key="work") == fork
    assert c.send(p + "/branches", branch_spec, status=409)["code"] == "BRANCH_NAME_EXISTS"
    assert c.send(p + "/branches?state=ACTIVE&purpose=%E9%AA%8C%E8%AF%81")["items"] == [fork]
    work = (
        "/workspaces/" + c.send(p + "/workspaces", {"target_ref_id": fork["id"]}, status=201)["id"]
    )
    spare = "/workspaces/" + c.send(p + "/workspaces", {}, status=201)["id"]
    c.send(
        spare + "/changes", revision(0, **edit({**a, "relative_path": "edited.dcm"})), status=201
    )
    c.send(spare + "/staging", revision(1, stage_all=True))
    for ws in [w, work]:
        lock = c.send(ws)["lock_version"]
        c.send(ws + "/changes", revision(lock, **edit(b)), status=201)
        c.send(ws + "/staging", revision(lock + 1, stage_all=True))
    job1, job2 = submit(c, w, "main V2"), submit(c, work, "work V2")
    main2, work2 = verify_commit(c, p, job1, [a, b]), verify_commit(c, p, job2, [a, b])
    assert main2["id"] != work2["id"]
    assert main2["merkle_root"] == work2["merkle_root"]
    refreshed = c.send(spare + "/refresh", revision(2))
    assert refreshed["base_commit_id"] == main2["id"]
    assert len(c.send(spare + "/staging")["items"]) == 1
    path = p + "/commits/" + root["id"] + "/restore"
    assert c.send(path, restore(fork), status=409)["code"] == "REF_MOVED"
    assert (
        c.send(p + "/branches", {**branch_spec, "name": "old"}, status=409)["code"]
        == "SOURCE_REF_MOVED"
    )
    heads = {r["kind"]: r for r in c.send(p + "/refs")["items"]}
    for kind in ["WORK", "MAIN"]:
        restored = c.send(path, restore(heads[kind]), status=201)
        assert restored["restored_from_commit_id"] == root["id"]
        ws = "/workspaces/" + restored["id"]
        assert (
            c.send(ws + "/refresh", revision(1), status=409)["code"] == "RESTORE_RESTART_REQUIRED"
        )
        v3 = verify_commit(c, p, submit(c, ws, "restore"), [a])
        assert (
            v3["manifest_digest"] != root["manifest_digest"]
            and v3["merkle_root"] == root["merkle_root"]
        )
        assert v3["parent_commit_id"] == heads[kind]["target_commit_id"]
        if kind == "WORK":
            assert heads["MAIN"] in c.send(p + "/refs")["items"]
    branch = c.send(p + "/branches")["items"][0]
    params = {"expected_ref_lock_version": branch["lock_version"]}
    assert (
        c.send(p + "/branches/" + main["id"] + "/archive", params, status=409)["code"]
        == "MAIN_ARCHIVE_FORBIDDEN"
    )
    archived = c.send(p + "/branches/" + branch["id"] + "/archive", params)
    assert archived["state"] == "ARCHIVED"
    assert c.send(p + "/commits/" + work2["id"]) == work2
    assert (
        c.send(p + "/workspaces", {"target_ref_id": fork["id"]}, status=409)["code"]
        == "BRANCH_ARCHIVED"
    )
    print("A6 PASS main/WORK 独立提交、过期请求拒绝、保留暂存、恢复后原根不变、归档保留历史")


if __name__ == "__main__":
    with Stack() as resources:
        resources.start()
        resources.start_temporal()
        verify(resources)
