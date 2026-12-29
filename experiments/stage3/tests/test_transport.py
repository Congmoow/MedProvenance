"""短暂中断只能重发原字节，服务主动拒绝不应重试。"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import transport  # noqa: E402

BASE = "http://127.0.0.1:37177/api/v1"


class Reply:
    def __init__(self, status):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def read(self):
        return b'{"saved":true}'


class Channel:
    def __init__(self, *args, **kwargs):
        self.requests = []
        self.replies = iter([ConnectionResetError(), Reply(201), Reply(200), Reply(403)])
        self.closed = 0

    def request(self, method, path, *, body, headers):
        self.requests.append((method, path, body, headers.copy()))

    def getresponse(self):
        response = next(self.replies)
        if isinstance(response, Exception):
            raise response
        return response

    def close(self):
        self.closed += 1


def test_request_reused_without_changing_bytes(monkeypatch):
    monkeypatch.setattr(transport.time, "sleep", lambda _: None)
    client = transport.LocalTransport(BASE, Channel)
    original = b"only test bytes"
    assert client(
        BASE,
        "/objects",
        "test",
        method="POST",
        body=original,
        key="stable",
        status=201,
        mime="application/octet-stream",
    ) == {"saved": True}
    assert client(BASE, "/snapshot", "test") == {"saved": True}
    with pytest.raises(ValueError, match="预期状态"):
        client(BASE, "/snapshot", "test")
    (channel,) = client.opened
    assert len(channel.requests) == 4 and client.retries == 1
    assert channel.requests[0] == channel.requests[1]
    assert channel.requests[1][2] == original
    assert channel.requests[1][3]["Idempotency-Key"] == "stable"
    client.close()
    assert channel.closed == 2


def test_forbid_nonlocal_or_nonidempotent_transport():
    with pytest.raises(ValueError):
        transport.LocalTransport("https://example.org/api/v1", Channel)
    client = transport.LocalTransport(BASE, Channel)
    with pytest.raises(ValueError):
        client(BASE, "/objects", "test", method="POST", body=b"test")
    with pytest.raises(ValueError):
        client(BASE, "//outside", "test")
    assert not client.opened
