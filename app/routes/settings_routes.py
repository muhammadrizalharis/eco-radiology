from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import codes, documents, facility, totp, twofa
from ..db import get_db
from ..deps import WITA, client_ip, end_session, flash, form_fields, redirect, render, require_user, session_active_elsewhere
from ..labels import ROLES
from ..models import Hospital, HospitalDocument, User
from ..security import account_login_limiter, hash_password, password_problem, twofa_limiter, verify_csrf, verify_password
from ..services import audit

router = APIRouter()
STAFF_ROLES = ("admin", "dokter", "petugas")


def _require_admin(user: User) -> None:
    if not user.can("admin") or user.hospital_id is None:
        raise HTTPException(403, "Hanya admin RS yang dapat mengubah pengaturan ini.")


def _settings(request: Request, db: Session, user: User, tab: str, *, form: dict | None = None, errors: dict | None = None,
              status_code: int = 200, recovery_codes: list[str] | None = None):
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
    if tab == "akun":
        real = getattr(user, "real", user)
        context = {"recovery_codes": recovery_codes, "twofa_remaining": twofa.remaining_recovery_codes(db, real) if real.totp_enabled else 0}
        if real.totp_secret and not real.totp_enabled:
            stored = real.totp_secret
            secret = twofa.secret_of(real)
            if real.totp_secret != stored:
                db.commit()   # rahasia lama baru saja dienkripsi
            uri = totp.provisioning_uri(secret, real.email)
            context.update(twofa_qr=codes.qr_svg(uri, box_size=5), twofa_secret=secret)
    if tab == "rs":
        hospital = user.hospital
        context = {"docs": documents.for_hospital(db, hospital.id), "doc_kinds": documents.KINDS, "doc_accept": documents.ACCEPT,
                   "doc_required": documents.required_kinds(hospital.accreditation_status),
                   "options": facility.form_options(), "form": form if form is not None else facility.form_values(hospital),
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


def _real(user):
    return getattr(user, "real", user)


def _twofa_guard(request: Request, db: Session, user: User, password: str, code: str) -> str | None:
    """Periksa sandi + kode dua langkah (dengan batas percobaan). Mengembalikan pesan galat atau None."""
    key = str(user.id)
    if twofa_limiter.blocked(key):
        return "Terlalu banyak percobaan kode. Coba lagi dalam 10 menit."
    if not verify_password(password, user.password_hash) or twofa.check(db, user, code) is None:
        twofa_limiter.hit(key)
        return "Kata sandi atau kode tidak cocok."
    twofa_limiter.reset(key)
    return None


@router.post("/pengaturan/2fa/mulai", dependencies=[Depends(verify_csrf)])
def twofa_start(request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)):
    user = _real(user)
    if user.totp_enabled:
        flash(request, "Verifikasi dua langkah sudah aktif.", "info")
        return redirect("/pengaturan")
    twofa.begin(user)
    db.commit()
    return redirect("/pengaturan#dua-langkah")


@router.post("/pengaturan/2fa/batal", dependencies=[Depends(verify_csrf)])
def twofa_cancel(request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)):
    user = _real(user)
    if not user.totp_enabled:
        twofa.disable(db, user)
        db.commit()
    return redirect("/pengaturan")


@router.post("/pengaturan/2fa/aktifkan", dependencies=[Depends(verify_csrf)])
def twofa_enable(request: Request, code: str = Form(""), db: Session = Depends(get_db), user: User = Depends(require_user)):
    real = _real(user)
    key = str(real.id)
    if twofa_limiter.blocked(key):
        flash(request, "Terlalu banyak percobaan kode. Coba lagi dalam 10 menit.", "danger")
        return redirect("/pengaturan#dua-langkah")
    codes = twofa.confirm(db, real, code)
    if codes is None:
        twofa_limiter.hit(key)
        flash(request, "Kode tidak cocok. Pastikan jam HP tepat lalu masukkan kode terbaru.", "danger")
        return redirect("/pengaturan#dua-langkah")
    audit(db, "2fa_aktif", real, ip=client_ip(request))
    db.commit()
    twofa_limiter.reset(key)  # setelah commit: pembatas memakai koneksi sendiri (SQLite mengunci saat ada tulisan tertunda)
    return _settings(request, db, user, "akun", recovery_codes=codes)


@router.post("/pengaturan/2fa/kode-baru", dependencies=[Depends(verify_csrf)])
def twofa_new_codes(request: Request, password: str = Form(""), code: str = Form(""), db: Session = Depends(get_db),
                    user: User = Depends(require_user)):
    real = _real(user)
    if not real.totp_enabled:
        return redirect("/pengaturan")
    error = _twofa_guard(request, db, real, password, code)
    if error:
        db.commit()
        flash(request, error, "danger")
        return redirect("/pengaturan#dua-langkah")
    codes = twofa._replace_recovery_codes(db, real)
    audit(db, "2fa_kode_pemulihan_baru", real, ip=client_ip(request))
    db.commit()
    return _settings(request, db, user, "akun", recovery_codes=codes)


@router.post("/pengaturan/2fa/nonaktifkan", dependencies=[Depends(verify_csrf)])
def twofa_disable(request: Request, password: str = Form(""), code: str = Form(""), db: Session = Depends(get_db),
                  user: User = Depends(require_user)):
    real = _real(user)
    if not real.totp_enabled:
        return redirect("/pengaturan")
    error = _twofa_guard(request, db, real, password, code)
    if error:
        db.commit()
        flash(request, error, "danger")
        return redirect("/pengaturan#dua-langkah")
    twofa.disable(db, real)
    audit(db, "2fa_nonaktif", real, ip=client_ip(request))
    db.commit()
    flash(request, "Verifikasi dua langkah dinonaktifkan.")
    return redirect("/pengaturan")


@router.post("/pengaturan/rs/dokumen", dependencies=[Depends(verify_csrf)])
async def upload_hospital_document(request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)):
    _require_admin(user)
    form = await request.form()
    kind = form.get("kind")
    upload = form.get("file")
    if kind not in documents.KINDS or not documents.present(upload):
        flash(request, "Pilih jenis dokumen dan berkasnya.", "danger")
        return redirect("/pengaturan?tab=rs#dokumen")
    parsed, error = await documents.read_upload(upload)
    if error:
        flash(request, error, "danger")
        return redirect("/pengaturan?tab=rs#dokumen")
    hospital = user.hospital
    documents.store(db, hospital, kind, parsed, _real(user).id)
    audit(db, "unggah_dokumen_rs", _real(user), hospital_id=hospital.id, detail=f"{documents.KINDS[kind]}: {parsed['filename']}",
          ip=client_ip(request))
    db.commit()
    flash(request, f"{documents.KINDS[kind]} diunggah. Admin ECO-RADIOLOGY dapat melihatnya saat verifikasi.")
    return redirect("/pengaturan?tab=rs#dokumen")


@router.get("/pengaturan/rs/dokumen/{doc_id}")
def hospital_document(doc_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require_user)):
    _require_admin(user)
    doc = db.get(HospitalDocument, doc_id)
    if doc is None or doc.hospital_id != user.hospital_id:
        raise HTTPException(404, "Dokumen tidak ditemukan.")
    return documents.download_response(doc)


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
    account_login_limiter.reset(target.email.lower())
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
