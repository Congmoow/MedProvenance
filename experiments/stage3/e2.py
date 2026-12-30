"""对真实 HTTP、SQL、对象存储与工作流提交预先标注的变化，不向报告写入病例标识。"""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

import nibabel as nib
import numpy as np
import pydicom

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PLAN, ROOT, existing, identity, record, require, scratch, wall  # noqa: E402

sys.path.insert(0, str(ROOT / "tests/MedProvenance.Integration.Tests"))
from live_client import Client, synthetic  # noqa: E402
from live_stack import Stack  # noqa: E402
from run_a4 import edit, revision  # noqa: E402
from run_a5 import digest, poll, submit, verify_commit  # noqa: E402
from run_a6 import restore  # noqa: E402
from run_a8 import outcome  # noqa: E402


def nifti(shift, mask=False):
    array = np.arange(1024, dtype=np.int16).reshape(16, 16, 4)
    if mask:
        array = (array % 5 == 0).astype(np.uint8)
    affine = np.eye(4)
    affine[0, 3] = shift
    volume = nib.Nifti1Image(array, affine)
    volume.set_sform(affine, code=1)
    volume.set_qform(affine, code=1)
    return volume.to_bytes()


def binding(target):
    return dict(
        object_id=target["object_id"],
        file_sha256=target["sha256"],
        semantic_metadata_digest=digest(target["metadata_snapshot"]["semantic"]),
    )


def change_file(client, prefix, state, raw):
    blob = client.upload(prefix, raw)
    return {
        **state,
        "sha256": blob["sha256"],
        "size_bytes": blob["size_bytes"],
        "metadata_snapshot": {**state["metadata_snapshot"], "semantic": blob["semantic_metadata"]},
    }


def verify(stack, repeat):
    c = Client(stack)
    p, subject = c.new_dataset()
    folder = stack.temp / "images"
    if not folder.exists():
        folder = synthetic(stack)
    a = (folder / "image-000000.dcm").read_bytes()
    b = (folder / "image-000001.dcm").read_bytes()
    ds = pydicom.dcmread(io.BytesIO(a))
    ds.SliceThickness = str(3 + repeat)
    changed = io.BytesIO()
    ds.save_as(changed, enforce_file_format=True)
    before = {
        label: c.upload(p, a, subject, relative_path=f"{label}.dcm")["state"]
        for label in [
            "same",
            "removed",
            "moved",
            "replaced",
            "moved_modified",
            "metadata",
            "dicom_header",
        ]
    }
    volume = c.upload(p, nifti(0), subject, relative_path="volume.nii")["state"]
    annotation = c.upload(
        p,
        nifti(0, True),
        subject,
        role="annotation",
        relative_path="mask.nii",
        metadata_snapshot={"annotation_targets": [binding(volume)]},
    )["state"]
    before.update(volume=volume, mask=annotation)
    w = "/workspaces/" + c.send(p + "/workspaces", {}, status=201)["id"]
    c.send(w + "/changes:batch", revision(0, items=[edit(i) for i in before.values()]))
    c.send(w + "/staging", revision(1, stage_all=True))
    root = verify_commit(c, p, submit(c, w, "root"), list(before.values()))

    # 先单独更新或移除被引用的对象，确认提交失败并保留用户的暂存修订。
    updated = change_file(c, p, volume, nifti(1 + repeat))

    def invalid(state, code):
        lock = c.send(w)["lock_version"]
        c.send(
            w + "/changes",
            revision(lock, object_id=volume["object_id"], after_state=state),
            status=201,
        )
        index = c.send(w + "/staging", revision(lock + 1, stage_all=True))
        preview = c.send(w + "/staging/preview")
        require(
            not preview["valid"] and code in {e["code"] for e in preview["conflicts"]},
            "预览漏报失效引用",
        )
        failed = poll(c, submit(c, w, "negative"), "FAILED")
        require(failed["error_code"] == code, "未阻断错误标注")
        require(c.send(w + "/staging")["staging_digest"] == index["staging_digest"], "失败丢失暂存")
        return failed["error_code"]

    blocked = [
        invalid(updated, "ANNOTATION_TARGET_STALE"),
        invalid(None, "ANNOTATION_TARGET_MISSING"),
    ]
    after = dict(before)
    del after["removed"]
    after["added"] = c.upload(p, b, subject, relative_path="added.dcm")["state"]
    after["moved"] = {**before["moved"], "relative_path": "other/name.dcm"}
    after["replaced"] = change_file(c, p, before["replaced"], b)
    after["moved_modified"] = {
        **change_file(c, p, before["moved_modified"], b),
        "relative_path": "shifted.dcm",
    }
    after["metadata"] = {
        **before["metadata"],
        "metadata_snapshot": {
            **before["metadata"]["metadata_snapshot"],
            "review_round": repeat + 1,
        },
    }
    after["dicom_header"] = change_file(c, p, before["dicom_header"], changed.getvalue())
    after["volume"] = updated
    after["mask"] = change_file(c, p, annotation, nifti(1 + repeat, True))
    after["mask"]["metadata_snapshot"]["annotation_targets"] = [binding(updated)]
    labels = {
        "same": "UNCHANGED",
        "removed": "DELETED",
        "added": "ADDED",
        "moved": "MOVED",
        "replaced": "MODIFIED",
        "moved_modified": "MOVED_AND_MODIFIED",
        "metadata": "MODIFIED",
        "dicom_header": "MODIFIED",
        "volume": "MODIFIED",
        "mask": "MODIFIED",
    }
    lock = c.send(w)["lock_version"]
    changes = [edit(row) for name, row in after.items() if name != "same"]
    changes.append(dict(object_id=before["removed"]["object_id"], after_state=None))
    c.send(w + "/changes:batch", revision(lock, items=changes))
    c.send(w + "/staging", revision(lock + 1, stage_all=True))
    later = {**after["moved"], "relative_path": "pending.dcm"}
    c.send(w + "/changes", revision(lock + 2, **edit(later)), status=201)
    posted = revision(lock + 3, message="known")
    t = wall()
    job = c.send(w + "/commit", posted, status=202, key="once")
    child = verify_commit(c, p, job, list(after.values()))
    commit_ns = wall() - t
    require(
        c.send(w + "/commit", posted, status=202, key="once")["id"] == job["id"], "幂等键重放不符"
    )
    remaining = c.send(w + "/changes")["items"]
    require(len(remaining) == 1 and remaining[0]["after_state"] == later, "未保留暂存后的修改")
    base = p + "/commits/" + child["id"]
    t = wall()
    diff = c.send(base + "/diff?against=" + root["id"])
    diff_ns = wall() - t
    entries = {row["object_id"]: row for row in diff["items"]}
    require(len(entries) == len(labels), "差异集合大小异常")
    results = []
    for name, expected in labels.items():
        item = entries[(after.get(name) or before[name])["object_id"]]
        require(
            item["before_state"] == before.get(name) and item["after_state"] == after.get(name),
            "前后状态与冻结修订不一致",
        )
        results.append(dict(scenario=name, expected=expected, actual=item["change_type"]))
    require(all(row["actual"] == row["expected"] for row in results), "差异分类与已知输入不符")
    t = wall()
    source = c.send(
        p + "/commits/" + root["id"] + "/restore",
        restore(c.send(p + "/refs")["items"][0]),
        status=201,
    )
    back = verify_commit(
        c, p, submit(c, "/workspaces/" + source["id"], "restore"), list(before.values())
    )
    restore_ns = wall() - t
    require(
        back["merkle_root"] == root["merkle_root"]
        and back["manifest_digest"] != root["manifest_digest"]
        and back["parent_commit_id"] == child["id"]
        and back["restored_from_commit_id"] == root["id"],
        "恢复关系错误",
    )
    replay = c.send(
        p + "/commits/" + back["id"] + "/verify",
        dict(
            expected_manifest_digest=back["manifest_digest"],
            trust_basis="LOCAL_SNAPSHOT",
            verification_scope="FULL",
        ),
        status=202,
    )
    report = outcome(c, "/verification/" + replay["verification_id"])
    require(report["status"] == report["changeset_replay_status"] == "PASS", "完整核验未通过")
    commits = stack.db.execute(
        "SELECT count(*) FROM dataset_commits WHERE dataset_id=%s", (root["dataset_id"],)
    ).fetchone()[0]
    require(commits == 3, "出现重复提交")
    return dict(
        repeat=repeat,
        labels=results,
        blocked=blocked,
        commits=commits,
        retained_edits=1,
        restored_members=len(before),
        root_equal=True,
        manifest_distinct=True,
        replay=report["status"],
        commit_ns=commit_ns,
        diff_ns=diff_ns,
        restore_ns=restore_ns,
    )


def run(target, stack):
    output = target / "e2.jsonl"
    done = {v["repeat"] for v in existing(output)}
    stack.start_worker()
    code = identity()
    for r in range(PLAN["e2"]["repeats"]):
        if r in done:
            continue
        row = verify(stack, r)
        record(output, {"revision": code, **row})
        print("E2 通过", r + 1, len(row["labels"]), row["blocked"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--tools", type=Path)
    args = parser.parse_args()
    target = scratch(args.output)
    if args.tools:
        from native_services import NativeStack

        stack = NativeStack(target, args.tools)
    else:
        stack = Stack()
    with stack:
        stack.start()
        stack.start_temporal()
        run(target, stack)
