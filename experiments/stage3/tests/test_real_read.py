"""用虚构目录确认补充样本的选择不会偏移或跨出本地来源。"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import real_read  # noqa: E402
from large_review import choose_case  # noqa: E402


def test_review_uses_first_complete_case_with_requested_tree_height(tmp_path):
    from common import Source

    def members(code, count):
        return [Source(tmp_path, "a" * 64, 1, code, "MR")] * count

    rows = members("a", 512) + members("b", 1025) + members("c", 513) + members("d", 900)
    assert len(choose_case(rows, True)) == 512
    assert len(choose_case(rows, False)) == 513
    with pytest.raises(ValueError):
        choose_case(members("a", 512), False)


def test_source_selection_uses_unique_images_and_accepts_numeric_cases(tmp_path, monkeypatch):
    monkeypatch.setattr(real_read, "ROOT", tmp_path)
    folder = tmp_path / "datasets" / "sample-subset"
    folder.mkdir(parents=True)
    (folder / "file").write_bytes(b"ok")
    path = folder / "SOURCE_MANIFEST.json"
    group = {"name": "mixed", "sources": {"sample": ["volume"]}, "objects": 2}
    first = dict(kind="volume", case_id=0, size_bytes=2, sha256="a" * 64, rel_path="file")
    second = dict(first, case_id=16, sha256="1" * 64)
    excluded = dict(first, kind="label", sha256="0" * 64)
    path.write_text(json.dumps(dict(files=[first, second, excluded, second])), encoding="utf8")
    samples = real_read.select(group, False)
    assert [s.case for s in samples] == ["sample-16", "sample-0"]
    with pytest.raises(ValueError, match="数量不足"):
        real_read.select(dict(group, objects=3), False)
    path.write_text(json.dumps(dict(files=[dict(first, rel_path="../input")])), encoding="utf8")
    with pytest.raises(ValueError, match="越界"):
        real_read.select(group, False)
