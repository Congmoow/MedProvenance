"""准备项目固定的 Besu 24.12.2 Java 发行文件。只从已核对的公开 OCI 层读取 JAR。"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import require, scratch  # noqa: E402

BASE = "https://mirror.gcr.io/v2/hyperledger/besu"
MANIFEST = "28c7ce8001146c1668da093423bf62adf5218e151057070960ea4fed0404efd4"
LAYER = "1ae1143cd8e14111f7f9698b5f1e05c54de94e452b5455a60d5e793b5b2392ff"


def acquire(path, endpoint, digest):
    if not path.exists():
        req = urllib.request.Request(
            BASE + "/" + endpoint + "/sha256:" + digest,
            headers={
                "Accept": "application/vnd.docker.distribution.manifest.v2+json"
                if endpoint == "manifests"
                else "*/*"
            },
        )
        with tempfile.TemporaryDirectory(dir=path.parent) as work:
            stage = Path(work) / "download"
            with urllib.request.urlopen(req, timeout=240) as response, stage.open("xb") as dst:
                require(
                    response.status == 200 and response.url.startswith("https://"), "下载协议错误"
                )
                shutil.copyfileobj(response, dst, 1 << 20)
            with stage.open("rb") as handle:
                require(hashlib.file_digest(handle, "sha256").hexdigest() == digest, "包摘要不匹配")
            stage.rename(path)
    with path.open("rb") as handle:
        require(hashlib.file_digest(handle, "sha256").hexdigest() == digest, "缓存包摘要不匹配")


def prepare(base):
    manifest = base / "besu-image.json"
    layer = base / (LAYER + ".tar.gz")
    acquire(manifest, "manifests", MANIFEST)
    descriptor = json.loads(manifest.read_bytes())
    item = next(v for v in descriptor["layers"] if v["digest"] == "sha256:" + LAYER)
    acquire(layer, "blobs", LAYER)
    require(layer.stat().st_size == item["size"], "OCI 层大小异常")
    root = base / "besu-24.12.2"
    with tempfile.TemporaryDirectory(dir=base) as work:
        target = Path(work) / "besu" / "lib"
        target.mkdir(parents=True)
        with tarfile.open(layer, "r:gz") as src:
            for member in src:
                name = PurePosixPath(member.name)
                if name.parent != PurePosixPath("opt/besu/lib") or name.suffix != ".jar":
                    continue
                require(
                    member.isfile() and "\\" not in name.name and ":" not in name.name,
                    "发行文件路径无效",
                )
                with src.extractfile(member) as f, (target / name.name).open("xb") as sink:
                    shutil.copyfileobj(f, sink, 1 << 20)
        require(
            (target / "besu-24.12.2.jar").is_file() and len(list(target.glob("*.jar"))) == 277,
            "发行文件不全",
        )
        if root.exists():

            def files(folder):
                return {
                    p.name: hashlib.sha256(p.read_bytes()).digest()
                    for p in folder.iterdir()
                    if p.is_file()
                }

            require(files(root / "lib") == files(target), "目标已有不同文件")
        else:
            target.parent.rename(root)
    print("Besu 24.12.2 发行文件核对通过", LAYER)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tools", type=Path, required=True)
    prepare(scratch(parser.parse_args().tools))
