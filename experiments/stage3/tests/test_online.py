"""在线历史补测的规模、工作区和固定选择边界。"""

import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from online import Edits, histories  # noqa: E402


def test_online_profiles_keep_a_single_deep_boundary():
    assert list(histories(True)) == [(1000, 0, [1, 2])]
    cases = list(histories(False))
    assert len(cases) == 15
    points = [(n, r, h) for n, r, depths in cases for h in depths]
    assert len(points) == len(set(points)) == 41
    counts = Counter((n, h) for n, _, h in points)
    assert counts.pop((100000, 100)) == 1
    assert (100000, 0, 100) in points
    assert len(counts) == 8 and set(counts.values()) == {5}


def test_selection_independent_of_registration_batches():
    data = list(range(100000))
    for step in (100, 111, 999, 1000):
        chosen = Edits()
        for offset in range(0, len(data), step):
            chosen.capture("a", offset, data[offset : offset + step])
        assert chosen.chosen == data[::100]
        with pytest.raises(ValueError, match="工作区"):
            chosen.capture("b", 0, data[:1])
