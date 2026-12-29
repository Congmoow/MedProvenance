"""对授权 SEG 每份选择一个来源候选。只输出集合级的匹配与拒绝数量。"""

import argparse
import hashlib
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import pydicom

ROOT = Path(__file__).resolve().parents[2]
GROUPS = ("hcc-tace-seg", "lidc-idri", "lung-pet-ct-dx", "prostatex", "remind")


def checked(folder, row):
    relative = Path(row["rel_path"])
    if relative.anchor or ".." in relative.parts:
        raise ValueError("来源路径越界")
    path = (folder / relative).resolve(strict=True)
    if not path.is_relative_to(folder) or not path.is_file():
        raise ValueError("来源路径越界")
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != row["sha256"]:
            raise ValueError("样本已变化")
    return path


def candidates(folder, rows):
    sources = {
        r["sop_uid"]: r for r in rows if r.get("modality") in ("CT", "MR", "PT", "US", "CR", "DX")
    }
    for row in rows:
        if row.get("modality") != "SEG":
            continue
        path = checked(folder, row)
        header = pydicom.dcmread(path, stop_before_pixels=True)
        refs = []
        for frame, group in enumerate(header.get("PerFrameFunctionalGroupsSequence", [])):
            origins = [
                src
                for derive in group.get("DerivationImageSequence", [])
                for src in derive.get("SourceImageSequence", [])
            ]
            if len(origins) != 1:
                continue
            uid = origins[0].get("ReferencedSOPInstanceUID")
            if uid in sources and sources[uid]["patient_id"] == row["patient_id"]:
                refs.append((frame, uid))
        counts = Counter(uid for _, uid in refs)
        unique = next(((index, uid) for index, uid in refs if counts[uid] == 1), None)
        # 没有唯一来源的样本也必须执行拒绝检查。同病例候选不代表可直接配对。
        if unique:
            index, uid = unique
            source = sources[uid]
            pixels = pydicom.pixels.pixel_array(path, index=index)
            alpha = np.asarray(pixels != 0, dtype=np.uint8)
            expected = hashlib.sha256(alpha.tobytes()).hexdigest()
        else:
            source = (
                sources[refs[0][1]]
                if refs
                else next(v for v in sources.values() if v["patient_id"] == row["patient_id"])
            )
            index, expected = None, None
        yield dict(
            source=str(checked(folder, source)),
            mask=str(path),
            frame=index,
            expected=expected,
            references=bool(refs),
        )


def main(datasets):
    collection = datasets.resolve(strict=True)
    inputs = []
    for group in GROUPS:
        folder = (collection / (group + "-subset")).resolve(strict=True)
        manifest = (folder / "SOURCE_MANIFEST.json").resolve(strict=True)
        if folder.parent != collection or manifest.parent != folder:
            raise ValueError("清单路径越界")
        files = json.loads(manifest.read_text(encoding="utf-8-sig"))["files"]
        inputs.extend(dict(group=group, **item) for item in candidates(folder, files))
    if not inputs:
        raise ValueError("没有可检查的分割")
    subprocess.run(
        ["dotnet", "run", "--file", "tests/imaging/verify_masks.cs", "-c", "Release"],
        cwd=ROOT,
        input="".join(json.dumps(item) + "\n" for item in inputs),
        encoding="utf8",
        check=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--datasets", type=Path, default=ROOT / "datasets")
    try:
        main(parser.parse_args().datasets)
    except Exception as error:
        print("分割复核未完成，错误类别", type(error).__name__)
        sys.exit(1)
