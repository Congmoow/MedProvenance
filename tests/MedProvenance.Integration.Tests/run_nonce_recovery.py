"""隔离零费链上验证预留后故障、放弃、受限序号处置及后继发布。"""

import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_client import Client  # noqa: E402
from live_stack import Stack  # noqa: E402
from run_a4 import digest, edit, prepare, revision  # noqa: E402
from run_a5 import submit, verify_commit  # noqa: E402
from run_a7 import wait_release  # noqa: E402
from test_chain import Chain  # noqa: E402


def expect_refused(chain, context, command):
    request = urllib.request.Request(
        chain.signer_url + "/internal/signer/reserve",
        json.dumps(command).encode(),
        {"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, context=context, timeout=20):
            raise AssertionError("对账完成前不能分配后继序号")
    except urllib.error.HTTPError as exc:
        assert exc.code == 409 and json.load(exc)["code"] == "SIGNING_REFUSED"


def verify_uncertain_attempts(stack, chain, follow, sequence):
    """只改本轮测试日志的离线副本，原日志与业务表保持原状。"""
    row = stack.db.execute(
        """SELECT a.id,a.commitment_digest,a.network_id,a.contract_address,a.publisher_address,
                  q.signer_key_id,q.trust_profile_digest,q.contract_profile_digest
           FROM chain_anchors a JOIN release_records r ON a.id=r.chain_anchor_id
           JOIN release_requests q ON q.id=r.release_request_id WHERE q.id=%s""",
        (follow["release_request_id"],),
    ).fetchone()
    names = (
        "anchor_id",
        "commitment_digest",
        "network_id",
        "contract_address",
        "publisher",
        "signer_key_id",
        "trust_profile_digest",
        "contract_profile_digest",
    )
    ctx = dict(zip(names, map(str, row), strict=True))
    command = dict(anchor_id=ctx["anchor_id"], attempt_number=1, context_digest=digest(ctx))
    journal = Path(chain.signer_settings["Signer__Journal"])
    assert stack.worker is None and chain.signer is None
    for name, mutation in (
        ("ambiguous", "UPDATE attempt SET state='SIGNING' WHERE nonce=1"),
        ("open", "UPDATE anchor_fence SET closed_at=NULL"),
        ("generation", "UPDATE anchor_fence SET generation=generation+1"),
    ):
        replica = chain.directory / f"{name}.sqlite"
        with closing(sqlite3.connect(journal)) as source, closing(sqlite3.connect(replica)) as db:
            source.backup(db)
            assert db.execute(mutation).rowcount == 1
            db.commit()
        chain.signer_settings["Signer__Journal"] = str(replica)
        try:
            context = chain.start_signer()
            expect_refused(chain, context, command)
            assert sequence() == (2, 1)
            with closing(sqlite3.connect(replica)) as db:
                assert db.execute("SELECT count(*) FROM nonce_recovery").fetchone() == (0,)
        finally:
            chain.stop_signer()
            chain.signer_settings["Signer__Journal"] = str(journal)
    print("签名未决、栅栏未关闭及代数冲突均被拒绝", flush=True)
    return command


def verify(stack):
    chain = Chain(stack)
    chain.start()
    assert chain.trust["chain_id"] == "133701"
    chain.start_signer()
    stack.worker_settings = chain.worker_settings
    stack.start_worker()
    c, p, w, (a, b) = prepare(stack)
    reviewer = Client(stack, "reviewer-1")
    c.send(p + "/members", dict(user_id=reviewer.send("/users/me")["id"], role="REVIEWER"))
    publisher = chain.trust["publishers"][0]["address"]

    def read(sql):
        path = Path(chain.signer_settings["Signer__Journal"]).resolve()
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            return db.execute(sql).fetchall()

    def sequence():
        (local,) = read("SELECT next_nonce FROM wallet")
        pending = int(chain.rpc("eth_getTransactionCount", publisher, "pending"), 16)
        return local[0], pending

    def version(item, states):
        n = c.send(w)["lock_version"]
        c.send(w + "/changes", revision(n, **edit(item)), status=201)
        c.send(w + "/staging", revision(n + 1, stage_all=True))
        return verify_commit(c, p, submit(c, w, "合成版本"), states)

    def release(commit):
        return c.send(p + "/commits/" + commit["id"] + "/release", {}, status=202)

    first = version(a, [a])
    canceled = version(b, [a, b])
    moved = {**a, "relative_path": "v3.dcm"}
    third = version(moved, [moved, b])
    other = {**b, "relative_path": "v4.dcm"}
    fourth = version(other, [moved, other])
    wait_release(c, release(first))
    assert sequence() == (1, 1)

    # 仅在本轮本机空库模拟预留成功后、PREPARED 登记前中断。
    assert stack.project.startswith("mvm-check-")
    assert stack.db.info.host == "127.0.0.1" and stack.db.info.port == stack.pg
    stack.db.execute(
        "ALTER TABLE mvm.chain_transactions ADD CONSTRAINT test_before_sign "
        "CHECK (receipt_status <> 'PREPARED') NOT VALID"
    )
    job = release(canceled)
    wait_release(c, job, "RETRYABLE")
    stack.stop_worker()
    stack.db.execute("ALTER TABLE mvm.chain_transactions DROP CONSTRAINT test_before_sign")
    assert sequence() == (2, 1)
    assert read("SELECT state,tx_hash FROM attempt WHERE nonce=1") == [("RESERVED", None)]
    route = "/release-requests/" + job["release_request_id"] + "/abandon"
    payload = dict(reason="本机隔离验收未签名预留", expected_status="RETRYABLE")
    with ThreadPoolExecutor(1) as pool:
        waiting = pool.submit(reviewer.send, route, payload, key="cancel")
        deadline = time.monotonic() + 10
        while (
            stack.db.execute(
                "SELECT error_code FROM release_requests WHERE id=%s", (job["release_request_id"],)
            ).fetchone()[0]
            != "ABANDON_PENDING"
        ):
            if waiting.done():
                waiting.result()
            assert time.monotonic() < deadline
            time.sleep(0.1)
        stack.start_worker()
        result = waiting.result()
    assert result["status"] == result["anchor_status"] == "ABANDONED"
    assert reviewer.send(route, payload, key="cancel") == result
    assert stack.db.execute(
        "SELECT abandon_evidence_json->'attempts'->0->>'resolution' "
        "FROM release_requests WHERE id=%s",
        (job["release_request_id"],),
    ).fetchone() == ("NEVER_SIGNED_FENCED",)
    follow = release(third)
    wait_release(c, follow, "RETRYABLE")
    stack.stop_worker()
    chain.stop_signer()
    assert sequence() == (2, 1)
    print("默认关闭时未处置，原预留仍不可执行", flush=True)

    chain.signer_settings["Signer__EnableTestNonceRecovery"] = "true"
    command = verify_uncertain_attempts(stack, chain, follow, sequence)
    context = chain.start_signer()
    # 精确停在广播已发出、日志未确认的时点，关闭开关后只允许核对原交易。
    expect_refused(chain, context, command)
    assert read("SELECT confirmed_block FROM nonce_recovery") == [(None,)]
    chain.stop_signer()
    chain.signer_settings.pop("Signer__EnableTestNonceRecovery")
    chain.start_signer()
    # 两个同钱包请求同时等待处置，重启前后均不能重复消耗低位序号。
    competing = release(fourth)
    stack.start_worker()
    wait_release(c, follow, timeout=45)
    wait_release(c, competing)
    assert sequence() == (4, 4)
    assert chain.event_count(fourth["dataset_id"], fourth["id"]) == 1
    assert read("SELECT nonce FROM attempt ORDER BY nonce") == [(0,), (1,), (2,), (3,)]
    assert [chain.event_count(v["dataset_id"], v["id"]) for v in (first, canceled, third)] == [
        1,
        0,
        1,
    ]
    assert read("SELECT state,tx_hash FROM attempt WHERE nonce=1") == [("FENCED_UNUSED", None)]
    (repair,) = read("SELECT tx_hash,confirmed_block,block_hash FROM nonce_recovery")
    tx = chain.rpc("eth_getTransactionByHash", repair[0])
    assert tx["from"] == tx["to"] == publisher
    assert int(tx["nonce"], 16) == 1 and int(tx["gas"], 16) == 21000
    assert tx["input"] == "0x" and int(tx["value"], 16) == int(tx["gasPrice"], 16) == 0
    receipt = chain.rpc("eth_getTransactionReceipt", repair[0])
    assert receipt["status"] == "0x1" and receipt["logs"] == []
    assert int(receipt["blockNumber"], 16) == repair[1] and receipt["blockHash"] == repair[2]
    assert stack.db.execute(
        "SELECT count(*) FROM chain_transactions WHERE tx_hash=%s", (repair[0],)
    ).fetchone() == (0,)
    assert reviewer.send(route, payload, key="cancel") == result
    assert (
        c.send(p + "/commits/" + canceled["id"] + "/release", {}, status=409)["code"]
        == "INVALID_STATE_TRANSITION"
    )
    print(
        "NONCE_RECOVERY PASS 发布事件 1/0/1，并发版本唯一确认，零额处置唯一，重启后同钱包继续发布"
    )


if __name__ == "__main__":
    with Stack() as resources:
        resources.start()
        resources.start_temporal()
        verify(resources)
