"""Merkle v1 的 L0 算法参考；不改变冻结协议，不接入业务 Commit。

MerkleCache 是调用者独占的可变工作缓存，不能作为历史共享对象或跨线程使用。
缓存全层节点及规范条目，内存随 N 增长；SHA 调用减少不等于整体提交复杂度减少。
载入缓存前应校验其来源；本模块只处理已经校验的版本条目，不读取医学文件。
"""
from dataclasses import dataclass
import hashlib

from version_control import canonical, valid_hash

LEAF_KEYS = {"object_id", "case_id", "role", "format", "relative_path", "size_bytes",
             "sha256", "metadata_digest", "semantic_metadata_digest"}


def encoded_entry(entry):
    if not isinstance(entry, dict) or set(entry) != LEAF_KEYS:
        raise ValueError("INVALID_LEAF_FIELDS")
    if not isinstance(entry["object_id"], str) or not entry["object_id"]:
        raise ValueError("INVALID_OBJECT_ID")
    if type(entry["size_bytes"]) is not int or entry["size_bytes"] < 0:
        raise ValueError("INVALID_SIZE")
    for key in ("sha256", "metadata_digest"):
        valid_hash(entry[key])
    if entry["semantic_metadata_digest"] is not None:
        valid_hash(entry["semantic_metadata_digest"])
    return canonical(entry)


@dataclass
class HashStats:
    mode: str
    leaf_hash_calls: int = 0
    internal_hash_calls: int = 0
    empty_hash_calls: int = 0
    reused_internal_nodes: int = 0

    @property
    def sha256_calls(self):
        return self.leaf_hash_calls + self.internal_hash_calls + self.empty_hash_calls


class MerkleCache:
    def __init__(self, entries):
        records = self._encode_unique(entries)
        self.stats = HashStats("FULL_REBUILD")
        self._rebuild(records)

    @staticmethod
    def _encode_unique(entries):
        records = {}
        for entry in entries:
            raw = encoded_entry(entry)
            oid = entry["object_id"]
            if oid in records:
                raise ValueError("DUPLICATE_OBJECT_ID")
            records[oid] = raw
        return records

    def _hash_leaf(self, raw):
        self.stats.leaf_hash_calls += 1
        return hashlib.sha256(b"\x00" + raw).digest()

    def _hash_pair(self, left, right):
        self.stats.internal_hash_calls += 1
        return hashlib.sha256(b"\x01" + left + right).digest()

    def _rebuild(self, records):
        self._records = records
        self._ids = sorted(records, key=lambda s: s.encode("utf-8"))
        self._positions = {oid: i for i, oid in enumerate(self._ids)}
        self._levels = [[self._hash_leaf(records[oid]) for oid in self._ids]]
        if not self._ids:
            self.stats.empty_hash_calls += 1
            self.root = hashlib.sha256(b"\x02MVM-MERKLE-V1-EMPTY").hexdigest()
            return
        while len(self._levels[-1]) > 1:
            lower = self._levels[-1]
            self._levels.append([self._hash_pair(lower[i], lower[min(i + 1, len(lower) - 1)])
                                 for i in range(0, len(lower), 2)])
        self.root = self._levels[-1][0].hex()

    def update(self, upserts, deletes, *, expected_parent_root):
        """成员不变更新路径；排序末尾追加更新边界；其他成员变化全量重建。"""
        if expected_parent_root != self.root:
            raise ValueError("PARENT_ROOT_MISMATCH")
        updates = self._encode_unique(upserts)
        deletes = list(deletes)
        delete_set = set(deletes)
        if (len(delete_set) != len(deletes) or delete_set & updates.keys()
                or any(oid not in self._records for oid in deletes)):
            raise ValueError("INVALID_DELETIONS")
        # 所有输入校验均在工作缓存变更之前完成。
        # 只遍历本次变更；dict_keys 差集可能迭代整个父缓存。
        additions = sorted((oid for oid in updates if oid not in self._records),
                           key=lambda s: s.encode("utf-8"))
        middle_insert = bool(additions and self._ids
                             and additions[0].encode("utf-8") <= self._ids[-1].encode("utf-8"))
        if deletes or middle_insert:
            records = {oid: raw for oid, raw in self._records.items() if oid not in delete_set}
            records.update(updates)
            self.stats = HashStats("FULL_REBUILD")
            self._rebuild(records)
            return self.stats
        changed = {oid: raw for oid, raw in updates.items() if self._records.get(oid) != raw}
        if not changed:
            self.stats = HashStats("NOOP", reused_internal_nodes=sum(map(len, self._levels[1:])))
            return self.stats
        replacements = any(oid in self._records for oid in changed)
        mode = "MIXED" if additions and replacements else "APPEND" if additions else "REPLACE"
        self.stats = HashStats(mode)
        for oid in additions:
            self._positions[oid] = len(self._ids)
            self._ids.append(oid)
            self._levels[0].append(b"")
        dirty = set()
        for oid, raw in changed.items():
            pos = self._positions[oid]
            self._records[oid] = raw
            self._levels[0][pos] = self._hash_leaf(raw)
            dirty.add(pos)
        level = 0
        while len(self._levels[level]) > 1:
            lower = self._levels[level]
            if len(self._levels) == level + 1:
                self._levels.append([])
            upper = self._levels[level + 1]
            upper.extend([b""] * ((len(lower) + 1) // 2 - len(upper)))
            dirty = {i // 2 for i in dirty}
            for pos in sorted(dirty):
                left = 2 * pos
                upper[pos] = self._hash_pair(lower[left], lower[min(left + 1, len(lower) - 1)])
            level += 1
        self.root = self._levels[-1][0].hex()
        self.stats.reused_internal_nodes = sum(map(len, self._levels[1:])) - self.stats.internal_hash_calls
        return self.stats


@dataclass(frozen=True)
class EntryRef:
    object_id: str
    digest: str


class CanonicalEntryStore:
    """规范条目的内容寻址内存适配器；生产实现可换为受控磁盘缓存。

put 只用于新增/变更条目；未变成员直接复用已经验证的 EntryRef。
摘要键由实际字节产生，get 不接收客户端声称与某摘要相符的另一份内容。
"""
    def __init__(self):
        self._objects = {}
        self.serializations = 0

    def put(self, entry):
        raw = encoded_entry(entry)
        self.serializations += 1
        key = hashlib.sha256(raw).hexdigest()
        value = (entry["object_id"], raw)
        if key in self._objects and self._objects[key] != value:
            raise ValueError("ENTRY_DIGEST_COLLISION")
        self._objects[key] = value
        return EntryRef(entry["object_id"], key)

    def get(self, ref):
        value = self._objects.get(ref.digest)
        if value is None or value[0] != ref.object_id:
            raise ValueError("ENTRY_CACHE_MISS_OR_ID_MISMATCH")
        return value[1]


def manifest_parts(context, ordered_refs, store):
    """生成与完整 JCS 完全相同的字节流；失败的临时输出不得发布。

context 是除 files 外的冻结顶层字段。输入必须按 object_id UTF-8 严格有序。
拼接/整体摘要仍读取全部清单字节；此生成器不自行排序或验证医学业务规则。
"""
    if "files" in context:
        raise ValueError("CONTEXT_MUST_EXCLUDE_FILES")
    # 在产生输出前检查上下文类型，避免只校验已经迭代到的字段。
    canonical(context)
    keys = sorted([*context, "files"], key=lambda k: k.encode("utf-16-be"))
    yield b"{"
    for field_index, key in enumerate(keys):
        if field_index:
            yield b","
        yield canonical(key) + b":"
        if key != "files":
            yield canonical(context[key])
            continue
        yield b"["
        previous = None
        for entry_index, ref in enumerate(ordered_refs):
            current = ref.object_id.encode("utf-8")
            if previous is not None and current <= previous:
                raise ValueError("UNSORTED_OR_DUPLICATE_OBJECT_ID")
            raw = store.get(ref)
            if entry_index:
                yield b","
            yield raw
            previous = current
        yield b"]"
    yield b"}"
