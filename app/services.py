"""Logika bisnis bersama untuk web & worker."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import codes
from .models import AuditLog, Job, Patient, PatientAccess, Study, User


def audit(db: Session, action: str, user: User | None = None, *, patient_id=None, study_id=None,
          detail: str = "", ip: str = "", hospital_id=None) -> None:
    db.add(AuditLog(action=action, user_id=user.id if user else None,
                    hospital_id=hospital_id or (user.hospital_id if user else None),
                    patient_id=patient_id, study_id=study_id, detail=detail[:2000], ip=ip[:64]))


def has_patient_access(db: Session, user: User, patient_id: uuid.UUID) -> bool:
    if user.role == "superadmin":
        return True
    if user.hospital_id is None:
        return False
    return db.scalar(select(PatientAccess.id).where(
        PatientAccess.patient_id == patient_id, PatientAccess.hospital_id == user.hospital_id)) is not None


def can_view_study(db: Session, user: User, study: Study) -> bool:
    if user.role == "superadmin":
        return True
    if user.hospital_id is None:
        return False
    if study.hospital_id == user.hospital_id:
        return True
    return study.patient_id is not None and has_patient_access(db, user, study.patient_id)


def grant_access(db: Session, patient: Patient, hospital_id: uuid.UUID, via: str, user: User | None, mrn: str = "") -> tuple[PatientAccess, bool]:
    existing = db.scalar(select(PatientAccess).where(
        PatientAccess.patient_id == patient.id, PatientAccess.hospital_id == hospital_id))
    if existing:
        if mrn and not existing.mrn:
            existing.mrn = mrn
        return existing, False
    access = PatientAccess(patient_id=patient.id, hospital_id=hospital_id, via=via,
                           granted_by_id=user.id if user else None, mrn=mrn)
    db.add(access)
    return access, True


def next_patient_no(db: Session, year: int | None = None) -> str:
    year = year or date.today().year
    prefix = f"P-{year}-"
    last = db.scalar(select(func.max(Patient.patient_no)).where(Patient.patient_no.like(f"{prefix}%")))
    seq = int(last.rsplit("-", 1)[1]) + 1 if last else 1
    return codes.format_patient_no(year, seq)


def unique_code(db: Session, column, factory) -> str:
    for _ in range(20):
        value = factory()
        if db.scalar(select(column).where(column == value)) is None:
            return value
    raise RuntimeError("Gagal membuat kode unik")


def create_patient(db: Session, *, hospital_id: uuid.UUID, user: User | None, mrn: str = "", **fields) -> Patient:
    for attempt in range(5):
        patient = Patient(
            patient_no=next_patient_no(db),
            eco_code=unique_code(db, Patient.eco_code, codes.new_eco_code),
            qr_token=unique_code(db, Patient.qr_token, codes.new_qr_token),
            created_by_hospital_id=hospital_id, **fields,
        )
        db.add(patient)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            if attempt == 4:
                raise
            continue
        grant_access(db, patient, hospital_id, "pendaftaran", user, mrn=mrn or patient.patient_no.replace("P-", "RM-"))
        return patient
    raise RuntimeError("Gagal membuat pasien")


def enqueue(db: Session, kind: str, study_id: uuid.UUID) -> Job:
    job = Job(kind=kind, study_id=study_id)
    db.add(job)
    return job


def claim_job(db: Session) -> Job | None:
    stmt = select(Job).where(Job.status == "pending").order_by(Job.created_at).limit(1).with_for_update(skip_locked=True)
    job = db.scalar(stmt)
    if job is None:
        return None
    job.status = "running"
    job.attempts += 1
    job.started_at = datetime.now(timezone.utc)
    db.commit()
    return job


def requeue_stale_jobs(db: Session, minutes: int = 30) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    jobs = db.scalars(select(Job).where(Job.status == "running", Job.started_at < cutoff)).all()
    for job in jobs:
        job.status = "pending"
    db.commit()
    return len(jobs)


def age_years(birth: date, today: date | None = None) -> int:
    today = today or date.today()
    return today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))
