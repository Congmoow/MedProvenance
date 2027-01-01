"""为跨进程验收创建一次性、仅监听本机的 PostgreSQL、MinIO 和测试身份服务。"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from contextlib import ExitStack
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "infra/oidc-mock/src"))
from mvm_oidc_mock.config import OidcMockConfig  # noqa: E402
from mvm_oidc_mock.server import create_oidc_mock_server  # noqa: E402


def available_port():
    # Windows 下服务实际启动可能晚于选端口数十秒，避开默认的出站动态端口区间。
    for _ in range(32):
        with socket.socket() as sock:
            if os.name == "nt":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                port = 20000 + secrets.randbelow(26000) if os.name == "nt" else 0
                sock.bind(("127.0.0.1", port))
                sock.listen(1)
            except OSError:
                continue
            return sock.getsockname()[1]
    raise RuntimeError("未能为隔离服务分配可监听的回环端口")


def request(base, path, token=None, *, method="GET", body=None, key=None, status=200, mime=None):
    headers = {}
    if token:
        headers["Authorization"] = "Bearer " + token
    if key:
        headers["Idempotency-Key"] = key
    if body is not None:
        headers["Content-Type"] = mime or "application/json"
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=body, method=method, headers=headers)
    try:
        response = urllib.request.urlopen(req, timeout=30)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        raw = response.read()
        assert response.status == status, (
            method,
            path.split("?")[0],
            status,
            response.status,
            raw[:350] if response.status >= 400 else "",
        )
        return json.loads(raw)


class Stack(ExitStack):
    def __init__(self):
        super().__init__()
        self.project = "mvm-check-" + uuid.uuid4().hex[:12]
        self.env = {
            k: v
            for k, v in os.environ.items()
            if not k.upper().startswith(
                (
                    "MVM_",
                    "COMPOSE_",
                    "DATABASE__",
                    "STORAGE__",
                    "OIDC__",
                    "ASPNETCORE_",
                    "SIGNER__",
                    "CHAIN__",
                    "TEMPORAL__",
                    "ORTHANC__",
                )
            )
        }
        for name in (
            "POSTGRES_OWNER_PASSWORD",
            "POSTGRES_APP_PASSWORD",
            "TEMPORAL_POSTGRES_PASSWORD",
            "S3_SECRET_KEY",
            "MINIO_ROOT_PASSWORD",
        ):
            self.env["MVM_" + name] = secrets.token_hex(24)
        ports = set()
        while len(ports) < 5:
            ports.add(available_port())
        pg, s3, console, oidc, api = ports
        self.issuer = f"http://127.0.0.1:{oidc}"
        self.origin = f"http://127.0.0.1:{api}"
        self.api = self.origin + "/api/v1"
        self.pg = pg
        self.env.update(
            MVM_POSTGRES_HOST_PORT=str(pg),
            MVM_MINIO_API_HOST_PORT=str(s3),
            MVM_MINIO_CONSOLE_HOST_PORT=str(console),
            MVM_ENV="test",
            MVM_POSTGRES_DB="mvm",
            MVM_POSTGRES_OWNER_USER="mvm_owner",
            MVM_POSTGRES_APP_USER="mvm_app",
            MVM_S3_ACCESS_KEY="mvm_test_app",
            MVM_S3_BUCKET="mvm-datasets",
            MVM_S3_STAGING_BUCKET="mvm-staging",
        )
        self.appenv = {k: v for k, v in self.env.items() if not k.startswith("MVM_")}
        self.appenv.update(
            ASPNETCORE_URLS=self.origin,
            ASPNETCORE_ENVIRONMENT="Test",
            DOTNET_ENVIRONMENT="Test",
            Oidc__Issuer=self.issuer,
            Database__ConnectionString=f"Host=127.0.0.1;Port={pg};Database=mvm;Username=mvm_app;"
            f"Password={self.env['MVM_POSTGRES_APP_PASSWORD']};Timeout=3",
            Storage__Endpoint=f"http://127.0.0.1:{s3}",
            Storage__AccessKey=self.env["MVM_S3_ACCESS_KEY"],
            Storage__SecretKey=self.env["MVM_S3_SECRET_KEY"],
            Logging__LogLevel__Default="Warning",
            Logging__LogLevel__Microsoft="Error",
        )
        self.process = None
        self.worker = None
        self.worker_settings = {}

    def compose(self, *args):
        subprocess.run(
            [
                "docker",
                "compose",
                "-p",
                self.project,
                "--env-file",
                self.env_file,
                "-f",
                "infra/docker/docker-compose.dev.yml",
                *args,
            ],
            cwd=ROOT,
            env=self.env,
            check=True,
            timeout=150,
            stdout=subprocess.DEVNULL,
        )

    def start(self):
        import tempfile

        if not __debug__:
            raise RuntimeError("验收必须启用 Python 断言。")

        self.temp = Path(self.enter_context(tempfile.TemporaryDirectory(prefix="mvm-live-")))
        self.env_file = self.temp / ".env"
        self.env_file.touch()
        self.callback(self.compose, "--profile", "viewer", "down", "--volumes", "--timeout", "3")
        self.compose("up", "-d", "--wait", "--no-build", "postgres", "minio")
        self.compose("run", "--rm", "--no-deps", "minio-init")
        self.db = self.enter_context(
            psycopg.connect(
                host="127.0.0.1",
                port=self.pg,
                dbname="mvm",
                user="mvm_owner",
                password=self.env["MVM_POSTGRES_OWNER_PASSWORD"],
                autocommit=True,
            )
        )
        self.db.execute((ROOT / "docs/contracts/greenfield-baseline.sql").read_text("utf-8"))
        self.db.execute("SET search_path=mvm,pg_catalog")
        self.start_identity()

    def start_identity(self):
        config = OidcMockConfig(
            env="test", port=urllib.parse.urlparse(self.issuer).port, issuer=self.issuer
        )
        server, self.auth = create_oidc_mock_server(config)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.callback(server.server_close)
        self.callback(server.shutdown)
        for name, user in config.users.items():
            self.db.execute(
                """INSERT INTO users
                (id,username,display_name,status,platform_role,oidc_issuer,oidc_subject,created_at)
                VALUES (%s,%s,%s,'ACTIVE',%s,%s,%s,now())""",
                (uuid.uuid4(), name, user.name, user.platform_role, self.issuer, user.subject),
            )
        self.callback(self.stop_api)
        self.start_api()

    def start_api(self):
        assert self.process is None
        self.process = subprocess.Popen(
            ["dotnet", "bin/Release/net10.0/MedProvenance.Api.dll"],
            cwd=ROOT / "src/MedProvenance.Api",
            env=self.appenv,
        )
        self.wait_for("/healthz")

    def wait_for(self, path, status=200):
        end = time.monotonic() + 24
        while True:
            assert self.process.poll() is None, "API 进程意外退出"
            try:
                return request(self.origin, path, status=status)
            except (urllib.error.URLError, AssertionError):
                if time.monotonic() > end:
                    raise
                time.sleep(0.35)

    def stop_api(self):
        if self.process is not None:
            self.process.terminate()
            self.process.wait(timeout=15)
            self.process = None

    def start_temporal(self):
        port = available_port()
        self.env["MVM_TEMPORAL_HOST_PORT"] = str(port)
        self.appenv["Temporal__TargetHost"] = f"127.0.0.1:{port}"
        self.compose("up", "-d", "--wait", "--wait-timeout", "90", "--no-build", "temporal")
        self.callback(self.stop_worker)

    def start_orthanc(self):
        port = available_port()
        self.env["MVM_ORTHANC_HOST_PORT"] = str(port)
        self.env["MVM_ORTHANC_PASSWORD"] = secrets.token_hex(24)
        self.compose("up", "-d", "--wait", "--wait-timeout", "90", "--no-build", "orthanc")
        self.stop_api()
        self.appenv.update(
            Orthanc__Url=f"http://127.0.0.1:{port}",
            Orthanc__Username="mvm_orthanc",
            Orthanc__Password=self.env["MVM_ORTHANC_PASSWORD"],
        )
        self.start_api()

    def start_worker(self):
        assert self.worker is None
        project = (
            ROOT / "tests/MedProvenance.FaultWorker"
            if "MVM_TEST_FAULT_DIR" in self.worker_settings
            else ROOT / "src/MedProvenance.Worker"
        )
        self.worker = subprocess.Popen(
            ["dotnet", f"bin/Release/net10.0/{project.name}.dll"],
            cwd=project,
            env={**self.appenv, **self.worker_settings},
        )

    def start_qc(self):
        env = {
            k: v
            for k, v in self.appenv.items()
            if not k.startswith(("Storage__", "Database__", "Signer__", "Chain__"))
        }
        env.update(
            PYTHONPATH=str(ROOT / "services/imaging-worker/src"),
            OMP_NUM_THREADS="1",
            OPENBLAS_NUM_THREADS="1",
            MKL_NUM_THREADS="1",
            MVM_TEMPORAL_HOST=self.appenv["Temporal__TargetHost"],
            MVM_S3_ENDPOINT=self.appenv["Storage__Endpoint"],
            MVM_S3_ACCESS_KEY=self.env["MVM_S3_ACCESS_KEY"],
            MVM_S3_SECRET_KEY=self.env["MVM_S3_SECRET_KEY"],
            MVM_S3_BUCKET=self.env["MVM_S3_BUCKET"],
            MVM_IMAGING_WORKER_CONCURRENCY="2",
        )
        worker = subprocess.Popen(
            [sys.executable, "-B", "-X", "utf8", "-m", "mvm_imaging_worker"],
            cwd=ROOT / "services/imaging-worker",
            env=env,
        )
        self.callback(worker.wait, 15)
        self.callback(worker.terminate)
        return worker

    def stop_worker(self):
        if self.worker is not None:
            self.worker.terminate()
            self.worker.wait(timeout=15)
            self.worker = None

    def login(self, user):
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        common = dict(client_id="mvm-web-dev", redirect_uri=self.origin + "/callback")
        state = secrets.token_urlsafe(24)
        params = urllib.parse.urlencode(
            dict(
                **common,
                format="json",
                dev_user=user,
                state=state,
                response_type="code",
                code_challenge_method="S256",
                code_challenge=challenge.decode().rstrip("="),
            )
        )
        data = request(self.issuer, "/oauth/authorize?" + params)
        assert data["state"] == state
        return request(
            self.issuer,
            "/oauth/token",
            method="POST",
            body=dict(
                **common, grant_type="authorization_code", code=data["code"], code_verifier=verifier
            ),
        )
