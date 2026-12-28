"""从回环 HTTP 端到端验证三层缓存、并发取件、完整性和撤权。"""

import hashlib
import json
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import nibabel as nib
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_cache import CachePair  # noqa: E402
from live_client import Client  # noqa: E402
from live_stack import Stack  # noqa: E402
from run_a4 import edit, prepare, revision  # noqa: E402
from run_a5 import submit, verify_commit  # noqa: E402


def get(url, token, body=None, status=200):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(
        url, headers=headers, data=None if body is None else json.dumps(body).encode()
    )
    try:
        resp = urllib.request.urlopen(req, timeout=30)
    except urllib.error.HTTPError as e:
        resp = e
    with resp:
        assert resp.status == status, (status, resp.status)
        data = resp.read()
        if status == 200:
            assert resp.headers["cache-control"] == "private, no-store"
            return data, resp.headers["X-MVM-Cache"], int(resp.headers["X-MVM-Alerts"] or 0)
        assert len(data) < 550 and "application/json" in resp.headers["content-type"]
        return json.loads(data)["code"]


def item(version, state):
    return dict(
        dataset_id=version["dataset_id"],
        commit_id=version["id"],
        manifest_digest=version["manifest_digest"],
        merkle_root=version["merkle_root"],
        object_id=state["object_id"],
        sha256=state["sha256"],
        size_bytes=state["size_bytes"],
    )


def verify(stack, mode):
    stack.start_worker()
    c, p, w, (a, b) = prepare(stack)
    content = (stack.temp / "images" / a["relative_path"]).read_bytes()
    other = (stack.temp / "images" / b["relative_path"]).read_bytes()
    subject = c.send(p + "/subjects")["items"][0]
    blob = nib.Nifti1Image(np.zeros((256, 256, 40), dtype=np.int16), np.eye(4)).to_bytes()
    assert len(blob) > 4 * 1024**2
    large = c.upload(p, blob, subject, relative_path="volume.nii")["state"]
    c.send(w + "/changes:batch", revision(0, items=[edit(x) for x in (a, b, large)]))
    c.send(w + "/staging", revision(1, stage_all=True))
    commit = verify_commit(c, p, submit(c, w, "cache"), [a, b, large])
    cache = CachePair(stack, mode)
    path = cache.url + "/cache/v1/read"
    req = item(commit, a)
    local = cache.local / (a["sha256"] + ".blob")
    lab = cache.lab / (a["sha256"] + ".blob")
    service = cache.lab_url + "/blobs/" + a["sha256"]
    viewer = Client(stack, "researcher-1")
    uid = viewer.send("/users/me")["id"]
    get(path, None, req, 401)
    get(path, viewer.token, req, 404)
    assert not local.exists()
    assert get(path, c.token, req) == (content, "ORIGIN", 0)
    assert get(path, c.token, req) == (content, "LOCAL", 0)
    assert local.read_bytes() == content and not lab.exists()
    c.send(p + "/members", dict(user_id=uid, role="VIEWER"))
    assert get(path, viewer.token, req) == (content, "LOCAL", 0)
    c.send(p + "/members/" + uid, method="DELETE")
    get(path, viewer.token, req, 404)
    get(path, c.token, {**req, "sha256": "0" * 64}, 409)
    get(path, c.token, {**req, "merkle_root": "0" * 64}, 409)
    get(path, c.token, {**req, "object_id": b["object_id"]}, 409)
    get(path, c.token, {**req, "manifest_digest": "0" * 64}, 409)
    print("C3 入口鉴权、版本绑定、中心取件、本机复用和命中后撤权通过", flush=True)

    broken = bytes([content[0] ^ 1]) + content[1:]
    local.write_bytes(broken)
    lab.write_bytes(content)
    get(service, c.token, status=403)
    assert get(path, c.token, req) == (content, "LAN", 1)
    assert local.read_bytes() == content
    local.write_bytes(b"truncated")
    lab.write_bytes(broken)
    assert get(path, c.token, req) == (content, "ORIGIN", 2)
    assert lab.read_bytes() == broken and local.read_bytes() == content
    print("C3 单层及双层损坏告警、只读服务与已验证回填通过", flush=True)

    with ThreadPoolExecutor(8) as group:
        responses = list(group.map(lambda _: get(path, c.token, item(commit, b)), range(8)))
    assert sorted([x[1] for x in responses]) == ["LOCAL"] * 7 + ["ORIGIN"]
    assert all(row[0] == other for row in responses)
    for source in ["ORIGIN", "LOCAL"]:
        fetched, tier, alarms = get(path, c.token, item(commit, large))
        assert (
            tier == source and not alarms and hashlib.sha256(fetched).hexdigest() == large["sha256"]
        )
    assert not list(cache.local.glob("*.partial"))
    stack.compose("stop", "-t", "1", "minio")
    # 中心对象存储停机，授权 API 仍能识别获准访问的固定成员。
    assert get(path, c.token, req) == (content, "LOCAL", 0)
    local.write_bytes(broken)
    assert get(path, c.token, req, status=503) == "DEPENDENCY_UNAVAILABLE"
    assert local.read_bytes() == lab.read_bytes() == broken
    stack.compose("start", "minio")
    stack.wait_for("/readyz")
    assert get(path, c.token, req) == (content, "ORIGIN", 2)
    stack.db.execute(
        "UPDATE file_objects SET content_status='QUARANTINED' WHERE sha256=%s", (a["sha256"],)
    )
    get(path, c.token, req, status=409)
    stack.stop_api()
    get(path, c.token, item(commit, b), status=503)
    print("C3 PASS", mode, "并发只回源一次、大文件、断源拒绝坏字节、隔离和鉴权不可用")


if __name__ == "__main__":
    with Stack() as resources:
        resources.start()
        resources.start_temporal()
        verify(resources, "managed" if "--managed" in sys.argv else "native")
