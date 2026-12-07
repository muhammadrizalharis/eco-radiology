from __future__ import annotations

import hashlib
import secrets
import time

import bcrypt
from fastapi import HTTPException, Request
from sqlalchemy import delete, func, select
from sqlalchemy.exc import SQLAlchemyError


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode()[:72], bcrypt.gensalt(rounds=12)).decode()


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode()[:72], hashed.encode())
    except ValueError:
        return False


def password_problem(password: str) -> str | None:
    if len(password) < 8:
        return "Kata sandi minimal 8 karakter."
    if password.isdigit() or password.isalpha():
        return "Kata sandi harus kombinasi huruf dan angka."
    return None


def csrf_token(request: Request) -> str:
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(24)
        request.session["csrf"] = token
    return token


async def verify_csrf(request: Request) -> None:
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return
    expected = request.session.get("csrf")
    sent = request.headers.get("x-csrf-token")
    if not sent:
        form = await request.form()
        sent = form.get("csrf_token")
    if not expected or not sent or not secrets.compare_digest(str(sent), expected):
        raise HTTPException(status_code=403, detail="Sesi formulir kedaluwarsa. Muat ulang halaman lalu coba lagi.")


class RateLimiter:
    """Pembatas percobaan gagal per kunci dalam satu jendela waktu.

    Hitungan disimpan di basis data (tabel rate_hits), bukan di memori proses. Karena itu batasnya sama berapa pun jumlah
    proses aplikasi, dan tidak kembali nol saat aplikasi dinyalakan ulang. Setiap pemanggilan memakai transaksi sendiri,
    jadi percobaan tetap tercatat walaupun transaksi permintaannya dibatalkan."""

    RETENTION_SECONDS = 3600   # catatan yang lebih tua dari ini dihapus saat ada percobaan baru

    def __init__(self, bucket: str, limit: int, window_seconds: int):
        self.bucket = bucket
        self.limit = limit
        self.window = window_seconds

    def _hash(self, key: str) -> str:
        return hashlib.sha256(f"{self.bucket}|{key}".encode()).hexdigest()

    def _mine(self, key: str):
        from .models import RateHit

        return (RateHit.bucket == self.bucket, RateHit.key_hash == self._hash(key))

    def count(self, key: str) -> int:
        from .db import SessionLocal
        from .models import RateHit

        with SessionLocal() as db:
            recent = db.scalar(select(func.count(RateHit.id)).where(*self._mine(key), RateHit.at > time.time() - self.window))
        return recent or 0

    def blocked(self, key: str) -> bool:
        return self.count(key) >= self.limit

    def hit(self, key: str) -> None:
        from .db import SessionLocal
        from .models import RateHit

        now = time.time()
        with SessionLocal() as db:
            db.add(RateHit(bucket=self.bucket, key_hash=self._hash(key), at=now))
            db.commit()
            try:   # pembersihan catatan lama tidak boleh menggagalkan pencatatan percobaan
                db.execute(delete(RateHit).where(RateHit.at < now - self.RETENTION_SECONDS))
                db.commit()
            except SQLAlchemyError:
                db.rollback()

    def reset(self, key: str) -> None:
        from .db import SessionLocal
        from .models import RateHit

        with SessionLocal() as db:
            db.execute(delete(RateHit).where(*self._mine(key)))
            db.commit()


login_limiter = RateLimiter("login", limit=8, window_seconds=600)
birthdate_limiter = RateLimiter("tanggal_lahir", limit=5, window_seconds=900)
scan_limiter = RateLimiter("pindai", limit=30, window_seconds=600)
twofa_limiter = RateLimiter("dua_langkah", limit=5, window_seconds=600)     # kode autentikator salah, per akun
# Pintu masuk Super Admin: lebih ketat dan per email (bukan per IP), sehingga mengganti IP/X-Forwarded-For tidak menambah jatah
admin_login_limiter = RateLimiter("login_admin", limit=5, window_seconds=900)
# Per akun dari alamat mana pun (menahan tebakan sandi yang disebar ke banyak IP) dan per IP untuk semua email (menahan
# pencobaan daftar sandi bocor). Perangkat yang pernah berhasil masuk ke akun itu dikecualikan, lihat routes/auth.py.
account_login_limiter = RateLimiter("login_akun", limit=20, window_seconds=1800)
login_ip_limiter = RateLimiter("login_ip", limit=40, window_seconds=600)
reset_limiter = RateLimiter("lupa_sandi", limit=5, window_seconds=3600)     # permintaan email atur ulang, per email
reset_ip_limiter = RateLimiter("lupa_sandi_ip", limit=20, window_seconds=3600)  # per IP (staf satu RS bisa berbagi IP)


class ForwardedHTTPS:
    """Pengaman untuk aplikasi yang disajikan lewat proxy HTTPS (mis. Cloudflare Tunnel).

    Aktif hanya bila alamat publik aplikasi memakai https://. Skema yang dipakai pengunjung dibaca dari header
    `X-Forwarded-Proto` yang dikirim proxy:
    - pengunjung datang lewat HTTP biasa  → dialihkan (308) ke alamat HTTPS;
    - pengunjung datang lewat HTTPS       → setiap cookie diberi tanda `Secure` dan header HSTS dikirim;
    - tanpa header (akses langsung ke port aplikasi, mis. healthcheck dan uji otomatis) → tidak diubah.
    """

    HSTS = b"max-age=31536000"

    def __init__(self, app, base_url: str):
        self.app = app
        self.base_url = base_url.rstrip("/")
        self.enabled = self.base_url.lower().startswith("https://")

    async def __call__(self, scope, receive, send):
        if not self.enabled or scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        forwarded = next((value for key, value in scope["headers"] if key == b"x-forwarded-proto"), b"")
        proto = forwarded.decode("latin-1").split(",")[0].strip().lower()
        if proto == "http":
            query = scope.get("query_string", b"")
            target = self.base_url + scope["path"] + (f"?{query.decode('latin-1')}" if query else "")
            await send({"type": "http.response.start", "status": 308,
                        "headers": [(b"location", target.encode("latin-1")), (b"content-length", b"0")]})
            await send({"type": "http.response.body", "body": b""})
            return
        if proto != "https":
            await self.app(scope, receive, send)
            return

        async def send_secure(message):
            if message["type"] == "http.response.start":
                headers = [(key, value + b"; Secure" if key.lower() == b"set-cookie" and b"secure" not in value.lower() else value)
                           for key, value in message.get("headers", [])]
                headers.append((b"strict-transport-security", self.HSTS))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_secure)
