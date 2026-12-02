"""Uji bantu deteksi lesi (detektor YOLO ONNX): dekode + NMS, letterbox, window, rute/gerbang, worker, dan tampilan.

Model ONNX sungguhan tidak dibutuhkan: sesi ONNX Runtime diganti sesi palsu yang mengembalikan tensor kepala YOLO buatan.
"""
import dataclasses
import json
import uuid

import numpy as np
import pytest
from conftest import SAMPLES
from sqlalchemy import select
from test_flow import register
from test_viewer import _new_patient, _write_ct_series

from app.ai import lesi
from app.db import SessionLocal
from app.models import AIResult, Study
from app.worker import run_pending

N_ANCHORS = 5376


def _head(nc, boxes):
    """Tensor keluaran (1, 4 + nc, N): boxes = [(cx, cy, w, h, kelas, skor)] di ruang input 512."""
    out = np.zeros((1, 4 + nc, N_ANCHORS), np.float32)
    for k, (cx, cy, w, h, c, s) in enumerate(boxes):
        out[0, :4, k] = (cx, cy, w, h)
        out[0, 4 + c, k] = s
    return out


def test_decode_matches_ultralytics_rules():
    out = _head(2, [
        (100, 100, 40, 40, 0, 0.90),   # terkuat
        (102, 101, 40, 40, 0, 0.80),   # IoU tinggi, kelas sama → ditekan
        (102, 101, 40, 40, 1, 0.70),   # posisi sama, kelas lain → tetap (NMS per kelas)
        (300, 300, 20, 60, 0, 0.50),   # tidak tumpang tindih → tetap
        (400, 400, 30, 30, 1, 0.20),   # di bawah ambang 0,25 → dibuang
        (130, 100, 40, 40, 0, 0.60),   # IoU ≈ 0,14 dengan yang terkuat → tetap
    ])
    det = lesi.decode(out, conf=0.25, iou=0.7)
    assert det.shape == (4, 6)
    assert np.allclose(det[:, 4], [0.9, 0.7, 0.6, 0.5])
    assert det[:, 5].tolist() == [0, 1, 0, 0]
    assert np.allclose(det[0, :4], [80, 80, 120, 120])
    assert np.allclose(det[3, :4], [290, 270, 310, 330])
    # ambang IoU lebih ketat menekan kotak yang IoU-nya 0,14
    assert len(lesi.decode(out, conf=0.25, iou=0.1)) == 3
    assert lesi.decode(_head(1, []), conf=0.25).shape == (0, 6)
    assert len(lesi.decode(out, conf=0.25, iou=0.7, max_det=2)) == 2


def test_nms_matches_bruteforce_reference():
    rng = np.random.default_rng(3)
    xy = rng.uniform(0, 400, (60, 2)).astype(np.float32)
    boxes = np.concatenate([xy, xy + rng.uniform(10, 120, (60, 2)).astype(np.float32)], 1)
    scores = rng.uniform(0, 1, 60).astype(np.float32)

    def iou(a, b):
        w = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
        h = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
        inter = w * h
        return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)

    keep, alive = [], list(np.argsort(-scores))
    while alive:
        i = alive.pop(0)
        keep.append(i)
        alive = [j for j in alive if iou(boxes[i], boxes[j]) <= 0.5]
    assert lesi.nms(boxes, scores, 0.5).tolist() == keep


def test_letterbox_round_trip_and_tensor():
    img = np.zeros((300, 200, 3), np.uint8)
    img[100:150, 50:80] = 255
    boxed, scale, px, py = lesi.letterbox(img)
    assert boxed.shape == (512, 512, 3) and py == 0 and px == (512 - round(200 * scale)) // 2
    assert abs(scale - 512 / 300) < 1e-9
    ys, xs = np.nonzero(boxed[..., 0] > 127)
    det = np.array([[xs.min(), ys.min(), xs.max() + 1, ys.max() + 1, 0.9, 0]], np.float32)
    back = lesi.unletterbox(det, scale, px, py, img.shape[:2])
    assert np.allclose(back[0, :4], [50, 100, 80, 150], atol=1.0)
    tensor = lesi.to_tensor(boxed)
    assert tensor.shape == (1, 3, 512, 512) and tensor.dtype == np.float32 and tensor.max() == 1.0
    same, s, px, py = lesi.letterbox(np.ones((512, 512, 3), np.uint8))
    assert s == 1 and px == py == 0 and same.min() == 1


def test_render_matches_training_windows():
    hu = np.array([[-1000, 0, 40, 60, 2000]], np.float32)
    image, approx = lesi.render("bhsd", np.zeros((1, 5, 3), np.uint8), hu)
    assert not approx
    assert image[0, :, 0].tolist() == [0, 0, 128, 191, 255]           # otak 40/80
    assert image[0, :, 1].tolist() == [0, 0, 255, 255, 255]           # stroke 32/8
    assert image[0, :, 2].tolist() == [0, 26, 76, 102, 255]          # subdural 80/200 (−20…180 HU)
    image, approx = lesi.render("lidc", np.zeros((1, 5, 3), np.uint8), hu)
    assert not approx and image[0, :, 0].tolist() == [60, 230, 236, 240, 255] and (image[..., 0] == image[..., 2]).all()
    # tanpa nilai asli: pratinjau 8-bit dipakai, window kepala direkonstruksi untuk BHSD
    preview = np.dstack([np.array([[0, 128, 255]], np.uint8)] * 3)
    image, approx = lesi.render("bhsd", preview, None, "kepala")
    assert approx and image[0, :, 0].tolist() == [0, 128, 255]
    image, approx = lesi.render("aisd", preview, None, "kepala")
    assert not approx and image[0, :, 0].tolist() == [0, 128, 255]
    assert lesi.render("kits23", preview, None, "thorax")[1] is True
    mri = np.zeros((20, 20), np.float32)
    mri[5:15, 5:15] = np.linspace(10, 1000, 100).reshape(10, 10)
    image, _ = lesi.render("d6", np.zeros((20, 20, 3), np.uint8), mri)
    assert image[0, 0, 0] == 0 and image[14, 14, 0] == 255 and image.shape == (20, 20, 3)


def test_routes_gate_and_slice_sampling(monkeypatch):
    assert lesi.route("CT", "kepala") == ["bhsd", "aisd"]
    assert lesi.route("MRI", "kepala") == ["d6"]
    assert lesi.route("CT", "thorax") == ["lidc", "covid"]
    assert lesi.route("CT", "ginjal") == lesi.route("CT", "abdomen") == ["kits23", "kssd"]
    assert lesi.route("CT", "pelvis") == [] and lesi.route("MRI", "thorax") == []
    assert lesi.planned("CT", "kepala") == []   # bobot tidak terpasang di lingkungan uji

    normal = {"normal": True, "class": "Normal", "title": "Stroke CT"}
    assert lesi.gate("bhsd", {})[0] is True                                   # tanpa model klasifikasi → jalan
    ok, reason = lesi.gate("bhsd", {"stroke_ct": normal})
    assert ok is False and "Stroke CT" in reason
    assert lesi.gate("aisd", {"stroke_ct": {"normal": False, "class": "Ischemic"}})[0] is True
    assert lesi.gate("kits23", {"kidney_ct4": {"normal": False, "class": "Stone"}})[0] is False
    assert lesi.gate("kits23", {"kidney_ct4": {"normal": False, "class": "Cyst"}})[0] is True
    assert lesi.gate("kssd", {"kidney_ct4": {"normal": False, "class": "Stone"},
                              "kidney_stone_ct": {"normal": True, "class": "Non-Stone"}})[0] is True
    assert lesi.gate("kssd", {"kidney_ct4": {"normal": True, "class": "Normal"},
                              "kidney_stone_ct": {"normal": True, "class": "Non-Stone"}})[0] is False
    real = lesi.get_settings()
    monkeypatch.setattr(lesi, "get_settings", lambda: dataclasses.replace(real, lesi_gate=False))
    assert lesi.gate("bhsd", {"stroke_ct": normal})[0] is True

    assert lesi.pick_slices(5, 48) == [0, 1, 2, 3, 4]
    picked = lesi.pick_slices(300, 10, focus=[150])
    assert picked[0] == 0 and picked[-1] == 299 and {149, 150, 151} <= set(picked) and len(picked) <= 13
    assert lesi.pick_slices(0, 10) == []


class FakeSession:
    """Pengganti onnxruntime.InferenceSession: satu kotak di tengah citra input 512."""

    def __init__(self, name, calls):
        self.name, self.calls = name, calls

    def get_inputs(self):
        return [type("Input", (), {"name": "images"})()]

    def run(self, outputs, feed):
        tensor = feed["images"]
        assert tensor.shape == (1, 3, 512, 512) and tensor.dtype == np.float32
        self.calls.append((self.name, tensor))
        score = {"bhsd": 0.81, "aisd": 0.3, "kits23": 0.62, "kssd": 0.93}.get(self.name, 0.5)
        nc = len(lesi.DETECTORS[self.name]["classes"])
        return [_head(nc, [(256, 256, 64, 48, nc - 1, score), (60, 60, 10, 10, 0, 0.1)])]


@pytest.fixture
def fake_detectors(monkeypatch, tmp_path):
    folder = tmp_path / "lesi"
    folder.mkdir()
    for name in lesi.DETECTORS:
        (folder / f"{name}.onnx").write_bytes(b"palsu")
    (folder / "model_info.json").write_text(json.dumps({"datasets": {"bhsd": {"test_map50": 0.3435}}}))
    calls = []
    real = lesi.get_settings()
    monkeypatch.setattr(lesi, "get_settings", lambda: dataclasses.replace(real, lesi_gate=False, lesi_dir=folder))
    monkeypatch.setattr(lesi, "session", lambda name: FakeSession(name, calls))
    lesi.model_info.cache_clear()
    yield calls
    lesi.model_info.cache_clear()


def _upload(client, patient, files, modality, region):
    from datetime import date

    from test_flow import token

    headers = {"X-CSRF-Token": token(client, "/diagnosa"), "Accept": "application/json"}
    res = client.post("/api/pemeriksaan", headers=headers, data={"patient_id": str(patient.id), "modality": modality,
                                                                 "region": region, "mode": "deteksi",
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
    assert client.post(f"/api/pemeriksaan/{study_id}/proses", headers=headers).status_code == 200
    return study_id


def _results(study_id):
    with SessionLocal() as db:
        study = db.get(Study, uuid.UUID(study_id))
        return study, {r.engine: r for r in db.scalars(select(AIResult).where(AIResult.study_id == study.id))}


def test_worker_runs_detectors_and_ui_shows_boxes(make_client, fake_detectors, tmp_path):
    rs = make_client()
    register(rs, "RS Deteksi Lesi Uji", "admin@lesi.test")
    patient = _new_patient(rs, "Pasien Lesi")

    # Seri DICOM CT kepala: tanpa model klasifikasi kepala di lingkungan uji → detektor tetap jalan, memakai HU asli
    volume = np.full((4, 64, 80), 20, np.int16)
    volume[:, 20:40, 30:50] = 70
    dicom_id = _upload(rs, patient, _write_ct_series(tmp_path / "kepala", volume), "CT", "kepala")
    # Satu citra JPG CT ginjal: model klasifikasi palsu (kidney_stone_ct) + detektor KiTS23 & KSSD
    photo_id = _upload(rs, patient, [SAMPLES / "ct-ginjal-stone.jpg"], "CT", "ginjal")
    run_pending()

    study, results = _results(dicom_id)
    item = results["lesi"]
    assert item.status == "selesai", item.error
    d = item.details
    assert [m["name"] for m in d["models"]] == ["bhsd", "aisd"] and d["models"][0]["map50"] == 0.3435
    assert d["slices_analyzed"] == 4 and d["approx"] == [] and d["skipped"] == []
    assert d["total"] == 8 and len(d["detections"]) == 8                  # 4 slice × (BHSD 0,81 + AISD 0,30); kotak 0,1 dibuang
    top = d["detections"][0]
    assert top["det"] == "bhsd" and top["cls"] == "subdural" and top["label"] == "Perdarahan subdural" and top["conf"] == 0.81
    # kotak 64 × 48 di tengah input 512 → pecahan citra 80 × 64 (skala 6,4; padding vertikal 51)
    assert abs(top["w"] - 64 / 6.4 / 80) < 0.01 and abs(top["h"] - 48 / 6.4 / 64) < 0.01 and abs(top["x"] + top["w"] / 2 - 0.5) < 0.01
    assert item.label.startswith("Bantu deteksi: Perdarahan subdural 81%") and item.confidence == pytest.approx(0.81)
    assert "bukan diagnosis" in item.summary
    first = next(t for name, t in fake_detectors if name == "bhsd")
    # kanal 2 = window stroke 32/8: 20 HU → 0, 70 HU → 255 (hanya mungkin dari HU asli, bukan pratinjau 8-bit)
    assert first[0, 1].max() == 1.0 and first[0, 1, 256, 256] == 1.0 and first[0, 1, 200, 100] == 0.0
    assert results["medgemma"].status == "selesai"

    page = rs.get(f"/diagnosa/{dicom_id}")
    assert page.status_code == 200
    assert "Bantu Deteksi Lesi (YOLO)" in page.text and "Bantu deteksi, bukan diagnosis." in page.text
    assert "Perdarahan subdural" in page.text and "81%" in page.text and 'data-goto="0"' in page.text
    assert '"lesions": [{' in page.text and "Kotak hijau = bantu deteksi lesi" in page.text
    assert "mAP50 uji 0.34" in page.text
    report = rs.get(f"/pemeriksaan/{dicom_id}/laporan")
    assert report.status_code == 200 and "Bantu deteksi lesi (YOLO)" in report.text and "Perdarahan subdural 81% (slice 1)" in report.text
    status = rs.get(f"/api/pemeriksaan/{dicom_id}/status").json()
    assert any(r["engine"] == "lesi" and r["status"] == "selesai" for r in status["ai"])

    study, results = _results(photo_id)
    item = results["lesi"]
    assert item.status == "selesai" and [m["name"] for m in item.details["models"]] == ["kits23", "kssd"]
    assert item.details["detections"][0]["label"] == "Batu ginjal" and item.details["detections"][1]["label"] == "Kista ginjal"
    assert "(slice" not in item.label and results["spec:kidney_stone_ct"].status == "selesai"
    page = rs.get(f"/diagnosa/{photo_id}")
    assert "Batu ginjal" in page.text and "Kista ginjal" in page.text and "data-goto" not in page.text.split("Bantu Deteksi Lesi")[1].split("</table>")[0]


def test_detector_gate_skips_and_failure_is_not_fatal(make_client, fake_detectors, monkeypatch):
    rs = make_client()
    register(rs, "RS Gerbang Lesi Uji", "admin@gerbanglesi.test")
    patient = _new_patient(rs, "Pasien Gerbang")
    real = lesi.get_settings()
    monkeypatch.setattr(lesi, "get_settings", lambda: dataclasses.replace(real, lesi_gate=True, lesi_dir=real.lesi_dir))
    from app.ai import specialist

    def normal(task, images, indices):
        out = {"class": "Non-Stone", "normal": True, "display": "Tidak tampak batu ginjal", "title": "Deteksi Batu Ginjal (CT)",
               "confidence": 0.97, "slice": indices[0], "slices_analyzed": 1, "slices_abnormal": 0, "model": "uji",
               "dataset": "uji", "cam": None, "top_slices": []}
        return out

    monkeypatch.setattr(specialist, "analyze", normal)
    study_id = _upload(rs, patient, [SAMPLES / "ct-ginjal-nonstone.jpg"], "CT", "ginjal")
    run_pending()
    _, results = _results(study_id)
    # kidney_ct4 tidak terpasang di uji → KiTS23 tetap jalan; KSSD ditahan karena kidney_stone_ct normal
    item = results["lesi"]
    assert item.status == "selesai" and item.details["skipped"] == ["kssd"]
    assert [m["name"] for m in item.details["models"]] == ["kits23"] and "Tidak dijalankan: Batu ginjal" in item.summary

    def broken(name):
        raise RuntimeError("model rusak")

    monkeypatch.setattr(lesi, "session", broken)
    study_id = _upload(rs, patient, [SAMPLES / "ct-ginjal-stone.jpg"], "CT", "ginjal")
    run_pending()
    study, results = _results(study_id)
    assert results["lesi"].status == "gagal" and "model rusak" in results["lesi"].error
    assert results["medgemma"].status == "selesai" and study.status == "menunggu_diagnosa"
    page = rs.get(f"/diagnosa/{study_id}")
    assert page.status_code == 200 and "model rusak" in page.text and '"lesions": []' in page.text
