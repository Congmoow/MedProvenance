"""聚合时按实际请求数与计时区间加权。"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tables import fit, mid, save  # noqa: E402


def test_log_slope_and_complete_points():
    result = fit([(1000, 2), (10000, 20), (100000, 200)])
    assert result["slope"] == pytest.approx(1.0)
    assert result["r2"] == pytest.approx(1.0)
    assert result["residual_100000"] == pytest.approx(0.0)
    assert fit([(1000, 2), (10000, 2), (100000, 2)])["r2"] is None
    with pytest.raises(ValueError):
        fit([(1000, 2), (10000, 3), (10000, 4)])
    assert mid([1, 2, 8, 100]) == 2


def test_csv_columns_and_newlines(tmp_path):
    item = {"n": 1000, "slope": 0.3, "r2": None}
    save({"m": [item]}, tmp_path)
    assert (tmp_path / "m.csv").read_bytes() == b"n,slope,r2\n1000,0.3,\n"
    with pytest.raises(ValueError):
        save({"m": [item, {"slope": 0.3}]}, tmp_path)
