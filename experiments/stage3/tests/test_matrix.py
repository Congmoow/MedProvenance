"""采数前核对规模、变化量、比较路径和边界预算。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from competition import series  # noqa: E402
from e1d import matrix, work  # noqa: E402
from versions import settings  # noqa: E402


def test_fixed_counts():
    trials = list(settings(False))
    assert len(trials) == len(set(trials)) == 136
    assert sum(1 for n, h, _, _, _ in trials if n == 100000 and h == 100) == 1
    assert len(list(matrix(False))) == 180
    for mode in ("replace", "insert", "append"):
        for change in (1, 2, 3, 10, 100):
            before, updates, removals, after = work(1000, mode, change, 42)
            assert len(after) == len({r["object_id"] for r in after}) == 1000
            assert len(updates) + len(removals) == change
            if mode == "append":
                assert all(v["object_id"] > before[-1]["object_id"] for v in updates)
            if mode == "insert":
                assert all(v["object_id"] < before[-1]["object_id"] for v in updates)


def test_concurrency_plan():
    cases = list(series(False))
    assert {v["W"] for v in cases if v["N"] == 10000} == {1, 2, 4, 8, 16}
    assert {v["W"] for v in cases if v["N"] == 100000} == {1, 4, 16}
    assert all(
        v["Jobs"] == (v["W"] if v["Sync"] else (100 if v["N"] == 10000 else 20)) for v in cases
    )
    assert len({tuple(x.items()) for x in cases}) == len(cases)
