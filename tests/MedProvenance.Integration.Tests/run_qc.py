"""真实双队列验收，OCR 只使用测试生成的文字，不输出识别内容。"""

import io
import os
import sys
import time
from pathlib import Path

import nibabel as nib
import numpy as np
import pydicom
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_client import Client, synthetic  # noqa: E402
from live_stack import Stack  # noqa: E402
from run_a4 import digest, edit, revision  # noqa: E402
from run_a5 import poll, submit, verify_commit  # noqa: E402
from run_b5 import experiment, registration  # noqa: E402


def verify(stack):
    c = Client(stack)
    prefix, subject = c.new_dataset()
    images = synthetic(stack)
    obj = pydicom.dcmread(images / "image-000000.dcm")
    pixels = Image.new("RGB", (340, 90))
    ImageDraw.Draw(pixels).text(
        (8, 12),
        "TEST ID 1234",
        font=ImageFont.truetype("arial.ttf" if os.name == "nt" else "DejaVuSans.ttf", 40),
        fill=(255, 255, 255),
    )
    obj.Rows, obj.Columns = 90, 340
    obj.BitsAllocated = obj.BitsStored = 8
    obj.HighBit = 7
    obj.SamplesPerPixel = 3
    obj.PlanarConfiguration = 0
    obj.PhotometricInterpretation = "RGB"
    obj.BurnedInAnnotation = "NO"
    obj.PixelData = np.asarray(pixels).tobytes()
    stream = io.BytesIO()
    obj.save_as(stream, enforce_file_format=True)
    rgb = c.upload(prefix, stream.getvalue(), subject)
    nifti = c.upload(prefix, (images / "image-000001.nii").read_bytes(), subject)
    shifted = np.eye(4)
    shifted[0, 3] = 7
    mask = nib.Nifti1Image(np.zeros((16, 16, 1), dtype=np.uint8), shifted)
    mask.set_sform(shifted, code=1)
    mask.set_qform(np.eye(4), code=1)
    nib.save(mask, str(images / "labels.nii"))
    target = {
        "object_id": nifti["object_id"],
        "file_sha256": nifti["sha256"],
        "semantic_metadata_digest": digest(nifti["state"]["metadata_snapshot"]["semantic"]),
    }
    shifted_mask = c.upload(
        prefix,
        (images / "labels.nii").read_bytes(),
        subject,
        role="annotation",
        metadata_snapshot={"annotation_targets": [target]},
    )
    w = c.send(prefix + "/workspaces", {}, status=201)
    wid = "/workspaces/" + w["id"]
    assert rgb["content_status"] == nifti["content_status"] == "READY"
    states = [v["state"] for v in (rgb, nifti, shifted_mask)]
    c.send(wid + "/changes:batch", revision(0, items=[edit(v) for v in states]))
    c.send(wid + "/staging", revision(1, stage_all=True))
    stack.start_worker()
    first = verify_commit(c, prefix, submit(c, wid, "深度检查前的历史"), states)
    path = prefix + "/commits/" + first["id"]
    source = path + "/objects/" + rgb["object_id"] + "/viewer"
    before = c.send(source)
    assert before["rendering"] == "DICOM_2D" and before["qc_status"] == "PENDING"
    v = c.send(wid)["lock_version"]
    revision_b = {**rgb["state"], "relative_path": "review/screen.dcm"}
    c.send(wid + "/changes", revision(v, **edit(revision_b)), status=201)
    c.send(wid + "/staging", revision(v + 1, stage_all=True))
    worker = stack.start_qc()
    end = time.monotonic() + 72
    while time.monotonic() < end:
        assert worker.poll() is None
        rows = stack.db.execute("""SELECT resource_id,after_json FROM audit_events
                        WHERE action='QC_COMPLETED'""").fetchall()
        if len(rows) == 3:
            break
        time.sleep(0.5)
    assert len(rows) == 3
    results = {str(k): v for k, v in rows}
    findings = results[rgb["file_object_id"]]
    assert findings["outcome"] == "QUARANTINED", findings["findings"]
    assert "PIXEL_TEXT" in findings["findings"]
    assert results[nifti["file_object_id"]]["outcome"] == "PASS"
    assert results[shifted_mask["file_object_id"]]["outcome"] == "REVIEW"
    assert "SPATIAL_MISMATCH" in results[shifted_mask["file_object_id"]]["findings"]
    assert "TEST ID" not in str(results)
    assert (
        c.send(wid + "/changes", revision(v + 2, **edit(rgb["state"])), status=409)["code"]
        == "FILE_QUARANTINED"
    )
    preview = c.send(wid + "/staging/preview")
    assert not preview["valid"]
    warnings = {
        item["category"]: item["severity"] for item in preview["semantic_triage"]["anomaly_buckets"]
    }
    assert warnings["PHI_RISK"] == "BLOCKING" and warnings["SPATIAL_GEOMETRY_DRIFT"] == "WARNING"
    attempt = poll(c, submit(c, wid, "隔离后禁止引用"), "FAILED")
    assert attempt["error_code"] == "FILE_QUARANTINED"
    assert len(c.send(wid + "/staging")["items"]) == 1
    assert c.send(path) == first
    assert c.send(source, status=409)["code"] == "FILE_QUARANTINED"
    assert (
        c.send(before["content_url"].removeprefix("/api/v1"), status=409)["code"]
        == "FILE_QUARANTINED"
    )
    overlay = c.send(path + "/objects/" + shifted_mask["object_id"] + "/viewer")
    assert overlay["overlay_alignment"] == overlay["qc_status"] == "REVIEW"
    assert c.send(path + "/release", {}, status=409)["code"] == "FILE_QUARANTINED"
    e = experiment(c, "隔离后拒绝登记")
    assert (
        c.send(e + "/inputs", registration(first, states), status=409)["code"] == "FILE_QUARANTINED"
    )
    assert not c.send(e)["inputs"]
    assert stack.db.execute(
        "SELECT count(*) FROM audit_events WHERE action='VERSION_ADVISORY_RECORDED'"
    ).fetchone() == (1,)
    print("影像质检 PASS RGB 烧录文字检出并隔离，历史暂存保留，NIfTI 语义核对通过")


if __name__ == "__main__":
    with Stack() as resources:
        resources.start()
        resources.start_temporal()
        verify(resources)
