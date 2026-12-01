"""Uji data penampil citra: PNG 16-bit (HU) + viewer.json, endpoint RS & portal, dan studi lama (hanya 8-bit)."""
import io
import json
import uuid
from datetime import date
from pathlib import Path

import nibabel as nib
import numpy as np
import pydicom
from conftest import CONSENT, SAMPLES, csrf_of
from PIL import Image
from pydicom.dataset import FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid
from sqlalchemy import select
from test_flow import register, token

from app.db import SessionLocal
from app.imaging import convert_files, hf_mapping, to_png16, viewer_info
from app.models import Patient, Study
from app.storage import get_storage
from app.worker import backfill_all, hf_key, run_pending, viewer_key


def _hu_volume(count=4, size=48):
    rng = np.random.default_rng(1)
    volume = rng.integers(-1000, 1500, (count, size, size)).astype(np.int16)
    volume[:, :4, :4] = -1024
    return volume


def _write_ct_series(folder: Path, volume, spacing=(0.7, 0.8), thickness=2.5, rows_cols=None) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    series_uid, study_uid = generate_uid(), generate_uid()
    paths = []
    for index, hu in enumerate(volume):
        stored = (hu.astype(np.int32) + 1024).astype(np.uint16)  # slope 1, intercept -1024
        meta = FileMetaDataset()
        meta.MediaStorageSOPClassUID = CTImageStorage
        meta.MediaStorageSOPInstanceUID = generate_uid()
        meta.TransferSyntaxUID = ExplicitVRLittleEndian
        ds = pydicom.Dataset()
        ds.file_meta = meta
        ds.SOPClassUID, ds.SOPInstanceUID = CTImageStorage, meta.MediaStorageSOPInstanceUID
        ds.StudyInstanceUID, ds.SeriesInstanceUID = study_uid, series_uid
        ds.PatientName, ds.PatientID = "Rahasia^Pasien", "RM-998877"
        ds.Modality, ds.SeriesDescription, ds.SeriesNumber = "CT", "Abdomen polos", 3
        ds.InstanceNumber = index + 1
        ds.ImagePositionPatient = [0, 0, index * thickness]
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.SliceLocation = index * thickness
        ds.SliceThickness = thickness
        ds.PixelSpacing = list(spacing)
        ds.RescaleSlope, ds.RescaleIntercept = 1, -1024
        ds.WindowCenter, ds.WindowWidth = 40, 400
        ds.Rows, ds.Columns = stored.shape
        ds.SamplesPerPixel, ds.PhotometricInterpretation = 1, "MONOCHROME2"
        ds.BitsAllocated, ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 16, 16, 15, 0
        ds.PixelData = stored.tobytes()
        path = folder / f"{index:03d}.dcm"
        ds.save_as(path, enforce_file_format=True)
        paths.append(path)
    return paths


def _decode_hf(data: bytes, mapping: dict) -> np.ndarray:
    with Image.open(io.BytesIO(data)) as image:
        assert image.mode.startswith("I")
        stored = np.asarray(image).astype(np.float64)
    return stored * mapping["slope"] + mapping["intercept"]


def test_dicom_series_keeps_hu_and_safe_metadata(tmp_path):
    tmp = tmp_path
    volume = _hu_volume()
    paths = _write_ct_series(tmp / "seri", volume)
    result = convert_files(paths, "CT", "abdomen", tmp)
    assert len(result.slices) == 4 and len(result.viewer_series) == 1
    series = result.viewer_series[0]
    assert series["unit"] == "HU" and series["modality"] == "CT" and series["desc"] == "Abdomen polos"
    mapping = series["hf"]
    assert mapping == {"slope": 1.0, "intercept": -32768.0}
    for index, item in enumerate(result.slices):
        restored = _decode_hf(to_png16(item.raw, mapping), mapping)
        assert np.array_equal(restored, volume[index].astype(np.float64))

    info = viewer_info(result)
    first = info["slices"][0]
    assert first["ps"] == [0.7, 0.8] and first["th"] == 2.5 and first["hf"] is True
    assert [s["loc"] for s in info["slices"]] == [0.0, 2.5, 5.0, 7.5]
    assert first["wc"] == 40 and first["ww"] == 400
    text = json.dumps(info)
    assert "Rahasia" not in text and "RM-998877" not in text


def test_large_slices_are_downscaled_with_spacing_and_nifti_and_photo(tmp_path):
    tmp = tmp_path
    big = np.full((1, 1200, 1000), 50, dtype=np.int16)
    result = convert_files(_write_ct_series(tmp / "besar", big, spacing=(0.5, 0.5)), "CT", "kepala", tmp)
    item = result.slices[0]
    assert item.raw.shape == item.pixels.shape[:2]
    scale = 1200 / item.raw.shape[0]
    assert abs(viewer_info(result)["slices"][0]["ps"][0] - 0.5 * scale) < 1e-4

    volume = np.linspace(0, 1, 20 * 24 * 5, dtype=np.float32).reshape(20, 24, 5) * 3.3
    nib.save(nib.Nifti1Image(volume, np.diag([0.9, 0.6, 3.0, 1])), tmp / "vol.nii.gz")
    result = convert_files([tmp / "vol.nii.gz"], "MRI", "otak", tmp)
    assert result.viewer_series[0]["hf"] and result.slices[0].raw.dtype == np.float32
    info = viewer_info(result)
    assert info["slices"][0]["ps"] == [0.6, 0.9] and info["slices"][0]["th"] == 3.0
    mapping = result.viewer_series[0]["hf"]
    restored = _decode_hf(to_png16(result.slices[2].raw, mapping), mapping)
    assert np.abs(restored - result.slices[2].raw).max() <= mapping["slope"]

    result = convert_files([SAMPLES / "ct-ginjal-stone.jpg"], "CT", "ginjal", tmp)
    assert result.viewer_series[0]["hf"] is None and result.slices[0].raw is None
    assert viewer_info(result)["slices"][0]["hf"] is False

    result = convert_files(_write_ct_series(tmp / "tanpa", _hu_volume(2)), "CT", "abdomen", tmp, keep_raw=False)
    assert result.viewer_series[0]["hf"] is None and all(s.raw is None for s in result.slices)
    assert hf_mapping([np.array([1.5, 2.5], dtype=np.float32)])["intercept"] == 1.5


def _new_patient(client, name):
    res = client.post("/pasien/baru", data={"csrf_token": token(client, "/pasien/baru"), "name": name,
                                            "birth_date": "1980-02-03", "sex": "P", **CONSENT},
                      follow_redirects=False)
    assert res.status_code == 303
    with SessionLocal() as db:
        return db.scalar(select(Patient).where(Patient.name == name))


def _upload(client, patient, files):
    headers = {"X-CSRF-Token": token(client, "/diagnosa"), "Accept": "application/json"}
    res = client.post("/api/pemeriksaan", headers=headers, data={"patient_id": str(patient.id), "modality": "CT",
                                                                 "region": "abdomen", "mode": "deteksi",
                                                                 "study_date": date.today().isoformat()})
    assert res.status_code == 200, res.text
    study_id = res.json()["id"]
    handles = [path.open("rb") for path in files]
    try:
        res = client.post(f"/api/pemeriksaan/{study_id}/berkas", headers=headers,
                          files=[("files", (path.name, handle, "application/octet-stream")) for path, handle in zip(files, handles)])
    finally:
        for handle in handles:
            handle.close()
    assert res.json()["stored"] == len(files)
    assert client.post(f"/api/pemeriksaan/{study_id}/proses", headers=headers).status_code == 200
    return study_id


def test_viewer_endpoints_for_hospital_portal_and_old_studies(make_client, tmp_path):
    rs, other, anon = make_client(), make_client(), make_client()
    register(rs, "RS Penampil Uji", "admin@penampil.test")
    register(other, "RS Asing Uji", "admin@asing.test")
    patient = _new_patient(rs, "Citra Penampil")
    tmp = tmp_path
    volume = _hu_volume(3)
    dicom_id = _upload(rs, patient, _write_ct_series(tmp / "seri", volume))
    photo_id = _upload(rs, patient, [SAMPLES / "ct-ginjal-stone.jpg"])
    run_pending()

    info = rs.get(f"/pemeriksaan/{dicom_id}/viewer.json")
    assert info.status_code == 200 and "private" in info.headers["cache-control"]
    data = info.json()
    assert len(data["slices"]) == 3 and data["series"][0]["unit"] == "HU"
    mapping = data["series"][0]["hf"]
    png = rs.get(f"/pemeriksaan/{dicom_id}/slice16/1.png")
    assert png.status_code == 200 and png.headers["content-type"].startswith("image/png")
    assert np.array_equal(_decode_hf(png.content, mapping), volume[1].astype(np.float64))
    assert rs.get(f"/pemeriksaan/{dicom_id}/slice16/3.png").status_code == 404
    assert rs.get(f"/pemeriksaan/{dicom_id}/slice16/-1.png").status_code in (404, 422)
    assert other.get(f"/pemeriksaan/{dicom_id}/viewer.json").status_code in (403, 404)
    assert other.get(f"/pemeriksaan/{dicom_id}/slice16/0.png").status_code in (403, 404)
    assert anon.get(f"/pemeriksaan/{dicom_id}/viewer.json", follow_redirects=False).status_code in (303, 401)
    with SessionLocal() as db:
        meta = db.get(Study, uuid.UUID(dicom_id)).meta
    assert meta["hifi_slices"] == 3 and meta["hifi_bytes"] > 0

    page = rs.get(f"/diagnosa/{dicom_id}")
    assert page.status_code == 200 and "data-stage" in page.text and "/slice16/" in page.text
    assert "Rahasia" not in rs.get(f"/pemeriksaan/{dicom_id}/viewer.json").text

    photo = rs.get(f"/pemeriksaan/{photo_id}/viewer.json").json()
    assert photo["series"][0]["hf"] is None and photo["slices"][0]["hf"] is False
    assert rs.get(f"/pemeriksaan/{photo_id}/slice16/0.png").status_code == 404

    # Studi lama: belum ada viewer.json / PNG 16-bit → penampil tetap jalan dengan pratinjau 8-bit
    storage = get_storage()
    storage.delete_prefix(f"studies/{dicom_id}/slices/hf/")
    storage.delete_prefix(viewer_key(dicom_id))
    with SessionLocal() as db:
        study = db.get(Study, uuid.UUID(dicom_id))
        meta = dict(study.meta)
        meta.pop("hifi_slices"), meta.pop("hifi_bytes")
        study.meta = meta
        db.commit()
    old = rs.get(f"/pemeriksaan/{dicom_id}/viewer.json").json()
    assert len(old["slices"]) == 3 and all(s["hf"] is None for s in old["series"])
    assert rs.get(f"/pemeriksaan/{dicom_id}/slice16/0.png").status_code == 404
    assert rs.get(f"/pemeriksaan/{dicom_id}/slice/0.png").status_code == 200

    # Pengisian ulang data penampil dari berkas asli (python -m app.worker --isi-penampil)
    assert backfill_all([dicom_id]) == 1
    assert rs.get(f"/pemeriksaan/{dicom_id}/viewer.json").json()["series"][0]["hf"] == mapping
    assert storage.get_bytes(hf_key(dicom_id, 2))

    # Portal pasien (kartu QR) memakai data yang sama
    with SessionLocal() as db:
        qr = db.get(Patient, patient.id).qr_token
    landing = anon.get(f"/p/{qr}")
    res = anon.post(f"/p/{qr}/verifikasi", data={"csrf_token": csrf_of(landing.text), "birth_date": "1980-02-03"},
                    follow_redirects=False)
    assert res.status_code == 303
    assert anon.get(f"/p/{qr}/pemeriksaan/{dicom_id}/viewer.json").json()["series"][0]["unit"] == "HU"
    assert anon.get(f"/p/{qr}/pemeriksaan/{dicom_id}/slice16/2.png").status_code == 200
    assert anon.get(f"/p/{qr}/pemeriksaan/{dicom_id}/slice16/9.png").status_code == 404
    assert anon.get(f"/p/{qr}/pemeriksaan/{photo_id}/slice16/0.png").status_code == 404
    assert "data-stage" in anon.get(f"/p/{qr}/pemeriksaan/{dicom_id}").text
