"""以真实上传、Temporal 质检和固定快照复核体素完整性及掩码判定。"""

import argparse
import gzip
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

import nibabel as nib
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_client import Client  # noqa: E402
from live_portal import WEB, browser_env, portal  # noqa: E402
from live_stack import Stack  # noqa: E402
from run_a4 import digest, edit, revision  # noqa: E402
from run_a5 import submit, verify_commit  # noqa: E402
from run_b5 import experiment, registration, save_inputs  # noqa: E402


def volume(*, rank=3, unit="mm", value=0, shift=0):
    affine = np.eye(4)
    affine[0, 3] = shift
    array = np.full((4, 4, 3, 2)[:rank], value, dtype=np.uint8)
    image = nib.Nifti1Image(array, affine)
    image.set_sform(affine, code=1)
    image.set_qform(affine, code=1)
    image.header.set_xyzt_units(unit)
    return image.to_bytes()


def commit(c, prefix, files):
    ws = "/workspaces/" + c.send(prefix + "/workspaces", {}, status=201)["id"]
    states = [item["state"] for item in files]
    c.send(ws + "/changes:batch", revision(0, items=[edit(item) for item in states]))
    c.send(ws + "/staging", revision(1, stage_all=True))
    return verify_commit(c, prefix, submit(c, ws, "合成体数据质检"), states)


def wait_qc(stack, files):
    until = time.monotonic() + 90
    while time.monotonic() < until:
        values = {
            str(k): v
            for k, v in stack.db.execute(
                "SELECT resource_id,after_json FROM audit_events "
                "WHERE action='QC_COMPLETED' ORDER BY created_at,id"
            )
        }
        if all(f["file_object_id"] in values for f in files):
            return [values[f["file_object_id"]] for f in files]
        time.sleep(0.3)
    raise TimeoutError("质检未返回全部合成对象的结果")


def payload(stack, c, chain):
    p, subject = c.new_dataset()
    raw = volume(rank=4)
    bad = c.upload(p, gzip.compress(raw[:-12]), subject, relative_path="cut.nii.gz")
    head = commit(c, p, [bad])
    path = p + "/commits/" + head["id"]
    assert c.send(path + "/release", {}, status=409)["code"] == "FILE_QUARANTINED"
    # 新工作区以当前头为基准，所以正常对照另用一个空库。
    other, target = c.new_dataset()
    data = gzip.compress(raw, mtime=0)
    control = c.upload(other, data, target, relative_path="full.nii.gz")
    clean = commit(c, other, [control])
    stack.start_qc()
    cut, intact = wait_qc(stack, [bad, control])
    assert cut["outcome"] == "REVIEW", ("四维载荷截断", cut["outcome"])
    assert intact["outcome"] == "PASS"
    assert c.send(path + "/release", {}, status=409)["code"] == "FILE_QUARANTINED"
    trial = experiment(c, "拒绝截断体数据")
    denied = c.send(trial + "/inputs", registration(head, [bad["state"]]), status=409)
    assert denied["code"] == "FILE_QUARANTINED" and not c.send(trial)["inputs"]
    assert stack.db.execute(
        "SELECT count(*) FROM release_requests WHERE commit_id=%s", (head["id"],)
    ).fetchone() == (0,)
    clean_path = other + "/commits/" + clean["id"]
    if chain:
        from run_a7 import wait_release

        assert chain.event_count(head["dataset_id"], head["id"]) == 0
        wait_release(c, c.send(clean_path + "/release", {}, status=202))
        assert chain.event_count(clean["dataset_id"], clean["id"]) == 1
    experiment_path = experiment(c, "正常四维输入")
    body = registration(clean, [control["state"]])
    save_inputs(c, experiment_path, body)
    c.send(experiment_path + "/inputs", body, status=201, key="original")
    assert len(c.send(experiment_path)["inputs"]) == 1

    # 模拟升级前的旧结果和之后的复核，不覆盖原有记录。
    for status in ("PASS", "REVIEW"):
        stack.db.execute(
            """INSERT INTO audit_events
            (id,actor_user_id,action,resource_type,resource_id,request_id,after_json,created_at)
            VALUES (%s,%s,'QC_COMPLETED','FILE_OBJECT',%s,%s,%s::jsonb,clock_timestamp())""",
            (
                uuid.uuid4(),
                c.send("/users/me")["id"],
                control["file_object_id"],
                uuid.uuid4(),
                json.dumps(
                    dict(
                        dataset_id=clean["dataset_id"],
                        sha256=control["sha256"],
                        outcome=status,
                        findings=[],
                    )
                ),
            ),
        )
        fresh = experiment(c, "复检后拒绝新的登记 " + status)
        assert c.send(fresh + "/inputs", body, status=409)["code"] == "FILE_QUARANTINED"
        assert not c.send(fresh)["inputs"]
        assert len(c.send(experiment_path)["inputs"]) == 1
    # 同摘要重新上传触发新的检查，旧记录仍在。不得依赖删除历史审计来恢复。
    assert c.upload(other, data)["file_object_id"] == control["file_object_id"]
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        result = stack.db.execute(
            """SELECT after_json->>'profile',after_json->>'outcome'
               FROM audit_events WHERE resource_id=%s AND action='QC_COMPLETED'
               ORDER BY created_at DESC,id DESC""",
            (control["file_object_id"],),
        ).fetchall()
        if len(result) == 4 and result[0] == ("nifti-qc-v2", "PASS"):
            break
        time.sleep(0.2)
    else:
        raise AssertionError("同摘要重检未完成")
    restored = experiment(c, "复核后恢复登记")
    c.send(restored + "/inputs", body, status=201)
    assert len(c.send(restored)["inputs"]) == 1
    if chain:
        # 发布已受理但尚未提交链上时出现复核，不能沿用受理时的通过结论。
        new_state = {**control["state"], "relative_path": "rechecked.nii.gz"}
        ws = "/workspaces/" + c.send(other + "/workspaces", {}, status=201)["id"]
        c.send(ws + "/changes", revision(0, **edit(new_state)), status=201)
        c.send(ws + "/staging", revision(1, stage_all=True))
        newer = verify_commit(c, other, submit(c, ws, "复核与发布竞争"), [new_state])
        stack.stop_worker()
        route = other + "/commits/" + newer["id"] + "/release"
        pending = c.send(route, {}, status=202)
        stack.db.execute(
            """INSERT INTO audit_events
               (id,actor_user_id,action,resource_type,resource_id,request_id,after_json,created_at)
               VALUES (%s,%s,'QC_COMPLETED','FILE_OBJECT',%s,%s,%s::jsonb,clock_timestamp())""",
            (
                uuid.uuid4(),
                c.send("/users/me")["id"],
                control["file_object_id"],
                uuid.uuid4(),
                json.dumps({**intact, "outcome": "REVIEW"}),
            ),
        )
        stack.start_worker()
        failed = wait_release(c, pending, "FAILED")
        assert failed["error_code"] == "FILE_QUARANTINED"
        assert chain.event_count(newer["dataset_id"], newer["id"]) == 0
        print("RECHECK_BEFORE_SIGN PASS 受理后新复核阻止发布")
    print("NIFTI_PAYLOAD PASS 截断文件未发布或登记，正常文件可登记，旧通过不能覆盖复核")


def alignment(stack, c, output):
    p, subject = c.new_dataset()
    source = c.upload(p, volume(), subject, relative_path="source.nii")
    target = dict(
        object_id=source["object_id"],
        file_sha256=source["sha256"],
        semantic_metadata_digest=digest(source["state"]["metadata_snapshot"]["semantic"]),
    )
    cases = [
        ("mm", 0, "MATCH"),
        ("meter", 0, "REVIEW"),
        ("unknown", 0, "REVIEW"),
        ("mm", 7, "REVIEW"),
    ]
    masks = [
        c.upload(
            p,
            volume(unit=unit, shift=shift, value=1),
            subject,
            role="annotation",
            relative_path=f"{unit}{shift}.nii",
            metadata_snapshot={"annotation_targets": [target]},
        )
        for unit, shift, _ in cases
    ]
    head = commit(c, p, [source, *masks])
    results = wait_qc(stack, [source, *masks])
    assert results[0]["outcome"] == "PASS"
    for (unit, shift, expected), mask, result in zip(cases, masks, results[1:], strict=True):
        route = p + "/commits/" + head["id"] + "/objects/" + mask["object_id"] + "/viewer"
        view = c.send(route)
        assert view["overlay_alignment"] == expected, (unit, shift, view["overlay_alignment"])
        assert (
            result["outcome"] == view["qc_status"] == ("PASS" if expected == "MATCH" else "REVIEW")
        )
        if expected == "REVIEW":
            # 只在隔离库追加一条误报通过的审计，验证查看器独立读头而非照搬 QC 结论。
            stack.db.execute(
                """INSERT INTO audit_events
                (id,actor_user_id,action,resource_type,resource_id,request_id,after_json,created_at)
                VALUES (%s,%s,'QC_COMPLETED','FILE_OBJECT',%s,%s,%s::jsonb,clock_timestamp())""",
                (
                    uuid.uuid4(),
                    c.send("/users/me")["id"],
                    mask["file_object_id"],
                    uuid.uuid4(),
                    json.dumps({**result, "outcome": "PASS", "findings": []}),
                ),
            )
            guarded = c.send(route)
            assert guarded["qc_status"] == "PASS" and guarded["overlay_alignment"] == "REVIEW"
    if output:
        output.mkdir(parents=True, exist_ok=True)
        data = dict(
            dataset=head["dataset_id"],
            ref=c.send(p + "/refs")["items"][0]["id"],
            commit=head["id"],
            volume=source["object_id"],
            mask=masks[0]["object_id"],
            rejected=[m["object_id"] for m in masks[1:]],
        )
        config = dict(
            data=data,
            issuer=stack.issuer,
            url=portal(stack, ""),
            section="units",
            output=str(output.resolve()),
        )
        subprocess.run(
            ["node", "tests/portal.mjs"],
            cwd=WEB,
            input=json.dumps(config).encode(),
            env=browser_env(),
            check=True,
            timeout=150,
        )
    print("NIFTI_UNITS PASS 毫米、米、未知单位和位置偏移")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chain", action="store_true", help="核对测试链的事件数")
    parser.add_argument("--case", choices=("payload", "units", "all"), default="all")
    parser.add_argument("--output", type=Path, help="追加浏览器复测，保存合成影像结果")
    args = parser.parse_args()
    with Stack() as resources:
        resources.start()
        resources.start_temporal()
        network = None
        if args.chain:
            from test_chain import Chain

            network = Chain(resources)
            network.start()
            network.start_signer()
            resources.worker_settings = network.worker_settings
        resources.start_worker()
        client = Client(resources)
        if args.case != "units":
            payload(resources, client, network)
        else:
            resources.start_qc()
        if args.case != "payload":
            alignment(resources, client, args.output)
