"""Lupa kata sandi lewat email. Hanya aktif bila SMTP sudah dikonfigurasi (lihat SMTP_* di docs/PEMASANGAN.md)."""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .. import mailer
from ..config import get_settings
from ..db import get_db
from ..deps import client_ip, end_session, flash, redirect, render
from ..models import PasswordReset, User
from ..security import account_login_limiter, hash_password, password_problem, reset_ip_limiter, reset_limiter, verify_csrf
from ..services import audit

router = APIRouter()
TOKEN_TTL = timedelta(minutes=30)
NEUTRAL = ("Jika email tersebut terdaftar dan aktif, tautan untuk mengatur ulang kata sandi telah dikirim. "
           "Periksa kotak masuk (dan folder spam). Tautan berlaku 30 menit dan hanya dapat dipakai sekali.")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _page(request: Request, template: str, status_code: int = 200, **context):
    return render(request, template, status_code=status_code, ready=mailer.configured(), **context)


@router.get("/lupa-sandi")
def forgot_page(request: Request):
    return _page(request, "forgot_password.html")


@router.post("/lupa-sandi", dependencies=[Depends(verify_csrf)])
def forgot_submit(request: Request, email: str = Form(""), db: Session = Depends(get_db)):
    if not mailer.configured():
        return _page(request, "forgot_password.html", status_code=404)
    email = email.strip().lower()[:200]
    ip_key = client_ip(request)
    if reset_ip_limiter.blocked(ip_key) or reset_limiter.blocked(email):
        return _page(request, "forgot_password.html", status_code=429, error="Terlalu banyak permintaan. Coba lagi dalam satu jam.")
    reset_ip_limiter.hit(ip_key)
    reset_limiter.hit(email)
    user = db.scalar(select(User).where(func.lower(User.email) == email)) if "@" in email else None
    # Akun RS uji/demo tidak menerima tautan reset: alamat demo (mis. @rsud-demo.id) bisa saja domain milik orang lain.
    # Sandinya diatur ulang oleh admin RS atau Super Admin.
    if user is not None and user.is_active and (user.hospital is None or (user.hospital.status == "active" and not user.hospital.is_test)):
        now = datetime.now(timezone.utc)
        # hanya tautan terbaru yang berlaku
        db.execute(update(PasswordReset).where(PasswordReset.user_id == user.id, PasswordReset.used_at.is_(None)).values(used_at=now))
        token = secrets.token_urlsafe(32)
        db.add(PasswordReset(user_id=user.id, token_hash=_hash(token), expires_at=now + TOKEN_TTL, ip=client_ip(request)[:64]))
        audit(db, "minta_reset_sandi", user, ip=client_ip(request))
        db.commit()
        link = f"{get_settings().public_base_url}/reset-sandi/{token}"
        mailer.send(user.email, "Atur ulang kata sandi ECO-RADIOLOGY",
                    f"Halo {user.name},\n\nAda permintaan untuk mengatur ulang kata sandi akun ECO-RADIOLOGY Anda.\n"
                    f"Buka tautan berikut dalam 30 menit (hanya dapat dipakai sekali):\n\n{link}\n\n"
                    "Jika Anda tidak meminta ini, abaikan email ini; kata sandi Anda tidak berubah.\n")
    return _page(request, "forgot_password.html", sent=True, info=NEUTRAL)


def _valid_reset(db: Session, token: str) -> PasswordReset | None:
    if not token or len(token) > 100:
        return None
    reset = db.scalar(select(PasswordReset).where(PasswordReset.token_hash == _hash(token)))
    if reset is None or reset.used_at is not None or _aware(reset.expires_at) < datetime.now(timezone.utc):
        return None
    if not reset.user.is_active:
        return None
    return reset


INVALID = "Tautan atur ulang tidak berlaku: sudah dipakai, sudah kedaluwarsa, atau diganti tautan yang lebih baru. Minta tautan baru."


@router.get("/reset-sandi/{token}")
def reset_page(token: str, request: Request, db: Session = Depends(get_db)):
    if _valid_reset(db, token) is None:
        return _page(request, "reset_password.html", status_code=400, invalid=INVALID)
    return _page(request, "reset_password.html", token=token)


@router.post("/reset-sandi/{token}", dependencies=[Depends(verify_csrf)])
def reset_submit(token: str, request: Request, password: str = Form(""), password2: str = Form(""), db: Session = Depends(get_db)):
    reset = _valid_reset(db, token)
    if reset is None:
        return _page(request, "reset_password.html", status_code=400, invalid=INVALID)
    problem = password_problem(password) or ("Konfirmasi kata sandi tidak sama." if password != password2 else None)
    if problem:
        return _page(request, "reset_password.html", status_code=400, token=token, error=problem)
    user = reset.user
    reset.used_at = datetime.now(timezone.utc)
    user.password_hash = hash_password(password)
    end_session(user)  # semua sesi lama berakhir
    audit(db, "reset_sandi", user, detail="lewat email", ip=client_ip(request))
    db.commit()
    account_login_limiter.reset(user.email.lower())  # pemilik email sudah terbukti; penguncian akun dibuka
    request.session.clear()
    flash(request, "Kata sandi berhasil diperbarui. Silakan masuk dengan kata sandi baru.")
    return redirect("/")
