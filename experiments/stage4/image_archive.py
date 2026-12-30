"""仅接受单个无标签的 Linux OCI 镜像。逐层核对归档，避免 Docker 本地缓存掩盖缺件。"""

from __future__ import annotations

import hashlib
import io
import json
import tarfile
from pathlib import Path

from medprovenance_sdk.proof import hash_text, require
from mvm_imaging_worker.research.engine import sha


def check_image(archive: Path, image_digest: str, expected: str | None = None) -> bytes:
    require(0 < archive.stat().st_size < 600 * 1024**2 and not archive.is_symlink())
    data = archive.read_bytes()
    if expected is not None:
        require(sha(data) == hash_text(expected))
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tar:
            _check_index(tar, "sha256:" + hash_text(image_digest))
    except tarfile.TarError:
        raise ValueError("镜像归档损坏") from None
    return data


def _check_index(tar: tarfile.TarFile, expected: str) -> None:
    files: dict[str, tarfile.TarInfo] = {}
    for item in tar:
        if item.isdir() and item.name in {"blobs", "blobs/sha256"}:
            continue
        require(item.isfile() and item.name not in files)
        files[item.name] = item

    def small(name: str):
        info = files.pop(name)
        require(info.size < 1024 * 1024)
        stream = tar.extractfile(info)
        if stream is None:
            raise ValueError("镜像索引缺失")
        with stream:
            return json.load(stream)

    def verify_blob(description: dict) -> str:
        algorithm, checksum = description["digest"].split(":")
        require(algorithm == "sha256")
        name = "blobs/sha256/" + hash_text(checksum)
        require(name in files)
        info = files[name]
        require(info.size == description["size"])
        h = hashlib.sha256()
        stream = tar.extractfile(info)
        if stream is None:
            raise ValueError("镜像层缺失")
        with stream:
            while block := stream.read(1024 * 1024):
                h.update(block)
        require(h.hexdigest() == checksum)
        return name

    require(small("oci-layout")["imageLayoutVersion"] == "1.0.0")
    (descriptor,) = small("index.json")["manifests"]
    require(descriptor["digest"] == expected)
    require("org.opencontainers.image.ref.name" not in descriptor.get("annotations", {}))
    manifest = small(verify_blob(descriptor))
    config = verify_blob(manifest["config"])
    layers = [verify_blob(layer) for layer in manifest["layers"]]
    (legacy,) = small("manifest.json")
    require(
        not legacy.get("RepoTags") and legacy["Config"] == config and legacy["Layers"] == layers
    )
    cfg = small(config)
    require(cfg["os"] == "linux" and cfg["architecture"] == "amd64")
    require(cfg["config"]["User"] == "65534:65534")
    require(cfg["config"]["Entrypoint"] == ["python", "-I", "-B", "/processor/crop.py"])
    require(not cfg["config"].get("Volumes") and not cfg["config"].get("Cmd"))
    require(bool(layers) and set(files) == set(layers))
