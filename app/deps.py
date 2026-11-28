from __future__ import annotations

import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import labels
from .config import get_settings
from .db import get_db
from .models import Hospital, Referral, Study, User
from .security import csrf_token

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
WITA = ZoneInfo("Asia/Makassar")


class LoginRequired(Exception):
    pass


def tgl(value: date | datetime | None, with_time: bool = False) -> str:
    if value is None:
        return "-"
    if isinstance(value, datetime):
        local = value.astimezone(WITA) if value.tzinfo else value
        text = f"{local.day:02d} {labels.MONTHS_ID[local.month - 1]} {local.year}"
        return f"{text}, {local:%H:%M}" if with_time else text
    return f"{value.day:02d} {labels.MONTHS_ID[value.month - 1]} {value.year}"


def tgl_panjang(value: date | None) -> str:
    if value is None:
        return "-"
    return f"{value.day} {labels.MONTHS_ID_LONG[value.month - 1]} {value.year}"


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


templates.env.globals.update(labels=labels, icon=icon, badge=badge, initials=initials, settings=get_settings(), asset_v="3")
templates.env.filters.update(tgl=tgl, tgl_panjang=tgl_panjang, paragraphs=paragraphs, urlq=lambda v: quote(str(v)))


def current_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    raw = request.session.get("uid")
    if not raw:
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
    return user


def require_user(user: User | None = Depends(current_user)) -> User:
    if user is None:
        raise LoginRequired()
    return user


def require_hospital_user(user: User = Depends(require_user)) -> User:
    if user.hospital_id is None:
        raise HTTPException(403, "Menu ini digunakan oleh akun rumah sakit (admin, dokter, petugas). Sebagai Super Admin, "
                                 "kelola platform melalui Daftar Rumah Sakit → Verifikasi Rumah Sakit dan Pengaturan → Audit Log.")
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
    if not user or not user.hospital_id:
        if user and user.role == "superadmin":
            pending = db.scalar(select(func.count(Hospital.id)).where(Hospital.status == "pending")) or 0
            if pending:
                return [{"text": f"{pending} rumah sakit menunggu verifikasi", "url": "/admin", "icon": "building"}]
        return []
    items = []
    referrals = db.scalars(select(Referral).where(Referral.to_hospital_id == user.hospital_id, Referral.status == "dikirim")
                           .order_by(Referral.created_at.desc()).limit(5)).all()
    for ref in referrals:
        items.append({"text": f"Rujukan masuk {ref.code} dari {ref.from_hospital.name}", "url": f"/rujukan/{ref.id}", "icon": "send"})
    if user.role in {"dokter", "admin"}:
        waiting = db.scalars(select(Study).where(Study.hospital_id == user.hospital_id, Study.status == "menunggu_diagnosa")
                             .order_by(Study.created_at.desc()).limit(5)).all()
        for study in waiting:
            items.append({"text": f"Hasil AI siap diverifikasi: {study.accession}", "url": f"/diagnosa/{study.id}", "icon": "brain"})
    return items


def render(request: Request, template: str, db: Session | None = None, user: User | None = None, status_code: int = 200, **context):
    flashes = request.session.pop("flash", []) if "session" in request.scope else []
    base = {
        "request": request, "user": user, "csrf": csrf_token(request), "flashes": flashes,
        "notifications": notifications(db, user) if db is not None and user is not None else [],
        "path": request.url.path,
    }
    base.update(context)
    return templates.TemplateResponse(request, template, base, status_code=status_code)
