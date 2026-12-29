"""发布并跟踪两病例，撤回其中一个，核对分支、实验、审计和历史锚点。"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_client import Client  # noqa: E402
from live_stack import Stack  # noqa: E402
from run_a4 import edit, revision  # noqa: E402
from run_a5 import submit, verify_commit  # noqa: E402
from run_a6 import restore  # noqa: E402
from run_a7 import wait_release  # noqa: E402
from run_b4 import cross_case  # noqa: E402
from run_b5 import complete, experiment, registration, save_inputs  # noqa: E402
from test_chain import Chain  # noqa: E402


def gather(c, path, limit=1):
    query = path + f"?limit={limit}"
    result = c.send(query)
    page = result
    while page["has_more"]:
        page = c.send(query + "&cursor=" + page["next_cursor"])
        for kind in ("affected_commits", "affected_refs", "affected_experiments"):
            result[kind] += page[kind]
    result.update(next_cursor=None, has_more=False)
    return result


def verify(stack):
    chain = Chain(stack)
    chain.start()
    chain.start_signer()
    stack.worker_settings = chain.worker_settings
    stack.start_worker()
    c, p, w, (a, b, d) = cross_case(stack)
    rows = c.send(p + "/subjects")["items"]
    sa = next(s for s in rows if s["subject_code"] == a["case_id"])
    sd = next(s for s in rows if s["subject_code"] == d["case_id"])
    subject = p + "/subjects/" + sa["id"]
    base = subject + "/blast-radius"
    assert not c.send(base)["affected_commits"]
    c.send(w + "/changes:batch", revision(0, items=[edit(i) for i in [a, b, d]]))
    c.send(w + "/staging", revision(1, object_ids=[a["object_id"], d["object_id"]]))
    root = verify_commit(c, p, submit(c, w, "start"), [a, d])
    main = c.send(p + "/refs")["items"][0]
    work = c.send(
        p + "/branches",
        dict(
            name="WORK/model",
            purpose="研究",
            base_commit_id=root["id"],
            source_ref_id=main["id"],
            expected_source_head=root["id"],
            expected_source_lock_version=main["lock_version"],
        ),
        status=201,
    )
    c.send(w + "/staging", revision(c.send(w)["lock_version"], stage_all=True))
    current = verify_commit(c, p, submit(c, w, "study"), [a, b, d])
    path = p + "/commits/" + current["id"]
    wait_release(c, c.send(path + "/release", {}, status=202))
    release = c.send(path + "/release")
    exp = experiment(c, "使用撤回病例")
    body = {**registration(current, [a]), "require_chain_anchor": True}
    save_inputs(c, exp, body)
    frozen = c.send(exp + "/inputs", body, key="original", status=201)
    assert frozen["release_commitment_digest"] == release["commitment_digest"]
    assert (
        c.send("/verification/" + frozen["evidence_verification_id"])["trust_basis"]
        == "CHAIN_ANCHOR"
    )
    run = complete(c, exp, frozen, c.upload(p, b'{"metrics":"ok"}')["file_object_id"])
    unrelated = experiment(c, "未使用撤回病例")
    independent = c.send(unrelated + "/inputs", registration(current, [d]), status=201)
    original = gather(c, base)
    assert [(r["commit_id"], r["object_count"]) for r in original["affected_commits"]] == [
        (current["id"], 2),
        (root["id"], 1),
    ]
    assert (
        original["affected_commits"][0]["release_commitment_digest"] == release["commitment_digest"]
    )
    assert {r["ref_id"] for r in original["affected_refs"]} == {work["id"], main["id"]}
    assert all(r["head_contains_subject"] for r in original["affected_refs"])
    assert original["affected_experiments"] == [
        dict(
            experiment_id=frozen["experiment_id"],
            experiment_input_id=frozen["id"],
            dataset_commit_id=current["id"],
            subset_manifest_digest=frozen["subset_manifest_digest"],
            run_ids=[run],
            artifact_count=1,
        )
    ]
    other = c.send(p + "/subjects/" + sd["id"] + "/blast-radius")
    assert [row["experiment_input_id"] for row in other["affected_experiments"]] == [
        independent["id"]
    ]
    until = time.monotonic() + 40
    while time.monotonic() < until:
        if (
            stack.db.execute(
                "SELECT count(*) FROM derived_indexes "
                "WHERE status='READY' AND index_type='CASE_HISTORY'"
            ).fetchone()[0]
            == 2
        ):
            break
        time.sleep(0.25)
    else:
        raise TimeoutError("未生成病例历史索引")
    assert gather(c, base) == original
    print("B6 真实发布、链上重放、两版本、双 Ref、命中与排除实验、索引就绪前后一致", flush=True)

    viewer = Client(stack, "researcher-1")
    c.send(p + "/members", dict(user_id=viewer.send("/users/me")["id"], role="VIEWER"))
    viewer.send(base, status=403)
    target = subject + "/redaction-workspace"
    stale = dict(**restore(main), reason="ETHICS_WITHDRAWAL")
    viewer.send(target, stale, status=403)
    assert c.send(target, stale, status=409)["code"] == "REF_MOVED"
    ref = next(r for r in c.send(p + "/refs")["items"] if r["kind"] == "MAIN")
    data = dict(
        **restore(ref),
        reason="ETHICS_WITHDRAWAL",
        operator_notes="已获复核",
        mark_files_for_gc_review=True,
    )
    redacted = c.send(target, data, status=201, key="once")
    assert c.send(target, data, status=201, key="once") == redacted
    assert redacted["removed_object_count"] == redacted["affected_commit_count"] == 2
    assert redacted["affected_experiment_count"] == 1
    cleaning = "/workspaces/" + redacted["workspace"]["id"]
    changes = c.send(cleaning + "/changes")["items"]
    assert all(x["source_layer"] == "curation" and x["change_type"] == "DELETED" for x in changes)
    assert {x["object_id"] for x in changes} == {a["object_id"], b["object_id"]}
    assert c.send(cleaning + "/staging/preview")["result_entry_count"] == 1
    clean = verify_commit(c, p, submit(c, cleaning, "withdraw"), [d])
    assert clean["parent_commit_id"] == current["id"]
    remaining = gather(c, base)
    assert remaining["affected_commits"] == original["affected_commits"]
    assert remaining["affected_experiments"] == original["affected_experiments"]
    assert {r["kind"]: r["head_contains_subject"] for r in remaining["affected_refs"]} == {
        "MAIN": False,
        "WORK": True,
    }
    assert (
        c.send(path + "/release") == release
        and chain.event_count(current["dataset_id"], current["id"]) == 1
    )
    assert c.send(exp)["inputs"] == [frozen]
    assert len(c.send(path + "/objects")["items"]) == 3
    actions = [r["action"] for r in c.send(p + "/audit-events?limit=200")["items"]]
    assert (
        actions.count("SUBJECT_REDACTION_INITIATED")
        == actions.count("FILE_GC_REVIEW_REQUESTED")
        == 1
    )
    assert not stack.db.execute(
        "SELECT count(*) FROM file_objects WHERE content_status='PURGED'"
    ).fetchone()[0]
    print("B6 PASS 锁版本检查、新快照、跨病例共享文件、历史锚点与审计保留")


if __name__ == "__main__":
    with Stack() as resources:
        resources.start()
        resources.start_temporal()
        verify(resources)
