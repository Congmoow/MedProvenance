"""旧客户端与门户并行访问同一真实工作区，检查筛选、游标、修订和幂等语义。"""

import argparse
import json
import subprocess
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_client import Client, contract  # noqa: E402
from live_portal import WEB, browser_env, portal  # noqa: E402
from live_stack import Stack  # noqa: E402
from run_a4 import edit, revision  # noqa: E402
from run_b4 import cross_case  # noqa: E402

REVIEW = "application/vnd.medprovenance.workspace-review+json"
RECEIPT = "application/vnd.medprovenance.staging-receipt+json"


def fetch(client, workspace, tail, body=None, status=200, key=None):
    media = RECEIPT if body is not None else REVIEW
    headers = {"Authorization": "Bearer " + client.token, "Accept": media}
    if body is not None:
        headers["Idempotency-Key"] = key or str(uuid.uuid4())
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        client.api + workspace + tail, None if body is None else json.dumps(body).encode(), headers
    )
    try:
        response = urllib.request.urlopen(req, timeout=90)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        data = json.load(response)
        assert response.status == status, (tail.split("?")[0], response.status, data.get("code"))
        if status == 200:
            assert response.headers.get_content_type() == media
            assert "Accept" in response.headers.get("Vary", "")
            spec = contract()
            template = "/workspaces/{workspace_id}" + tail.split("?")[0]
            operation = spec["paths"][template][req.get_method().lower()]
            schema = operation["responses"]["200"]["content"][media]["schema"]
            Draft202012Validator(
                {"components": spec["components"], **schema}, format_checker=FormatChecker()
            ).validate(data)
        return data


def seed(stack, count=107):
    c, p, w, (a, b, other) = cross_case(stack)
    subject = next(x for x in c.send(p + "/subjects")["items"] if x["subject_code"] == a["case_id"])
    lookup = c.send(
        p + "/files/preflight", dict(files=[dict(sha256=a["sha256"], size_bytes=a["size_bytes"])])
    )
    file_id = lookup["existing_in_dataset"][0]["file_object_id"]
    rows = [
        dict(
            subject_id=subject["id"],
            role="image",
            object_type="IMAGE",
            file_object_id=file_id,
            expected_sha256=a["sha256"],
            relative_path=f"page/study-{i:03}.dcm",
            stable_key=f"page-{i}",
        )
        for i in range(count - 3)
    ]
    added = c.send(p + "/objects:batch-register", dict(items=rows), status=201)
    states = [a, b, other, *[x["state"] for x in added["items"]]]
    changes = [
        edit(
            s,
            actor_kind="HUMAN" if i % 2 == 0 else "QC_WORKER",
            source_layer="raw-imaging" if i % 3 == 0 else "curation",
        )
        for i, s in enumerate(states)
    ]
    c.send(w + "/changes:batch", revision(0, items=changes))
    return c, p, w, changes


def verify_qc_scope(stack, c, other_dataset):
    """在本轮隔离库中验证资源类型、数据集、原文和最新结果。"""
    p, subject = c.new_dataset()
    raw = (stack.temp / "images/image-000000.dcm").read_bytes()
    uploaded = c.upload(p, raw, subject, relative_path="check/frame.dcm")
    w = "/workspaces/" + c.send(p + "/workspaces", {}, status=201)["id"]
    c.send(w + "/changes", revision(0, **edit(uploaded["state"])), status=201)
    c.send(w + "/staging", revision(1, stage_all=True))
    actor = c.send("/users/me")["id"]
    dataset = p.split("/")[-1]
    digest = uploaded["sha256"]

    def append_event(kind="FILE_OBJECT", scope=dataset, sha=digest, outcome="PASS"):
        # 仅向联调器刚创建的临时库追加测试记录，不改动已写入的审计行。
        data = dict(dataset_id=scope, sha256=sha, outcome=outcome, findings=[])
        stack.db.execute(
            """INSERT INTO audit_events
               (id,actor_user_id,action,resource_type,resource_id,request_id,after_json,created_at)
               VALUES (%s,%s,'QC_COMPLETED',%s,%s,%s,%s::jsonb,clock_timestamp())""",
            (uuid.uuid4(), actor, kind, uploaded["file_object_id"], uuid.uuid4(), json.dumps(data)),
        )

    def check(count):
        triage = fetch(c, w, "/staging/preview")["preview"]["semantic_triage"]
        assert triage["auto_clean_count"] == count
        assert triage["review_required_count"] == 1 - count

    check(0)
    append_event(scope=other_dataset)
    check(0)
    append_event(kind="COMMIT")
    check(0)
    append_event(sha="0" * 64)
    check(0)
    append_event()
    check(1)
    append_event(outcome="QUARANTINED")
    check(0)
    append_event(sha="f" * 64)
    check(0)
    print("审阅质检已限定资源类型、数据集及文件摘要，按最新匹配结果汇总")


def verify(stack, output=None):
    c, p, w, changes = seed(stack)
    c.send(p, {"name": "影像审阅 · 合成检查集"}, method="PATCH")
    base = "/changes?expected_workspace_lock_version=1&limit=50"
    old = c.send(w + "/changes?limit=50")
    assert old.keys() == {"items", "has_more", "next_cursor"} and len(old["items"]) == 50
    assert "after_state" in old["items"][0] and "staged_change_revision" not in old["items"][0]
    page = fetch(c, w, base)
    assert len(page["items"]) == 50 and page["total_count"] == 107 and page["has_more"]
    assert all(row["staged_change_revision"] is None for row in page["items"])
    assert not any("after_state" in row or "metadata_snapshot" in row for row in page["items"])
    second = fetch(c, w, base + "&cursor=" + page["next_cursor"])
    third = fetch(c, w, base + "&cursor=" + second["next_cursor"])
    assert len(third["items"]) == 7 and not third["has_more"]
    assert {r["object_id"] for data in (page, second, third) for r in data["items"]} == {
        x["object_id"] for x in changes
    }
    assert (
        fetch(c, w, base + "&cursor=" + old["next_cursor"], status=422)["code"]
        == "VALIDATION_ERROR"
    )
    fetch(c, w, base + "&actor_kind=HUMAN&cursor=" + page["next_cursor"], status=422)
    fetch(c, w, base + "&actor_kind=unknown", status=422)
    fetch(c, w, base + "&source_layer=%20", status=422)
    fetch(Client(stack, "sysadmin-1"), w, base, status=404)
    selected = {"actor_kind": "QC_WORKER", "source_layer": "curation"}
    filtered = fetch(c, w, base + "&actor_kind=QC_WORKER&source_layer=curation")
    expected = {x["object_id"] for x in changes if all(x[k] == v for k, v in selected.items())}
    assert (
        filtered["total_count"] == len(expected) == len(filtered["items"])
        and 0 < len(expected) < 50
    )
    for invalid in ({}, dict(all_changes=True, actor_kind="HUMAN"), dict(source_layer="")):
        fetch(c, w, "/staging", revision(1, change_filter=invalid), 422)
    fetch(c, w, "/staging", revision(1, change_filter=selected, stage_all=True), 422)
    group = revision(1, change_filter=selected)
    receipt = fetch(c, w, "/staging", group, key="same")
    replay = c.send(w + "/staging", group, key="same")
    assert receipt["selected_object_count"] == len(expected)
    assert replay["staging_digest"] == receipt["staging_digest"]
    assert {item["object_id"] for item in replay["items"]} == expected
    fetch(c, w, "/staging", revision(1, change_filter=dict(all_changes=True)), 409, key="same")
    assert fetch(c, w, base, status=409)["code"] == "WORKSPACE_MOVED"
    fetch(c, w, "/changes?cursor=" + page["next_cursor"], status=422)
    row = filtered["items"][0]
    view = "/changes?object_id=" + row["object_id"]
    known = fetch(c, w, view)
    assert known["total_count"] == 1 and known["items"][0]["staged_change_revision"] == 1
    first = next(x for x in changes if x["object_id"] == row["object_id"])
    renamed = {**first["after_state"], "relative_path": "edited/later.dcm"}
    c.send(w + "/changes", revision(2, **edit(renamed, **selected)), status=201)
    item = fetch(c, w, view)["items"][0]
    assert item["change_revision"] > item["staged_change_revision"] == 1
    everything = fetch(c, w, "/staging", revision(3, change_filter={"all_changes": True}))
    assert everything["selected_object_count"] == len(changes)
    undo = fetch(c, w, "/staging:unstage-batch", revision(4, change_filter=selected))
    remaining = c.send(w + "/staging")["items"]
    assert undo["selected_object_count"] == len(remaining) == len(changes) - len(expected)
    assert expected.isdisjoint(r["object_id"] for r in remaining)
    plain = c.send(w + "/staging/preview")
    preview = fetch(c, w, "/staging/preview")
    assert preview["preview"] == plain
    samples = preview["samples"]
    buckets = plain["semantic_triage"]["anomaly_buckets"]
    assert {r["object_id"] for r in samples} == {
        key for bucket in buckets for key in bucket["sample_object_ids"]
    }
    assert len(samples) == 20
    staged = {r["object_id"]: r["staged_state"] for r in remaining}
    for sample in samples:
        assert sample == {
            field: staged[sample["object_id"]][field]
            for field in ("object_id", "case_id", "relative_path")
        }
    if output:
        output.mkdir(parents=True, exist_ok=True)
        url = portal(stack, "")
        payload = dict(
            url=url,
            dataset=p.split("/")[-1],
            workspace=w.split("/")[-1],
            selected=len(remaining),
            output=str(output.resolve()),
        )
        subprocess.run(
            ["node", "tests/staging.mjs"],
            cwd=WEB,
            env=browser_env(),
            input=json.dumps(payload).encode(),
            check=True,
            timeout=150,
        )
        assert len(c.send(w + "/staging")["items"]) == 107
    verify_qc_scope(stack, c, p.split("/")[-1])
    print("暂存审阅通过，107 条跨三页、组合筛选、冻结修订、旧响应和最小回执均符合契约")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="同时执行生产门户审阅回归并保存合成截图")
    args = parser.parse_args()
    with Stack() as resource:
        resource.start()
        verify(resource, args.output)
