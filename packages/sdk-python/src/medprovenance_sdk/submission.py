"""按目标 Ref 顺序提交用户已审阅的工作区。跨进程写入仍由服务器最终 CAS 裁决。"""

from __future__ import annotations

import http.client
import random
import re
import time
import uuid
from collections import defaultdict
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial

from .dataset import IntegrityMismatchError
from .proof import hash_text, identifier, parse, require
from .remote import TokenSource, _Endpoint


@dataclass(frozen=True)
class StagedCommit:
    operation_id: str
    dataset_id: str
    target_ref_id: str
    workspace_id: str
    lock_version: int
    staging_digest: str
    message: str

    def __post_init__(self) -> None:
        for value in (self.operation_id, self.dataset_id, self.target_ref_id, self.workspace_id):
            identifier(value)
        require(type(self.lock_version) is int and self.lock_version >= 0)
        require(isinstance(self.message, str) and bool(self.message.strip()))
        hash_text(self.staging_digest)


@dataclass(frozen=True)
class CommitOutcome:
    operation_id: str
    status: str
    commit_id: str | None
    request_id: str | None
    submissions: int
    refreshes: int


class _Rejected(Exception):
    pass


def _call(
    endpoint: _Endpoint, path: str, body=None, key=None, status=200, *, deadline: float
) -> dict:
    # 传输应答丢失时仅重发相同载荷与相同键，不将其视作另一次业务提交。
    if body is not None:
        require(bool(key))
    for attempt in range(2):
        if time.monotonic() >= deadline:
            raise _Rejected("RESPONSE_UNCONFIRMED")
        try:
            with endpoint.exchange(path, body, key) as response:
                if response.status in (401, 403, 404):
                    raise PermissionError
                if response.status in (409, 422):
                    code = parse(response.read(16384)).get("code")
                    require(
                        code != "COMMITTED"
                        and isinstance(code, str)
                        and re.fullmatch(r"[A-Z_0-9]{1,64}", code) is not None
                    )
                    raise _Rejected(code)
                if response.status != status:
                    raise _Rejected("RESPONSE_UNCONFIRMED")
                data = parse(response.read())
                require(isinstance(data, dict))
                return data
        except (ConnectionError, TimeoutError, http.client.IncompleteRead):
            if attempt:
                raise
    raise RuntimeError("请求未完成")


def _identity(plan: StagedCommit, row: dict) -> None:
    require(row["dataset_id"] == plan.dataset_id and row["target_ref_id"] == plan.target_ref_id)
    require(row["id"] == plan.workspace_id)


def _submit(
    endpoint: _Endpoint, plan: StagedCommit, allow_refresh: bool, timeout: float
) -> CommitOutcome:
    limit = time.monotonic() + timeout
    call = partial(_call, endpoint, deadline=limit)
    path = "/workspaces/" + plan.workspace_id
    revision = plan.lock_version
    jitter = random.Random(uuid.UUID(plan.operation_id).int)
    submissions = refreshes = 0
    request = None

    def finish(status: str, commit: str | None = None) -> CommitOutcome:
        return CommitOutcome(plan.operation_id, status, commit, request, submissions, refreshes)

    def key(action: str) -> str:
        return f"{plan.operation_id}-{action}-{revision}"

    try:
        workspace = call(path)
        _identity(plan, workspace)
        while time.monotonic() < limit:
            if workspace["lock_version"] != revision or workspace["status"] != "OPEN":
                return finish("WORKSPACE_MOVED")
            view = call(path + "/staging/preview")
            if (
                view["workspace_id"] != plan.workspace_id
                or view["workspace_lock_version"] != revision
                or view["staging_digest"] != plan.staging_digest
            ):
                return finish("STAGING_CHANGED")
            if not view["valid"]:
                conflicts = {row["code"] for row in view["conflicts"]}
                if conflicts != {"REF_MOVED"}:
                    return finish("PREVIEW_REJECTED")
            else:
                if time.monotonic() >= limit:
                    break
                request = None
                submissions += 1
                payload = dict(message=plan.message, expected_workspace_lock_version=revision)
                try:
                    job = call(path + "/commit", payload, key("commit"), 202)
                    request = identifier(job["id"])
                    candidate = identifier(job["candidate_commit_uuid"])
                    while True:
                        require(job["id"] == request and job["workspace_id"] == plan.workspace_id)
                        require(job["candidate_commit_uuid"] == candidate)
                        require(
                            job["dataset_id"] == plan.dataset_id
                            and job["target_ref_id"] == plan.target_ref_id
                        )
                        if job["status"] == "COMMITTED":
                            require(job["commit_id"] == job["candidate_commit_uuid"])
                            return finish("COMMITTED", identifier(job["commit_id"]))
                        if job["status"] == "FAILED":
                            if job["error_code"] != "REF_MOVED":
                                require(job["error_code"] != "COMMITTED")
                                return finish(job["error_code"] or "FAILED")
                            break
                        require(job["status"] in {"PENDING", "PREPARING", "READY"})
                        if time.monotonic() >= limit:
                            return finish("RESPONSE_UNCONFIRMED")
                        time.sleep(0.2)
                        job = call("/commit-requests/" + request)
                except _Rejected as ex:
                    if str(ex) != "REF_MOVED":
                        raise
            if not allow_refresh or workspace["restored_from_commit_id"] is not None:
                return finish("REF_MOVED")
            if refreshes == 5:
                return finish("REF_MOVED")
            time.sleep((min(50 * 2**refreshes, 1000) + jitter.randrange(51)) / 1000)
            if time.monotonic() >= limit:
                break
            workspace = call(
                path + "/refresh",
                dict(expected_workspace_lock_version=revision),
                key("refresh"),
            )
            _identity(plan, workspace)
            require(workspace["lock_version"] == revision + 1)
            revision += 1
            refreshes += 1
        return finish("RESPONSE_UNCONFIRMED")
    except _Rejected as ex:
        return finish(str(ex))
    except PermissionError:
        return finish("ACCESS_DENIED")
    except (IntegrityMismatchError, TypeError, KeyError, ValueError, AttributeError):
        return finish("INVALID_RESPONSE")
    except (OSError, http.client.HTTPException):
        return finish("RESPONSE_UNCONFIRMED")


def submit_staged(
    api_url: str,
    token: TokenSource,
    plans: Sequence[StagedCommit],
    *,
    refresh_disjoint: bool = False,
    workers: int = 4,
    timeout: float = 300,
) -> list[CommitOutcome]:
    """每个分支按输入顺序执行，保留每个工作区的独立终态。刷新只能显式启用。"""
    if (
        not api_url.rstrip("/").endswith("/api/v1")
        or type(workers) is not int
        or not 1 <= workers <= 16
        or isinstance(timeout, bool)
        or not 0 < timeout <= 86400
    ):
        raise ValueError("API 地址、并发数或等待时间无效")
    if type(refresh_disjoint) is not bool:
        raise ValueError("需要明确选择是否允许无冲突刷新")
    items = tuple(plans)
    if len({x.operation_id for x in items}) != len(items) or len(
        {x.workspace_id for x in items}
    ) != len(items):
        raise ValueError("同一批次的工作区和逻辑操作标识必须唯一")
    endpoint = _Endpoint(api_url, token, timeout=min(120, timeout))
    groups: dict[tuple[str, str], list[StagedCommit]] = defaultdict(list)
    for item in items:
        groups[item.dataset_id, item.target_ref_id].append(item)

    def run_group(group):
        results = []
        for plan in group:
            if results and results[-1].status in (
                "RESPONSE_UNCONFIRMED",
                "ACCESS_DENIED",
                "INVALID_RESPONSE",
                "NOT_STARTED",
            ):
                results.append(CommitOutcome(plan.operation_id, "NOT_STARTED", None, None, 0, 0))
            else:
                results.append(_submit(endpoint, plan, refresh_disjoint, timeout))
        return results

    with ThreadPoolExecutor(max_workers=workers) as pool:
        outcomes = {
            r.operation_id: r for group in pool.map(run_group, groups.values()) for r in group
        }
    return [outcomes[item.operation_id] for item in items]
