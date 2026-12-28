"""单节点 QBFT 真实发布，核对发布主体、幂等、故障恢复与链上事件。"""

import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_stack import Stack  # noqa: E402
from run_a4 import edit, prepare, revision  # noqa: E402
from run_a5 import submit, verify_commit  # noqa: E402
from test_chain import Chain  # noqa: E402


def wait_release(c, job, complete="CONFIRMED", timeout=75):
    end = time.monotonic() + timeout
    last = None
    while time.monotonic() < end:
        row = c.send("/release-requests/" + job["release_request_id"])
        status = (row["status"], row["anchor_status"], row["error_code"])
        if status != last:
            print("发布状态", status, flush=True)
            last = status
        if status[0] == complete:
            return row
        assert status[0] not in ("FAILED", "ABANDONED", "RECONCILE_FAILED"), status
        time.sleep(0.4)
    raise TimeoutError(last)


def verify(stack):
    c, p, w, (a, b) = prepare(stack)
    c.send(w + "/changes:batch", revision(0, items=[edit(a), edit(b)]))
    c.send(w + "/staging", revision(1, object_ids=[a["object_id"]]))
    stack.start_worker()
    root = verify_commit(c, p, submit(c, w, "first"), [a])
    path = p + "/commits/" + root["id"] + "/release"
    assert c.send(path, {}, status=503)["code"] == "DEPENDENCY_UNAVAILABLE"
    stack.stop_worker()
    chain = Chain(stack)
    chain.start()
    chain.start_signer()
    stack.worker_settings = chain.worker_settings
    stack.start_worker()
    body = {"release_note": "仅在链下可见"}
    job = c.send(path, body, key="release", status=202)
    assert (
        c.send(path, body, key="release", status=202)["release_request_id"]
        == job["release_request_id"]
    )
    assert c.send(path, {}, key="release", status=409)["code"] == "IDEMPOTENCY_KEY_REUSED"
    result = wait_release(c, job)
    assert result["anchor_status"] == "CONFIRMED"
    assert result["publisher_address"] == chain.trust["publishers"][0]["address"]
    assert result["published_by_user_id"] == c.send("/users/me")["id"]
    record = c.send(path)
    assert record["status"] == "RELEASED"
    tx = c.send("/chain/transactions/" + result["tx_hash"])
    assert tx["receipt_status"] == "CONFIRMED" and tx["block_number"] > 0
    assert chain.event_count(root["dataset_id"], root["id"]) == 1
    assert c.send(path, body, status=409)["code"] == "INVALID_STATE_TRANSITION"
    assert c.send(p + "/commits/" + root["id"]) == root
    main = c.send(p + "/refs")["items"][0]
    assert c.send(p + "/commits?ref_id=" + main["id"])["items"][0]["has_release"]
    assert stack.db.execute("SELECT status FROM outbox_events").fetchone() == ("DISPATCHED",)
    print("单节点发布、链上字段、机构身份、单事件和重复请求通过", flush=True)
    chain.stop_signer()
    c.send(w + "/staging", revision(c.send(w)["lock_version"], stage_all=True))
    v2 = verify_commit(c, p, submit(c, w, "second"), [a, b])
    path = p + "/commits/" + v2["id"] + "/release"
    job = c.send(path, {}, key="second", status=202)
    wait_release(c, job, "RETRYABLE")
    assert c.send(p + "/commits/" + v2["id"])["status"] == "COMMITTED"
    stack.stop_worker()
    chain.start_signer()
    stack.start_worker()
    result = wait_release(c, job)
    assert chain.event_count(v2["dataset_id"], v2["id"]) == 1
    db = sqlite3.connect(chain.signer_settings["Signer__Journal"])
    try:
        assert db.execute(
            "SELECT count(*),count(distinct nonce),count(sealed_raw_tx) FROM attempt"
        ).fetchone() == (2, 2, 2)
    finally:
        db.close()
    print("A7 PASS 签名器与 Worker 中断后恢复同一请求，两个版本独立 nonce")


if __name__ == "__main__":
    with Stack() as resources:
        resources.start()
        resources.start_temporal()
        verify(resources)
