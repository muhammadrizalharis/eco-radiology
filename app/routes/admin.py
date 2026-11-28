from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import client_ip, flash, redirect, render, require_roles
from ..models import AIResult, AuditLog, Hospital, Patient, Referral, Study, User
from ..security import verify_csrf
from ..services import audit

router = APIRouter()
superadmin = require_roles("superadmin")


@router.get("/admin")
def admin_home(request: Request, status: str = "", db: Session = Depends(get_db), user: User = Depends(superadmin)):
    stmt = select(Hospital)
    if status in {"pending", "active", "suspended"}:
        stmt = stmt.where(Hospital.status == status)
    hospitals = db.scalars(stmt.order_by(Hospital.status.desc(), Hospital.created_at.desc())).all()
    stats = {
        "hospitals": db.scalar(select(func.count(Hospital.id))) or 0,
        "pending": db.scalar(select(func.count(Hospital.id)).where(Hospital.status == "pending")) or 0,
        "users": db.scalar(select(func.count(User.id))) or 0,
        "patients": db.scalar(select(func.count(Patient.id))) or 0,
        "studies": db.scalar(select(func.count(Study.id)).where(Study.status != "unggah")) or 0,
        "ai": db.scalar(select(func.count(AIResult.id)).where(AIResult.status == "selesai")) or 0,
        "referrals": db.scalar(select(func.count(Referral.id))) or 0,
    }
    user_counts = dict(db.execute(select(User.hospital_id, func.count(User.id)).group_by(User.hospital_id)).all())
    return render(request, "admin.html", db=db, user=user, hospitals=hospitals, stats=stats, status=status, user_counts=user_counts)


@router.post("/admin/rs/{hospital_id}/status", dependencies=[Depends(verify_csrf)])
def set_hospital_status(hospital_id: uuid.UUID, request: Request, status: str = Form(...), db: Session = Depends(get_db),
                        user: User = Depends(superadmin)):
    hospital = db.get(Hospital, hospital_id)
    if hospital is None or status not in {"active", "suspended"}:
        raise HTTPException(404, "Rumah sakit tidak ditemukan.")
    hospital.status = status
    audit(db, "status_rs", user, hospital_id=hospital.id, detail=f"{hospital.code} → {status}", ip=client_ip(request))
    db.commit()
    flash(request, f"{hospital.name} {'diaktifkan' if status == 'active' else 'dinonaktifkan'}.")
    return redirect("/admin")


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
