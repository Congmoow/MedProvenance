"""从本机受限事件中生成 Prometheus 直方图。只读固定目录，禁止传入查询路径或标签。"""

from __future__ import annotations

import argparse
import json
import re
import threading
from collections import Counter, defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SERVICES = {"Api", "Worker", "Signer", "Cache", "Study"}
OPERATIONS = set(
    [
        "Request",
        "SqlRead",
        "SqlWrite",
        "SqlTransaction",
        "ContentRead",
        "ContentWrite",
        "Digest",
        "QueueWait",
        "Signing",
        "SignerRequest",
        "ChainRpc",
        "VersionPrepare",
        "VersionFinalize",
        "MemberCopy",
        "RefCompare",
        "ReleaseCheck",
        "ReleaseSend",
        "ReleaseConfirm",
        "EvidenceReplay",
        "CacheRead",
    ]
)
LIMITS = (
    0.0001,
    0.0005,
    0.001,
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1,
    2,
    5,
    10,
    30,
    60,
    180,
    600,
    1800,
)
NAMES = re.compile(r"(Api|Worker|Signer|Cache|Study)-[0-9]+-[0-9a-f]{32}\.jsonl")


class Summary:
    def __init__(self, directory):
        self.base = Path(directory).resolve(strict=True)
        self.offsets = {}
        self.lock = threading.Lock()
        self.values = defaultdict(Counter)
        self.rejected = 0

    def handle(self, line, origin):
        if len(line) > 1024:
            self.rejected += 1
            return
        try:
            row = json.loads(line)
            if not isinstance(row, dict) or set(row) != {
                "service",
                "operation",
                "started_utc",
                "duration_ns",
                "error",
            }:
                raise ValueError
            op = row["operation"]
            ns = row["duration_ns"]
            if origin != row["service"] or origin not in SERVICES or op not in OPERATIONS:
                raise ValueError
            if type(ns) is not int or ns < 0 or type(row["error"]) is not bool:
                raise ValueError
        except (ValueError, TypeError, UnicodeError):
            self.rejected += 1
            return
        group = self.values[origin, op]
        group["count"] += 1
        group["ns"] += ns
        group["errors"] += int(row["error"])
        for seconds in LIMITS:
            if ns <= seconds * 1e9:
                group[seconds] += 1

    def update(self):
        for path in sorted(self.base.glob("*.jsonl")):
            match = NAMES.fullmatch(path.name)
            if not match or path.is_symlink() or not path.is_file():
                continue
            with path.open("rb") as stream:
                start = self.offsets.get(path, 0)
                stream.seek(start)
                while raw := stream.readline(1025):
                    if not raw.endswith(b"\n"):
                        if len(raw) < 1025:
                            break
                        while raw and not raw.endswith(b"\n"):
                            raw = stream.readline(1025)
                        self.rejected += 1
                    else:
                        self.handle(raw, match[1])
                    self.offsets[path] = stream.tell()

    def render(self):
        with self.lock:
            self.update()
            rows = [
                "# TYPE mvm_duration_seconds histogram",
                "# TYPE mvm_failures_total counter",
                "# TYPE mvm_invalid_samples_total counter",
                f"mvm_invalid_samples_total {self.rejected}",
            ]
            for (service, op), group in sorted(self.values.items()):
                labels = f'service="{service}",operation="{op}"'
                for bound in LIMITS:
                    rows.append(
                        f'mvm_duration_seconds_bucket{{{labels},le="{bound}"}} {group[bound]}'
                    )
                rows.extend(
                    [
                        f'mvm_duration_seconds_bucket{{{labels},le="+Inf"}} {group["count"]}',
                        f"mvm_duration_seconds_count{{{labels}}} {group['count']}",
                        f"mvm_duration_seconds_sum{{{labels}}} {group['ns'] / 1e9:.9f}",
                        f"mvm_failures_total{{{labels}}} {group['errors']}",
                    ]
                )
            return ("\n".join(rows) + "\n").encode("ascii")


def create(directory, port=19190, *, container=False):
    summary = Summary(directory)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_GET(self):
            if self.path != "/metrics":
                self.send_error(404)
                return
            payload = summary.render()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    return ThreadingHTTPServer(("0.0.0.0" if container else "127.0.0.1", port), Handler)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--port", type=int, default=19190)
    parser.add_argument(
        "--container", action="store_true", help="只在未向宿主机发布端口的监控容器内使用"
    )
    args = parser.parse_args()
    with create(args.directory, args.port, container=args.container) as server:
        server.serve_forever()
