"""不用容器即可检查脚本只启用所需服务，并保持生产面板的单位与查询。"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from monitor import COMPOSE, SERVICES, config  # noqa: E402


def test_dashboard_exposes_only_loopback_ports_and_internal_metrics():
    default = config("isolated-net", "pinned", 31001)
    mirrored = config("isolated-net", "mirror", 31001)
    assert set(default["services"]) == set(SERVICES)
    assert default["networks"]["mvm-qbft-net"] == {"external": True, "name": "isolated-net"}
    assert "ports" not in default["services"]["mvm-metrics"]
    for name, item in default["services"].items():
        assert all(port.startswith("127.0.0.1:") for port in item.get("ports", []))
        assert mirrored["services"][name]["image"].endswith("/" + item["image"])
    panels = json.loads(
        (COMPOSE / "monitoring/dashboards/operations.json").read_text(encoding="utf8")
    )["panels"]
    assert [p["id"] for p in panels] == list(range(1, 7))
    assert all(p["datasource"]["uid"] == "mvm-research" for p in panels)
    limits = panels[3]["fieldConfig"]["defaults"]
    assert limits["unit"] == "percentunit" and (limits["min"], limits["max"]) == (0, 1)
    assert panels[4]["type"] == panels[5]["type"] == "stat"
