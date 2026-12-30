"""受信任的本地 Rust C ABI。库的路径只能由部署环境提供。"""

from __future__ import annotations

import ctypes as c
import os
import threading
import weakref
from collections.abc import Callable, Iterable
from concurrent.futures import CancelledError
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

_P = c.c_void_p
_N = c.c_size_t
_U64 = c.c_uint64
_Digest = c.c_uint8 * 32
_Stop = c.CFUNCTYPE(c.c_uint8)


@dataclass(frozen=True)
class FileDigest:
    sha256: str
    size: int
    io_ns: int
    hash_ns: int


class NativeError(ValueError):
    def __init__(self, status: int):
        self.status = status
        super().__init__(f"原生校验拒绝输入，状态 {status}")


def _check(code: int) -> None:
    if code == 8:
        raise CancelledError()
    if code == 6:
        raise OSError("无法完整读取输入文件")
    if code == 7:
        raise RuntimeError("原生校验库内部错误")
    if code:
        raise NativeError(code)


def _digest(data: bytes) -> bytes:
    if len(data) != 64 or any(x not in b"0123456789abcdef" for x in data):
        raise ValueError("需要规范的小写 SHA-256 摘要")
    return bytes.fromhex(data.decode("ascii"))


class MerkleBuilder:
    """一个句柄只用于一棵树，定稿后禁止继续追加。"""

    def __init__(self, lib: c.CDLL, capacity: int = 0):
        if not 0 <= capacity <= 10_000_000:
            raise ValueError("初始容量超出范围")
        self._lock = threading.Lock()
        self._lib = lib
        self._done = False
        self._handle = lib.mvm_merkle_builder_new(capacity)
        if not self._handle:
            raise MemoryError("无法创建原生树")
        self._release = weakref.finalize(self, lib.mvm_merkle_builder_free, self._handle)

    def __enter__(self) -> MerkleBuilder:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            self._release()

    def _ensure_open(self) -> None:
        if not self._release.alive or self._done:
            raise ValueError("树已关闭或定稿")

    def push(self, raw: bytes) -> bytes:
        with self._lock:
            self._ensure_open()
            leaf = _Digest()
            _check(self._lib.mvm_merkle_builder_push_entry_json(self._handle, raw, len(raw), leaf))
            return bytes(leaf)

    def push_leaf(self, object_id: str, leaf: bytes) -> None:
        if len(leaf) != 32 or not object_id:
            raise ValueError("需要对象 ID 和 32 字节摘要")
        oid = object_id.encode("utf-8")
        with self._lock:
            self._ensure_open()
            _check(self._lib.mvm_merkle_builder_push_leaf_hash(self._handle, oid, len(oid), leaf))

    def finish(self) -> tuple[str, int, int]:
        with self._lock:
            self._ensure_open()
            self._done = True
            root, count, levels = _Digest(), _N(), _N()
            _check(
                self._lib.mvm_merkle_builder_finalize(
                    self._handle, root, c.byref(count), c.byref(levels)
                )
            )
            return bytes(root).hex(), count.value, levels.value


class NativeHashEngine:
    def __init__(self, path: Path | str):
        library = Path(path)
        if not library.is_absolute():
            raise ValueError("请用绝对路径指定原生库")
        self._lib = c.CDLL(str(library.resolve(strict=True)))

        def bind(name: str, out: object, *ins: object) -> None:
            fn = getattr(self._lib, "mvm_" + name)
            fn.argtypes = list(ins)
            fn.restype = out

        status = c.c_int32
        bind("free_buffer", None, _P, _N)
        bind("canonical_jcs", status, c.c_char_p, _N, c.POINTER(_P), c.POINTER(_N))
        for operation in ("sha256_bytes", "sha256_canonical_jcs", "merkle_leaf_hash_v1"):
            bind(operation, status, c.c_char_p, _N, _P)
        file_args = [c.c_char_p, _N, _P, c.POINTER(_U64), c.POINTER(_U64), c.POINTER(_U64)]
        bind("hash_file_sha256", status, *file_args)
        bind("hash_file_sha256_cancelable", status, *file_args, _Stop)
        bind("merkle_builder_new", _P, _N)
        bind("merkle_builder_free", None, _P)
        bind("merkle_builder_push_entry_json", status, _P, c.c_char_p, _N, _P)
        bind("merkle_builder_push_leaf_hash", status, _P, c.c_char_p, _N, c.c_char_p)
        bind("merkle_builder_finalize", status, _P, _P, c.POINTER(_N), c.POINTER(_N))
        bind("merkle_v2_root_from_shards", status, c.c_char_p, _N, _P, c.POINTER(_N), c.POINTER(_N))
        bind("verify_merkle_v2_proof", status, c.c_char_p, _N, c.c_char_p, c.POINTER(c.c_uint8))

    def canonicalize(self, raw: bytes) -> bytes:
        ptr, size = _P(), _N()
        _check(self._lib.mvm_canonical_jcs(raw, len(raw), c.byref(ptr), c.byref(size)))
        try:
            if not ptr or not size.value:
                raise RuntimeError("未返回规范 JSON")
            return c.string_at(ptr, size.value)
        finally:
            self._lib.mvm_free_buffer(ptr, size)

    @staticmethod
    def _bytes(fn: Callable[..., int], raw: bytes) -> bytes:
        out = _Digest()
        _check(fn(raw, len(raw), out))
        return bytes(out)

    def sha256(self, raw: bytes) -> str:
        return self._bytes(self._lib.mvm_sha256_bytes, raw).hex()

    def digest(self, raw: bytes) -> str:
        return self._bytes(self._lib.mvm_sha256_canonical_jcs, raw).hex()

    def leaf(self, raw: bytes) -> bytes:
        return self._bytes(self._lib.mvm_merkle_leaf_hash_v1, raw)

    def hash_file(self, path: Path | str, cancelled: threading.Event | None = None) -> FileDigest:
        raw = os.path.abspath(path).encode("utf8")
        out, size, io, compute = _Digest(), _U64(), _U64(), _U64()
        args = raw, len(raw), out, c.byref(size), c.byref(io), c.byref(compute)
        if cancelled is None:
            code = self._lib.mvm_hash_file_sha256(*args)
        else:
            stop = _Stop(cancelled.is_set)
            code = self._lib.mvm_hash_file_sha256_cancelable(*args, stop)
        _check(code)
        return FileDigest(bytes(out).hex(), size.value, io.value, compute.value)

    def tree(self, capacity: int = 0) -> MerkleBuilder:
        return MerkleBuilder(self._lib, capacity)

    def case_root(self, entries: Iterable[bytes]) -> str:
        with self.tree() as tree:
            for entry in entries:
                tree.push(entry)
            return tree.finish()[0]

    def dataset_root(self, shards: bytes) -> str:
        out, count, levels = _Digest(), _N(), _N()
        _check(
            self._lib.mvm_merkle_v2_root_from_shards(
                shards, len(shards), out, c.byref(count), c.byref(levels)
            )
        )
        return bytes(out).hex()

    def verify(self, proof: bytes, trusted_root: str) -> bool:
        out = c.c_uint8()
        root = _digest(trusted_root.encode("ascii"))
        code = self._lib.mvm_verify_merkle_v2_proof(proof, len(proof), root, c.byref(out))
        if code in (2, 3, 4):
            return False
        _check(code)
        return out.value == 1


@lru_cache(maxsize=4)
def _load(path: str) -> NativeHashEngine:
    return NativeHashEngine(path)


def configured_engine() -> NativeHashEngine | None:
    mode = os.environ.get("MVM_HASH_ENGINE", "managed").strip().lower()
    if mode in ("", "managed"):
        return None
    if mode not in ("auto", "native"):
        raise ValueError("MVM_HASH_ENGINE 仅支持 managed、native 或 auto")
    setting = os.environ.get("MVM_HASH_LIBRARY", "")
    if not setting or not Path(setting).is_file():
        if mode == "auto":
            return None
        raise FileNotFoundError("未配置 MVM_HASH_LIBRARY 或库不存在")
    return _load(setting)
