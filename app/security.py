from __future__ import annotations

import secrets
import threading
import time
from collections import defaultdict, deque

import bcrypt
from fastapi import HTTPException, Request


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
    """Pembatas percobaan sederhana di memori (cukup untuk satu proses aplikasi)."""

    def __init__(self, limit: int, window_seconds: int):
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque[float]:
        hits = self._hits[key]
        while hits and now - hits[0] > self.window:
            hits.popleft()
        return hits

    def blocked(self, key: str) -> bool:
        with self._lock:
            return len(self._prune(key, time.monotonic())) >= self.limit

    def hit(self, key: str) -> None:
        with self._lock:
            now = time.monotonic()
            self._prune(key, now).append(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)


login_limiter = RateLimiter(limit=8, window_seconds=600)
birthdate_limiter = RateLimiter(limit=5, window_seconds=900)
scan_limiter = RateLimiter(limit=30, window_seconds=600)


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
