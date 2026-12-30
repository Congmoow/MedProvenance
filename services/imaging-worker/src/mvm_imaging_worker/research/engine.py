"""受控的单次裁剪。镜像、程序和配置摘要均由调度方固定，不接受队列下发的指令。"""

from __future__ import annotations

import hashlib
import math
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from medprovenance_sdk import IntegrityMismatchError
from medprovenance_sdk.proof import canonical, hash_text, parse, require

MAX_BYTES = 16 * 1024 * 1024
REPOSITORY = "https://github.com/Congmoow/MedProvenance.git"


class ProcessingError(Exception):
    """只向上游传递固定的业务错误码。"""


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def digest(value: object) -> str:
    return sha(canonical(value))


def read_config(path: Path, expected: str) -> dict:
    try:
        with path.open("rb") as handle:
            data = handle.read(1025)
    except FileNotFoundError:
        raise ProcessingError("CONFIG_MISSING") from None
    if len(data) > 1024 or sha(data) != expected:
        raise ProcessingError("CONFIG_MISMATCH")
    try:
        config = parse(data)
        require(isinstance(config, dict) and canonical(config) == data)
        require(set(config) == {"operation", "seed", "size_xyz"})
        require(config["operation"] == "simpleitk-roi-v1")
        seed, size = config["seed"], config["size_xyz"]
        require(type(seed) is int and 0 <= seed < 2**32)
        require(isinstance(size, list) and len(size) == 3)
        require(all(type(n) is int and 1 <= n <= 256 for n in size))
    except (IntegrityMismatchError, UnicodeError, RecursionError):
        raise ProcessingError("CONFIG_INVALID") from None
    return config


@dataclass(frozen=True)
class Recipe:
    code_commit_id: str
    processor_sha256: str
    image_digest: str
    config_digest: str

    def __post_init__(self) -> None:
        require(re.fullmatch("[0-9a-f]{40}", self.code_commit_id) is not None)
        for value in (self.processor_sha256, self.image_digest, self.config_digest):
            hash_text(value)

    @property
    def environment(self) -> dict[str, str]:
        return {
            "platform": "linux/amd64",
            "python": "3.12.16",
            "simpleitk": "2.6.0",
            "itk_threads": "1",
            "processor_sha256": self.processor_sha256,
        }

    def crop(self, config: dict, data: bytes) -> bytes:
        require(digest(config) == self.config_digest)
        require(352 <= len(data) <= MAX_BYTES)
        frame = canonical({"config": config, "processor_sha256": self.processor_sha256})
        # 可执行文件来自受信的本地构建。无网络、无宿主挂载、无凭据，只在内存盘写入。
        command = [
            "docker",
            "run",
            "--rm",
            "-i",
            "--pull=never",
            "--platform=linux/amd64",
            "--network=none",
            "--log-driver=none",
            "--read-only",
            "--user=65534:65534",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--cpus=1",
            "--memory=512m",
            "--pids-limit=64",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,noexec,size=64m,mode=1777",
            "sha256:" + self.image_digest,
        ]
        try:
            proc = subprocess.run(
                command, input=frame + b"\n" + data, capture_output=True, timeout=90
            )
        except subprocess.TimeoutExpired:
            raise OSError("PROCESSOR_TIMEOUT") from None
        errors = {41: "NIFTI_INVALID", 42: "ROI_OUT_OF_BOUNDS", 43: "PROCESSOR_MISMATCH"}
        if proc.returncode in errors:
            raise ProcessingError(errors[proc.returncode])
        if proc.returncode:
            raise OSError("CONTAINER_UNAVAILABLE")
        expected = 352 + 2 * math.prod(config["size_xyz"])
        if not (len(proc.stdout) == expected <= MAX_BYTES):
            raise ProcessingError("RESULT_INVALID")
        return proc.stdout
