"""在当前检出运行合成检查并按实际断言生成报告，不把工作目录当作测试证据。"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_plan import (  # noqa: E402
    BASE,
    BY_NAME,
    LIVE,
    MANUAL,
    PROFILES,
    ROOT,
    SERVICES,
    fingerprint,
    selection,
    verify_report,
)

PY = [sys.executable, "-I", "-B", "-X", "utf8"]
CRATE = ["--manifest-path", "crates/hash-engine/Cargo.toml"]
WEB = ROOT / "apps/web"
# 单独运行 SDK 时也要显式构建缓存进程使用的原生库，不能借用其他组的环境。
NATIVE_CASES = {"dotnet", "scale", "rust", "python", "sdk", "c2", "c3", "c3_managed", "four_nodes"}


def git(*args):
    return (
        subprocess.check_output(["git", *args], cwd=ROOT, stderr=subprocess.DEVNULL)
        .decode("utf8", "surrogateescape")
        .strip("\n")
    )


def changed_paths(base):
    if not base or base.startswith("-"):
        return None
    try:
        origin = git("merge-base", "HEAD", base)
        paths = git("diff", "--no-renames", "--name-only", "-z", origin, "--")
        extra = git("ls-files", "-z", "--others", "--exclude-standard")
        return set((paths + extra).split("\0")) - {""}
    except subprocess.CalledProcessError:
        return None


def identity(profile):
    return dict(
        sha=git("rev-parse", "HEAD"),
        head=os.environ.get("CHECK_HEAD", ""),
        base=os.environ.get("CHECK_BASE", ""),
        run=os.environ.get("GITHUB_RUN_ID", ""),
        profile=profile,
        plan=fingerprint(),
    )


def group_plan(cases):
    return {
        group: [c.name for c in cases if c.group == group]
        for group in BASE + SERVICES
        if any(c.group == group for c in cases)
    }


def check_trx(folder):
    suites = {}
    for path in folder.glob("*.trx"):
        tree = ET.parse(path)
        for test in tree.findall(".//{*}UnitTest"):
            name = Path(test.attrib["storage"].replace("\\", "/")).name.lower()
            suites.setdefault(name, []).append(test.attrib["name"])
        outcomes = tree.findall(".//{*}UnitTestResult")
        if not outcomes or any(row.attrib["outcome"] != "Passed" for row in outcomes):
            raise ValueError("存在失败、跳过或空的测试集")
    required = {f"medprovenance.{x}.tests.dll" for x in ("protocol", "integration", "e2e")}
    if not required <= suites.keys():
        raise ValueError("缺少测试程序集报告")
    native = [s for s in suites["medprovenance.protocol.tests.dll"] if "NativeEngineTests." in s]
    if len(native) < 5:
        raise ValueError("原生协议用例未完整执行")
    return sum(map(len, suites.values()))


def python_count(path):
    results = ET.parse(path).findall(".//testcase")
    if not results or any(
        row.find(tag) is not None for row in results for tag in ("skipped", "failure", "error")
    ):
        raise ValueError("Python 未收集用例或存在跳过及失败")
    return len(results)


class Runner:
    def __init__(self, output):
        self.output = output
        self.env = {
            **os.environ,
            "PYTHONUTF8": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            # 项目使用显式断言和 asyncio.run，避免自动加载开发机的第三方 pytest 插件。
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
            "NEXT_TELEMETRY_DISABLED": "1",
        }
        # 只影响子进程，优先使用本项目明确选定的 Node。
        local = WEB / ".node-home.local"
        home = self.env.get("MVM_NODE_HOME")
        if not home and local.is_file() and not self.env.get("GITHUB_ACTIONS"):
            home = local.read_text(encoding="utf8").strip()
        if home:
            if not Path(home).is_absolute() or os.pathsep in home:
                raise ValueError("Node 目录必须为单个绝对路径")
            self.env["PATH"] = home + os.pathsep + self.env["PATH"]
        self.built = set()

    def preflight(self, cases):
        # 在启动首个临时栈之前报告缺少的依赖，不修改开发机配置或安装软件。
        groups = {c.group for c in cases}
        names = {c.name for c in cases}
        live = bool(groups.intersection(SERVICES))
        tools = set()
        if live or "application" in groups:
            tools.add("dotnet")
        if names & NATIVE_CASES:
            tools.add("cargo")
        if names & {"rust", "web"} or "interaction" in groups:
            tools.add("node")
        if groups & {"portal", "interaction"}:
            tools.add("npm")
            if not (WEB / "node_modules/next/package.json").is_file():
                raise FileNotFoundError("请先在 apps/web 执行 npm ci")
        if live or "compose" in names:
            tools.add("docker")
        if names & {"forge", "payload", "acceptance", "portal", "b6", "c2"} or "signing" in groups:
            tools.add("forge")
        for tool in sorted(tools):
            if not shutil.which(tool, path=self.env["PATH"]):
                raise FileNotFoundError(f"缺少命令 {tool}")
        if live:
            self.execute(["docker", "compose", "version"], timeout=30)
            self.execute(
                ["docker", "image", "inspect", "mvm-minio:dev", "--format", "{{.Id}}"], timeout=30
            )
        if "interaction" in groups:
            self.execute(
                [
                    "node",
                    "-e",
                    "require('node:fs').accessSync(require('playwright').chromium.executablePath())",
                ],
                cwd=WEB,
                timeout=30,
            )

    def execute(self, command, *, cwd=ROOT, timeout=600, markers=()):
        tool = shutil.which(str(command[0]), path=self.env["PATH"])
        if not tool:
            raise FileNotFoundError(f"缺少命令 {command[0]}")
        proc = subprocess.run(
            [tool, *command[1:]],
            cwd=cwd,
            env=self.env,
            timeout=timeout,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf8",
            errors="replace",
        )
        if proc.returncode or any(m not in proc.stdout for m in markers):
            # 只输出必要诊断。不要归档临时配置、短链接、身份或未筛选的子进程日志。
            safe = []
            for line in proc.stdout.splitlines():
                if re.match(r"^\s*(Container|Volume|Network) mvm-check-", line):
                    continue
                if re.search(
                    r"token|secret|password|bearer|cookie|[?&]code=|private.key|\.pem|\.pfx",
                    line,
                    re.I,
                ):
                    continue
                if re.search(r"https?://|/downloads/|/ohif-study/|[A-Za-z0-9_-]{48}", line):
                    continue
                if line.strip():
                    safe.append(line[:280])
            print("\n".join(safe[-60:]), flush=True)
            absent = [m for m in markers if m not in proc.stdout]
            raise RuntimeError(f"退出码 {proc.returncode}，缺少断言标记 {absent}")
        return proc.stdout

    def build(self, kind):
        if kind in self.built:
            return
        if kind == "rust":
            self.execute(["cargo", "build", "--release", "--locked", *CRATE])
            meta = self.execute(["cargo", "metadata", "--no-deps", "--format-version", "1", *CRATE])
            target = Path(json.loads(meta)["target_directory"])
            name = {"win32": "mvm_hash_engine.dll", "darwin": "libmvm_hash_engine.dylib"}.get(
                sys.platform, "libmvm_hash_engine.so"
            )
            self.env["MVM_HASH_LIBRARY"] = str((target / "release" / name).resolve(strict=True))
        elif kind == "dotnet":
            self.execute(
                ["dotnet", "build", "MedProvenance.sln", "-c", "Release", "--nologo", "-v:q"]
            )
        elif kind == "web":
            for task in ("typecheck", "lint", "build"):
                self.execute(["npm", "run", task], cwd=WEB)
        self.built.add(kind)

    def run(self, case):
        name = case.name
        folder = self.output / "details" / name
        folder.mkdir(parents=True)
        if name == "scale":
            self.build("rust")
            original = self.env.copy()
            outputs = []
            try:
                for mode, engine in (("managed", "CSHARP_PIPELINES"), ("native", "RUST_C_ABI")):
                    self.env["MVM_HASH_ENGINE"] = mode
                    log = self.execute(
                        ["dotnet", "run", "--file", "tests/scale/proof_sizes.cs", "-c", "Release"]
                    )
                    record = json.loads(log.strip().splitlines()[-1])
                    if record["objects"] != 100000 or record["engine"] != engine:
                        raise ValueError("规模或实际引擎不符合预期")
                    outputs.append((record["manifest"], record["root"]))
                if outputs[0] != outputs[1]:
                    raise ValueError("原生与托管结果不一致")
            finally:
                self.env = original
            return len(outputs)
        if name == "four_nodes":
            self.build("rust")
            self.build("dotnet")
            with tempfile.TemporaryDirectory(prefix="mvm-four-", dir=ROOT.parent) as temp:
                self.execute(
                    [*PY, "experiments/stage3/defense.py", "--output", temp],
                    timeout=1500,
                    markers=("答辩复演通过",),
                )
            return 1
        if case.driver:
            self.build("dotnet")
            if case.group == "interaction":
                self.build("web")
                if not (WEB / ".next/BUILD_ID").is_file():
                    raise ValueError("缺少正式 Web 构建")
            if name in NATIVE_CASES:
                self.build("rust")
            args = [str(folder) if arg == "{output}" else arg for arg in case.args]
            self.execute(
                [*PY, f"{LIVE}/run_{case.driver}.py", *args],
                timeout=case.timeout,
                markers=case.markers,
            )
            return len(case.markers)
        if name == "dotnet":
            self.build("rust")
            self.build("dotnet")
            self.execute(
                [
                    "dotnet",
                    "test",
                    "MedProvenance.sln",
                    "-c",
                    "Release",
                    "--no-build",
                    "--nologo",
                    "--logger",
                    "trx",
                    "--results-directory",
                    str(folder),
                ]
            )
            return check_trx(folder)
        if name == "web":
            self.build("web")
            if not (WEB / ".next/BUILD_ID").is_file():
                raise ValueError("缺少生产构建")
            return 3
        if name == "forge":
            log = self.execute(["forge", "test", "--root", "packages/contracts"])
            return log.count("[PASS]")
        if name == "contracts":
            scripts = [
                "reference/test_version_control",
                "reference/test_manifest_v4",
                "reference/test_l0_acceleration",
                "reviews/verify_protocol_sections",
                "contracts/validate_contracts",
                "contracts/validation/test_protocol_properties",
                "contracts/validation/test_e2e_restore_contract",
                *(f"fixtures/archive-v{n}/verify_vectors" for n in (1, 3, 4)),
            ]
            for script in scripts:
                self.execute([*PY, f"docs/{script}.py"])
            return len(scripts)
        if name == "rust":
            self.execute(["cargo", "fmt", *CRATE, "--", "--check"])
            self.execute(
                ["cargo", "clippy", "--locked", *CRATE, "--all-targets", "--", "-D", "warnings"]
            )
            result = self.execute(["cargo", "test", "--locked", *CRATE])
            self.build("rust")
            self.execute([*PY, "docs/contracts/validation/run_cross_language.py"])
            return sum(int(n) for n in re.findall(r"test result: ok\. (\d+) passed", result))
        if name == "python":
            self.build("rust")
            n = 0
            for target, paths in (
                ("packages", []),
                ("experiments", [f"experiments/stage{s}/tests" for s in (3, 4, 5)]),
                ("checks", ["tests/validation"]),
            ):
                report = folder / f"{target}.xml"
                self.execute(
                    [
                        *PY,
                        "-m",
                        "pytest",
                        "-p",
                        "no:cacheprovider",
                        "-q",
                        "--junitxml",
                        str(report),
                        *paths,
                    ]
                )
                n += python_count(report)
            return n
        if name == "compose":
            config = ["docker", "compose", "-f", "infra/docker/docker-compose.dev.yml"]
            self.execute([*config, "config", "--quiet"])
            self.execute(
                [*config, "-f", "infra/docker/docker-compose.research.yml", "config", "--quiet"]
            )
            return 2
        raise ValueError("未知场景")


def validate_gate(directory, jobs, current):
    if not jobs or current["sha"] != os.environ.get("GITHUB_SHA", current["sha"]):
        raise ValueError("测试提交与待合入提交不符")
    received = {file.stem for file in directory.glob("*.json")}
    if received != set(jobs):
        raise ValueError("作业报告集合不匹配")
    for group, expected in jobs.items():
        verify_report(directory / f"{group}.json", group, expected, current)


def require_release_evidence(path, sha):
    if not path:
        raise ValueError("尚未提供实机、分发、离线、规模和四验证者验收记录")
    content = json.loads(path.read_text(encoding="utf8"))
    if content.get("sha") != sha or not content.get("reviewer"):
        raise ValueError("外部验收提交或复核人缺失")
    import hashlib

    for item in MANUAL:
        entry = content["cases"][item]
        evidence = (path.parent / entry["file"]).resolve()
        if not evidence.is_relative_to(path.parent.resolve()) or not evidence.is_file():
            raise ValueError(f"{item} 证据路径无效")
        if entry["status"] != "PASS" or not evidence.stat().st_size:
            raise ValueError(f"{item} 验收未通过")
        with evidence.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != entry["sha256"]:
                raise ValueError(f"{item} 证据摘要不一致")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=PROFILES, default="quick")
    parser.add_argument("--base", default=os.getenv("CHECK_BASE") or "origin/main")
    parser.add_argument("--list", action="store_true", help="列出计划，不执行测试")
    parser.add_argument("--plan", action="store_true", help="仅输出 CI 的任务分组")
    parser.add_argument("--output", type=Path, help="本次测试的独立目录")
    parser.add_argument("--group", choices=BASE + SERVICES)
    parser.add_argument(
        "--case", action="append", choices=sorted(BY_NAME), help="仅复跑指定场景，可重复"
    )
    parser.add_argument("--verify", type=Path, help="核对所有预期分组的报告")
    parser.add_argument("--evidence", type=Path, help="候选版本的外部验收索引")
    args = parser.parse_args()
    if (
        args.case
        and args.group
        or args.verify
        and (args.case or args.group or args.plan or args.list)
    ):
        parser.error("单项复跑、分组执行和汇总检查不能混用")
    if args.profile == "release" and (args.case or args.group or args.verify):
        parser.error("发布验收必须完整执行")
    if not __debug__:
        parser.error("验收必须启用断言")
    os.chdir(ROOT)
    paths = changed_paths(args.base)
    cases = selection(args.profile, paths)
    if args.case:
        cases = [BY_NAME[name] for name in dict.fromkeys(args.case)]
    if args.group:
        cases = [c for c in cases if c.group == args.group]
    if not cases:
        parser.error("未选中任何场景")
    jobs = group_plan(cases)
    if args.plan:
        print(json.dumps(list(jobs)))
        return 0
    if args.list:
        print(
            "仅列举，不作通过依据。",
            "未取得可靠差异，扩大检查范围。" if not paths else f"变更路径数 {len(paths)}",
        )
        for name, items in jobs.items():
            print(name, " ".join(items))
        if args.profile == "release":
            print("外部验收", " ".join(MANUAL))
        return 0
    current = identity(args.profile)
    if args.verify:
        validate_gate(args.verify.resolve(), jobs, current)
        print("CI gate PASS", current["sha"], len(jobs), "组", len(cases), "个场景")
        return 0
    if args.profile == "release":
        if git("status", "--porcelain"):
            raise ValueError("请在干净检出执行候选版本验收")
        require_release_evidence(args.evidence, current["sha"])
    output = args.output.resolve() if args.output else Path(tempfile.mkdtemp(prefix="mvm-check-"))
    if output.is_relative_to(ROOT / "datasets") or output == ROOT:
        raise ValueError("请选择独立验收目录")
    public = output / "reports"
    public.mkdir(parents=True, exist_ok=False)
    dirty = bool(git("status", "--porcelain"))
    print("执行", args.profile, current["sha"], "有本地改动" if dirty else "干净检出", flush=True)
    runner = Runner(output)
    try:
        runner.preflight(cases)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        print("环境检查未通过", type(exc).__name__, str(exc)[:180], file=sys.stderr)
        return 2
    failed = []
    for group, names in jobs.items():
        results = []
        for name in names:
            start = time.monotonic()
            print(f"[{group}] {name}", flush=True)
            count = 0
            try:
                count = runner.run(BY_NAME[name])
                if not count:
                    raise ValueError("没有完成有效检查")
                status = "PASS"
            except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
                status = "TIMEOUT" if isinstance(exc, subprocess.TimeoutExpired) else "BLOCKED"
                print(type(exc).__name__, status, flush=True)
            except (RuntimeError, ValueError, OSError, ET.ParseError) as exc:
                status = "FAIL"
                print(str(exc)[:300], flush=True)
            if status != "PASS":
                failed.append(name)
                print(f"单项复跑  python -I -B -X utf8 infra/scripts/check.py --case {name}")
            elapsed = round(time.monotonic() - start, 2)
            print(f"{name} {status} {elapsed}s", flush=True)
            results.append(dict(name=name, status=status, checks=count, seconds=elapsed))
        data = dict(
            identity=current,
            group=group,
            dirty=dirty,
            platform=sys.platform,
            time=datetime.now(timezone.utc).isoformat(),
            results=results,
        )
        report = public / f"{group}.json"
        report.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print("报告目录", public)
    if failed:
        print("未通过", ", ".join(failed))
        return 1
    validate_gate(public, jobs, current)
    print("所选场景通过", len(cases))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyError, TypeError, ValueError, OSError, subprocess.CalledProcessError) as error:
        print("验收未完成", type(error).__name__, str(error)[:260], file=sys.stderr)
        sys.exit(2)
