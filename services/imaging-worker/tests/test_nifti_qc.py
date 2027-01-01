"""使用独立构造的体素数据验证载荷完整性与标注单位。"""

import gzip
import math

import nibabel as nib
import numpy as np
import pytest

from mvm_imaging_worker.deep_qc import inspect_file


def volume(shape, *, version=1, unit="mm", offset=0):
    affine = np.eye(4)
    affine[0, 3] = offset
    cls = nib.Nifti1Image if version == 1 else nib.Nifti2Image
    image = cls(np.ones(shape, dtype=np.int16), affine)
    image.set_sform(affine, code=1)
    image.header.set_xyzt_units(unit)
    return image.to_bytes()


@pytest.mark.parametrize("rank", [3, 4, 5, 6, 7])
@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("compressed", [False, True])
def test_all_frames_are_read(tmp_path, rank, version, compressed):
    shape = (4, 4, 3, 2, 2, 2, 2)[:rank]
    good = volume(shape, version=version)
    path = tmp_path / ("volume.nii.gz" if compressed else "volume.nii")
    path.write_bytes(gzip.compress(good) if compressed else good)
    result = inspect_file(path, "NIfTI", [])
    assert result["outcome"] == "PASS"
    assert result["frames"] == math.prod(shape[2:])
    # 先截断再压缩，gzip 校验仍正常。
    for size in (1, 12):
        raw = good[:-size]
        path.write_bytes(gzip.compress(raw) if compressed else raw)
        with pytest.raises((OSError, ValueError, EOFError)):
            inspect_file(path, "NIfTI", [])


def test_gzip_trailer_is_checked(tmp_path):
    path = tmp_path / "broken.nii.gz"
    path.write_bytes(gzip.compress(volume((4, 4, 3, 2)))[:-4])
    with pytest.raises((OSError, ValueError, EOFError)):
        inspect_file(path, "NIfTI", [])


@pytest.mark.parametrize(
    ("image_unit", "mask_unit", "shift", "outcome"),
    [
        ("mm", "mm", 0, "PASS"),
        ("meter", "meter", 0, "PASS"),
        ("micron", "micron", 0, "PASS"),
        ("mm", "meter", 0, "REVIEW"),
        ("mm", "unknown", 0, "REVIEW"),
        ("unknown", "mm", 0, "REVIEW"),
        ("unknown", "unknown", 0, "REVIEW"),
        ("mm", "mm", 7, "REVIEW"),
    ],
)
def test_mask_geometry(tmp_path, image_unit, mask_unit, shift, outcome):
    image, mask = tmp_path / "image.nii", tmp_path / "mask.nii"
    image.write_bytes(volume((4, 4, 3), unit=image_unit))
    mask.write_bytes(volume((4, 4, 3), unit=mask_unit, offset=shift))
    result = inspect_file(mask, "NIfTI", [image])
    assert result["outcome"] == outcome
    assert ("SPATIAL_MISMATCH" in result["findings"]) == (outcome == "REVIEW")
