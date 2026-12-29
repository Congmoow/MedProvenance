"""用本地几何体检查多平面演示的层序与异序列对照，不访问临床样本。"""

import io
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pydicom

sys.path.insert(
    0, str(Path(__file__).resolve().parents[3] / "tests/MedProvenance.Integration.Tests")
)
from run_volume import stack_images, synthetic  # noqa: E402


def test_synthetic_ct_stack_has_known_spacing_and_a_separate_series(tmp_path):
    files, negative = stack_images(synthetic(SimpleNamespace(temp=tmp_path)))
    slices = [pydicom.dcmread(io.BytesIO(data)) for data in files]
    control = pydicom.dcmread(io.BytesIO(negative))
    assert len(slices) == 24
    assert len({x.SeriesInstanceUID for x in slices}) == 1
    assert control.SeriesInstanceUID != slices[0].SeriesInstanceUID
    assert len({x.SOPInstanceUID for x in [*slices, control]}) == 25
    assert len({x.FrameOfReferenceUID for x in [*slices, control]}) == 1
    assert [list(x.ImagePositionPatient) for x in slices] == [[0, 0, 2 * i] for i in range(24)]
    assert all(x.Modality == "CT" and list(x.PixelSpacing) == [1, 1] for x in slices)
    assert all("PatientName" not in x and "SYNTHETIC" in x.PatientID for x in slices)
    data = np.stack([x.pixel_array for x in slices])
    assert data.shape == (24, 160, 160)
    assert np.array_equal(data[0], control.pixel_array)
    for plane in (data[12], data[:, 80], data[:, :, 80]):
        assert np.ptp(plane) > 1200
