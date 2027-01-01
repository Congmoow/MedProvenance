"""在独立库复核仅留在暂存区的修订，覆盖分页、权限与真实提交结果。"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_client import Client  # noqa: E402
from live_portal import WEB, browser_env, portal  # noqa: E402
from live_stack import Stack  # noqa: E402
from run_a4 import edit, revision  # noqa: E402
from run_a5 import submit, verify_commit  # noqa: E402
from run_review import fetch, seed  # noqa: E402


def verify(stack, output):
    client, prefix, ws, edits = seed(stack, 54)
    # 一个对象留作后续正常提交的对照，另一个用于检验再次编辑的优先级。
    a, b, *others = [e["after_state"] for e in edits]
    client.send(ws + "/staging", revision(1, stage_all=True))
    reverted = [{"object_id": item["object_id"], "after_state": None} for item in [a, *others]]
    client.send(ws + "/changes:batch", revision(2, items=reverted))
    assert len(client.send(ws + "/changes")["items"]) == 1
    assert len(client.send(ws + "/staging")["items"]) == 54
    preview = fetch(client, ws, "/staging/preview")
    assert preview.get("retained_count") == 53, "净变更之外的冻结修订缺少入口"
    assert preview["preview"] == client.send(ws + "/staging/preview")
    if output:
        output.mkdir(parents=True, exist_ok=True)
        origin = portal(stack, "")

    def browser(only, paging=False):
        payload = dict(
            data=dict(
                dataset=prefix.split("/")[-1],
                workspace=ws.split("/")[-1],
                original=a["relative_path"],
                object=a["object_id"],
                only=only,
                paging=paging,
            ),
            section="retained",
            url=origin,
            issuer=stack.issuer,
            output=str(output.resolve()),
        )
        subprocess.run(
            ["node", "tests/portal.mjs"],
            input=json.dumps(payload).encode(),
            cwd=WEB,
            env=browser_env(),
            check=True,
            timeout=150,
        )

    if output:
        browser(False, paging=True)
    route = "/staging?limit=50&expected_workspace_lock_version=3"
    first = fetch(client, ws, route)
    assert len(first["items"]) == 50 and first["has_more"]
    second = fetch(client, ws, route + "&cursor=" + first["next_cursor"])
    assert len(second["items"]) == 3 and not second["has_more"]
    items = first["items"] + second["items"]
    assert {row["object_id"] for row in items} == {row["object_id"] for row in reverted}
    assert all(
        "metadata_snapshot" not in row and row["source_change_revision"] == 1 for row in items
    )
    reviewer = Client(stack, "reviewer-1")
    uid = reviewer.send("/users/me")["id"]
    fetch(reviewer, ws, route, status=404)
    client.send(prefix + "/members", {"user_id": uid, "role": "REVIEWER"})
    fetch(reviewer, ws, route)
    fetch(reviewer, ws, route + "&cursor=" + first["next_cursor"], status=422)
    undo = "/staging:unstage-batch"
    fetch(reviewer, ws, undo, revision(3, object_ids=[a["object_id"]]), status=403)
    client.send(prefix + "/members/" + uid, method="DELETE")
    fetch(reviewer, ws, route, status=404)
    result = fetch(client, ws, undo, revision(3, change_filter={"all_changes": True}))
    assert result["selected_object_count"] == 53
    moved = fetch(client, ws, route, status=409)
    assert moved["code"] == "WORKSPACE_MOVED"
    fetch(
        client,
        ws,
        "/staging?expected_workspace_lock_version=4&cursor=" + first["next_cursor"],
        status=422,
    )
    result = fetch(client, ws, undo, revision(4, object_ids=[v["object_id"] for v in others]))
    assert result["selected_object_count"] == 1
    assert fetch(client, ws, "/staging/preview")["retained_count"] == 1
    client.send(ws + "/changes", revision(5, **edit(a)), status=201)
    assert fetch(client, ws, "/staging/preview")["retained_count"] == 0
    client.send(
        ws + "/changes", revision(6, object_id=a["object_id"], after_state=None), status=201
    )
    client.send(ws + "/staging", revision(7, object_ids=[b["object_id"]]))
    stale = fetch(client, ws, undo, revision(7, object_ids=[a["object_id"]]), status=409)
    assert stale["code"] == "WORKSPACE_MOVED"
    assert len(client.send(ws + "/staging")["items"]) == 2
    stack.start_worker()
    if output:
        browser(False)
        ref = client.send(prefix + "/refs")["items"][0]
        path = prefix + "/commits/" + ref["target_commit_id"]
        (member,) = client.send(path + "/objects")["items"]
        assert member["object_id"] == b["object_id"] and member["sha256"] == b["sha256"]
    else:
        fetch(client, ws, undo, revision(8, object_ids=[a["object_id"]]))
        assert client.send(ws + "/staging")["items"][0]["object_id"] == b["object_id"]
        verify_commit(client, prefix, submit(client, ws, "取消 A 后只提交 B"), [b])

    version = client.send(ws)["lock_version"]
    client.send(ws + "/changes", revision(version, **edit(a)), status=201)
    client.send(ws + "/staging", revision(version + 1, object_ids=[a["object_id"]]))
    client.send(
        ws + "/changes",
        revision(version + 2, object_id=a["object_id"], after_state=None),
        status=201,
    )
    assert not client.send(ws + "/changes")["items"]
    retained = fetch(client, ws, "/staging/preview")
    assert retained["retained_count"] == retained["preview"]["selected_object_count"] == 1
    if output:
        browser(True)
    else:
        fetch(client, ws, undo, revision(version + 3, object_ids=[a["object_id"]]))
    assert not client.send(ws + "/staging")["items"]
    version = client.send(ws)["lock_version"]
    client.send(ws + "/changes", revision(version, **edit(a)), status=201)
    client.send(ws + "/staging", revision(version + 1, object_ids=[a["object_id"]]))
    client.send(
        ws + "/changes",
        revision(version + 2, object_id=a["object_id"], after_state=None),
        status=201,
    )
    verify_commit(client, prefix, submit(client, ws, "明确提交冻结的 A"), [a, b])
    print("RETAINED_STAGE PASS 分页、复核权限、过期修订、取消 A 提交 B 及保留 A")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="附加桌面宽度和窄屏实操")
    with Stack() as resources:
        resources.start()
        resources.start_temporal()
        verify(resources, parser.parse_args().output)
