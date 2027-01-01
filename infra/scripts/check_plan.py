"""本地与 GitHub Actions 共用的场景、触发范围及结果契约。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIVE = "tests/MedProvenance.Integration.Tests"
BASE = ("protocol", "application", "portal", "anchor")
SERVICES = ("signing", "imaging", "interaction", "system")
PROFILES = ("quick", "pr", "main", "nightly", "full", "release")
# 只减免明确的纯说明文件。协议正文、路线图和契约生成源仍参与测试。
TEXT_ONLY = frozenset(
    {
        "README.md",
        "docs/README.md",
        "docs/14-engineering-and-release.md",
        "docs/15-regression-and-ci-plan.md",
        "apps/web/README.md",
        "design-qa.md",
    }
)
MANUAL = ("windows-ui", "windows-package", "offline", "scale", "four-validators")


@dataclass(frozen=True)
class Case:
    name: str
    group: str
    driver: str
    markers: tuple[str, ...]
    args: tuple[str, ...] = ()
    # core 是业务 PR 的强制回归，affected 按变更增加，nightly 只用于全量。
    level: str = "affected"
    timeout: int = 600


def live(name, group, *markers, driver=None, args=(), level="affected", timeout=600):
    return Case(name, group, driver or name, markers, args, level, timeout)


CASES = (
    Case("contracts", "protocol", "", ()),
    Case("rust", "protocol", "", ()),
    Case("python", "protocol", "", ()),
    Case("compose", "protocol", "", ()),
    Case("dotnet", "application", "", ()),
    Case("scale", "application", "", (), level="weekly"),
    Case("four_nodes", "signing", "", (), level="weekly"),
    live("routes", "application", "服务路由与授权元数据 69 项通过"),
    Case("web", "portal", "", ()),
    Case("forge", "anchor", "", ()),
    live(
        "nonce_recovery",
        "signing",
        "签名未决、栅栏未关闭及代数冲突均被拒绝",
        "NONCE_RECOVERY PASS",
        level="core",
    ),
    live("a7", "signing", "A7 PASS"),
    live("abandon", "signing", "永久放弃 PASS"),
    live("reconcile", "signing", "B2 PASS"),
    live("rpc_recovery", "signing", "节点恢复 PASS"),
    live("b6", "signing", "B6 PASS", level="nightly"),
    live(
        "payload",
        "imaging",
        "NIFTI_PAYLOAD PASS",
        "RECHECK_BEFORE_SIGN PASS",
        driver="nifti",
        args=("--case", "payload", "--chain"),
        level="core",
    ),
    live(
        "series", "imaging", "DICOM_REVISION PASS", driver="volume", args=("--pair",), level="core"
    ),
    live("qc", "imaging", "影像质检 PASS"),
    live("viewer", "imaging", "B3 PASS"),
    live("b5", "imaging", "B5 PASS"),
    live("sdk", "imaging", "SDK PASS"),
    live(
        "units",
        "interaction",
        "NIFTI_UNITS PASS",
        "NIFTI_BROWSER PASS",
        driver="nifti",
        args=("--case", "units", "--output", "{output}"),
        level="core",
    ),
    live(
        "retained",
        "interaction",
        "RETAINED_STAGE PASS",
        "RETAINED_BROWSER PASS",
        "RETAINED_ONLY PASS",
        "RETAINED_CURSOR PASS",
        args=("--output", "{output}"),
        level="core",
    ),
    live(
        "review", "interaction", "正式门户审阅通过", "暂存审阅通过", args=("--output", "{output}")
    ),
    live(
        "volume", "interaction", "DICOM_REVISION PASS", "CT 重建通过", args=("--output", "{output}")
    ),
    live("report", "interaction", "Web 异常定位 PASS", args=("--output", "{output}")),
    live(
        "portal",
        "interaction",
        "PORTAL_SNAPSHOT PASS",
        "Web 暂存审阅通过",
        "Web 影像通过",
        "Web 四角色通过",
        "Web 清理提交通过",
        "Web 与桌面固定版本联合验收通过",
        driver="web",
        args=("--chain", "--output", "{output}"),
        level="main",
        timeout=900,
    ),
    live("acceptance", "system", "1A 十步验收 PASS", level="main", timeout=1000),
    live("submission", "system", "提交协调 PASS"),
    live("desktop", "system", "桌面端 1001 份文件", timeout=900),
    live("a4", "system", "A4 PASS"),
    live("a5", "system", "A5 PASS"),
    *(
        live(n, "system", n.upper() + " PASS", level="nightly")
        for n in ("a1", "a2", "a6", "a8", "b1", "b2", "b4")
    ),
    live("a3", "system", "A3 影像 API PASS", level="nightly"),
    live("c2", "system", "C2 PASS", level="nightly"),
    live("c3", "system", "C3 PASS native", level="nightly"),
    live(
        "c3_managed", "system", "C3 PASS managed", driver="c3", args=("--managed",), level="nightly"
    ),
)
BY_NAME = {case.name: case for case in CASES}


def selection(profile: str, paths: set[str] | None) -> list[Case]:
    """缺少可靠差异时不能判定为文档变更。删除和重命名都检查旧路径。"""
    if profile in ("full", "release"):
        return list(CASES)
    available = [c for c in CASES if c.level != "weekly"]
    if profile == "nightly":
        return available
    only_docs = bool(paths) and paths <= TEXT_ONLY
    if only_docs and profile != "main":
        return [
            c for c in available if c.group in BASE and (profile != "quick" or c.name != "compose")
        ]
    impact = set()
    rules = (
        (
            ("apps/web/", "apps/desktop/", "tests/MedProvenance.E2E.Tests/"),
            {"portal", "application", "interaction", "system"},
        ),
        (
            ("src/MedProvenance.Signer/", "src/MedProvenance.Chain/", "packages/contracts/"),
            {"anchor", "application", "signing"},
        ),
        (
            ("services/imaging-worker/", "src/MedProvenance.Imaging/"),
            {"protocol", "application", "imaging", "interaction"},
        ),
        (("crates/", "packages/sdk-python/"), {"protocol", "application", "imaging", "system"}),
    )
    all_groups = set(BASE + SERVICES)
    if not paths:
        impact = all_groups
    for path in (paths or set()) - TEXT_ONLY:
        impact |= next(
            (groups for prefixes, groups in rules if path.startswith(prefixes)), all_groups
        )
    if profile == "quick":
        return [
            c for c in available if c.group in impact and c.group in BASE and c.name != "compose"
        ]
    return [
        c
        for c in available
        if c.group in BASE
        or c.level == "core"
        or (c.level == "main" and (profile == "main" or c.group in impact))
        or (c.level == "affected" and c.group in impact)
        or (
            c.name in ("c2", "c3", "c3_managed")
            and (
                not paths
                or any(
                    p.startswith(
                        ("crates/", "src/MedProvenance.CacheDaemon/", "packages/sdk-python/")
                    )
                    for p in paths
                )
            )
        )
    ]


def fingerprint():
    payload = "".join(
        Path(__file__).with_name(name).read_text(encoding="utf8")
        for name in ("check_plan.py", "check.py")
    )
    return hashlib.sha256(payload.encode("utf8")).hexdigest()


def verify_report(path, group, expected, identity):
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("identity") != identity or data.get("group") != group:
        raise ValueError("执行版本、计划或作业不匹配")
    if identity.get("run") and data.get("dirty") is not False:
        raise ValueError("CI 检出存在额外改动")
    rows = data["results"]
    if not expected or [r["name"] for r in rows] != expected:
        raise ValueError("场景缺失、重复或计划不一致")
    for row in rows:
        if (
            row["status"] != "PASS"
            or type(row.get("checks")) is not int
            or row["checks"] < max(1, len(BY_NAME[row["name"]].markers))
        ):
            raise ValueError("存在未通过、未执行或零断言的场景")
