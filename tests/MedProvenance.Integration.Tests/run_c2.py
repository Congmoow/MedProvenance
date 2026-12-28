"""对照两个引擎的固定快照，核验未变分片零写入与独立链上根。"""

import hashlib
import json
import os
import sys
from copy import deepcopy
from pathlib import Path

from eth_utils import keccak

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_stack import ROOT, Stack  # noqa: E402
from run_a4 import edit, revision  # noqa: E402
from run_a5 import poll, submit, verify_commit  # noqa: E402
from run_a6 import restore  # noqa: E402
from run_a7 import wait_release  # noqa: E402
from run_a8 import download, outcome  # noqa: E402
from run_b4 import cross_case  # noqa: E402
from test_chain import Chain  # noqa: E402

sys.path.insert(0, str(ROOT / "packages/sdk-python/src"))
from version_control import canonical, merkle_root  # noqa: E402

from medprovenance_sdk import NativeHashEngine  # noqa: E402


def chain_root(chain, commit, tx_hash):
    """从本轮独立部署的地址读取真实回执，核对区块身份、主题与唯一事件。"""
    receipt = chain.rpc("eth_getTransactionReceipt", tx_hash)
    assert receipt["status"] == "0x1" and receipt["transactionHash"] == tx_hash
    block = chain.rpc("eth_getBlockByNumber", receipt["blockNumber"], False)
    assert block["hash"] == receipt["blockHash"]
    name = (
        b"VersionAnchored(bytes32,bytes32,bytes32,bytes32,bytes32,"
        b"uint64,address,uint16,uint16,bytes32)"
    )
    topics = ["0x" + keccak(name).hex()] + [
        "0x" + v.replace("-", "").zfill(64) for v in (commit["dataset_id"], commit["id"])
    ]
    events = [
        e for e in receipt["logs"] if e["topics"][:3] == topics and e["address"] == chain.address
    ]
    assert len(events) == chain.event_count(commit["dataset_id"], commit["id"]) == 1
    payload = events[0]["data"][2:]
    assert payload[:64] == commit["manifest_digest"]
    assert payload[64:128] == commit["merkle_root"]
    return payload[64:128]


def shards(c, prefix, commit):
    path = (
        prefix
        + "/commits/"
        + commit["id"]
        + "/shards?include_download_urls=true&expected_manifest_digest="
        + commit["manifest_digest"]
    )
    return {ref["case_id"]: ref for ref in c.send(path)["items"]}


def select_engine(stack, mode):
    stack.stop_worker()
    stack.worker_settings.update(
        MVM_HASH_ENGINE=mode, MVM_HASH_LIBRARY=os.environ["MVM_HASH_LIBRARY"]
    )
    stack.start_worker()


def verify(stack):
    chain = Chain(stack)
    chain.start()
    chain.start_signer()
    flags = stack.temp / "storage-probes"
    flags.mkdir()
    stack.worker_settings = {**chain.worker_settings, "MVM_TEST_FAULT_DIR": str(flags)}
    select_engine(stack, "managed")
    rust = NativeHashEngine(os.environ["MVM_HASH_LIBRARY"])
    c, p, w, (a, b, d) = cross_case(stack)
    c.send(w + "/changes:batch", revision(0, items=[edit(x) for x in (a, b, d)]))
    c.send(w + "/staging", revision(1, stage_all=True))
    root = verify_commit(c, p, submit(c, w, "base"), [a, b, d])
    first = shards(c, p, root)

    def stats(commit, reused, computed, engine):
        record = stack.db.execute(
            "SELECT after_json FROM audit_events WHERE action='REF_ADVANCED' AND resource_id=%s",
            (commit["id"],),
        ).fetchone()[0]
        assert record["engine"] == engine
        assert (record["reused_case_count"], record["computed_case_count"]) == (reused, computed)
        assert (record["reused_shard_bytes"] > 0) == (reused > 0)
        assert (record["written_shard_bytes"] > 0) == (computed > 0)

    def storage(sha):
        return stack.db.execute(
            "SELECT f.id,s.storage_version_id FROM storage_objects s "
            "JOIN file_objects f ON f.id=s.file_object_id WHERE f.sha256=%s",
            (sha,),
        ).fetchone()

    stats(root, 0, 2, "CSHARP_PIPELINES")
    unchanged = first[d["case_id"]]["case_manifest_digest"]
    old = storage(unchanged)
    for shard in first.values():
        (flags / (shard["case_manifest_digest"] + ".observe-writes")).touch()
    select_engine(stack, "native")
    changed = {**b, "relative_path": "edited/version.dcm"}
    v = c.send(w)["lock_version"]
    c.send(w + "/changes", revision(v, **edit(changed)), status=201)
    c.send(w + "/staging", revision(v + 1, stage_all=True))
    marker = flags / (unchanged + ".changed")
    marker.touch()
    bad = poll(c, submit(c, w, "damaged read"), "FAILED")
    assert bad["error_code"] == "MANIFEST_MISMATCH" and marker.with_suffix(".observed").is_file()
    marker.unlink()
    assert c.send(p + "/refs")["items"][0]["target_commit_id"] == root["id"]
    assert len(c.send(w + "/staging")["items"]) == 1
    child = verify_commit(c, p, submit(c, w, "retry"), [a, changed, d])
    stats(child, 1, 1, "RUST_C_ABI")
    assert storage(unchanged) == old and old[1]
    after = shards(c, p, child)
    assert after[d["case_id"]]["case_manifest_digest"] == unchanged
    assert (
        after[a["case_id"]]["case_manifest_digest"] != first[a["case_id"]]["case_manifest_digest"]
    )
    assert not list(flags.glob("*.written"))
    print("C2 PASS 两种引擎、分片损坏拒绝、保留暂存、修订一例及另一例零写入", flush=True)

    base = p + "/commits/" + child["id"]
    job = wait_release(c, c.send(base + "/release", {}, status=202))
    anchor = chain_root(chain, child, job["tx_hash"])
    response = c.send(
        base
        + "/proofs/merkle?object_id="
        + a["object_id"]
        + "&expected_manifest_digest="
        + child["manifest_digest"]
    )
    proof = {**response["proofs"][0], "merkle_schema_version": "2.0", "merkle_root": anchor}
    assert rust.verify(canonical(proof), anchor)
    raw = download(c, after[a["case_id"]]["download_url"])
    shard = json.loads(raw)
    assert hashlib.sha256(raw).hexdigest() == proof["case_shard_ref"]["case_manifest_digest"]
    assert merkle_root(shard["entries"]) == proof["case_shard_ref"]["case_merkle_root"]
    assert rust.case_root(map(canonical, shard["entries"])) == merkle_root(shard["entries"])
    for field in ("entry", "case_shard_ref", "case_siblings", "dataset_siblings"):
        altered = deepcopy(proof)
        if field == "entry":
            altered["entry"]["size_bytes"] += 1
        elif field == "case_shard_ref":
            altered[field]["case_manifest_digest"] = "0" * 64
        else:
            altered[field][0]["hash"] = "0" * 64
        assert not rust.verify(canonical(altered), anchor)
    view = c.send(
        base + "/views:resolve",
        dict(expected_manifest_digest=child["manifest_digest"], include_download_urls=True),
    )
    file = next(e for e in view["entries"] if e["object_id"] == a["object_id"])
    data = download(c, file["download_url"])
    assert rust.sha256(data) == proof["entry"]["sha256"]
    print(
        "C2 字节计量",
        dict(
            case_siblings=32 * len(proof["case_siblings"]),
            dataset_siblings=32 * len(proof["dataset_siblings"]),
            proof_jcs=len(canonical(proof)),
            shard=len(raw),
            file=len(data),
        ),
        flush=True,
    )
    restored = c.send(
        p + "/commits/" + root["id"] + "/restore",
        restore(c.send(p + "/refs")["items"][0]),
        status=201,
    )
    back = verify_commit(c, p, submit(c, "/workspaces/" + restored["id"], "restore"), [a, b, d])
    assert back["parent_commit_id"] == child["id"] and back["merkle_root"] == root["merkle_root"]
    stats(back, 2, 0, "RUST_C_ABI")
    assert not list(flags.glob("*.written"))
    verify_job = c.send(
        p + "/commits/" + back["id"] + "/verify",
        dict(expected_manifest_digest=back["manifest_digest"], trust_basis="LOCAL_SNAPSHOT"),
        status=202,
    )
    assert outcome(c, "/verification/" + verify_job["verification_id"])["status"] == "PASS"
    print("C2 PASS 链上独立根、双层证明及故障反例、整例复算、恢复来源全部复用与完整重放")


if __name__ == "__main__":
    with Stack() as resources:
        resources.start()
        resources.start_temporal()
        verify(resources)
