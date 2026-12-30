"""通过真实 API 与独立队列验收合成影像裁剪，仅在本轮临时栈内注入故障。"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
import uuid
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

import nibabel as nib
import numpy as np
from temporalio.client import Client as TemporalClient
from temporalio.client import WorkflowFailureError
from temporalio.exceptions import ApplicationError

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from live_client import Client  # noqa: E402
from live_stack import ROOT, Stack  # noqa: E402
from run_a4 import edit, revision  # noqa: E402
from run_a5 import submit, verify_commit  # noqa: E402
from run_b5 import registration, save_inputs  # noqa: E402

for relative in ("services/imaging-worker/src", "packages/sdk-python/src", "experiments/stage4"):
    sys.path.insert(0, str(ROOT / relative))

from evidence import check_geometry, metrics, snapshot, verify_record  # noqa: E402
from materials import CONFIG, prepare, seal  # noqa: E402

from medprovenance_sdk import AuthorizedDataset, IntegrityMismatchError, SnapshotPin  # noqa: E402
from medprovenance_sdk.proof import canonical  # noqa: E402
from mvm_imaging_worker.config import ImagingWorkerConfig  # noqa: E402
from mvm_imaging_worker.research.admission import Admission, Source, verify_state  # noqa: E402
from mvm_imaging_worker.research.engine import REPOSITORY, Recipe, digest, sha  # noqa: E402
from mvm_imaging_worker.research.worker import Job, dispatch, serve  # noqa: E402


def phantom():
    grid = np.indices((48, 40, 24), dtype=np.int16)
    field = (grid[0] + 53 * grid[1] + 911 * grid[2] - 950).astype("<i2")
    affine = np.diag([1.25, 1.5, 2.5, 1])
    affine[:3, 3] = [-20, -31, 2]
    image = nib.Nifti1Image(field, affine)
    image.header.set_xyzt_units("mm")
    image.set_sform(affine, code=1)
    image.set_qform(affine, code=1)
    return image.to_bytes()


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def pin(commit):
    return SnapshotPin(
        commit["dataset_id"], commit["id"], commit["manifest_digest"], commit["merkle_root"]
    )


def wait_qc(c, commit, state):
    root = f"/datasets/{commit['dataset_id']}/commits/{commit['id']}"
    path = root + f"/objects/{state['object_id']}/viewer"
    end = time.monotonic() + 90
    while time.monotonic() < end:
        status = c.send(path)["qc_status"]
        if status != "PENDING":
            assert status == "PASS", status
            return
        time.sleep(0.5)
    raise TimeoutError("合成影像未完成深度质检")


def import_subject(c):
    prefix, subject = c.new_dataset()
    data = phantom()
    primary = c.upload(prefix, data, subject, relative_path="source.nii")["state"]
    external = bytearray(data)
    external[-1] ^= 1
    control = c.upload(prefix, bytes(external), subject, relative_path="external.nii")["state"]
    workspace = "/workspaces/" + c.send(prefix + "/workspaces", {}, status=201)["id"]
    c.send(workspace + "/changes:batch", revision(0, items=[edit(primary), edit(control)]))
    c.send(workspace + "/staging", revision(1, stage_all=True))
    commit = verify_commit(
        c, prefix, submit(c, workspace, "合成输入与独立导入"), [primary, control]
    )
    for state in (primary, control):
        wait_qc(c, commit, state)
    print("输入版本 PASS 两对象已完成深度质检，仅一个进入实验子集", flush=True)
    return prefix, subject, commit, primary, control


class DropFirstReceipt(Job):
    def publish(self, data: bytes) -> None:
        first = not self.result_path.exists()
        super().publish(data)
        if first:
            raise OSError("验收故障：原子落盘后丢失回执")


@dataclass
class Trial:
    client: Client
    experiment: str
    frozen: dict
    job: Job
    started: str

    @property
    def path(self):
        return self.experiment + "/runs/" + self.job.source.admission.run_id

    def finish(self, *, result=None, error=None):
        assert (result is None) != (error is None)
        payload = dict(
            status="FAILED" if error else "SUCCEEDED",
            started_at=self.started,
            completed_at=now(),
            metrics_json=result or {},
            error_code=error,
        )
        record = self.client.send(self.path + "/result", payload, key="terminal")
        assert self.client.send(self.path + "/result", payload, key="terminal") == record
        assert self.client.send(self.experiment)["runs"] == [record]
        assert record["status"] == payload["status"]
        return record


def create_trial(owner, commit, state, recipe, config, staging, name, parameters):
    new = owner.send("/experiments", dict(name=name, purpose="合成影像裁剪复演"), status=201)
    e = "/experiments/" + new["id"]
    body = {
        **registration(commit, [state]),
        "code_commit_id": recipe.code_commit_id,
        "preprocess_config_digest": recipe.config_digest,
    }
    if name == "基准":
        save_inputs(owner, e, body)
    frozen = owner.send(e + "/inputs", body, status=201, key="original")
    check = owner.send("/verification/" + frozen["evidence_verification_id"])
    assert check["status"] == "PASS" and check["verification_scope"] == "EVIDENCE_REPLAY"
    assert check["trust_basis"] == "LOCAL_SNAPSHOT" and not frozen["release_commitment_digest"]
    request = dict(
        experiment_input_id=frozen["id"],
        code_repository=REPOSITORY,
        code_commit_id=recipe.code_commit_id,
        parameters=parameters,
        environment=recipe.environment,
        container_image_digest=recipe.image_digest,
        status="PENDING",
        started_at=None,
        completed_at=None,
    )
    run = owner.send(e + "/runs", request, key="register", status=201)
    assert owner.send(e + "/runs", request, key="register", status=201) == run
    started = now()
    start = dict(
        status="RUNNING", started_at=started, completed_at=None, metrics_json={}, error_code=None
    )
    owner.send(e + "/runs/" + run["id"] + "/result", start, key="start")
    identity = owner.send("/users/me")["id"]
    admission = Admission(
        identity, new["id"], run["id"], digest(frozen), digest(state), pin(commit), recipe
    )

    def lookup():
        return owner.send("/users/me")["id"], owner.send(e)

    source = Source(admission, owner.api, lambda: owner.token, lookup, state)
    job_class = DropFirstReceipt if name == "基准" else Job
    return Trial(owner, e, frozen, job_class(source, config, staging), started)


async def process(trial, temporal, worker_config, expected=None):
    job = trial.job
    # 先持久化运行并投递两次，再启动独立科研队列，模拟调度成功但应答丢失。
    first = await dispatch(temporal, worker_config, job)
    recovered = await dispatch(temporal, worker_config, job)
    execution = (await first.describe()).run_id
    assert execution == (await recovered.describe()).run_id
    registry = {job.source.admission.run_id: job}
    async with serve(temporal, worker_config, registry.__getitem__):
        try:
            receipt = await asyncio.wait_for(recovered.result(), 235)
        except WorkflowFailureError as exc:
            cause = exc.cause
            while cause and not isinstance(cause, ApplicationError):
                cause = getattr(cause, "cause", None)
            if not expected or not cause or cause.type != expected or not cause.non_retryable:
                raise
            receipt = None
    assert (receipt is None) == bool(expected)
    attached = await dispatch(temporal, worker_config, job)
    assert execution == (await attached.describe()).run_id
    history = await recovered.fetch_history()
    sensitive = (trial.client.token.encode(), str(job.staging).encode(), phantom()[:256])
    attempts = []
    for event in history.events:
        if event.HasField("activity_task_started_event_attributes"):
            attempts.append(event.activity_task_started_event_attributes.attempt)
        serialized = event.SerializeToString()
        for value in sensitive:
            assert value not in serialized
    assert max(attempts) == (1 if expected else 2)
    if expected:
        assert not job.result_path.exists()
        failed = trial.finish(error=expected)
        assert not failed["artifacts"] and failed["error_code"] == expected
        print("失败对照 PASS", expected, "无产物", flush=True)
        return None
    assert await attached.result() == receipt
    print("调度恢复 PASS 两次投递复用同一执行，落盘丢回执后第 2 次接回", flush=True)
    return job.collect(receipt)


def register_output(c, prefix, subject, trial, data, commit, primary, external):
    grant = trial.job.source.admission
    assert trial.job.collect({"sha256": sha(data), "size_bytes": len(data)}) == data
    main = c.send(prefix + "/refs")["items"][0]
    spec = dict(
        name="WORK/roi",
        purpose="合成裁剪复演",
        source_ref_id=main["id"],
        base_commit_id=commit["id"],
        expected_source_head=commit["id"],
        expected_source_lock_version=main["lock_version"],
    )
    branch = c.send(prefix + "/branches", spec, status=201, key=grant.run_id)
    ws = c.send(
        prefix + "/workspaces", {"target_ref_id": branch["id"]}, status=201, key=grant.run_id
    )
    path = "/workspaces/" + ws["id"]

    def upload():
        return c.upload(
            prefix,
            data,
            subject,
            relative_path="roi.nii",
            key=grant.run_id,
            stable_key=str(uuid.uuid5(uuid.UUID(grant.run_id), "roi")),
        )

    stored = upload()
    assert upload() == stored
    output = stored["state"]
    index = check_geometry(phantom(), data, CONFIG, primary, output)
    c.send(path + "/changes", revision(0, **edit(output)), status=201, key=grant.run_id)
    c.send(path + "/staging", revision(1, stage_all=True), key=grant.run_id)
    request = revision(2, message="确定性裁剪结果")
    job = c.send(path + "/commit", request, key=grant.run_id, status=202)
    target = verify_commit(c, prefix, job, [primary, external, output])
    replay = c.send(path + "/commit", request, key=grant.run_id, status=202)
    # 异步任务完成后同键返回原任务的当前状态，初次受理时尚未产生提交摘要。
    assert replay == c.send("/commit-requests/" + job["id"])
    assert replay["status"] == "COMMITTED" and replay["id"] == job["id"]
    assert replay["target_ref_id"] == branch["id"] == job["target_ref_id"]
    assert replay["commit_id"] == job["candidate_commit_uuid"] == target["id"]
    for key in ("changeset_digest", "manifest_digest", "merkle_root"):
        assert replay[key] == target[key]
    assert target["parent_commit_id"] == commit["id"] and main in c.send(prefix + "/refs")["items"]
    wait_qc(c, target, output)
    retrieved = AuthorizedDataset(
        trial.client.api,
        lambda: trial.client.token,
        pin(target),
        filters={"object_ids": [output["object_id"]]},
        proof_mode="case",
    )
    member, content, stats = retrieved.read(0)
    verify_state(output, member, digest(output))
    assert content == data and stats.source == "ORIGIN"
    body = dict(file_object_id=stored["file_object_id"], artifact_type="nifti-roi-v1")
    artifact = trial.client.send(trial.path + "/artifacts", body, key="roi", status=201)
    assert trial.client.send(trial.path + "/artifacts", body, key="roi", status=201) == artifact
    result = trial.finish(result=metrics(grant, primary, output, target, artifact, index))
    assert result["artifacts"] == [artifact]
    print("版本与产物 PASS WORK 分支一次提交、一次绑定、结果已从原站重新核验", flush=True)
    return dict(
        owner_id=grant.owner_id,
        recipe=asdict(grant.recipe),
        frozen=trial.frozen,
        run=result,
        input_pin=asdict(grant.pin),
        input_state=primary,
        external_state=external,
        output_state=output,
        source_commit=snapshot(commit),
        output_commit=snapshot(target),
        output_file_object_id=stored["file_object_id"],
        roi_index_xyz=index,
    ), retrieved


async def verify(stack: Stack, folder: Path, recipe: Recipe):
    stack.start_worker()
    stack.start_qc()
    steward = Client(stack)
    prefix, subject, commit, primary, external = import_subject(steward)
    owner = Client(stack, "researcher-1")
    uid = owner.send("/users/me")["id"]
    steward.send(prefix + "/members", dict(user_id=uid, role="EDITOR"))
    config = ImagingWorkerConfig(temporal_host=stack.appenv["Temporal__TargetHost"])
    temporal = await TemporalClient.connect(config.temporal_host)
    trial = create_trial(
        owner, commit, primary, recipe, folder / "config.json", stack.temp, "基准", CONFIG
    )
    source = trial.job.source
    try:
        replace(
            source,
            admission=replace(source.admission, pin=replace(pin(commit), merkle_root="0" * 64)),
        ).read()
    except IntegrityMismatchError:
        pass
    else:
        raise AssertionError("替换输入信任根后仍可读取")
    raw = source.read()
    assert raw == phantom()
    (folder / "input.nii").write_bytes(raw)
    data = await process(trial, temporal, config)
    record, reader = register_output(
        steward, prefix, subject, trial, data, commit, primary, external
    )
    verify_record(record)
    missing = create_trial(
        owner, commit, primary, recipe, stack.temp / "missing.json", stack.temp, "缺失配置", CONFIG
    )
    await process(missing, temporal, config, "CONFIG_MISSING")
    invalid = {**CONFIG, "size_xyz": [49, 18, 12]}
    outside = stack.temp / "outside.json"
    outside.write_bytes(canonical(invalid))
    failed = create_trial(
        owner,
        commit,
        primary,
        replace(recipe, config_digest=digest(invalid)),
        outside,
        stack.temp,
        "超出图像",
        invalid,
    )
    await process(failed, temporal, config, "ROI_OUT_OF_BOUNDS")
    for item in (trial, missing, failed):
        detail = owner.send(item.experiment)
        assert detail["inputs"][0]["object_list"] == [primary["object_id"]]
        assert all(
            a["file_object_id"] == record["output_file_object_id"]
            for run in detail["runs"]
            for a in run["artifacts"]
        )
    ordinary = AuthorizedDataset(
        owner.api, lambda: owner.token, pin(commit), filters={"object_ids": [external["object_id"]]}
    )
    member, raw, _ = ordinary.read(0)
    verify_state(external, member, digest(external))
    assert sha(raw) == external["sha256"] != record["output_state"]["sha256"]
    print("外部导入 PASS 仅确认导入字节和版本成员身份，无加工记录", flush=True)
    steward.send(prefix + "/members/" + uid, method="DELETE")
    owner.send(trial.experiment, status=404)
    for dataset in (reader, ordinary):
        try:
            dataset.read(0)
        except PermissionError:
            continue
        raise AssertionError("已撤权仍能读回对象")
    print("撤权 PASS 已持有的输入、输出读取器均被拒绝", flush=True)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True, help="仓库外尚不存在的合成材料目录")
    parser.add_argument("--wheel", type=Path, required=True, help="已下载的 Linux SimpleITK wheel")
    args = parser.parse_args()
    folder = args.archive.resolve()
    recipe = prepare(folder, args.wheel.resolve(strict=True))
    print("镜像归档 PASS 已固定源码与运行镜像", flush=True)
    with Stack() as stack:
        stack.start()
        stack.start_temporal()
        record = asyncio.run(verify(stack, folder, recipe))
    receipt = seal(folder, record)
    print("研究运行 PASS", record["output_state"]["sha256"])
    print("独立保存以下回执 SHA-256", receipt)


if __name__ == "__main__":
    main()
