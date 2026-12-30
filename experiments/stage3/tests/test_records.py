"""公开实验记录必须拒绝敏感标识、重复格点和不完整结果。"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from records import check_attempts, evidence_controls, review, review_plan, safe, unique  # noqa: E402


def test_interruptions_keep_only_approved_scalars(tmp_path, monkeypatch):
    import records
    from common import record

    path = tmp_path / "compose-trial" / "failures.jsonl"
    record(
        path,
        dict(
            trial="e4b-history-10-1",
            revision="c" * 40,
            pilot=False,
            error="AssertionError",
            message="private",
            detail=dict(filename="secret.dcm"),
        ),
    )
    (row,) = records.interruptions(tmp_path)
    assert row["pilot"] is False and row["trial"] == "e4b-history-10-1"
    assert "private" not in str(row) and "secret" not in str(row)
    monkeypatch.setattr(records, "DEST", path.parent)
    with pytest.raises(ValueError, match="非白名单"):
        records.interruptions(path.parent)
    record(path, dict(row, error="private/exception"))
    with pytest.raises(ValueError, match="复核"):
        records.interruptions(tmp_path)


def test_fields_only_accept_planned_values():
    safe(dict(paths=["MIXED", "COLD", "APPEND", "FULL_REBUILD"]))
    safe(dict(algorithm="SHA-256", output_digest="c" * 64, samples=[1258, 33], group="mixed"))
    for value in (
        {"patient_id": "hidden"},
        {"filename": "source.dcm"},
        {"mode": "Authorization"},
        {"paths": ["file.dcm"]},
        {"utc": "unknown"},
        {"revision": "a" * 64},
        {"response_bytes": float("inf")},
        {"group": "local/datasets"},
        {"sample": "prostatex/key"},
        {"root": "bad"},
        {"result_code": "SENSITIVE"},
    ):
        with pytest.raises(ValueError):
            safe(value)


def test_no_replacement_with_duplicate_run():
    unique([3, 1, 2], range(1, 4), "完整")
    for labels in ([1, 2], [1, 2, 2], [1, 2, 3, 2], [1, 2, 4]):
        with pytest.raises(ValueError):
            unique(labels, range(1, 4), "缺失或重复")


def test_attempts_account_for_early_rejection_and_late_cas_separately():
    win = dict(cas_calls=1, stale_at_cas=0, elapsed_ns=100, copy_ns=5)
    lost = dict(win, stale_at_cas=1)
    before = dict(win, cas_calls=0, copy_ns=0)
    first = dict(
        number=0,
        lane=0,
        elapsed_ns=120,
        result_code="COMMITTED",
        attempts=[win],
        stale_during_preparation=0,
    )
    second = dict(
        first, number=1, attempts=[lost, before, win], elapsed_ns=400, stale_during_preparation=1
    )
    row = dict(
        config=dict(N=10000, W=2, Jobs=2, Refs=1, Sync=False),
        rows=[first, second],
        attempts=4,
        cas_calls=3,
        stale_at_cas=1,
        attempts_materialized=3,
        successes=2,
        committed_member_rows=40000,
    )
    check_attempts(row)
    for change in (
        dict(number=0),
        dict(stale_during_preparation=0),
        dict(attempts=[win, before, lost]),
        dict(lane=1),
        dict(result_code="IN_PROGRESS"),
        dict(result_code="EXHAUSTED"),
    ):
        with pytest.raises(ValueError):
            check_attempts(dict(row, rows=[first, {**second, **change}]))
    with pytest.raises(ValueError):
        check_attempts(dict(row, stale_at_cas=2))


def test_query_diagnostic_only_accepts_counts_and_named_comparisons():
    rows = [
        dict(
            condition=label,
            n=n,
            passed=n // 10,
            elapsed_ns=1,
            shared_hits=100,
            shared_reads=0,
            loops=n,
            audit_index=True,
        )
        for n, label in [(3000, "prior"), (3000, "current"), (100000, "current")]
    ]
    safe(rows)
    review_plan(rows)
    with pytest.raises(ValueError, match="诊断"):
        review_plan(rows[1:])
    with pytest.raises(ValueError, match="计数"):
        review_plan([dict(rows[0], passed=301), *rows[1:]])
    with pytest.raises(ValueError, match="未审核字段"):
        safe(dict(rows[1], sql="select 1"))


def test_large_review_is_local_and_bound_to_the_same_selection():
    sample = dict(
        objects=100000, unique_files=100000, cases=111, bytes=123000, selection_digest="2" * 64
    )
    real = [dict(group="mr", **sample)]
    row = dict(
        **sample,
        utc="2026-12-29T00:00:00.000+00:00",
        revision="a" * 40,
        plan_sha256="b" * 64,
        trust_basis="LOCAL_SNAPSHOT",
        release_requests=0,
        folded_requests=0,
        page_requests=[50, 50],
        full_stage_reads=0,
        checked_files=513,
        file_bytes=321,
        leakage="SUBJECT_SPLIT_LEAKAGE",
        lower_bytes=320,
        upper_bytes=224,
        changed_rejected=3,
        shard_bytes=256000,
        upload_ns=300,
        stage_ns=100,
        commit_ns=50,
        pending_at_import=100000,
        auto_clean=0,
        needs_review=100000,
    )
    safe(row)
    review([row], real)
    for invalid in (
        dict(selection_digest="3" * 64),
        dict(auto_clean=1),
        dict(release_requests=1),
        dict(checked_files=512),
        dict(full_stage_reads=1),
        dict(page_requests=[50, 50, 50]),
        dict(upper_bytes=0),
        dict(changed_rejected=2),
        dict(archive_bytes=1234),
    ):
        with pytest.raises(ValueError):
            review([{**row, **invalid}], real)
    for field in ("trust_basis", "leakage"):
        with pytest.raises(ValueError):
            safe({field: "PASS"})


def test_chain_timeout_is_not_missing_source_evidence():
    row = dict(
        missing_current="RETRYABLE",
        missing_ancestor="INCOMPLETE",
        blocked_input="EVIDENCE_UNAVAILABLE",
        restored_input_count=1,
        archive={"archive_nodes": 3},
        events=1,
        final="PASS",
        checks=[
            ["EVIDENCE_REPLAY", "denied", "INCOMPLETE", "ACCESS_DENIED"],
            ["EVIDENCE_REPLAY", "offline", "INCOMPLETE", "UNREACHABLE"],
            ["EVIDENCE_REPLAY", "changed", "EVIDENCE_MISMATCH", "NOT_CHECKED"],
            ["FULL", "short", "FILE_MISMATCH", "AVAILABLE"],
            ["FULL", "denied", "INCOMPLETE", "ACCESS_DENIED"],
            ["FULL", "rpc_timeout", "INCOMPLETE", "UNREACHABLE"],
        ],
    )
    safe(row)
    evidence_controls([row])
    row["checks"][-1][-1] = "MISSING"
    with pytest.raises(ValueError, match="故障对照"):
        evidence_controls([row])
