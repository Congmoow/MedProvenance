"""核对同一 SOP UID 的两个版本、DICOMweb 投影、NIfTI 预览和撤权。"""

import hashlib
import io
import json
import sys
import time
import urllib.error
from datetime import datetime
from pathlib import Path

import pydicom
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_client import Client  # noqa: E402
from live_stack import Stack  # noqa: E402
from run_a4 import edit, prepare, revision  # noqa: E402
from run_a5 import submit, verify_commit  # noqa: E402
from run_a8 import download  # noqa: E402


def verify(stack):
    stack.start_worker()
    c, p, w, (a, b) = prepare(stack)
    c.send(w + "/changes", revision(0, **edit(a)), status=201)
    c.send(w + "/staging", revision(1, stage_all=True))
    root = verify_commit(c, p, submit(c, w, "root"), [a])
    path = p + "/commits/" + root["id"] + "/objects/" + a["object_id"] + "/viewer"
    original = c.send(path)
    assert original["rendering"] == "DICOM_2D"
    source = download(c, original["content_url"])
    assert hashlib.sha256(source).hexdigest() == a["sha256"]
    first = download(c, original["thumbnail_url"])
    assert Image.open(io.BytesIO(first)).size == (16, 16)
    metadata = json.loads(download(c, original["dicom_json_url"]))
    assert len(metadata["studies"][0]["series"][0]["instances"]) == 1
    assert b"SYNTHETIC" not in json.dumps(metadata).encode()
    assert stack.db.execute(
        "SELECT count(*) FROM image_instances WHERE orthanc_resource_id IS NOT NULL"
    ).fetchone() == (1,)
    ds = pydicom.dcmread(io.BytesIO(source))
    ds.PixelData = bytes(len(ds.PixelData))
    stream = io.BytesIO()
    ds.save_as(stream, enforce_file_format=True)
    new = c.upload(p, stream.getvalue())
    changed = {**a, "sha256": new["sha256"], "size_bytes": new["size_bytes"]}
    vol = c.upload(
        p,
        (stack.temp / "images/image-000000.nii").read_bytes(),
        c.send(p + "/subjects")["items"][0],
        relative_path="v.nii",
    )["state"]
    lock = c.send(w)["lock_version"]
    c.send(w + "/changes:batch", revision(lock, items=[edit(changed), edit(vol)]))
    c.send(w + "/staging", revision(lock + 1, stage_all=True))
    child = verify_commit(c, p, submit(c, w, "child"), [changed, vol])
    base = p + "/commits/" + child["id"] + "/objects/"
    updated = c.send(base + a["object_id"] + "/viewer")
    assert updated["sha256"] != original["sha256"]
    assert download(c, updated["content_url"]) == stream.getvalue()
    assert download(c, original["content_url"]) == source
    assert first != download(c, updated["thumbnail_url"])
    volume = c.send(base + vol["object_id"] + "/viewer")
    assert volume["rendering"] == "NIFTI_VOLUME"
    assert Image.open(io.BytesIO(download(c, volume["thumbnail_url"]))).size == (16, 16)
    reviewer = Client(stack, "reviewer-1")
    uid = reviewer.send("/users/me")["id"]
    reviewer.send(path, status=404)
    c.send(p + "/members", {"user_id": uid, "role": "REVIEWER"})
    granted = reviewer.send(path)
    link = granted["content_url"]
    assert download(reviewer, link) == source
    selection = json.loads(download(reviewer, granted["dicom_json_url"]))
    slice_url = selection["studies"][0]["series"][0]["instances"][0]["url"]
    assert download(reviewer, slice_url) == source
    c.send(slice_url.removeprefix("/api/v1"), status=404)
    reviewer.send(original["content_url"].removeprefix("/api/v1"), status=404)
    c.send(p + "/members/" + uid, method="DELETE")
    reviewer.send(slice_url.removeprefix("/api/v1"), status=404)
    try:
        download(reviewer, link)
        raise AssertionError("撤权后短链仍有效")
    except urllib.error.HTTPError as exc:
        assert exc.code == 404
    stack.compose("stop", "-t", "1", "orthanc")
    stack.wait_for("/readyz", 503)
    assert download(c, original["content_url"]) == source
    stack.compose("start", "orthanc")
    stack.wait_for("/readyz")
    stack.stop_api()
    stack.appenv["Viewer__LinkLifetimeSeconds"] = "2"
    stack.start_api()
    short = c.send(path)
    assert download(c, short["content_url"]) == source
    selection = json.loads(download(c, short["dicom_json_url"]))
    expiring = selection["studies"][0]["series"][0]["instances"][0]["url"]
    assert download(c, expiring) == source
    until = datetime.fromisoformat(short["expires_at"]).timestamp()
    time.sleep(max(0, until - time.time() + 0.2))
    for key in ("content_url", "thumbnail_url", "dicom_json_url"):
        c.send(short[key].removeprefix("/api/v1"), status=404)
    c.send(expiring.removeprefix("/api/v1"), status=404)
    refreshed = c.send(path)
    assert download(c, refreshed["content_url"]) == source
    selection = json.loads(download(c, refreshed["dicom_json_url"]))
    assert download(c, selection["studies"][0]["series"][0]["instances"][0]["url"]) == source
    print("B3 PASS Orthanc 和 DICOMweb、同 SOP 双版、NIfTI、切片链接到期、跨用户、撤权与投影恢复")


if __name__ == "__main__":
    with Stack() as resources:
        resources.start()
        resources.start_orthanc()
        resources.start_temporal()
        verify(resources)
