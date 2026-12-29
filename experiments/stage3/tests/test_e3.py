"""测量程序只接受指定算法、固定抽样和完整的文件结果。"""

import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import Source, rank, sample_info  # noqa: E402
from e3 import summarize  # noqa: E402
from hash_worker import run  # noqa: E402


def test_stats_reject_short_reads_and_corruption(tmp_path):
    path = tmp_path / "synthetic.dat"
    path.write_bytes(b"abc")
    item = Source(path, hashlib.sha256(b"abc").hexdigest(), 3, "example", "OTHER")
    job = dict(Algorithm="SHA-256", Workers=1, Paths=[str(path)])
    raw = run("PYTHON_HASHLIB", job)
    output = summarize(raw, [item], job["Algorithm"])
    assert output["output_digest"] == sample_info([item])["selection_digest"]
    assert rank([6, 4, 1, 5, 3], 95) == 6
    assert output["file_p50_ns"] == output["file_p95_ns"]
    for corrupted in (b"ab", b"acc"):
        path.write_bytes(corrupted)
        with pytest.raises(ValueError):
            summarize(run("PYTHON_HASHLIB", job), [item], job["Algorithm"])
    with pytest.raises(ValueError):
        run("PYTHON_HASHLIB", {**job, "Algorithm": "unknown"})
