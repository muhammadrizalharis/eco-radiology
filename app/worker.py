"""Worker: memproses unggahan (preview slice) lalu menjalankan AI. Jalankan: python -m app.worker"""
from __future__ import annotations

import io
import logging
import re
import signal
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image

from .config import get_settings
from .db import SessionLocal, bootstrap_lock, init_db
from .imaging import convert_files, to_png, to_thumbnail
from .labels import KIDNEY_REGIONS
from .models import AIResult, Job, Study
from .services import claim_job, enqueue, requeue_stale_jobs
from .storage import get_storage

log = logging.getLogger("eco.worker")
_kidney_model = None
_running = True


def slice_key(study_id, index: int) -> str:
    return f"studies/{study_id}/slices/{index:04d}.png"


def thumb_key(study_id) -> str:
    return f"studies/{study_id}/thumb.jpg"


def _now():
    return datetime.now(timezone.utc)


def _safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", name)[-120:] or "berkas"


def process_study(db, study: Study) -> None:
    settings = get_settings()
    storage = get_storage()
    study.status = "diproses"
    study.processing_error = ""
    db.commit()
    with tempfile.TemporaryDirectory(prefix="eco_") as tmp:
        tmpdir = Path(tmp)
        paths = []
        for index, item in enumerate(study.files):
            if item.kind == "pdf":
                continue
            target = tmpdir / f"{index:05d}_{_safe_name(item.filename)}"
            storage.download_to(item.object_key, target)
            paths.append(target)
        result = convert_files(paths, study.modality, study.region, tmpdir, settings.max_preview_slices)
    storage.delete_prefix(f"studies/{study.id}/slices/")
    for index, item in enumerate(result.slices):
        storage.put_bytes(slice_key(study.id, index), to_png(item.pixels), "image/png")
    if result.slices:
        middle = result.slices[len(result.slices) // 2].pixels
        storage.put_bytes(thumb_key(study.id), to_thumbnail(middle), "image/jpeg")
    meta = dict(study.meta or {})
    meta.update(result.meta)
    meta["series"] = result.series
    meta["skipped"] = result.skipped[:50]
    study.meta = meta
    study.num_slices = len(result.slices)
    has_pdf = any(item.kind == "pdf" for item in study.files)
    if not result.slices:
        if has_pdf:
            study.status = "menunggu_diagnosa"
        else:
            study.status = "gagal"
            study.processing_error = "Tidak ada citra yang bisa dibaca. Gunakan DICOM, NIfTI, ZIP, JPG, atau PNG."
        db.commit()
        return
    study.status = "analisis_ai"
    enqueue(db, "ai", study.id)
    db.commit()


def _load_slice(study_id, index: int) -> np.ndarray:
    data = get_storage().get_bytes(slice_key(study_id, index))
    return np.asarray(Image.open(io.BytesIO(data)).convert("RGB"))


def kidney_model():
    global _kidney_model
    if _kidney_model is None:
        from .ai.kidney import KidneyStoneModel

        _kidney_model = KidneyStoneModel(get_settings().kidney_model_path)
    return _kidney_model


def run_kidney(db, study: Study, result: AIResult) -> int | None:
    from .ai.kidney import gradcam_overlay_png, heat_box, side_label

    settings = get_settings()
    model = kidney_model()
    result.status = "proses"
    db.commit()
    images = [_load_slice(study.id, i) for i in range(study.num_slices)]
    probabilities = model.predict(images)
    top = int(np.argmax(probabilities))
    top_prob = float(probabilities[top])
    positive = top_prob >= settings.kidney_threshold
    cam = model.gradcam(images[top], target=1)
    box = heat_box(cam) if positive else None
    heat_key = f"studies/{study.id}/ai/{result.id}_heatmap.png"
    get_storage().put_bytes(heat_key, gradcam_overlay_png(images[top], cam), "image/png")
    order = np.argsort(-probabilities)[:5]
    result.heatmap_key = heat_key
    result.label = "Terindikasi batu ginjal (nefrolitiasis)" if positive else "Tidak terdeteksi batu ginjal"
    result.confidence = top_prob if positive else 1.0 - top_prob
    location = side_label(box["cx"]) if box else "-"
    count_positive = int((probabilities >= settings.kidney_threshold).sum())
    if positive:
        result.summary = (
            f"Model mendeteksi pola batu ginjal pada {count_positive} dari {len(images)} slice "
            f"(probabilitas tertinggi {top_prob:.1%} pada slice {top + 1}). Lokasi aktivasi: {location}."
        )
    else:
        result.summary = (
            f"Tidak ditemukan pola batu ginjal pada {len(images)} slice yang dianalisis "
            f"(probabilitas tertinggi {top_prob:.1%}, ambang {settings.kidney_threshold:.0%})."
        )
    result.details = {
        "disease": "Batu ginjal (Nefrolitiasis)" if positive else "Tidak ada batu ginjal terdeteksi",
        "probabilities": [round(float(p), 4) for p in probabilities],
        "top_slice": top, "top_probability": round(top_prob, 4),
        "top_slices": [{"index": int(i), "probability": round(float(probabilities[i]), 4)} for i in order],
        "positive_slices": count_positive, "threshold": settings.kidney_threshold,
        "box": box, "location": location,
        "validation": model.test_metrics, "source": model.source,
    }
    result.model_name = "CNN Autoencoder EfficientNet-B3 (KK Desi, seed 46)"
    result.status = "selesai"
    result.finished_at = _now()
    db.commit()
    return top


def _representative(study: Study, prefer: int | None) -> list[int]:
    count = study.num_slices
    series = (study.meta or {}).get("series") or [{"start": 0, "count": count}]
    main = max(series, key=lambda s: s.get("count", 0))
    start, length = int(main.get("start", 0)), int(main.get("count", count))
    if length <= 3:
        picks = list(range(start, start + length))
    else:
        picks = [start + int(length * f) for f in (0.35, 0.5, 0.65)]
    if prefer is not None:
        picks = sorted(set([prefer] + [p for p in picks if abs(p - prefer) > 2][:2]))
    return picks[:3]


def run_vlm(db, study: Study, result: AIResult, prefer: int | None) -> None:
    from .ai import vlm

    result.status = "proses"
    db.commit()
    picks = _representative(study, prefer)
    images = [_load_slice(study.id, i) for i in picks]
    output = vlm.analyze(images, study.modality, study.region, study.contrast, study.clinical_info)
    result.summary = output["summary"]
    result.summary_en = output["summary_en"]
    result.label = output["label"]
    result.model_name = f"MedGemma ({output['model']}) via Ollama"
    result.details = {"slices": picks, "sections": output["sections"]}
    result.status = "selesai"
    result.finished_at = _now()
    db.commit()


def run_ai(db, study: Study) -> None:
    settings = get_settings()
    storage = get_storage()
    for old in list(study.ai_results):
        if old.heatmap_key:
            try:
                storage.delete_prefix(old.heatmap_key)
            except Exception:
                pass
        db.delete(old)
    db.commit()
    mode = (study.meta or {}).get("mode", "deteksi")
    planned = []
    if study.modality == "CT" and study.region in KIDNEY_REGIONS and mode == "deteksi" and settings.kidney_model_path.exists():
        planned.append("kidney_cae")
    planned.append("medgemma")
    results = {}
    for engine in planned:
        item = AIResult(study_id=study.id, engine=engine)
        if engine == "medgemma" and not settings.vlm_enabled:
            item.status, item.error = "dilewati", "AI umum dinonaktifkan oleh admin."
        db.add(item)
        results[engine] = item
    study.status = "analisis_ai"
    db.commit()

    prefer = None
    if "kidney_cae" in results:
        try:
            prefer = run_kidney(db, study, results["kidney_cae"])
        except Exception as exc:
            log.exception("AI ginjal gagal")
            db.rollback()
            results["kidney_cae"].status, results["kidney_cae"].error = "gagal", str(exc)[:1000]
            db.commit()
    vlm_result = results["medgemma"]
    if vlm_result.status != "dilewati":
        try:
            run_vlm(db, study, vlm_result, prefer)
        except Exception as exc:
            log.exception("AI umum gagal")
            db.rollback()
            vlm_result.status, vlm_result.error = "gagal", str(exc)[:1000]
            vlm_result.finished_at = _now()
            db.commit()
    db.refresh(study)
    study.status = "final" if study.diagnoses else "menunggu_diagnosa"
    db.commit()


def handle(db, job: Job) -> None:
    study = db.get(Study, job.study_id)
    if study is None:
        return
    if job.kind == "process":
        process_study(db, study)
    elif job.kind == "ai":
        run_ai(db, study)


def run_pending(limit: int | None = None) -> int:
    """Jalankan job yang antre (dipakai worker & pengujian)."""
    done = 0
    while limit is None or done < limit:
        with SessionLocal() as db:
            job = claim_job(db)
            if job is None:
                return done
            job_id = job.id
            try:
                handle(db, job)
                job = db.get(Job, job_id)
                job.status, job.finished_at = "done", _now()
                db.commit()
            except Exception as exc:
                log.exception("Job %s gagal", job_id)
                db.rollback()
                job = db.get(Job, job_id)
                job.error = str(exc)[:2000]
                job.status = "pending" if job.attempts < 3 else "failed"
                job.finished_at = _now()
                if job.status == "failed":
                    study = db.get(Study, job.study_id)
                    if study:
                        study.status = "gagal"
                        study.processing_error = f"Pemrosesan gagal: {str(exc)[:500]}"
                db.commit()
        done += 1
    return done


def _stop(*_args):
    global _running
    _running = False


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    for _attempt in range(30):
        try:
            with bootstrap_lock():
                init_db()
            break
        except Exception as exc:
            log.warning("Menunggu database (%s)", exc)
            time.sleep(2)
    with SessionLocal() as db:
        requeue_stale_jobs(db, minutes=15)
    log.info("Worker ECO-RADIOLOGY siap")
    while _running:
        try:
            if run_pending(limit=1) == 0:
                time.sleep(2)
        except Exception:
            log.exception("Kesalahan loop worker")
            time.sleep(5)


if __name__ == "__main__":
    main()
