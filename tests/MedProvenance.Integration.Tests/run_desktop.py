"""在隔离环境中用桌面客户端扫描重复样本并验证批次边界。"""

import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_client import Client, synthetic  # noqa: E402
from live_stack import ROOT, Stack  # noqa: E402

if __name__ == "__main__":
    # Windows 上运行中的服务锁定 DLL，先完成构建再启动 Kestrel。
    subprocess.run(
        ["dotnet", "build", "tests/MedProvenance.E2E.Tests", "-c", "Release", "-v:q"],
        cwd=ROOT,
        check=True,
    )
    with Stack() as stack:
        stack.start()
        client = Client(stack)
        prefix, _ = client.new_dataset()
        samples = synthetic(stack)
        folder = stack.temp / "images-1001"
        folder.mkdir()
        data = (samples / "image-000000.dcm").read_bytes()
        for i in range(1001):
            (folder / f"test-{i:04d}.dcm").write_bytes(data)
        (folder / "download.dcm123").write_bytes(b"")
        subprocess.run(
            [
                "dotnet",
                "run",
                "--file",
                "tests/desktop/import.cs",
                "-c",
                "Release",
                "--",
                stack.api,
                prefix.split("/")[-1],
                str(folder),
            ],
            cwd=ROOT,
            check=True,
            env=stack.appenv,
        )
        assert stack.db.execute("SELECT count(*) FROM data_objects").fetchone() == (1002,)
        assert stack.db.execute("SELECT count(*) FROM file_objects").fetchone() == (1,)
        assert stack.db.execute(
            """SELECT (after_json->>'count')::int AS n FROM audit_events
               WHERE action='OBJECTS_REGISTERED' ORDER BY n"""
        ).fetchall() == [(1,), (1000,)]
        stack.start_temporal()
        stack.start_worker()
        subprocess.run(
            ["dotnet", "test", "tests/MedProvenance.E2E.Tests", "-c", "Release", "--no-build"],
            cwd=ROOT,
            check=True,
            env={
                **stack.appenv,
                "MVM_TEST_API": stack.api + "/",
                "MVM_UI_TEST_OUTPUT": os.environ.get("MVM_UI_TEST_OUTPUT", str(stack.temp)),
            },
        )
    print("桌面端 1001 份文件，1000 + 1 批次，单一物理对象")
