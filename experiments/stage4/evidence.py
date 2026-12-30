"""用库外材料重建两份清单，另用 NumPy 和 nibabel 核对裁剪窗口与空间坐标。"""

from __future__ import annotations

import random
from dataclasses import asdict

import nibabel as nib
import numpy as np
from manifest_v4 import build_manifest_v4
from version_control import entry

from medprovenance_sdk import SnapshotPin
from medprovenance_sdk.proof import identifier, require
from mvm_imaging_worker.research.admission import Admission
from mvm_imaging_worker.research.engine import Recipe, digest, sha
from mvm_imaging_worker.semantics import nifti_semantic


def snapshot(commit: dict) -> dict:
    names = (
        "id",
        "dataset_id",
        "parent_commit_id",
        "changeset_digest",
        "manifest_digest",
        "merkle_root",
    )
    return {key: commit[key] for key in names}


def verify_snapshot(commit: dict, states: list[dict], parent: dict | None) -> SnapshotPin:
    require(commit["parent_commit_id"] == (parent["id"] if parent else None))
    if parent:
        require(parent["dataset_id"] == commit["dataset_id"] and parent["id"] != commit["id"])
    built = build_manifest_v4(
        dataset_id=commit["dataset_id"],
        commit_id=commit["id"],
        parent_commit_id=commit["parent_commit_id"],
        parent_manifest_digest=parent["manifest_digest"] if parent else None,
        changeset_digest=commit["changeset_digest"],
        entries=[entry(item) for item in states],
    )
    require(commit["manifest_digest"] == built["manifest_digest"])
    require(commit["merkle_root"] == built["merkle_root"])
    return SnapshotPin(
        commit["dataset_id"], commit["id"], built["manifest_digest"], built["merkle_root"]
    )


def read_volume(data: bytes, state: dict) -> nib.Nifti1Image:
    require(state["format"] == "NIfTI" and state["role"] == "image")
    volume = nib.Nifti1Image.from_bytes(data)
    require(volume.header.get_xyzt_units()[0] == "mm")
    require(volume.header.get_data_dtype().name == "int16")
    require(len(volume.shape) == 3 and volume.header.get_sform(coded=True)[1] == 1)
    require(volume.header.get_qform(coded=True)[1] == 1)
    require(np.array_equal(volume.get_sform(), volume.get_qform()))
    # 重用登记时的对象身份，按本次实际字节重取文件与语义字段。
    observed = {
        **state,
        "sha256": sha(data),
        "size_bytes": len(data),
        "metadata_snapshot": {
            **state["metadata_snapshot"],
            "semantic": nifti_semantic(volume.header),
        },
    }
    require(digest(observed) == digest(state))
    return volume


def check_geometry(
    source: bytes, result: bytes, config: dict, before: dict, after: dict
) -> list[int]:
    original = read_volume(source, before)
    crop = read_volume(result, after)
    size = tuple(config["size_xyz"])
    require(crop.shape == size)
    generator = random.Random(config["seed"])
    index = [generator.randrange(d - n + 1) for d, n in zip(original.shape, size, strict=True)]
    slices = tuple(slice(i, i + n) for i, n in zip(index, size, strict=True))
    expected = np.asarray(original.dataobj)[slices]
    require(np.array_equal(expected, np.asarray(crop.dataobj)))
    shift = np.eye(4)
    shift[:3, 3] = index
    require(np.array_equal(original.affine @ shift, crop.affine))
    return index


def metrics(
    grant: Admission, source: dict, output: dict, commit: dict, artifact: dict, index: list[int]
) -> dict:
    return {
        "workflow_id": grant.workflow_id,
        "executed_by": grant.owner_id,
        "trust_basis": "LOCAL_SNAPSHOT",
        "input_object_id": source["object_id"],
        "input_state_digest": digest(source),
        "output_commit_id": commit["id"],
        "output_manifest_digest": commit["manifest_digest"],
        "output_merkle_root": commit["merkle_root"],
        "output_object_id": output["object_id"],
        "output_state_digest": digest(output),
        "output_sha256": output["sha256"],
        "file_object_id": artifact["file_object_id"],
        "artifact_id": artifact["id"],
        "roi_index_xyz": index,
    }


def verify_record(record: dict) -> None:
    before, after = record["input_state"], record["output_state"]
    start, end = record["source_commit"], record["output_commit"]
    states = [before, record["external_state"]]
    pin = verify_snapshot(start, states, None)
    verify_snapshot(end, [*states, after], start)
    require(before["case_id"] == after["case_id"] and before["sha256"] != after["sha256"])
    recipe = Recipe(**record["recipe"])
    owner = identifier(record["owner_id"])
    run, frozen = record["run"], record["frozen"]
    grant = Admission(
        owner, frozen["experiment_id"], run["id"], digest(frozen), digest(before), pin, recipe
    )
    detail = {"id": grant.experiment_id, "owner_id": owner, "inputs": [frozen], "runs": [run]}
    grant.check(owner, detail, status="SUCCEEDED")
    require(
        frozen["object_list"] == [before["object_id"]]
        and frozen["case_list"] == [before["case_id"]]
    )
    require(
        frozen["release_commitment_digest"] is None
        and frozen["changeset_digest"] == start["changeset_digest"]
    )
    subset = dict(
        subset_manifest_schema_version="1.0",
        dataset_id=pin.dataset_id,
        dataset_commit_id=pin.commit_id,
        dataset_manifest_digest=pin.manifest_digest,
        canonicalization_scheme="RFC8785-JCS",
        entries=[entry(before)],
    )
    require(digest(subset) == frozen["subset_manifest_digest"])
    (artifact,) = run["artifacts"]
    require(artifact["run_id"] == run["id"] and artifact["artifact_type"] == "nifti-roi-v1")
    require(artifact["file_object_id"] == record["output_file_object_id"])
    require(run["error_code"] is None and bool(run["started_at"]) and bool(run["completed_at"]))
    require(
        run["metrics_json"] == metrics(grant, before, after, end, artifact, record["roi_index_xyz"])
    )
    require(asdict(pin) == record["input_pin"])
