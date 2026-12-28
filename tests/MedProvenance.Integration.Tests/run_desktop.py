"""在隔离环境中用桌面客户端扫描重复样本并验证批次边界。"""

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_client import Client, synthetic  # noqa: E402
from live_stack import ROOT, Stack  # noqa: E402

if __name__ == "__main__":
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
    print("桌面端 1001 份文件，1000 + 1 批次，单一物理对象")
