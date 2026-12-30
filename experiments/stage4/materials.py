"""从已提交的处理器和校验过的 wheel 构建镜像。归档限本机合成实验使用。"""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from medprovenance_sdk.proof import canonical, hash_text, parse, require
from mvm_imaging_worker.research.engine import Recipe, digest, sha

ROOT = Path(__file__).resolve().parents[2]
SOURCE = "services/imaging-worker/research-image/"
WHEEL = "simpleitk-2.6.0-cp311-abi3-manylinux_2_28_x86_64.whl"
WHEEL_DIGEST = "9cd4485eaabe39eee720ad2b189236fbd97ff5328013543ccdd0401704a42929"
FILES = ("input.nii", "config.json", "crop.py", "Dockerfile", "image.tar")
CONFIG = {"operation": "simpleitk-roi-v1", "seed": 20261230, "size_xyz": [24, 18, 12]}


def command(*args: str, timeout: int = 120) -> bytes:
    return subprocess.check_output(args, cwd=ROOT, timeout=timeout)


def material_hashes(folder: Path) -> dict[str, str]:
    hashes = {}
    for name in FILES:
        path = folder / name
        require(path.is_file() and not path.is_symlink())
        result = hashlib.sha256()
        with path.open("rb") as data:
            while chunk := data.read(1024 * 1024):
                result.update(chunk)
        hashes[name] = result.hexdigest()
    return hashes


def image_identity(reference: str) -> str:
    line = command(
        "docker", "image", "inspect", "--format", "{{.Id}} {{.Os}}/{{.Architecture}}", reference
    )
    image, platform = line.decode("ascii").strip().split()
    require(platform == "linux/amd64" and image.startswith("sha256:"))
    return hash_text(image.removeprefix("sha256:"))


def prepare(folder: Path, wheel: Path) -> Recipe:
    folder = folder.resolve()
    require(not folder.is_relative_to(ROOT) and not folder.exists())
    require(not command("git", "status", "--porcelain"))
    revision = command("git", "rev-parse", "--verify", "HEAD").decode("ascii").strip()
    require(wheel.name == WHEEL and wheel.stat().st_size == 51891681)
    package = wheel.read_bytes()
    require(sha(package) == WHEEL_DIGEST)
    folder.mkdir(mode=0o700)
    with TemporaryDirectory(dir=folder) as scratch:
        context = Path(scratch)
        (context / WHEEL).write_bytes(package)
        for name in ("crop.py", "Dockerfile"):
            data = command("git", "show", revision + ":" + SOURCE + name)
            (context / name).write_bytes(data)
            (folder / name).write_bytes(data)
        # 上下文只有三个文件。构建参数、宿主目录、工作区和访问凭据均不注入镜像。
        result = (
            command(
                "docker",
                "build",
                "--quiet",
                "--pull=false",
                "--network=none",
                "--platform=linux/amd64",
                "--provenance=false",
                "--sbom=false",
                str(context),
                timeout=300,
            )
            .decode("ascii")
            .strip()
        )
    require(result.startswith("sha256:"))
    image = image_identity("sha256:" + hash_text(result[7:]))
    command(
        "docker",
        "image",
        "save",
        "--output",
        str(folder / "image.tar"),
        "sha256:" + image,
        timeout=300,
    )
    (folder / "config.json").write_bytes(canonical(CONFIG))
    return Recipe(revision, sha((folder / "crop.py").read_bytes()), image, digest(CONFIG))


def seal(folder: Path, payload: dict) -> str:
    data = canonical(
        {"schema": "mvm-synthetic-crop-v1", "files": material_hashes(folder), **payload}
    )
    with (folder / "receipt.json").open("xb") as output:
        output.write(data)
    return sha(data)


def open_bundle(folder: Path, expected: str) -> dict:
    # 期望摘要来自独立保存的实验回执，不能通过同时读取目录内的摘要文件完成自证。
    receipt = folder / "receipt.json"
    require(receipt.stat().st_size <= 1024 * 1024 and not receipt.is_symlink())
    data = receipt.read_bytes()
    require(sha(data) == hash_text(expected))
    record = parse(data)
    require(canonical(record) == data and record["schema"] == "mvm-synthetic-crop-v1")
    require(material_hashes(folder) == record["files"])
    recipe = Recipe(**record["recipe"])
    require(record["files"]["crop.py"] == recipe.processor_sha256)
    require(record["files"]["config.json"] == recipe.config_digest)
    require(record["files"]["input.nii"] == record["input_state"]["sha256"])
    for name in ("crop.py", "Dockerfile"):
        committed = command("git", "show", recipe.code_commit_id + ":" + SOURCE + name)
        require(sha(committed) == record["files"][name])
    return record


def restore_image(folder: Path, image_digest: str, expected: str) -> None:
    """重新验证即将导入的同一组字节，禁止使用未固定的镜像名。"""
    archive = folder / "image.tar"
    require(0 < archive.stat().st_size < 600 * 1024**2)
    data = archive.read_bytes()
    require(sha(data) == hash_text(expected))
    subprocess.run(
        ["docker", "image", "load", "--quiet"],
        input=data,
        check=True,
        stdout=subprocess.DEVNULL,
        timeout=300,
    )
    require(image_identity("sha256:" + hash_text(image_digest)) == image_digest)
