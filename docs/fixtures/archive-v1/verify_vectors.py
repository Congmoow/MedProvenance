#!/usr/bin/env python3
"""校验 docs/fixtures 下的全部冻结测试向量。

仅使用标准库，可被 CI、Python 参考实现和 Rust 实现的交叉验证任务直接调用：

    python fixtures/verify_vectors.py

退出码 0 表示全部通过；任意一项不符返回 1 并打印差异。
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import sys

FIXTURES = pathlib.Path(__file__).resolve().parent


# --------------------------------------------------------------------------
# 工具函数
# --------------------------------------------------------------------------
def jcs(obj) -> bytes:
    """RFC 8785 JCS 的等价实现（仅覆盖本测试向量使用的 ASCII/整数/数组）。"""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def leaf_hash(entry: dict) -> bytes:
    return hashlib.sha256(b"\x00" + jcs(entry)).digest()


def node_hash(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(b"\x01" + left + right).digest()


def merkle_root(entries: list[dict]) -> bytes:
    hashes = [leaf_hash(e) for e in sorted(entries, key=lambda e: e["object_id"].encode("utf-8"))]
    if not hashes:
        return hashlib.sha256(b"\x02" + b"MVM-MERKLE-V1-EMPTY").digest()
    while len(hashes) > 1:
        if len(hashes) % 2:
            hashes = hashes + [hashes[-1]]
        hashes = [node_hash(hashes[i], hashes[i + 1]) for i in range(0, len(hashes), 2)]
    return hashes[0]


def uuid_to_bytes32(value: str) -> str:
    return "0x" + "00" * 16 + value.replace("-", "")


# --------------------------------------------------------------------------
# 最小 keccak256 实现，仅用于校验链上算法标识常量
# --------------------------------------------------------------------------
_RHO = [
    [0, 36, 3, 41, 18],
    [1, 44, 10, 45, 2],
    [62, 6, 43, 15, 61],
    [28, 55, 25, 21, 56],
    [27, 20, 39, 8, 14],
]
_RC = [
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
    0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
    0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
]
_MASK = (1 << 64) - 1


def _rol(value: int, shift: int) -> int:
    shift %= 64
    return ((value << shift) | (value >> (64 - shift))) & _MASK


def _keccak_f(lanes: list[list[int]]) -> list[list[int]]:
    for rnd in range(24):
        c = [lanes[x][0] ^ lanes[x][1] ^ lanes[x][2] ^ lanes[x][3] ^ lanes[x][4] for x in range(5)]
        d = [c[(x - 1) % 5] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
        for x in range(5):
            for y in range(5):
                lanes[x][y] ^= d[x]
        b = [[0] * 5 for _ in range(5)]
        for x in range(5):
            for y in range(5):
                b[y][(2 * x + 3 * y) % 5] = _rol(lanes[x][y], _RHO[x][y])
        for x in range(5):
            for y in range(5):
                lanes[x][y] = b[x][y] ^ ((~b[(x + 1) % 5][y]) & b[(x + 2) % 5][y])
        lanes[0][0] ^= _RC[rnd]
    return lanes


def keccak256(data: bytes) -> bytes:
    rate = 136
    padded = bytearray(data)
    padded.append(0x01)
    while len(padded) % rate != 0:
        padded.append(0x00)
    padded[-1] ^= 0x80
    lanes = [[0] * 5 for _ in range(5)]
    for offset in range(0, len(padded), rate):
        block = padded[offset:offset + rate]
        for i in range(rate // 8):
            lanes[i % 5][i // 5] ^= int.from_bytes(block[i * 8:(i + 1) * 8], "little")
        lanes = _keccak_f(lanes)
    out = b""
    for i in range(4):
        out += lanes[i % 5][i // 5].to_bytes(8, "little")
    return out


# --------------------------------------------------------------------------
# 校验流程
# --------------------------------------------------------------------------
class Checker:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.checks = 0

    def eq(self, label: str, actual, expected) -> None:
        self.checks += 1
        if actual != expected:
            self.failures.append(f"{label}: 期望 {expected}，实际 {actual}")

    def report(self, name: str) -> None:
        status = "PASS" if not self.failures else "FAIL"
        print(f"[{status}] {name}")


def load(name: str) -> dict:
    with (FIXTURES / name).open(encoding="utf-8") as fp:
        return json.load(fp)


def verify_merkle(c: Checker) -> None:
    data = load("merkle-v1-test-vectors.json")
    c.eq("merkle 域分离 leaf", data["leaf_domain_hex"], "00")
    c.eq("merkle 域分离 node", data["node_domain_hex"], "01")
    c.eq("merkle 域分离 empty", data["empty_domain_hex"], "02")
    for vector in data["vectors"]:
        entries = vector["entries"]
        c.eq(f"{vector['id']} root", merkle_root(entries).hex(), vector["expected_root"])
        if "expected_leaf_hashes" in vector:
            ordered = sorted(entries, key=lambda e: e["object_id"].encode("utf-8"))
            c.eq(f"{vector['id']} leaf_hashes", [leaf_hash(e).hex() for e in ordered],
                 vector["expected_leaf_hashes"])


def verify_manifest(c: Checker) -> dict:
    data = load("manifest-v1-test-vectors.json")
    by_id = {}
    for vector in data["vectors"]:
        manifest = vector["manifest_object"]
        for entry in manifest["files"]:
            snapshot = vector["metadata_snapshots"][entry["object_id"]]
            c.eq(f"{vector['id']} metadata_digest {entry['object_id']}",
                 sha256_hex(jcs(snapshot)), entry["metadata_digest"])
            c.eq(f"{vector['id']} semantic_digest {entry['object_id']}",
                 sha256_hex(jcs(snapshot["semantic"])), entry["semantic_metadata_digest"])
        c.eq(f"{vector['id']} manifest_digest",
             sha256_hex(jcs(manifest)), vector["expected_manifest_digest"])
        c.eq(f"{vector['id']} merkle_root",
             merkle_root(manifest["files"]).hex(), vector["expected_merkle_root"])
        if "expected_file_count" in vector:
            c.eq(f"{vector['id']} file_count", len(manifest["files"]), vector["expected_file_count"])
        by_id[vector["id"]] = vector
    return by_id


def verify_commitment(c: Checker, manifests: dict) -> None:
    data = load("commitment-v1-test-vectors.json")
    for vector in data["vectors"]:
        obj = vector["commitment_object"]
        c.eq(f"{vector['id']} commitment_digest",
             sha256_hex(jcs(obj)), vector["expected_commitment_digest"])
        chain = vector["chain_encoding"]
        c.eq(f"{vector['id']} datasetId", chain["datasetId"], uuid_to_bytes32(obj["dataset_id"]))
        c.eq(f"{vector['id']} datasetCommitId", chain["datasetCommitId"],
             uuid_to_bytes32(obj["dataset_commit_id"]))
        parent = obj["parent_commit_id"]
        c.eq(f"{vector['id']} parentCommitId",
             chain["parentCommitId"],
             "0x" + "00" * 32 if parent is None else uuid_to_bytes32(parent))
        c.eq(f"{vector['id']} manifestDigest", chain["manifestDigest"], "0x" + obj["manifest_digest"])
        c.eq(f"{vector['id']} merkleRoot", chain["merkleRoot"], "0x" + obj["merkle_root"])
        c.eq(f"{vector['id']} commitmentDigest", chain["commitmentDigest"],
             "0x" + vector["expected_commitment_digest"])
        c.eq(f"{vector['id']} fileCount", chain["fileCount"], obj["file_count"])
        c.eq(f"{vector['id']} hashAlgorithmId", chain["hashAlgorithmId"],
             "0x" + keccak256(obj["hash_algorithm"].encode()).hex())
        c.eq(f"{vector['id']} canonicalizationSchemeId", chain["canonicalizationSchemeId"],
             "0x" + keccak256(obj["canonicalization_scheme"].encode()).hex())
        major, minor = obj["manifest_schema_version"].split(".")
        c.eq(f"{vector['id']} manifestSchemaVersion", chain["manifestSchemaVersion"],
             int(major) * 256 + int(minor))
        c.eq(f"{vector['id']} commitmentPublisher", chain["commitmentPublisher"], obj["publisher"])
        c.eq(f"{vector['id']} publisher 小写格式", obj["publisher"], obj["publisher"].lower())
        c.eq(f"{vector['id']} publisher 长度", len(obj["publisher"]), 42)
        # 承诺必须引用 manifest 向量中的冻结摘要
        matched = [m for m in manifests.values()
                   if m["expected_manifest_digest"] == obj["manifest_digest"]]
        c.eq(f"{vector['id']} 关联 manifest 向量", len(matched), 1)
        if matched:
            c.eq(f"{vector['id']} 关联 merkle_root", obj["merkle_root"],
                 matched[0]["expected_merkle_root"])
            c.eq(f"{vector['id']} 关联 file_count", obj["file_count"],
                 len(matched[0]["manifest_object"]["files"]))


def verify_subset(c: Checker, manifests: dict) -> None:
    data = load("subset-manifest-v1-test-vectors.json")
    baseline = manifests["manifest-root-version"]
    manifest_entries = {e["object_id"]: e for e in baseline["manifest_object"]["files"]}
    for vector in data["vectors"]:
        obj = vector["subset_manifest_object"]
        c.eq(f"{vector['id']} subset_manifest_digest",
             sha256_hex(jcs(obj)), vector["expected_subset_manifest_digest"])
        c.eq(f"{vector['id']} 引用 dataset_manifest_digest",
             obj["dataset_manifest_digest"], baseline["expected_manifest_digest"])
        for entry in obj["entries"]:
            source = manifest_entries.get(entry["object_id"])
            if source is None:
                c.failures.append(f"{vector['id']}: {entry['object_id']} 不在该 Commit 中")
                c.checks += 1
            else:
                c.eq(f"{vector['id']} 条目逐字段复制 {entry['object_id']}", entry, source)
        ordered = [e["object_id"] for e in obj["entries"]]
        c.eq(f"{vector['id']} 条目按 object_id 排序", ordered, sorted(ordered))
        c.eq(f"{vector['id']} 子集摘要不等于整版本摘要",
             obj["dataset_manifest_digest"] == vector["expected_subset_manifest_digest"], False)


def main() -> int:
    total = 0
    failures: list[str] = []

    c = Checker()
    verify_merkle(c)
    c.report("merkle-v1-test-vectors.json")
    total += c.checks
    failures += c.failures

    c = Checker()
    manifests = verify_manifest(c)
    c.report("manifest-v1-test-vectors.json")
    total += c.checks
    failures += c.failures

    c = Checker()
    verify_commitment(c, manifests)
    c.report("commitment-v1-test-vectors.json")
    total += c.checks
    failures += c.failures

    c = Checker()
    verify_subset(c, manifests)
    c.report("subset-manifest-v1-test-vectors.json")
    total += c.checks
    failures += c.failures

    print(f"\n共校验 {total} 项断言，失败 {len(failures)} 项")
    for item in failures:
        print(" -", item)
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
