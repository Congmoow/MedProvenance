"""仅在回环地址启动构建后的门户与隔离 OHIF，前端进程不继承数据库及签名设置。"""

import os
import subprocess
import time
import urllib.error
import urllib.request

from live_stack import ROOT, available_port

WEB = ROOT / "apps/web"


def browser_env():
    return {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "APPDATA",
            "COMSPEC",
            "HOMEDRIVE",
            "HOMEPATH",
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
            "XDG_CACHE_HOME",
            "PLAYWRIGHT_BROWSERS_PATH",
            "LANG",
            "LD_LIBRARY_PATH",
        }
    }


def wait_http(url, process=None):
    until = time.monotonic() + 50
    while True:
        if process is not None and process.poll() is not None:
            raise RuntimeError("门户进程意外退出")
        try:
            with urllib.request.urlopen(url, timeout=3) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            pass
        if time.monotonic() > until:
            raise TimeoutError("等待门户服务")
        time.sleep(0.35)


def viewer(stack):
    port = available_port()
    stack.env["MVM_OHIF_HOST_PORT"] = str(port)
    stack.compose("--profile", "viewer", "up", "-d", "--no-build", "ohif")
    base = f"http://127.0.0.1:{port}/"
    wait_http(base)
    return base


def portal(stack, ohif, role="steward-1"):
    if not (WEB / ".next/BUILD_ID").is_file():
        raise RuntimeError("请先构建 apps/web。")
    port = available_port()
    base = f"http://127.0.0.1:{port}"
    process = subprocess.Popen(
        ["node", "node_modules/next/dist/bin/next", "start", "-H", "127.0.0.1", "-p", str(port)],
        cwd=WEB,
        env={
            **browser_env(),
            "NEXT_TELEMETRY_DISABLED": "1",
            "MVM_API_URL": stack.api + "/",
            "MVM_WEB_ORIGIN": base,
            "MVM_WEB_DEV_USER": role,
            "MVM_OHIF_URL": ohif,
        },
    )
    stack.callback(process.wait, 15)
    stack.callback(process.terminate)
    wait_http(base, process)
    return base
