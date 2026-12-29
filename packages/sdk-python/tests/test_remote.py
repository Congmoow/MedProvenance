"""固定载荷、两层证明和客户端取件边界。"""

import hashlib
import json
import os
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from medprovenance_sdk import AuthorizedDataset, IntegrityMismatchError, Member, SnapshotPin
from medprovenance_sdk.proof import canonical, parse, verify_case, verify_proof
from medprovenance_sdk.remote import _Endpoint

FIXTURES = Path(__file__).resolve().parents[3] / "docs/fixtures/archive-v4"


def vectors(name):
    return json.loads((FIXTURES / (name + "-test-vectors.json")).read_bytes())["vectors"]


@pytest.mark.parametrize("mode", ["managed", "native"])
def test_frozen_and_altered_proofs(monkeypatch, mode):
    if mode == "native" and not os.environ.get("MVM_HASH_LIBRARY"):
        pytest.skip("原生库由 Stage 2 构建")
    monkeypatch.setenv("MVM_HASH_ENGINE", mode)
    for group, manifest in zip(vectors("merkle-v2"), vectors("manifest-v4"), strict=True):
        root = group["expected_merkle_root"]
        for proof in group["inclusion_proofs"]:
            member = Member(**proof["entry"])
            verify_proof(member, proof, root)
            raw = canonical(manifest["case_shard_objects"][member.case_id])
            verify_case(raw, proof["case_shard_ref"], [member])
            with pytest.raises(IntegrityMismatchError):
                verify_case(raw + b" ", proof["case_shard_ref"], [member])
            for item in (
                "case_id",
                "leaf_index",
                "case_leaf_count",
                "shard_index",
                "shard_leaf_hash",
            ):
                with pytest.raises(IntegrityMismatchError):
                    verify_proof(member, {**proof, item: -1}, root)
            for field in ("case_siblings", "dataset_siblings"):
                if proof[field]:
                    altered = deepcopy(proof)
                    altered[field][0]["hash"] = "0" * 64
                    with pytest.raises(IntegrityMismatchError):
                        verify_proof(member, altered, root)


def test_transport_rejects_unknown_destinations_and_ambiguous_json():
    for host in ["http://repo.example", "https://user:pass@host", "https://host/?x=1"]:
        with pytest.raises(ValueError):
            _Endpoint(host, lambda: "unused")
    with pytest.raises(ValueError):
        _Endpoint("https://host", lambda: "unused", local=True)
    api = _Endpoint("https://host/api/v1/", lambda: "unused")
    for link in [
        "https://outside.invalid",
        "/api/v1/downloads/../secret",
        "//outside.invalid/path",
    ]:
        with pytest.raises(IntegrityMismatchError):
            api.download(link)
    for invalid in (b'{"x":1,"x":2}', b"[1.5]", b"NaN", b"\xff"):
        with pytest.raises(IntegrityMismatchError):
            parse(invalid)


def test_pagination_membership_and_cache_integrity(monkeypatch):
    version = vectors("manifest-v4")[1]
    obj = version["manifest_object"]
    pin = SnapshotPin(
        obj["dataset_id"],
        obj["commit_id"],
        version["expected_manifest_digest"],
        version["expected_merkle_root"],
    )
    entries = sorted(
        [p["entry"] for p in vectors("merkle-v2")[1]["inclusion_proofs"]],
        key=lambda e: e["object_id"],
    )
    subset = hashlib.sha256(
        canonical(
            dict(
                subset_manifest_schema_version="1.0",
                dataset_id=pin.dataset_id,
                dataset_commit_id=pin.commit_id,
                dataset_manifest_digest=pin.manifest_digest,
                canonicalization_scheme="RFC8785-JCS",
                entries=entries,
            )
        )
    ).hexdigest()
    calls = []
    history = {"shift": False, "duplicate": False, "revoked": False}

    def request(self, path, body=None, **kw):
        calls.append(path)
        if history["revoked"]:
            raise PermissionError()
        if "views:resolve" in path:
            start = int(parse_qs(urlsplit(path).query).get("cursor", ["0"])[0])
            current = 0 if history["duplicate"] else start
            change = history["shift"] and start > 0
            last = start == len(entries) - 1
            return canonical(
                {
                    **asdict(pin),
                    "subset_manifest_digest": "a" * 64 if change else subset,
                    "matched_object_count": len(entries),
                    "has_more": not last,
                    "next_cursor": None if last else str(start + 1),
                    "entries": [{**entries[current], "content_status": "READY"}],
                }
            ), {}
        if "proofs/merkle" in path:
            proof = next(
                v
                for v in vectors("merkle-v2")[1]["inclusion_proofs"]
                if v["object_id"] == entries[0]["object_id"]
            )
            return canonical(
                {
                    **asdict(pin),
                    "merkle_schema_version": "2.0",
                    "case_shard_count": proof["case_shard_count"],
                    "has_more": False,
                    "proofs": [proof],
                }
            ), {}
        assert path == "/cache/v1/read"
        return bytes(body["size_bytes"]), {"x-mvm-cache": "LOCAL", "x-mvm-alerts": "0"}

    monkeypatch.setattr(_Endpoint, "request", request)

    def dataset(expected=subset):
        return AuthorizedDataset(
            "https://host/api/v1/",
            lambda: "unused",
            pin,
            cache_url="http://127.0.0.1:8096",
            page_size=1,
            expected_subset_digest=expected,
        )

    ds = dataset()
    assert len(ds) == len(entries) == len(calls)
    assert all("views:resolve" in call for call in calls)
    with pytest.raises(IntegrityMismatchError):
        _ = ds[0]
    history["revoked"] = True
    with pytest.raises(PermissionError):
        _ = ds[0]
    history["revoked"] = False
    with pytest.raises(IntegrityMismatchError):
        dataset("0" * 64)
    for case in ("shift", "duplicate"):
        history[case] = True
        with pytest.raises(IntegrityMismatchError):
            dataset()
        history[case] = False
