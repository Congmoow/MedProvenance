"""本机演示入口。独立建库和本地钱包只在本轮有效，不接收生产连接配置。"""

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/MedProvenance.Integration.Tests"))
from live_stack import Stack  # noqa: E402


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--desktop", action="store_true", help="打开桌面科研工作台")
    parser.add_argument("--web", action="store_true", help="启动门户、影像服务及合成病例示例")
    parser.add_argument("--chain", action="store_true", help="创建专用 QBFT 测试链和签名器")
    parser.add_argument("--check", action="store_true", help="验证就绪探测和登录后退出")
    args = parser.parse_args()
    if args.web:
        from live_portal import WEB

        home = os.environ.get("MVM_NODE_HOME")
        local = WEB / ".node-home.local"
        if not home and local.is_file():
            home = local.read_text(encoding="utf8").strip()
        if home:
            node = Path(home) / ("node.exe" if os.name == "nt" else "node")
            if not node.is_absolute() or os.pathsep in home or not node.is_file():
                raise RuntimeError("请核对项目 Node 工具目录。")
            os.environ["PATH"] = home + os.pathsep + os.environ["PATH"]
        npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
        if not npm:
            raise RuntimeError("找不到 npm。")
        if not (WEB / "node_modules/next/dist/bin/next").exists():
            subprocess.run([npm, "ci", "--ignore-scripts", "--no-audit"], cwd=WEB, check=True)
        subprocess.run([npm, "run", "build"], cwd=WEB, check=True)
    subprocess.run(
        ["dotnet", "build", "MedProvenance.sln", "-c", "Release", "--nologo", "-v:q"],
        cwd=ROOT,
        check=True,
    )
    with Stack() as stack:
        stack.start()
        stack.start_temporal()
        if args.web:
            from live_portal import portal, viewer

            stack.start_orthanc()
            ohif = viewer(stack)
        desktop_env = {k: v for k, v in os.environ.items() if not k.upper().startswith("MVM_")}
        desktop_env["MVM_API_URL"] = stack.api + "/"
        if args.chain:
            from test_chain import Chain

            network = Chain(stack)
            network.start()
            network.start_signer()
            stack.worker_settings = network.worker_settings
            desktop_env.update(
                MVM_TRUST_ROOT_PATH=network.common["Chain__TrustRootPath"],
                MVM_TRUST_ROOT_SHA256=network.common["Chain__TrustRootSha256"],
                MVM_BESU_RPC_URL=network.rpc_url,
                MVM_SIGNER_KEY_ID=network.common["Chain__KeyId"],
                MVM_CONTRACT_PROFILE_PATH=network.common["Chain__ProfilePath"],
            )
        stack.start_worker()
        if args.web:
            from run_web import seed

            stack.start_qc()
            seed(stack, args.chain)
            print("Web 审阅门户   " + portal(stack, ohif), flush=True)
        stack.wait_for("/readyz")
        if args.check:
            from live_client import Client

            me = Client(stack).send("/users/me")
            if me["platform_role"] != "DATA_STEWARD":
                raise RuntimeError("身份映射错误。")
            print("演示环境身份和服务检查通过。", flush=True)
            return
        from live_client import synthetic

        samples = stack.temp / "images" if args.web else synthetic(stack)
        destination = stack.temp / "demo-dicom"
        destination.mkdir()
        for source in samples.glob("*.dcm"):
            (destination / source.name).write_bytes(source.read_bytes())
        print(f"演示服务就绪   {stack.api}/", flush=True)
        print(f"可在工作台选择这个合成 DICOM 目录   {destination}", flush=True)
        print("仅使用合成数据。结束后清理本轮数据库、对象存储和临时凭据。", flush=True)
        if args.desktop:
            project = ROOT / "apps/desktop/MedProvenance.Desktop"
            # Windows 直接启动带品牌图标的应用宿主，避免任务栏按 dotnet.exe 归组。
            binary = project / "bin/Release/net10.0"
            command = (
                [str(binary / "MedProvenance.Desktop.exe")]
                if os.name == "nt"
                else ["dotnet", str(binary / "MedProvenance.Desktop.dll")]
            )
            subprocess.run(
                command,
                cwd=project,
                env=desktop_env,
                check=True,
            )
        else:
            print("按 Ctrl+C 结束演示。", flush=True)
            while stack.process.poll() is None and stack.worker.poll() is None:
                time.sleep(1)
            raise RuntimeError("服务进程意外退出")


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        print("已结束演示。")
