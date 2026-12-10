from __future__ import annotations

import re
import secrets
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
from sqlalchemy import func, or_, select, true
from sqlalchemy.orm import Session

from . import i18n, labels, mailer, teks_hasil
from .card import wa_number
from .config import get_settings
from .db import get_db
from .models import Hospital, Referral, Study, User
from .security import csrf_token

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
# Naikkan bila CSS/JS berubah: memaksa peramban dan service worker mengambil berkas baru
ASSET_VERSION = "19"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
WITA = ZoneInfo("Asia/Makassar")


class LoginRequired(Exception):
    pass


def tgl(value: date | datetime | None, with_time: bool = False, months: list[str] | None = None) -> str:
    months = months or labels.MONTHS_ID
    if value is None:
        return "-"
    if isinstance(value, datetime):
        local = value.astimezone(WITA) if value.tzinfo else value
        text = f"{local.day:02d} {months[local.month - 1]} {local.year}"
        return f"{text}, {local:%H:%M}" if with_time else text
    return f"{value.day:02d} {months[value.month - 1]} {value.year}"


def tgl_panjang(value: date | None, months: list[str] | None = None) -> str:
    if value is None:
        return "-"
    return f"{value.day} {(months or labels.MONTHS_ID_LONG)[value.month - 1]} {value.year}"


TITLES = {"dr", "drg", "prof", "ir", "h", "hj", "ns", "apt", "bd"}


def initials(name: str) -> str:
    base = (name or "").split(",")[0]  # buang gelar di belakang koma (Sp.Rad, M.Kes, ...)
    words = [w.strip(".") for w in base.split()]
    parts = [w for w in words if w and w[0].isalpha() and w.lower() not in TITLES]
    return ("".join(p[0] for p in parts[:2]) or "?").upper()


def paragraphs(text: str) -> Markup:
    """Markdown sangat ringan: '## ' judul, '- ' poin, baris kosong = paragraf."""
    html, items = [], []

    def flush():
        if items:
            html.append("<ul>" + "".join(f"<li>{escape(i)}</li>" for i in items) + "</ul>")
            items.clear()

    for block in (text or "").replace("\r", "").split("\n"):
        line = block.strip()
        if line.startswith("- "):
            items.append(line[2:])
            continue
        flush()
        if not line:
            continue
        if line.startswith("## "):
            html.append(f"<h3>{escape(line[3:])}</h3>")
        else:
            html.append(f"<p>{escape(line)}</p>")
    flush()
    return Markup("".join(html))


def badge(pair: tuple[str, str] | None) -> Markup:
    text, tone = pair or ("-", "muted")
    return Markup(f'<span class="badge badge-{tone}">{escape(text)}</span>')


def icon(name: str, cls: str = "") -> Markup:
    return Markup(f'<svg class="ic {cls}" aria-hidden="true"><use href="/static/icons/sprite.svg#{name}"></use></svg>')


def teks_hasil_globals(lang: str) -> dict:
    """Fungsi templat untuk label/ringkasan/pesan hasil analisis dan draf laporan dalam bahasa `lang` (lihat teks_hasil.py)."""
    say = i18n.tr if lang == "en" else (lambda value: value)
    return {"ai_label": lambda r: teks_hasil.label(r, lang), "ai_summary": lambda r: teks_hasil.summary(r, lang),
            "ai_error": lambda r: teks_hasil.error(r, lang), "draft_sections": lambda r: teks_hasil.draft_sections(r, lang),
            "t": say,
            "translated_detections": lambda dets: [{**d, "label": say(d.get("label", "")), "short": say(d.get("short", ""))}
                                                   for d in (dets or [])]}


templates.env.globals.update(labels=labels, icon=icon, badge=badge, initials=initials, settings=get_settings(), asset_v=ASSET_VERSION,
                             smtp_ready=lambda: mailer.configured(), **teks_hasil_globals("id"))
templates.env.filters.update(tgl=tgl, tgl_panjang=tgl_panjang, paragraphs=paragraphs, urlq=lambda v: quote(str(v)), wa_number=wa_number)
_templates_en: Jinja2Templates | None = None


def request_lang(request: Request) -> str:
    lang = getattr(request.state, "lang", None) or request.cookies.get(i18n.COOKIE)
    return lang if lang in i18n.LANGS else i18n.DEFAULT_LANG


def templates_for(lang: str) -> Jinja2Templates:
    """Templat berbahasa Indonesia (sumber) atau lingkungan terjemahan Inggris (dibuat sekali, saat pertama dipakai)."""
    global _templates_en
    if lang != "en":
        return templates
    if _templates_en is None:
        env = i18n.build_env(templates.env)
        env.globals.update(labels=i18n.translate_labels(labels), badge=lambda pair: badge(
            (i18n.tr(pair[0]), pair[1]) if pair else None), **teks_hasil_globals("en"))
        env.filters.update(tgl=lambda value, with_time=False: tgl(value, with_time, i18n.MONTHS_EN),
                           tgl_panjang=lambda value: tgl_panjang(value, i18n.MONTHS_EN_LONG))
        _templates_en = Jinja2Templates(env=env)
    return _templates_en


class ActingUser:
    """Super Admin yang membuka fitur RS atas nama satu rumah sakit ("Mode RS").

    Hanya `hospital`/`hospital_id` yang diganti; atribut lain (id, nama, peran, sandi) diteruskan ke akun asli,
    sehingga jejak audit tetap tercatat atas nama Super Admin."""

    _LOCAL = frozenset({"real", "hospital", "hospital_id", "acting"})

    def __init__(self, real: User, hospital: Hospital):
        self.__dict__.update(real=real, hospital=hospital, hospital_id=hospital.id, acting=True)

    def __getattr__(self, name: str):
        return getattr(self.__dict__["real"], name)

    def __setattr__(self, name: str, value) -> None:
        if name in self._LOCAL:
            raise AttributeError(f"{name} tidak dapat diubah dalam Mode RS")
        setattr(self.__dict__["real"], name, value)


def hides_test_hospitals(user) -> bool:
    """Akun RS sungguhan tidak melihat RS uji/demo. Akun RS uji dan Super Admin (termasuk Mode RS) melihat semuanya."""
    return user.role != "superadmin" and not (user.hospital is not None and user.hospital.is_test)


def visible_hospital(user):
    """Syarat WHERE tambahan untuk daftar rumah sakit yang ditampilkan ke `user`."""
    return Hospital.is_test.is_(False) if hides_test_hospitals(user) else true()


def referral_peers(user):
    """Syarat WHERE tujuan rujukan: RS sungguhan hanya merujuk ke RS sungguhan, RS uji/demo hanya ke RS uji/demo,
    sehingga rujukan percobaan (beserta email pemberitahuannya) tidak pernah sampai ke RS sungguhan."""
    return Hospital.is_test.is_(bool(user.hospital is not None and user.hospital.is_test))


def outside_test_hospitals(column):
    """Syarat WHERE: baris milik RS sungguhan (atau tanpa RS), untuk statistik platform tanpa data uji/demo."""
    return or_(column.is_(None), column.not_in(select(Hospital.id).where(Hospital.is_test.is_(True))))


def active_hospitals(db: Session) -> list[Hospital]:
    return list(db.scalars(select(Hospital).where(Hospital.status == "active").order_by(Hospital.created_at, Hospital.name)).all())


def acting_hospital(request: Request, db: Session) -> Hospital | None:
    hospital = None
    raw = request.session.get("act_hid")
    if raw:
        try:
            hospital = db.get(Hospital, uuid.UUID(raw))
        except ValueError:
            hospital = None
    if hospital is None or hospital.status != "active":
        hospital = next(iter(active_hospitals(db)), None)
        if hospital is not None:
            request.session["act_hid"] = str(hospital.id)
        else:
            request.session.pop("act_hid", None)
    return hospital


# ---- Satu akun satu perangkat ----
SEEN_WRITE_SECONDS = 60  # aktivitas terakhir ditulis paling sering sekali per menit


def _aware(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


def device_summary(request: Request) -> str:
    ua = request.headers.get("user-agent", "")
    os_name = next((n for k, n in (("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"), ("Windows", "Windows"),
                                   ("Mac OS", "macOS"), ("CrOS", "ChromeOS"), ("Linux", "Linux")) if k in ua), "perangkat lain")
    browser = next((n for k, n in (("Edg/", "Edge"), ("OPR/", "Opera"), ("SamsungBrowser", "Samsung Internet"), ("Firefox/", "Firefox"),
                                   ("Chrome/", "Chrome"), ("Safari/", "Safari")) if re.search(re.escape(k), ua)), "browser")
    return f"{browser} di {os_name}"


def session_active_elsewhere(user: User, request: Request) -> bool:
    """True bila akun masih aktif di perangkat lain (token berbeda dan aktivitas terakhir dalam jendela kunci)."""
    seen = _aware(user.session_seen_at)
    if not user.session_token or seen is None or request.session.get("sid") == user.session_token:
        return False
    return datetime.now(timezone.utc) - seen < timedelta(minutes=get_settings().session_lock_minutes)


def start_session(request: Request, user: User) -> None:
    token = secrets.token_urlsafe(32)
    user.session_token, user.session_seen_at, user.session_device = token, datetime.now(timezone.utc), device_summary(request)[:200]
    request.session.clear()
    request.session.update(uid=str(user.id), sid=token)


def end_session(user: User) -> None:
    user.session_token, user.session_seen_at = None, None


def current_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    raw = request.session.get("uid")
    if not raw:
        if request.session.get("ended"):
            request.state.session_ended = True
        return None
    try:
        user = db.get(User, uuid.UUID(raw))
    except ValueError:
        return None
    if not user or not user.is_active:
        request.session.pop("uid", None)
        return None
    if user.hospital and user.hospital.status != "active":
        request.session.pop("uid", None)
        return None
    if not user.session_token or request.session.get("sid") != user.session_token:
        # sesi diambil alih perangkat lain, diakhiri admin, atau dibuat sebelum aturan satu-perangkat
        request.session.pop("uid", None)
        request.session.pop("sid", None)
        request.session["ended"] = 1  # tetap diingat sampai halaman masuk menampilkan pemberitahuan
        request.state.session_ended = True
        return None
    now = datetime.now(timezone.utc)
    seen = _aware(user.session_seen_at)
    if seen is None or (now - seen).total_seconds() > SEEN_WRITE_SECONDS:
        user.session_seen_at = now
        db.commit()
    if user.role == "superadmin":
        hospital = acting_hospital(request, db)
        if hospital is not None:
            return ActingUser(user, hospital)  # type: ignore[return-value]
    return user


def require_user(user: User | None = Depends(current_user)) -> User:
    if user is None:
        raise LoginRequired()
    return user


def require_hospital_user(user: User = Depends(require_user)) -> User:
    if user.hospital_id is None:
        if user.role == "superadmin":
            raise HTTPException(403, "Belum ada rumah sakit aktif. Verifikasi minimal satu rumah sakit melalui "
                                     "Daftar Rumah Sakit → Verifikasi Rumah Sakit agar menu ini dapat dibuka dalam Mode RS.")
        raise HTTPException(403, "Menu ini hanya untuk akun rumah sakit.")
    return user


def require_roles(*roles: str):
    def checker(user: User = Depends(require_user)) -> User:
        if user.role not in roles:
            raise HTTPException(403, "Anda tidak memiliki hak akses untuk tindakan ini.")
        return user

    return checker


def flash(request: Request, message: str, kind: str = "ok") -> None:
    request.session.setdefault("flash", []).append([kind, message])


def redirect(url: str, status: int = 303) -> RedirectResponse:
    return RedirectResponse(url, status_code=status)


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else ""


def notifications(db: Session, user: User | None) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if user and user.role == "superadmin":
        pending = db.scalar(select(func.count(Hospital.id)).where(Hospital.status == "pending")) or 0
        if pending:
            items.append({"text": f"{pending} rumah sakit menunggu verifikasi", "url": "/admin", "icon": "building"})
    if not user or not user.hospital_id:
        return items
    referrals = db.scalars(select(Referral).where(Referral.to_hospital_id == user.hospital_id, Referral.status == "dikirim")
                           .order_by(Referral.created_at.desc()).limit(5)).all()
    for ref in referrals:
        items.append({"text": f"Rujukan masuk {ref.code} dari {ref.from_hospital.name}", "url": f"/rujukan/{ref.id}", "icon": "send"})
    if user.can("dokter", "admin"):
        waiting = db.scalars(select(Study).where(Study.hospital_id == user.hospital_id, Study.status == "menunggu_diagnosa")
                             .order_by(Study.created_at.desc()).limit(5)).all()
        for study in waiting:
            items.append({"text": f"Hasil AI siap diverifikasi: {study.accession}", "url": f"/diagnosa/{study.id}", "icon": "brain"})
    return items


async def form_fields(request: Request) -> dict[str, str]:
    """Seluruh isian teks formulir (berkas diabaikan), untuk formulir yang isiannya banyak."""
    form = await request.form()
    return {key: value for key, value in form.items() if isinstance(value, str)}


def render(request: Request, template: str, db: Session | None = None, user: User | None = None, status_code: int = 200, **context):
    flashes = request.session.pop("flash", []) if "session" in request.scope else []
    lang = request_lang(request)
    here = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    base = {
        "request": request, "user": user, "csrf": csrf_token(request), "flashes": flashes,
        "notifications": notifications(db, user) if db is not None and user is not None else [],
        "path": request.url.path,
        "acting_options": active_hospitals(db) if db is not None and user is not None and user.role == "superadmin" else [],
        "lang": lang, "lang_switch": f"/bahasa/{'id' if lang == 'en' else 'en'}?next={quote(here, safe='')}",
    }
    base.update(context)
    return templates_for(lang).TemplateResponse(request, template, base, status_code=status_code)
