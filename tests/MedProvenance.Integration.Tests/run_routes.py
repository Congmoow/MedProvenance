"""将 OpenAPI 方法与路径逐一对照运行时路由及授权元数据。"""

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

import yaml

root = Path(__file__).resolve().parents[2]


def check():
    api = yaml.safe_load((root / "docs/contracts/openapi.yaml").read_text("utf-8"))
    expected = {
        operation["operationId"]: method.upper() + " " + re.sub(r"\{[^}]+\}", "{}", path)
        for path, methods in api["paths"].items()
        for method, operation in methods.items()
    }
    roadmap = (root / "docs/10-development-roadmap.md").read_text("utf8")
    names = [
        name
        for line in roadmap.splitlines()
        if re.match(r"^\| [AB]\d \| \d+ ", line)
        for name in re.findall(chr(96) + r"(\w+)" + chr(96), line)
    ]
    assert len(names) == len(set(names)) == len(expected) == 69 and set(names) == set(expected)
    with tempfile.TemporaryDirectory(prefix="mvm-routes-") as folder:
        receipt = Path(folder) / "matched.txt"
        subprocess.run(
            [
                "dotnet",
                "test",
                "tests/MedProvenance.Integration.Tests",
                "--no-build",
                "-c",
                "Release",
                "--filter",
                "FullyQualifiedName~EndpointsMatchOpenApiOperations",
            ],
            cwd=root,
            env={
                **os.environ,
                "MVM_EXPECTED_ROUTES": json.dumps(expected),
                "MVM_ROUTE_RESULT": str(receipt),
            },
            check=True,
        )
        assert receipt.read_text(encoding="utf8") == str(len(expected)), "路由测试未执行到比对断言"
    print("路线图、OpenAPI、服务路由与授权元数据 69 项通过")


if __name__ == "__main__":
    check()
