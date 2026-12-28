"""对真实 API 的两版证据、核验结论、授权和不可变定稿做联合验收。"""

import hashlib
import io
import json
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_client import Client  # noqa: E402
from live_stack import Stack  # noqa: E402
from run_a4 import edit, prepare, revision  # noqa: E402
from run_a5 import submit, verify_commit  # noqa: E402


def outcome(c, url, timeout=45):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = c.send(url)
        if value["status"] not in ("PENDING", "RUNNING"):
            return value
        time.sleep(0.25)
    raise TimeoutError(url)


def download(c, address):
    assert address.startswith("/api/v1/downloads/")
    req = urllib.request.Request(
        c.stack.origin + address, headers={"Authorization": "Bearer " + c.token}
    )
    with urllib.request.urlopen(req, timeout=30) as response:
        return response.read()


def verify(stack):
    stack.start_worker()
    c, p, w, (a, b) = prepare(stack)
    c.send(w + "/changes:batch", revision(0, items=[edit(a), edit(b)]))
    c.send(w + "/staging", revision(1, object_ids=[a["object_id"]]))
    root = verify_commit(c, p, submit(c, w, "root"), [a])
    c.send(w + "/staging", revision(c.send(w)["lock_version"], stage_all=True))
    child = verify_commit(c, p, submit(c, w, "child"), [a, b])
    path = p + "/commits/" + child["id"]
    resolve = path + "/evidence?expected_manifest_digest=" + child["manifest_digest"]
    job = c.send(resolve, status=202)
    task = outcome(c, "/evidence-jobs/" + job["id"])
    assert task["status"] == "COMPLETED", task["error"]
    bundle = c.send(path + "/evidence/" + task["evidence_bundle_digest"])
    assert bundle["descriptor"]["nodes"][0]["commit_id"] == root["id"]
    assert len(bundle["objects"]) == 6
    assert c.send(resolve)["evidence_bundle_digest"] == bundle["evidence_bundle_digest"]
    payload = download(c, bundle["bundle_download_url"])
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        assert len(archive.namelist()) == 7
        for name in archive.namelist():
            expected = (
                bundle["evidence_bundle_digest"] if name == "bundle.json" else name.split("/")[-1]
            )
            assert hashlib.sha256(archive.read(name)).hexdigest() == expected
        assert json.loads(archive.read("bundle.json")) == bundle["descriptor"]
    visitor = Client(stack, "reviewer-1")
    try:
        download(visitor, bundle["bundle_download_url"])
        raise AssertionError("未授权用户拿到了证据")
    except urllib.error.HTTPError as exc:
        assert exc.code in (403, 404)
    print("证据包导出、依赖去重、授权绑定通过", flush=True)
    for scope in ("EVIDENCE_REPLAY", "FULL"):
        data = {
            "expected_manifest_digest": child["manifest_digest"],
            "verification_scope": scope,
            "trust_basis": "LOCAL_SNAPSHOT",
            "evidence_bundle_digest_expected": bundle["evidence_bundle_digest"],
        }
        job = c.send(path + "/verify", data, status=202)
        result = outcome(c, "/verification/" + job["verification_id"])
        assert result["status"] == "PASS", result["status"]
        assert result["verification_scope"] == scope
        for name in ("manifest_digest", "changeset_digest", "merkle_root"):
            assert result[name + "_actual"] == child[name]
        try:
            stack.db.execute(
                "UPDATE verification_records SET status='ERROR' WHERE id=%s", (result["id"],)
            )
            raise AssertionError("定稿允许覆盖")
        except psycopg.errors.ObjectNotInPrerequisiteState:
            pass
    bad = c.send(
        path + "/verify", {**data, "evidence_bundle_digest_expected": "f" * 64}, status=202
    )
    assert outcome(c, "/verification/" + bad["verification_id"])["status"] == "EVIDENCE_MISMATCH"
    print("A8 PASS 固定证据、FULL、EVIDENCE_REPLAY、错误包与定稿保护")


if __name__ == "__main__":
    with Stack() as resources:
        resources.start()
        resources.start_temporal()
        verify(resources)
