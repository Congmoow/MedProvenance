"""用本轮创建的四验证者网络执行十步验收、桌面导出与全部服务停止后的离线复核。"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import require, scratch  # noqa: E402
from qbft import ResearchChain  # noqa: E402
from run_acceptance import Harness  # noqa: E402
from services import isolated  # noqa: E402


def options(description, *, pilot=False):
    p = argparse.ArgumentParser(description=description)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--tools", type=Path)
    p.add_argument("--java-home", type=Path)
    p.add_argument("--besu", type=Path)
    if pilot:
        p.add_argument("--pilot", action="store_true")
    args = p.parse_args()
    require(__debug__, "联调验收必须启用断言")
    require(bool(args.besu) == bool(args.java_home), "需配对指定 Java 和 Besu")
    args.output = scratch(args.output)
    return args


def laboratory(stack, args):
    chain = ResearchChain(stack, args.besu, args.java_home)
    chain.start()
    chain.start_signer()
    harness = Harness(stack, chain)
    harness.start()
    return harness


def run(args):
    with isolated(args.output, args.tools) as (stack, _):
        harness = laboratory(stack, args)
        harness.extra_checks(harness.execute())
        harness.desktop()
    print("答辩复演通过，十步验收、祖先证据缺失、桌面导出和离线四组结果均符合预期。")


if __name__ == "__main__":
    run(options(__doc__))
