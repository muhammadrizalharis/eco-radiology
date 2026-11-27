from __future__ import annotations

import io
import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from PIL import Image
from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from ..covers import cover_svg
from ..db import get_db
from ..deps import flash, redirect, render, require_user
from ..labels import ARTICLE_CATEGORIES
from ..models import Article, User
from ..security import verify_csrf
from ..storage import get_storage

router = APIRouter()
EDITORS = {"superadmin", "admin"}


def slugify(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:180]
    return slug or "artikel"


def _unique_slug(db: Session, title: str, current: uuid.UUID | None = None) -> str:
    base = slugify(title)
    slug, index = base, 2
    while True:
        found = db.scalar(select(Article.id).where(Article.slug == slug))
        if found is None or found == current:
            return slug
        slug = f"{base}-{index}"
        index += 1


def _get(db: Session, slug: str, user: User) -> Article:
    article = db.scalar(select(Article).where(Article.slug == slug))
    if article is None or (not article.published and user.role not in EDITORS):
        raise HTTPException(404, "Artikel tidak ditemukan.")
    return article


def _require_editor(user: User) -> None:
    if user.role not in EDITORS:
        raise HTTPException(403, "Hanya admin yang dapat mengelola artikel.")


@router.get("/berita")
def news_list(request: Request, kategori: str = "", q: str = "", page: int = 1, db: Session = Depends(get_db),
              user: User = Depends(require_user)):
    stmt = select(Article).where(Article.published.is_(True))
    if kategori in ARTICLE_CATEGORIES:
        stmt = stmt.where(Article.category == kategori)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Article.title.ilike(like), Article.summary.ilike(like), Article.body.ilike(like)))
    featured = db.scalars(stmt.where(Article.featured.is_(True)).order_by(Article.created_at.desc()).limit(4)).all()
    page = max(page, 1)
    articles = db.scalars(stmt.order_by(Article.created_at.desc()).offset((page - 1) * 8).limit(9)).all()
    drafts = db.scalars(select(Article).where(Article.published.is_(False)).order_by(Article.created_at.desc())).all() \
        if user.role in EDITORS else []
    return render(request, "news.html", db=db, user=user, featured=featured or articles[:1], articles=articles[:8],
                  has_next=len(articles) > 8, page=page, kategori=kategori, q=q, drafts=drafts, editor=user.role in EDITORS)


@router.get("/berita/tulis")
def news_new(request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)):
    _require_editor(user)
    return render(request, "news_form.html", db=db, user=user, article=None, form={"category": "lainnya", "published": True})


async def _save_cover(upload, article: Article) -> str | None:
    if not isinstance(upload, UploadFile) or not upload.filename:
        return None
    data = await upload.read()
    if len(data) > 5 * 1024 * 1024:
        return "Ukuran gambar sampul maksimal 5 MB."
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
        image = image.convert("RGB")
    except Exception:
        return "Berkas sampul harus berupa gambar (JPG/PNG/WebP)."
    image.thumbnail((1600, 1000))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=86)
    key = f"articles/{article.id}/cover.jpg"
    get_storage().put_bytes(key, buffer.getvalue(), "image/jpeg")
    article.cover_key = key
    return None


def _form_values(form) -> dict:
    return {"title": str(form.get("title", "")).strip(), "category": str(form.get("category", "lainnya")),
            "summary": str(form.get("summary", "")).strip(), "body": str(form.get("body", "")).strip(),
            "modality_tag": str(form.get("modality_tag", "")).strip()[:20],
            "featured": form.get("featured") == "on", "published": form.get("published") == "on"}


def _validate(values: dict) -> str | None:
    if len(values["title"]) < 8:
        return "Judul minimal 8 karakter."
    if values["category"] not in ARTICLE_CATEGORIES:
        return "Kategori tidak valid."
    if len(values["body"]) < 50:
        return "Isi artikel terlalu pendek."
    return None


@router.post("/berita/tulis", dependencies=[Depends(verify_csrf)])
async def news_create(request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)):
    _require_editor(user)
    form = await request.form()
    values = _form_values(form)
    error = _validate(values)
    article = Article(id=uuid.uuid4(), slug=_unique_slug(db, values["title"]) if not error else "", author_id=user.id, **values)
    if not error:
        error = await _save_cover(form.get("cover"), article)
    if error:
        return render(request, "news_form.html", db=db, user=user, article=None, form=values, error=error, status_code=400)
    db.add(article)
    db.commit()
    flash(request, "Artikel tersimpan.")
    return redirect(f"/berita/{article.slug}")


@router.get("/berita/{slug}")
def news_detail(slug: str, request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)):
    article = _get(db, slug, user)
    article.views += 1
    db.commit()
    related = db.scalars(select(Article).where(Article.published.is_(True), Article.id != article.id)
                         .order_by((Article.category == article.category).desc(), Article.created_at.desc()).limit(3)).all()
    return render(request, "news_detail.html", db=db, user=user, article=article, related=related, editor=user.role in EDITORS)


@router.get("/berita/{slug}/ubah")
def news_edit_page(slug: str, request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)):
    _require_editor(user)
    article = _get(db, slug, user)
    form = {k: getattr(article, k) for k in ("title", "category", "summary", "body", "modality_tag", "featured", "published")}
    return render(request, "news_form.html", db=db, user=user, article=article, form=form)


@router.post("/berita/{slug}/ubah", dependencies=[Depends(verify_csrf)])
async def news_edit(slug: str, request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)):
    _require_editor(user)
    article = _get(db, slug, user)
    form = await request.form()
    values = _form_values(form)
    error = _validate(values)
    if not error:
        error = await _save_cover(form.get("cover"), article)
    if error:
        return render(request, "news_form.html", db=db, user=user, article=article, form=values, error=error, status_code=400)
    for key, value in values.items():
        setattr(article, key, value)
    article.slug = _unique_slug(db, values["title"], article.id)
    db.commit()
    flash(request, "Artikel diperbarui.")
    return redirect(f"/berita/{article.slug}")


@router.post("/berita/{slug}/hapus", dependencies=[Depends(verify_csrf)])
def news_delete(slug: str, request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)):
    _require_editor(user)
    article = _get(db, slug, user)
    if article.cover_key:
        get_storage().delete_prefix(f"articles/{article.id}/")
    db.delete(article)
    db.commit()
    flash(request, "Artikel dihapus.")
    return redirect("/berita")


@router.get("/berita/{slug}/sampul")
def news_cover(slug: str, db: Session = Depends(get_db), user: User = Depends(require_user)):
    article = _get(db, slug, user)
    if article.cover_key:
        try:
            return Response(get_storage().get_bytes(article.cover_key), media_type="image/jpeg",
                            headers={"Cache-Control": "private, max-age=3600"})
        except Exception:
            pass
    svg = cover_svg(article.category, ARTICLE_CATEGORIES.get(article.category, ""))
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "private, max-age=3600"})
