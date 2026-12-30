"""复用独立协议参考实现与已冻结的期望值验证 C ABI。"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import uuid
from concurrent.futures import CancelledError, ThreadPoolExecutor
from pathlib import Path

import pytest

from medprovenance_sdk import NativeError, NativeHashEngine, configured_engine, sha256_file
from medprovenance_sdk.dataset import _local_path
from mvm_protocol import canonical, digest, merkle_root

FIXTURES = Path(__file__).resolve().parents[3] / "docs/fixtures"


def vectors(folder, name):
    return json.loads((FIXTURES / folder / name).read_bytes())["vectors"]


@pytest.fixture(scope="module")
def rust():
    library = os.environ.get("MVM_HASH_LIBRARY")
    if not library:
        pytest.skip("Stage 2 需设置 MVM_HASH_LIBRARY")
    return NativeHashEngine(library)


def test_native_missing_and_disabled_roles(tmp_path, monkeypatch):
    monkeypatch.setenv("MVM_HASH_LIBRARY", str(tmp_path / "missing.dll"))
    for mode in ("managed", "auto"):
        monkeypatch.setenv("MVM_HASH_ENGINE", mode)
        assert configured_engine() is None
    monkeypatch.setenv("MVM_HASH_ENGINE", "native")
    with pytest.raises(FileNotFoundError):
        configured_engine()
    with pytest.raises(ValueError):
        NativeHashEngine("relative.dll")


@pytest.fixture
def long_folder(tmp_path):
    root = "\\\\?\\" + str(tmp_path.resolve()) if os.name == "nt" else str(tmp_path)
    with tempfile.TemporaryDirectory(dir=root) as base:
        short = Path(base.removeprefix("\\\\?\\") if os.name == "nt" else base)
        yield short / "中文路径" / ("a" * 100) / ("b" * 100) / ("c" * 55)


def test_native_stream_handles_and_windows_long_paths(rust, long_folder, monkeypatch):
    folder = long_folder
    _local_path(folder).mkdir(parents=True)
    path = folder / "合成.dcm"
    assert len(str(path)) > 260
    raw = bytes(range(256)) * 1025
    _local_path(path).write_bytes(raw)
    monkeypatch.setenv("MVM_HASH_ENGINE", "managed")
    assert sha256_file(path) == hashlib.sha256(raw).hexdigest()
    monkeypatch.setenv("MVM_HASH_ENGINE", "native")
    expected = hashlib.sha256(raw).hexdigest()
    assert sha256_file(path) == rust.sha256(raw) == expected
    assert rust.sha256(b"") == hashlib.sha256(b"").hexdigest()
    with ThreadPoolExecutor(4) as pool:
        values = list(pool.map(rust.hash_file, [path] * 32))
    assert all(f.sha256 == expected and f.size == len(raw) and f.hash_ns > 0 for f in values)
    stop = threading.Event()
    stop.set()
    with pytest.raises(CancelledError):
        rust.hash_file(path, stop)
    with pytest.raises(OSError):
        rust.hash_file(path.with_suffix(".missing"))
    with rust.tree() as tree:
        with pytest.raises(ValueError):
            tree.push_leaf("id", bytes(5))
        tree.push_leaf("same", bytes(32))
        tree.push_leaf("same", bytes(32))
        with pytest.raises(NativeError) as error:
            tree.finish()
        assert error.value.status == 5
    tree.close()
    with pytest.raises(ValueError):
        tree.finish()


def test_raw_jcs_and_rejections(rust):
    obj = {"中文": "\n\tü", "😀": 1, "\ue000": 2}
    raw = json.dumps(obj).encode()
    for _ in range(128):
        assert rust.canonicalize(raw) == canonical(obj)
        assert rust.digest(raw) == digest(obj)
    for invalid in (b'{"a":1,"a":2}', b"false null", b"1.25", b"9007199254740992", b"\xff"):
        with pytest.raises(NativeError):
            rust.canonicalize(invalid)
    with pytest.raises(NativeError):
        rust.leaf(b"{}")


def test_flat_and_sharded_fixtures(rust):
    for item in vectors("archive-v1", "merkle-v1-test-vectors.json"):
        with rust.tree() as original, rust.tree() as cached:
            for entry in reversed(item["entries"]):
                raw = canonical(entry)
                leaf = original.push(raw)
                assert leaf == rust.leaf(raw) == hashlib.sha256(b"\x00" + raw).digest()
                cached.push_leaf(entry["object_id"], leaf)
            assert cached.finish()[0] == item["expected_root"] == original.finish()[0]
    for version in (3, 4):
        for item in vectors(f"archive-v{version}", f"manifest-v{version}-test-vectors.json"):
            manifest = item["manifest_object"]
            raw = json.dumps(manifest).encode()
            assert rust.canonicalize(raw) == canonical(manifest)
            assert rust.digest(raw) == item["expected_manifest_digest"]
            if version == 3:
                assert (
                    rust.case_root(map(canonical, manifest["files"]))
                    == item["expected_merkle_root"]
                )
            else:
                for ref in manifest["case_shards"]:
                    shard = item["case_shard_objects"][ref["case_id"]]
                    assert rust.digest(canonical(shard)) == ref["case_manifest_digest"]
                    assert (
                        rust.case_root(map(canonical, shard["entries"])) == ref["case_merkle_root"]
                    )
                assert (
                    rust.dataset_root(canonical(manifest["case_shards"]))
                    == item["expected_merkle_root"]
                )
    for item in vectors("archive-v4", "merkle-v2-test-vectors.json"):
        root = item["expected_merkle_root"]
        assert rust.dataset_root(canonical(item["case_shards"])) == root
        for proof in item["inclusion_proofs"]:
            assert rust.verify(canonical(proof), root)
            assert not rust.verify(canonical({**proof, "case_id": "other"}), root)
            assert not rust.verify(canonical({**proof, "leaf_index": -1}), root)
            assert not rust.verify(canonical(proof), "0" * 64)


def test_incremental_recipes(rust):
    def sample(i):
        return dict(
            object_id=str(uuid.UUID(int=max(1, 2 * (i + 1)))),
            case_id="CASE001",
            role="image",
            format="OTHER",
            relative_path=f"CASE001/{i:06d}.bin",
            size_bytes=1024,
            sha256=hashlib.sha256(f"file:{i}".encode()).hexdigest(),
            metadata_digest=digest({}),
            semantic_metadata_digest=None,
        )

    for recipe in vectors("l0-v1", "merkle-incremental-v1.json"):
        n = recipe["initial_count"]
        entries = {i: sample(i) for i in range(n)}
        assert rust.case_root(map(canonical, entries.values())) == recipe["before_root"]
        for i in recipe.get("delete_indices", []):
            del entries[i]
        for i in recipe.get("replace_indices", []):
            entries[i]["relative_path"] = f"changed/{i:06d}.bin"
        for i in range(n, n + recipe.get("append_count", 0)):
            entries[i] = sample(i)
        if recipe.get("insert_at_front"):
            entries[-1] = sample(-1)
        expected = recipe["after_root"]
        assert merkle_root(list(entries.values())) == expected
        assert rust.case_root(map(canonical, entries.values())) == expected
