from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request
from sqlalchemy import or_, select, true
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import WITA, outside_test_hospitals, render, require_user, visible_hospital
from ..labels import MONTHS_ID
from ..models import AIResult, Article, Hospital, Patient, PatientAccess, Study, User

router = APIRouter()


def _scope_hid(user: User):
    """Akun RS = RS sendiri; Super Admin dalam Mode RS = RS yang dipilih (sama persis dengan yang dilihat akun RS itu).
    Tanpa RS (Super Admin sebelum ada RS aktif) = statistik platform tanpa RS uji; rincian platform ada di /admin."""
    return user.hospital_id


def _scope_studies(user: User):
    stmt = select(Study).where(Study.status != "unggah")
    if _scope_hid(user):
        stmt = stmt.where(Study.hospital_id == _scope_hid(user))
    else:   # statistik platform tanpa data RS uji/demo
        stmt = stmt.where(outside_test_hospitals(Study.hospital_id))
    return stmt


def _real_patients():
    """Pasien yang didaftarkan RS sungguhan (pasien yang didaftarkan RS uji/demo tidak dihitung di statistik platform)."""
    from_test = select(PatientAccess.patient_id).join(Hospital, Hospital.id == PatientAccess.hospital_id).where(
        PatientAccess.via == "pendaftaran", Hospital.is_test.is_(True))
    return Patient.id.not_in(from_test)


def _growth(current: int, previous: int) -> int | None:
    if previous == 0:
        return 100 if current else None
    return round((current - previous) / previous * 100)


def _weekly(datetimes: list[datetime], weeks: int = 7) -> list[int]:
    now = datetime.now(timezone.utc)
    bins = [0] * weeks
    for value in datetimes:
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        index = (now - value).days // 7
        if 0 <= index < weeks:
            bins[weeks - 1 - index] += 1
    return bins


def _card(title: str, total: int, created: list[datetime], icon: str) -> dict:
    now = datetime.now(timezone.utc)
    aware = [c if c.tzinfo else c.replace(tzinfo=timezone.utc) for c in created]
    last30 = sum(1 for c in aware if now - c <= timedelta(days=30))
    prev30 = sum(1 for c in aware if timedelta(days=30) < now - c <= timedelta(days=60))
    return {"title": title, "total": total, "growth": _growth(last30, prev30), "spark": _weekly(aware), "icon": icon}


@router.get("/dasbor")
def dashboard(request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)):
    if _scope_hid(user):
        patient_dates = db.scalars(select(PatientAccess.created_at).where(PatientAccess.hospital_id == user.hospital_id)).all()
        ai_dates = db.scalars(select(AIResult.created_at).join(Study).where(
            Study.hospital_id == user.hospital_id, AIResult.status == "selesai")).all()
    else:
        patient_dates = db.scalars(select(Patient.created_at).where(_real_patients())).all()
        ai_dates = db.scalars(select(AIResult.created_at).join(Study).where(
            AIResult.status == "selesai", outside_test_hospitals(Study.hospital_id))).all()
    # RS uji/demo hanya terhitung bila dasbor milik RS uji/demo, juga saat dibuka Super Admin dalam Mode RS
    test_hidden = true() if user.hospital is not None and user.hospital.is_test else Hospital.is_test.is_(False)
    hospital_dates = db.scalars(select(Hospital.created_at).where(Hospital.status == "active", test_hidden)).all()
    study_dates = db.scalars(_scope_studies(user).with_only_columns(Study.created_at)).all()
    cards = [
        _card("Total Pasien", len(patient_dates), list(patient_dates), "users-solid"),
        _card("Rumah Sakit", len(hospital_dates), list(hospital_dates), "hospital-solid"),
        _card("Analisis AI", len(ai_dates), list(ai_dates), "brain-solid"),
        _card("CT Scan & MRI", len(study_dates), list(study_dates), "ct-machine"),
    ]
    latest_image = None
    if user.hospital_id:
        latest_image = db.scalar(_scope_studies(user).where(Study.num_slices > 0).order_by(Study.created_at.desc()).limit(1))
    recent = db.scalars(_scope_studies(user).order_by(Study.created_at.desc()).limit(5)).all()
    articles = db.scalars(select(Article).where(Article.published.is_(True)).order_by(Article.created_at.desc()).limit(3)).all()
    return render(request, "dashboard.html", db=db, user=user, cards=cards, latest_image=latest_image,
                  recent=recent, articles=articles, chart=chart_data(db, user, 7))


def chart_data(db: Session, user: User, days: int) -> dict:
    days = days if days in (7, 30, 90) else 7
    today = datetime.now(WITA).date()
    start = today - timedelta(days=days - 1)
    rows = db.execute(_scope_studies(user).with_only_columns(Study.created_at, Study.modality).where(
        Study.created_at >= datetime.combine(start, datetime.min.time(), WITA))).all()
    bins = 7 if days == 7 else 6
    size = -(-days // bins)
    ct, mri, names = [0] * bins, [0] * bins, []
    for index in range(bins):
        first = start + timedelta(days=index * size)
        last = min(first + timedelta(days=size - 1), today)
        label = f"{first.day} {MONTHS_ID[first.month - 1]}"
        if size > 1:
            label += f"–{last.day}" if first.month == last.month else f"–{last.day} {MONTHS_ID[last.month - 1]}"
        names.append(label)
    for created, modality in rows:
        local = (created if created.tzinfo else created.replace(tzinfo=timezone.utc)).astimezone(WITA).date()
        index = min((local - start).days // size, bins - 1)
        if index < 0:
            continue
        if modality == "MRI":
            mri[index] += 1
        else:
            ct[index] += 1
    return {"labels": names, "ct": ct, "mri": mri, "days": days}


@router.get("/api/statistik")
def stats_api(hari: int = 7, db: Session = Depends(get_db), user: User = Depends(require_user)):
    return chart_data(db, user, hari)


@router.get("/cari")
def search(request: Request, q: str = "", db: Session = Depends(get_db), user: User = Depends(require_user)):
    term = q.strip()
    patients, hospitals, articles = [], [], []
    if len(term) >= 2:
        like = f"%{term}%"
        if user.hospital_id:
            patients = db.execute(
                select(Patient, PatientAccess.mrn).join(PatientAccess, PatientAccess.patient_id == Patient.id)
                .where(PatientAccess.hospital_id == user.hospital_id,
                       or_(Patient.name.ilike(like), Patient.patient_no.ilike(like), Patient.nik.ilike(like),
                           Patient.eco_code.ilike(like), PatientAccess.mrn.ilike(like)))
                .order_by(Patient.name).limit(20)).all()
        hospitals = db.scalars(select(Hospital).where(Hospital.status == "active", visible_hospital(user), or_(
            Hospital.name.ilike(like), Hospital.city.ilike(like), Hospital.code.ilike(like))).limit(10)).all()
        articles = db.scalars(select(Article).where(Article.published.is_(True), or_(
            Article.title.ilike(like), Article.summary.ilike(like))).limit(10)).all()
    return render(request, "search.html", db=db, user=user, q=term, patients=patients, hospitals=hospitals,
                  articles=articles, today=date.today())
