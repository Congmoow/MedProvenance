"""L0 算法一致性与边界；不代表数据库、Rust 或完整 Commit 性能验收。"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import random
import sys
import unittest
import uuid

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from version_control import canonical, merkle_root

import l0_acceleration as l0


def entry_at(index):
    """配套向量 recipe v1：偶数 UUID 为初始成员，奇数留作中间插入。"""
    return {"object_id": str(uuid.UUID(int=2 * (index + 1))),
            "case_id": "CASE001", "role": "image", "format": "OTHER",
            "relative_path": f"CASE001/{index:06d}.bin", "size_bytes": 1024,
            "sha256": hashlib.sha256(f"file:{index}".encode()).hexdigest(),
            "metadata_digest": hashlib.sha256(b"{}").hexdigest(),
            "semantic_metadata_digest": None}


def materialize_case(case):
    entries = [entry_at(i) for i in range(case["initial_count"])]
    updates = []
    for i in case.get("replace_indices", []):
        e = deepcopy(entries[i]); e["relative_path"] = f"changed/{i:06d}.bin"
        updates.append(e)
    for i in range(case["initial_count"], case["initial_count"] + case.get("append_count", 0)):
        updates.append(entry_at(i))
    if case.get("insert_at_front"):
        e = entry_at(-1); e["object_id"] = str(uuid.UUID(int=1))
        updates.append(e)
    deletes = [entries[i]["object_id"] for i in case.get("delete_indices", [])]
    after = {e["object_id"]: e for e in entries}
    for oid in deletes:
        del after[oid]
    after.update({e["object_id"]: e for e in updates})
    return entries, updates, deletes, list(after.values())


class L0Tests(unittest.TestCase):
    def test_three_replacements_include_last_leaf(self):
        for n in (999, 1000, 1001):
            with self.subTest(n=n):
                initial, updates, deletes, after = materialize_case({
                    "initial_count": n, "replace_indices": [0, n // 2, n - 1]})
                cache = l0.MerkleCache(initial)
                self.assertEqual(cache.root, merkle_root(initial))
                old_root = cache.root
                stats = cache.update(updates, deletes, expected_parent_root=old_root)
                self.assertEqual(cache.root, merkle_root(after))
                self.assertEqual(stats.mode, "REPLACE")
                self.assertEqual(stats.leaf_hash_calls, 3)
                self.assertLessEqual(stats.sha256_calls, 33)

    def test_append_across_odd_and_power_of_two_boundaries(self):
        for n in (0, 1, 2, 3, 7, 8, 9, 999, 1000, 1001, 1023, 1024):
            for amount in (1, 3, 17):
                with self.subTest(n=n, amount=amount):
                    initial, updates, deletes, after = materialize_case({
                        "initial_count": n, "append_count": amount})
                    cache = l0.MerkleCache(initial)
                    stats = cache.update(updates, deletes, expected_parent_root=cache.root)
                    self.assertEqual(cache.root, merkle_root(after))
                    self.assertEqual(stats.mode, "APPEND")
                    self.assertEqual(stats.leaf_hash_calls, amount)
                    self.assertLessEqual(stats.sha256_calls, 3 * amount + 2 * (n + amount).bit_length())

    def test_middle_insert_and_delete_fall_back(self):
        for case in ({"initial_count": 1000, "insert_at_front": True},
                     {"initial_count": 1001, "delete_indices": [1, 500]},
                     {"initial_count": 1, "delete_indices": [0]}):
            with self.subTest(case=case):
                initial, updates, deletes, after = materialize_case(case)
                cache = l0.MerkleCache(initial)
                stats = cache.update(updates, deletes, expected_parent_root=cache.root)
                self.assertEqual(cache.root, merkle_root(after))
                self.assertEqual(stats.mode, "FULL_REBUILD")
                self.assertEqual(stats.leaf_hash_calls, len(after))
                self.assertEqual(stats.reused_internal_nodes, 0)

    def test_mixed_append_and_replace(self):
        initial, updates, deletes, after = materialize_case({
            "initial_count": 9, "append_count": 4, "replace_indices": [0, 8]})
        cache = l0.MerkleCache(initial)
        stats = cache.update(updates, deletes, expected_parent_root=cache.root)
        self.assertEqual(cache.root, merkle_root(after))
        self.assertEqual(stats.mode, "MIXED")

    def test_randomized_sequence_against_independent_full_rebuild(self):
        rng = random.Random(20261109)
        current = {e["object_id"]: e for e in [entry_at(i) for i in range(13)]}
        cache = l0.MerkleCache(current.values())
        next_index = 13
        for _ in range(120):
            updates, deletes = [], []
            action = rng.choice(["replace", "append", "delete"])
            if action == "replace" and current:
                oid = rng.choice(sorted(current))
                e = deepcopy(current[oid]); e["size_bytes"] += 1; updates.append(e)
            elif action == "delete" and current:
                deletes.append(rng.choice(sorted(current)))
            else:
                updates.append(entry_at(next_index)); next_index += 1
            for oid in deletes:
                del current[oid]
            current.update({e["object_id"]: e for e in updates})
            cache.update(updates, deletes, expected_parent_root=cache.root)
            self.assertEqual(cache.root, merkle_root(list(current.values())))

    def test_duplicate_and_invalid_updates_do_not_change_cache(self):
        with self.assertRaises(ValueError):
            l0.MerkleCache([entry_at(0), entry_at(0)])
        cache = l0.MerkleCache([entry_at(0), entry_at(1)])
        root = cache.root
        bad = deepcopy(entry_at(0)); bad["size_bytes"] = 1.5
        for updates, deletes in (([entry_at(0), entry_at(0)], []),
                                 ([entry_at(0)], [entry_at(0)["object_id"]]),
                                 ([], [entry_at(99)["object_id"]]), ([bad], [])):
            with self.subTest(updates=updates, deletes=deletes):
                with self.assertRaises(ValueError):
                    cache.update(updates, deletes, expected_parent_root=root)
                self.assertEqual(cache.root, root)

    def test_wrong_parent_and_unchanged_entry(self):
        cache = l0.MerkleCache([entry_at(0)])
        with self.assertRaises(ValueError):
            cache.update([], [], expected_parent_root="0" * 64)
        stats = cache.update([entry_at(0)], [], expected_parent_root=cache.root)
        self.assertEqual(stats.sha256_calls, 0)
        self.assertEqual(stats.mode, "NOOP")

    def test_cached_entries_stream_exact_jcs_for_frozen_manifests(self):
        vectors = json.loads((HERE.parent / "fixtures/archive-v3/manifest-v3-test-vectors.json")
                             .read_text(encoding="utf-8"))["vectors"]
        for vector in vectors:
            manifest = vector["manifest_object"]
            store = l0.CanonicalEntryStore()
            refs = [store.put(e) for e in manifest["files"]]
            serializations = store.serializations
            context = {k: v for k, v in manifest.items() if k != "files"}
            for _ in range(2):
                raw = b"".join(l0.manifest_parts(context, iter(refs), store))
                self.assertEqual(raw, canonical(manifest))
                self.assertEqual(hashlib.sha256(raw).hexdigest(), vector["expected_manifest_digest"])
            self.assertEqual(store.serializations, serializations)

    def test_stream_unicode_and_reject_wrong_order_or_reference(self):
        store = l0.CanonicalEntryStore()
        entries = [entry_at(i) for i in range(2)]
        entries[0]["relative_path"] = '病例/影像"\\\n.bin'
        refs = [store.put(e) for e in entries]
        context = {"\U00010000": "甲", "\ue000": "乙", "version": 3}
        self.assertEqual(b"".join(l0.manifest_parts(context, refs, store)),
                         canonical({**context, "files": entries}))
        for invalid in (list(reversed(refs)), [refs[0], refs[0]],
                        [l0.EntryRef(refs[0].object_id, "0" * 64)]):
            with self.assertRaises(ValueError):
                b"".join(l0.manifest_parts(context, invalid, store))

    def test_frozen_incremental_vectors(self):
        data = json.loads((HERE.parent / "fixtures/l0-v1/merkle-incremental-v1.json")
                          .read_text(encoding="utf-8"))
        for case in data["vectors"]:
            with self.subTest(case=case["id"]):
                initial, updates, deletes, after = materialize_case(case)
                self.assertEqual(merkle_root(initial), case["before_root"])
                self.assertEqual(merkle_root(after), case["after_root"])
                cache = l0.MerkleCache(initial)
                stats = cache.update(updates, deletes, expected_parent_root=case["before_root"])
                self.assertEqual(cache.root, case["after_root"])
                self.assertEqual(stats.mode, case["expected_mode"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
