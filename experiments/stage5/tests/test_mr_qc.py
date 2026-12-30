"""用合成字节验证断点、原文绑定和失败时的原子性。"""

import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mr_qc as qc  # noqa: E402


class LocalPool:
    def __init__(self, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def map(self, inspect, tasks, **kwargs):
        return map(inspect, tasks)


def test_partial_scan_resumes_only_untouched_items(monkeypatch, tmp_path):
    from mvm_imaging_worker import deep_qc

    seen = []

    def decoded(handle, kind, targets):
        assert kind == "DICOM" and not targets
        value = handle.read()
        seen.append(value)
        return dict(
            outcome="PASS" if value == b"a" else "QUARANTINED",
            frames=1,
            regions=int(value == b"b"),
            semantic="1" * 64,
            findings={b"a": [], b"b": ["PIXEL_TEXT"], b"c": ["DECLARED_BURNED_IN"]}[value],
        )

    monkeypatch.setattr(qc, "ProcessPoolExecutor", LocalPool)
    monkeypatch.setattr(deep_qc, "inspect_file", decoded)
    items = []
    for raw in (b"a", b"b", b"c"):
        path = tmp_path / raw.decode()
        path.write_bytes(raw)
        items.append(SimpleNamespace(path=path, size=1, sha=qc.sha(raw)))
    with closing(sqlite3.connect(":memory:")) as db:
        qc.bind(db, {"source": "approved"})
        assert qc.scan(db, items, 1, 1)["passed"] == 1
        items[2].path.write_bytes(b"x")
        with pytest.raises(ValueError, match="原文"):
            qc.scan(db, items, 1, 0)
        assert qc.totals(db)["inspected"] == 1
        items[2].path.write_bytes(b"c")
        qc.bind(db, {"source": "approved"})
        count = qc.scan(db, items, 1, 0)
        assert count["inspected"] == 3 and count["quarantined"] == 2 and count["detected"] == 1
        assert count["declared"] == 1 and count["regions"] == 1
        assert qc.scan(db, items, 1, 0) == count
        assert seen == [b"a", b"b", b"b", b"c"]
        with pytest.raises(ValueError, match="改变"):
            qc.bind(db, {"source": "different"})


def test_uses_the_frozen_real_read_plan(monkeypatch, tmp_path):
    import common
    import real_read

    row = next(
        item
        for item in common.existing(qc.ROOT / "docs/reviews/stage3/raw/real-read.jsonl")
        if item["group"] == "mr"
    )

    def chosen(group, pilot, datasets):
        assert group["name"] == "mr" and group["objects"] == qc.LIMIT
        assert not pilot and datasets == tmp_path
        return range(group["objects"])

    monkeypatch.setattr(real_read, "select", chosen)
    monkeypatch.setattr(common, "identity", lambda: "test")
    monkeypatch.setattr(common, "sample_info", lambda unused: {"bytes": row["bytes"]})
    monkeypatch.setattr(qc, "identity_for", lambda source: source)
    assert qc.load_source(tmp_path)[1] == {"bytes": row["bytes"]}
    monkeypatch.setattr(real_read, "DESIGN", "wrong")
    with pytest.raises(ValueError, match="选集"):
        qc.load_source(tmp_path)
