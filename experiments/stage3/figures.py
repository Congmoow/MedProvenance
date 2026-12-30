"""绘制论文用数据图。每个点来自已审核记录，不插补缺失规模。"""

from __future__ import annotations

import statistics
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.font_manager import fontManager  # noqa: E402
from matplotlib.ticker import FuncFormatter, PercentFormatter  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PLAN, require  # noqa: E402
from records import DEST, read  # noqa: E402
from tables import MIB, summarize  # noqa: E402

BLUE = "#25579A"
TEAL = "#007B73"
SKY = "#41878B"
OCHRE = "#BC642E"
INK = "#152942"
GREY = "#50647B"
GRID = "#DBE4EC"
HUES = (BLUE, TEAL, OCHRE)
SIZES = PLAN["sizes"]
LABELS = ["1K", "10K", "100K"]
ENGINES = {"CSHARP_PIPELINES": "C#", "PYTHON_HASHLIB": "Python", "RUST_C_ABI_RAYON": "Rust"}
FIGURES = DEST.parent / "figures"


def style():
    installed = {f.name for f in fontManager.ttflist}
    fonts = [
        name
        for name in ("Microsoft YaHei", "Source Han Sans CN", "Noto Sans CJK SC", "SimHei")
        if name in installed
    ]
    require(fonts, "需要可显示中文的字体")
    plt.rcParams.update(
        {
            "font.family": fonts[0],
            "font.size": 10,
            "text.color": INK,
            "axes.labelcolor": GREY,
            "axes.titlesize": 12,
            "axes.titleweight": "bold",
            "axes.titlecolor": INK,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.spines.left": False,
            "axes.edgecolor": GRID,
            "axes.axisbelow": True,
            "axes.unicode_minus": False,
            "xtick.color": GREY,
            "ytick.color": GREY,
            "xtick.major.size": 0,
            "ytick.major.size": 0,
            "ytick.minor.size": 0,
            "grid.color": GRID,
            "grid.linewidth": 0.65,
            "legend.frameon": False,
            "legend.fontsize": 9,
            "legend.handlelength": 1.7,
            "figure.facecolor": "white",
            "savefig.facecolor": "white",
        }
    )


def pair(index, title, note):
    fig, axes = plt.subplots(1, 2, figsize=(12, 5.4))
    fig.subplots_adjust(left=0.078, right=0.971, bottom=0.203, top=0.72, wspace=0.246)
    fig.text(0.042, 0.91, index, fontsize=10, color=TEAL, weight="bold")
    fig.text(0.042, 0.828, title, fontsize=17, weight="bold")
    fig.text(0.042, 0.044, note, fontsize=9.4, color=GREY)
    for ax in axes:
        ax.grid(axis="y")
        ax.tick_params(axis="both", pad=6)
    return fig, axes


def logarithmic(ax):
    ax.set_yscale("log")
    ax.yaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:,.0f}" if x >= 1 else f"{x:g}"))


def trio(ax, series, labels=LABELS):
    for i, (name, values) in enumerate(series):
        ax.plot(
            range(len(labels)),
            values,
            linewidth=2.1,
            markersize=6,
            marker=("o", "s", "D")[i],
            label=name,
            color=HUES[i],
            markeredgecolor="white",
            markeredgewidth=0.75,
        )
    ax.set_xticks(range(len(labels)), labels)
    ax.margins(0.11, 0.22)
    ax.legend(loc="upper left", ncols=1)


def bars(ax, series, labels=LABELS, *, value_format=None):
    width = 0.72 / len(series)
    for i, (name, values) in enumerate(series):
        columns = ax.bar(
            [j + (i - (len(series) - 1) / 2) * width for j in range(len(labels))],
            values,
            width=width * 0.90,
            label=name,
            color=HUES[i],
        )
        if ax.get_yscale() == "linear":
            ax.bar_label(
                columns,
                fmt=value_format or ("%.1f" if max(values) < 100 else "%.0f"),
                padding=3,
                fontsize=8,
                color=HUES[i],
            )
        else:
            ax.bar_label(
                columns,
                labels=[
                    f"{x:.3f}" if x < 1 else f"{x:.1f}" if x < 1000 else f"{x:,.0f}" for x in values
                ],
                padding=3,
                fontsize=8,
                color=HUES[i],
            )
    ax.set_xticks(range(len(labels)), labels)
    ax.margins(0.09, 0.25)
    ax.legend(loc="upper left", ncols=min(3, len(series)), columnspacing=1)


def save(fig, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(target, dpi=165, metadata={"Software": "MedProvenance"})
    plt.close(fig)


def hashing(rows, extra, directory):
    primary = sorted((r for r in rows if r["objects"] == 100000), key=lambda r: r["utc"])
    aug = sorted(extra, key=lambda r: r["utc"])
    require(len(primary) == 30 and len(aug) == 6, "缺少时间序列")
    fig, (left, right) = pair(
        "E3    /    100K MR、SEG、SR",
        "同机按时间顺序观察复制、读取与摘要耗时",
        "每个点代表一次十万文件批次。左图含准备时间，右图单列首次读取与摘要计算。虚线右侧为六次补测，不并入原定五轮。",
    )
    timeline = primary + aug
    seq = range(1, len(timeline) + 1)
    left.plot(
        seq,
        [v["prep_ns"] / 1e9 for v in timeline],
        color=OCHRE,
        marker=".",
        lw=1.45,
        label="新建副本",
    )
    left.plot(
        seq,
        [v["independent_copy"]["wall_ns"] / 1e9 for v in timeline],
        color=BLUE,
        marker=".",
        lw=1.45,
        label="首次读取",
    )
    left.plot(
        seq,
        [v["immediate_reread"]["wall_ns"] / 1e9 for v in timeline],
        color=TEAL,
        marker=".",
        lw=1.45,
        label="立即复读",
    )
    left.set_title("各步骤墙钟时间（秒）", loc="left", pad=13)
    left.set_ylim(bottom=0)
    left.legend(loc="upper right")
    right.set_title("首次读取与摘要计算（秒）", loc="left", pad=13)
    for name, color in zip(ENGINES, HUES, strict=True):
        for token, marker in (("SHA-256", "o"), ("BLAKE3", "^")):
            pairs = [
                (i, r["independent_copy"]["wall_ns"] / 1e9)
                for i, r in enumerate(timeline, 1)
                if r["engine"] == name and r["algorithm"] == token
            ]
            right.scatter(
                *zip(*pairs, strict=True),
                s=43,
                marker=marker,
                color=color,
                edgecolor="white",
                linewidth=0.7,
                label=f"{ENGINES[name]} · {token}",
            )
    right.set_ylim(bottom=0)
    right.legend(ncols=2, loc="upper right", columnspacing=0.8, handletextpad=0.25)
    for ax in (left, right):
        ax.axvline(30.5, ymax=0.7, color=GREY, ls="--", lw=1.15)
        ax.set_xticks([1, 6, 12, 18, 24, 30, 36])
        ax.set_xlim(0, 37)
        ax.set_xlabel("采集顺序", labelpad=7)
    save(fig, directory / "hashing.png")


def versioning(data, directory):
    series = sorted(
        (
            r
            for r in data["versions"]
            if not r["growth"] and r["depth"] == 10 and r["permille"] == 10
        ),
        key=lambda r: r["n"],
    )
    require([r["n"] for r in series] == SIZES, "版本规模不齐")
    fig, (left, right) = pair(
        "E1    /    E1a",
        "内容寻址减少重复的文件字节，历史索引可复用已有前缀",
        "稳定规模，初始版本后再提交 10 次，每次变化 1%。左图仅含 128 字节合成文件。"
        "右图的增量路径已备好前缀，重新启动时保留一半前缀。",
    )
    left.set_title("累计文件写入（MiB，对数轴）", loc="left", pad=13)
    logarithmic(left)
    trio(
        left,
        [
            ("每版复制", [r["copy_bytes"] / MIB for r in series]),
            ("内容寻址", [r["unique_bytes"] / MIB for r in series]),
        ],
    )
    hist = sorted(
        (
            r
            for r in data["history"]
            if not r["growth"]
            and r["depth"] == 10
            and r["permille"] == 10
            and r["kind"] == "OBJECT_HISTORY"
        ),
        key=lambda v: v["n"],
    )
    right.set_title("对象历史索引准备（毫秒，对数轴）", loc="left", pad=13)
    logarithmic(right)
    trio(
        right,
        [
            (label, [r["p50_ms"] for r in hist if r["mode"] == key])
            for label, key in (("从头重建", "full"), ("新增一版", "warm"), ("重启恢复", "cold"))
        ],
    )
    save(fig, directory / "versioning.png")


def incremental(data, batches, directory):
    fig, (left, right) = pair(
        "E1d    /    Merkle v1",
        "哈希调用减少后，复制与序列化仍有成本",
        "每批固定改动 3 项。左图为五轮中位数，右图按步骤取五轮平均值。"
        "父缓存已建立，另计初始化、持久化与读回，未计数据库提交。",
    )
    modes = [("原位替换", "replace"), ("尾部追加", "append"), ("中间增删", "insert")]
    totals = sorted((r for r in data["l0"] if r["amount"] == 3), key=lambda r: r["n"])
    require(len(totals) == 9, "缺少固定改动量对照")
    left.set_title("本次 SHA-256 调用次数（对数轴）", loc="left", pad=13)
    logarithmic(left)
    trio(left, [(name, [r["calls"] for r in totals if r["mode"] == key]) for name, key in modes])
    right.set_title("100K 已有缓存时的分项耗时（毫秒）", loc="left", pad=13)
    chosen = [r for r in batches if r["n"] == 100000 and r["amount"] == 3]
    previous = [0.0] * len(modes)
    for color, (title, keys) in zip(
        HUES,
        [
            ("复制", ("copy_cost",)),
            ("更新树", ("update",)),
            ("条目与清单", ("entry_update", "cached_manifest")),
        ],
        strict=True,
    ):
        values = [
            statistics.mean(
                sum(r[key]["wall_ns"] for key in keys) / 1e6 for r in chosen if r["mode"] == mode
            )
            for _, mode in modes
        ]
        right.bar(range(3), values, bottom=previous, width=0.58, color=color, label=title)
        previous = [x + y for x, y in zip(previous, values, strict=True)]
    for i, total in enumerate(previous):
        right.annotate(
            f"{total:.1f}",
            (i, total),
            xytext=(0, 5),
            textcoords="offset points",
            ha="center",
            fontsize=9,
        )
    right.set_xticks(range(3), [name for name, _ in modes])
    right.set_ylim(0, max(previous) * 1.28)
    right.legend(loc="upper left", ncols=3, columnspacing=1, handletextpad=0.5)
    save(fig, directory / "incremental.png")


def competing(data, directory):
    fig, axes = pair(
        "E1b    /    10K",
        "同一分支与分散分支的持续提交表现",
        "每个配置五轮，每轮 100 个逻辑提交。横轴为并发数。"
        "吞吐量按成功数除以总排空时间统计，失败和有限重试均计入分母。",
    )
    for ax, metric, caption in zip(
        axes,
        ("successes_per_s", "cas_failure"),
        ("每秒成功提交数", "定稿时分支头已移动的比例"),
        strict=True,
    ):
        ax.set_title(caption, loc="left", pad=13)
        for idx, (refs, overlap) in enumerate(((1, 0), (1, 10), (4, 0), (4, 10))):
            chosen = sorted(
                (
                    x
                    for x in data["contention"]
                    if x["n"] == 10000
                    and not x["sync"]
                    and x["refs"] == refs
                    and x["overlap"] == overlap
                ),
                key=lambda v: v["workers"],
            )
            ax.plot(
                [x["workers"] for x in chosen],
                [x[metric] for x in chosen],
                color=BLUE if refs == 1 else TEAL,
                label=f"{refs} 条 Ref · 重叠 {overlap}%",
                marker=("o", "D", "s", "^")[idx],
                lw=2,
                ls="--" if overlap else "-",
                markeredgecolor="white",
                markeredgewidth=0.7,
            )
        ax.set_xscale("log", base=2)
        ax.set_xticks([1, 2, 4, 8, 16], ["1", "2", "4", "8", "16"])
        ax.margins(0.07, 0.17)
        ax.legend(
            loc="best",
            fontsize=8.5,
            frameon=True,
            facecolor="white",
            edgecolor="none",
            framealpha=0.96,
        )
    axes[1].yaxis.set_major_formatter(PercentFormatter(xmax=1))
    axes[1].set_ylim(-0.04, 1.07)
    axes[1].set_yticks([i / 5 for i in range(6)])
    save(fig, directory / "competition.png")


def sparse(data, directory):
    fig, (left, right) = pair(
        "E1e    /    本地授权子集",
        "首次显示与后续取件分开衡量",
        "左图为真实输入的首张切片解码完成时间，全量导出每组一次，其余为五轮中位数。"
        "右图使用合成快照、111 份文件和回环网络。",
    )
    rows = sorted(data["real"], key=lambda x: x["group"] != "mr")
    left.set_title("从请求到解码首张切片（秒，对数轴）", loc="left", pad=13)
    left.set_xscale("log")
    left.grid(False, axis="y")
    left.grid(axis="x")
    left.set_xlim(0.07, 4200)
    left.set_ylim(-0.5, 1.68)
    left.set_xticks([0.1, 1, 10, 100, 1000], ["0.1", "1", "10", "100", "1,000"])
    left.set_yticks([1, 0], ["100K MR", "46 份\nNIfTI"])
    for i, (label, values) in enumerate(
        (
            ("全量导出", [x["whole_frame_s"] for x in rows if x["mode"] == "ORIGIN"]),
            ("稀疏回源", [x["first_frame_ms"] / 1000 for x in rows if x["mode"] == "ORIGIN"]),
            ("稀疏本机", [x["first_frame_ms"] / 1000 for x in rows if x["mode"] == "LOCAL"]),
        )
    ):
        y = [1 + (1 - i) * 0.25, (1 - i) * 0.25]
        left.scatter(
            values, y, color=HUES[i], label=label, marker=("o", "s", "D")[i], s=41, zorder=3
        )
        for x, pos in zip(values, y, strict=True):
            left.annotate(
                f"{x:.3f}" if x < 1 else f"{x:.2f}",
                (x, pos),
                xytext=(8, 0),
                textcoords="offset points",
                va="center",
                fontsize=9,
                color=HUES[i],
            )
    left.legend(loc="upper left", ncols=3, columnspacing=1, handletextpad=0.25)
    right.set_title("固定子集单次取件 p95（毫秒）", loc="left", pad=13)
    cache = sorted(data["cache"], key=lambda x: x["n"])
    bars(
        right,
        [
            (title, [x["p95_ms"] for x in cache if x["source"] == key])
            for title, key in (("回源", "ORIGIN"), ("实验室", "LAN"), ("本机", "LOCAL"))
        ],
    )
    save(fig, directory / "sparse.png")


def proofs(data, directory):
    fig, (left, right) = pair(
        "E4b    /    四验证者 QBFT",
        "从可信事件核对成员证明与完整快照",
        "每个规模发布一次、重复核验五次。分片取件只含证明、定位信息和清单，"
        "FULL 还会重放历史并读回当前文件。兄弟摘要不含条目和协议字段。",
    )
    rows = data["proofs"]
    left.set_title("成员证明的不同字节口径", loc="left", pad=13)
    bars(
        left,
        [
            ("兄弟摘要", [r["lower_bytes"] + r["upper_bytes"] for r in rows]),
            ("规范证明", [r["canonical_bytes"] for r in rows]),
            ("响应正文", [r["response_bytes"] for r in rows]),
        ],
    )
    right.set_title("中位耗时（毫秒，对数轴）", loc="left", pad=13)
    logarithmic(right)
    bars(
        right,
        [
            (label, [r[key] for r in rows])
            for label, key in (
                ("离线验真", "proof_ms"),
                ("分片含取件", "with_requests_ms"),
                ("完整核验", "full_ms"),
            )
        ],
    )
    save(fig, directory / "proofs.png")


def online_points(rows):
    by_key = {(r["n"], r["depth"]): r for r in rows}
    require(len(rows) == len(by_key), "在线历史图的观测点重复")
    keys = [(n, h) for n in (10000, 100000) for h in (1, 10, 100)]
    require(all(k in by_key for k in keys), "在线历史图缺少指定规模或深度")
    points = [by_key[k] for k in keys]
    require(
        [r["repeats"] for r in points] == [5, 5, 5, 5, 5, 1],
        "在线历史图缺少完整的重复或边界观测",
    )
    return points[:3], points[3:]


def online(data, directory):
    regular, edge = online_points(data["online"])
    fig, (left, right) = pair(
        "E4    /    在线历史",
        "版本逐步增加时的登记等待与取证量",
        "H 为根后新增提交数。同一历史内的检查点共享前缀。常规点取五轮中位数，"
        "星号标明单次边界观测。证据 ZIP 不含影像文件。",
    )
    left.set_title("10K 成员 · 耗时（秒）", loc="left", pad=13)
    bars(
        left,
        [
            (label, [r[key] / 1000 for r in regular])
            for label, key in (
                ("发布", "publish_ms"),
                ("首次登记", "first_total_ms"),
                ("再次登记", "warm_ms"),
            )
        ],
        labels=["H = 1", "H = 10", "H = 100"],
        value_format="%.1f",
    )
    right.set_title("100K 成员 · 协议材料（MiB，对数轴）", loc="left", pad=13)
    logarithmic(right)
    # 三组材料大小相差数个数量级，统一以 MiB 展示。
    bars(
        right,
        [
            (label, [r[key] / MIB for r in edge])
            for label, key in (
                ("描述", "descriptor_bytes"),
                ("唯一原文", "payload_bytes"),
                ("ZIP", "zip_bytes"),
            )
        ],
        labels=["H = 1", "H = 10", "H = 100 *"],
    )
    save(fig, directory / "online.png")


def render(records, output):
    style()
    data = summarize(records)
    hashing(records["e3"], records["sensitivity"], output)
    versioning(data, output)
    incremental(data, records["l0"], output)
    competing(data, output)
    sparse(data, output)
    proofs(data, output)
    online(data, output)


if __name__ == "__main__":
    render(read(DEST), FIGURES)
