"""在线历史补测的规模、工作区和固定选择边界。"""

import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from online import DESIGN, PARAMS, Edits, histories, minimum_free_gib  # noqa: E402
from records import online, safe  # noqa: E402
from tables import online as summary  # noqa: E402
from tables import online_stages  # noqa: E402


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


def test_disk_budget_is_bound_to_the_whole_history_being_rebuilt():
    cases = list(histories(False))
    limits = [minimum_free_gib(n, depths) for n, _, depths in cases]
    assert limits == [12] * 10 + [40] + [20] * 4
    assert minimum_free_gib(100000, [100]) == PARAMS["budget"]["min_free_gib"]
    assert minimum_free_gib(100000, [100, 10]) == 40


def test_selection_independent_of_registration_batches():
    data = list(range(100000))
    for step in (100, 111, 999, 1000):
        chosen = Edits()
        for offset in range(0, len(data), step):
            chosen.capture("a", offset, data[offset : offset + step])
        assert chosen.chosen == data[::100]
        with pytest.raises(ValueError, match="工作区"):
            chosen.capture("b", 0, data[:1])


def test_online_rows_need_complete_ancestry_and_separate_replays():
    rows = []
    for depth in (1, 2):
        stages = {
            name: dict(
                elapsed_ns=100,
                api_cpu_ns=50,
                worker_cpu_ns=50,
                transport_retries=0,
                observations={},
            )
            for name in PARAMS["checkpoint_order"]
        }
        for name, op in (
            ("publication", "Worker.ReleaseCheck"),
            ("lazy_registration", "Worker.EvidenceReplay"),
            ("lazy_registration", "Api.EvidenceReplay"),
            ("ready_registration", "Api.EvidenceReplay"),
            ("anchored_replay", "Worker.EvidenceReplay"),
        ):
            stages[name]["observations"][op] = dict(elapsed_ns=20, calls=1)
        rows.append(
            dict(
                n=1000,
                depth=depth,
                repeat=0,
                design=DESIGN,
                unique_bytes=2000,
                unique_files=111,
                cases=111,
                change_count=10 * depth,
                events=1,
                commit_samples_ns=[10] * depth,
                history_ns=10 * depth,
                prefix_rebuilt=False,
                publish=dict(
                    duration_ns=20,
                    submitted_ns=10,
                    polls=[["PENDING", 2], ["RUNNING", 8], ["CONFIRMED", 20]],
                ),
                first=dict(accepted_ns=10, ready_ns=15, retry_ns=10, total_ns=25),
                archive=dict(
                    archive_nodes=depth + 1,
                    zip_objects=121,
                    zip_bytes=60,
                    descriptor_bytes=10,
                    payload_bytes=70,
                    zip_resolve_ns=5,
                    zip_download_ns=15,
                    zip_check_ns=2,
                ),
                stages=stages,
                replay_ns=5,
                api_peak_bytes=2**21,
                worker_peak_bytes=2**22,
            )
        )
    safe(rows)
    online(rows, pilot=True)
    assert len(list(online_stages(rows))) == 10
    first = next(summary(rows))
    assert first["pending_last_ms"] == 2e-6 and first["first_other_ms"] == 8e-6
    assert first["worker_peak_mib"] == 4
    with pytest.raises(ValueError, match="在线取证"):
        online(rows)
    rows[1]["archive"]["archive_nodes"] = 2
    with pytest.raises(ValueError, match="包覆盖"):
        online(rows, pilot=True)
    rows[1]["archive"]["archive_nodes"] = 3
    rows[0]["stages"]["ready_registration"]["observations"].clear()
    with pytest.raises(ValueError, match="阶段观测"):
        online(rows, pilot=True)


def test_figure_requires_complete_regular_and_budget_points():
    from figures import online_points

    rows = [
        dict(n=n, depth=h, repeats=1 if (n, h) == (100000, 100) else 5)
        for n in (100000, 10000)
        for h in (100, 10, 1)
    ]
    normal, boundary = online_points(rows)
    assert [(r["n"], r["depth"]) for r in normal] == [(10000, h) for h in (1, 10, 100)]
    assert [r["repeats"] for r in boundary] == [5, 5, 1]
    with pytest.raises(ValueError, match="缺少指定"):
        online_points(rows[1:])
    with pytest.raises(ValueError, match="重复"):
        online_points(rows + rows[:1])
    with pytest.raises(ValueError, match="边界观测"):
        online_points([dict(rows[0], repeats=5), *rows[1:]])
