"""聚合时按实际请求数与计时区间加权。"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from models import fit  # noqa: E402
from tables import classification, contention, mid, order_cost, save  # noqa: E402


def test_linear_slope_raw_units_and_complete_points():
    sizes = (1000, 10000, 100000)
    result = fit([(n, n, [n / 500 + v for v in range(5)]) for n in sizes])
    assert result["slope"] == pytest.approx(0.002)
    assert result["intercept"] == pytest.approx(2.0)
    assert result["observations"] == 15 and result["points"] == 3
    assert result["max_1000"] == 6 and result["min_1000"] == 2
    assert result["r2"] == pytest.approx(1.0)
    assert result["residual_100000"] == pytest.approx(0.0)
    assert fit([(n, n, [2] * 5) for n in sizes])["r2"] is None
    with pytest.raises(ValueError):
        fit([(n, n, [4] * 5) for n in (1000, 10000, 10000)])
    with pytest.raises(ValueError):
        fit([(n, n, [4] * 4) for n in sizes])
    assert mid([1, 2, 8, 100]) == 2


def test_confusion_counts_include_missing_predictions():
    rows = [
        dict(expected="MOVED", actual="MOVED"),
        dict(expected="MOVED", actual="MODIFIED"),
        dict(expected="MODIFIED", actual="MODIFIED"),
        dict(expected="DELETED", actual="ADDED"),
    ]
    results = {r["label"]: r for r in classification([dict(labels=rows)])}
    assert results["DELETED"]["precision"] is None
    assert results["ADDED"]["recall"] is None
    assert results["MODIFIED"]["false_positive"] == 1
    assert results["MOVED"]["false_negative"] == 1
    assert results["MOVED"]["precision"] == 1
    assert results["MOVED"]["recall"] == 0.5
    assert results["MOVED"]["f1"] == pytest.approx(2 / 3)


def test_weighted_batch_cost_uses_measured_occurrences():
    workload = [dict(paths=["APPEND", "COLD", "APPEND"], latency_ns=[1000000, 10000000, 4000000])]
    cost = {r["mode"]: r for r in order_cost(workload)}
    assert cost["ALL"]["batches"] == 3 and cost["ALL"]["mean_ms"] == 5
    assert cost["APPEND"]["fraction"] == pytest.approx(2 / 3)
    assert cost["APPEND"]["weighted_ms"] + cost["COLD"]["weighted_ms"] == pytest.approx(5)


def test_csv_columns_and_newlines(tmp_path):
    item = {"n": 1000, "slope": 0.3, "r2": None}
    save({"m": [item]}, tmp_path)
    assert (tmp_path / "m.csv").read_bytes() == b"n,slope,r2\n1000,0.3,\n"
    with pytest.raises(ValueError):
        save({"m": [item, {"slope": 0.3}]}, tmp_path)


def test_continuous_contention_counts_retries_and_terminal_requests():
    from collections import defaultdict

    cfg = dict(N=10000, W=2, Overlap=0, Refs=1, Sync=False)

    def job(latency, result, attempts):
        return dict(
            elapsed_ns=latency * 10**6,
            result_code=result,
            lane=0,
            stale_during_preparation=0,
            attempts=[defaultdict(int) for _ in range(attempts)],
        )

    run = dict.fromkeys(
        [
            "setup_ns",
            "wal_bytes",
            "db_growth_bytes",
            "client_cpu_ns",
            "pg_cpu_seconds",
            "pg_read_bytes",
            "pg_write_bytes",
            "pg_rss_sum_peak",
            "peak_bytes",
            "sampled_lock_ns",
            "lock_polls",
            "committed_member_rows",
            "attempts_materialized",
            "persisted_store_bytes",
            "attempted_store_bytes",
        ],
        0,
    )
    run.update(
        config=cfg,
        elapsed_ns=2 * 10**9,
        cas_calls=3,
        stale_at_cas=2,
        rows=[job(5, "COMMITTED", 1), job(20, "OBJECT_CONFLICT", 2)],
    )
    (result,) = contention([run])
    assert result["successful_p95_ms"] == 5 and result["unsuccessful_p95_ms"] == 20
    assert result["successes_per_s"] == 0.5 and result["retry_rate"] == pytest.approx(1 / 3)
    assert result["mean_retries"] == 0.5 and result["cas_failure"] == pytest.approx(2 / 3)
    assert result["active_refs_without_success"] == 0


def test_command_reaches_all_aggregates_before_rejecting_empty_input(tmp_path, monkeypatch):
    import runpy

    import records

    monkeypatch.setattr(records, "DEST", tmp_path / "raw")
    monkeypatch.setattr(records, "read", lambda _: {key: [] for key in records.NAMES})
    with pytest.raises(ValueError, match="版本|versions"):
        runpy.run_path(str(Path(__file__).resolve().parents[1] / "tables.py"), run_name="__main__")
    assert not list(tmp_path.rglob("*.csv"))
