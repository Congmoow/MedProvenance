"""使用测试身份发出真实 HTTP 请求，用 OpenAPI 响应约束验收。"""

import json
import re
import subprocess
import sys
import uuid
from functools import lru_cache

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from live_stack import ROOT, request


@lru_cache
def contract():
    return yaml.safe_load((ROOT / "docs/contracts/openapi.yaml").read_text("utf8"))


@lru_cache
def validator(method, template, status):
    spec = contract()
    response = spec["paths"][template][method.lower()]["responses"][str(status)]
    schema = response["content"]["application/json"]["schema"]
    return Draft202012Validator(
        {"components": spec["components"], **schema}, format_checker=FormatChecker()
    )


class Client:
    def __init__(self, stack, user="steward-1", *, transport=request):
        self.stack = stack
        self.api = stack.api
        self.token = stack.login(user)["access_token"]
        self.transport = transport

    def send(self, path, body=None, *, method=None, status=200, key=None, mime=None):
        method = method or ("GET" if body is None else "POST")
        if method != "GET" and key is None:
            key = str(uuid.uuid4())
        result = self.transport(
            self.api, path, self.token, method=method, status=status, body=body, key=key, mime=mime
        )
        if status < 300:
            for template in contract()["paths"]:
                pattern = re.sub(r"\{[^}]+\}", r"[^/]+", template)
                if re.fullmatch(pattern, path.split("?")[0]):
                    errors = list(validator(method, template, status).iter_errors(result))
                    assert not errors, (template, errors[0].json_path, errors[0].validator)
                    return result
            raise AssertionError("未约定的接口")
        assert result["code"] and uuid.UUID(result["request_id"])
        return result

    def new_dataset(self, real=False):
        ds = self.send("/datasets", {"name": str(uuid.uuid4()), "data_type": "MIXED"}, status=201)
        prefix = "/datasets/" + ds["id"]
        profile = "tcia-idc-ps315-v1" if real else "synthetic-test"
        subject = self.send(prefix + "/subjects", {"deidentification_profile": profile}, status=201)
        return prefix, subject

    def upload(self, prefix, data, subject=None, *, role="image", key=None, status=201, **extra):
        boundary = "mvm" + uuid.uuid4().hex
        fields = {}
        if subject is not None:
            fields.update(
                subject_id=subject["id"],
                object_type=role.upper(),
                role=role,
                relative_path=str(uuid.uuid4()) + ".dcm",
                stable_key=str(uuid.uuid4()),
            )
        fields.update(extra)
        parts = []
        for name, value in fields.items():
            parts.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n'.encode()
            )
            if isinstance(value, dict):
                parts.append(b"Content-Type: application/json\r\n")
                value = json.dumps(value)
            parts.append(f"\r\n{value}\r\n".encode())
        parts += [
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="image.bin"'
            "\r\nContent-Type: application/octet-stream\r\n\r\n".encode(),
            data,
            f"\r\n--{boundary}--\r\n".encode(),
        ]
        return self.send(
            prefix + ("/objects" if subject else "/files"),
            b"".join(parts),
            key=key,
            mime="multipart/form-data; boundary=" + boundary,
            status=status,
        )


def synthetic(stack):
    images = stack.temp / "images"
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-X",
            "utf8",
            "docs/contracts/validation/generate_imaging.py",
            "--output",
            str(images),
            "--count",
            "2",
            "--side",
            "16",
            "--seed",
            "20261111",
        ],
        cwd=ROOT,
        check=True,
        stdout=subprocess.DEVNULL,
    )
    return images
