"""登记时重放证据、锁定输入、冻结运行及产物，验证撤权立即生效。"""

import sys
import uuid
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_client import Client  # noqa: E402
from live_stack import Stack  # noqa: E402
from run_a4 import edit, revision  # noqa: E402
from run_a5 import digest, submit, verify_commit  # noqa: E402
from run_a8 import outcome  # noqa: E402
from run_b4 import cross_case  # noqa: E402


def experiment(c, title):
    item = c.send("/experiments", dict(name=title, purpose="演示分割可复现性"), status=201)
    return "/experiments/" + item["id"]


def registration(commit, states):
    return dict(
        dataset_id=commit["dataset_id"],
        dataset_commit_id=commit["id"],
        expected_manifest_digest=commit["manifest_digest"],
        object_ids=[s["object_id"] for s in states],
        preprocess_config_digest=digest({"spacing": "1.2"}),
        code_commit_id="e13c6b0",
    )


def complete(c, e, frozen, file_id):
    run_body = dict(
        experiment_input_id=frozen["id"],
        code_repository="https://example.org/research.git",
        code_commit_id=frozen["code_commit_id"],
        parameters=dict(seed=42, lr="0.003"),
        environment={"python": "3.12"},
        container_image_digest=digest("container"),
        status="PENDING",
        started_at=None,
        completed_at=None,
    )
    c.send(e + "/runs", {**run_body, "code_commit_id": "other"}, status=409)
    c.send(e + "/runs", {**run_body, "experiment_input_id": str(uuid.uuid4())}, status=404)
    run = c.send(e + "/runs", run_body, status=201)
    assert digest(run_body["parameters"]) == run["parameters_digest"]
    path = e + "/runs/" + run["id"]
    start = "2026-12-27T00:00:00Z"
    update = dict(
        status="RUNNING", started_at=start, completed_at=None, metrics_json={}, error_code=None
    )
    assert datetime.fromisoformat(
        c.send(path + "/result", update)["started_at"]
    ) == datetime.fromisoformat(start)
    c.send(path + "/result", {**update, "started_at": "2026-12-28T00:00:00Z"}, status=409)
    done = {
        **update,
        "status": "SUCCEEDED",
        "metrics_json": {"dice": 0.91},
        "completed_at": "2026-12-27T01:00:00Z",
    }
    c.send(path + "/result", {**done, "completed_at": "2026-12-26T00:00:00Z"}, status=422)
    final = c.send(path + "/result", done, key="final")
    assert (
        c.send(path + "/result", done, key="final") == final
        and final["metrics_json"] == done["metrics_json"]
    )
    c.send(path + "/result", update, status=409)
    body = dict(file_object_id=file_id, artifact_type="evaluation")
    c.send(path + "/artifacts", {**body, "file_object_id": str(uuid.uuid4())}, status=404)
    artifact = c.send(path + "/artifacts", body, status=201)
    assert c.send(path + "/artifacts", body, status=201) == artifact
    c.send(path + "/artifacts", {**body, "artifact_type": "another"}, status=409)
    assert c.send(e)["runs"] == [{**final, "artifacts": [artifact]}]
    return run["id"]


def save_inputs(c, e, body, key="original"):
    before = c.send(e)["inputs"]
    pending = c.send(e + "/inputs", body, status=202, key=key)
    assert c.send(e)["inputs"] == before
    c.send(e + "/inputs", {**body, "code_commit_id": "different"}, status=409, key=key)
    ready = outcome(c, "/evidence-jobs/" + pending["id"])
    assert ready["status"] == "COMPLETED"
    return ready["evidence_bundle_digest"]


def verify(stack):
    stack.start_worker()
    c, p, w, (a, b, d) = cross_case(stack)
    c.send(w + "/changes:batch", revision(0, items=[edit(s) for s in [a, b, d]]))
    c.send(w + "/staging", revision(1, stage_all=True))
    commit = verify_commit(c, p, submit(c, w, "baseline"), [a, b, d])
    path = p + "/commits/" + commit["id"]
    owner = Client(stack, "researcher-1")
    other = Client(stack, "reviewer-1")
    uid = owner.send("/users/me")["id"]
    e = experiment(owner, "稀疏输入")
    body = registration(commit, [b, a])
    other.send("/experiments", dict(name="操作", purpose=""), status=403)
    c.send(e, status=404)
    owner.send(e + "/inputs", body, status=404)
    c.send(p + "/members", dict(user_id=uid, role="EDITOR"))
    owner.send(e + "/inputs", {**body, "require_chain_anchor": True}, status=409)
    sha = save_inputs(owner, e, body)
    check = owner.send(
        path + "/verify",
        dict(expected_manifest_digest=commit["manifest_digest"], trust_basis="LOCAL_SNAPSHOT"),
        status=202,
    )
    prior = outcome(owner, "/verification/" + check["verification_id"])
    assert prior["status"] == "PASS"
    owner.send(e + "/inputs", {**body, "evidence_verification_id": prior["id"]}, status=422)
    owner.send(e + "/inputs", {**body, "expected_evidence_bundle_digest": "0" * 64}, status=409)
    frozen = owner.send(e + "/inputs", body, status=201, key="original")
    assert frozen["evidence_bundle_digest"] == sha and frozen["release_commitment_digest"] is None
    assert frozen["object_list"] == sorted(body["object_ids"]) and frozen["case_list"] == [
        a["case_id"]
    ]
    replay = owner.send("/verification/" + frozen["evidence_verification_id"])
    assert (
        replay["id"] != prior["id"]
        and replay["status"] == replay["changeset_replay_status"] == "PASS"
    )
    assert (
        replay["verification_scope"] == "EVIDENCE_REPLAY"
        and replay["evidence_bundle_digest_expected"] == sha
    )
    assert owner.send(e + "/inputs", body, status=201, key="original") == frozen
    assert owner.send(e + "/inputs", body, status=409)["code"] == "OBJECT_CONFLICT"
    assert (
        owner.send(e + "/inputs", {**body, "object_ids": []}, key="original", status=409)["code"]
        == "IDEMPOTENCY_KEY_REUSED"
    )
    assert len(owner.send(path + "/verifications")["items"]) == 2
    assert c.send(e)["inputs"] == [frozen]
    c.send(e + "/inputs", body, status=403)
    other.send(e, status=404)
    assert owner.send("/experiments")["items"][0]["id"] == frozen["experiment_id"]
    print("202 无占位、同键重试、拒用旧验证 ID 与单独重放通过", flush=True)

    artifact = c.upload(p, b'{"evaluation":1}')["file_object_id"]
    complete(owner, e, frozen, artifact)
    empty = experiment(owner, "显式空子集")
    record = owner.send(empty + "/inputs", registration(commit, []), status=201)
    assert record["case_list"] == record["object_list"] == []
    assert record["subset_manifest_digest"] != frozen["subset_manifest_digest"]
    assert record["evidence_verification_id"] != replay["id"]
    v = c.send(w)["lock_version"]
    c.send(w + "/changes", revision(v, object_id=a["object_id"], after_state=None), status=201)
    c.send(w + "/staging", revision(v + 1, stage_all=True))
    verify_commit(c, p, submit(c, w, "new"), [b, d])
    assert owner.send(e)["inputs"] == [frozen]
    stack.db.execute(
        "UPDATE file_objects SET content_status='QUARANTINED' WHERE sha256=%s", (b["sha256"],)
    )
    blocked = experiment(owner, "隔离检查")
    assert owner.send(blocked + "/inputs", body, status=409)["code"] == "FILE_QUARANTINED"
    c.send(p + "/members/" + uid, method="DELETE")
    owner.send(e, status=404)
    owner.send(e + "/inputs", body, status=404, key="original")
    assert all(i["id"] != frozen["experiment_id"] for i in owner.send("/experiments")["items"])
    print("B5 PASS 运行状态与时间校验、产物去重、空子集、Ref 前移、隔离与撤权")


if __name__ == "__main__":
    with Stack() as resources:
        resources.start()
        resources.start_temporal()
        verify(resources)
