"""每轮使用项目已固定的原生 PostgreSQL 16.6，在独立临时目录运行。"""

from __future__ import annotations

import os
import secrets
import shutil
import socket
import subprocess
from contextlib import contextmanager
from pathlib import Path

import psycopg
from common import ROOT, require
from psycopg import sql

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def free_port():
    with socket.socket() as stream:
        stream.bind(("127.0.0.1", 0))
        return stream.getsockname()[1]


def command(args, timeout=80):
    # 常驻实例会继承 pg_ctl 的标准句柄。不能用管道等待服务终止后才出现的 EOF。
    child = subprocess.run(
        list(map(str, args)),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=timeout,
        creationflags=NO_WINDOW,
    )
    if child.returncode:
        raise RuntimeError(f"临时实例命令失败 {Path(args[0]).name} 退出码 {child.returncode}")


@contextmanager
def cluster(folder: Path, port: int | None = None, app_password: str | None = None):
    import json

    package = ROOT / "docs/contracts/.native-validation/node_modules/@embedded-postgres/windows-x64"
    metadata = json.loads((package / "package.json").read_text("utf8"))
    require(
        os.name == "nt" and metadata["version"] == "16.6.0-beta.15",
        "请准备项目的 Windows x64 PostgreSQL 平台包",
    )
    native = folder / "pg-runtime"
    data = folder / "pg-data"
    require(not data.exists() and not native.exists(), "不能复用已有实例目录")
    shutil.copytree(package / "native", native)
    init = next(native.rglob("initdb.exe"))
    control = next(native.rglob("pg_ctl.exe"))
    password = secrets.token_hex(24)
    app = app_password or secrets.token_hex(24)
    pwfile = folder / "pg-bootstrap.pw"
    with pwfile.open("x", encoding="ascii") as out:
        out.write(password + "\n")
    try:
        command(
            [
                init,
                "-D",
                data,
                "-U",
                "mvm_owner",
                "-A",
                "scram-sha-256",
                "--pwfile",
                pwfile,
                "--encoding=UTF8",
                "--locale=C",
            ]
        )
    finally:
        pwfile.unlink()
    port = port or free_port()
    with (data / "postgresql.conf").open("a", encoding="utf8") as f:
        f.write(f"""
listen_addresses = '127.0.0.1'
port = {port}
max_connections = 80
shared_buffers = '256MB'
work_mem = '16MB'
max_wal_size = '2GB'
checkpoint_timeout = '15min'
fsync = on
full_page_writes = on
synchronous_commit = on
track_io_timing = on
log_statement = 'none'
log_min_error_statement = 'panic'
""")
    owner = dict(
        host="127.0.0.1", port=port, user="mvm_owner", password=password, connect_timeout=5
    )
    try:
        command([control, "-D", data, "-w", "-t", "40", "-l", folder / "server.log", "start"])
        with psycopg.connect(**owner, dbname="postgres", autocommit=True) as conn:
            require(conn.info.server_version == 160006, "数据库版本与测量计划不一致")
            conn.execute("CREATE DATABASE mvm")
            conn.execute(sql.SQL("CREATE ROLE mvm_app LOGIN PASSWORD {}").format(sql.Literal(app)))
        with psycopg.connect(**owner, dbname="mvm", autocommit=True) as conn:
            conn.execute((ROOT / "docs/contracts/greenfield-baseline.sql").read_text("utf8"))
            conn.execute("GRANT mvm_runtime TO mvm_app")
            conn.execute("SET search_path=mvm,pg_catalog")
            count = conn.execute(
                "SELECT count(*) FROM pg_tables WHERE schemaname='mvm'"
            ).fetchone()[0]
            require(count == 42, "数据库结构偏离基线")
            yield conn, port, app
    finally:
        if (data / "postmaster.pid").exists():
            command([control, "-D", data, "-w", "-m", "fast", "-t", "60", "stop"])
