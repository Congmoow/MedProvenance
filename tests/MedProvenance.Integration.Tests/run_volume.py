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


def seed(stack):
    c = Client(stack)
    p, subject = c.new_dataset()
    c.send(
        p,
        dict(name="CT 体模 · 多平面重建", description="全部由几何参数生成，不含真实来源影像。"),
        method="PATCH",
    )
    series, other = stack_images(synthetic(stack))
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
    assert len(frames) == len(series) == 24
    assert {frame["metadata"]["InstanceNumber"] for frame in frames} == set(range(1, 25))
    for frame in frames:
        meta = frame["metadata"]
        k = meta["InstanceNumber"] - 1
        assert meta["PatientID"] == states[k]["case_id"]
        assert meta["ImagePositionPatient"] == [0, 0, 2 * k] and meta["PixelSpacing"] == [1, 1]
        assert meta["SeriesInstanceUID"] == link["series_uid"] and "PatientName" not in meta
        assert hashlib.sha256(download(c, frame["url"])).hexdigest() == states[k]["sha256"]
    assert stack.db.execute("SELECT count(*) FROM release_requests").fetchone() == (0,)
    print("多层 CT 取件通过，同病例的另一序列未混入，24 张切片逐一核对", flush=True)
    return dict(
        dataset=head["dataset_id"],
        ref=c.send(p + "/refs")["items"][0]["id"],
        commit=head["id"],
        target=target,
        slices=len(series),
    )


def run(output):
    with Stack() as stack:
        stack.start()
        stack.start_temporal()
        stack.start_orthanc()
        stack.start_worker()
        info = seed(stack)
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
    args = parser.parse_args()
    run(args.output)
