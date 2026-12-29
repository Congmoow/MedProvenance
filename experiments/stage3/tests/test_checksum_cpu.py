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


def test_separate_readonly_source_is_pinned_to_the_original_selection(tmp_path, monkeypatch):
    import checksum_cpu
    import orjson
    from common import record, sample_info

    root = tmp_path / "source"
    sample_set = root / "trial-subset"
    sample_set.mkdir(parents=True)
    destination = tmp_path / "results"
    info = dict(
        kind="volume",
        case_id=1,
        size_bytes=2,
        rel_path="sample",
        sha256=hashlib.sha256(b"ok").hexdigest(),
    )
    item = sample_set / "sample"
    item.write_bytes(b"ok")
    index = sample_set / "SOURCE_MANIFEST.json"
    index.write_bytes(orjson.dumps(dict(files=[info])))
    group = dict(name="separate", objects=1, sources={"trial": ["volume"]})
    monkeypatch.setitem(checksum_cpu.STUDIES, "groups", [group])
    selected = checksum_cpu.select(group, False, root)
    record(destination / "real-read.jsonl", dict(group="separate", **sample_info(selected)))
    assert checksum_cpu.sample(destination, "separate", 1, root) == [(b"ok", info["sha256"])]
    assert not (destination / "sample").exists()
    index.write_bytes(orjson.dumps(dict(files=[dict(info, sha256="0" * 64)])))
    with pytest.raises(ValueError, match="输入集合"):
        checksum_cpu.sample(destination, "separate", 1, root)
    with pytest.raises(ValueError, match="独立的实验输出"):
        checksum_cpu.run(sample_set, root)
