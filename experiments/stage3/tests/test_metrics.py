"""聚合成功、失败、半行及不受信输入，不暴露事件原文。"""

import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from metrics import create  # noqa: E402


def test_restricted_metrics(tmp_path):
    file = tmp_path / ("Api-77-" + "a" * 32 + ".jsonl")
    data = dict(
        service="Api",
        operation="SqlRead",
        duration_ns=1500000,
        error=False,
        started_utc="2026-01-01T00:00:00Z",
    )
    with file.open("w", encoding="utf8") as out:
        for row in (
            data,
            {**data, "error": True},
            {**data, "operation": "SENSITIVE"},
            {**data, "secret": "SENSITIVE"},
        ):
            print(json.dumps(row), file=out)
        out.write(json.dumps(data))
    with create(tmp_path, 0) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        endpoint = f"http://127.0.0.1:{server.server_port}/metrics"
        try:

            def read():
                with urllib.request.urlopen(endpoint, timeout=5) as response:
                    return response.read().decode("ascii")

            result = read()
            assert 'mvm_duration_seconds_count{service="Api",operation="SqlRead"} 2' in result
            assert 'mvm_failures_total{service="Api",operation="SqlRead"} 1' in result
            assert "mvm_invalid_samples_total 2" in result
            assert result == read() and "SENSITIVE" not in result
            with file.open("a", encoding="utf8") as out:
                out.write("\n")
            assert 'mvm_duration_seconds_count{service="Api",operation="SqlRead"} 3' in read()
            with pytest.raises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(endpoint + "?file=other", timeout=5)
            assert error.value.code == 404
        finally:
            server.shutdown()
