"""用小型合成材料验证独立信任根、完整归档和体素对照。"""

import io
import sys
import tarfile
from dataclasses import asdict
from pathlib import Path

import nibabel as nib
import numpy as np
import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "docs/reference")]

import materials  # noqa: E402
from evidence import check_geometry  # noqa: E402

from medprovenance_sdk import IntegrityMismatchError  # noqa: E402
from medprovenance_sdk.proof import canonical  # noqa: E402
from mvm_imaging_worker.research.engine import Recipe, digest, sha  # noqa: E402
from mvm_imaging_worker.semantics import nifti_semantic  # noqa: E402


@pytest.fixture
def sealed(tmp_path, monkeypatch):
    sources = {"crop.py": b"processor", "Dockerfile": b"image definition"}

    def committed(tool, action, target):
        assert tool == "git" and action == "show"
        return sources[target.rsplit("/", 1)[-1]]

    monkeypatch.setattr(materials, "command", committed)
    for name, data in {
        **sources,
        "image.tar": b"test",
        "input.nii": b"input",
        "config.json": canonical(materials.CONFIG),
    }.items():
        (tmp_path / name).write_bytes(data)
    recipe = Recipe("a" * 40, sha(sources["crop.py"]), "b" * 64, digest(materials.CONFIG))
    payload = {"recipe": asdict(recipe), "input_state": {"sha256": sha(b"input")}}
    expected = materials.seal(tmp_path, payload)
    assert materials.open_bundle(tmp_path, expected)["recipe"] == asdict(recipe)
    return tmp_path, expected


@pytest.mark.parametrize("name", [*materials.FILES, "receipt.json"])
def test_changed_material_is_rejected_before_loading_docker(sealed, name):
    folder, expected = sealed
    path = folder / name
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(IntegrityMismatchError):
        materials.open_bundle(folder, expected)


def test_receipt_needs_a_separate_pin_and_matching_source(sealed, monkeypatch):
    folder, expected = sealed
    with pytest.raises(IntegrityMismatchError):
        materials.open_bundle(folder, "0" * 64)
    monkeypatch.setattr(materials, "command", lambda *args: b"other revision")
    with pytest.raises(IntegrityMismatchError):
        materials.open_bundle(folder, expected)


def volume(field, offset):
    affine = np.diag([1.25, 1.5, 2.5, 1.0])
    affine[:3, 3] = offset
    image = nib.Nifti1Image(field, affine)
    image.header.set_xyzt_units("mm")
    image.set_qform(affine, 1)
    image.set_sform(affine, 1)
    data = image.to_bytes()
    return data, {
        "format": "NIfTI",
        "role": "image",
        "size_bytes": len(data),
        "sha256": sha(data),
        "metadata_snapshot": {"semantic": nifti_semantic(image.header)},
    }


def test_independent_voxel_and_affine_comparison():
    original = np.arange(64, dtype=np.int16).reshape(4, 4, 4)
    cfg = {"seed": 0, "size_xyz": [2, 2, 2]}
    source, before = volume(original, [0, 0, 0])
    cut = original[1:3, 1:3, :2]
    correct, after = volume(cut, [1.25, 1.5, 0])
    assert check_geometry(source, correct, cfg, before, after) == [1, 1, 0]
    # 故意随错误结果重算文件与语义摘要，仍须被独立的几何或体素核对拒绝。
    for altered, state in (volume(cut + 1, [1.25, 1.5, 0]), volume(cut, [0, 0, 0])):
        with pytest.raises(IntegrityMismatchError):
            check_geometry(source, altered, cfg, before, state)
    with pytest.raises(IntegrityMismatchError):
        check_geometry(source, correct, cfg, before, {**after, "sha256": "e" * 64})


@pytest.mark.parametrize("problem", ["valid", "missing", "modified", "tag", "different-image"])
def test_image_archive_is_complete_and_untagged(tmp_path, problem):
    files = {"oci-layout": canonical({"imageLayoutVersion": "1.0.0"})}

    def blob(data):
        path = "blobs/sha256/" + sha(data)
        files[path] = data
        return path, {"digest": "sha256:" + sha(data), "size": len(data)}

    config_path, config = blob(
        canonical(
            {
                "os": "linux",
                "architecture": "amd64",
                "config": {
                    "User": "65534:65534",
                    "Entrypoint": ["python", "-I", "-B", "/processor/crop.py"],
                },
            }
        )
    )
    layer_path, layer = blob(b"sample")
    _, manifest = blob(canonical({"config": config, "layers": [layer]}))
    files["index.json"] = canonical({"manifests": [manifest]})
    files["manifest.json"] = canonical(
        [
            {
                "Config": config_path,
                "Layers": [layer_path],
                "RepoTags": ["unrelated"] if problem == "tag" else None,
            }
        ]
    )
    if problem == "modified":
        files[layer_path] = b"alter!"
    if problem == "missing":
        del files[layer_path]
    archive = tmp_path / "image.tar"
    with tarfile.open(archive, "w") as tar:
        for name, data in files.items():
            item = tarfile.TarInfo(name)
            item.size = len(data)
            tar.addfile(item, io.BytesIO(data))
    expected = manifest["digest"].removeprefix("sha256:")
    if problem == "valid":
        assert materials.check_image(archive, expected) == archive.read_bytes()
    else:
        with pytest.raises(IntegrityMismatchError):
            materials.check_image(archive, "a" * 64 if problem == "different-image" else expected)
