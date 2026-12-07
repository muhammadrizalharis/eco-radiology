from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from sqlalchemy import func, select, true
from sqlalchemy.orm import Session

from .. import documents, facility, twofa
from ..db import get_db
from ..deps import client_ip, flash, outside_test_hospitals, redirect, render, require_roles
from ..models import AIResult, AuditLog, Hospital, HospitalDocument, Patient, PatientAccess, Referral, Study, User
from ..security import verify_csrf
from ..services import audit
from ..status_layanan import service_status

router = APIRouter()
superadmin = require_roles("superadmin")
BACKUP_STALE_AFTER = timedelta(hours=48)  # cadangan harian yang terlewat dua kali dianggap bermasalah


@router.get("/admin")
def admin_home(request: Request, status: str = "", uji: str = "", db: Session = Depends(get_db), user: User = Depends(superadmin)):
    stmt = select(Hospital)
    if status in {"pending", "active", "suspended"}:
        stmt = stmt.where(Hospital.status == status)
    hospitals = db.scalars(stmt.order_by(Hospital.status.desc(), Hospital.created_at.desc())).all()
    # Statistik bawaan tanpa RS uji/demo; ?uji=1 menyertakannya
    include_test = uji == "1"
    test_rs = select(Hospital.id).where(Hospital.is_test.is_(True))

    def real(column):
        return true() if include_test else outside_test_hospitals(column)

    patients_from_test = select(PatientAccess.patient_id).where(PatientAccess.via == "pendaftaran", PatientAccess.hospital_id.in_(test_rs))
    stats = {
        "hospitals": db.scalar(select(func.count(Hospital.id)).where(real(Hospital.id))) or 0,
        "pending": db.scalar(select(func.count(Hospital.id)).where(Hospital.status == "pending")) or 0,
        "users": db.scalar(select(func.count(User.id)).where(real(User.hospital_id))) or 0,
        "patients": db.scalar(select(func.count(Patient.id)).where(true() if include_test else Patient.id.not_in(patients_from_test))) or 0,
        "studies": db.scalar(select(func.count(Study.id)).where(Study.status != "unggah", real(Study.hospital_id))) or 0,
        "ai": db.scalar(select(func.count(AIResult.id)).join(Study).where(AIResult.status == "selesai", real(Study.hospital_id))) or 0,
        "referrals": db.scalar(select(func.count(Referral.id)).where(real(Referral.from_hospital_id))) or 0,
        "test_hospitals": db.scalar(select(func.count(Hospital.id)).where(Hospital.is_test.is_(True))) or 0,
        "include_test": include_test,
    }
    user_counts = dict(db.execute(select(User.hospital_id, func.count(User.id)).group_by(User.hospital_id)).all())
    backup = db.scalar(select(AuditLog).where(AuditLog.action == "cadangan").order_by(AuditLog.created_at.desc()).limit(1))
    backup_stale = False
    if backup is not None:
        made_at = backup.created_at if backup.created_at.tzinfo else backup.created_at.replace(tzinfo=timezone.utc)
        backup_stale = datetime.now(timezone.utc) - made_at > BACKUP_STALE_AFTER
    return render(request, "admin.html", db=db, user=user, hospitals=hospitals, stats=stats, status=status, user_counts=user_counts,
                  backup=backup, backup_stale=backup_stale, layanan=service_status(db))


@router.get("/admin/rs/{hospital_id}")
def hospital_verification(hospital_id: uuid.UUID, request: Request, db: Session = Depends(get_db), user: User = Depends(superadmin)):
    hospital = db.get(Hospital, hospital_id)
    if hospital is None:
        raise HTTPException(404, "Rumah sakit tidak ditemukan.")
    staff = db.scalars(select(User).where(User.hospital_id == hospital.id).order_by(User.created_at)).all()
    docs = documents.for_hospital(db, hospital.id)
    return render(request, "admin_hospital.html", db=db, user=user, h=hospital, staff=staff, docs=docs, doc_kinds=documents.KINDS,
                  doc_required=documents.required_kinds(hospital.accreditation_status),
                  notes=facility.verification_notes(hospital), sirs_url=facility.sirs_url(hospital),
                  accreditation_status=facility.ACCREDITATION_STATUS, bodies=facility.HOSPITAL_ACCREDITATION_BODIES,
                  changed_after_verification=bool(hospital.verified_at and hospital.profile_updated_at
                                                  and hospital.profile_updated_at > hospital.verified_at))


@router.get("/admin/rs/{hospital_id}/dokumen/{doc_id}")
def hospital_document(hospital_id: uuid.UUID, doc_id: uuid.UUID, request: Request, db: Session = Depends(get_db),
                      user: User = Depends(superadmin)):
    doc = db.get(HospitalDocument, doc_id)
    if doc is None or doc.hospital_id != hospital_id:
        raise HTTPException(404, "Dokumen tidak ditemukan.")
    audit(db, "lihat_dokumen_rs", user, hospital_id=hospital_id, detail=f"{documents.KINDS.get(doc.kind, doc.kind)}: {doc.filename}",
          ip=client_ip(request))
    db.commit()
    return documents.download_response(doc)


@router.post("/admin/rs/{hospital_id}/status", dependencies=[Depends(verify_csrf)])
def set_hospital_status(hospital_id: uuid.UUID, request: Request, status: str = Form(...), note: str = Form(""),
                        next: str = Form("/admin"), db: Session = Depends(get_db), user: User = Depends(superadmin)):
    hospital = db.get(Hospital, hospital_id)
    if hospital is None or status not in {"active", "suspended"}:
        raise HTTPException(404, "Rumah sakit tidak ditemukan.")
    hospital.status = status
    note = note.strip()[:1000]
    if status == "active":
        hospital.verified_at, hospital.verified_by = datetime.now(timezone.utc), user.name
    if note or status == "active":
        hospital.verification_note = note
    audit(db, "status_rs", user, hospital_id=hospital.id, detail=f"{hospital.code} → {status}" + (f"; catatan: {note}" if note else ""),
          ip=client_ip(request))
    db.commit()
    flash(request, f"{hospital.name} {'diaktifkan' if status == 'active' else 'dinonaktifkan'}.")
    return redirect(next if re.fullmatch(r"/admin/rs/[0-9a-f-]{36}", next) else "/admin")


@router.post("/admin/rs/{hospital_id}/uji", dependencies=[Depends(verify_csrf)])
def set_hospital_test_flag(hospital_id: uuid.UUID, request: Request, is_test: str = Form(""), db: Session = Depends(get_db),
                           user: User = Depends(superadmin)):
    """Menandai RS sebagai RS uji/demo: disembunyikan dari akun RS sungguhan dan tidak dihitung di statistik platform."""
    hospital = db.get(Hospital, hospital_id)
    if hospital is None:
        raise HTTPException(404, "Rumah sakit tidak ditemukan.")
    hospital.is_test = is_test == "1"
    audit(db, "tanda_rs_uji", user, hospital_id=hospital.id, detail=f"{hospital.code} uji={hospital.is_test}", ip=client_ip(request))
    db.commit()
    flash(request, f"{hospital.name} {'ditandai sebagai RS uji/demo' if hospital.is_test else 'tidak lagi ditandai RS uji/demo'}.")
    return redirect(f"/admin/rs/{hospital.id}")


@router.post("/admin/pengguna/{user_id}/reset-2fa", dependencies=[Depends(verify_csrf)])
def reset_user_twofa(user_id: uuid.UUID, request: Request, db: Session = Depends(get_db), user: User = Depends(superadmin)):
    """Untuk pengguna RS yang kehilangan HP autentikator sekaligus kode pemulihannya."""
    target = db.get(User, user_id)
    if target is None or target.hospital_id is None:
        raise HTTPException(404, "Pengguna tidak ditemukan.")
    if target.totp_secret:
        twofa.disable(db, target)
        audit(db, "reset_2fa", user, hospital_id=target.hospital_id, detail=f"{target.email}", ip=client_ip(request))
        db.commit()
        flash(request, f"Verifikasi dua langkah {target.name} dinonaktifkan. Minta pengguna mengaktifkannya kembali.")
    return redirect(f"/admin/rs/{target.hospital_id}")


@router.post("/admin/mode-rs", dependencies=[Depends(verify_csrf)])
def switch_acting_hospital(request: Request, hospital_id: str = Form(...), next: str = Form("/dasbor"),
                           db: Session = Depends(get_db), user: User = Depends(superadmin)):
    try:
        hospital = db.get(Hospital, uuid.UUID(hospital_id))
    except ValueError:
        hospital = None
    if hospital is None or hospital.status != "active":
        raise HTTPException(404, "Rumah sakit aktif tidak ditemukan.")
    request.session["act_hid"] = str(hospital.id)
    audit(db, "mode_rs", user, hospital_id=hospital.id, detail=hospital.name, ip=client_ip(request))
    db.commit()
    flash(request, f"Mode RS: semua menu kini dibuka sebagai {hospital.name}.", "info")
    target = next if next.startswith("/") and not next.startswith(("//", "/\\")) else "/dasbor"
    return redirect(target)


@router.get("/admin/audit")
def audit_redirect():
    return redirect("/pengaturan/audit", 301)


@router.get("/pengaturan/audit")
def audit_log(request: Request, page: int = 1, aksi: str = "", db: Session = Depends(get_db), user: User = Depends(superadmin)):
    stmt = select(AuditLog)
    if aksi:
        stmt = stmt.where(AuditLog.action == aksi)
    page = max(page, 1)
    rows = db.scalars(stmt.order_by(AuditLog.created_at.desc()).offset((page - 1) * 50).limit(51)).all()
    actions = db.scalars(select(AuditLog.action).distinct().order_by(AuditLog.action)).all()
    return render(request, "audit.html", db=db, user=user, rows=rows[:50], has_next=len(rows) > 50, page=page, aksi=aksi, actions=actions)
