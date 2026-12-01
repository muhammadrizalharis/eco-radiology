"""Worker: memproses unggahan (preview slice) lalu menjalankan AI. Jalankan: python -m app.worker"""
from __future__ import annotations

import io
import json
import logging
import re
import signal
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image

from .config import get_settings
from .db import SessionLocal, bootstrap_lock, init_db
from .imaging import convert_files, to_png, to_png16, to_thumbnail, viewer_info
from .labels import SPECIALIST_TASKS
from .models import AIResult, Job, Study
from .services import claim_job, enqueue, requeue_stale_jobs
from .storage import get_storage

log = logging.getLogger("eco.worker")
_running = True


def slice_key(study_id, index: int) -> str:
    return f"studies/{study_id}/slices/{index:04d}.png"


def hf_key(study_id, index: int) -> str:
    """PNG 16-bit nilai asli (HU untuk CT) untuk window/level di penampil."""
    return f"studies/{study_id}/slices/hf/{index:04d}.png"


def viewer_key(study_id) -> str:
    return f"studies/{study_id}/slices/viewer.json"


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
        result = convert_files(paths, study.modality, study.region, tmpdir, settings.max_preview_slices,
                               keep_raw=settings.viewer_hifi)
    storage.delete_prefix(f"studies/{study.id}/slices/")
    for index, item in enumerate(result.slices):
        storage.put_bytes(slice_key(study.id, index), to_png(item.pixels), "image/png")
    hifi_slices, hifi_bytes = _write_viewer_data(storage, study.id, result)
    if result.slices:
        middle = result.slices[len(result.slices) // 2].pixels
        storage.put_bytes(thumb_key(study.id), to_thumbnail(middle), "image/jpeg")
    meta = {key: value for key, value in (study.meta or {}).items() if key not in {"photo_cropped", "photo_no_scan", "camera_photos"}}
    meta.update(result.meta)
    meta["series"] = result.series
    meta["skipped"] = result.skipped[:50]
    meta["hifi_slices"], meta["hifi_bytes"] = hifi_slices, hifi_bytes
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


def _write_viewer_data(storage, study_id, result) -> tuple[int, int]:
    """Simpan PNG 16-bit per slice + viewer.json. Mengembalikan (jumlah slice 16-bit, total byte)."""
    if not result.slices:
        return 0, 0
    count = total = 0
    for index, item in enumerate(result.slices):
        if item.raw is None:
            continue
        data = to_png16(item.raw, result.viewer_series[item.series]["hf"])
        storage.put_bytes(hf_key(study_id, index), data, "image/png")
        count += 1
        total += len(data)
    info = json.dumps(viewer_info(result), separators=(",", ":")).encode()
    storage.put_bytes(viewer_key(study_id), info, "application/json")
    return count, total


def load_viewer_info(study: Study) -> dict:
    """viewer.json studi; studi lama (tanpa data 16-bit) mendapat versi ringkas dari meta seri."""
    try:
        info = json.loads(get_storage().get_bytes(viewer_key(study.id)))
        if len(info.get("slices", [])) == study.num_slices:
            return info
    except Exception:
        pass
    series = (study.meta or {}).get("series") or [{"name": "Citra", "start": 0, "count": study.num_slices}]
    slices = [{"s": 0} for _ in range(study.num_slices)]
    output = []
    for number, item in enumerate(series):
        start, count = int(item.get("start", 0)), int(item.get("count", 0))
        for index in range(max(0, start), min(study.num_slices, start + count)):
            slices[index]["s"] = number
        output.append({"name": item.get("name", ""), "start": start, "count": count, "modality": study.modality,
                       "unit": "", "desc": "", "wl0": None, "hf": None})
    return {"version": 1, "series": output, "slices": slices}


def backfill_viewer(db, study: Study) -> bool:
    """Lengkapi studi lama (hanya preview 8-bit) dengan data 16-bit, tanpa mengubah slice, AI, atau diagnosa."""
    settings = get_settings()
    storage = get_storage()
    if study.status in {"unggah", "diproses"} or not study.num_slices:
        return False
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
    if len(result.slices) != study.num_slices:
        log.warning("Studi %s: jumlah slice berbeda (%s ≠ %s), dilewati", study.id, len(result.slices), study.num_slices)
        return False
    storage.delete_prefix(f"studies/{study.id}/slices/hf/")
    count, total = _write_viewer_data(storage, study.id, result)
    meta = dict(study.meta or {})
    meta["hifi_slices"], meta["hifi_bytes"] = count, total
    study.meta = meta
    db.commit()
    return True


def backfill_all(study_ids: list[str] | None = None) -> int:
    done = 0
    with SessionLocal() as db:
        query = db.query(Study).filter(Study.num_slices > 0)
        studies = [s for s in query.all() if not study_ids or str(s.id) in study_ids]
        for study in studies:
            if not study_ids and (study.meta or {}).get("hifi_slices") is not None:
                continue
            try:
                if backfill_viewer(db, study):
                    done += 1
                    log.info("Studi %s: data penampil 16-bit dibuat", study.id)
            except Exception:
                db.rollback()
                log.exception("Studi %s: gagal membuat data penampil", study.id)
    return done


def _load_slice(study_id, index: int) -> np.ndarray:
    data = get_storage().get_bytes(slice_key(study_id, index))
    return np.asarray(Image.open(io.BytesIO(data)).convert("RGB"))


def run_specialist(db, study: Study, result: AIResult) -> int | None:
    from .ai import specialist

    task = result.engine.split(":", 1)[1]
    result.status = "proses"
    db.commit()
    indices = specialist.sample_indices(study.num_slices)
    images = [_load_slice(study.id, i) for i in indices]
    out = specialist.analyze(task, images, indices)
    cam = out.pop("cam")
    if cam is not None:
        key = f"studies/{study.id}/ai/{result.id}_heatmap.png"
        get_storage().put_bytes(key, specialist.overlay_png(_load_slice(study.id, out["slice"]), cam), "image/png")
        result.heatmap_key = key
    result.label = out["display"] if not out["normal"] else f"Tidak terdeteksi kelainan — {out['display']}"
    result.confidence = out["confidence"]
    if out["normal"]:
        result.summary = (f"{out['title']}: tidak ditemukan pola kelainan pada {out['slices_analyzed']} slice yang dianalisis "
                          f"(kelas '{out['display']}', keyakinan {out['confidence']:.1%}).")
    else:
        icd = out.get("disease", {}).get("icd10")
        result.summary = (f"{out['title']}: terindikasi {out['display']}{f' (ICD-10 {icd})' if icd else ''} dengan keyakinan {out['confidence']:.1%} "
                          f"pada slice {out['slice'] + 1}; {out['slices_abnormal']} dari {out['slices_analyzed']} slice berpola abnormal. "
                          f"Area sorotan model: {out['location']}.")
    result.details = {k: v for k, v in out.items()}
    result.model_name = f"{out['model']} — dilatih pada {out['dataset']}"
    result.status = "selesai"
    result.finished_at = _now()
    db.commit()
    return None if out["normal"] else out["slice"]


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
    from .ai import specialist

    planned = []
    if mode == "deteksi":
        planned += [f"spec:{t}" for t in SPECIALIST_TASKS.get((study.modality, study.region), []) if specialist.available(t)]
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
    for engine, item in results.items():
        if not engine.startswith("spec:"):
            continue
        try:
            found = run_specialist(db, study, item)
            prefer = prefer if prefer is not None else found
        except Exception as exc:
            log.exception("AI spesialis %s gagal", engine)
            db.rollback()
            item.status, item.error = "gagal", str(exc)[:1000]
            item.finished_at = _now()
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
    if "--isi-penampil" in sys.argv:
        # python -m app.worker --isi-penampil [id_studi ...] : lengkapi studi lama dengan data 16-bit.
        ids = [arg for arg in sys.argv[1:] if not arg.startswith("--")]
        log.info("Selesai: %s studi diperbarui", backfill_all(ids or None))
        return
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
