from __future__ import annotations

import hashlib
import hmac
import re
import uuid
from datetime import datetime, timezone
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import documents, facility, mailer, privacy, twofa
from ..config import get_settings
from ..db import get_db
from ..deps import WITA, client_ip, current_user, end_session, flash, form_fields, redirect, render, require_user, session_active_elsewhere, start_session
from ..models import Hospital, User
from ..security import (account_login_limiter, admin_login_limiter, hash_password, login_ip_limiter, login_limiter, password_problem,
                        twofa_limiter, verify_csrf, verify_password)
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


# Perangkat tepercaya (pola OWASP untuk penguncian akun): browser yang pernah berhasil masuk ke suatu akun menyimpan
# tanda HMAC untuk email itu, sehingga penguncian per akun/per IP tidak menghalangi pemilik akun yang sah. Pembatas
# per IP+email tetap berlaku untuk semua perangkat.
DEVICE_COOKIE = "eco_perangkat"
DEVICE_DAYS = 90
DEVICE_MAX_ACCOUNTS = 5   # satu komputer bisa dipakai bergantian oleh beberapa staf


def _device_token(email: str) -> str:
    return hmac.new(get_settings().secret_key.encode(), f"perangkat|{email.lower()}".encode(), hashlib.sha256).hexdigest()[:32]


def _device_tokens(request: Request) -> list[str]:
    raw = request.cookies.get(DEVICE_COOKIE, "")
    return [t for t in raw.split(".") if re.fullmatch(r"[0-9a-f]{32}", t)][:DEVICE_MAX_ACCOUNTS]


def _trusted_device(request: Request, email: str) -> bool:
    expected = _device_token(email)
    return any(hmac.compare_digest(t, expected) for t in _device_tokens(request))


def _remember_device(request: Request, response, email: str) -> None:
    token = _device_token(email)
    tokens = [token] + [t for t in _device_tokens(request) if t != token]
    response.set_cookie(DEVICE_COOKIE, ".".join(tokens[:DEVICE_MAX_ACCOUNTS]), max_age=DEVICE_DAYS * 86400,
                        httponly=True, samesite="lax", secure=get_settings().session_https_only)


LOCK_MINUTES = account_login_limiter.window // 60


def _warn_account_locked(db: Session, user: User | None, email: str, ip: str) -> None:
    """Dipanggil sekali saat percobaan gagal ke-N membuat akun terkunci: catat audit dan beri tahu pemilik akun."""
    audit(db, "login_akun_dikunci", user, detail=f"email {email[:120]}", ip=ip)
    db.commit()
    if user is None or not user.is_active or (user.hospital is not None and user.hospital.is_test):
        return
    base = get_settings().public_base_url
    now = datetime.now(timezone.utc).astimezone(WITA)
    mailer.send(user.email, "Peringatan keamanan akun ECO-RADIOLOGY",
                f"Halo {user.name},\n\n"
                f"Ada {account_login_limiter.limit} percobaan masuk dengan kata sandi salah ke akun {user.email} dalam "
                f"{LOCK_MINUTES} menit terakhir (terakhir {now:%d-%m-%Y %H:%M} WITA dari alamat {ip}).\n\n"
                f"Untuk melindungi akun, login dari perangkat baru ditahan selama {LOCK_MINUTES} menit. Perangkat yang "
                "pernah Anda pakai untuk masuk tetap bisa digunakan.\n\n"
                "Bila percobaan ini bukan dari Anda, segera ganti kata sandi dan aktifkan verifikasi dua langkah di "
                f"Pengaturan, atau atur ulang kata sandi lewat {base}/lupa-sandi.\n\n"
                "Email ini dikirim otomatis oleh ECO-RADIOLOGY.")


def _do_login(request: Request, db: Session, email: str, password: str, next: str, admin: bool):
    email = email.strip().lower()
    ip = client_ip(request)
    key = f"{ip}|{email}"
    if login_limiter.blocked(key) or (admin and admin_login_limiter.blocked(email)):
        return _login_page(request, admin, next=next, email=email, status_code=429,
                           error=f"Terlalu banyak percobaan. Coba lagi dalam {15 if admin else 10} menit.")
    trusted = _trusted_device(request, email)
    if not trusted:
        # Pesan sama untuk email terdaftar maupun tidak, agar penguncian tidak bisa dipakai menebak akun
        if account_login_limiter.blocked(email):
            return _login_page(request, admin, next=next, email=email, status_code=429,
                               error=(f"Akun ini dikunci sementara karena terlalu banyak percobaan masuk yang gagal. Coba lagi "
                                      f"dalam {LOCK_MINUTES} menit, masuk dari perangkat yang pernah Anda pakai, atau atur "
                                      "ulang kata sandi lewat Lupa kata sandi."))
        if login_ip_limiter.blocked(ip):
            return _login_page(request, admin, next=next, email=email, status_code=429,
                               error=(f"Terlalu banyak percobaan masuk yang gagal dari jaringan ini. Coba lagi dalam "
                                      f"{login_ip_limiter.window // 60} menit atau masuk dari perangkat yang pernah Anda pakai."))
    user = db.scalar(select(User).where(func.lower(User.email) == email))
    # Super Admin hanya lewat pintu admin, akun RS hanya lewat /welcome; pesan dibuat sama agar pintu admin tidak terungkap
    if not user or not verify_password(password, user.password_hash) or (user.role == "superadmin") != admin:
        login_limiter.hit(key)
        if not trusted:
            login_ip_limiter.hit(ip)
            account_login_limiter.hit(email)
            if account_login_limiter.blocked(email):   # sebelum percobaan ini belum terkunci, jadi ini percobaan ke-N
                _warn_account_locked(db, user, email, ip)
        if admin:
            # dihitung scripts/pantau.py (pemeriksaan login_admin) untuk peringatan percobaan masuk Super Admin
            admin_login_limiter.hit(email)
            audit(db, "login_admin_gagal", user if user and user.role == "superadmin" else None,
                  detail=f"email {email[:120]}", ip=client_ip(request))
            db.commit()
        return _login_page(request, admin, next=next, email=email, status_code=401, error="Email atau kata sandi salah.")
    if not user.is_active:
        return _login_page(request, admin, next=next, email=email, status_code=403, error="Akun Anda dinonaktifkan oleh admin RS.")
    if user.hospital and user.hospital.status == "pending":
        return _login_page(request, admin, next=next, email=email, status_code=403,
                           error="Rumah sakit Anda masih menunggu verifikasi admin ECO-RADIOLOGY.")
    if user.hospital and user.hospital.status == "suspended":
        return _login_page(request, admin, next=next, email=email, status_code=403, error="Akun rumah sakit dinonaktifkan.")
    if session_active_elsewhere(user, request):
        return _session_conflict(request, db, user, admin, next)
    login_limiter.reset(key)
    if admin:
        admin_login_limiter.reset(email)
    if user.totp_enabled:
        # Sandi benar; sesi baru dibuat setelah kode dua langkah diperiksa
        request.session.pop("uid", None)
        request.session.pop("sid", None)
        request.session["2fa"] = {"uid": str(user.id), "next": _safe_next(next), "admin": admin,
                                  "ts": int(datetime.now(timezone.utc).timestamp())}
        return redirect(TWOFA_PATH)
    return _finish_login(request, db, user, next)


def _session_conflict(request: Request, db: Session, user: User, admin: bool, next: str):
    seen = user.session_seen_at if user.session_seen_at.tzinfo else user.session_seen_at.replace(tzinfo=timezone.utc)
    audit(db, "login_ditolak_sesi_aktif", user, detail=f"aktif di {user.session_device}", ip=client_ip(request))
    db.commit()
    return _login_page(request, admin, next=next, email=user.email, status_code=409,
                       error=(f"Akun ini sedang digunakan di perangkat lain ({user.session_device}, aktif terakhir "
                              f"{seen.astimezone(WITA):%H:%M} WITA). Keluar (logout) dulu dari perangkat tersebut. Jika perangkat itu "
                              f"tidak bisa diakses, sesi berakhir otomatis {get_settings().session_lock_minutes} menit setelah tidak ada "
                              "aktivitas, atau minta admin RS / Super Admin mengakhiri sesi."))


def _finish_login(request: Request, db: Session, user: User, next: str, detail: str = ""):
    start_session(request, user)
    user.last_login_at = datetime.now(timezone.utc)
    audit(db, "login", user, detail=detail, ip=client_ip(request))
    db.commit()
    account_login_limiter.reset(user.email.lower())
    response = redirect(_safe_next(next))
    _remember_device(request, response, user.email)
    return response


TWOFA_PATH = "/masuk/verifikasi"
TWOFA_TTL = 300


def _pending_2fa(request: Request, db: Session) -> tuple[dict, User] | None:
    pending = request.session.get("2fa")
    if not isinstance(pending, dict):
        return None
    if datetime.now(timezone.utc).timestamp() - pending.get("ts", 0) > TWOFA_TTL:
        request.session.pop("2fa", None)
        return None
    try:
        user = db.get(User, uuid.UUID(pending["uid"]))
    except (KeyError, ValueError):
        user = None
    if user is None or not user.totp_enabled or not user.is_active:
        request.session.pop("2fa", None)
        return None
    return pending, user


def _twofa_page(request: Request, status_code: int = 200, **context):
    return render(request, "login_2fa.html", action=TWOFA_PATH, status_code=status_code, **context)


@router.get(TWOFA_PATH)
def twofa_page(request: Request, db: Session = Depends(get_db)):
    found = _pending_2fa(request, db)
    if found is None:
        return redirect(LOGIN_PATH)
    return _twofa_page(request)


@router.post(TWOFA_PATH, dependencies=[Depends(verify_csrf)])
def twofa_submit(request: Request, code: str = Form(""), db: Session = Depends(get_db)):
    found = _pending_2fa(request, db)
    if found is None:
        flash(request, "Waktu verifikasi habis. Silakan masuk lagi.", "info")
        return redirect(LOGIN_PATH)
    pending, user = found
    key = str(user.id)
    if twofa_limiter.blocked(key):
        return _twofa_page(request, status_code=429, error="Terlalu banyak percobaan kode. Coba lagi dalam 10 menit.")
    method = twofa.check(db, user, code)
    if method is None:
        twofa_limiter.hit(key)
        audit(db, "login_kode_salah", user, ip=client_ip(request))
        db.commit()
        return _twofa_page(request, status_code=401, error="Kode tidak cocok atau sudah dipakai.")
    twofa_limiter.reset(key)
    db.commit()  # simpan langkah waktu / kode pemulihan terpakai agar tidak bisa diulang
    if session_active_elsewhere(user, request):
        request.session.pop("2fa", None)
        return _session_conflict(request, db, user, bool(pending.get("admin")), pending.get("next", ""))
    if method == "kode pemulihan":
        remaining = twofa.remaining_recovery_codes(db, user)
        response = _finish_login(request, db, user, pending.get("next", ""), detail="dengan kode pemulihan")
        flash(request, f"Anda masuk memakai kode pemulihan. Sisa kode: {remaining}. Buat kode baru di Pengaturan bila perlu.", "info")
        return response
    return _finish_login(request, db, user, pending.get("next", ""), detail="dua langkah")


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
    return render(request, "register.html", doc_accept=documents.ACCEPT, options=facility.form_options(), form={}, errors={})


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
async def register(request: Request, data: dict = Depends(form_fields), db: Session = Depends(get_db)):
    clean, errors = facility.validate_facility(data)
    required_docs = documents.required_kinds(clean.get("accreditation_status"))
    uploads, file_errors = await documents.collect(await request.form(), required_docs)
    errors.update(file_errors)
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
        return render(request, "register.html", doc_accept=documents.ACCEPT, options=facility.form_options(), form=form, errors=errors, status_code=400)
    settings = get_settings()
    hospital = Hospital(code=_hospital_code(db, clean["name"]), status="active" if settings.rs_auto_approve else "pending",
                        profile_updated_at=datetime.now(timezone.utc), **clean)
    db.add(hospital)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        form = {key: value for key, value in data.items() if key not in {"password", "password2", "csrf_token"}}
        return render(request, "register.html", doc_accept=documents.ACCEPT, options=facility.form_options(), form=form,
                      errors={"registry_code": DUPLICATE_CODE}, status_code=400)
    admin = User(hospital_id=hospital.id, name=clean["pic_name"], email=email, password_hash=hash_password(password), role="admin")
    db.add(admin)
    db.flush()
    for kind, upload in uploads.items():
        documents.store(db, hospital, kind, upload, admin.id)
    audit(db, "daftar_rs", admin, detail=f"{hospital.name} ({hospital.code}; kode Kemenkes {hospital.registry_code or '—'})", ip=client_ip(request))
    db.commit()
    if hospital.status == "active":
        start_session(request, admin)
        db.commit()
        flash(request, f"Selamat datang! {hospital.name} terdaftar dengan kode {hospital.code}.")
        return redirect("/dasbor")
    flash(request, "Pendaftaran terkirim. Data akan diperiksa admin ECO-RADIOLOGY; akun aktif setelah disetujui.", "info")
    return redirect(LOGIN_PATH)
