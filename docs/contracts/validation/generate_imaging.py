"""Produce deterministic synthetic DICOM/NIfTI files; contains no patient data."""
import argparse
import hashlib
import json
from pathlib import Path


def generate(output, count, side, seed):
    import nibabel as nib
    import numpy as np
    import pydicom
    from pydicom.dataset import FileDataset, FileMetaDataset
    from pydicom.uid import ExplicitVRLittleEndian, SecondaryCaptureImageStorage
    if count < 1 or not 2 <= side <= 1024:
        raise ValueError("count >= 1, 2 <= side <= 1024 required")
    output.mkdir(parents=True, exist_ok=False)
    rng = np.random.default_rng(seed)
    records = []
    for i in range(count):
        # The same seed/index pair always identifies the same synthetic instance.
        token = int.from_bytes(hashlib.sha256(f"mvm:{seed}:{i}".encode()).digest()[:16], "big")
        uid = "2.25." + str(token)
        meta = FileMetaDataset()
        meta.MediaStorageSOPClassUID = SecondaryCaptureImageStorage
        meta.MediaStorageSOPInstanceUID = uid
        meta.TransferSyntaxUID = ExplicitVRLittleEndian
        meta.ImplementationClassUID = "2.25.266624048095035173135909028179470462022"
        ds = FileDataset(None, {}, file_meta=meta, preamble=b"\0" * 128)
        ds.SOPClassUID = SecondaryCaptureImageStorage; ds.SOPInstanceUID = uid
        ds.StudyInstanceUID = "2.25." + str(token ^ 1); ds.SeriesInstanceUID = "2.25." + str(token ^ 2)
        ds.PatientName = "SYNTHETIC^ONLY"; ds.PatientID = "SYNTHETIC"
        ds.StudyDate = "20261111"; ds.StudyTime = "000000"; ds.ContentDate = "20261111"; ds.ContentTime = "000000"
        ds.Modality = "OT"; ds.ConversionType = "WSD"; ds.InstanceNumber = i + 1
        ds.Rows = side; ds.Columns = side; ds.SamplesPerPixel = 1
        ds.PhotometricInterpretation = "MONOCHROME2"
        ds.BitsAllocated = 16; ds.BitsStored = 16; ds.HighBit = 15; ds.PixelRepresentation = 0
        ds.PixelSpacing = ["1.0", "1.0"]; ds.SliceThickness = "1.0"
        ds.ImageOrientationPatient = ["1", "0", "0", "0", "1", "0"]
        ds.ImagePositionPatient = ["0", "0", str(i)]
        pixels = rng.integers(0, 4096, (side, side), dtype=np.uint16)
        ds.PixelData = pixels.astype("<u2").tobytes()
        dicom_path = output / f"image-{i:06d}.dcm"
        ds.save_as(dicom_path, enforce_file_format=True)
        check = pydicom.dcmread(dicom_path)
        assert check.SOPInstanceUID == uid and np.array_equal(check.pixel_array, pixels)
        image = nib.Nifti1Image(pixels[:, :, None].astype(np.int16), np.eye(4))
        image.set_qform(np.eye(4), code=1); image.set_sform(np.eye(4), code=1)
        nifti_path = output / f"image-{i:06d}.nii"
        nib.save(image, nifti_path)
        assert np.array_equal(np.asanyarray(nib.load(nifti_path).dataobj), pixels[:, :, None])
        for path in (dicom_path, nifti_path):
            raw = path.read_bytes()
            records.append({"path": path.name, "size_bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()})
    report = {"schema_version": "1.0", "synthetic_only": True, "seed": seed, "count_per_format": count,
              "side": side, "files": records, "dependencies": {"numpy": np.__version__, "pydicom": pydicom.__version__, "nibabel": nib.__version__}}
    (output / "inventory.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "PASS", "files": len(records), "output": str(output.resolve())}))


if __name__ == "__main__":
    p = argparse.ArgumentParser(); p.add_argument("--output", type=Path, required=True)
    p.add_argument("--count", type=int, default=2); p.add_argument("--side", type=int, default=16); p.add_argument("--seed", type=int, default=20261111)
    a = p.parse_args(); generate(a.output, a.count, a.side, a.seed)
