"""同一主机四个独立 QBFT 验证进程。所有端口与链状态只用于本轮实验。"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from common import ROOT, require
from native_pg import NO_WINDOW, free_port

sys.path.insert(0, str(ROOT / "tests/MedProvenance.Integration.Tests"))
from test_chain import IMAGE, Chain, docker_test_user  # noqa: E402


def docker(*args):
    return subprocess.check_output(
        ["docker", *args], text=True, encoding="utf8", timeout=140
    ).strip()


class ResearchChain(Chain):
    def __init__(self, stack, besu_dir: Path | None = None, java_home: Path | None = None):
        super().__init__(stack)
        self.besu = besu_dir.resolve(strict=True) if besu_dir else None
        self.home = java_home.resolve(strict=True) if java_home else None
        self.network = stack.project + "-qbft"
        self.nodes = [stack.project + "-validator-" + str(i) for i in range(4)]
        self.ports = [int(self.rpc_url.rsplit(":", 1)[1])]
        self.workers = {}
        self.addresses = []
        self.p2p = []
        self.keys = []
        self.node_identity = ""
        self.root = self.directory / "four"
        self.ops = ROOT / "infra/docker/besu/research-qbft-config.json"

    def java(self, directory=None):
        require(
            self.home and self.besu and (self.besu / "lib").is_dir(),
            "需指定本机 Besu 发行包和 Java 主目录",
        )
        binary = self.home / "bin" / ("java.exe" if os.name == "nt" else "java")
        require(binary.is_file(), "找不到 Java")
        return [
            str(binary),
            "-Xms64m",
            "-Xmx512m",
            "-Dbesu.home=" + str(self.besu),
            "-Dvertx.disableFileCPResolving=true",
            "-Dlog4j.shutdownHookEnabled=false",
            "-Dlog4j2.formatMsgNoLookups=true",
            "-Djava.util.logging.manager=org.apache.logging.log4j.jul.LogManager",
            "-XX:ActiveProcessorCount=2",
            "-XX:+UseSerialGC",
            "-Djava.io.tmpdir=" + str(directory or self.directory),
            "-Duser.home=" + str(directory or self.directory),
            "-cp",
            str(self.besu / "lib" / "*"),
            "org.hyperledger.besu.Besu",
        ]

    def start(self):
        while len(self.ports) < 8:
            number = free_port()
            if number in self.ports:
                continue
            if self.besu and len(self.ports) >= 4:
                try:
                    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                        udp.bind(("127.0.0.1", number))
                except OSError:
                    continue
            self.ports.append(number)
        self.p2p = self.ports[4:] if self.besu else [30303] * 4
        self.ports = self.ports[:4]
        flags = ["operator", "generate-blockchain-config"]
        if self.besu:
            files = sorted((self.besu / "lib").glob("*.jar"))
            require(files, "Besu 发行包缺少必要文件")
            self.node_identity = hashlib.sha256(
                b"".join(hashlib.sha256(f.read_bytes()).digest() for f in files)
            ).hexdigest()
            cmd = [
                *self.java(),
                *flags,
                "--config-file=" + str(self.ops),
                "--to=" + str(self.root),
                "--private-key-file-name=key",
            ]
            with (self.directory / "operator.log").open("xb") as sink:
                subprocess.run(
                    cmd, check=True, stdout=sink, stderr=sink, timeout=90, creationflags=NO_WINDOW
                )
            self.addresses = ["127.0.0.1"] * 4
        else:
            self.node_identity = docker("image", "inspect", IMAGE, "--format", "{{.Id}}")
            docker(
                "run",
                "--rm",
                "--network",
                "none",
                *docker_test_user(),
                "--entrypoint",
                "/opt/besu/bin/besu",
                "-v",
                f"{self.directory}:/gen",
                "-v",
                f"{self.ops}:/study.json:ro",
                IMAGE,
                *flags,
                "--config-file=/study.json",
                "--to=/gen/four",
                "--private-key-file-name=key",
            )
            docker("network", "create", "--driver", "bridge", self.network)
            self.stack.callback(docker, "network", "rm", self.network)
            scope = json.loads(docker("network", "inspect", self.network))[0]["IPAM"]["Config"][0][
                "Subnet"
            ]
            subnet = ipaddress.ip_network(scope)
            require(subnet.is_private and subnet.num_addresses > 16, "实验网络地址范围不符")
            self.addresses = [str(subnet[10 + i]) for i in range(4)]
        self.keys = sorted((self.root / "keys").glob("*/key"))
        require(len(self.keys) == 4, "验证者密钥数量不符")
        self.validators = {k.parent.name.removeprefix("0x").lower() for k in self.keys}
        peers = []
        for i, key in enumerate(self.keys):
            public = key.with_name("key.pub").read_text("ascii").strip().removeprefix("0x")
            require(len(public) == 128, "验证者公钥格式不符")
            peers.append(f"enode://{public}@{self.addresses[i]}:{self.p2p[i]}")
        self.stack.callback(self.close_all)
        for i in range(4):
            node = self.directory / str(i)
            node.mkdir()
            (node / "static-nodes.json").write_text(
                json.dumps([url for j, url in enumerate(peers) if j != i]), encoding="utf8"
            )
            self.launch(i)
        self.converge(4, min_height=1)
        self.deploy()
        require(
            {s.removeprefix("0x") for s in self.trust["validators"]} == self.validators,
            "部署验证者与原始创世设置不符",
        )

    def launch(self, i):
        require(i not in self.workers, "节点已运行")
        base = self.directory / str(i)
        common = [
            "--network-id=133704",
            "--rpc-http-enabled=true",
            "--rpc-http-api=ETH,NET,WEB3,QBFT,TXPOOL",
            f"--host-allowlist=127.0.0.1,localhost,besu-node-{i + 1}",
            "--min-gas-price=0",
            "--nat-method=NONE",
            "--discovery-enabled=false",
            "--sync-mode=FULL",
            f"--p2p-port={self.p2p[i]}",
            "--p2p-host=" + self.addresses[i],
            "--logging=ERROR",
        ]
        if self.besu:
            cmd = [
                *self.java(base),
                *common,
                "--genesis-file=" + str(self.root / "genesis.json"),
                "--node-private-key-file=" + str(self.keys[i]),
                "--data-path=" + str(base / "data"),
                "--static-nodes-file=" + str(base / "static-nodes.json"),
                "--rpc-http-host=127.0.0.1",
                f"--rpc-http-port={self.ports[i]}",
                "--p2p-interface=127.0.0.1",
            ]
            with (base / "node.log").open("ab") as log:
                self.workers[i] = subprocess.Popen(
                    cmd,
                    stdout=log,
                    stderr=log,
                    stdin=subprocess.DEVNULL,
                    creationflags=NO_WINDOW,
                    cwd=base,
                )
        else:
            name = self.nodes[i]
            data = base / "data"
            data.mkdir(exist_ok=True)
            docker(
                "run",
                "-d",
                "--rm",
                *docker_test_user(),
                "--name",
                name,
                "--network",
                self.network,
                "--network-alias",
                f"besu-node-{i + 1}",
                "--ip",
                self.addresses[i],
                "--entrypoint",
                "/opt/besu/bin/besu",
                "-e",
                "JAVA_OPTS=-Xms64m -Xmx512m -XX:ActiveProcessorCount=2",
                "-v",
                f"{self.root / 'genesis.json'}:/config/genesis.json:ro",
                "-v",
                f"{self.keys[i]}:/config/key:ro",
                "-v",
                f"{base / 'static-nodes.json'}:/config/static-nodes.json:ro",
                "-v",
                f"{data}:/var/lib/besu",
                "-p",
                f"127.0.0.1:{self.ports[i]}:8545",
                IMAGE,
                *common,
                "--genesis-file=/config/genesis.json",
                "--node-private-key-file=/config/key",
                "--static-nodes-file=/config/static-nodes.json",
                "--data-path=/var/lib/besu",
                "--rpc-http-host=0.0.0.0",
                "--metrics-enabled=true",
                "--metrics-host=0.0.0.0",
                "--metrics-port=9545",
            )
            self.workers[i] = name

    def remove(self, i):
        worker = self.workers.pop(i, None)
        if worker is None:
            return
        if self.besu:
            if worker.poll() is None:
                worker.terminate()
                worker.wait(timeout=45)
        else:
            docker("stop", "--time", "8", worker)

    def close_all(self):
        for i in sorted(self.workers, reverse=True):
            self.remove(i)

    def stop_node(self):
        self.close_all()

    def read(self, i, method, *params):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.ports[i]}/",
            data=json.dumps(dict(jsonrpc="2.0", id=1, method=method, params=params)).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=4) as r:
            payload = json.load(r)
        if "result" not in payload:
            raise RuntimeError(method)
        return payload["result"]

    def converge(self, count, min_height, timeout=120):
        end = time.monotonic() + timeout
        require(len(self.workers) == count, "运行节点数量错误")
        while time.monotonic() < end:
            if self.besu:
                for i, worker in self.workers.items():
                    if worker.poll() is not None:
                        # 不输出日志正文、路径、端口或节点身份。
                        log = (self.directory / str(i) / "node.log").read_bytes()[-65536:]
                        classes = re.findall(rb"\b[A-Za-z]{2,50}(?:Exception|Error)\b", log)
                        reasons = sorted({v.decode("ascii") for v in classes})[:8]
                        raise RuntimeError(
                            f"验证进程 {i} 退出，代码 {worker.returncode}，异常类 {reasons}"
                        )
            try:
                heights = [int(self.read(i, "eth_blockNumber"), 16) for i in self.workers]
                if min(heights) >= min_height:
                    common = hex(min(heights))
                    hashes = {
                        self.read(i, "eth_getBlockByNumber", common, False)["hash"]
                        for i in self.workers
                    }
                    groups = [
                        {
                            v.removeprefix("0x")
                            for v in self.read(i, "qbft_getValidatorsByBlockNumber", common)
                        }
                        for i in self.workers
                    ]
                    if len(hashes) == 1 and all(v == self.validators for v in groups):
                        return min(heights)
            except (OSError, RuntimeError, TypeError, ValueError):
                pass
            time.sleep(0.5)
        raise TimeoutError("未在预算内核对共同区块与验证者集合")
