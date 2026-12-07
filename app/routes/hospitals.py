from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import hides_test_hospitals, render, require_user, visible_hospital
from ..labels import HOSPITAL_KINDS
from ..models import Hospital, Referral, Study, User

router = APIRouter()


@router.get("/rumah-sakit")
def hospital_list(request: Request, q: str = "", kota: str = "", jenis: str = "", db: Session = Depends(get_db),
                  user: User = Depends(require_user)):
    stmt = select(Hospital).where(Hospital.status == "active", visible_hospital(user))
    if user.role == "superadmin":
        stmt = select(Hospital)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Hospital.name.ilike(like), Hospital.code.ilike(like), Hospital.address.ilike(like)))
    if kota:
        stmt = stmt.where(Hospital.city == kota)
    if jenis in HOSPITAL_KINDS:
        stmt = stmt.where(Hospital.kind == jenis)
    hospitals = db.scalars(stmt.order_by(Hospital.name)).all()
    study_counts = dict(db.execute(select(Study.hospital_id, func.count(Study.id)).where(Study.status != "unggah")
                                   .group_by(Study.hospital_id)).all())
    cities = sorted({c for c in db.scalars(select(Hospital.city).where(Hospital.status == "active", visible_hospital(user))).all() if c})
    return render(request, "hospitals.html", db=db, user=user, hospitals=hospitals, study_counts=study_counts,
                  cities=cities, q=q, kota=kota, jenis=jenis, kinds=HOSPITAL_KINDS)


@router.get("/rumah-sakit/{hospital_id}")
def hospital_detail(hospital_id: uuid.UUID, request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)):
    hospital = db.get(Hospital, hospital_id)
    if hospital is None or (hospital.status != "active" and user.role != "superadmin") or (
            hospital.is_test and hides_test_hospitals(user) and hospital.id != user.hospital_id):
        raise HTTPException(404, "Rumah sakit tidak ditemukan.")
    stats = {
        "studies": db.scalar(select(func.count(Study.id)).where(Study.hospital_id == hospital.id, Study.status != "unggah")) or 0,
        "ct": db.scalar(select(func.count(Study.id)).where(Study.hospital_id == hospital.id, Study.modality == "CT")) or 0,
        "mri": db.scalar(select(func.count(Study.id)).where(Study.hospital_id == hospital.id, Study.modality == "MRI")) or 0,
        "referrals_in": db.scalar(select(func.count(Referral.id)).where(Referral.to_hospital_id == hospital.id)) or 0,
    }
    return render(request, "hospital_detail.html", db=db, user=user, hospital=hospital, stats=stats)
