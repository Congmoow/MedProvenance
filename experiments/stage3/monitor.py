"""在独立 Compose 项目中回放真实操作，经 Grafana 数据源逐个执行六条面板查询。"""

from __future__ import annotations

import argparse
import base64
import json
import math
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlencode

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, identity, record, require, scratch  # noqa: E402
from e4 import confirmed, release, verify  # noqa: E402
from live_portal import WEB, browser_env  # noqa: E402
from native_pg import free_port  # noqa: E402
from qbft import ResearchChain, docker  # noqa: E402
from run_a4 import edit, prepare, revision  # noqa: E402
from run_a5 import submit, verify_commit  # noqa: E402
from services import isolated  # noqa: E402

COMPOSE = ROOT / "infra/docker"
SERVICES = ("mvm-metrics", "prometheus", "grafana")


def config(network, mode, port):
    original = yaml.safe_load((COMPOSE / "docker-compose.research.yml").read_text("utf8"))
    services = {name: original["services"][name] for name in SERVICES}
    for name in SERVICES:
        item = services[name]
        if mode == "mirror":
            item["image"] = (
                "mirror.gcr.io/" + ("library/" if name == "mvm-metrics" else "") + item["image"]
            )
        item.pop("profiles")
        item["restart"] = "no"
    services["grafana"]["ports"] = [f"127.0.0.1:{port}:3000"]
    services["grafana"]["environment"].update(
        GF_ANALYTICS_REPORTING_ENABLED="false",
        GF_ANALYTICS_CHECK_FOR_UPDATES="false",
        GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES="false",
        GF_PLUGINS_PREINSTALL_DISABLED="true",
    )
    return dict(
        services=services,
        networks={
            "mvm-dev-net": {"internal": True},
            "mvm-qbft-net": {"external": True, "name": network},
        },
        volumes={key: None for key in ("prometheus_data", "grafana_data")},
    )


class Monitoring:
    def __init__(self, port, password):
        self.url = "http://127.0.0.1:" + str(port)
        self.password = password

    def get(self, route):
        header = base64.b64encode(("mvm_observer:" + self.password).encode()).decode()
        request = urllib.request.Request(
            self.url + route, headers={"Authorization": "Basic " + header}
        )
        with urllib.request.urlopen(request, timeout=12) as reply:
            require(reply.url.startswith(self.url + "/"), "监控请求意外重定向")
            return json.load(reply)

    def dashboard(self):
        return self.get("/api/dashboards/uid/mvm-operations")["dashboard"]

    def query(self, expr):
        params = urlencode(dict(query=expr))
        response = self.get("/api/datasources/proxy/uid/mvm-research/api/v1/query?" + params)
        require(response["status"] == "success", "面板查询失败")
        return [x for x in response["data"]["result"] if math.isfinite(float(x["value"][1]))]

    def ready(self):
        deadline = time.monotonic() + 100
        while time.monotonic() < deadline:
            try:
                if (
                    len(self.dashboard()["panels"]) == 6
                    and len(self.query('up{job="besu-qbft-validators"} == 1')) == 4
                ):
                    return
            except (OSError, ValueError, KeyError):
                pass
            time.sleep(2)
        raise TimeoutError("Grafana 未能读取四验证节点的抓取状态")

    def check(self):
        panels = self.dashboard()["panels"]
        counts = {}
        for panel in panels:
            series = self.query(panel["targets"][0]["expr"])
            require(series, "面板缺少有效样本 " + str(panel["id"]))
            counts[str(panel["id"])] = len(series)
            if panel["id"] == 4:
                require(
                    all(0 <= float(x["value"][1]) <= 1 for x in series)
                    and any(
                        x["metric"].get("operation") == "Request" and float(x["value"][1]) > 0
                        for x in series
                    ),
                    "预期拒绝未在请求失败比例中反映",
                )
            if panel["id"] == 5:
                require(
                    len(series) == 4 and all(float(x["value"][1]) == 1 for x in series),
                    "节点抓取不完整",
                )
            if panel["id"] == 6:
                require(len(series) == 1 and float(series[0]["value"][1]) == 0, "出现非法观测记录")
        ops = {x["metric"]["operation"] for x in self.query("mvm_duration_seconds_count > 0")}
        require(
            {
                "Request",
                "SqlRead",
                "ContentRead",
                "QueueWait",
                "Digest",
                "Signing",
                "ChainRpc",
                "ReleaseConfirm",
                "EvidenceReplay",
            }
            <= ops,
            "缺少发布或核验操作",
        )
        return dict(series=counts, operations=sorted(ops))

    def capture(self, path):
        payload = dict(url=self.url, password=self.password, path=str(path))
        subprocess.run(
            ["node", str(Path(__file__).with_name("monitor.mjs"))],
            cwd=WEB,
            env=browser_env(),
            input=json.dumps(payload).encode(),
            timeout=120,
            check=True,
        )


@contextmanager
def provision(stack, chain, trace, mode):
    port = free_port()
    prometheus = free_port()
    while prometheus == port:
        prometheus = free_port()
    pwd = secrets.token_urlsafe(32)
    env = {
        **stack.env,
        "MVM_OTEL_DIRECTORY": trace.as_posix(),
        "MVM_PROMETHEUS_HOST_PORT": str(prometheus),
        "MVM_GRAFANA_USER": "mvm_observer",
        "MVM_GRAFANA_PASSWORD": pwd,
    }
    with tempfile.TemporaryDirectory(dir=stack.temp) as local:
        file = Path(local) / "monitoring.json"
        spec = config(chain.network, mode, port)
        versions = {
            s["image"]: docker("image", "inspect", s["image"], "--format", "{{.Id}}")
            for s in spec["services"].values()
        }
        file.write_text(json.dumps(spec), encoding="utf8")

        def compose(*args):
            subprocess.run(
                [
                    "docker",
                    "compose",
                    "-p",
                    stack.project + "-metrics",
                    "--project-directory",
                    str(COMPOSE),
                    "--env-file",
                    str(stack.env_file),
                    "-f",
                    str(file),
                    *args,
                ],
                cwd=ROOT,
                env=env,
                check=True,
                timeout=150,
                stdout=subprocess.DEVNULL,
            )

        try:
            compose("up", "-d", "--pull", "never")
            monitor = Monitoring(port, pwd)
            monitor.ready()
            yield monitor, versions
        finally:
            compose("down", "--volumes", "--timeout", "3")


def run(target, mode):
    require(__debug__, "需启用断言")
    with isolated(target) as (stack, trace):
        chain = ResearchChain(stack)
        chain.start()
        chain.start_signer()
        stack.worker_settings.update(chain.worker_settings)
        stack.start_worker()
        with provision(stack, chain, trace, mode) as (dashboard, versions):
            c, p, w, states = prepare(stack)
            c.send(w + "/changes:batch", revision(0, items=[edit(x) for x in states]))
            c.send(w + "/staging", revision(1, stage_all=True))
            commit = verify_commit(c, p, submit(c, w, "运行监控"), states)
            path = p + "/commits/" + commit["id"]
            result, _ = release(c, path)
            confirmed(c, chain, commit, result)
            verify(c, path, commit, "FULL")
            denied = c.send(
                path + "/verify",
                dict(trust_basis="CHAIN_ANCHOR", expected_manifest_digest="0" * 64),
                status=409,
            )
            require(denied["code"] == "MANIFEST_MISMATCH", "错误摘要没有被阻断")
            # 保留两个抓取区间的实际请求。该轮只作功能展示，不参与性能拟合。
            for _ in range(14):
                c.send(path)
                time.sleep(1)
            counts = dashboard.check()
            print("面板查询已通过", counts["series"], flush=True)
            dashboard.capture(target / "monitor.png")
    record(
        target / "monitor.jsonl", dict(revision=identity(), images=versions, mode=mode, **counts)
    )
    print("Grafana 六个面板和四个节点抓取通过", counts["series"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--mode", choices=("pinned", "mirror"), default="pinned")
    args = parser.parse_args()
    run(scratch(args.output), args.mode)
