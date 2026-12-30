"""各轮应覆盖相同七种条件，宽度对照不能在同一行改变两个因素。"""

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from widths import WIDTH, cases  # noqa: E402


def test_widths_keep_other_factors_constant():
    baseline = WIDTH["baseline"]
    planned = list(cases(False))
    assert len(planned) == 35 and len(list(cases(True))) == 7
    assert set(Counter(name for name, _ in planned).values()) == {5}
    assert len(set((name, cfg["repeat"]) for name, cfg in planned)) == len(planned)
    for name, cfg in planned:
        assert cfg["N"] == 10000 and cfg["W"] == cfg["Jobs"] == cfg["Refs"] == 1
        assert cfg["N"] // 100 == WIDTH["change_count"] == WIDTH["unique_files"]
        assert len(str(cfg["FileBytes"])) == len(str(baseline["FileBytes"]))
        assert sum(cfg[key] != value for key, value in baseline.items()) == int(name != "base")
