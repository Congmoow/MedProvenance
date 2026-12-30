"""在专用临时环境驱动十步真实验收，不连接已有业务进程或外部链。"""

import hashlib
import json
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_client import Client, synthetic  # noqa: E402
from live_stack import ROOT, Stack  # noqa: E402
from run_a8 import download, outcome  # noqa: E402
from test_chain import Chain  # noqa: E402


class Harness:
    def __init__(self, stack, chain):
        self.stack = stack
        self.chain = chain
        self.directory = stack.temp / "hooks"
        self.directory.mkdir()
        self.block = threading.Event()
        self.hit = threading.Event()
        self.receipt_conflict = threading.Event()
        self.observed_conflict = threading.Event()
        self.edit_response = None
        self.drop_response = None
        self.empty_response_for = None
        self.empty_seen = threading.Event()

    def start(self):
        block, hit, rpc = self.block, self.hit, self.chain.rpc_url
        conflict, observed = self.receipt_conflict, self.observed_conflict
        harness = self

        class Proxy(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
                    chunks = []
                    while True:
                        n = int(self.rfile.readline(128).split(b";", 1)[0].strip(), 16)
                        if not n:
                            self.rfile.readline()
                            break
                        chunks.append(self.rfile.read(n))
                        if self.rfile.read(2) != b"\r\n":
                            raise ValueError("请求分块无效")
                    body = b"".join(chunks)
                else:
                    body = self.rfile.read(int(self.headers["Content-Length"]))
                if block.is_set():
                    hit.set()
                    time.sleep(3)
                    return
                target = urllib.request.Request(rpc, body, {"Content-Type": "application/json"})
                with urllib.request.urlopen(target, timeout=8) as response:
                    data = response.read()
                if conflict.is_set() and json.loads(body)["method"] == "eth_getTransactionReceipt":
                    snapshot = json.loads(data)
                    if snapshot.get("result"):
                        # 仅在专用 Worker 看到的响应副本上模拟区块身份不一致。
                        snapshot["result"]["blockHash"] = "0x" + "f" * 64
                        data = json.dumps(snapshot).encode()
                        observed.set()
                drop = harness.drop_response
                if drop is not None and drop(json.loads(body)["method"]):
                    self.close_connection = True
                    return
                edit_reply = harness.edit_response
                if edit_reply is not None:
                    copy = json.loads(data)
                    if edit_reply(json.loads(body)["method"], copy):
                        data = json.dumps(copy).encode()
                if harness.empty_response_for:
                    request = json.loads(body)
                    method = request["method"]
                    # 只替换 getAnchor 的双参数返回值，授权检查仍访问原节点。
                    target_call = method != "eth_call" or len(request["params"][0]["data"]) == 138
                    if method == harness.empty_response_for and target_call:
                        snapshot = json.loads(data)
                        if snapshot.get("result"):
                            snapshot["result"] = None
                            data = json.dumps(snapshot).encode()
                            harness.empty_seen.set()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        proxy = ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
        threading.Thread(target=proxy.serve_forever, daemon=True).start()
        self.stack.callback(proxy.server_close)
        self.stack.callback(proxy.shutdown)
        self.stack.worker_settings = {
            **self.stack.worker_settings,
            **self.chain.worker_settings,
            "MVM_TEST_FAULT_DIR": str(self.directory),
            "Chain__TimeoutSeconds": "1",
            "Chain__RpcUrl": f"http://127.0.0.1:{proxy.server_port}",
        }
        self.stack.start_worker()

    def apply(self, action, context):
        if action in ("tamper_file", "restore_file"):
            sha = self.stack.db.execute(
                """SELECT f.sha256 FROM mvm.file_objects f JOIN mvm.commit_items i
                ON i.file_object_id=f.id WHERE f.id=%s AND i.commit_id=%s""",
                (context["file_object_id"], context["commit_id"]),
            ).fetchone()[0]
            flag = self.directory / (sha + ".changed")
            if action == "tamper_file":
                flag.touch()
            else:
                flag.unlink()
                assert (self.directory / (sha + ".observed")).read_text() == "1"
                row = self.stack.db.execute(
                    """SELECT status,changeset_replay_status FROM verification_records
                    WHERE commit_id=%s ORDER BY started_at DESC LIMIT 1""",
                    (context["commit_id"],),
                ).fetchone()
                assert row == ("FILE_MISMATCH", "PASS")
        elif action == "rpc_timeout_on":
            self.hit.clear()
            self.block.set()
        elif action == "rpc_timeout_off":
            self.block.clear()
        elif action == "await_rpc_timeout_observed":
            assert self.hit.wait(timeout=25)
            end = time.monotonic() + 20
            while True:
                state = self.stack.db.execute(
                    """SELECT status,error_code FROM release_requests
                       WHERE id=%s""",
                    (context["release_request_id"],),
                ).fetchone()
                if state == ("RETRYABLE", "DEPENDENCY_UNAVAILABLE"):
                    break
                if time.monotonic() > end:
                    raise AssertionError(state)
                time.sleep(0.15)
        elif action == "worker_stop":
            self.stack.stop_worker()
        elif action == "worker_start":
            self.stack.start_worker()
            assert self.stack.worker.poll() is None
        elif action == "count_version_anchored":
            count = self.chain.event_count(context["dataset_id"], context["commit_id"])
            return dict(observed=True, count=count)
        else:
            raise ValueError("不支持的故障动作")
        return dict(observed=True)

    def execute(self):
        images = synthetic(self.stack)
        token = self.stack.login("steward-1")["access_token"]
        report = self.stack.temp / "acceptance.json"
        driver = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-B",
                "-X",
                "utf8",
                "docs/contracts/validation/e2e_acceptance.py",
                "--base-url",
                self.stack.api,
                "--images",
                str(images),
                "--fault-hook",
                str(Path(__file__).with_name("fault_hook.py")),
                "--report",
                str(report),
                "--timeout",
                "120",
            ],
            cwd=ROOT,
            env={
                **self.stack.appenv,
                "MVM_TEST_TOKEN": token,
                "MVM_TEST_HOOK_DIR": str(self.directory),
            },
        )
        try:
            end = time.monotonic() + 360
            while driver.poll() is None:
                if time.monotonic() > end:
                    raise TimeoutError("验收超时")
                for file in self.directory.glob("*.ask"):
                    data = json.loads(file.read_text(encoding="utf8"))
                    response = self.apply(**data)
                    file.unlink()
                    temp = file.with_suffix(".tmp")
                    temp.write_text(json.dumps(response), encoding="utf8")
                    temp.rename(file.with_suffix(".reply"))
                time.sleep(0.05)
            assert driver.returncode == 0
        finally:
            if driver.poll() is None:
                driver.terminate()
                driver.wait(timeout=10)
        result = json.loads(report.read_text(encoding="utf8"))
        assert result["status"] == "PASS" and len(result["steps"]) == 10
        return result["dataset_id"]

    def extra_checks(self, dataset):
        client = Client(self.stack)
        prefix = f"/datasets/{dataset}"
        main = next(r for r in client.send(prefix + "/refs")["items"] if r["kind"] == "MAIN")
        path = prefix + "/commits/" + main["target_commit_id"]
        detail = client.send(path)
        data = {
            "trust_basis": "CHAIN_ANCHOR",
            "expected_manifest_digest": detail["manifest_digest"],
            "verification_scope": "EVIDENCE_REPLAY",
        }

        def verify():
            job = client.send(path + "/verify", data, status=202)
            return outcome(client, "/verification/" + job["verification_id"])

        result = verify()
        assert result["status"] == "PASS", result["status"]
        bundle = client.send(path + "/evidence/" + result["evidence_bundle_digest_actual"])
        payload = download(client, bundle["bundle_download_url"])
        (self.directory / "evidence.zip").write_bytes(payload)
        missing = self.directory / (
            bundle["descriptor"]["nodes"][0]["changeset_digest"] + ".missing"
        )
        missing.touch()
        try:
            result = verify()
            assert result["status"] == "INCOMPLETE" and result["evidence_availability"] == "MISSING"
        finally:
            missing.unlink()
        print("祖先证据缺失单独报告 INCOMPLETE，链上独立重放检查通过", flush=True)

    def desktop(self):
        # 故障验收结束后关闭代理路径，桌面复验使用标准 Worker 的连接和超时配置。
        self.stack.stop_worker()
        self.stack.worker_settings = self.chain.worker_settings
        self.stack.start_worker()
        base = self.stack.temp
        images = base / "desktop"
        images.mkdir()
        for file in (base / "images").glob("*.dcm"):
            (images / file.name).write_bytes(file.read_bytes())
        export = base / "export"
        export.mkdir()
        trust = self.chain.common["Chain__TrustRootPath"]
        root_pin = self.chain.common["Chain__TrustRootSha256"]
        env = {
            **self.stack.appenv,
            "MVM_TEST_API": self.stack.api + "/",
            "MVM_DESKTOP_SAMPLES": str(images),
            "MVM_TEST_EXPORT": str(export),
            "MVM_TRUST_ROOT_PATH": trust,
            "MVM_TRUST_ROOT_SHA256": root_pin,
            "MVM_BESU_RPC_URL": self.chain.rpc_url,
            "MVM_SIGNER_KEY_ID": "test-1",
            "MVM_CONTRACT_PROFILE_PATH": self.chain.common["Chain__ProfilePath"],
        }
        desktop_result = subprocess.run(
            [
                "dotnet",
                "test",
                "tests/MedProvenance.E2E.Tests",
                "-c",
                "Release",
                "--no-build",
                "--filter",
                "FullyQualifiedName~WorkspaceRejects",
            ],
            cwd=ROOT,
            env=env,
            check=False,
            timeout=160,
        )
        if desktop_result.returncode:
            rows = self.stack.db.execute("""
                SELECT status, evidence_availability, changeset_replay_status,
                    evidence_issues_json->0->>'component',evidence_issues_json->0->>'reason'
                FROM verification_records ORDER BY started_at DESC LIMIT 3
                """).fetchall()
            print("最近核验记录的状态及失败层级", rows, flush=True)
            desktop_result.check_returncode()
        folder = next(export.glob("evidence-*"))
        anchor_pin = (export / "pin.txt").read_text(encoding="utf8")
        assert hashlib.sha256((folder / "anchor.json").read_bytes()).hexdigest() == anchor_pin
        self.stack.stop_worker()
        self.stack.stop_api()
        self.chain.stop_signer()
        self.chain.stop_node()
        self.stack.compose("stop", "-t", "1", "temporal", "postgres", "minio")
        print("已停止隔离环境的链节点、API、Signer、Worker、存储、数据库与工作流服务", flush=True)

        def offline(scope, status):
            subprocess.run(
                [
                    "dotnet",
                    "run",
                    "--file",
                    "tests/desktop/offline.cs",
                    "-c",
                    "Release",
                    "--",
                    str(folder),
                    str(images),
                    anchor_pin,
                    trust,
                    root_pin,
                    scope,
                    status,
                ],
                cwd=ROOT,
                check=True,
                timeout=90,
            )

        offline("FULL", "PASS")
        for file in images.glob("*.dcm"):
            data = file.read_bytes()
            file.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        offline("FULL", "FILE_MISMATCH")
        offline("EVIDENCE_REPLAY", "PASS")
        archive = folder / "evidence.zip"
        saved = folder / "original.zip"
        archive.rename(saved)
        with zipfile.ZipFile(saved) as src, zipfile.ZipFile(archive, "w") as dst:
            first = json.loads(src.read("bundle.json"))["nodes"][0]["manifest_digest"]
            for item in src.namelist():
                if item != "objects/" + first:
                    dst.writestr(item, src.read(item))
        offline("EVIDENCE_REPLAY", "INCOMPLETE")


if __name__ == "__main__":
    with Stack() as resources:
        resources.start()
        resources.start_temporal()
        chain = Chain(resources)
        chain.start()
        chain.start_signer()
        harness = Harness(resources, chain)
        harness.start()
        harness.extra_checks(harness.execute())
        harness.desktop()
    print("1A 十步验收 PASS")
