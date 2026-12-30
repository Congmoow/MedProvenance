"""独立检查授权下载的自包含 ZIP。只保留耗时和字节数，禁止把下载票据写入结果。"""

import hashlib
import io
import urllib.request
import zipfile

import orjson
from common import require, wall


def reachable(archive, descriptor, commit, available):
    expected = set()
    child_id, digest = commit["id"], commit["manifest_digest"]
    require(descriptor["nodes"], "证据包缺少版本节点")
    for node in reversed(descriptor["nodes"]):
        require(
            node["commit_id"] == child_id and node["manifest_digest"] == digest,
            "父链引用与证据描述不符",
        )
        key = "objects/" + digest
        require(key in available and key not in expected, "清单缺失或父链重复")
        manifest = orjson.loads(archive.read(key))
        require(
            manifest["dataset_id"] == commit["dataset_id"]
            and manifest["commit_id"] == child_id
            and manifest["manifest_schema_version"] == "4.0"
            and manifest["merkle_schema_version"] == "2.0"
            and manifest["changeset_digest"] == node["changeset_digest"]
            and manifest["parent_commit_id"] == node["parent_commit_id"]
            and manifest["parent_manifest_digest"] == node["parent_manifest_digest"],
            "节点身份或变更集引用错误",
        )
        expected.add(key)
        expected.add("objects/" + manifest["changeset_digest"])
        expected.update("objects/" + ref["case_manifest_digest"] for ref in manifest["case_shards"])
        child_id, digest = manifest["parent_commit_id"], manifest["parent_manifest_digest"]
    require(child_id is None and digest is None, "历史未回溯到根")
    return expected


def inspect_zip(data, expected, commit, objects):
    start = wall()
    required = {"objects/" + o["sha256"]: o["size_bytes"] for o in objects}
    require(len(required) == len(objects), "依赖列表含重复对象")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = archive.namelist()
        require(
            len(names) == len(set(names)) and set(names) == set(required) | {"bundle.json"},
            "证据包成员集合不符",
        )
        raw = archive.read("bundle.json")
        require(hashlib.sha256(raw).hexdigest() == expected, "证据描述摘要错误")
        descriptor = orjson.loads(raw)
        require(
            descriptor["dataset_commit_id"] == commit["id"]
            and descriptor["dataset_id"] == commit["dataset_id"]
            and descriptor["manifest_digest"] == commit["manifest_digest"],
            "证据版本不一致",
        )
        for name, size in required.items():
            require(archive.getinfo(name).file_size == size, "依赖原文大小不符")
            with archive.open(name) as item:
                require(
                    hashlib.file_digest(item, "sha256").hexdigest() == name.split("/")[-1],
                    "依赖原文摘要不符",
                )
        require(
            reachable(archive, descriptor, commit, required) == set(required),
            "依据清单推导的依赖与取回对象不同",
        )
    return dict(
        descriptor_bytes=len(raw),
        payload_bytes=sum(required.values()),
        zip_bytes=len(data),
        zip_objects=len(required),
        zip_check_ns=wall() - start,
        archive_nodes=len(descriptor["nodes"]),
    )


def archive(c, path, commit, expected, *, timeout=600):
    def request(relative):
        req = urllib.request.Request(
            c.stack.origin + relative, headers={"Authorization": "Bearer " + c.token}
        )
        with urllib.request.urlopen(req, timeout=timeout) as response:
            require(
                response.geturl() == req.full_url and response.status == 200, "授权下载状态错误"
            )
            return response.read()

    c.token = c.stack.login("steward-1")["access_token"]
    start = wall()
    description = orjson.loads(request("/api/v1" + path + "/evidence/" + expected))
    ready = wall()
    url = description["bundle_download_url"]
    require(
        description["evidence_bundle_digest"] == expected and url.startswith("/api/v1/downloads/"),
        "授权取件地址无效",
    )
    raw = request(url)
    downloaded = wall()
    return dict(
        zip_resolve_ns=ready - start,
        zip_download_ns=downloaded - ready,
        **inspect_zip(raw, expected, commit, description["objects"]),
    )
