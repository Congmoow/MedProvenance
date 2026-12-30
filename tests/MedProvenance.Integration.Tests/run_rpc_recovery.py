"""用一个隔离测试网络核对证据、节点响应、登记重试和已有发布的恢复。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_stack import Stack  # noqa: E402
from run_a4 import edit, prepare, revision  # noqa: E402
from run_a5 import submit, verify_commit  # noqa: E402
from run_a7 import wait_release  # noqa: E402
from run_a8 import outcome  # noqa: E402
from run_acceptance import Harness  # noqa: E402
from run_b5 import experiment, registration, save_inputs  # noqa: E402
from test_chain import Chain  # noqa: E402


def run(stack, harness):
    c, p, workspace, (image, _) = prepare(stack)
    c.send(workspace + "/changes", revision(0, **edit(image)), status=201)
    c.send(workspace + "/staging", revision(1, stage_all=True))
    commit = verify_commit(c, p, submit(c, workspace, "单对象故障对照"), [image])
    path = p + "/commits/" + commit["id"]
    wait_release(c, c.send(path + "/release", {}, status=202))
    exp = experiment(c, "节点响应与登记恢复")
    inputs = dict(**registration(commit, [image]), require_chain_anchor=True)
    save_inputs(c, exp, inputs)
    stack.stop_api()
    stack.appenv["Chain__RpcUrl"] = stack.worker_settings["Chain__RpcUrl"]
    stack.start_api()

    def verify(expected):
        job = c.send(
            path + "/verify",
            dict(expected_manifest_digest=commit["manifest_digest"], trust_basis="CHAIN_ANCHOR"),
            status=202,
        )
        row = outcome(c, "/verification/" + job["verification_id"])
        assert row["status"] == expected, row["status"]
        assert row["changeset_replay_status"] == "PASS"
        return row

    methods = (
        "qbft_getValidatorsByBlockNumber",
        "eth_chainId",
        "net_version",
        "eth_getCode",
        "eth_getBlockByNumber",
        "eth_getTransactionReceipt",
        "eth_getTransactionByHash",
        "eth_call",
        "eth_getLogs",
    )
    for method in methods:
        harness.empty_response_for = method
        harness.empty_seen.clear()
        print("检查节点空结果", method, flush=True)
        answer = c.send(exp + "/inputs", inputs, key="original", status=503)
        assert harness.empty_seen.is_set() and answer["code"] == "EVIDENCE_UNAVAILABLE"
        assert not c.send(exp)["inputs"]
        harness.empty_seen.clear()
        row = verify("INCOMPLETE")
        assert harness.empty_seen.is_set() and row["evidence_availability"] == "UNREACHABLE"
        (issue,) = row["evidence_issues"]
        assert issue["component"] == "CHAIN" and issue["reason"] == "UNREACHABLE"
        assert method in issue["message"]
    harness.empty_response_for = None
    # 对结构缺损的节点副本只保留固定操作名。有效但错误的区块身份另行判为不一致。
    for target, mutate in (
        ("eth_chainId", lambda r: r.update(id=99)),
        ("eth_getBlockByNumber", lambda r: r["result"].pop("hash")),
        ("eth_getTransactionReceipt", lambda r: r["result"].update(blockNumber="0x" + "f" * 32)),
        ("eth_getTransactionByHash", lambda r: r["result"].update(input=None)),
        ("net_version", lambda r: r.update(result=3)),
        ("qbft_getValidatorsByBlockNumber", lambda r: r.update(result=[None])),
        ("eth_getLogs", lambda r: r["result"][0].pop("data")),
        ("eth_call", lambda r: r.update(result="not-for-report")),
    ):

        def malformed(method, reply, selected=target, modify=mutate):
            if method != selected:
                return False
            modify(reply)
            return True

        print("检查残缺响应", target, flush=True)
        harness.edit_response = malformed
        try:
            row = verify("INCOMPLETE")
            (issue,) = row["evidence_issues"]
            assert issue["component"] == "CHAIN" and issue["reason"] == "UNREACHABLE"
            observed = next((method for method in methods if method in issue["message"]), "unknown")
            assert target == observed, (target, observed)
            assert "not-for-report" not in issue["message"]
        finally:
            harness.edit_response = None
    # 只在隔离测试代理丢弃应答，不改动已提交的交易或节点。
    for maximum in (1, 2):
        drops = []

        def drop(method, limit=maximum, calls=drops):
            if method != "eth_getTransactionByHash" or len(calls) >= limit:
                return False
            calls.append(method)
            return True

        harness.drop_response = drop
        try:
            row = verify("PASS" if maximum == 1 else "INCOMPLETE")
            assert len(drops) == maximum
            if maximum == 2:
                (issue,) = row["evidence_issues"]
                assert (
                    issue["component"] == "CHAIN" and "eth_getTransactionByHash" in issue["message"]
                )
        finally:
            harness.drop_response = None
    harness.receipt_conflict.set()
    try:
        mismatch = verify("CHAIN_MISMATCH")
        assert harness.observed_conflict.is_set()
        assert mismatch["evidence_issues"][0]["component"] == "CHAIN"
    finally:
        harness.receipt_conflict.clear()
    verify("PASS")
    saved = c.send(exp + "/inputs", inputs, key="original", status=201)
    assert c.send(exp + "/inputs", inputs, key="original", status=201) == saved
    assert c.send(exp)["inputs"] == [saved]
    assert harness.chain.event_count(commit["dataset_id"], commit["id"]) == 1
    print(
        "节点恢复 PASS 九种空结果、八种残缺响应、两种断线、区块冲突、单次冻结、唯一事件", flush=True
    )


if __name__ == "__main__":
    with Stack() as resources:
        resources.start()
        resources.start_temporal()
        chain = Chain(resources)
        chain.start()
        chain.start_signer()
        fault = Harness(resources, chain)
        fault.start()
        run(resources, fault)
