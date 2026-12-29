"""固定抽检次数、撤回对照和验证网络的失败路径。"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from e4b import PARAMS, cases, size_run, withdrawal_run  # noqa: E402
from qbft import ResearchChain  # noqa: E402


def test_proof_and_history_design():
    pilots = list(cases(True))
    matrix = list(cases(False))
    assert len(pilots) == 2 and len(matrix) == 13
    assert len({name for name, _, _ in matrix}) == len(matrix)
    assert [args for _, task, args in matrix if task is size_run] == [
        (n, 5) for n in (1000, 10000, 100000)
    ]
    assert [args[0] for _, task, args in matrix if task is withdrawal_run] == [10] * 5 + [100] * 5
    assert PARAMS["withdrawal"]["linked"] == 21
    assert PARAMS["withdrawal"]["negative"] == 2


def test_different_block_or_validator_set_cannot_converge():
    chain = object.__new__(ResearchChain)
    chain.workers = {i: None for i in range(4)}
    chain.besu = None
    chain.validators = {"a", "b", "c", "d"}

    def reply(index, method, *args):
        if method == "eth_blockNumber":
            return "0x7"
        if method == "eth_getBlockByNumber":
            return {"hash": "different" if index == 0 and split else "fixed"}
        assert method == "qbft_getValidatorsByBlockNumber"
        return list(chain.validators) if index or agree else ["e", "b", "c", "d"]

    chain.read = reply
    split, agree = False, True
    assert chain.converge(4, 7) == 7
    with pytest.raises(ValueError):
        chain.converge(3, 7)
    for scenario in [(False, False), (True, True)]:
        split, agree = scenario
        with pytest.raises(TimeoutError):
            chain.converge(4, 7, timeout=0.05)


def test_unexpected_incomplete_is_kept_outside_successful_trials(tmp_path):
    from types import SimpleNamespace

    from common import existing
    from e4 import VerificationFailure, attempt_log

    row = dict(
        status="INCOMPLETE",
        verification_scope="FULL",
        evidence_availability="UNREACHABLE",
        changeset_replay_status="PASS",
        evidence_issues=[
            dict(component="CHAIN", reason="UNREACHABLE", message="sensitive", commit_id="private")
        ],
    )
    args = SimpleNamespace(output=tmp_path, pilot=False)
    with pytest.raises(VerificationFailure), attempt_log(args, "e4-4"):
        raise VerificationFailure(row, "PASS", 42)
    (saved,) = existing(tmp_path / "failures.jsonl")
    assert saved["issues"] == [["CHAIN", "UNREACHABLE"]] and saved["observed"] == "INCOMPLETE"
    assert "sensitive" not in str(saved) and "private" not in str(saved)
    assert not (tmp_path / "e4.jsonl").exists()
