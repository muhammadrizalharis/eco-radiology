"""Logika bisnis bersama untuk web & worker."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import and_, func, or_, select, update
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


MAX_JOB_ATTEMPTS = 3


def claim_job(db: Session, worker_id: str = "") -> Job | None:
    """Ambil satu job antre secara atomik; aman untuk banyak proses worker sekaligus.

    PostgreSQL: baris dikunci dengan FOR UPDATE SKIP LOCKED sehingga worker lain langsung melompat ke job berikutnya. Di semua
    basis data (termasuk SQLite pada pengujian) status diubah dengan UPDATE bersyarat `status = 'pending'`: hanya satu worker
    yang berhasil mengubahnya, worker lain mencoba job berikutnya.
    """
    for _ in range(10):
        stmt = select(Job.id).where(Job.status == "pending").order_by(Job.created_at).limit(1)
        if db.get_bind().dialect.name == "postgresql":
            stmt = stmt.with_for_update(skip_locked=True)
        job_id = db.scalar(stmt)
        if job_id is None:
            db.rollback()
            return None
        now = datetime.now(timezone.utc)
        claimed = db.execute(
            update(Job).where(Job.id == job_id, Job.status == "pending")
            .values(status="running", attempts=Job.attempts + 1, started_at=now, heartbeat_at=now, finished_at=None,
                    worker_id=worker_id[:80])
            .execution_options(synchronize_session=False)
        ).rowcount
        db.commit()
        if claimed == 1:
            return db.get(Job, job_id, populate_existing=True)
    return None


def renew_job_leases(db: Session, worker_id: str) -> int:
    """Perpanjang sewa semua job yang sedang dikerjakan worker ini (dipanggil berkala oleh utas detak)."""
    count = db.execute(update(Job).where(Job.status == "running", Job.worker_id == worker_id)
                       .values(heartbeat_at=datetime.now(timezone.utc))
                       .execution_options(synchronize_session=False)).rowcount
    db.commit()
    return count


def finish_job(db: Session, job_id: uuid.UUID, worker_id: str, status: str, error: str | None = None) -> bool:
    """Tutup job hanya bila masih dipegang worker ini (sewa tidak diambil alih worker lain)."""
    values: dict = {"status": status, "finished_at": datetime.now(timezone.utc)}
    if error is not None:
        values["error"] = error[:2000]
    if status != "running":
        values["worker_id"] = ""
    done = db.execute(update(Job).where(Job.id == job_id, Job.status == "running", Job.worker_id == worker_id)
                      .values(**values).execution_options(synchronize_session=False)).rowcount
    db.commit()
    return done == 1


def requeue_expired_leases(db: Session, lease_seconds: int) -> int:
    """Kembalikan job `running` yang detaknya berhenti (worker mati/macet) ke antrean, atau gagalkan setelah 3 percobaan."""
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=lease_seconds)
    expired = or_(Job.heartbeat_at < cutoff, and_(Job.heartbeat_at.is_(None), Job.started_at < cutoff))
    stmt = select(Job).where(Job.status == "running", expired)
    if db.get_bind().dialect.name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)
    count = 0
    for job in db.scalars(stmt).all():
        final = job.attempts >= MAX_JOB_ATTEMPTS
        message = f"Worker {job.worker_id or '?'} berhenti memberi detak saat mengerjakan job ini."
        changed = db.execute(update(Job).where(Job.id == job.id, Job.status == "running", expired)
                             .values(status="failed" if final else "pending", worker_id="", error=message,
                                     finished_at=datetime.now(timezone.utc) if final else None)
                             .execution_options(synchronize_session=False)).rowcount
        if changed and final:
            study = db.get(Study, job.study_id)
            if study:
                study.status = "gagal"
                study.processing_error = "Pemrosesan gagal: worker berhenti berulang kali saat memproses pemeriksaan ini."
        count += changed
    db.commit()
    return count


def age_years(birth: date, today: date | None = None) -> int:
    today = today or date.today()
    return today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))
