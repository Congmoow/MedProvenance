"""默认使用合成数据。--lidc 额外使用仅本地的 77 对文件检查两库授权。"""

import hashlib
import http.client
import io
import json
import struct
import sys
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

import pydicom

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_client import Client, synthetic  # noqa: E402
from live_stack import ROOT, Stack  # noqa: E402


def verify(stack):
    client = Client(stack)
    images = synthetic(stack)
    blob = (images / "image-000000.dcm").read_bytes()
    nifti = (images / "image-000000.nii").read_bytes()
    left, subject = client.new_dataset()
    right, subject2 = client.new_dataset()
    assert client.send(left + "/subjects")["items"] == [subject]
    client.upload(left, blob, subject2, status=404)
    client.upload(left, blob, subject, status=422, format="NIfTI")
    client.upload(left, b"", subject, status=422)
    client.upload(left, blob, subject, status=422, metadata_snapshot={"semantic": {"Rows": 999}})
    sample = pydicom.dcmread(io.BytesIO(blob))
    sample.PatientBirthDate = "19900101"
    changed = io.BytesIO()
    sample.save_as(changed, enforce_file_format=True)
    client.upload(left, changed.getvalue(), subject, status=422)
    info = client.upload(left, nifti)
    assert info["semantic_metadata"]["dimensions"] == [16, 16, 1]
    assert info["format"] == "NIfTI"
    created = client.upload(left, blob, subject, key="first", relative_path="a.dcm", stable_key="a")
    assert created == client.upload(
        left, blob, subject, key="first", relative_path="a.dcm", stable_key="a"
    )
    assert uuid.UUID(created["object_id"]).version == 7
    assert created["state"]["case_id"] == subject["subject_code"]
    assert created["state"]["metadata_snapshot"]["semantic"]["Rows"] == 16
    assert "SYNTHETIC" not in json.dumps(created)
    candidates = [{"sha256": created["sha256"], "size_bytes": len(blob)}]
    result = client.send(left + "/files/preflight", {"files": candidates})
    assert len(result["existing_in_dataset"]) == 1
    assert client.send(right + "/files/preflight", {"files": candidates})["missing_in_dataset"] == [
        created["sha256"]
    ]
    client.send(left + "/files/preflight", {"files": candidates * 1001}, status=422)
    fields = {
        "subject_id": subject2["id"],
        "expected_sha256": created["sha256"],
        "file_object_id": created["file_object_id"],
        "role": "image",
        "object_type": "IMAGE",
        "relative_path": "c.dcm",
        "stable_key": "c",
    }
    assert (
        client.send(right + "/objects:batch-register", {"items": [fields]}, status=422)["code"]
        == "FILE_NOT_IN_DATASET"
    )
    client.upload(right, blob)
    result = client.send(right + "/objects:batch-register", {"items": [fields]}, status=201)
    assert result["items"][0]["file_object_id"] == created["file_object_id"]
    assert result["items"][0]["object_id"] != created["object_id"]
    stack.db.execute(
        "UPDATE file_objects SET content_status='QUARANTINED' WHERE id=%s",
        (created["file_object_id"],),
    )
    assert (
        client.send(right + "/objects:batch-register", {"items": [fields]}, status=409)["code"]
        == "FILE_QUARANTINED"
    )
    assert (
        client.send(right + "/files/preflight", {"files": candidates})["existing_in_dataset"] == []
    )
    print("合成影像、拒绝例、重复上传、跨库授权与隔离门禁通过", flush=True)


def large_file(stack):
    # 在内存中只保留一个块。构造 512 MiB 的合法单文件 NIfTI，尾部预留对齐填充。
    client = Client(stack)
    prefix, _ = client.new_dataset()
    header = bytearray(352)
    struct.pack_into("<i", header, 0, 348)
    struct.pack_into("<8h", header, 40, 3, 512, 512, 1023, 1, 1, 1, 1)
    struct.pack_into("<2h", header, 70, 4, 16)
    struct.pack_into("<8f", header, 76, *([1] * 8))
    struct.pack_into("<f", header, 108, 352)
    header[344:348] = b"n+1\0"
    origin = urlsplit(stack.origin)
    length = 512 * 1024**2
    preamble = (
        b'--boundary\r\nContent-Disposition: form-data; name="file"; '
        b'filename="volume.nii"\r\nContent-Type: application/octet-stream\r\n\r\n'
    )
    trailer = b"\r\n--boundary--\r\n"
    connection = http.client.HTTPConnection(origin.hostname, origin.port, timeout=180)
    try:
        connection.putrequest("POST", "/api/v1" + prefix + "/files")
        connection.putheader("Authorization", "Bearer " + client.token)
        connection.putheader("Idempotency-Key", str(uuid.uuid4()))
        connection.putheader("Content-Type", "multipart/form-data; boundary=boundary")
        connection.putheader("Content-Length", str(length + len(preamble) + len(trailer)))
        connection.endheaders()
        connection.send(preamble)
        connection.send(header)
        digest = hashlib.sha256(header)
        block = bytes(1024**2)
        remaining = length - len(header)
        while remaining:
            piece = block[:remaining]
            connection.send(piece)
            digest.update(piece)
            remaining -= len(piece)
        connection.send(trailer)
        response = connection.getresponse()
        actual = json.loads(response.read())
        assert response.status == 201, (response.status, actual.get("code"))
        assert actual["size_bytes"] == length and actual["sha256"] == digest.hexdigest()
        print("512 MiB 流式上传与对象存储读回一致", flush=True)
    finally:
        connection.close()


def inputs():
    smoke, full = (ROOT / "datasets" / ("lidc-idri-" + k) for k in ("smoke", "subset"))

    def records(folder):
        data = json.loads((folder / "SOURCE_MANIFEST.json").read_text("utf-8-sig"))
        return {
            v["sha256"]: (folder / v["rel_path"], v["modality"])
            for v in data["files"]
            if v["rel_path"].lower().endswith(".dcm")
        }

    a, b = records(smoke), records(full)
    assert len(a) == 77 and a.keys() <= b.keys()
    return a, {k: b[k] for k in a}


def lidc(stack, pairs):
    client = Client(stack)
    left, a = client.new_dataset(True)
    right, b = client.new_dataset(True)
    candidates = [{"sha256": k, "size_bytes": p.stat().st_size} for k, (p, _) in pairs[0].items()]

    def ingest(prefix, subject, sources):
        before = client.send(prefix + "/files/preflight", {"files": candidates})
        assert not before["existing_in_dataset"] and len(before["missing_in_dataset"]) == 77

        targets = {}

        def one(item):
            expected, (path, modality) = item
            data = path.read_bytes()
            assert hashlib.sha256(data).hexdigest() == expected
            role = {"SEG": "annotation", "SR": "metadata"}.get(modality, "image")
            hdr = pydicom.dcmread(io.BytesIO(data), stop_before_pixels=True)
            fields = {}
            if modality == "SEG":
                references = {
                    e.value for e in hdr.iterall() if e.keyword == "ReferencedSOPInstanceUID"
                }
                fields["metadata_snapshot"] = {
                    "annotation_targets": sorted(
                        [targets[uid] for uid in references], key=lambda t: t["object_id"]
                    )
                }
            result = client.upload(prefix, data, subject, role=role, **fields)
            assert result["sha256"] == expected
            if modality == "CT":
                semantic = result["state"]["metadata_snapshot"]["semantic"]
                encoded = json.dumps(semantic, sort_keys=True, separators=(",", ":")).encode()
                targets[hdr.SOPInstanceUID] = {
                    "object_id": result["object_id"],
                    "file_sha256": expected,
                    "semantic_metadata_digest": hashlib.sha256(encoded).hexdigest(),
                }
            return modality

        with ThreadPoolExecutor(6) as pool:
            counts = Counter(pool.map(one, [x for x in sources.items() if x[1][1] == "CT"]))
            counts.update(pool.map(one, [x for x in sources.items() if x[1][1] != "CT"]))
            print("本库导入", counts, flush=True)
        after = client.send(prefix + "/files/preflight", {"files": candidates})
        assert not after["missing_in_dataset"] and len(after["existing_in_dataset"]) == 77

    ingest(left, a, pairs[0])
    ingest(right, b, pairs[1])
    counts = stack.db.execute(
        """SELECT count(DISTINCT file_object_id),count(*)
      FROM dataset_file_objects WHERE dataset_id IN (%s,%s)""",
        (left.split("/")[-1], right.split("/")[-1]),
    ).fetchone()
    assert counts == (77, 154)
    print("LIDC 两库各 77 份，首次命中 0，物理对象 77，授权绑定 154", flush=True)


if __name__ == "__main__":
    with Stack() as resources:
        samples = inputs() if "--lidc" in sys.argv else None
        if samples:
            reports = [k for k, (_, m) in samples[0].items() if m == "SR"]
            assert len(reports) == 6
            for i, digest in enumerate(reports):
                resources.appenv[f"Imports__ApprovedTestReports__{i}"] = digest
        resources.start()
        verify(resources)
        if samples:
            lidc(resources, samples)
        if "--large" in sys.argv:
            large_file(resources)
    print("A3 影像 API PASS")
