"""Windows 原生联调替代入口。仅创建随机端口、临时口令和本轮持有的测试资源。"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from contextlib import ExitStack
from pathlib import Path

import boto3
from botocore.config import Config
from common import ROOT, require
from native_pg import NO_WINDOW, cluster, free_port

sys.path.insert(0, str(ROOT / "tests/MedProvenance.Integration.Tests"))
from live_stack import Stack  # noqa: E402


def wait_for(service, check):
    end = time.monotonic() + 80
    while True:
        if service.poll() is not None:
            raise RuntimeError("临时服务启动失败")
        try:
            check()
            return
        except (OSError, TimeoutError):
            if time.monotonic() > end:
                raise TimeoutError("临时服务就绪检查超时") from None
            time.sleep(0.35)


def shutdown(service):
    if service and service.poll() is None:
        service.terminate()
        service.wait(timeout=45)


class NativeStack(Stack):
    def __init__(self, work: Path, tools: Path):
        super().__init__()
        self.tools = tools.resolve(strict=True)
        self.work = work.resolve(strict=True)
        self.storage = None
        self.queue = None
        self.private_env = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in {
                "PATH",
                "PATHEXT",
                "WINDIR",
                "SYSTEMDRIVE",
                "SYSTEMROOT",
                "PROGRAMFILES",
                "LANG",
                "TZ",
            }
        }

    def start(self):
        require(__debug__, "验收必须启用断言")
        self.temp = Path(
            self.enter_context(tempfile.TemporaryDirectory(dir=self.work, prefix="mvm-native-"))
        )
        for key in [
            "HOME",
            "USERPROFILE",
            "TEMP",
            "TMP",
            "APPDATA",
            "LOCALAPPDATA",
            "MC_CONFIG_DIR",
        ]:
            self.private_env[key] = str(self.temp)
        self.appenv.update(TEMP=str(self.temp), TMP=str(self.temp))
        self.database = self.enter_context(ExitStack())
        self.db, _, _ = self.database.enter_context(
            cluster(self.temp, self.pg, self.env["MVM_POSTGRES_APP_PASSWORD"])
        )
        self.callback(self.stop_storage)
        self.start_storage()
        self._provision()
        self.start_identity()

    def start_storage(self):
        require(self.storage is None, "不可重复启动同一实例")
        endpoint = self.appenv["Storage__Endpoint"]
        api = endpoint.removeprefix("http://")
        console = "127.0.0.1:" + self.env["MVM_MINIO_CONSOLE_HOST_PORT"]
        self.storage = subprocess.Popen(
            [
                self.tools / "minio.exe",
                "server",
                self.temp / "minio",
                "--address",
                api,
                "--console-address",
                console,
                "--quiet",
            ],
            cwd=self.temp,
            env={
                **self.private_env,
                "MINIO_ROOT_USER": "temporary_operator",
                "MINIO_ROOT_PASSWORD": self.env["MVM_MINIO_ROOT_PASSWORD"],
                "MINIO_UPDATE": "off",
                "MINIO_BROWSER": "off",
            },
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=NO_WINDOW,
        )

        def ready():
            with urllib.request.urlopen(endpoint + "/minio/health/ready", timeout=2) as resp:
                resp.read()

        try:
            wait_for(self.storage, ready)
        except Exception:
            shutdown(self.storage)
            raise

    def stop_storage(self):
        shutdown(self.storage)
        self.storage = None

    def _provision(self):
        root = self.env["MVM_MINIO_ROOT_PASSWORD"]
        endpoint = self.appenv["Storage__Endpoint"]
        server = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id="temporary_operator",
            aws_secret_access_key=root,
            region_name="us-east-1",
            config=Config(signature_version="s3v4"),
        )
        main, staging = self.env["MVM_S3_BUCKET"], self.env["MVM_S3_STAGING_BUCKET"]
        for bucket in (main, staging):
            server.create_bucket(Bucket=bucket)
        server.put_bucket_versioning(Bucket=main, VersioningConfiguration={"Status": "Enabled"})
        server.close()

        def grant(actions, resources):
            return {
                "Effect": "Allow",
                "Action": actions,
                "Resource": ["arn:aws:s3:::" + r for r in resources],
            }

        policy = {
            "Version": "2012-10-17",
            "Statement": [
                grant(["s3:GetBucketVersioning"], [main]),
                grant(["s3:GetBucketLocation", "s3:ListBucket"], [main, staging]),
                grant(["s3:GetObject", "s3:GetObjectVersion", "s3:PutObject"], [main + "/*"]),
                grant(["s3:GetObject", "s3:PutObject", "s3:DeleteObject"], [staging + "/*"]),
            ],
        }
        policy_file = self.temp / "policy.json"
        policy_file.write_text(json.dumps(policy), encoding="utf8")
        admin = endpoint.replace("http://", "http://temporary_operator:" + root + "@")
        child = subprocess.run(
            [
                self.tools / "mc.exe",
                "--config-dir",
                self.temp / "mc",
                "--json",
                "admin",
                "accesskey",
                "create",
                "local/",
                "--policy",
                policy_file,
            ],
            env={**self.private_env, "MC_HOST_local": admin},
            cwd=self.temp,
            capture_output=True,
            timeout=30,
            creationflags=NO_WINDOW,
        )
        require(child.returncode == 0, "未能创建受限对象存储账号")
        secret = json.loads(child.stdout)
        key, value = secret["accessKey"], secret["secretKey"]
        require(key != "temporary_operator" and len(value) > 15, "未取得临时受限凭据")
        self.env.update(MVM_S3_ACCESS_KEY=key, MVM_S3_SECRET_KEY=value)
        self.appenv.update(Storage__AccessKey=key, Storage__SecretKey=value)

    def start_temporal(self):
        port = free_port()
        self.appenv["Temporal__TargetHost"] = f"127.0.0.1:{port}"
        self.queue = subprocess.Popen(
            [
                self.tools / "temporal.exe",
                "server",
                "start-dev",
                "--ip",
                "127.0.0.1",
                "--port",
                str(port),
                "--db-filename",
                self.temp / "temporal.sqlite",
                "--headless",
                "--log-level",
                "error",
            ],
            cwd=self.temp,
            env=self.private_env,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            creationflags=NO_WINDOW,
        )
        self.callback(shutdown, self.queue)
        self.callback(self.stop_worker)

        def ready():
            with socket.create_connection(("127.0.0.1", port), timeout=2):
                pass

        wait_for(self.queue, ready)

    def compose(self, *args):
        # 复用故障用例的三种服务动作，拒绝对其他实例执行任何命令。
        if args == ("stop", "-t", "1", "minio"):
            self.stop_storage()
        elif args == ("start", "minio"):
            self.start_storage()
        elif args == ("stop", "-t", "1", "temporal", "postgres", "minio"):
            shutdown(self.queue)
            self.database.close()
            self.stop_storage()
        else:
            raise ValueError("原生验收不支持该操作")
