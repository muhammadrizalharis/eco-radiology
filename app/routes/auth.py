from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import client_ip, current_user, flash, redirect, render
from ..labels import HOSPITAL_KINDS
from ..models import Hospital, User
from ..security import hash_password, login_limiter, password_problem, verify_csrf, verify_password
from ..services import audit

router = APIRouter()


def _safe_next(value: str | None) -> str:
    if value and value.startswith("/") and not value.startswith("//") and "\\" not in value:
        return value
    return "/dasbor"


LOGIN_PATH = "/welcome"  # pintu masuk rumah sakit (admin RS, dokter, petugas)
ADMIN_LOGIN_PATH = get_settings().admin_login_path  # pintu masuk khusus Super Admin (default /REDACTED)


@router.get("/")
def home(user=Depends(current_user)):
    return redirect("/dasbor" if user else LOGIN_PATH)


@router.get("/masuk")
def legacy_login(next: str = ""):
    return redirect(LOGIN_PATH + (f"?next={quote(next)}" if next else ""))


def _login_page(request: Request, admin: bool, status_code: int = 200, **context):
    return render(request, "login.html", admin_login=admin, action=ADMIN_LOGIN_PATH if admin else LOGIN_PATH,
                  status_code=status_code, **context)


@router.get(LOGIN_PATH)
def login_page(request: Request, next: str = "", user=Depends(current_user)):
    if user:
        return redirect(_safe_next(next))
    return _login_page(request, False, next=next)


@router.get(ADMIN_LOGIN_PATH, include_in_schema=False)
def admin_login_page(request: Request, next: str = "", user=Depends(current_user)):
    if user and user.role == "superadmin":
        return redirect(_safe_next(next))
    return _login_page(request, True, next=next)


@router.post(LOGIN_PATH, dependencies=[Depends(verify_csrf)])
def login(request: Request, email: str = Form(...), password: str = Form(...), next: str = Form(""), db: Session = Depends(get_db)):
    return _do_login(request, db, email, password, next, admin=False)


@router.post(ADMIN_LOGIN_PATH, dependencies=[Depends(verify_csrf)], include_in_schema=False)
def admin_login(request: Request, email: str = Form(...), password: str = Form(...), next: str = Form(""), db: Session = Depends(get_db)):
    return _do_login(request, db, email, password, next, admin=True)


def _do_login(request: Request, db: Session, email: str, password: str, next: str, admin: bool):
    email = email.strip().lower()
    key = f"{client_ip(request)}|{email}"
    if login_limiter.blocked(key):
        return _login_page(request, admin, next=next, email=email, status_code=429, error="Terlalu banyak percobaan. Coba lagi dalam 10 menit.")
    user = db.scalar(select(User).where(func.lower(User.email) == email))
    # Super Admin hanya lewat pintu admin, akun RS hanya lewat /welcome; pesan dibuat sama agar pintu admin tidak terungkap
    if not user or not verify_password(password, user.password_hash) or (user.role == "superadmin") != admin:
        login_limiter.hit(key)
        return _login_page(request, admin, next=next, email=email, status_code=401, error="Email atau kata sandi salah.")
    if not user.is_active:
        return _login_page(request, admin, next=next, email=email, status_code=403, error="Akun Anda dinonaktifkan oleh admin RS.")
    if user.hospital and user.hospital.status == "pending":
        return _login_page(request, admin, next=next, email=email, status_code=403,
                           error="Rumah sakit Anda masih menunggu verifikasi admin ECO-RADIOLOGY.")
    if user.hospital and user.hospital.status == "suspended":
        return _login_page(request, admin, next=next, email=email, status_code=403, error="Akun rumah sakit dinonaktifkan.")
    login_limiter.reset(key)
    request.session.clear()
    request.session["uid"] = str(user.id)
    user.last_login_at = datetime.now(timezone.utc)
    audit(db, "login", user, ip=client_ip(request))
    db.commit()
    return redirect(_safe_next(next))


@router.get("/keluar")
def logout(request: Request, user=Depends(current_user)):
    was_admin = bool(user and user.role == "superadmin")
    request.session.clear()
    return redirect(ADMIN_LOGIN_PATH if was_admin else LOGIN_PATH)


@router.get("/daftar")
def register_page(request: Request, user=Depends(current_user)):
    if user:
        return redirect("/dasbor")
    return render(request, "register.html", kinds=HOSPITAL_KINDS, form={})


def _hospital_code(db: Session, name: str) -> str:
    words = [w for w in re.sub(r"[^A-Za-z ]", " ", name).upper().split() if w not in {"RS", "RSUD", "RSU", "DAN", "DI"}]
    base = "".join(w[0] for w in words[:4]) or "RS"
    for index in range(1, 1000):
        code = f"RS-{base}{index:02d}"
        if db.scalar(select(Hospital.id).where(Hospital.code == code)) is None:
            return code
    raise RuntimeError("Gagal membuat kode RS")


@router.post("/daftar", dependencies=[Depends(verify_csrf)])
def register(request: Request, db: Session = Depends(get_db),
             hospital_name: str = Form(...), kind: str = Form("Rumah Sakit"), address: str = Form(""),
             city: str = Form(""), phone: str = Form(""), hospital_email: str = Form(""),
             admin_name: str = Form(...), email: str = Form(...), password: str = Form(...), password2: str = Form(...)):
    form = {"hospital_name": hospital_name, "kind": kind, "address": address, "city": city, "phone": phone,
            "hospital_email": hospital_email, "admin_name": admin_name, "email": email}
    email = email.strip().lower()
    error = None
    if len(hospital_name.strip()) < 4:
        error = "Nama rumah sakit terlalu pendek."
    elif kind not in HOSPITAL_KINDS:
        error = "Jenis fasilitas tidak valid."
    elif not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        error = "Email admin tidak valid."
    elif password != password2:
        error = "Konfirmasi kata sandi tidak sama."
    else:
        error = password_problem(password)
    if not error and db.scalar(select(User.id).where(func.lower(User.email) == email)):
        error = "Email sudah terdaftar."
    if error:
        return render(request, "register.html", kinds=HOSPITAL_KINDS, form=form, error=error, status_code=400)
    settings = get_settings()
    hospital = Hospital(name=hospital_name.strip(), code=_hospital_code(db, hospital_name), kind=kind,
                        address=address.strip(), city=city.strip(), phone=phone.strip(),
                        email=hospital_email.strip().lower(), status="active" if settings.rs_auto_approve else "pending")
    db.add(hospital)
    db.flush()
    admin = User(hospital_id=hospital.id, name=admin_name.strip(), email=email, password_hash=hash_password(password), role="admin")
    db.add(admin)
    db.flush()
    audit(db, "daftar_rs", admin, detail=f"{hospital.name} ({hospital.code})", ip=client_ip(request))
    db.commit()
    if hospital.status == "active":
        request.session.clear()
        request.session["uid"] = str(admin.id)
        flash(request, f"Selamat datang! {hospital.name} terdaftar dengan kode {hospital.code}.")
        return redirect("/dasbor")
    flash(request, "Pendaftaran terkirim. Akun aktif setelah diverifikasi admin ECO-RADIOLOGY.", "info")
    return redirect(LOGIN_PATH)
