"""可独立安装的受限 JCS 与 Merkle v2 成员核对。"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import uuid
from dataclasses import asdict, dataclass
from typing import Any

from .dataset import IntegrityMismatchError
from .native import configured_engine

MAX_INT = 2**53 - 1


def require(condition: bool) -> None:
    if not condition:
        raise IntegrityMismatchError("固定快照、成员或证明不一致")


def hash_text(value: Any) -> str:
    require(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None)
    return value


def identifier(value: str) -> str:
    try:
        key = uuid.UUID(value)
    except (TypeError, ValueError, AttributeError) as e:
        raise IntegrityMismatchError("对象身份格式错误") from e
    require(key.int != 0 and str(key) == value)
    return value


def parse(data: bytes) -> Any:
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs))
        return obj

    def reject(_):
        raise IntegrityMismatchError("规范载荷不允许浮点数")

    try:
        return json.loads(
            data.decode("utf-8"),
            object_pairs_hook=unique,
            parse_float=reject,
            parse_constant=reject,
        )
    except (UnicodeError, json.JSONDecodeError) as e:
        raise IntegrityMismatchError("无法解析规范载荷") from e


def canonical(value: Any) -> bytes:
    def order(node):
        if isinstance(node, dict):
            return {
                key: order(node[key]) for key in sorted(node, key=lambda k: k.encode("utf-16-be"))
            }
        if isinstance(node, list):
            return [order(item) for item in node]
        if type(node) is int:
            require(abs(node) <= MAX_INT)
        else:
            require(node is None or isinstance(node, (str, bool)))
        return node

    return json.dumps(order(value), ensure_ascii=False, separators=(",", ":")).encode("utf8")


@dataclass(frozen=True)
class Member:
    object_id: str
    case_id: str
    role: str
    format: str
    relative_path: str
    size_bytes: int
    sha256: str
    metadata_digest: str
    semantic_metadata_digest: str | None

    def __post_init__(self):
        identifier(self.object_id)
        require(isinstance(self.case_id, str) and bool(self.case_id))
        require(self.role in ("image", "annotation", "metadata", "other"))
        require(self.format in ("DICOM", "NIfTI", "PNG", "JSON", "CSV", "OTHER"))
        require(type(self.size_bytes) is int and 0 <= self.size_bytes <= MAX_INT)
        hash_text(self.sha256)
        hash_text(self.metadata_digest)
        require((self.format in ("DICOM", "NIfTI")) == (self.semantic_metadata_digest is not None))
        if self.semantic_metadata_digest is not None:
            hash_text(self.semantic_metadata_digest)
        path = self.relative_path
        require(
            isinstance(path, str)
            and unicodedata.is_normalized("NFC", path)
            and not set(path).intersection("\\:\x00")
            and not set(path.split("/")).intersection({"", ".", ".."})
        )

    @classmethod
    def from_view(cls, value: dict) -> Member:
        require(value["content_status"] == "READY")
        member = cls(**{k: value[k] for k in cls.__dataclass_fields__})
        if value.get("leaf_hash") is not None:
            require(_leaf(asdict(member)).hex() == value["leaf_hash"])
        return member


def _leaf(value: dict, domain: bytes = b"\x00") -> bytes:
    return hashlib.sha256(domain + canonical(value)).digest()


def _node(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(b"\x01" + left + right).digest()


def _fold(start: bytes, index: int, count: int, steps: list[dict]) -> str:
    require(type(index) is int and type(count) is int and 0 <= index < count <= MAX_INT)
    require(isinstance(steps, list))
    for step in steps:
        require(count > 1 and set(step) == {"position", "hash"})
        left = index % 2 != 0
        require(step["position"] == ("LEFT" if left else "RIGHT"))
        sibling = bytes.fromhex(hash_text(step["hash"]))
        if (index ^ 1) >= count:
            require(sibling == start)
        start = _node(sibling, start) if left else _node(start, sibling)
        index //= 2
        count = (count + 1) // 2
    require(count == 1)
    return start.hex()


def verify_proof(member: Member, proof: dict, trusted_root: str) -> None:
    hash_text(trusted_root)
    require(proof["merkle_schema_version"] == "2.0" and proof["merkle_root"] == trusted_root)
    require(proof["case_id"] == member.case_id and proof["object_id"] == member.object_id)
    require(canonical(proof["entry"]) == canonical(asdict(member)))
    ref = proof["case_shard_ref"]
    require(set(ref) == {"case_id", "entry_count", "case_manifest_digest", "case_merkle_root"})
    require(
        ref["case_id"] == member.case_id
        and type(ref["entry_count"]) is int
        and ref["entry_count"] == proof["case_leaf_count"]
    )
    hash_text(ref["case_manifest_digest"])
    hash_text(ref["case_merkle_root"])
    native = configured_engine()
    if native:
        require(native.verify(canonical(proof), trusted_root))
        return
    leaf = _leaf(proof["entry"])
    require(leaf.hex() == proof["leaf_hash"])
    require(
        _fold(leaf, proof["leaf_index"], proof["case_leaf_count"], proof["case_siblings"])
        == ref["case_merkle_root"]
    )
    top = _leaf(ref, b"\x03")
    require(top.hex() == proof["shard_leaf_hash"])
    require(
        _fold(top, proof["shard_index"], proof["case_shard_count"], proof["dataset_siblings"])
        == trusted_root
    )


def verify_case(original: bytes, ref: dict, selected: list[Member]) -> None:
    """ref 必须先通过上层包含证明。检查原文、全部下层条目以及选中集合。"""
    require(hashlib.sha256(original).hexdigest() == ref["case_manifest_digest"])
    shard = parse(original)
    require(
        set(shard)
        == {
            "case_shard_schema_version",
            "merkle_schema_version",
            "canonicalization_scheme",
            "hash_algorithm",
            "case_id",
            "entry_count",
            "entries",
        }
    )
    require(
        shard["case_shard_schema_version"] == "1.0"
        and shard["merkle_schema_version"] == "2.0"
        and shard["canonicalization_scheme"] == "RFC8785-JCS"
        and shard["hash_algorithm"] == "SHA-256"
        and shard["case_id"] == ref["case_id"]
        and original == canonical(shard)
    )
    items = [Member(**raw) for raw in shard["entries"]]
    require(len(items) == shard["entry_count"] == ref["entry_count"] and len(items) > 0)
    require(all(entry.case_id == ref["case_id"] for entry in items))
    require(
        all(left.object_id < right.object_id for left, right in zip(items, items[1:], strict=False))
    )
    require(len({item.relative_path for item in items}) == len(items))
    require(set(selected).issubset(items))
    native = configured_engine()
    if native:
        root = native.case_root(map(canonical, shard["entries"]))
    else:
        level = [_leaf(entry) for entry in shard["entries"]]
        while len(level) > 1:
            level = [
                _node(level[i], level[min(i + 1, len(level) - 1)]) for i in range(0, len(level), 2)
            ]
        root = level[0].hex()
    require(root == ref["case_merkle_root"])
