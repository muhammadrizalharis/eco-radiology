from __future__ import annotations

import hashlib
import mimetypes
import uuid
from datetime import date

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from .. import codes
from ..config import get_settings
from ..db import get_db
from ..deps import client_ip, flash, redirect, render, require_hospital_user
from ..imaging import detect_kind
from ..labels import AI_STATUS, ANALYSIS_MODES, MODALITIES, REGIONS, STUDY_STATUS
from ..models import Diagnosis, Job, Patient, PatientAccess, Study, StudyFile, User
from ..security import verify_csrf
from ..services import audit, can_view_study, enqueue, has_patient_access, unique_code
from ..storage import get_storage
from ..worker import hf_key, load_viewer_info, slice_key, thumb_key

router = APIRouter()
MAX_FILES_PER_REQUEST = 300


def _ai_parts(study: Study):
    """(hasil spesialis berurutan, hasil utama, hasil MedGemma). Utama = spesialis pertama yang selesai & abnormal, atau pertama yang selesai."""
    specs = [r for r in study.ai_results if r.engine.startswith("spec:")]
    done = [r for r in specs if r.status == "selesai"]
    primary = next((r for r in done if not r.details.get("normal")), done[0] if done else (specs[0] if specs else None))
    general = next((r for r in study.ai_results if r.engine == "medgemma"), None)
    return specs, primary, general


def _lesion(study: Study):
    """Hasil bantu deteksi lesi (YOLO) atau None."""
    return next((r for r in study.ai_results if r.engine == "lesi"), None)


def get_study(db: Session, user: User, study_id: uuid.UUID) -> Study:
    study = db.get(Study, study_id)
    if study is None or not can_view_study(db, user, study):
        raise HTTPException(404, "Pemeriksaan tidak ditemukan atau Anda tidak memiliki akses.")
    return study


def _own(study: Study, user: User) -> None:
    if study.hospital_id != user.hospital_id and user.role != "superadmin":
        raise HTTPException(403, "Hanya RS pelaksana pemeriksaan yang dapat melakukan tindakan ini.")


def _patients_for(db: Session, user: User):
    return db.scalars(select(Patient).join(PatientAccess, PatientAccess.patient_id == Patient.id)
                      .where(PatientAccess.hospital_id == user.hospital_id).order_by(Patient.created_at.desc()).limit(300)).all()


def _validate_meta(modality: str, region: str, mode: str, study_date: str) -> tuple[str | None, date]:
    try:
        when = date.fromisoformat(study_date) if study_date else date.today()
    except ValueError:
        return "Tanggal pemeriksaan tidak valid.", date.today()
    if modality not in MODALITIES:
        return "Pilih modalitas CT Scan atau MRI.", when
    if region not in REGIONS:
        return "Pilih jenis pemeriksaan (region).", when
    if mode not in ANALYSIS_MODES:
        return "Mode analisis tidak valid.", when
    if when > date.today():
        return "Tanggal pemeriksaan tidak boleh di masa depan.", when
    return None, when


def _create_study(db: Session, user: User, *, patient_id: str, modality: str, region: str, mode: str,
                  study_date: date, clinical_info: str, contrast: bool) -> Study:
    patient_uuid = None
    if patient_id:
        try:
            patient_uuid = uuid.UUID(patient_id)
        except ValueError as exc:
            raise HTTPException(400, "Pasien tidak valid.") from exc
        if not has_patient_access(db, user, patient_uuid):
            raise HTTPException(403, "Anda tidak memiliki akses ke pasien ini.")
    study = Study(accession=unique_code(db, Study.accession, codes.new_accession), patient_id=patient_uuid,
                  hospital_id=user.hospital_id, modality=modality, region=region, study_date=study_date,
                  clinical_info=clinical_info.strip()[:4000], contrast=contrast, uploaded_by_id=user.id,
                  meta={"mode": mode}, status="unggah")
    db.add(study)
    db.flush()
    audit(db, "buat_pemeriksaan", user, patient_id=patient_uuid, study_id=study.id, detail=f"{modality} {region}")
    return study


async def _store_files(db: Session, study: Study, files: list[UploadFile]) -> int:
    settings = get_settings()
    storage = get_storage()
    limit = settings.max_upload_mb * 1024 * 1024
    used = sum(f.size for f in study.files)
    stored = 0
    for upload in files:
        if not isinstance(upload, UploadFile) or not upload.filename:
            continue
        name = upload.filename.replace("\\", "/").split("/")[-1][:250] or "berkas"
        handle = upload.file
        handle.seek(0)
        head = handle.read(132)
        digest = hashlib.sha256(head)
        size = len(head)
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
            size += len(chunk)
        if size == 0:
            continue
        if used + size > limit:
            raise HTTPException(413, f"Total unggahan melebihi batas {settings.max_upload_mb} MB per pemeriksaan.")
        kind = detect_kind(name, head)
        handle.seek(0)
        file_id = uuid.uuid4()
        key = f"studies/{study.id}/original/{file_id}"
        content_type = upload.content_type or mimetypes.guess_type(name)[0] or "application/octet-stream"
        storage.put_file(key, handle, content_type)
        db.add(StudyFile(id=file_id, study_id=study.id, filename=name, object_key=key, content_type=content_type,
                         size=size, sha256=digest.hexdigest(), kind=kind))
        used += size
        stored += 1
    db.flush()
    return stored


@router.get("/diagnosa")
def new_analysis(request: Request, pasien: str = "", db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    from ..ai import specialist

    return render(request, "diagnose_new.html", db=db, user=user, patients=_patients_for(db, user), selected=pasien,
                  today=date.today().isoformat(), catalog=specialist.catalog())


@router.post("/diagnosa", dependencies=[Depends(verify_csrf)])
async def new_analysis_submit(request: Request, db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    """Fallback tanpa JavaScript: metadata + berkas dalam satu formulir."""
    form = await request.form(max_files=MAX_FILES_PER_REQUEST, max_fields=50)
    error, when = _validate_meta(str(form.get("modality", "")), str(form.get("region", "")),
                                 str(form.get("mode", "deteksi")), str(form.get("study_date", "")))
    files = [f for f in form.getlist("files") if isinstance(f, UploadFile) and f.filename]
    if not error and not files:
        error = "Pilih minimal satu berkas citra."
    if error:
        flash(request, error, "danger")
        return redirect("/diagnosa")
    study = _create_study(db, user, patient_id=str(form.get("patient_id", "")), modality=str(form["modality"]),
                          region=str(form["region"]), mode=str(form.get("mode", "deteksi")), study_date=when,
                          clinical_info=str(form.get("clinical_info", "")), contrast=form.get("contrast") == "on")
    await _store_files(db, study, files)
    study.status = "diproses"
    enqueue(db, "process", study.id)
    db.commit()
    return redirect(f"/diagnosa/{study.id}")


@router.post("/api/pemeriksaan", dependencies=[Depends(verify_csrf)])
def api_create(patient_id: str = Form(""), modality: str = Form(...), region: str = Form(...), mode: str = Form("deteksi"),
               study_date: str = Form(""), clinical_info: str = Form(""), contrast: str = Form(""),
               db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    error, when = _validate_meta(modality, region, mode, study_date)
    if error:
        raise HTTPException(400, error)
    study = _create_study(db, user, patient_id=patient_id, modality=modality, region=region, mode=mode,
                          study_date=when, clinical_info=clinical_info, contrast=contrast in {"on", "true", "1"})
    db.commit()
    return {"id": str(study.id), "accession": study.accession, "view_url": f"/diagnosa/{study.id}"}


@router.post("/api/pemeriksaan/{study_id}/berkas", dependencies=[Depends(verify_csrf)])
async def api_upload(study_id: uuid.UUID, request: Request, db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    study = get_study(db, user, study_id)
    _own(study, user)
    if study.status != "unggah":
        raise HTTPException(409, "Pemeriksaan sudah diproses; berkas tidak bisa ditambah.")
    form = await request.form(max_files=MAX_FILES_PER_REQUEST, max_fields=20)
    stored = await _store_files(db, study, form.getlist("files"))
    db.commit()
    db.refresh(study, ["files"])   # daftar berkas di objek ini dimuat sebelum berkas baru disimpan
    return {"stored": stored, "total_files": len(study.files)}


@router.post("/api/pemeriksaan/{study_id}/proses", dependencies=[Depends(verify_csrf)])
def api_process(study_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    study = get_study(db, user, study_id)
    _own(study, user)
    if study.status != "unggah":
        return {"view_url": f"/diagnosa/{study.id}"}
    if not study.files:
        raise HTTPException(400, "Belum ada berkas yang terunggah.")
    study.status = "diproses"
    enqueue(db, "process", study.id)
    db.commit()
    return {"view_url": f"/diagnosa/{study.id}"}


@router.get("/api/pemeriksaan/{study_id}/status")
def api_status(study_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    study = get_study(db, user, study_id)
    queue = None
    if study.status in {"diproses", "analisis_ai"}:
        pending = db.scalars(select(Job).where(Job.status.in_(["pending", "running"])).order_by(Job.created_at)).all()
        ids = [j.study_id for j in pending]
        queue = ids.index(study.id) if study.id in ids else None
    return {
        "status": study.status, "status_label": STUDY_STATUS.get(study.status, (study.status,))[0],
        "num_slices": study.num_slices, "error": study.processing_error, "queue_position": queue,
        "ai": [{"engine": r.engine, "status": r.status, "status_label": AI_STATUS.get(r.status, (r.status,))[0],
                "label": r.label, "class": (r.details or {}).get("class"), "confidence": r.confidence} for r in study.ai_results],
    }


@router.get("/diagnosa/{study_id}")
def study_page(study_id: uuid.UUID, request: Request, db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    study = get_study(db, user, study_id)
    audit(db, "lihat_pemeriksaan", user, patient_id=study.patient_id, study_id=study.id, ip=client_ip(request))
    db.commit()
    specs, primary, general = _ai_parts(study)
    return render(request, "diagnose_view.html", db=db, user=user, study=study, specs=specs, primary=primary, general=general,
                  lesion=_lesion(study),
                  own=study.hospital_id == user.hospital_id or user.role == "superadmin",
                  patients=_patients_for(db, user) if study.patient_id is None else [])


def _stream(key: str, media_type: str, filename: str | None = None) -> Response:
    storage = get_storage()
    try:
        data = storage.get_bytes(key)
    except Exception as exc:
        raise HTTPException(404, "Berkas tidak ditemukan.") from exc
    headers = {"Cache-Control": "private, max-age=86400"}
    if filename:
        headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return Response(data, media_type=media_type, headers=headers)


@router.get("/pemeriksaan/{study_id}/slice/{index}.png")
def slice_image(study_id: uuid.UUID, index: int, db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    study = get_study(db, user, study_id)
    if not 0 <= index < study.num_slices:
        raise HTTPException(404, "Slice tidak ada.")
    return _stream(slice_key(study.id, index), "image/png")


@router.get("/pemeriksaan/{study_id}/viewer.json")
def viewer_data(study_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    study = get_study(db, user, study_id)
    return JSONResponse(load_viewer_info(study), headers={"Cache-Control": "private, max-age=300"})


@router.get("/pemeriksaan/{study_id}/slice16/{index}.png")
def slice_image16(study_id: uuid.UUID, index: int, db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    study = get_study(db, user, study_id)
    if not 0 <= index < study.num_slices:
        raise HTTPException(404, "Slice tidak ada.")
    return _stream(hf_key(study.id, index), "image/png")


@router.get("/pemeriksaan/{study_id}/thumb.jpg")
def thumbnail(study_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    study = get_study(db, user, study_id)
    if not study.num_slices:
        raise HTTPException(404, "Belum ada citra.")
    return _stream(thumb_key(study.id), "image/jpeg")


@router.get("/pemeriksaan/{study_id}/heatmap/{result_id}.png")
def heatmap(study_id: uuid.UUID, result_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    study = get_study(db, user, study_id)
    result = next((r for r in study.ai_results if r.id == result_id and r.heatmap_key), None)
    if result is None:
        raise HTTPException(404, "Heatmap tidak ada.")
    return _stream(result.heatmap_key, "image/png")


@router.get("/pemeriksaan/{study_id}/berkas/{file_id}")
def download_file(study_id: uuid.UUID, file_id: uuid.UUID, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(require_hospital_user)):
    study = get_study(db, user, study_id)
    item = next((f for f in study.files if f.id == file_id), None)
    if item is None:
        raise HTTPException(404, "Berkas tidak ditemukan.")
    audit(db, "unduh_berkas", user, patient_id=study.patient_id, study_id=study.id, detail=item.filename, ip=client_ip(request))
    db.commit()
    safe = item.filename.replace('"', "")
    return StreamingResponse(get_storage().stream(item.object_key), media_type=item.content_type,
                             headers={"Content-Disposition": f'attachment; filename="{safe}"'})


@router.post("/pemeriksaan/{study_id}/diagnosa", dependencies=[Depends(verify_csrf)])
def add_diagnosis(study_id: uuid.UUID, request: Request, findings: str = Form(""), impression: str = Form(...),
                  diagnosis: str = Form(""), icd10: str = Form(""), recommendation: str = Form(""),
                  ai_agreement: str = Form(""), db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    study = get_study(db, user, study_id)
    if not user.can("dokter"):
        raise HTTPException(403, "Hanya dokter/radiolog yang dapat menetapkan diagnosa.")
    if not impression.strip():
        flash(request, "Kesan (impression) wajib diisi.", "danger")
        return redirect(f"/diagnosa/{study.id}#diagnosa")
    db.add(Diagnosis(study_id=study.id, hospital_id=user.hospital_id, author_id=user.id, findings=findings.strip()[:8000],
                     impression=impression.strip()[:4000], diagnosis=diagnosis.strip()[:1000], icd10=icd10.strip().upper()[:20],
                     recommendation=recommendation.strip()[:4000],
                     ai_agreement=ai_agreement if ai_agreement in {"setuju", "sebagian", "tidak_setuju"} else ""))
    if study.status not in {"diproses", "analisis_ai", "unggah"}:
        study.status = "final"
    audit(db, "diagnosa_dokter", user, patient_id=study.patient_id, study_id=study.id, ip=client_ip(request))
    db.commit()
    flash(request, "Diagnosa dokter tersimpan dan dapat dilihat RS rujukan.")
    return redirect(f"/diagnosa/{study.id}#diagnosa")


@router.post("/pemeriksaan/{study_id}/ai-ulang", dependencies=[Depends(verify_csrf)])
def rerun_ai(study_id: uuid.UUID, request: Request, db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    study = get_study(db, user, study_id)
    _own(study, user)
    if not study.num_slices:
        raise HTTPException(400, "Belum ada citra untuk dianalisis.")
    if study.status in {"diproses", "analisis_ai"}:
        flash(request, "Analisis masih berjalan.", "info")
        return redirect(f"/diagnosa/{study.id}")
    study.status = "analisis_ai"
    enqueue(db, "ai", study.id)
    audit(db, "analisis_ulang", user, patient_id=study.patient_id, study_id=study.id)
    db.commit()
    return redirect(f"/diagnosa/{study.id}")


@router.post("/pemeriksaan/{study_id}/pasien", dependencies=[Depends(verify_csrf)])
def attach_patient(study_id: uuid.UUID, request: Request, patient_id: str = Form(...), db: Session = Depends(get_db),
                   user: User = Depends(require_hospital_user)):
    study = get_study(db, user, study_id)
    _own(study, user)
    if study.patient_id is not None:
        raise HTTPException(409, "Pemeriksaan sudah terkait dengan pasien.")
    try:
        patient_uuid = uuid.UUID(patient_id)
    except ValueError as exc:
        raise HTTPException(400, "Pasien tidak valid.") from exc
    if not has_patient_access(db, user, patient_uuid):
        raise HTTPException(403, "Anda tidak memiliki akses ke pasien ini.")
    study.patient_id = patient_uuid
    audit(db, "kaitkan_pasien", user, patient_id=patient_uuid, study_id=study.id)
    db.commit()
    flash(request, "Hasil analisis tersimpan ke rekam pencitraan pasien.")
    return redirect(f"/diagnosa/{study.id}")


@router.post("/pemeriksaan/{study_id}/hapus", dependencies=[Depends(verify_csrf)])
def delete_study(study_id: uuid.UUID, request: Request, db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    study = get_study(db, user, study_id)
    _own(study, user)
    if not user.can("admin", "dokter"):
        raise HTTPException(403, "Hanya admin RS atau dokter yang dapat menghapus pemeriksaan.")
    if study.diagnoses:
        raise HTTPException(409, "Pemeriksaan yang sudah memiliki diagnosa dokter tidak dapat dihapus (rekam medis).")
    if study.status in {"diproses", "analisis_ai"}:
        raise HTTPException(409, "Tunggu pemrosesan selesai sebelum menghapus.")
    patient_id = study.patient_id
    get_storage().delete_prefix(f"studies/{study.id}/")
    for item in list(study.files) + list(study.ai_results):
        db.delete(item)
    for job in db.scalars(select(Job).where(Job.study_id == study.id)).all():
        db.delete(job)
    audit(db, "hapus_pemeriksaan", user, patient_id=patient_id, detail=study.accession)
    db.flush()
    from ..models import AuditLog, referral_studies

    db.execute(referral_studies.delete().where(referral_studies.c.study_id == study.id))
    for log in db.scalars(select(AuditLog).where(AuditLog.study_id == study.id)).all():
        log.study_id = None
    db.delete(study)
    db.commit()
    flash(request, f"Pemeriksaan {study.accession} dihapus.")
    return redirect(f"/pasien?id={patient_id}" if patient_id else "/pemeriksaan")


@router.get("/pemeriksaan")
def study_list(request: Request, status: str = "", modalitas: str = "", page: int = 1, db: Session = Depends(get_db),
               user: User = Depends(require_hospital_user)):
    stmt = select(Study).where(Study.status != "unggah")
    if user.role != "superadmin":
        stmt = stmt.where(Study.hospital_id == user.hospital_id)
    if status in STUDY_STATUS:
        stmt = stmt.where(Study.status == status)
    if modalitas in MODALITIES:
        stmt = stmt.where(Study.modality == modalitas)
    page = max(page, 1)
    rows = db.scalars(stmt.order_by(Study.created_at.desc()).offset((page - 1) * 20).limit(21)).all()
    return render(request, "study_list.html", db=db, user=user, studies=rows[:20], has_next=len(rows) > 20, page=page,
                  status=status, modalitas=modalitas)


@router.get("/pemeriksaan/{study_id}/laporan")
def report(study_id: uuid.UUID, request: Request, db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    study = get_study(db, user, study_id)
    audit(db, "cetak_laporan", user, patient_id=study.patient_id, study_id=study.id, ip=client_ip(request))
    db.commit()
    specs, primary, general = _ai_parts(study)
    qr = None
    if study.patient:
        qr = codes.qr_svg(f"{get_settings().public_base_url}/p/{study.patient.qr_token}", box_size=4)
    return render(request, "report.html", db=db, user=user, study=study, specs=specs, primary=primary, general=general, qr=qr,
                  lesion=_lesion(study),
                  printed=date.today())


@router.get("/api/pasien")
def patient_lookup(q: str = "", db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    like = f"%{q.strip()}%"
    rows = db.scalars(select(Patient).join(PatientAccess, PatientAccess.patient_id == Patient.id)
                      .where(PatientAccess.hospital_id == user.hospital_id,
                             (Patient.name.ilike(like)) | (Patient.patient_no.ilike(like)))
                      .order_by(Patient.name).limit(20)).all()
    return JSONResponse([{"id": str(p.id), "name": p.name, "no": p.patient_no} for p in rows])
