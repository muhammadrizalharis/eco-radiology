"""Verifikasi dua langkah: aktifkan, periksa kode (TOTP atau kode pemulihan), nonaktifkan."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from . import totp
from .models import RecoveryCode, User


def begin(user: User) -> str:
    """Siapkan rahasia baru yang belum aktif sampai pengguna memasukkan kode pertama dari aplikasinya."""
    if not user.totp_secret or user.totp_enabled_at is not None:
        user.totp_secret = totp.new_secret()
    user.totp_enabled_at = None
    user.totp_last_step = None
    return user.totp_secret


def _replace_recovery_codes(db: Session, user: User) -> list[str]:
    db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    codes = totp.new_recovery_codes()
    db.add_all(RecoveryCode(user_id=user.id, code_hash=totp.hash_recovery(code)) for code in codes)
    return codes


def confirm(db: Session, user: User, code: str) -> list[str] | None:
    """Aktifkan bila kode cocok dengan rahasia yang sedang disiapkan. Mengembalikan kode pemulihan (ditampilkan sekali)."""
    if not user.totp_secret or user.totp_enabled_at is not None:
        return None
    step = totp.verify(user.totp_secret, code)
    if step is None:
        return None
    user.totp_enabled_at = datetime.now(timezone.utc)
    user.totp_last_step = step
    return _replace_recovery_codes(db, user)


def check(db: Session, user: User, code: str) -> str | None:
    """Periksa kode saat masuk / saat menonaktifkan. Mengembalikan 'autentikator', 'kode pemulihan', atau None."""
    if not user.totp_enabled:
        return None
    code = (code or "").strip()
    digits = code.replace(" ", "")
    if digits.isdigit() and len(digits) == totp.DIGITS:
        step = totp.verify(user.totp_secret, digits, last_step=user.totp_last_step)
        if step is None:
            return None
        user.totp_last_step = step
        return "autentikator"
    if not totp.normalize_recovery(code):
        return None
    row = db.scalar(select(RecoveryCode).where(RecoveryCode.user_id == user.id, RecoveryCode.used_at.is_(None),
                                               RecoveryCode.code_hash == totp.hash_recovery(code)))
    if row is None:
        return None
    row.used_at = datetime.now(timezone.utc)
    return "kode pemulihan"


def remaining_recovery_codes(db: Session, user: User) -> int:
    return db.scalar(select(func.count(RecoveryCode.id)).where(RecoveryCode.user_id == user.id, RecoveryCode.used_at.is_(None))) or 0


def disable(db: Session, user: User) -> None:
    user.totp_secret = None
    user.totp_enabled_at = None
    user.totp_last_step = None
    db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
