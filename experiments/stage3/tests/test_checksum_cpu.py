"""补测按完整样本组增加重复次数，不能替换原文件或估计单次线程计数。"""

import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from checksum_cpu import measure  # noqa: E402


def test_repeated_groups_keep_exact_call_and_byte_counts():
    inputs = [(v, hashlib.sha256(v).hexdigest()) for v in (b"ab", b"c")]
    measured = measure(inputs, 10)
    assert measured["loops"] == 4
    assert measured["calls"] == 8 and measured["processed_bytes"] == 12
    with pytest.raises(ValueError, match="来源不一致"):
        measure([(b"changed", inputs[0][1])], 10)
