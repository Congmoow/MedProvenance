"""证据包与服务端列表同时缺件时，必须从固定清单检出不完整的依赖。"""

import hashlib
import io
import sys
import zipfile
from pathlib import Path

import orjson
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bundle_check import inspect_zip  # noqa: E402


def archive(*, omit=False, modify=False, disconnected=False):
    objects = {}

    def store(data):
        sha = hashlib.sha256(data).hexdigest()
        objects[sha] = data
        return sha

    changeset = store(b"changes")
    part = store(b"case")
    detail = dict(
        dataset_id="sample",
        commit_id="target",
        parent_commit_id=None,
        parent_manifest_digest=None,
        changeset_digest=changeset,
        manifest_schema_version="4.0",
        merkle_schema_version="2.0",
        case_shards=[dict(case_manifest_digest=part)],
    )
    if disconnected:
        detail.update(parent_commit_id="parent", parent_manifest_digest="0" * 64)
    digest = store(orjson.dumps(detail))
    commit = dict(id="target", dataset_id="sample", manifest_digest=digest)
    node = dict(
        commit_id="target",
        manifest_digest=digest,
        changeset_digest=changeset,
        parent_commit_id=detail["parent_commit_id"],
        parent_manifest_digest=detail["parent_manifest_digest"],
    )
    descriptor = orjson.dumps(
        dict(dataset_commit_id="target", dataset_id="sample", manifest_digest=digest, nodes=[node])
    )
    if omit:
        del objects[part]
    if modify:
        objects[changeset] = b"Changed"
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as output:
        output.writestr("bundle.json", descriptor)
        for key, data in objects.items():
            output.writestr("objects/" + key, data)
    return (
        payload.getvalue(),
        hashlib.sha256(descriptor).hexdigest(),
        commit,
        [dict(sha256=key, size_bytes=len(data)) for key, data in objects.items()],
    )


def test_dependency_closure_requires_all_referenced_originals():
    assert inspect_zip(*archive())["zip_objects"] == 3
    with pytest.raises(ValueError, match="依赖与取回对象不同"):
        inspect_zip(*archive(omit=True))
    with pytest.raises(ValueError, match="摘要不符"):
        inspect_zip(*archive(modify=True))
    with pytest.raises(ValueError, match="历史未回溯到根"):
        inspect_zip(*archive(disconnected=True))
