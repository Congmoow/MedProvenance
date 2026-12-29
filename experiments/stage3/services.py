"""创建本轮隔离服务，记录经过筛选的观测与环境身份。"""

from __future__ import annotations

import hashlib
import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from common import ROOT, require

sys.path.insert(0, str(ROOT / "tests/MedProvenance.Integration.Tests"))
from live_stack import Stack  # noqa: E402
from metrics import NAMES, Summary  # noqa: E402


def artifacts(tools):
    if not tools:
        import subprocess

        tags = ["postgres:16.6-alpine", "mvm-minio:dev", "temporalio/auto-setup:1.25.2"]
        return {
            name: subprocess.check_output(
                ["docker", "image", "inspect", name, "--format", "{{.Id}}"], text=True
            ).strip()
            for name in tags
        }
    return {
        name: hashlib.sha256((Path(tools) / name).read_bytes()).hexdigest()
        for name in ("minio.exe", "mc.exe", "temporal.exe")
    }


@contextmanager
def isolated(work, tools=None, tracing=True):
    if tools:
        from native_services import NativeStack

        stack = NativeStack(work, tools)
    else:
        stack = Stack()
    with tempfile.TemporaryDirectory(prefix="mvm-observation-", dir=work) as temp, stack:
        if tracing:
            stack.appenv["MVM_OTEL_DIRECTORY"] = temp
        stack.start()
        stack.start_temporal()
        stack.worker_settings.update(
            MVM_HASH_ENGINE="native", MVM_HASH_LIBRARY=os.environ["MVM_HASH_LIBRARY"]
        )
        yield stack, Path(temp)


def measurements(directory):
    summary = Summary(directory)
    summary.update()
    require(not summary.rejected and summary.values, "观测结果为空或含禁止字段")
    require(all(NAMES.fullmatch(file.name) for file in directory.iterdir()), "观测目录含其他文件")
    return {
        service + "." + op: dict(
            calls=data["count"], elapsed_ns=data["ns"], failures=data["errors"]
        )
        for (service, op), data in summary.values.items()
    }
