from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import facility
from ..db import get_db
from ..deps import WITA, client_ip, end_session, flash, form_fields, redirect, render, require_user, session_active_elsewhere
from ..labels import ROLES
from ..models import Hospital, User
from ..security import hash_password, password_problem, verify_csrf, verify_password
from ..services import audit

router = APIRouter()
STAFF_ROLES = ("admin", "dokter", "petugas")


def _require_admin(user: User) -> None:
    if not user.can("admin") or user.hospital_id is None:
        raise HTTPException(403, "Hanya admin RS yang dapat mengubah pengaturan ini.")


def _settings(request: Request, db: Session, user: User, tab: str, *, form: dict | None = None, errors: dict | None = None,
              status_code: int = 200):
    users = []
    if user.can("admin") and user.hospital_id:
        users = db.scalars(select(User).where(User.hospital_id == user.hospital_id).order_by(User.role, User.name)).all()
    if tab not in {"akun", "rs", "pengguna"} or (tab != "akun" and not (user.can("admin") and user.hospital_id)):
        tab = "akun"
    sessions = {}
    for u in users:
        if session_active_elsewhere(u, request):
            seen = u.session_seen_at if u.session_seen_at.tzinfo else u.session_seen_at.replace(tzinfo=timezone.utc)
            sessions[u.id] = f"{u.session_device} · {seen.astimezone(WITA):%H:%M}"
    context = {}
    if tab == "rs":
        hospital = user.hospital
        context = {"options": facility.form_options(), "form": form if form is not None else facility.form_values(hospital),
                   "errors": errors or {}, "complete": facility.is_complete(hospital),
                   "locked": facility.locked_fields(hospital, superadmin=user.role == "superadmin")}
    return render(request, "settings.html", db=db, user=user, tab=tab, users=users, status_code=status_code,
                  staff_roles={k: ROLES[k] for k in STAFF_ROLES}, sessions=sessions, **context)


@router.get("/pengaturan")
def settings_page(request: Request, tab: str = "akun", db: Session = Depends(get_db), user: User = Depends(require_user)):
    return _settings(request, db, user, tab)


@router.post("/pengaturan/akun", dependencies=[Depends(verify_csrf)])
def update_account(request: Request, name: str = Form(...), current_password: str = Form(""), new_password: str = Form(""),
                   new_password2: str = Form(""), db: Session = Depends(get_db), user: User = Depends(require_user)):
    if len(name.strip()) < 3:
        flash(request, "Nama minimal 3 karakter.", "danger")
        return redirect("/pengaturan")
    user.name = name.strip()[:200]
    if new_password:
        if not verify_password(current_password, user.password_hash):
            flash(request, "Kata sandi lama salah.", "danger")
            return redirect("/pengaturan")
        problem = password_problem(new_password) or ("Konfirmasi kata sandi tidak sama." if new_password != new_password2 else None)
        if problem:
            flash(request, problem, "danger")
            return redirect("/pengaturan")
        user.password_hash = hash_password(new_password)
        audit(db, "ganti_sandi", user, ip=client_ip(request))
    db.commit()
    flash(request, "Akun diperbarui.")
    return redirect("/pengaturan")


@router.post("/pengaturan/rs", dependencies=[Depends(verify_csrf)])
def update_hospital(request: Request, data: dict = Depends(form_fields), db: Session = Depends(get_db), user: User = Depends(require_user)):
    _require_admin(user)
    hospital = user.hospital
    locked = facility.locked_fields(hospital, superadmin=user.role == "superadmin")
    submitted = {**data, **{field: getattr(hospital, field) for field in locked}}
    clean, errors = facility.validate_facility(submitted)
    code = clean["registry_code"]
    if code and "registry_code" not in errors and code != hospital.registry_code \
            and db.scalar(select(Hospital.id).where(Hospital.registry_code == code, Hospital.id != hospital.id)):
        errors["registry_code"] = "Kode ini sudah dipakai fasilitas lain di ECO-RADIOLOGY."
    if errors:
        form = {key: value for key, value in submitted.items() if key != "csrf_token"}
        return _settings(request, db, user, "rs", form=form, errors=errors, status_code=400)
    changed = [field for field in facility.FACILITY_FIELDS if getattr(hospital, field) != clean[field]]
    if not changed:
        flash(request, "Tidak ada perubahan.", "info")
        return redirect("/pengaturan?tab=rs")
    for field in changed:
        setattr(hospital, field, clean[field])
    hospital.profile_updated_at = datetime.now(timezone.utc)
    audit(db, "ubah_profil_rs", user, hospital_id=hospital.id, detail="Isian diubah: " + ", ".join(changed), ip=client_ip(request))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        form = {key: value for key, value in submitted.items() if key != "csrf_token"}
        return _settings(request, db, user, "rs", form=form, status_code=400,
                         errors={"registry_code": "Kode ini sudah dipakai fasilitas lain di ECO-RADIOLOGY."})
    flash(request, "Profil fasilitas diperbarui.")
    return redirect("/pengaturan?tab=rs")


@router.post("/pengaturan/pengguna", dependencies=[Depends(verify_csrf)])
def add_user(request: Request, name: str = Form(...), email: str = Form(...), role: str = Form(...), password: str = Form(...),
             db: Session = Depends(get_db), user: User = Depends(require_user)):
    _require_admin(user)
    email = email.strip().lower()
    problem = None
    if role not in STAFF_ROLES:
        problem = "Peran tidak valid."
    elif len(name.strip()) < 3:
        problem = "Nama minimal 3 karakter."
    elif not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        problem = "Email tidak valid."
    elif db.scalar(select(User.id).where(func.lower(User.email) == email)):
        problem = "Email sudah dipakai."
    else:
        problem = password_problem(password)
    if problem:
        flash(request, problem, "danger")
        return redirect("/pengaturan?tab=pengguna")
    db.add(User(hospital_id=user.hospital_id, name=name.strip()[:200], email=email, role=role, password_hash=hash_password(password)))
    audit(db, "tambah_pengguna", user, detail=f"{email} ({role})", ip=client_ip(request))
    db.commit()
    flash(request, f"Pengguna {email} ditambahkan sebagai {ROLES[role]}.")
    return redirect("/pengaturan?tab=pengguna")


def _staff(db: Session, admin: User, user_id: uuid.UUID) -> User:
    target = db.get(User, user_id)
    if target is None or target.hospital_id != admin.hospital_id:
        raise HTTPException(404, "Pengguna tidak ditemukan.")
    return target


@router.post("/pengaturan/pengguna/{user_id}/status", dependencies=[Depends(verify_csrf)])
def toggle_user(user_id: uuid.UUID, request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)):
    _require_admin(user)
    target = _staff(db, user, user_id)
    if target.id == user.id:
        raise HTTPException(400, "Anda tidak dapat menonaktifkan akun sendiri.")
    target.is_active = not target.is_active
    if not target.is_active:
        end_session(target)
    audit(db, "status_pengguna", user, detail=f"{target.email} aktif={target.is_active}", ip=client_ip(request))
    db.commit()
    flash(request, f"{target.name} {'diaktifkan' if target.is_active else 'dinonaktifkan'}.")
    return redirect("/pengaturan?tab=pengguna")


@router.post("/pengaturan/pengguna/{user_id}/sandi", dependencies=[Depends(verify_csrf)])
def reset_password(user_id: uuid.UUID, request: Request, password: str = Form(...), db: Session = Depends(get_db),
                   user: User = Depends(require_user)):
    _require_admin(user)
    target = _staff(db, user, user_id)
    problem = password_problem(password)
    if problem:
        flash(request, problem, "danger")
        return redirect("/pengaturan?tab=pengguna")
    target.password_hash = hash_password(password)
    end_session(target)
    audit(db, "reset_sandi", user, detail=target.email, ip=client_ip(request))
    db.commit()
    flash(request, f"Kata sandi {target.name} direset.")
    return redirect("/pengaturan?tab=pengguna")


@router.post("/pengaturan/pengguna/{user_id}/akhiri-sesi", dependencies=[Depends(verify_csrf)])
def force_logout(user_id: uuid.UUID, request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Mengakhiri sesi aktif pengguna (mis. perangkat hilang) agar akun dapat dibuka di perangkat lain."""
    _require_admin(user)
    target = _staff(db, user, user_id)
    end_session(target)
    audit(db, "akhiri_sesi", user, detail=target.email, ip=client_ip(request))
    db.commit()
    flash(request, f"Sesi {target.name} diakhiri. Akun dapat dibuka di perangkat lain.")
    return redirect("/pengaturan?tab=pengguna")
