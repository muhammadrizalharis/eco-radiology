from __future__ import annotations

import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import HTTPException
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from . import i18n
from .config import DEFAULT_SECRET_KEY, get_settings
from .db import SessionLocal, bootstrap_lock, init_db
from .deps import ASSET_VERSION, LoginRequired, current_user, redirect, render
from .routes import admin, auth, dashboard, diagnose, hospitals, mobile, news, password_reset, patients, portal, referrals, settings_routes
from .security import ForwardedHTTPS

STATIC_DIR = Path(__file__).resolve().parent / "static"


def remember_language(response: Response, lang: str) -> None:
    response.set_cookie(i18n.COOKIE, lang, max_age=365 * 24 * 3600, samesite="lax", httponly=True,
                        secure=get_settings().session_https_only)
log = logging.getLogger("eco")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    from . import twofa
    from .seed import seed
    from .storage import verify_storage_encryption

    verify_storage_encryption()
    with bootstrap_lock():
        init_db()
        with SessionLocal() as db:
            seed(db)
            twofa.seal_existing(db)
    yield


_VLM_STATUS: dict = {"at": None, "ok": False}
VLM_STATUS_SECONDS = 60


def _vlm_available() -> bool:
    """Status Ollama untuk /healthz, disimpan 60 detik agar pemeriksaan yang sering tidak menunggu Ollama setiap kali."""
    import time

    from .ai import vlm

    if _VLM_STATUS["at"] is None or time.monotonic() - _VLM_STATUS["at"] > VLM_STATUS_SECONDS:
        _VLM_STATUS.update(ok=vlm.available(), at=time.monotonic())
    return _VLM_STATUS["ok"]


HTTPS_ORIGIN = re.compile(r"https://[a-z0-9]([a-z0-9.-]*[a-z0-9])?(:\d+)?")


def content_security_policy(extra_script_src: tuple[str, ...] = (), extra_connect_src: tuple[str, ...] = ()) -> str:
    """Hanya skrip dan gaya dari berkas situs sendiri yang dipakai: skrip, handler, dan gaya sebaris yang disisipkan penyerang diblokir
    browser. Templat memakai kelas di utilitas.css, bukan atribut style. Gambar boleh dari data: dan blob: (pratinjau unggahan, ikon CSS).
    Sumber tambahan (mis. skrip analitik yang disisipkan proxy) hanya boleh berupa asal HTTPS yang ditulis lengkap, bukan kata kunci
    seperti 'unsafe-inline' atau tanda *.
    """
    for origin in (*extra_script_src, *extra_connect_src):
        if not HTTPS_ORIGIN.fullmatch(origin):
            raise RuntimeError(f"Sumber tambahan Content-Security-Policy harus berupa asal HTTPS seperti https://contoh.id, bukan {origin!r}.")
    script = " ".join(("'self'", *extra_script_src))
    connect = " ".join(("'self'", *extra_connect_src))
    return "; ".join((
        "default-src 'self'", f"script-src {script}", "style-src 'self'", "img-src 'self' data: blob:", "font-src 'self'",
        f"connect-src {connect}", "media-src 'self' blob:", "worker-src 'self'", "manifest-src 'self'", "object-src 'none'", "base-uri 'self'",
        "form-action 'self'", "frame-ancestors 'self'",
    ))


def create_app() -> FastAPI:
    settings = get_settings()
    if settings.public_base_url.lower().startswith("https://") and (settings.secret_key == DEFAULT_SECRET_KEY or len(settings.secret_key) < 32):
        # Kunci penanda tangan cookie sesi: nilai bawaan diketahui umum, jadi pemasangan publik wajib memakai nilai acak sendiri
        raise RuntimeError("SECRET_KEY wajib diisi nilai acak minimal 32 karakter bila PUBLIC_BASE_URL memakai https://")
    app = FastAPI(title=settings.app_name, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(
        SessionMiddleware, secret_key=settings.secret_key, session_cookie="eco_session",
        max_age=settings.session_hours * 3600, same_site="lax", https_only=settings.session_https_only,
    )

    policy = content_security_policy(settings.csp_extra_script_src, settings.csp_extra_connect_src)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(self)")
        response.headers.setdefault("Content-Security-Policy", policy)
        return response

    @app.middleware("http")
    async def interface_language(request: Request, call_next):
        """?lang=en atau ?lang=id memilih bahasa antarmuka untuk permintaan ini dan mengingatnya di cookie."""
        chosen = request.query_params.get("lang")
        if chosen in i18n.LANGS:
            request.state.lang = chosen
        response = await call_next(request)
        if chosen in i18n.LANGS and request.cookies.get(i18n.COOKIE) != chosen:
            remember_language(response, chosen)
        return response

    # Ditambahkan terakhir agar menjadi lapisan terluar: melihat cookie sesi yang dibuat SessionMiddleware
    app.add_middleware(ForwardedHTTPS, base_url=settings.public_base_url)

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    for module in (auth, password_reset, dashboard, diagnose, patients, hospitals, referrals, portal, news, settings_routes, admin, mobile):
        app.include_router(module.router)

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest():
        return FileResponse(STATIC_DIR / "manifest.webmanifest", media_type="application/manifest+json")

    @app.get("/sw.js", include_in_schema=False)
    def service_worker():
        script = (STATIC_DIR / "js" / "sw.js").read_text().replace("__ASSET_V__", ASSET_VERSION)
        return Response(script, media_type="application/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})

    @app.get("/offline", include_in_schema=False)
    def offline(request: Request):
        return render(request, "offline.html")

    @app.get("/bahasa/{kode}", include_in_schema=False)
    def switch_language(kode: str, next: str = "/"):
        """Pilihan bahasa antarmuka (Indonesia/Inggris), diingat di cookie; hanya mengarah kembali ke alamat situs ini."""
        target = next if next.startswith("/") and not next.startswith("//") and "\\" not in next else "/"
        response = redirect(target)
        if kode in i18n.LANGS:
            remember_language(response, kode)
        return response

    @app.api_route("/healthz", methods=["GET", "HEAD"], include_in_schema=False)
    def healthz():
        """Pemeriksaan ringan untuk pemantau (Docker, scripts/pantau.py, layanan uptime luar). Publik: tanpa versi, host, atau path.

        200 bila basis data, penyimpanan objek, dan minimal satu worker (detak segar) baik; selain itu 503 ("terganggu").
        """
        from datetime import datetime, timedelta, timezone

        from sqlalchemy import func, select, text

        from .ai import lesi, specialist
        from .models import WorkerHeartbeat
        from .storage import get_storage

        status = {"status": "terganggu", "db": False, "storage": False, "worker": False, "worker_hidup": 0,
                  "detak_terakhir_detik": None, "ai_umum": _vlm_available(),
                  "ai_spesialis": sum(1 for t in specialist.registry() if specialist.available(t)),
                  "ai_deteksi_lesi": sum(1 for n in lesi.DETECTORS if lesi.available(n)) if get_settings().lesi_enabled else 0}
        try:
            fresh = max(60, 3 * settings.worker_heartbeat_seconds)
            now = datetime.now(timezone.utc)
            with SessionLocal() as db:
                db.execute(text("select 1"))
                status["db"] = True
                alive, last = db.execute(select(
                    func.count(WorkerHeartbeat.worker_id).filter(WorkerHeartbeat.seen_at > now - timedelta(seconds=fresh)),
                    func.max(WorkerHeartbeat.seen_at))).one()
            if last is not None:
                last = last if last.tzinfo else last.replace(tzinfo=timezone.utc)
                status["detak_terakhir_detik"] = max(0, int((now - last).total_seconds()))
            status["worker_hidup"] = int(alive or 0)
            status["worker"] = status["worker_hidup"] > 0
        except Exception:
            pass
        try:
            storage = get_storage()
            status["storage"] = storage.healthy()
            status["penyimpanan_terenkripsi"] = bool(getattr(storage, "encrypted", False))
        except Exception:
            pass
        healthy = status["db"] and status["storage"] and status["worker"]
        status["status"] = "ok" if healthy else "terganggu"
        return JSONResponse(status, status_code=200 if healthy else 503, headers={"Cache-Control": "no-store"})

    @app.get("/robots.txt", include_in_schema=False)
    def robots():
        return PlainTextResponse("User-agent: *\nDisallow: /\n")

    @app.exception_handler(LoginRequired)
    async def login_required(request: Request, _exc: LoginRequired):
        if request.url.path.startswith("/api/") or request.headers.get("accept", "").startswith("application/json"):
            return JSONResponse({"detail": "Sesi berakhir, silakan masuk kembali.",
                                 "ended_elsewhere": bool(getattr(request.state, "session_ended", False))}, status_code=401)
        target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        from urllib.parse import quote

        ended = "&sesi=berakhir" if getattr(request.state, "session_ended", False) else ""
        return redirect(f"/welcome?next={quote(target)}{ended}")

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        wants_json = request.url.path.startswith("/api/") or "application/json" in request.headers.get("accept", "") \
            or request.headers.get("x-requested-with") == "fetch"
        if wants_json:
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
        db = SessionLocal()
        try:
            user = current_user(request, db)
            titles = {403: "Akses ditolak", 404: "Tidak ditemukan"}
            return render(request, "error.html", db=db, user=user, status_code=exc.status_code,
                          title=titles.get(exc.status_code, "Terjadi kesalahan"), message=exc.detail)
        finally:
            db.close()

    return app


app = create_app()
