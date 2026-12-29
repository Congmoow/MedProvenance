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
