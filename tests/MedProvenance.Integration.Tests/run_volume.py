"""使用同病例两个序列的合成 CT 核对固定版本内的 OHIF 取件和重建。"""

import argparse
import hashlib
import io
import json
import subprocess
import sys
from pathlib import Path

import nibabel as nib
import numpy as np
import pydicom
from pydicom.uid import CTImageStorage, generate_uid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_client import Client, synthetic  # noqa: E402
from live_portal import WEB, browser_env, portal, viewer  # noqa: E402
from live_stack import Stack  # noqa: E402
from run_a4 import edit, revision  # noqa: E402
from run_a5 import submit, verify_commit  # noqa: E402
from run_a8 import download  # noqa: E402
from run_web import phantom  # noqa: E402


def stack_images(folder):
    """复用双版验收中的几何体，各平面沿同一法向等间距排布。"""
    plane, _, volume = phantom(folder)
    pixels = np.asanyarray(nib.Nifti1Image.from_bytes(volume).dataobj)
    ds = pydicom.dcmread(io.BytesIO(plane))
    # 模拟允许的编码格式，显式标明人工生成。普通 CT 仍需经过标准头字段和深度质检流程。
    ds.PatientID = "LIDC-IDRI-SYNTHETIC-CT-PHANTOM"
    del ds.PatientName
    ds.PatientIdentityRemoved = "YES"
    ds.BurnedInAnnotation = "NO"
    ds.Modality = "CT"
    ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID = CTImageStorage
    ds.FrameOfReferenceUID = generate_uid(prefix=None)
    ds.SeriesInstanceUID = generate_uid(prefix=None)
    ds.ImageType = ["ORIGINAL", "PRIMARY", "AXIAL"]
    ds.PatientPosition = "HFS"
    ds.RescaleSlope = 1
    ds.RescaleIntercept = -1000
    ds.RescaleType = "HU"
    ds.WindowCenter = -220
    ds.SliceThickness = ds.SpacingBetweenSlices = 2
    del ds.ConversionType

    def image(k):
        ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = generate_uid(prefix=None)
        ds.InstanceNumber = k + 1
        ds.ImagePositionPatient = [0, 0, k * 2]
        ds.PixelData = pixels[:, :, k].T.astype("<u2").tobytes()
        out = io.BytesIO()
        ds.save_as(out, enforce_file_format=True)
        return out.getvalue()

    files = [image(k) for k in range(pixels.shape[2])]
    ds.SeriesNumber = 2
    ds.SeriesInstanceUID = generate_uid(prefix=None)
    return files, image(0)


def seed(stack, pair=False):
    c = Client(stack)
    p, subject = c.new_dataset()
    c.send(
        p,
        dict(name="CT 体模 · 多平面重建", description="全部由几何参数生成，不含真实来源影像。"),
        method="PATCH",
    )
    series, other = stack_images(synthetic(stack))
    if pair:
        series = series[:2]
    states = [
        c.upload(p, data, subject, relative_path=f"series/{i:02d}.dcm")["state"]
        for i, data in enumerate(series)
    ]
    target = states[0]["object_id"]
    states.append(c.upload(p, other, subject, relative_path="outside.dcm")["state"])
    w = "/workspaces/" + c.send(p + "/workspaces", {}, status=201)["id"]
    c.send(w + "/changes:batch", revision(0, items=[edit(s) for s in states]))
    c.send(w + "/staging", revision(1, stage_all=True))
    head = verify_commit(c, p, submit(c, w, "合成多层 CT"), states)
    path = p + "/commits/" + head["id"] + "/objects/" + target + "/viewer"
    link = c.send(path)
    assert link["rendering"] == "DICOM_VOLUME"
    index = json.loads(download(c, link["dicom_json_url"]))
    (study,) = index["studies"]
    (selected,) = study["series"]
    frames = selected["instances"]
    assert len(frames) == len(series) == (2 if pair else 24)
    assert {frame["metadata"]["InstanceNumber"] for frame in frames} == set(
        range(1, len(series) + 1)
    )
    for frame in frames:
        meta = frame["metadata"]
        k = meta["InstanceNumber"] - 1
        assert meta["PatientID"] == states[k]["case_id"]
        assert meta["ImagePositionPatient"] == [0, 0, 2 * k] and meta["PixelSpacing"] == [1, 1]
        assert meta["SeriesInstanceUID"] == link["series_uid"] and "PatientName" not in meta
        assert hashlib.sha256(download(c, frame["url"])).hexdigest() == states[k]["sha256"]
    assert stack.db.execute("SELECT count(*) FROM release_requests").fetchone() == (0,)
    print(f"多层 CT 取件通过，原序列 {len(series)} 张切片逐一核对", flush=True)
    # 只改变一个像素字节，保留 Study、Series、SOP 和逻辑对象身份。
    ds = pydicom.dcmread(io.BytesIO(series[0]))
    ds.PixelData = bytes([ds.PixelData[0] ^ 1]) + ds.PixelData[1:]
    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    revised = c.upload(p, buf.getvalue())
    changed = {**states[0], "sha256": revised["sha256"], "size_bytes": revised["size_bytes"]}
    assert changed["sha256"] != states[0]["sha256"]
    version = c.send(w)["lock_version"]
    c.send(w + "/changes", revision(version, **edit(changed)), status=201)
    c.send(w + "/staging", revision(version + 1, stage_all=True))
    updated = [changed, *states[1:]]
    current = verify_commit(c, p, submit(c, w, "修订第一张切片"), updated)

    def read_series(snapshot, selected, expected):
        endpoint = (
            p + "/commits/" + snapshot["id"] + "/objects/" + selected["object_id"] + "/viewer"
        )
        link = c.send(endpoint)
        (study,) = json.loads(download(c, link["dicom_json_url"]))["studies"]
        (members,) = study["series"]
        assert len(members["instances"]) == len(expected), (
            len(members["instances"]),
            len(expected),
        )
        hashes = {}
        for item in members["instances"]:
            meta = item["metadata"]
            assert meta["SeriesInstanceUID"] == link["series_uid"]
            assert meta["StudyInstanceUID"] == link["study_uid"]
            hashes[meta["InstanceNumber"]] = hashlib.sha256(download(c, item["url"])).hexdigest()
        assert hashes == {n: state["sha256"] for n, state in enumerate(expected, start=1)}

    for selected in updated[:2]:
        read_series(current, selected, updated[:-1])
    read_series(head, states[0], states[:-1])
    read_series(current, states[-1], [states[-1]])
    # 只在本次合成库模拟升级前缺少实例目录的旧修订。
    assert stack.project.startswith("mvm-check-") and stack.db.info.host == "127.0.0.1"
    assert (
        stack.db.execute(
            "DELETE FROM image_instances WHERE file_object_id=%s", (revised["file_object_id"],)
        ).rowcount
        == 1
    )
    for selected in updated[:2]:
        read_series(current, selected, updated[:-1])
    # 同病例另一序列的历史文件既缺目录又已隔离，不能让本序列一起不可用。
    outside = stack.db.execute(
        "SELECT file_object_id FROM commit_items WHERE commit_id=%s AND object_id=%s",
        (current["id"], updated[-1]["object_id"]),
    ).fetchone()[0]
    stack.db.execute("DELETE FROM image_instances WHERE file_object_id=%s", (outside,))
    stack.db.execute("UPDATE file_objects SET content_status='QUARANTINED' WHERE id=%s", (outside,))
    read_series(current, updated[0], updated[:-1])
    if pair:
        # 反向检查实际成员仍会阻断整个序列，不能静默漏片。
        stack.db.execute(
            "UPDATE file_objects SET content_status='QUARANTINED' WHERE id=%s",
            (revised["file_object_id"],),
        )
        route = p + "/commits/" + current["id"] + "/objects/" + updated[1]["object_id"] + "/viewer"
        ticket = c.send(route)["dicom_json_url"].removeprefix("/api/v1")
        assert c.send(ticket, status=409)["code"] == "FILE_QUARANTINED"
    print("DICOM_REVISION PASS 双向读取、历史摘要、外部序列和缺失目录", flush=True)
    return dict(
        dataset=head["dataset_id"],
        ref=c.send(p + "/refs")["items"][0]["id"],
        commit=current["id"],
        target=target,
        slices=len(series),
    )


def run(output, pair):
    with Stack() as stack:
        stack.start()
        stack.start_temporal()
        stack.start_orthanc()
        stack.start_worker()
        info = seed(stack, pair)
        if output:
            output.mkdir(parents=True, exist_ok=True)
            info.update(
                url=portal(stack, viewer(stack)),
                issuer=stack.issuer,
                output=str(output.resolve()),
            )
            subprocess.run(
                ["node", "tests/volume.mjs"],
                cwd=WEB,
                env=browser_env(),
                input=json.dumps(info).encode(),
                check=True,
                timeout=200,
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="同时运行浏览器检查并保存合成体模截图")
    parser.add_argument("--pair", action="store_true", help="使用两张切片执行修订回归")
    args = parser.parse_args()
    run(args.output, args.pair)
