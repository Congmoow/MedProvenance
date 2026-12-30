"""E3 隔离进程。路径仅由本地标准输入传递，返回受控定长测量。"""

from __future__ import annotations

import ctypes as c
import hashlib
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import blake3
import orjson

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PLAN, peak_bytes, require, wall  # noqa: E402


class Measure(c.Structure):
    _fields_ = [
        ("size", c.c_uint64),
        ("io", c.c_uint64),
        ("compute", c.c_uint64),
        ("total", c.c_uint64),
        ("digest", c.c_uint8 * 32),
    ]


def file_time(path, algorithm):
    start = wall()
    digest = hashlib.sha256() if algorithm == "SHA-256" else blake3.blake3()
    size = 0
    compute = 0
    begin = wall()
    with open(path, "rb", buffering=0) as source:
        io = wall() - begin
        block = bytearray(PLAN["e3"]["block_size"])
        view = memoryview(block)
        while True:
            before = wall()
            count = source.readinto(block)
            io += wall() - before
            if not count:
                break
            before = wall()
            digest.update(view[:count])
            compute += wall() - before
            size += count
    before = wall()
    raw = digest.digest()
    compute += wall() - before
    return size, io, compute, wall() - start, raw.hex()


def run(engine, job):
    algorithm = job["Algorithm"]
    paths = job["Paths"]
    concurrency = job["Workers"]
    require(algorithm in PLAN["e3"]["algorithms"] and paths and concurrency >= 1, "输入不符合计划")
    if engine == "RUST_C_ABI_RAYON":
        library = Path(os.environ["MVM_HASH_LIBRARY"])
        require(library.is_absolute() and library.is_file(), "无法取得原生库")
        fn = c.CDLL(str(library)).mvm_benchmark_hash_files_single
        fn.argtypes = [
            c.c_char_p,
            c.c_size_t,
            c.c_size_t,
            c.c_uint8,
            c.c_size_t,
            c.POINTER(Measure),
        ]
        fn.restype = c.c_int32
        names = b"\0".join(os.fsencode(x) for x in paths)
        result = (Measure * len(paths))()
        start = time.process_time_ns()
        begin = wall()
        code = fn(names, len(names), len(paths), int(algorithm == "BLAKE3"), concurrency, result)
        elapsed = wall() - begin
        cpu = time.process_time_ns() - start
        require(code == 0, "原生测量失败")
        peak = peak_bytes()
        values = [(v.size, v.io, v.compute, v.total, bytes(v.digest).hex()) for v in result]
    elif engine == "PYTHON_HASHLIB":
        start = time.process_time_ns()
        begin = wall()
        with ThreadPoolExecutor(concurrency) as pool:
            values = list(pool.map(lambda path: file_time(path, algorithm), paths))
        elapsed = wall() - begin
        cpu = time.process_time_ns() - start
        peak = peak_bytes()
    else:
        raise ValueError("未知引擎")
    return dict(wall=elapsed, cpu=cpu, peak=peak, values=values)


if __name__ == "__main__":
    try:
        sys.stdout.buffer.write(
            orjson.dumps(run(sys.argv[1], orjson.loads(sys.stdin.buffer.read())))
        )
    except Exception as error:
        print("文件测量未通过", type(error).__name__, file=sys.stderr)
        raise SystemExit(1) from None
