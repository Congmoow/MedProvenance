"""链上确认后数据库提交回滚，以及回执与区块身份不一致的恢复边界。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_stack import Stack  # noqa: E402
from run_a4 import edit, prepare, revision  # noqa: E402
from run_a5 import submit, verify_commit  # noqa: E402
from run_a7 import wait_release  # noqa: E402
from run_acceptance import Harness  # noqa: E402
from test_chain import Chain  # noqa: E402


def verify(stack):
    chain = Chain(stack)
    chain.start()
    chain.start_signer()
    harness = Harness(stack, chain)
    harness.start()
    c, p, w, (first, second) = prepare(stack)
    c.send(w + "/changes:batch", revision(0, items=[edit(first), edit(second)]))
    c.send(w + "/staging", revision(1, object_ids=[first["object_id"]]))
    v1 = verify_commit(c, p, submit(c, w, "recover"), [first])
    c.send(w + "/staging", revision(c.send(w)["lock_version"], stage_all=True))
    v2 = verify_commit(c, p, submit(c, w, "mismatch"), [first, second])

    # 该触发器只存在于本次一次性数据库。持锁时让本地确认事务回滚，链本身仍正常出块。
    stack.db.execute("""
        CREATE FUNCTION mvm.test_receipt_commit() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF NEW.status='CONFIRMED' AND NOT pg_try_advisory_xact_lock(709113,1) THEN
            RAISE EXCEPTION 'TEST_CONFIRMATION_ROLLBACK';
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER test_receipt_commit BEFORE UPDATE ON mvm.release_requests
          FOR EACH ROW EXECUTE FUNCTION mvm.test_receipt_commit();
        SELECT pg_advisory_lock(709113,1)
        """)
    path = p + "/commits/" + v1["id"] + "/release"
    job = c.send(path, {}, key="original", status=202)
    retry = wait_release(c, job, "RETRYABLE")
    assert retry["error_code"] == "DEPENDENCY_UNAVAILABLE"
    assert retry["anchor_status"] == "SUBMITTED" and retry["tx_hash"]
    assert chain.event_count(v1["dataset_id"], v1["id"]) == 1
    assert chain.rpc("eth_getTransactionReceipt", retry["tx_hash"])["status"] == "0x1"
    stack.stop_worker()
    assert stack.db.execute("SELECT pg_advisory_unlock(709113,1)").fetchone() == (True,)
    stack.start_worker()
    done = wait_release(c, job)
    assert done["tx_hash"] == retry["tx_hash"]
    assert c.send(path, {}, status=202, key="original")["status"] == "CONFIRMED"
    assert chain.event_count(v1["dataset_id"], v1["id"]) == 1
    assert stack.db.execute("SELECT count(*) FROM chain_transactions").fetchone() == (1,)
    print("B2 已确认交易在本地回滚后恢复同一哈希与单条事件", flush=True)

    harness.receipt_conflict.set()
    path = p + "/commits/" + v2["id"] + "/release"
    other = c.send(path, {}, key="conflict", status=202)
    blocked = wait_release(c, other, "RECONCILE_FAILED")
    assert harness.observed_conflict.is_set() and blocked["anchor_status"] == "RECONCILE_FAILED"
    assert c.send(path)["status"] == "RECONCILE_FAILED"
    harness.receipt_conflict.clear()
    stack.stop_worker()
    stack.start_worker()
    assert c.send(path, {}, key="conflict", status=202)["status"] == "RECONCILE_FAILED"
    assert c.send(path, {}, status=409)["code"] == "INVALID_STATE_TRANSITION"
    assert chain.event_count(v2["dataset_id"], v2["id"]) == 1
    assert stack.db.execute("SELECT count(*) FROM chain_transactions").fetchone() == (2,)
    assert stack.db.execute(
        "SELECT count(*) FROM audit_events WHERE action='RECONCILE_FAILED'"
    ).fetchone() == (1,)
    print("B2 PASS 回执异常停止重发，保留独立审计")


if __name__ == "__main__":
    with Stack() as resources:
        resources.start()
        resources.start_temporal()
        verify(resources)
