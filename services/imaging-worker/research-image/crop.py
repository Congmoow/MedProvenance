"""仅处理一种已知几何的合成 NIfTI，标准输出只写结果文件。"""

import hashlib
import json
import math
import random
import signal
import struct
import sys
from pathlib import Path

import SimpleITK as sitk

LIMIT = 16 * 1024 * 1024


def dimensions(data: bytes) -> tuple[int, ...]:
    """限制为无扩展、毫米、无缩放、轴对齐且两种空间变换一致的 int16 体数据。"""
    if len(data) < 352 or len(data) > LIMIT:
        raise ValueError

    def fields(offset: int, fmt: str) -> tuple:
        return struct.unpack_from("<" + fmt, data, offset)

    count, *size = fields(40, "4h")
    qfac, x, y, z = fields(76, "4f")
    i, j, k = fields(268, "3f")
    if (
        fields(0, "i") != (348,)
        or data[344:352] != b"n+1\x00\x00\x00\x00\x00"
        or count != 3
        or min(size) <= 0
        or len(data) != 352 + math.prod(size) * 2
        or fields(70, "2h") != (4, 16)
        or fields(108, "3f") != (352, 1, 0)
        or data[123] & 7 != 2
        or fields(252, "2h") != (1, 1)
        or fields(256, "3f") != (0, 0, 0)
        or qfac != 1
        or not all(math.isfinite(n) for n in (x, y, z, i, j, k))
        or min(x, y, z) <= 0
        or fields(280, "12f") != (x, 0, 0, i, 0, y, 0, j, 0, 0, z, k)
    ):
        raise ValueError
    return tuple(size)


def main() -> None:
    signal.alarm(45)
    header = json.loads(sys.stdin.buffer.readline(1024))
    if (
        set(header) != {"config", "processor_sha256"}
        or header["processor_sha256"] != hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        or sys.version_info[:3] != (3, 12, 16)
        or sitk.Version_VersionString() != "2.6.0"
    ):
        sys.exit(43)
    config = header["config"]
    seed, size = config["seed"], config["size_xyz"]
    if (
        set(config) != {"seed", "size_xyz", "operation"}
        or config["operation"] != "simpleitk-roi-v1"
        or type(seed) is not int
        or not 0 <= seed < 2**32
        or not isinstance(size, list)
        or len(size) != 3
        or any(type(n) is not int or n < 1 or n > 256 for n in size)
    ):
        raise ValueError
    data = sys.stdin.buffer.read(LIMIT + 1)
    shape = dimensions(data)
    if any(n > d for n, d in zip(size, shape, strict=True)):
        sys.exit(42)
    generator = random.Random(seed)
    index = [generator.randrange(d - n + 1) for d, n in zip(shape, size, strict=True)]
    sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(1)
    source, result = Path("/tmp/in.nii"), Path("/tmp/out.nii")
    source.write_bytes(data)
    volume = sitk.ReadImage(str(source), imageIO="NiftiImageIO")
    if volume.GetSize() != shape or volume.GetPixelID() != sitk.sitkInt16:
        raise ValueError
    cropped = sitk.RegionOfInterest(volume, size, index)
    sitk.WriteImage(cropped, str(result), useCompression=False)
    output = result.read_bytes()
    if dimensions(output) != tuple(size):
        raise ValueError
    sys.stdout.buffer.write(output)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, TypeError, KeyError, RuntimeError, OSError, struct.error):
        sys.exit(41)
