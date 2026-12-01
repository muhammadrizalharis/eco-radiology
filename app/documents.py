"""Dokumen pendukung pendaftaran fasilitas (izin operasional, sertifikat akreditasi).

Hanya PDF/JPG/PNG yang diterima, diperiksa dari isi berkas (magic bytes), bukan dari nama atau tipe kiriman browser.
Disimpan lewat app.storage dengan kunci acak dan hanya dapat diunduh Super Admin dan admin RS pemiliknya."""
from __future__ import annotations

import hashlib
import re
import secrets
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from .models import Hospital, HospitalDocument
from .storage import get_storage

KINDS = {"izin": "Izin operasional", "akreditasi": "Sertifikat akreditasi"}
FIELDS = {"izin": "license_file", "akreditasi": "accreditation_file"}
MAX_BYTES = 5 * 1024 * 1024
SIGNATURES = ((b"%PDF-", "application/pdf", "pdf"), (b"\xff\xd8\xff", "image/jpeg", "jpg"), (b"\x89PNG\r\n\x1a\n", "image/png", "png"))
ACCEPT = ".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png"


def sniff(data: bytes) -> tuple[str, str] | None:
    for magic, content_type, extension in SIGNATURES:
        if data.startswith(magic):
            return content_type, extension
    return None


def present(upload) -> bool:
    return isinstance(upload, UploadFile) and bool(upload.filename)


async def read_upload(upload: UploadFile) -> tuple[dict | None, str | None]:
    """Baca dan periksa satu berkas. Mengembalikan (berkas, None) atau (None, pesan galat)."""
    data = await upload.read(MAX_BYTES + 1)
    if not data:
        return None, "Berkas kosong."
    if len(data) > MAX_BYTES:
        return None, f"Ukuran berkas maksimal {MAX_BYTES // (1024 * 1024)} MB."
    kind = sniff(data)
    if kind is None:
        return None, "Hanya berkas PDF, JPG, atau PNG yang diterima."
    content_type, extension = kind
    stem = re.sub(r"[^A-Za-z0-9._ -]+", "_", (upload.filename or "dokumen").rsplit(".", 1)[0]).strip(" ._")[:80] or "dokumen"
    return {"data": data, "content_type": content_type, "filename": f"{stem}.{extension}"}, None


async def collect(form, required: set[str]) -> tuple[dict[str, dict], dict[str, str]]:
    """Periksa isian berkas formulir. Mengembalikan ({jenis: berkas}, {nama_isian: galat})."""
    files, errors = {}, {}
    for kind, field in FIELDS.items():
        upload = form.get(field)
        if not present(upload):
            if kind in required:
                errors[field] = f"Unggah {KINDS[kind].lower()} (PDF/JPG/PNG, maks. 5 MB)."
            continue
        parsed, error = await read_upload(upload)
        if error:
            errors[field] = error
        else:
            files[kind] = parsed
    return files, errors


def store(db: Session, hospital: Hospital, kind: str, upload: dict, uploaded_by_id: uuid.UUID | None) -> HospitalDocument:
    key = f"hospital-docs/{hospital.id}/{secrets.token_urlsafe(24)}"
    get_storage().put_bytes(key, upload["data"], upload["content_type"])
    doc = HospitalDocument(hospital_id=hospital.id, kind=kind, filename=upload["filename"], object_key=key,
                           content_type=upload["content_type"], size=len(upload["data"]),
                           sha256=hashlib.sha256(upload["data"]).hexdigest(), uploaded_by_id=uploaded_by_id)
    db.add(doc)
    return doc


def required_kinds(accreditation_status: str | None) -> set[str]:
    """Izin operasional selalu wajib; sertifikat akreditasi wajib bila fasilitas menyatakan sudah terakreditasi."""
    return {"izin"} | ({"akreditasi"} if accreditation_status == "terakreditasi" else set())


def for_hospital(db: Session, hospital_id: uuid.UUID) -> list[HospitalDocument]:
    return list(db.scalars(select(HospitalDocument).where(HospitalDocument.hospital_id == hospital_id)
                           .order_by(HospitalDocument.created_at.desc())))


def latest(docs: list[HospitalDocument]) -> dict[str, HospitalDocument]:
    current: dict[str, HospitalDocument] = {}
    for doc in docs:   # sudah urut terbaru dulu
        current.setdefault(doc.kind, doc)
    return current


def download_response(doc: HospitalDocument):
    from urllib.parse import quote

    from fastapi.responses import Response

    data = get_storage().get_bytes(doc.object_key)
    # isi sudah dipastikan PDF/JPG/PNG saat diunggah, jadi aman ditampilkan langsung di browser
    return Response(data, media_type=doc.content_type, headers={
        "Content-Disposition": f"inline; filename*=UTF-8''{quote(doc.filename)}",
        "Cache-Control": "no-store, private", "X-Content-Type-Options": "nosniff",
    })
