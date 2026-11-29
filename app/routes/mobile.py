"""Aplikasi Android (Trusted Web Activity): halaman pemasangan, berkas APK, dan Digital Asset Links.

APK dibangun per pemasangan dengan `android/bangun-apk.cjs` dan diletakkan di folder `unduhan/` bersama
`android.json` (versi, ukuran, SHA-256 berkas, dan sidik jari sertifikat tanda tangan). Folder itu tidak ikut repo.
"""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from ..config import BASE_DIR
from ..deps import render, templates

router = APIRouter()
DOWNLOAD_DIR = BASE_DIR / "unduhan"
APK_NAME = "eco-radiology.apk"


@lru_cache(maxsize=4)
def _describe(folder: str, apk_mtime: float, meta_mtime: float) -> dict:
    apk, meta_file = DOWNLOAD_DIR / APK_NAME, DOWNLOAD_DIR / "android.json"
    meta: dict = {}
    if meta_mtime:
        try:
            meta = json.loads(meta_file.read_text())
        except (OSError, ValueError):
            meta = {}
    data = apk.read_bytes()
    return {
        "version": str(meta.get("version_name") or ""), "package": str(meta.get("package") or ""),
        "cert_sha256": str(meta.get("cert_sha256") or ""), "size_mb": len(data) / 1048576,
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def android_app() -> dict | None:
    """Keterangan APK yang siap diunduh, atau None bila belum ada."""
    apk, meta_file = DOWNLOAD_DIR / APK_NAME, DOWNLOAD_DIR / "android.json"
    if not apk.is_file():
        return None
    return _describe(str(DOWNLOAD_DIR), apk.stat().st_mtime, meta_file.stat().st_mtime if meta_file.is_file() else 0.0)


templates.env.globals.update(android_app=android_app)


@router.get("/android")
def android_page(request: Request):
    return render(request, "android.html", app=android_app())


@router.get(f"/unduh/{APK_NAME}", include_in_schema=False)
def android_download():
    if android_app() is None:
        raise HTTPException(404, "Aplikasi Android belum tersedia.")
    return FileResponse(DOWNLOAD_DIR / APK_NAME, media_type="application/vnd.android.package-archive", filename=APK_NAME)


@router.get("/.well-known/assetlinks.json", include_in_schema=False)
def asset_links():
    """Digital Asset Links: membuktikan kepada Android bahwa aplikasi ini milik situs ini, sehingga tampil layar penuh."""
    app = android_app()
    if not app or not app["package"] or not app["cert_sha256"]:
        raise HTTPException(404, "Tidak ditemukan.")
    return JSONResponse([{
        "relation": ["delegate_permission/common.handle_all_urls"],
        "target": {"namespace": "android_app", "package_name": app["package"], "sha256_cert_fingerprints": [app["cert_sha256"]]},
    }])
