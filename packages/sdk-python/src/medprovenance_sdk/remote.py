"""固定 Commit 的授权惰性读取。凭据与临时下载地址不会保存到数据集条目。"""

from __future__ import annotations

import hashlib
import http.client
import re
import time
import uuid
from collections import defaultdict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlencode, urlsplit

from .dataset import IntegrityMismatchError
from .native import configured_engine
from .proof import (
    Member,
    canonical,
    hash_text,
    identifier,
    parse,
    require,
    verify_case,
    verify_proof,
)

TokenSource = Callable[[], str]


@dataclass(frozen=True)
class SnapshotPin:
    dataset_id: str
    commit_id: str
    manifest_digest: str
    merkle_root: str

    def __post_init__(self) -> None:
        identifier(self.dataset_id)
        identifier(self.commit_id)
        hash_text(self.manifest_digest)
        hash_text(self.merkle_root)

    def check(self, result: dict, *, root: bool = True) -> None:
        require(result["dataset_id"] == self.dataset_id and result["commit_id"] == self.commit_id)
        require(result["manifest_digest"] == self.manifest_digest)
        if root:
            require(result["merkle_root"] == self.merkle_root)


@dataclass(frozen=True)
class ReadStats:
    source: str
    proof_bytes: int
    sibling_bytes: int
    shard_bytes: int
    file_bytes: int
    alerts: int
    elapsed_ns: int


class _Endpoint:
    def __init__(self, base: str, token: TokenSource, *, local: bool = False, timeout: float = 120):
        address = urlsplit(base)
        loopback = address.hostname in {"127.0.0.1", "::1", "localhost"}
        if (
            not address.hostname
            or address.username is not None
            or address.password is not None
            or address.query
            or address.fragment
            or "\\" in base
            or (local and not loopback)
            or not (address.scheme == "https" or (address.scheme == "http" and loopback))
        ):
            raise ValueError("缓存须使用回环地址，远程 API 须使用无凭据的 HTTPS 地址")
        self._client = (
            http.client.HTTPSConnection if address.scheme == "https" else http.client.HTTPConnection
        )
        self._host, self._port = address.hostname, address.port
        self._prefix = address.path.rstrip("/")
        self._token = token
        self._timeout = timeout

    @contextmanager
    def exchange(
        self, path: str, body: dict | None, key: str | None
    ) -> Iterator[http.client.HTTPResponse]:
        token = self._token()
        if not token or any(ch.isspace() for ch in token):
            raise PermissionError("未取得有效访问凭据")
        headers = {"Authorization": "Bearer " + token, "Accept-Encoding": "identity"}
        if body is not None:
            headers.update(
                {"Content-Type": "application/json", "Idempotency-Key": key or str(uuid.uuid4())}
            )
        connection = self._client(self._host, self._port, timeout=self._timeout)
        try:
            connection.request(
                "GET" if body is None else "POST",
                self._prefix + path,
                body=None if body is None else canonical(body),
                headers=headers,
            )
            with connection.getresponse() as response:
                yield response
        finally:
            connection.close()

    def request(
        self, path: str, body: dict | None = None, *, expected: int | None = None
    ) -> tuple[bytes, dict]:
        with self.exchange(path, body, None) as response:
            if response.status in (401, 403, 404):
                raise PermissionError(f"无权读取固定版本或对象不可见（HTTP {response.status}）")
            if response.status in (409, 422):
                raise IntegrityMismatchError(
                    f"版本不符、内容已隔离或请求无效（HTTP {response.status}）"
                )
            if response.status != 200:
                raise OSError(f"依赖未就绪或响应不可用（HTTP {response.status}）")
            # 不跟随重定向。数据面只接收完整响应，不接受部分字节。
            if expected is not None:
                if response.length is not None:
                    require(response.length == expected)
                data = response.read(expected + 1)
                require(len(data) == expected)
            else:
                data = response.read()
            return data, {k.lower(): v for k, v in response.getheaders()}

    def download(self, link: str, expected: int | None = None) -> bytes:
        if not re.fullmatch(r"/api/v1/downloads/[A-Za-z0-9_-]+", link):
            raise IntegrityMismatchError("下载地址未绑定到当前 API")
        return self.request(link.removeprefix("/api/v1"), expected=expected)[0]


class AuthorizedDataset:
    """未传入预期子集摘要时只做首次发现。复现实验请传入已冻结的摘要或调用 from_experiment。"""

    def __init__(
        self,
        api_url: str,
        token: TokenSource,
        pin: SnapshotPin,
        *,
        cache_url: str | None = None,
        filters: dict | None = None,
        expected_subset_digest: str | None = None,
        proof_mode: str = "object",
        page_size: int = 200,
        timeout: float = 120,
    ):
        if not api_url.rstrip("/").endswith("/api/v1"):
            raise ValueError("API 地址必须以 /api/v1 结尾")
        if proof_mode not in {"object", "case"} or not 1 <= page_size <= 200 or timeout <= 0:
            raise ValueError("请检查证明模式、分页大小与超时时间")
        self._api = _Endpoint(api_url, token, timeout=timeout)
        self._cache = (
            _Endpoint(cache_url, token, local=True, timeout=timeout) if cache_url else None
        )
        self._pin = pin
        self._path = f"/datasets/{pin.dataset_id}/commits/{pin.commit_id}"
        self._mode = proof_mode
        self._verified: set[Member] = set()
        self._by_case: dict[str, list[Member]] = defaultdict(list)
        selection = dict(filters or {})
        if selection.get("exclude_quarantined", True) is not True:
            raise ValueError("授权数据集不能包含隔离成员")
        selection["exclude_quarantined"] = True
        if expected_subset_digest is not None:
            hash_text(expected_subset_digest)
        self.view_bytes = 0
        self._members, self._subset = self._resolve(selection, page_size)
        if expected_subset_digest is not None:
            require(expected_subset_digest == self._subset)
        for entry in self._members:
            self._by_case[entry.case_id].append(entry)

    @classmethod
    def from_experiment(
        cls, api_url: str, token: TokenSource, frozen: dict, *, pin: SnapshotPin, **options: Any
    ) -> AuthorizedDataset:
        require(
            frozen["dataset_id"] == pin.dataset_id and frozen["dataset_commit_id"] == pin.commit_id
        )
        require(
            frozen["dataset_manifest_digest"] == pin.manifest_digest
            and frozen["dataset_merkle_root"] == pin.merkle_root
        )
        keys = frozen["object_list"]
        require(isinstance(keys, list) and len(keys) == len(set(keys)))
        for key in keys:
            identifier(key)
        result = cls(
            api_url,
            token,
            pin,
            filters={"object_ids": keys},
            expected_subset_digest=hash_text(frozen["subset_manifest_digest"]),
            **options,
        )
        require(set(keys) == {member.object_id for member in result._members})
        require(set(frozen["case_list"]) == set(result._by_case))
        return result

    @property
    def pin(self) -> SnapshotPin:
        return self._pin

    @property
    def members(self) -> tuple[Member, ...]:
        return self._members

    @property
    def subset_manifest_digest(self) -> str:
        return self._subset

    def _resolve(self, filters: dict, page_size: int) -> tuple[tuple[Member, ...], str]:
        body = {
            "expected_manifest_digest": self.pin.manifest_digest,
            "filters": filters,
            "include_download_urls": False,
        }
        result: list[Member] = []
        cursor = None
        seen: set[str] = set()
        digest = None
        total = -1
        predicates = {
            key: set(filters[key])
            for key in ("case_ids", "object_ids", "formats", "roles")
            if key in filters
        }
        while True:
            query = {"limit": str(page_size)}
            if cursor:
                query["cursor"] = cursor
            payload, _ = self._api.request(self._path + "/views:resolve?" + urlencode(query), body)
            self.view_bytes += len(payload)
            page = parse(payload)
            self.pin.check(page)
            if digest is None:
                digest = hash_text(page["subset_manifest_digest"])
                total = page["matched_object_count"]
                require(type(total) is int and total >= 0)
            require(
                page["subset_manifest_digest"] == digest and page["matched_object_count"] == total
            )
            require(len(page["entries"]) <= page_size)
            for entry in page["entries"]:
                member = Member.from_view(entry)
                require(not result or member.object_id > result[-1].object_id)
                for name, allowed in predicates.items():
                    require(getattr(member, name[:-1]) in allowed)
                result.append(member)
            cursor = page["next_cursor"]
            require(bool(cursor) == page["has_more"])
            if not cursor:
                break
            require(
                isinstance(cursor, str)
                and cursor not in seen
                and bool(page["entries"])
                and len(result) < total
            )
            seen.add(cursor)
        require(len(result) == total)
        encoded = canonical(
            dict(
                subset_manifest_schema_version="1.0",
                dataset_id=self.pin.dataset_id,
                dataset_commit_id=self.pin.commit_id,
                dataset_manifest_digest=self.pin.manifest_digest,
                canonicalization_scheme="RFC8785-JCS",
                entries=[asdict(item) for item in result],
            )
        )
        require(hashlib.sha256(encoded).hexdigest() == digest)
        return tuple(result), digest

    def _check_member(self, member: Member) -> tuple[int, int, int]:
        if member in self._verified:
            return 0, 0, 0
        query = {
            "expected_manifest_digest": self.pin.manifest_digest,
            "object_id": member.object_id,
        }
        raw, _ = self._api.request(self._path + "/proofs/merkle?" + urlencode(query))
        bundle = parse(raw)
        self.pin.check(bundle)
        require(len(bundle["proofs"]) == 1 and bundle["has_more"] is False)
        proof = {
            **bundle["proofs"][0],
            "merkle_schema_version": bundle["merkle_schema_version"],
            "merkle_root": bundle["merkle_root"],
        }
        require(bundle["case_shard_count"] == proof["case_shard_count"])
        verify_proof(member, proof, self.pin.merkle_root)
        siblings = 32 * (len(proof["case_siblings"]) + len(proof["dataset_siblings"]))
        if self._mode == "object":
            self._verified.add(member)
            return len(raw), siblings, 0
        params = {
            "expected_manifest_digest": self.pin.manifest_digest,
            "case_id": member.case_id,
            "include_download_urls": "true",
        }
        details, _ = self._api.request(self._path + "/shards?" + urlencode(params))
        listing = parse(details)
        self.pin.check(listing, root=False)
        require(len(listing["items"]) == 1 and not listing["has_more"])
        ref = proof["case_shard_ref"]
        selected = listing["items"][0]
        require(all(selected[key] == value for key, value in ref.items()))
        original = self._api.download(selected["download_url"])
        verify_case(original, ref, self._by_case[member.case_id])
        self._verified.update(self._by_case[member.case_id])
        return len(raw) + len(details), siblings, len(original)

    def read(self, index: int) -> tuple[Member, bytes, ReadStats]:
        start = time.perf_counter_ns()
        member = self._members[index]
        proof, siblings, shard = self._check_member(member)
        if self._cache is not None:
            body = {
                **asdict(self.pin),
                "object_id": member.object_id,
                "sha256": member.sha256,
                "size_bytes": member.size_bytes,
            }
            raw, headers = self._cache.request("/cache/v1/read", body, expected=member.size_bytes)
            tier = headers["x-mvm-cache"]
            require(tier in ("LOCAL", "LAN", "ORIGIN"))
            alerts = int(headers["x-mvm-alerts"])
        else:
            data, _ = self._api.request(
                self._path + "/views:resolve",
                {
                    "expected_manifest_digest": self.pin.manifest_digest,
                    "filters": {"object_ids": [member.object_id]},
                    "include_download_urls": True,
                },
            )
            view = parse(data)
            self.pin.check(view)
            require(len(view["entries"]) == 1)
            row = view["entries"][0]
            require(Member.from_view(row) == member)
            raw = self._api.download(row["download_url"], member.size_bytes)
            tier, alerts = "ORIGIN", 0
        native = configured_engine()
        actual = native.sha256(raw) if native else hashlib.sha256(raw).hexdigest()
        require(actual == member.sha256)
        return (
            member,
            raw,
            ReadStats(
                tier, proof, siblings, shard, len(raw), alerts, time.perf_counter_ns() - start
            ),
        )

    def __len__(self) -> int:
        return len(self._members)

    def __getitem__(self, index: int) -> tuple[Member, bytes]:
        member, raw, _ = self.read(index)
        return member, raw

    def __iter__(self) -> Iterator[tuple[Member, bytes]]:
        for i in range(len(self)):
            yield self[i]
