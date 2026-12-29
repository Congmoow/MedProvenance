"""公开实验记录必须拒绝敏感标识、重复格点和不完整结果。"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from records import evidence_controls, safe, unique  # noqa: E402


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
