from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import facility, privacy
from ..config import get_settings
from ..db import get_db
from ..deps import WITA, client_ip, current_user, end_session, flash, form_fields, redirect, render, require_user, session_active_elsewhere, start_session
from ..models import Hospital, User
from ..security import hash_password, login_limiter, password_problem, verify_csrf, verify_password
from ..services import audit

router = APIRouter()


def _safe_next(value: str | None) -> str:
    if value and value.startswith("/") and not value.startswith("//") and "\\" not in value:
        return value
    return "/dasbor"


LOGIN_PATH = "/welcome"  # pintu masuk rumah sakit (admin RS, dokter, petugas)
ADMIN_LOGIN_PATH = get_settings().admin_login_path  # pintu masuk khusus Super Admin; atur lewat ADMIN_LOGIN_PATH


@router.get("/")
def home(user=Depends(current_user)):
    return redirect("/dasbor" if user else LOGIN_PATH)


@router.get("/masuk")
def legacy_login(next: str = ""):
    return redirect(LOGIN_PATH + (f"?next={quote(next)}" if next else ""))


def _login_page(request: Request, admin: bool, status_code: int = 200, **context):
    return render(request, "login.html", admin_login=admin, action=ADMIN_LOGIN_PATH if admin else LOGIN_PATH,
                  status_code=status_code, **context)


ENDED_INFO = "Sesi Anda berakhir karena akun ini dibuka di perangkat lain atau diakhiri oleh admin."


@router.get(LOGIN_PATH)
def login_page(request: Request, next: str = "", sesi: str = "", user=Depends(current_user)):
    if user:
        return redirect(_safe_next(next))
    ended = request.session.pop("ended", None) or sesi == "berakhir"
    return _login_page(request, False, next=next, info=ENDED_INFO if ended else None)


@router.get(ADMIN_LOGIN_PATH, include_in_schema=False)
def admin_login_page(request: Request, next: str = "", sesi: str = "", user=Depends(current_user)):
    if user and user.role == "superadmin":
        return redirect(_safe_next(next))
    ended = request.session.pop("ended", None) or sesi == "berakhir"
    return _login_page(request, True, next=next, info=ENDED_INFO if ended else None)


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
    if session_active_elsewhere(user, request):
        seen = user.session_seen_at if user.session_seen_at.tzinfo else user.session_seen_at.replace(tzinfo=timezone.utc)
        audit(db, "login_ditolak_sesi_aktif", user, detail=f"aktif di {user.session_device}", ip=client_ip(request))
        db.commit()
        return _login_page(request, admin, next=next, email=email, status_code=409,
                           error=(f"Akun ini sedang digunakan di perangkat lain ({user.session_device}, aktif terakhir "
                                  f"{seen.astimezone(WITA):%H:%M} WITA). Keluar (logout) dulu dari perangkat tersebut. Jika perangkat itu "
                                  f"tidak bisa diakses, sesi berakhir otomatis {get_settings().session_lock_minutes} menit setelah tidak ada "
                                  "aktivitas, atau minta admin RS / Super Admin mengakhiri sesi."))
    login_limiter.reset(key)
    start_session(request, user)
    user.last_login_at = datetime.now(timezone.utc)
    audit(db, "login", user, ip=client_ip(request))
    db.commit()
    return redirect(_safe_next(next))


@router.get("/keluar")
def logout(request: Request, db: Session = Depends(get_db), user=Depends(current_user)):
    was_admin = bool(user and user.role == "superadmin")
    if user is not None:
        end_session(getattr(user, "real", user))  # akun langsung bebas dipakai di perangkat lain
        audit(db, "logout", getattr(user, "real", user), ip=client_ip(request))
        db.commit()
    request.session.clear()
    return redirect(ADMIN_LOGIN_PATH if was_admin else LOGIN_PATH)


@router.get("/kebijakan-privasi")
def privacy_policy(request: Request, user=Depends(current_user)):
    return render(request, "privacy.html", user=user, version=privacy.PRIVACY_VERSION, updated=privacy.PRIVACY_DATE,
                  contact=get_settings().privacy_contact, back="/dasbor" if user else LOGIN_PATH)


@router.get("/api/sesi")
def session_heartbeat(user=Depends(require_user)):
    """Dipanggil berkala oleh halaman yang terbuka: menjaga sesi tetap aktif dan mendeteksi bila sesi diambil alih."""
    return {"ok": True}


@router.get("/daftar")
def register_page(request: Request, user=Depends(current_user)):
    if user:
        return redirect("/dasbor")
    return render(request, "register.html", options=facility.form_options(), form={}, errors={})


def _hospital_code(db: Session, name: str) -> str:
    words = [w for w in re.sub(r"[^A-Za-z ]", " ", name).upper().split() if w not in {"RS", "RSUD", "RSU", "DAN", "DI"}]
    base = "".join(w[0] for w in words[:4]) or "RS"
    for index in range(1, 1000):
        code = f"RS-{base}{index:02d}"
        if db.scalar(select(Hospital.id).where(Hospital.code == code)) is None:
            return code
    raise RuntimeError("Gagal membuat kode RS")


DUPLICATE_CODE = "Kode ini sudah terdaftar di ECO-RADIOLOGY. Hubungi admin fasilitas Anda atau admin platform."


@router.post("/daftar", dependencies=[Depends(verify_csrf)])
def register(request: Request, data: dict = Depends(form_fields), db: Session = Depends(get_db)):
    clean, errors = facility.validate_facility(data)
    email = data.get("admin_email", "").strip().lower()
    password = data.get("password", "")
    if not facility.EMAIL_RE.fullmatch(email) or len(email) > 200:
        errors["admin_email"] = "Email untuk masuk tidak valid."
    elif db.scalar(select(User.id).where(func.lower(User.email) == email)):
        errors["admin_email"] = "Email ini sudah terdaftar."
    problem = password_problem(password)
    if problem:
        errors["password"] = problem
    elif password != data.get("password2", ""):
        errors["password2"] = "Konfirmasi kata sandi tidak sama."
    if data.get("agree") != "1":
        errors["agree"] = "Centang pernyataan ini untuk melanjutkan."
    if clean["registry_code"] and "registry_code" not in errors \
            and db.scalar(select(Hospital.id).where(Hospital.registry_code == clean["registry_code"])):
        errors["registry_code"] = DUPLICATE_CODE
    if errors:
        form = {key: value for key, value in data.items() if key not in {"password", "password2", "csrf_token"}}
        return render(request, "register.html", options=facility.form_options(), form=form, errors=errors, status_code=400)
    settings = get_settings()
    hospital = Hospital(code=_hospital_code(db, clean["name"]), status="active" if settings.rs_auto_approve else "pending",
                        profile_updated_at=datetime.now(timezone.utc), **clean)
    db.add(hospital)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        form = {key: value for key, value in data.items() if key not in {"password", "password2", "csrf_token"}}
        return render(request, "register.html", options=facility.form_options(), form=form,
                      errors={"registry_code": DUPLICATE_CODE}, status_code=400)
    admin = User(hospital_id=hospital.id, name=clean["pic_name"], email=email, password_hash=hash_password(password), role="admin")
    db.add(admin)
    db.flush()
    audit(db, "daftar_rs", admin, detail=f"{hospital.name} ({hospital.code}; kode Kemenkes {hospital.registry_code or '—'})", ip=client_ip(request))
    db.commit()
    if hospital.status == "active":
        start_session(request, admin)
        db.commit()
        flash(request, f"Selamat datang! {hospital.name} terdaftar dengan kode {hospital.code}.")
        return redirect("/dasbor")
    flash(request, "Pendaftaran terkirim. Data akan diperiksa admin ECO-RADIOLOGY; akun aktif setelah disetujui.", "info")
    return redirect(LOGIN_PATH)
