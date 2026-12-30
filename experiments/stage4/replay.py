"""仅接受从独立渠道核对过的本机合成实验回执。独立复演不读取原输出或线上服务。"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for relative in (
    "packages/sdk-python/src",
    "services/imaging-worker/src",
    "docs/reference",
    "experiments/stage4",
):
    sys.path.insert(0, str(ROOT / relative))

from evidence import check_geometry, verify_record  # noqa: E402
from materials import image_identity, open_bundle, restore_image  # noqa: E402

from medprovenance_sdk.proof import require  # noqa: E402
from mvm_imaging_worker.research.engine import (  # noqa: E402
    ProcessingError,
    Recipe,
    read_config,
    sha,
)


def replay(folder: Path, expected: str, restore: bool) -> str:
    record = open_bundle(folder, expected)
    verify_record(record)
    recipe = Recipe(**record["recipe"])
    cfg = read_config(folder / "config.json", recipe.config_digest)
    source = (folder / "input.nii").read_bytes()
    require(sha(source) == record["input_state"]["sha256"])
    if restore:
        restore_image(folder, recipe.image_digest, record["files"]["image.tar"])
    require(image_identity("sha256:" + recipe.image_digest) == recipe.image_digest)
    output = recipe.crop(cfg, source)
    index = check_geometry(source, output, cfg, record["input_state"], record["output_state"])
    require(index == record["roi_index_xyz"])
    return sha(output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--receipt-sha256", required=True)
    parser.add_argument("--restore-image", action="store_true", help="载入已核对的本机镜像归档")
    args = parser.parse_args()
    try:
        digest = replay(args.archive.resolve(strict=True), args.receipt_sha256, args.restore_image)
    except ProcessingError as exc:
        sys.exit("处理失败 " + str(exc))
    except FileNotFoundError:
        sys.exit("复演依赖或归档材料缺失")
    except subprocess.SubprocessError:
        sys.exit("无法取回固定 Git 版本或镜像")
    except (ValueError, OSError, TypeError, KeyError, AssertionError):
        sys.exit("材料、记录、空间位置或结果核验失败")
    print("LOCAL_SNAPSHOT REPLAY PASS", digest)


if __name__ == "__main__":
    main()
