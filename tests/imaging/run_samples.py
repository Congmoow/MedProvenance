"""只在本地读样本，跨进程核对摘要并实测渲染结果。"""

import json
import subprocess
import sys
from pathlib import Path

import nibabel
import numpy as np
import pydicom

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services/imaging-worker/src"))
from mvm_imaging_worker.semantics import extract, semantic_digest  # noqa: E402


def examples():
    for group in [
        "lidc-idri-smoke",
        "lung-pet-ct-dx-subset",
        "hcc-tace-seg-subset",
        "remind-subset",
        "prostatex-subset",
        "ct-org-subset",
        "brats-subset",
    ]:
        base = ROOT / "datasets" / group
        rows = json.loads((base / "SOURCE_MANIFEST.json").read_text(encoding="utf-8-sig"))["files"]
        seen = set()
        for row in rows:
            path = base / row["rel_path"]
            suffix = path.name.lower()
            if not suffix.endswith((".dcm", ".nii.gz", ".nii")):
                continue
            modality = row.get("modality")
            render = True
            extra = {}
            if suffix.endswith(".dcm"):
                if group == "lung-pet-ct-dx-subset" and modality == "CT" and "RGB" not in seen:
                    d = pydicom.dcmread(
                        path, stop_before_pixels=True, specific_tags=["PhotometricInterpretation"]
                    )
                    if d.get("PhotometricInterpretation") == "RGB":
                        modality = "RGB"
                if modality in seen:
                    continue
                if modality == "SR" and group != "lidc-idri-smoke":
                    continue
            else:
                render = modality not in seen or group == "ct-org-subset"
                if render:
                    image = nibabel.load(str(path))
                    slab = np.asarray(image.dataobj[:, :, image.shape[2] // 2], dtype=float)
                    extra.update(minimum=float(slab.min()), maximum=float(slab.max()))
            seen.add(modality)
            semantic = extract(path)
            yield {
                "label": group + "/" + str(modality),
                "semantic": semantic,
                "digest": semantic_digest(semantic),
                "path": str(path),
                "test_report": modality == "SR",
                "render": render,
                **extra,
            }


if __name__ == "__main__":
    rows = list(examples())
    payload = "".join(json.dumps(row) + "\n" for row in rows)
    subprocess.run(
        ["dotnet", "run", "--file", "tests/imaging/verify_samples.cs", "-c", "Release"],
        cwd=ROOT,
        input=payload,
        encoding="utf8",
        check=True,
    )
    print("跨语言语义与快检通过", len(rows))
