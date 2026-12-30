"""固定快照稀疏视图、分片证明、划分与领域审阅。"""

import hashlib
import json
import sys
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_client import Client  # noqa: E402
from live_stack import ROOT, Stack  # noqa: E402
from run_a4 import edit, prepare, revision  # noqa: E402
from run_a5 import submit, verify_commit  # noqa: E402
from run_a8 import download  # noqa: E402

sys.path.insert(0, str(ROOT / "docs/reference"))
from manifest_v4 import verify_merkle_v2_inclusion_proof  # noqa: E402
from version_control import digest, entry  # noqa: E402


def cross_case(stack):
    c, p, w, (a, b) = prepare(stack)
    subject = c.send(p + "/subjects", {"deidentification_profile": "synthetic-test"}, status=201)
    data = (stack.temp / "images" / a["relative_path"]).read_bytes()
    d = c.upload(p, data, subject, relative_path="other/copy.dcm")["state"]
    return c, p, w, (a, b, d)


def verify(stack):
    stack.start_worker()
    c, p, w, (a, b, d) = cross_case(stack)
    for item, split in zip([a, b, d], ["train", "test", "test"], strict=True):
        item["metadata_snapshot"]["split_tag"] = split

    def stage():
        v = c.send(w)["lock_version"]
        changes = [
            edit(a, source_layer="raw-imaging"),
            edit(b, source_layer="curation", actor_kind="QC_WORKER"),
            edit(d, source_layer="curation", actor_kind="AI_AGENT"),
        ]
        c.send(w + "/changes:batch", revision(v, items=changes))
        c.send(w + "/staging", revision(v + 1, source_layers=["curation", "raw-imaging"]))
        return c.send(w + "/staging/preview")

    preview = stage()
    guard = preview["domain_guard_checks"]
    assert not preview["valid"] and guard["subject_split_leakage_cases"] == [a["case_id"]]
    assert guard["cross_case_duplicate_sha256"] == [a["sha256"]]
    triage = preview["semantic_triage"]
    assert triage["subject_count"] == 2 and triage["series_count"] > 0
    assert (
        triage["human_change_count"]
        == triage["ai_agent_change_count"]
        == triage["qc_worker_change_count"]
        == 1
    )
    assert sum(v["change_count"] for v in triage["by_layer"]) == 3
    error = c.send(w + "/commit", revision(2, message="leak"), status=409)
    assert error["code"] == "SUBJECT_SPLIT_LEAKAGE"
    assert set(error["details"]["reason"].split(",")) == {"PIXEL_SHA256_OVERLAP", "SUBJECT_OVERLAP"}
    for item in (b, d):
        item["metadata_snapshot"]["split_tag"] = "train"
    clean = stage()
    assert clean["valid"] and clean["domain_guard_checks"]["blocking_passed"]
    assert [b["severity"] for b in clean["semantic_triage"]["anomaly_buckets"]] == ["WARNING"]
    root = verify_commit(c, p, submit(c, w, "before"), [a, b, d])
    print("来源统计、重复文件提示、病例与文件跨组阻断通过", flush=True)

    path = p + "/commits/" + root["id"]
    sha = root["manifest_digest"]
    query = "?expected_manifest_digest=" + sha
    shards = path + "/shards" + query + "&include_download_urls=true&limit=1"
    first = c.send(shards)
    assert first["has_more"] and first["total_entry_count"] == 3
    clinical = path + "/views:resolve?limit=1"
    filters = dict(
        roles=["image"],
        formats=["DICOM"],
        case_ids=[a["case_id"]],
        split_tag="train",
        modalities=[a["metadata_snapshot"]["semantic"]["Modality"]],
    )
    body = dict(expected_manifest_digest=sha, filters=filters, include_download_urls=True)
    page = c.send(clinical, body, key="view")
    assert page["matched_object_count"] == 2 and page["has_more"]
    assert (
        c.send(clinical, body, key="view")["subset_manifest_digest"]
        == page["subset_manifest_digest"]
    )
    c.send(clinical, dict(**body, extra=2), status=422)
    c.send(clinical, {**body, "filters": {}}, key="view", status=409)
    assert (
        c.send(clinical, {**body, "expected_manifest_digest": "0" * 64}, status=409)["code"]
        == "MANIFEST_MISMATCH"
    )

    # 在两个分页之间推进分支并删除一个对象。
    v = c.send(w)["lock_version"]
    c.send(w + "/changes", revision(v, object_id=b["object_id"], after_state=None), status=201)
    c.send(w + "/staging", revision(v + 1, stage_all=True))
    verify_commit(c, p, submit(c, w, "after"), [a, d])
    second = c.send(shards + "&cursor=" + first["next_cursor"])
    assert not second["has_more"]
    refs = first["items"] + second["items"]
    assert {r["case_id"] for r in refs} == {a["case_id"], d["case_id"]}
    for ref in refs:
        raw = download(c, ref["download_url"])
        assert json.loads(raw)["case_id"] == ref["case_id"]
        assert hashlib.sha256(raw).hexdigest() == ref["case_manifest_digest"]
    end = c.send(clinical + "&cursor=" + page["next_cursor"], body)
    c.send(clinical + "&cursor=" + page["next_cursor"], {**body, "filters": {}}, status=422)
    entries = page["entries"] + end["entries"]
    assert [i["object_id"] for i in entries] == sorted([a["object_id"], b["object_id"]])
    assert (
        digest(
            dict(
                subset_manifest_schema_version="1.0",
                dataset_id=root["dataset_id"],
                dataset_commit_id=root["id"],
                dataset_manifest_digest=sha,
                canonicalization_scheme="RFC8785-JCS",
                entries=sorted([entry(a), entry(b)], key=lambda i: i["object_id"]),
            )
        )
        == end["subset_manifest_digest"]
    )
    for item in entries:
        assert hashlib.sha256(download(c, item["download_url"])).hexdigest() == item["sha256"]
    proof_path = path + "/proofs/merkle" + query
    pair = proof_path + "&case_id=" + a["case_id"] + "&limit=1"
    first = c.send(pair)
    second = c.send(pair + "&cursor=" + first["next_cursor"])
    for proof in first["proofs"] + second["proofs"]:
        proof["merkle_schema_version"] = "2.0"
        assert verify_merkle_v2_inclusion_proof(proof, root["merkle_root"])
        for level in ("case_siblings", "dataset_siblings"):
            bad = deepcopy(proof)
            bad[level][0]["hash"] = "0" * 64
            assert not verify_merkle_v2_inclusion_proof(bad, root["merkle_root"])
    assert len(c.send(proof_path + "&object_id=" + d["object_id"])["proofs"]) == 1
    Client(stack, "reviewer-1").send(shards, status=404)
    c.send(proof_path, status=422)
    print("Ref 前移后跨页稳定、原始分片、显式子集摘要和双层证明通过", flush=True)

    def check(one, two, status):
        return c.send(
            p + "/splits:validate",
            dict(
                commit_id=root["id"],
                expected_manifest_digest=sha,
                splits=[
                    dict(name=n, object_ids=[i["object_id"]])
                    for n, i in (("train", one), ("test", two))
                ],
            ),
            status=status,
        )

    assert check(a, b, 409)["details"]["reason"] == "SUBJECT_OVERLAP"
    assert check(a, d, 409)["details"]["reason"] == "PIXEL_SHA256_OVERLAP"
    assert check(b, d, 200)["passed"]
    stack.db.execute(
        "UPDATE file_objects SET content_status='QUARANTINED' WHERE sha256=%s", (a["sha256"],)
    )
    assert c.send(clinical, body)["excluded_quarantined_count"] == 1
    explicit = c.send(path + "/views:resolve", {**body, "filters": {"exclude_quarantined": False}})
    assert len([r for r in explicit["entries"] if r["download_url"] is None]) == 2
    print("B4 PASS 划分校验与隔离过滤")


def local_duplicate(stack):
    """只在临时库中让同一 CT 指向两个测试病例，验证防泄露门禁，不执行训练。"""
    folder = ROOT / "datasets/lidc-idri-subset"
    manifest = json.loads((folder / "SOURCE_MANIFEST.json").read_text("utf-8-sig"))
    item = next(v for v in manifest["files"] if v.get("modality") == "CT")
    data = (folder / item["rel_path"]).read_bytes()
    assert hashlib.sha256(data).hexdigest() == item["sha256"]
    c = Client(stack)
    p, left = c.new_dataset(True)
    right = c.send(p + "/subjects", {"deidentification_profile": "tcia-idc-ps315-v1"}, status=201)
    states = [
        c.upload(p, data, subject, relative_path=name + "/scan.dcm")["state"]
        for subject, name in ((left, "left"), (right, "right"))
    ]
    assert states[0]["case_id"] != states[1]["case_id"]
    w = "/workspaces/" + c.send(p + "/workspaces", {}, status=201)["id"]
    c.send(w + "/changes:batch", revision(0, items=[edit(v) for v in states]))
    c.send(w + "/staging", revision(1, stage_all=True))
    detail = verify_commit(c, p, submit(c, w, "local duplicate test"), states)
    result = c.send(
        p + "/splits:validate",
        dict(
            commit_id=detail["id"],
            expected_manifest_digest=detail["manifest_digest"],
            splits=[dict(name=str(i), object_ids=[v["object_id"]]) for i, v in enumerate(states)],
        ),
        status=409,
    )
    assert result["details"]["reason"] == "PIXEL_SHA256_OVERLAP"
    print("B4 本地 LIDC-IDRI 同文件双登记被正确阻断")


if __name__ == "__main__":
    with Stack() as resources:
        resources.start()
        resources.start_temporal()
        verify(resources)
        if "--lidc" in sys.argv:
            local_duplicate(resources)
