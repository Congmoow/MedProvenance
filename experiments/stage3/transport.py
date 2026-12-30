"""批量实验复用回环连接。重发只允许读操作或具有原幂等键的同一份原始请求。"""

import http.client
import threading
import time
import uuid
from urllib.parse import urlsplit

import orjson
from common import require


class LocalTransport:
    def __init__(self, base, factory=http.client.HTTPConnection, *, timeout=900):
        target = urlsplit(base)
        require(
            target.scheme == "http"
            and target.hostname == "127.0.0.1"
            and target.port
            and not (target.username or target.password or target.query or target.fragment)
            and target.path == "/api/v1",
            "只接受本轮隔离服务",
        )
        self.base = base
        self.port = target.port
        self.factory = factory
        self.timeout = timeout
        self.local = threading.local()
        self.lock = threading.Lock()
        self.opened = []
        self.retries = 0

    def close(self):
        for link in self.opened:
            link.close()
        self.opened.clear()

    def _connect(self):
        connection = getattr(self.local, "channel", None)
        if connection is None:
            connection = self.factory("127.0.0.1", self.port, timeout=self.timeout)
            self.local.channel = connection
            with self.lock:
                self.opened.append(connection)
        return connection

    def __call__(
        self, base, path, token, *, method="GET", body=None, key=None, status=200, mime=None
    ):
        require(
            base == self.base and path.startswith("/") and not path.startswith("//"),
            "取件服务范围变化",
        )
        require(method == "GET" or (method == "POST" and key), "写入请求缺少幂等键")
        require(token, "缺少授权")
        headers = {"Authorization": "Bearer " + token}
        if key:
            headers["Idempotency-Key"] = key
        if body is not None:
            headers["Content-Type"] = mime or "application/json"
            if not isinstance(body, bytes):
                body = orjson.dumps(body)
        for attempt in range(6):
            connection = self._connect()
            try:
                connection.request(method, "/api/v1" + path, body=body, headers=headers)
                with connection.getresponse() as reply:
                    raw = reply.read()
                    if reply.status == status:
                        return orjson.loads(raw)
                    if reply.status not in (408, 429, 502, 503, 504):
                        print("非暂时性响应", reply.status, flush=True)
                        raise ValueError("请求未达到预期状态")
                    cause = "HTTP " + str(reply.status)
            except (OSError, http.client.IncompleteRead, http.client.BadStatusLine) as exc:
                cause = type(exc).__name__ + " " + str(getattr(exc, "errno", None))
            connection.close()
            if attempt == 5:
                print("回环请求重试耗尽", cause, flush=True)
                raise ConnectionError("业务服务不可用")
            with self.lock:
                self.retries += 1
                if self.retries <= 3 or self.retries % 100 == 0:
                    print("临时连接重试", self.retries, cause, flush=True)
            time.sleep(0.2 * 2**attempt)


def post(c, path, body, status=200):
    return c.transport(
        c.api, path, c.token, method="POST", body=body, key=str(uuid.uuid4()), status=status
    )


def get(c, path):
    return c.transport(c.api, path, c.token)
