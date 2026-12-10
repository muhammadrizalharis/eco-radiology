"""Worker: memproses unggahan (preview slice) lalu menjalankan AI. Jalankan: python -m app.worker"""
from __future__ import annotations

import io
import json
import logging
import os
import re
import secrets
import signal
import socket
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from PIL import Image

from .config import get_settings
from .db import SessionLocal, bootstrap_lock, init_db
from .imaging import convert_files, to_png, to_png16, to_thumbnail, viewer_info
from .labels import SPECIALIST_TASKS
from .models import AIResult, Job, Study, VLMCache, WorkerHeartbeat
from .services import MAX_JOB_ATTEMPTS, claim_job, enqueue, finish_job, renew_job_leases, requeue_expired_leases
from .storage import get_storage

log = logging.getLogger("eco.worker")
_running = True
MAINTENANCE_SECONDS = 60
# Identitas unik per proses: semua worker memakai jaringan host dan PID 1 di kontainernya, jadi hostname/PID saja bisa sama
WORKER_ID = f"{socket.gethostname()[:50]}-{os.getpid()}-{secrets.token_hex(4)}"
_state: dict = {"job": None, "done": 0}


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


def _raw_loader(study: Study):
    """Fungsi i → (pratinjau RGB, nilai asli float32 atau None). Nilai asli (HU/intensitas) ada untuk DICOM/NIfTI."""
    storage = get_storage()
    info = load_viewer_info(study)
    series, slices = info.get("series", []), info.get("slices", [])

    def load(index: int):
        preview = _load_slice(study.id, index)
        raw = None
        entry = slices[index] if index < len(slices) else {}
        mapping = series[entry.get("s", 0)].get("hf") if entry.get("hf") and entry.get("s", 0) < len(series) else None
        if mapping:
            try:
                stored = np.asarray(Image.open(io.BytesIO(storage.get_bytes(hf_key(study.id, index)))), dtype=np.float32)
                if stored.shape[:2] == preview.shape[:2]:
                    raw = stored * float(mapping["slope"]) + float(mapping["intercept"])
            except Exception:
                log.warning("Studi %s slice %s: data 16-bit tidak terbaca, detektor memakai pratinjau", study.id, index)
        return preview, raw

    return load


def run_lesion(db, study: Study, result: AIResult, spec: dict[str, dict]) -> None:
    """Bantu deteksi lesi (YOLO11s ONNX): kotak lesi per slice. spec = hasil model klasifikasi (task → details)."""
    from .ai import lesi

    settings = get_settings()
    names = lesi.planned(study.modality, study.region)
    run, skipped = [], []
    for name in names:
        ok, reason = lesi.gate(name, spec)
        (run if ok else skipped).append(name)
        if not ok:
            log.info("Detektor %s dilewati: %s", name, reason)
    titles = ", ".join(lesi.DETECTORS[n]["title"] for n in skipped)
    if not run:
        result.status = "dilewati"
        result.error = (f"Detektor lesi ({titles}) tidak dijalankan karena model klasifikasi tidak menemukan kelainan yang relevan."
                        if skipped else "Detektor lesi tidak tersedia untuk pemeriksaan ini.")
        result.details = {"skipped": skipped, "models": [], "detections": []}
        result.finished_at = _now()
        db.commit()
        return
    result.status = "proses"
    db.commit()
    focus = []
    for details in spec.values():
        if details.get("slice") is not None and not details.get("normal"):
            focus.append(int(details["slice"]))
        focus += [int(t["index"]) for t in details.get("top_slices", [])[:3] if t.get("index") is not None]
    indices = lesi.pick_slices(study.num_slices, settings.lesi_max_slices, focus)
    started = time.monotonic()
    out = lesi.detect(run, indices, _raw_loader(study), study.region)
    out["seconds"] = round(time.monotonic() - started, 2)
    out["skipped"] = skipped
    out["slices_total"] = study.num_slices
    top = out["detections"][0] if out["detections"] else None
    scope = f"{out['slices_analyzed']} dari {study.num_slices} slice" if study.num_slices > 1 else "citra ini"
    if top:
        result.label = f"Bantu deteksi: {top['label']} {top['conf']:.0%}" + (f" (slice {top['i'] + 1})" if study.num_slices > 1 else "")
        result.confidence = top["conf"]
        parts = [f"{c['label']} (maks {c['conf']:.0%}" + (f", {c['slices']} slice" if study.num_slices > 1 else "") + ")"
                 for c in sorted(out["classes"], key=lambda c: -c["conf"])]
        result.summary = (f"Detektor lesi menandai {out['total']} kotak dengan keyakinan ≥ {out['conf']:.0%} pada {scope}: "
                          f"{'; '.join(parts)}. Kotak adalah bantu deteksi, bukan diagnosis — periksa langsung pada citra.")
    else:
        result.label = "Bantu deteksi: tidak ada kotak lesi"
        result.confidence = None
        result.summary = (f"Detektor lesi tidak menandai kotak dengan keyakinan ≥ {out['conf']:.0%} pada {scope}. "
                          "Tidak adanya kotak tidak menyingkirkan kelainan.")
    if skipped:
        result.summary += f" Tidak dijalankan: {titles} (model klasifikasi tidak menemukan kelainan yang relevan)."
    result.details = out
    result.model_name = "YOLO11s detektor lesi (" + ", ".join(lesi.DETECTORS[n]["dataset"] for n in run) + ")"
    result.status = "selesai"
    result.finished_at = _now()
    db.commit()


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


def _cached_draft(db, images: list[np.ndarray], study: Study, use_cache: bool) -> dict:
    """Draf MedGemma dengan cache untuk permintaan identik (citra, metadata, model, dan versi prompt sama).

    Cache dilewati saat dokter meminta analisis ulang, agar permintaan itu benar-benar menghasilkan draf baru.
    """
    from .ai import vlm

    hours = get_settings().vlm_cache_hours
    args = (images, study.modality, study.region, study.contrast, study.clinical_info)
    if hours <= 0:
        return vlm.analyze(*args)
    key = vlm.cache_key(*args)
    if use_cache:
        hit = db.get(VLMCache, key)
        created = hit.created_at if hit else None
        if created is not None and created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if hit and created and created > _now() - timedelta(hours=hours):
            log.info("Draf MedGemma diambil dari cache (%s)", key[:12])
            return dict(hit.result)
    output = vlm.analyze(*args)
    try:
        hit = db.get(VLMCache, key)
        if hit:
            hit.result, hit.created_at = output, _now()
        else:
            db.add(VLMCache(key=key, result=output, created_at=_now()))
        db.commit()
    except Exception:
        log.warning("Draf MedGemma tidak dapat disimpan ke cache", exc_info=True)
        db.rollback()
    return output


def run_vlm(db, study: Study, result: AIResult, prefer: int | None, use_cache: bool = True) -> None:
    result.status = "proses"
    db.commit()
    picks = _representative(study, prefer)
    images = [_load_slice(study.id, i) for i in picks]
    output = _cached_draft(db, images, study, use_cache)
    result.summary = output["summary"]
    result.summary_en = output["summary_en"]
    result.label = output["label"]
    result.model_name = f"MedGemma ({output['model']}) via Ollama"
    result.details = {"slices": picks, "sections": output["sections"]}
    result.status = "selesai"
    result.finished_at = _now()
    db.commit()


def run_ai(db, study: Study, use_cache: bool = True) -> None:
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
        from .ai import lesi

        if lesi.planned(study.modality, study.region):
            planned.append("lesi")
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
    if "lesi" in results:
        spec = {e.split(":", 1)[1]: (r.details or {}) for e, r in results.items() if e.startswith("spec:") and r.status == "selesai"}
        try:
            run_lesion(db, study, results["lesi"], spec)
            found = (results["lesi"].details or {}).get("detections") or []
            prefer = prefer if prefer is not None or not found else found[0]["i"]
        except Exception as exc:
            log.exception("Detektor lesi gagal")
            db.rollback()
            item = results["lesi"]
            item.status, item.error = "gagal", str(exc)[:1000]
            item.finished_at = _now()
            db.commit()
    vlm_result = results["medgemma"]
    if vlm_result.status != "dilewati":
        try:
            run_vlm(db, study, vlm_result, prefer, use_cache)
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
        # percobaan pertama job AI pada pemeriksaan yang sudah punya hasil = analisis ulang yang diminta dokter
        rerun = job.attempts <= 1 and bool(study.ai_results)
        run_ai(db, study, use_cache=not rerun)


def run_pending(limit: int | None = None, worker_id: str | None = None) -> int:
    """Jalankan job yang antre (dipakai worker & pengujian). Aman dijalankan oleh banyak proses sekaligus."""
    worker_id = worker_id or WORKER_ID
    done = 0
    while limit is None or done < limit:
        with SessionLocal() as db:
            job = claim_job(db, worker_id)
            if job is None:
                return done
            job_id, study_id = job.id, job.study_id
            _state["job"] = job_id
            try:
                handle(db, job)
                if not finish_job(db, job_id, worker_id, "done"):
                    log.warning("Job %s selesai, tetapi sewanya sudah diambil alih worker lain", job_id)
            except Exception as exc:
                log.exception("Job %s gagal", job_id)
                db.rollback()
                job = db.get(Job, job_id, populate_existing=True)
                final = job is not None and job.attempts >= MAX_JOB_ATTEMPTS
                if finish_job(db, job_id, worker_id, "failed" if final else "pending", str(exc)) and final:
                    study = db.get(Study, study_id)
                    if study:
                        study.status = "gagal"
                        study.processing_error = f"Pemrosesan gagal: {str(exc)[:500]}"
                        db.commit()
            finally:
                _state["job"] = None
        _state["done"] += 1
        done += 1
    return done


def beat(worker_id: str, status: str = "siap") -> None:
    """Catat detak worker dan perpanjang sewa job yang sedang dikerjakannya."""
    with SessionLocal() as db:
        row = db.get(WorkerHeartbeat, worker_id)
        if row is None:
            row = WorkerHeartbeat(worker_id=worker_id, hostname=socket.gethostname()[:120], started_at=_now())
            db.add(row)
        row.seen_at, row.status = _now(), status
        row.current_job_id, row.jobs_done = _state["job"], _state["done"]
        db.commit()
        renew_job_leases(db, worker_id)


def maintenance(lease_seconds: int | None = None) -> None:
    """Pulihkan job dari worker yang mati, buang detak lama dan cache draf kedaluwarsa. Boleh dijalankan semua worker."""
    settings = get_settings()
    with SessionLocal() as db:
        requeued = requeue_expired_leases(db, lease_seconds or settings.worker_lease_seconds)
        if requeued:
            log.warning("%s job dari worker yang berhenti dikembalikan ke antrean", requeued)
        db.query(WorkerHeartbeat).filter(WorkerHeartbeat.seen_at < _now() - timedelta(days=1)).delete(synchronize_session=False)
        if settings.vlm_cache_hours > 0:
            db.query(VLMCache).filter(VLMCache.created_at < _now() - timedelta(hours=settings.vlm_cache_hours)).delete(
                synchronize_session=False)
        db.commit()


def _heartbeat_loop(stop: threading.Event, worker_id: str, every: int) -> None:
    while not stop.wait(every):
        try:
            beat(worker_id, "bekerja" if _state["job"] else "siap")
        except Exception as exc:
            log.warning("Detak worker gagal dicatat (%s)", exc)


def warm_models() -> list[str]:
    """Muat semua model spesialis dan detektor lesi yang terpasang, masing-masing dengan satu inferensi pada citra kosong.

    Tanpa ini model baru dimuat saat pemeriksaan pertama datang, sehingga setelah pemasangan ulang pemeriksaan pertama di
    setiap worker menunggu beberapa detik lebih lama (terukur 3–7 detik, dibanding 0,6–1,6 detik bila model sudah dimuat)."""
    from .ai import lesi, specialist

    started, ready = time.monotonic(), []
    blank = np.zeros((256, 256, 3), dtype=np.uint8)
    for task in specialist.registry():
        if not specialist.available(task):
            continue
        try:
            specialist.get(task).predict([blank])
            ready.append(task)
        except Exception:
            log.exception("Model spesialis %s gagal dimuat", task)
    if get_settings().lesi_enabled:
        for name in lesi.DETECTORS:
            if not lesi.available(name):
                continue
            try:
                lesi.infer(name, blank, 0.5, 0.5)
                ready.append(name)
            except Exception:
                log.exception("Detektor lesi %s gagal dimuat", name)
    log.info("%d model dimuat dalam %.1f detik: %s", len(ready), time.monotonic() - started, ", ".join(ready) or "-")
    return ready


def configure_threads() -> int | None:
    """Batasi utas torch per worker: TORCH_NUM_THREADS, atau (CPU yang boleh dipakai ÷ WORKER_REPLICAS)."""
    value = os.environ.get("TORCH_NUM_THREADS", "auto").strip().lower()
    if value in {"", "auto"}:
        cpus = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
        threads = max(1, cpus // max(1, int(os.environ.get("WORKER_REPLICAS", "1") or 1)))
    else:
        threads = max(1, int(value))
    try:
        import torch
    except ImportError:
        return None
    torch.set_num_threads(threads)
    try:
        torch.set_num_interop_threads(min(2, threads))
    except RuntimeError:
        pass   # sudah ditetapkan sebelumnya di proses ini
    return threads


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
    settings = get_settings()
    threads = configure_threads()
    from .storage import verify_storage_encryption

    verify_storage_encryption()   # kunci enkripsi tidak cocok dengan isi penyimpanan → berhenti di sini, bukan saat memproses
    for _attempt in range(30):
        try:
            with bootstrap_lock():
                init_db()
            break
        except Exception as exc:
            log.warning("Menunggu database (%s)", exc)
            time.sleep(2)
    beat(WORKER_ID)
    stop = threading.Event()
    threading.Thread(target=_heartbeat_loop, args=(stop, WORKER_ID, max(1, settings.worker_heartbeat_seconds)),
                     name="detak-worker", daemon=True).start()
    warm_models()
    log.info("Worker ECO-RADIOLOGY siap (id %s, utas torch %s)", WORKER_ID, threads)
    next_maintenance = 0.0
    while _running:
        try:
            if time.monotonic() >= next_maintenance:
                maintenance()
                next_maintenance = time.monotonic() + MAINTENANCE_SECONDS
            if run_pending(limit=1) == 0:
                time.sleep(2)
        except Exception:
            log.exception("Kesalahan loop worker")
            time.sleep(5)
    stop.set()
    try:
        with SessionLocal() as db:
            db.query(WorkerHeartbeat).filter(WorkerHeartbeat.worker_id == WORKER_ID).delete(synchronize_session=False)
            db.commit()
    except Exception:
        pass
    log.info("Worker %s berhenti", WORKER_ID)


if __name__ == "__main__":
    main()
