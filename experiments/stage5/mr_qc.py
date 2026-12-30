"""对授权的固定 MR 选集执行本机深度质检。只写位置、计数和语义摘要，不写像素或识别文本。"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import sqlite3
import sys
import time
import warnings
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing, redirect_stderr, redirect_stdout
from importlib import metadata, util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVICE = ROOT / "services/imaging-worker/src"
sys.path[:0] = [str(SERVICE), str(ROOT / "experiments/stage3")]
LIMIT = 100_000


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def identity_for(source: dict) -> dict:
    libs = ["pydicom", "numpy", "opencv-python", "rapidocr-onnxruntime", "onnxruntime"]
    origin = util.find_spec("rapidocr_onnxruntime")
    if not origin or not origin.origin:
        raise ValueError("缺少本机 OCR 引擎")
    models = Path(origin.origin).parent / "models"
    code = SERVICE / "mvm_imaging_worker"
    files = [Path(__file__), code / "deep_qc.py", code / "semantics.py"]
    weights = sorted(models.glob("*.onnx"))
    if not weights:
        raise ValueError("未找到模型，禁止使用空检查配置")
    return {
        "source": source,
        "versions": {name: metadata.version(name) for name in libs},
        "code": {f.name: sha(f.read_bytes().replace(b"\r\n", b"\n")) for f in files},
        "models": {f.name: sha(f.read_bytes()) for f in weights},
    }


def load_source(datasets: Path):
    from common import existing, identity, sample_info
    from real_read import DESIGN, PLAN, select

    group = next(g for g in PLAN["groups"] if g["name"] == "mr")
    samples = select(group, False, datasets)
    info = sample_info(samples)
    history = existing(ROOT / "docs/reviews/stage3/raw/real-read.jsonl")
    if len(samples) != LIMIT or not any(
        r["group"] == "mr" and r["design"] == DESIGN and all(r[k] == v for k, v in info.items())
        for r in history
    ):
        raise ValueError("实际输入不符合固定 MR 选集")
    return samples, identity_for(info), identity()


def initialize() -> None:
    import cv2

    from mvm_imaging_worker.deep_qc import _ocr

    cv2.setNumThreads(1)
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        _ocr()


def inspect(task: tuple) -> tuple:
    from mvm_imaging_worker.deep_qc import inspect_file

    index, path, length, expected = task
    try:
        data = path.read_bytes()
    except OSError:
        raise RuntimeError("原文不可读取，本批次保留待续") from None
    if len(data) != length or sha(data) != expected:
        raise ValueError("原文与已固定清单不一致")
    with warnings.catch_warnings(), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        warnings.simplefilter("ignore")
        result = inspect_file(io.BytesIO(data), "DICOM", [])
    if result["outcome"] not in {"PASS", "REVIEW", "QUARANTINED"} or result["frames"] < 1:
        raise ValueError("未完成像素解码")
    return (
        index,
        result["outcome"],
        result["frames"],
        result["regions"],
        result["semantic"],
        int("PIXEL_TEXT" in result["findings"]),
        int("DECLARED_BURNED_IN" in result["findings"]),
    )


def bind(db: sqlite3.Connection, profile: dict) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS profile(id INTEGER PRIMARY KEY CHECK(id=1), data TEXT)")
    db.execute("""CREATE TABLE IF NOT EXISTS checks(
        position INTEGER PRIMARY KEY, status TEXT NOT NULL, frames INTEGER NOT NULL,
        regions INTEGER NOT NULL,
        semantic TEXT NOT NULL, detected INTEGER NOT NULL, declared INTEGER NOT NULL)""")
    fingerprint = json.dumps(profile, sort_keys=True)
    db.execute("INSERT OR IGNORE INTO profile VALUES(1,?)", (fingerprint,))
    if db.execute("SELECT data FROM profile").fetchone() != (fingerprint,):
        raise ValueError("来源、算法或模型已改变，请在独立目录开始新批次")
    db.commit()


def totals(db: sqlite3.Connection) -> dict:
    row = db.execute("""SELECT count(*),sum(status='PASS'),sum(status='REVIEW'),
        sum(status='QUARANTINED'),sum(frames),sum(regions),sum(detected),sum(declared)
        FROM checks""").fetchone()
    keys = [
        "inspected",
        "passed",
        "review",
        "quarantined",
        "frames",
        "regions",
        "detected",
        "declared",
    ]
    return dict(zip(keys, (int(v or 0) for v in row), strict=True))


def scan(db, samples, workers: int, stop: int) -> dict:
    seen = {r[0] for r in db.execute("SELECT position FROM checks")}
    if any(i < 0 or i >= len(samples) for i in seen):
        raise ValueError("恢复位置超出范围")
    tasks = [(i, s.path, s.size, s.sha) for i, s in enumerate(samples) if i not in seen]
    if stop:
        tasks = tasks[:stop]
    if not tasks:
        return totals(db)
    started = time.monotonic()
    size = 128
    with ProcessPoolExecutor(max_workers=workers, initializer=initialize) as pool:
        for start in range(0, len(tasks), size):
            batch = tasks[start : start + size]
            # 写入以完成批为单位，中断时不补造通过结果。
            rows = list(pool.map(inspect, batch, chunksize=4))
            with db:
                db.executemany("INSERT INTO checks VALUES(?,?,?,?,?,?,?)", rows)
            n = start + len(batch)
            if n == size or n % 1024 == 0 or n == len(tasks):
                print(
                    "质检进度",
                    len(seen) + n,
                    "/",
                    len(samples),
                    "本次用时秒",
                    round(time.monotonic() - started, 1),
                    flush=True,
                )
    return totals(db)


def main() -> None:
    from common import sample_output

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--datasets", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--workers", type=int, choices=range(1, 7), default=3)
    parser.add_argument(
        "--stop-after", type=int, default=0, help="只检查指定数量的新对象，供恢复验收"
    )
    args = parser.parse_args()
    if args.stop_after < 0:
        parser.error("新增对象上限不能为负数")
    folder = sample_output(args.output, args.datasets)
    for variable in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ[variable] = "1"
    samples, profile, revision = load_source(args.datasets)
    with closing(sqlite3.connect(folder / "mr-local.sqlite3")) as db:
        bind(db, profile)
        print("选集和执行环境已固定，已完成", totals(db)["inspected"], flush=True)
        outcome = scan(db, samples, args.workers, args.stop_after)
    print(json.dumps(outcome), flush=True)
    if outcome["inspected"] == len(samples):
        summary = {"revision": revision, "profile": profile, "local_inspection": outcome}
        payload = (
            json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        ).encode()
        output = folder / "mr-summary.json"
        if output.exists():
            if output.read_bytes() != payload:
                raise ValueError("已有汇总不一致，保留旧文件")
        else:
            with output.open("xb") as handle:
                handle.write(payload)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        raise SystemExit("原文质检中断，类别 " + type(exc).__name__) from None
