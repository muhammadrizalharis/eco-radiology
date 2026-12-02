"""Ukur waktu pemrosesan seri DICOM asli lewat fungsi worker yang sama dengan produksi.

Contoh (dari folder proyek, memakai inti 0-39 dan 8 utas torch seperti satu worker):
    taskset -c 0-39 .venv/bin/python scripts/ukur_dicom.py --ulang 3 \
        kepala=/data/seri_31 thorax=/data/seri_118 thorax=/data/seri_251 MRI:kepala=/data/seri_mri

Setiap argumen SERI berbentuk [MODALITAS:]REGION=FOLDER (folder berisi berkas satu pemeriksaan, biasanya satu seri
DICOM; modalitas bawaan CT). Bila bobot detektor lesi (models/lesi) terpasang, waktu bantu deteksi lesi diukur
sesudah model spesialis, dengan LESI_THREADS dan LESI_MAX_SLICES dari .env atau lingkungan.
Database (SQLite) dan penyimpanan (lokal, terenkripsi dengan kunci acak sekali pakai) dibuat di folder
kerja sementara di dalam proyek lalu dihapus; database dan MinIO produksi tidak disentuh. Pengaturan
Ollama/MedGemma dibaca dari .env tanpa ditampilkan. Draf MedGemma selalu dibuat baru (cache dilewati)
dan diukur terpisah dari AI spesialis. Unggah berkas tidak dihitung (bergantung jaringan pengguna).
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
import uuid
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_KEYS = ("OLLAMA_URL", "OLLAMA_FALLBACK_URLS", "OLLAMA_KEEP_ALIVE", "VLM_ENABLED", "VLM_MODEL", "VLM_FALLBACK_MODEL",
            "VLM_TIMEOUT", "VLM_QUICK_TIMEOUT", "TRANSLATE_MODELS", "MAX_PREVIEW_SLICES", "VIEWER_HIFI",
            "LESI_ENABLED", "LESI_CONF", "LESI_IOU", "LESI_THREADS", "LESI_MAX_SLICES", "LESI_GATE")


def _load_env(work: Path) -> None:
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() in ENV_KEYS:
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    os.environ.update({
        "DATABASE_URL": f"sqlite:///{work / 'ukur.db'}",
        "STORAGE_BACKEND": "local",
        "LOCAL_STORAGE_DIR": str(work / "storage"),
        "STORAGE_ENCRYPTION_KEY": base64.b64encode(os.urandom(32)).decode(),
        "SEED_DEMO": "false",
    })
    os.environ.pop("STORAGE_ENCRYPTION_KEY_FILE", None)
    os.environ.setdefault("TORCH_NUM_THREADS", "8")
    # berkas sementara konversi worker juga ditaruh di folder kerja, bukan /tmp
    (work / "tmp").mkdir()
    os.environ["TMPDIR"] = str(work / "tmp")
    tempfile.tempdir = str(work / "tmp")


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 1) if values else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("seri", nargs="+", help="[MODALITAS:]REGION=FOLDER, mis. thorax=/data/seri_ct atau MRI:kepala=/data/mri")
    parser.add_argument("--ulang", type=int, default=3, help="jumlah pengulangan per seri (bawaan 3)")
    parser.add_argument("--tanpa-vlm", action="store_true", help="lewati draf MedGemma")
    parser.add_argument("--tanpa-lesi", action="store_true", help="lewati bantu deteksi lesi")
    parser.add_argument("--json", type=Path, help="simpan hasil mentah ke berkas JSON")
    args = parser.parse_args()

    work = ROOT / f".ukur_dicom_{uuid.uuid4().hex[:8]}"
    work.mkdir()
    _load_env(work)
    sys.path.insert(0, str(ROOT))
    try:
        return _run(args)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _run(args) -> int:
    from app.ai import lesi, specialist, vlm
    from app.db import SessionLocal, init_db
    from app.imaging import detect_kind
    from app.labels import SPECIALIST_TASKS
    from app.models import AIResult, Study, StudyFile
    from app.storage import get_storage
    from app.worker import configure_threads, process_study, run_lesion, run_specialist, run_vlm

    threads = configure_threads()
    init_db()
    storage = get_storage()
    use_vlm = not args.tanpa_vlm and vlm.available()
    print(f"Utas torch: {threads}; MedGemma: {'aktif' if use_vlm else 'dilewati'}", flush=True)

    def parse(spec: str) -> tuple[str, str, str]:
        head, _, folder = spec.partition("=")
        modality, _, region = head.rpartition(":")
        modality = (modality or "CT").upper()
        return ("MRI" if modality in ("MR", "MRI") else modality), region, folder

    tasks_needed = {t for spec in args.seri for t in SPECIALIST_TASKS.get(parse(spec)[:2], [])}
    for task in sorted(tasks_needed):
        start = time.perf_counter()
        specialist.get(task)
        print(f"Muat model {task}: {time.perf_counter() - start:.1f} d (sekali per worker)", flush=True)
    detectors = set() if args.tanpa_lesi else {n for spec in args.seri for n in lesi.planned(*parse(spec)[:2])}
    for name in sorted(detectors):
        start = time.perf_counter()
        lesi.session(name)
        print(f"Muat detektor lesi {name}: {time.perf_counter() - start:.1f} d (sekali per worker)", flush=True)

    raw, summary = [], []
    for number, spec in enumerate(args.seri):
        modality, region, folder = parse(spec)
        files = sorted(p for p in Path(folder).rglob("*") if p.is_file())
        tasks = [t for t in SPECIALIST_TASKS.get((modality, region), []) if specialist.available(t)]
        runs = []
        for rep in range(args.ulang + (1 if use_vlm and number == 0 else 0)):
            warmup = use_vlm and number == 0 and rep == 0   # putaran pertama memanaskan MedGemma, tidak dihitung
            with SessionLocal() as db:
                study = Study(accession=f"UKUR{uuid.uuid4().hex[:12]}", hospital_id=uuid.uuid4(), uploaded_by_id=uuid.uuid4(),
                              modality=modality, region=region, study_date=date.today(), clinical_info="", meta={"mode": "deteksi"})
                db.add(study)
                db.flush()
                for path in files:
                    key = f"studies/{study.id}/original/{uuid.uuid4()}"
                    with path.open("rb") as handle:
                        kind = detect_kind(path.name, handle.read(132))
                        handle.seek(0)
                        storage.put_file(key, handle, "application/dicom")
                    db.add(StudyFile(study_id=study.id, filename=path.name, object_key=key, size=path.stat().st_size, kind=kind))
                db.commit()

                t0 = time.perf_counter()
                process_study(db, study)
                t_process = time.perf_counter() - t0
                t_spec, per_task, prefer, done = 0.0, {}, None, {}
                for task in tasks:
                    item = AIResult(study_id=study.id, engine=f"spec:{task}")
                    db.add(item)
                    db.commit()
                    t1 = time.perf_counter()
                    found = run_specialist(db, study, item)
                    per_task[task] = time.perf_counter() - t1
                    t_spec += per_task[task]
                    prefer = prefer if prefer is not None else found
                    if item.status == "selesai" and item.details:
                        done[task] = item.details
                t_lesi, lesi_info = None, None
                if detectors and lesi.planned(modality, region):
                    item = AIResult(study_id=study.id, engine="lesi")
                    db.add(item)
                    db.commit()
                    t3 = time.perf_counter()
                    run_lesion(db, study, item, done)
                    t_lesi = time.perf_counter() - t3
                    d = item.details or {}
                    lesi_info = {"status": item.status, "label": item.label, "kelas_spesialis": {t: v.get("class") for t, v in done.items()}, "slice_dianalisis": d.get("slices_analyzed"),
                                 "kotak": d.get("total"), "dilewati": d.get("skipped"), "approx": d.get("approx")}
                t_vlm = None
                if use_vlm:
                    item = AIResult(study_id=study.id, engine="medgemma")
                    db.add(item)
                    db.commit()
                    t2 = time.perf_counter()
                    run_vlm(db, study, item, prefer, use_cache=False)
                    t_vlm = time.perf_counter() - t2
                row = {"seri": number + 1, "modalitas": modality, "region": region, "berkas": len(files),
                       "slice": study.num_slices, "proses": t_process, "spesialis": t_spec, "per_tugas": per_task,
                       "lesi": t_lesi, "lesi_info": lesi_info, "medgemma": t_vlm, "pemanasan": warmup}
                storage.delete_prefix(f"studies/{study.id}/")
            raw.append(row)
            label = "pemanasan" if warmup else f"ulang {len(runs) + 1}"
            print(f"Seri {number + 1} ({region}, {len(files)} berkas → {row['slice']} slice) {label}: "
                  f"proses {t_process:.1f} d, spesialis {t_spec:.1f} d"
                  + (f", lesi {t_lesi:.1f} d [{lesi_info['label'] or lesi_info['status']}]" if t_lesi is not None else "")
                  + (f", MedGemma {t_vlm:.1f} d" if t_vlm is not None else ""), flush=True)
            if not warmup:
                runs.append(row)
        median_vlm = _median([r["medgemma"] for r in runs if r["medgemma"] is not None])
        item = {"seri": number + 1, "modalitas": modality, "region": region, "berkas": len(files), "slice": runs[0]["slice"],
                "proses": _median([r["proses"] for r in runs]),
                "spesialis": _median([r["spesialis"] for r in runs]),
                "per_tugas": {t: _median([r["per_tugas"][t] for r in runs]) for t in tasks},
                "lesi": _median([r["lesi"] for r in runs if r["lesi"] is not None]),
                "lesi_info": runs[-1]["lesi_info"],
                "medgemma": median_vlm,
                "total_tanpa_medgemma": _median([r["proses"] + r["spesialis"] + (r["lesi"] or 0) for r in runs])}
        if use_vlm:
            item["total"] = _median([r["proses"] + r["spesialis"] + (r["lesi"] or 0) + (r["medgemma"] or 0) for r in runs])
        summary.append(item)

    print("\nMedian per seri (detik):")
    for item in summary:
        print(json.dumps(item, ensure_ascii=False))
    if args.json:
        args.json.write_text(json.dumps({"median": summary, "mentah": raw}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
