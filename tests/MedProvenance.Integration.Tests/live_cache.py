"""为一次性集群附加本地缓存和独立的只读实验室服务。"""

import json
import os
import secrets
import subprocess
import time
import urllib.error
import urllib.request
from contextlib import ExitStack, contextmanager

from live_stack import ROOT, available_port


class CachePair:
    def __init__(self, stack, mode="native", *, lifecycle=None, root=None):
        self.stack = stack
        self.lifecycle = lifecycle or stack
        self.secret = secrets.token_urlsafe(48)
        self.mode = mode
        self.lab = (root or stack.temp) / "lab"
        self.local = (root or stack.temp) / "edge"
        self.lab.mkdir()
        self.local.mkdir()
        self.lab_url = self._start("lab", self.lab)
        self.url = self._start("edge", self.local)

    @classmethod
    @contextmanager
    def trial(cls, stack, name):
        if not name.replace("-", "").isalnum():
            raise ValueError("实验缓存目录名无效")
        root = stack.temp / name
        root.mkdir()
        with ExitStack() as handlers:
            yield cls(stack, lifecycle=handlers, root=root)

    def _start(self, role, folder):
        host = f"http://127.0.0.1:{available_port()}"
        config = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in {
                "APPDATA",
                "LOCALAPPDATA",
                "PATH",
                "PATHEXT",
                "PROGRAMDATA",
                "PROGRAMFILES",
                "PROGRAMFILES(X86)",
                "SYSTEMDRIVE",
                "SYSTEMROOT",
                "TEMP",
                "TMP",
                "USERPROFILE",
                "WINDIR",
                "HOME",
                "LANG",
                "LD_LIBRARY_PATH",
                "DOTNET_ROOT",
                "MVM_HASH_LIBRARY",
            }
        }
        config.update(
            MVM_CACHE_MODE=role,
            MVM_CACHE_LISTEN=host,
            MVM_CACHE_DIRECTORY=str(folder),
            MVM_HASH_ENGINE=self.mode,
            MVM_CACHE_LAN_TOKEN=self.secret,
            Logging__LogLevel__Default="Warning",
        )
        if "MVM_OTEL_DIRECTORY" in self.stack.appenv:
            config["MVM_OTEL_DIRECTORY"] = self.stack.appenv["MVM_OTEL_DIRECTORY"]
        if role == "edge":
            config.update(MVM_CACHE_LAN_URL=self.lab_url, MVM_API_URL=self.stack.api + "/")
        app = subprocess.Popen(
            ["dotnet", "bin/Release/net10.0/MedProvenance.CacheDaemon.dll"],
            cwd=ROOT / "src/MedProvenance.CacheDaemon",
            env=config,
        )
        self.lifecycle.callback(app.wait, 15)
        self.lifecycle.callback(app.terminate)
        end = time.monotonic() + 15
        while True:
            assert app.poll() is None, "缓存进程退出"
            try:
                with urllib.request.urlopen(host + "/healthz", timeout=2) as resp:
                    status = json.load(resp)
                assert status["mode"] == role
                expected = "RUST_C_ABI" if self.mode == "native" else "CSHARP_PIPELINES"
                assert status["engine"] == expected
                return host
            except (urllib.error.URLError, TimeoutError):
                if time.monotonic() >= end:
                    raise
                time.sleep(0.2)
