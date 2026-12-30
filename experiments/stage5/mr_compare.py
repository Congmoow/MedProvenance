"""独立核对本机两路 MR 语义。输入为私有材料，输出仅含合计。"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mr_qc import LIMIT, ROOT, totals  # noqa: E402


def read(path: Path):
    return json.loads(path.read_text(encoding="utf8"))


def check(value, description):
    if not value:
        raise ValueError(description)


def compare(db, binary: bytes, expected: dict, *, progress=False):
    db.execute("PRAGMA query_only=ON")
    with db:
        db.execute("BEGIN")
        profile = json.loads(db.execute("SELECT data FROM profile WHERE id=1").fetchone()[0])
        check(profile["source"] == expected, "质检使用的选集不同")
        check(len(binary) == (1 + expected["objects"]) * 32, "同步摘要长度不符")
        check(binary[:32].hex() == expected["selection_digest"], "同步摘要来自另一选集")
        count = different = 0
        for pos, status, frames, regions, value, detected, declared in db.execute(
            "SELECT position,status,frames,regions,semantic,detected,declared "
            "FROM checks ORDER BY position"
        ):
            check(pos == count and pos < expected["objects"], "质检位置有重复、间断或越界")
            check(
                status in {"PASS", "REVIEW", "QUARANTINED"}
                and frames >= 1
                and regions >= 0
                and declared in (0, 1)
                and detected in (0, 1)
                and detected == int(regions > 0)
                and (status == "QUARANTINED") == bool(detected or declared),
                "质检结论与风险计数不符",
            )
            count += 1
            different += int(binary[count * 32 : (count + 1) * 32].hex() != value)
        check(progress or count == expected["objects"], "尚有成员未完成质检")
        summary = totals(db)
        check(summary["inspected"] == count, "检查计数不符")
    return profile, {
        **summary,
        "semantic_mismatches": different,
        "remaining": expected["objects"] - count,
    }


def review(args):
    folder = args.inspection.resolve(strict=True)
    observed = read(args.review / "stage-review.json")
    check(not observed["pilot"] and observed["objects"] == LIMIT, "不接受试跑或缩小的选集")
    keys = ("objects", "unique_files", "bytes", "cases", "selection_digest")
    expected = {k: observed[k] for k in keys}
    reference = ROOT / "docs/reviews/stage3/raw/real-read.jsonl"
    check(
        any(
            row["group"] == "mr"
            and row["design"] == observed["design"]
            and all(row[k] == v for k, v in expected.items())
            for row in map(json.loads, reference.read_text("utf8").splitlines())
        ),
        "未找到相同的归档输入",
    )
    path = (folder / "mr-local.sqlite3").resolve(strict=True)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
        profile, counts = compare(
            db, (args.review / "header-digests.bin").read_bytes(), expected, progress=args.progress
        )
    if not args.progress:
        final = read(folder / "mr-summary.json")
        summary = {k: v for k, v in counts.items() if k not in {"semantic_mismatches", "remaining"}}
        check(
            final["profile"] == profile and final["local_inspection"] == summary,
            "质检报告和实际记录不符",
        )
    print(json.dumps(counts, sort_keys=True))
    check(not counts["semantic_mismatches"], "存在语义摘要分歧，保留复核")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review", type=Path, required=True)
    parser.add_argument("--inspection", type=Path, required=True)
    parser.add_argument("--progress", action="store_true", help="只核对已完成部分，不代表全量通过")
    args = parser.parse_args()
    try:
        review(args)
    except ValueError as exc:
        sys.exit(str(exc) if type(exc) is ValueError else "输入材料格式无效")
    except (KeyError, TypeError, OSError, sqlite3.Error):
        sys.exit("缺少可用的检查材料")
