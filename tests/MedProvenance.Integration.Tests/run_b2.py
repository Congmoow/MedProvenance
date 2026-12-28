"""验证固定子集导出、报告、授权链接和派生索引重建。"""

import hashlib
import io
import json
import sys
import time
import urllib.error
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_client import Client  # noqa: E402
from live_stack import Stack  # noqa: E402
from run_a4 import edit, prepare, revision  # noqa: E402
from run_a5 import submit, verify_commit  # noqa: E402
from run_a8 import download, outcome  # noqa: E402


def verify(stack):
    stack.start_worker()
    c, p, w, (a, b) = prepare(stack)
    c.send(w + "/changes:batch", revision(0, items=[edit(a), edit(b)]))
    c.send(w + "/staging", revision(1, object_ids=[a["object_id"]]))
    root = verify_commit(c, p, submit(c, w, "root"), [a])
    c.send(w + "/staging", revision(c.send(w)["lock_version"], stage_all=True))
    child = verify_commit(c, p, submit(c, w, "child"), [a, b])
    path = p + "/commits/" + child["id"]
    assert child["creator_display_name"] == c.send("/users/me")["display_name"]
    assert c.send("/datasets")["items"][0]["entry_count"] == 2
    data = {"expected_manifest_digest": child["manifest_digest"], "object_ids": [b["object_id"]]}
    job = c.send(path + "/exports", data, key="once", status=202)
    assert c.send(path + "/exports", data, key="once", status=202)["id"] == job["id"]
    assert (
        c.send(path + "/exports", {**data, "object_ids": []}, key="once", status=409)["code"]
        == "IDEMPOTENCY_KEY_REUSED"
    )
    export = outcome(c, "/exports/" + job["id"])
    assert export["status"] == "COMPLETED", export["error"]
    with zipfile.ZipFile(io.BytesIO(download(c, export["download_url"]))) as files:
        assert len(files.namelist()) == 2
        assert hashlib.sha256(files.read("files/" + b["relative_path"])).hexdigest() == b["sha256"]
        assert (
            hashlib.sha256(files.read("subset.json")).hexdigest()
            == export["subset_manifest_digest"]
        )
    print("子集导出、幂等、文件与子集摘要通过", flush=True)

    def indexes():
        until = time.monotonic() + 40
        while time.monotonic() < until:
            values = c.send(path + "/indexes")["items"]
            if len(values) == 5:
                return {v["index_type"]: v for v in values}
            time.sleep(0.4)
        raise TimeoutError("等待派生索引")

    original = indexes()
    for index in original.values():
        raw = download(c, index["payload_download_url"])
        assert hashlib.sha256(raw).hexdigest() == index["payload_digest"]
    stack.db.execute(
        "DELETE FROM derived_indexes WHERE commit_id=%s AND index_type='OBJECT_HISTORY'",
        (root["id"],),
    )
    assert indexes()["OBJECT_HISTORY"]["index_digest"] == original["OBJECT_HISTORY"]["index_digest"]
    viewer = Client(stack, "reviewer-1")
    user = viewer.send("/users/me")["id"]
    c.send(p + "/members", dict(user_id=user, role="REVIEWER"))
    job = viewer.send(
        path + "/verify",
        dict(expected_manifest_digest=child["manifest_digest"], trust_basis="LOCAL_SNAPSHOT"),
        status=202,
    )
    verification = outcome(viewer, "/verification/" + job["verification_id"])
    assert c.send(path + "/verifications")["items"][0]["id"] == verification["id"]
    link = verification["report_download_url"]
    assert json.loads(download(viewer, link))["status"] == "PASS"
    c.send(p + "/members/" + user, method="DELETE")
    try:
        download(viewer, link)
        raise AssertionError("撤权后报告仍可取回")
    except urllib.error.HTTPError as e:
        assert e.code in (403, 404)
    print("B2 PASS 五类索引、删除父索引后重建、报告读取和即时撤权")


if __name__ == "__main__":
    with Stack() as resources:
        resources.start()
        resources.start_temporal()
        verify(resources)
