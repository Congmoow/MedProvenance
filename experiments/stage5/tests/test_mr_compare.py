"""合成摘要足以验证选集、连续位置和统计口径，不需要本机 MR 原文。"""

import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mr_compare import compare  # noqa: E402
from mr_qc import bind  # noqa: E402


def check_pair(rows, header, progress=False):
    source = {"objects": 2, "selection_digest": "a" * 64}
    with closing(sqlite3.connect(":memory:")) as db:
        bind(db, {"source": source})
        db.executemany("INSERT INTO checks VALUES(?,?,?,?,?,?,?)", rows)
        db.commit()
        return compare(db, bytes.fromhex(header), source, progress=progress)[1]


ROWS = [(0, "PASS", 1, 0, "b" * 64, 0, 0), (1, "QUARANTINED", 1, 2, "c" * 64, 1, 0)]
HEADER = "a" * 64 + "b" * 64 + "c" * 64


def test_matching_and_different_semantics():
    summary = check_pair(ROWS, HEADER)
    assert summary["semantic_mismatches"] == summary["remaining"] == 0
    assert summary["quarantined"] == summary["detected"] == 1
    assert check_pair(ROWS, HEADER[:-1] + "b")["semantic_mismatches"] == 1


def test_interruption_is_only_valid_for_progress():
    assert check_pair(ROWS[:1], HEADER, True)["remaining"] == 1
    with pytest.raises(ValueError, match="尚有成员"):
        check_pair(ROWS[:1], HEADER)


@pytest.mark.parametrize(
    "rows,header",
    [
        (ROWS, HEADER[2:]),
        (ROWS, "00" + HEADER[2:]),
        (ROWS[1:], HEADER),
        ([(0, "PASS", 1, 1, "b" * 64, 1, 0), ROWS[1]], HEADER),
    ],
)
def test_no_acceptance_of_different_selection_or_bad_counts(rows, header):
    with pytest.raises(ValueError):
        check_pair(rows, header)
