"""联合检查生产构建、真实身份服务、Kestrel、可视化与分支操作。"""

import argparse
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import nibabel as nib
import numpy as np
import pydicom

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_client import Client, synthetic  # noqa: E402
from live_portal import WEB, browser_env, portal, viewer  # noqa: E402
from live_stack import ROOT, Stack  # noqa: E402
from run_a4 import edit, revision  # noqa: E402
from run_a5 import digest, submit, verify_commit  # noqa: E402
from run_a7 import wait_release  # noqa: E402
from run_b5 import experiment, registration, save_inputs  # noqa: E402
from test_chain import Chain  # noqa: E402


def phantom(folder):
    """生成可辨认的几何测试体，只包含椭圆、标尺和合成噪声。"""
    rng = np.random.default_rng(90)
    x, y, z = np.ogrid[-1:1:160j, -1:1:160j, -1:1:24j]
    r = (x / 0.77) ** 2 + (y / 0.93) ** 2 + (z / 1.18) ** 2
    field = np.zeros(r.shape)
    field[r < 1] = 1390
    field[r < 0.925] = 710
    for center in [-0.298, 0.298]:
        inside = ((x - center) / 0.27) ** 2 + ((y + 0.09) / 0.51) ** 2 + (z / 0.95) ** 2
        field[inside < 1] = 290
        field[(inside < 0.93) & (np.abs(np.sin(19 * x + 21 * y + z)) < 0.07)] = 550
    field[x * x + (y - 0.44) ** 2 + z * z / 10 < 0.013] = 1620
    field += rng.normal(0, 26, size=r.shape) * (r < 1)
    field = np.clip(field, 0, 1900).astype("<i2")
    image = nib.Nifti1Image(field, np.diag([1, 1, 2, 1]))
    image.set_sform(image.affine, code=1)
    image.set_qform(image.affine, code=1)
    image.header.set_xyzt_units("mm")
    nifti = image.to_bytes()
    ds = pydicom.dcmread(folder / "image-000000.dcm")
    ds.Rows, ds.Columns = field.shape[:2]
    ds.PixelSpacing = [1, 1]
    ds.WindowCenter = 780
    ds.WindowWidth = 1600
    ds.SeriesNumber = 1
    ds.InstanceNumber = 1
    ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
    ds.ImagePositionPatient = [0, 0, 0]

    def frame(delta):
        pixels = field[:, :, 12].copy()
        if delta:
            pixels[96:108, 62:74] = 1480
        ds.PixelData = pixels.T.astype("<u2").tobytes()
        dst = io.BytesIO()
        ds.save_as(dst, enforce_file_format=True)
        return dst.getvalue()

    return frame(False), frame(True), nifti


def seed(stack, anchor):
    c = Client(stack)
    empty, _ = c.new_dataset()
    c.send(empty, dict(name="独立验证集 · 待导入"), method="PATCH")
    p, subject = c.new_dataset()
    c.send(
        p,
        dict(name="多模态影像 · 合成队列", description="科研演示专用，不含临床影像。"),
        method="PATCH",
    )
    before, after, volume = phantom(synthetic(stack))
    image = c.upload(p, before, subject, relative_path="scan/phantom.dcm")["state"]
    w = "/workspaces/" + c.send(p + "/workspaces", {}, status=201)["id"]
    c.send(w + "/changes", revision(0, **edit(image, source_layer="raw-imaging")), status=201)
    c.send(w + "/staging", revision(1, stage_all=True))
    root = verify_commit(c, p, submit(c, w, "登记初始影像"), [image])
    main = c.send(p + "/refs")["items"][0]
    work = c.send(
        p + "/branches",
        dict(
            name="WORK/review",
            purpose="影像校对",
            base_commit_id=root["id"],
            source_ref_id=main["id"],
            expected_source_head=root["id"],
            expected_source_lock_version=main["lock_version"],
        ),
        status=201,
    )
    row = c.upload(p, after)
    modified = {**image, "sha256": row["sha256"], "size_bytes": row["size_bytes"]}
    lock = c.send(w)["lock_version"]
    c.send(w + "/changes", revision(lock, **edit(modified, source_layer="curation")), status=201)
    c.send(w + "/staging", revision(lock + 1, stage_all=True))
    parent = verify_commit(c, p, submit(c, w, "复核像素修订"), [modified])
    e = experiment(c, "双版像素比较")
    initial = registration(root, [image])
    save_inputs(c, e, initial, key="baseline")
    c.send(e + "/inputs", initial, status=201, key="baseline")
    body = registration(parent, [modified])
    save_inputs(c, e, body)
    c.send(e + "/inputs", body, status=201, key="original")
    v = c.upload(p, volume, subject, relative_path="scan/volume.nii")["state"]
    source = nib.Nifti1Image.from_bytes(volume)
    filled = (np.asanyarray(source.dataobj) > 1500).astype("uint8")
    label = nib.Nifti1Image(filled, source.affine)
    label.set_qform(source.affine, code=1)
    label.header.set_xyzt_units("mm")
    label.set_sform(source.affine, code=0)
    target = dict(
        object_id=v["object_id"],
        file_sha256=v["sha256"],
        semantic_metadata_digest=digest(v["metadata_snapshot"]["semantic"]),
    )
    mask = c.upload(
        p,
        label.to_bytes(),
        subject,
        role="annotation",
        relative_path="scan/label.nii",
        metadata_snapshot={"annotation_targets": [target]},
    )["state"]
    lock = c.send(w)["lock_version"]
    c.send(
        w + "/changes:batch",
        revision(
            lock,
            items=[edit(v, source_layer="raw-imaging"), edit(mask, source_layer="annotations")],
        ),
    )
    c.send(w + "/staging", revision(lock + 1, stage_all=True))
    current = verify_commit(c, p, submit(c, w, "加入三维体数据与标注"), [modified, v, mask])
    lock = c.send(w)["lock_version"]
    c.send(
        w + "/changes:batch",
        revision(
            lock,
            items=[
                edit({**modified, "relative_path": "review/phantom.dcm"}, source_layer="curation"),
                edit(
                    {**v, "relative_path": "review/volume.nii"},
                    source_layer="raw-imaging",
                    actor_kind="QC_WORKER",
                ),
            ],
        ),
    )
    c.send(w + "/staging", revision(lock + 1, source_layers=["curation"]))
    uids = {}
    for who, role in [("researcher-1", "EDITOR"), ("reviewer-1", "REVIEWER")]:
        uid = Client(stack, who).send("/users/me")["id"]
        uids[who] = uid
        c.send(p + "/members", dict(user_id=uid, role=role))
    if anchor:
        target = p + "/commits/" + parent["id"] + "/release"
        wait_release(c, c.send(target, {}, status=202))
    return dict(
        dataset=current["dataset_id"],
        ref=main["id"],
        commit=current["id"],
        manifest=current["manifest_digest"],
        root=root["id"],
        parent=parent["id"],
        work=work["id"],
        experiment=e.split("/")[-1],
        workspace=w.split("/")[-1],
        volume=v["object_id"],
        mask=mask["object_id"],
        image=image["object_id"],
        other=empty.split("/")[-1],
        users=uids,
    )


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serve", action="store_true", help="供本机手动查看，按 Ctrl+C 结束")
    parser.add_argument("--chain", action="store_true", help="附加测试链，核对真实发布")
    parser.add_argument("--output", type=Path, help="保存合成数据的验收截图")
    parser.add_argument("--record", action="store_true", help="录制合成演示并保存分段字幕时间")
    parser.add_argument("--layout-only", action="store_true", help="只复核受影响的导航、核验与窄屏")
    args = parser.parse_args()
    if args.layout_only and (args.record or args.serve):
        parser.error("布局专项不与录制或手动服务共用")
    if args.record and (not args.output or not args.chain or args.serve):
        parser.error("录制只适用于指定 --chain 和 --output 的自动化合成验收")
    with Stack() as stack:
        stack.start()
        stack.start_temporal()
        stack.start_orthanc()
        ohif = viewer(stack)
        if args.chain:
            chain = Chain(stack)
            chain.start()
            chain.start_signer()
            stack.worker_settings = chain.worker_settings
        stack.start_worker()
        stack.start_qc()
        data = seed(stack, args.chain)
        url = portal(stack, ohif)
        desktop_env = {
            **browser_env(),
            "MVM_TEST_API": stack.api + "/",
            "MVM_PORTAL_CHECK": json.dumps(data),
            "MVM_PORTAL_RESULT": str(stack.temp / "desktop-commit.txt"),
        }
        if args.serve:
            print("本轮独立门户", url, "手动检查目录", stack.temp, flush=True)
            (stack.temp / "test-session.json").write_text(
                json.dumps(dict(data=data, url=url, issuer=stack.issuer)), encoding="utf-8"
            )
            until = time.monotonic() + 3600
            while time.monotonic() < until and not (stack.temp / "finish").exists():
                time.sleep(0.5)
            return
        subprocess.run(
            [
                "dotnet",
                "test",
                "tests/MedProvenance.E2E.Tests",
                "-c",
                "Release",
                "--no-build",
                "--filter",
                "FullyQualifiedName~DesktopReadsPinnedPortalSnapshot",
            ],
            cwd=ROOT,
            env=desktop_env,
            check=True,
        )
        observed = (stack.temp / "desktop-commit.txt").read_text(encoding="utf8")
        assert observed == data["commit"], "桌面未完成固定快照检查"
        print("PORTAL_SNAPSHOT PASS", flush=True)
        config = dict(
            data=data, url=url, issuer=stack.issuer, chain=args.chain, recording=args.record
        )
        if args.layout_only:
            config["section"] = "overview,evidence,display"
        if args.output:
            args.output.mkdir(parents=True, exist_ok=True)
            config["output"] = str(args.output.resolve())
        subprocess.run(
            ["node", "tests/portal.mjs"],
            input=json.dumps(config),
            cwd=WEB,
            text=True,
            env={**browser_env(), "PATH": os.environ["PATH"]},
            check=True,
            timeout=540 if args.record else 360,
        )
    print("Web 与桌面固定版本联合验收通过")


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        print("已关闭本轮测试门户。")
