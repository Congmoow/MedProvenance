"""批量提交的顺序、刷新边界、幂等和失败恢复。"""

import threading
import uuid
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest

from medprovenance_sdk import StagedCommit, submission, submit_staged
from medprovenance_sdk.proof import canonical

API = "http://127.0.0.1/api/v1"


def uid():
    return str(uuid.uuid4())


def plan():
    return StagedCommit(uid(), uid(), uid(), uid(), 1, "a" * 64, "已复核")


class Workspace:
    def __init__(self, item):
        self.item = item
        self.revision = 1
        self.status = "OPEN"
        self.digest = item.staging_digest
        self.issue = None
        self.restore = None
        self.calls = []
        self.submissions = []
        self.responses = []
        self.job = dict(
            id=uid(),
            workspace_id=item.workspace_id,
            dataset_id=item.dataset_id,
            target_ref_id=item.target_ref_id,
            candidate_commit_uuid=uid(),
        )

    def detail(self):
        return dict(
            id=self.item.workspace_id,
            dataset_id=self.item.dataset_id,
            target_ref_id=self.item.target_ref_id,
            lock_version=self.revision,
            status=self.status,
            restored_from_commit_id=self.restore,
        )

    def dispatch(self, path, body, key):
        self.calls.append(path)
        if path.endswith("/staging/preview"):
            return 200, dict(
                workspace_id=self.item.workspace_id,
                workspace_lock_version=self.revision,
                staging_digest=self.digest,
                valid=not self.issue,
                conflicts=[{"code": self.issue}],
            )
        if path.endswith("/refresh"):
            assert body["expected_workspace_lock_version"] == self.revision and key
            self.revision += 1
            if self.issue != "REF_MOVED":
                return 409, {"code": "OBJECT_CONFLICT"}
            self.issue = None
            return 200, self.detail()
        if path.endswith("/commit"):
            self.submissions.append((key, body))
            if self.responses:
                reply = self.responses.pop(0)
                if isinstance(reply, Exception):
                    raise reply
                return reply
            return 202, dict(
                **self.job, status="COMMITTED", commit_id=self.job["candidate_commit_uuid"]
            )
        if path.startswith("/commit-requests/"):
            return 200, dict(**self.job, status="FAILED", error_code="REF_MOVED")
        return 200, self.detail()


def patch(monkeypatch, dispatch):
    @contextmanager
    def exchange(_self, path, body, key):
        code, response = dispatch(path, body, key)
        yield SimpleNamespace(status=code, read=lambda *args: canonical(response))

    monkeypatch.setattr(submission._Endpoint, "exchange", exchange)
    monkeypatch.setattr(submission.time, "sleep", lambda delay: None)


@pytest.mark.parametrize(
    "field,value,expected",
    [
        ("revision", 2, "WORKSPACE_MOVED"),
        ("digest", "b" * 64, "STAGING_CHANGED"),
        ("issue", "REF_MOVED", "REF_MOVED"),
        ("issue", "FILE_QUARANTINED", "PREVIEW_REJECTED"),
        ("status", "CLOSED", "WORKSPACE_MOVED"),
    ],
)
def test_rejects_before_write(monkeypatch, field, value, expected):
    item = plan()
    ws = Workspace(item)
    setattr(ws, field, value)
    patch(monkeypatch, ws.dispatch)
    (outcome,) = submit_staged(API, lambda: "", [item])
    assert outcome.status == expected and not ws.submissions
    assert all(not p.endswith("/refresh") for p in ws.calls)


def test_refresh_requires_permission_and_new_revision(monkeypatch):
    item = plan()
    ws = Workspace(item)
    ws.issue = "REF_MOVED"
    ws.restore = uid()
    patch(monkeypatch, ws.dispatch)
    (result,) = submit_staged(API, lambda: "", [item], refresh_disjoint=True)
    assert result.status == "REF_MOVED" and result.refreshes == 0
    ws.restore = None
    (result,) = submit_staged(API, lambda: "", [item], refresh_disjoint=True)
    assert result.status == "COMMITTED" and result.refreshes == result.submissions == 1
    assert ws.submissions[0][1]["expected_workspace_lock_version"] == 2


def test_no_overwrite_after_object_conflict(monkeypatch):
    item = plan()
    ws = Workspace(item)
    ws.responses = [(202, dict(**ws.job, status="PENDING"))]
    patch(monkeypatch, ws.dispatch)
    (result,) = submit_staged(API, lambda: "", [item], refresh_disjoint=True)
    assert result.status == "OBJECT_CONFLICT" and result.submissions == 1
    assert result.commit_id is None


def test_transport_loss_reuses_key(monkeypatch):
    item = plan()
    ws = Workspace(item)
    ws.responses = [ConnectionResetError()]
    patch(monkeypatch, ws.dispatch)
    (result,) = submit_staged(API, lambda: "", [item])
    assert result.status == "COMMITTED" and result.submissions == 1
    assert len(ws.submissions) == 2 and ws.submissions[0] == ws.submissions[1]


@pytest.mark.parametrize(
    "failure,expected",
    [(503, "RESPONSE_UNCONFIRMED"), (404, "ACCESS_DENIED"), (202, "INVALID_RESPONSE")],
)
def test_unresolved_result_stops_this_ref(monkeypatch, failure, expected):
    item = plan()
    ws = Workspace(item)
    ws.responses = [(failure, dict(**ws.job, status="COMMITTED", commit_id=uid()))]
    patch(monkeypatch, ws.dispatch)
    next_item = replace(item, workspace_id=uid(), operation_id=uid())
    results = submit_staged(API, lambda: "", [item, next_item])
    assert [r.status for r in results] == [expected, "NOT_STARTED"]


def test_different_refs_overlap_but_each_ref_keeps_order(monkeypatch):
    a, other = plan(), plan()
    b = replace(a, workspace_id=uid(), operation_id=uid())
    jobs = {x.workspace_id: Workspace(x) for x in (a, b, other)}
    gate = threading.Barrier(2, timeout=5)
    order = []

    def dispatch(path, body, key):
        who = path.split("/")[2]
        if path.endswith("/commit"):
            if who != b.workspace_id:
                gate.wait()
            order.append(who)
        return jobs[who].dispatch(path, body, key)

    patch(monkeypatch, dispatch)
    results = submit_staged(API, lambda: "", [a, b, other], workers=2)
    assert [r.operation_id for r in results] == [a.operation_id, b.operation_id, other.operation_id]
    assert all(r.status == "COMMITTED" for r in results)
    assert order.index(a.workspace_id) < order.index(b.workspace_id)
    with pytest.raises(ValueError):
        submit_staged(API, lambda: "", [a, a])


def test_slow_preview_cannot_start_a_write_after_deadline(monkeypatch):
    item = plan()
    ws = Workspace(item)
    clock = SimpleNamespace(now=0.0, sleep=lambda _: None)
    clock.monotonic = lambda: clock.now

    def dispatch(path, body, key):
        reply = ws.dispatch(path, body, key)
        if path.endswith("/staging/preview"):
            clock.now = 10
        return reply

    monkeypatch.setattr(submission, "time", clock)
    patch(monkeypatch, dispatch)
    (result,) = submit_staged(API, lambda: "", [item], timeout=2)
    assert result.status == "RESPONSE_UNCONFIRMED" and not ws.submissions


def test_lost_next_attempt_does_not_return_previous_failed_job(monkeypatch):
    item = plan()
    ws = Workspace(item)
    ws.responses = [
        (202, dict(**ws.job, status="PENDING")),
        ConnectionResetError(),
        ConnectionResetError(),
    ]

    def dispatch(path, body, key):
        if path.endswith("/refresh"):
            ws.issue = "REF_MOVED"
        return ws.dispatch(path, body, key)

    patch(monkeypatch, dispatch)
    (result,) = submit_staged(API, lambda: "", [item], refresh_disjoint=True)
    assert result.status == "RESPONSE_UNCONFIRMED" and result.request_id is None
    assert result.submissions == 2 and result.refreshes == 1
    assert ws.submissions[0][0] != ws.submissions[1][0] == ws.submissions[2][0]
