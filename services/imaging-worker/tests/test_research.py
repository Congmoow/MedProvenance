"""科研加工须先绑定单个已授权运行，断点恢复只认相同的产物。"""

from dataclasses import asdict, replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from temporalio.exceptions import ApplicationError

from medprovenance_sdk import IntegrityMismatchError, Member, SnapshotPin
from medprovenance_sdk.proof import canonical
from mvm_imaging_worker.config import ImagingWorkerConfig
from mvm_imaging_worker.research.admission import Admission, Source, verify_state
from mvm_imaging_worker.research.engine import (
    REPOSITORY,
    ProcessingError,
    Recipe,
    digest,
    read_config,
    sha,
)
from mvm_imaging_worker.research.worker import Activities, Job, dispatch

CONFIG = {"operation": "simpleitk-roi-v1", "seed": 17, "size_xyz": [8, 7, 6]}


def identity():
    return str(uuid4())


def sample(tmp_path):
    recipe = Recipe("c" * 40, "a" * 64, "b" * 64, digest(CONFIG))
    pin = SnapshotPin(identity(), identity(), "d" * 64, "e" * 64)
    experiment, owner, run = identity(), identity(), identity()
    payload = b"x" * 1024
    meta = {"semantic": {"datatype": "int16"}}
    obj = dict(
        role="image",
        format="NIfTI",
        relative_path="sample.nii",
        case_id="case",
        object_id=identity(),
        sha256=sha(payload),
        size_bytes=len(payload),
    )
    state = dict(**obj, metadata_snapshot=meta, object_state_schema_version="1.0")
    member = Member(
        **obj, metadata_digest=digest(meta), semantic_metadata_digest=digest(meta["semantic"])
    )
    frozen = dict(
        id=identity(),
        dataset_id=pin.dataset_id,
        dataset_commit_id=pin.commit_id,
        dataset_manifest_digest=pin.manifest_digest,
        dataset_merkle_root=pin.merkle_root,
        experiment_id=experiment,
        object_list=[member.object_id],
        code_commit_id=recipe.code_commit_id,
        preprocess_config_digest=recipe.config_digest,
    )
    record = dict(
        id=run,
        experiment_id=experiment,
        experiment_input_id=frozen["id"],
        status="RUNNING",
        code_repository=REPOSITORY,
        code_commit_id=recipe.code_commit_id,
        environment=recipe.environment,
        parameters=CONFIG.copy(),
        parameters_digest=digest(CONFIG),
        container_image_digest=recipe.image_digest,
    )
    detail = dict(id=experiment, owner_id=owner, inputs=[frozen], runs=[record])
    grant = Admission(owner, experiment, run, digest(frozen), digest(state), pin, recipe)
    source = Source(grant, "", lambda: "", lambda: (owner, detail), state)
    job = Job(source, tmp_path / "config.json", tmp_path)
    return job, member, detail


@pytest.mark.parametrize(
    "field,value",
    [
        ("seed", True),
        ("seed", -1),
        ("seed", 2**32),
        ("size_xyz", [1, 2, 0]),
        ("size_xyz", [8, 8]),
        ("size_xyz", [1, 2, 300]),
        ("operation", "unknown"),
        ("executable", "untrusted"),
    ],
)
def test_only_pinned_config(tmp_path, field, value):
    path = tmp_path / "config.json"
    config = {**CONFIG, field: value}
    path.write_bytes(canonical(config))
    with pytest.raises(ProcessingError, match="CONFIG_INVALID"):
        read_config(path, digest(config))


def test_config_is_exact_canonical_bytes(tmp_path):
    path = tmp_path / "config.json"
    with pytest.raises(ProcessingError, match="CONFIG_MISSING"):
        read_config(path, digest(CONFIG))
    path.write_bytes(canonical(CONFIG))
    assert read_config(path, digest(CONFIG)) == CONFIG
    path.write_bytes(canonical(CONFIG) + b" ")
    with pytest.raises(ProcessingError, match="CONFIG_MISMATCH"):
        read_config(path, digest(CONFIG))
    with pytest.raises(ProcessingError, match="CONFIG_INVALID"):
        read_config(path, sha(path.read_bytes()))


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", identity()),
        ("status", "SUCCEEDED"),
        ("experiment_input_id", identity()),
        ("environment", {}),
        ("code_commit_id", "d" * 40),
        ("container_image_digest", "a" * 64),
        ("parameters", {**CONFIG, "seed": 99}),
        ("parameters_digest", "f" * 64),
    ],
)
def test_changed_run(tmp_path, field, value):
    job, _, detail = sample(tmp_path)
    assert job.source.authorize() == detail["inputs"][0]
    detail["runs"][0][field] = value
    with pytest.raises(ValueError):
        job.source.authorize()


def test_owner_subset_and_state_must_match(tmp_path):
    job, member, detail = sample(tmp_path)
    source = job.source
    verify_state(source.state, member, source.admission.state_digest)
    with pytest.raises(IntegrityMismatchError):
        source.admission.check(identity(), detail)
    detail["inputs"][0]["object_list"].append(identity())
    with pytest.raises(IntegrityMismatchError):
        source.authorize()
    for field in ("case_id", "relative_path", "sha256", "object_id", "metadata_snapshot"):
        altered = {**source.state, field: {} if field == "metadata_snapshot" else identity()}
        with pytest.raises(IntegrityMismatchError):
            verify_state(altered, member, digest(altered))
    with pytest.raises(IntegrityMismatchError):
        verify_state(source.state, member, "0" * 64)
    fake = {**asdict(member), "semantic_metadata_digest": "a" * 64}
    with pytest.raises(IntegrityMismatchError):
        verify_state(source.state, Member(**fake), source.admission.state_digest)


def test_claim_is_reauthorized_and_does_not_overwrite(tmp_path):
    job, _, detail = sample(tmp_path)
    data = b"x" * 1024
    receipt = {"sha256": sha(data), "size_bytes": len(data)}
    job.publish(data)
    job.publish(data)
    with pytest.raises(ProcessingError, match="RESULT_CONFLICT"):
        job.publish(b"y" * len(data))
    assert list(tmp_path.iterdir()) == [job.result_path]
    assert job.collect(receipt) == data
    with pytest.raises(IntegrityMismatchError):
        job.collect({**receipt, "sha256": "0" * 64})
    detail["owner_id"] = identity()
    with pytest.raises(IntegrityMismatchError):
        job.collect(receipt)


def test_cancelled_job_stops_before_download(monkeypatch, tmp_path):
    job, _, _ = sample(tmp_path)
    job.config.write_bytes(canonical(CONFIG))
    calls = []
    monkeypatch.setattr("temporalio.activity.in_activity", lambda: True)
    monkeypatch.setattr("temporalio.activity.heartbeat", lambda: calls.append("heartbeat"))
    monkeypatch.setattr("temporalio.activity.is_cancelled", lambda: True)
    with pytest.raises(ProcessingError, match="CANCELLED"):
        job.execute()
    assert calls == ["heartbeat"] and not job.result_path.exists()


def test_task_must_match_admission_and_sanitize_errors(monkeypatch, tmp_path):
    job, _, _ = sample(tmp_path)
    grant = job.source.admission
    info = SimpleNamespace(workflow_id=grant.workflow_id, workflow_type="ResearchCropV1")
    monkeypatch.setattr("temporalio.activity.info", lambda: info)
    activities = Activities(lambda _: job)
    with pytest.raises(ApplicationError, match="RUN_BINDING_MISMATCH"):
        activities.crop(identity())

    def denied():
        raise PermissionError("not-for-history")

    restricted = replace(job, source=replace(job.source, lookup=denied))
    with pytest.raises(ApplicationError, match="ACCESS_DENIED") as caught:
        Activities(lambda _: restricted).crop(grant.run_id)
    assert caught.value.non_retryable and "not-for-history" not in str(caught.value)


@pytest.mark.parametrize("queue", ["", "mvm-imaging-qc", "mvm-default"])
def test_no_qc_or_business_queue_reuse(queue, tmp_path):
    import asyncio

    job, _, _ = sample(tmp_path)
    with pytest.raises(IntegrityMismatchError):
        asyncio.run(dispatch(None, ImagingWorkerConfig(research_task_queue=queue), job))
