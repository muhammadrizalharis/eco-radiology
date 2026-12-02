"""Verifikasi dua langkah: aktifkan, periksa kode (TOTP atau kode pemulihan), nonaktifkan.

Rahasia TOTP disimpan terenkripsi (AES-256-GCM) dengan subkunci yang diturunkan dari kunci enkripsi penyimpanan
(STORAGE_ENCRYPTION_KEY) dan terikat ke id pengguna. Tanpa kunci tersebut rahasia tetap disimpan sebagai teks biasa
(dengan peringatan di log). Rahasia lama yang masih teks biasa dienkripsi otomatis saat dibaca dan saat aplikasi mulai.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import uuid
from datetime import datetime, timezone

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from . import totp
from .kunci import load_master_key
from .models import RecoveryCode, User

log = logging.getLogger("eco.twofa")
SEALED_PREFIX = "enc1:"
_KEY_INFO = b"eco-radiology/totp/v1"
_warned = False


class SecretUnavailable(Exception):
    """Rahasia terenkripsi tidak dapat dibuka (kunci penyimpanan tidak terpasang atau berbeda)."""


def _key() -> bytes | None:
    master = load_master_key()
    return hmac.new(master, _KEY_INFO, hashlib.sha256).digest() if master else None


def _aad(user: User) -> bytes:
    if user.id is None:
        user.id = uuid.uuid4()
    return b"totp:" + user.id.bytes


def is_sealed(value: str | None) -> bool:
    return bool(value) and value.startswith(SEALED_PREFIX)


def _seal(user: User, secret: str) -> str:
    global _warned
    key = _key()
    if key is None:
        if not _warned:
            log.warning("STORAGE_ENCRYPTION_KEY belum diatur: rahasia verifikasi dua langkah disimpan tanpa enkripsi")
            _warned = True
        return secret
    nonce = os.urandom(12)
    sealed = nonce + AESGCM(key).encrypt(nonce, secret.encode(), _aad(user))
    return SEALED_PREFIX + base64.urlsafe_b64encode(sealed).decode()


def secret_of(user: User) -> str | None:
    """Rahasia TOTP terbuka. Rahasia lama (teks biasa) sekaligus dienkripsi di objek pengguna; pemanggil yang menyimpannya."""
    value = user.totp_secret
    if not value:
        return None
    if not is_sealed(value):
        sealed = _seal(user, value)
        if sealed != value:
            user.totp_secret = sealed
        return value
    key = _key()
    if key is None:
        raise SecretUnavailable("Rahasia verifikasi dua langkah terenkripsi, tetapi STORAGE_ENCRYPTION_KEY tidak terpasang.")
    try:
        raw = base64.urlsafe_b64decode(value[len(SEALED_PREFIX):])
        return AESGCM(key).decrypt(raw[:12], raw[12:], _aad(user)).decode()
    except (InvalidTag, ValueError) as exc:
        raise SecretUnavailable("Rahasia verifikasi dua langkah tidak dapat dibuka dengan kunci yang terpasang.") from exc


def _secret_or_none(user: User) -> str | None:
    try:
        return secret_of(user)
    except SecretUnavailable as exc:
        log.error("Pengguna %s: %s", user.id, exc)
        return None


def seal_existing(db: Session) -> int:
    """Enkripsi semua rahasia TOTP yang masih teks biasa (dijalankan saat aplikasi mulai). Mengembalikan jumlahnya."""
    if _key() is None:
        return 0
    count = 0
    for user in db.scalars(select(User).where(User.totp_secret.is_not(None), ~User.totp_secret.startswith(SEALED_PREFIX))):
        user.totp_secret = _seal(user, user.totp_secret)
        count += 1
    if count:
        db.commit()
        log.info("%s rahasia verifikasi dua langkah lama dienkripsi", count)
    return count


def begin(user: User) -> str:
    """Siapkan rahasia baru yang belum aktif sampai pengguna memasukkan kode pertama dari aplikasinya."""
    secret = _secret_or_none(user) if user.totp_enabled_at is None else None
    if not secret:
        secret = totp.new_secret()
        user.totp_secret = _seal(user, secret)
    user.totp_enabled_at = None
    user.totp_last_step = None
    return secret


def _replace_recovery_codes(db: Session, user: User) -> list[str]:
    db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    codes = totp.new_recovery_codes()
    db.add_all(RecoveryCode(user_id=user.id, code_hash=totp.hash_recovery(code)) for code in codes)
    return codes


def confirm(db: Session, user: User, code: str) -> list[str] | None:
    """Aktifkan bila kode cocok dengan rahasia yang sedang disiapkan. Mengembalikan kode pemulihan (ditampilkan sekali)."""
    if not user.totp_secret or user.totp_enabled_at is not None:
        return None
    secret = _secret_or_none(user)
    if secret is None:
        return None
    step = totp.verify(secret, code)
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
        secret = _secret_or_none(user)
        if secret is None:
            return None
        step = totp.verify(secret, digits, last_step=user.totp_last_step)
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
