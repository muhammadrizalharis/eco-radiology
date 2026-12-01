"""Pindai barcode pasien (RS) & portal pasien via QR."""
from __future__ import annotations

import time
import uuid
from datetime import date

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import codes
from ..db import get_db
from ..deps import client_ip, current_user, flash, redirect, render, require_hospital_user
from ..models import Patient, Referral, Study, User
from ..security import birthdate_limiter, scan_limiter, verify_csrf
from ..services import age_years, audit, grant_access
from ..storage import get_storage
from ..worker import hf_key, load_viewer_info, slice_key, thumb_key

router = APIRouter()
PORTAL_MINUTES = 30


def open_patient_for(db: Session, request: Request, user: User, patient: Patient, via: str = "barcode"):
    _, created = grant_access(db, patient, user.hospital_id, via, user)
    audit(db, "scan_barcode", user, patient_id=patient.id, detail="akses baru" if created else "akses ulang", ip=client_ip(request))
    db.commit()
    if created:
        flash(request, f"Akses rekam pencitraan {patient.name} terbuka melalui barcode pasien.")
    return redirect(f"/pasien?id={patient.id}&tab=riwayat")


@router.get("/pindai")
def scan_page(request: Request, db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    return render(request, "scan.html", db=db, user=user)


@router.post("/pindai", dependencies=[Depends(verify_csrf)])
def scan_submit(request: Request, code: str = Form(...), db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    key = f"scan|{user.id}"
    if scan_limiter.blocked(key):
        return render(request, "scan.html", db=db, user=user, error="Terlalu banyak percobaan pindai. Tunggu beberapa menit.", status_code=429)
    parsed = codes.parse_scan(code)
    patient = None
    if parsed and parsed[0] == "token":
        patient = db.scalar(select(Patient).where(Patient.qr_token == parsed[1]))
    elif parsed and parsed[0] == "eco":
        patient = db.scalar(select(Patient).where(Patient.eco_code == parsed[1]))
    elif parsed and parsed[0] == "referral":
        referral = db.scalar(select(Referral).where(Referral.code == parsed[1]))
        if referral and (user.role == "superadmin" or user.hospital_id in {referral.from_hospital_id, referral.to_hospital_id}):
            return redirect(f"/rujukan/{referral.id}")
    if patient is None:
        scan_limiter.hit(key)
        return render(request, "scan.html", db=db, user=user, code=code, status_code=404,
                      error="Barcode tidak dikenali atau sudah tidak berlaku. Pastikan kartu pasien adalah kartu terbaru.")
    return open_patient_for(db, request, user, patient)


# ---------- portal pasien (tanpa login) ----------

def _patient_by_token(db: Session, token: str) -> Patient:
    patient = db.scalar(select(Patient).where(Patient.qr_token == token))
    if patient is None:
        raise HTTPException(404, "Barcode tidak berlaku. Hubungi rumah sakit untuk kartu terbaru.")
    return patient


def _portal_ok(request: Request, patient: Patient) -> bool:
    granted = request.session.get("portal", {})
    expiry = granted.get(str(patient.id))
    return bool(expiry and expiry > time.time())


@router.get("/p/{token}")
def qr_landing(token: str, request: Request, db: Session = Depends(get_db), user: User | None = Depends(current_user)):
    patient = _patient_by_token(db, token)
    if user and user.hospital_id:
        return open_patient_for(db, request, user, patient)
    if _portal_ok(request, patient):
        return redirect(f"/p/{token}/rekam")
    return render(request, "portal_landing.html", token=token, first_name=patient.name.split()[0])


@router.post("/p/{token}/verifikasi", dependencies=[Depends(verify_csrf)])
def portal_verify(token: str, request: Request, birth_date: str = Form(...), db: Session = Depends(get_db)):
    patient = _patient_by_token(db, token)
    key = f"{token}|{client_ip(request)}"
    if birthdate_limiter.blocked(key):
        return render(request, "portal_landing.html", token=token, first_name=patient.name.split()[0], status_code=429,
                      error="Terlalu banyak percobaan. Coba lagi 15 menit lagi.")
    try:
        ok = date.fromisoformat(birth_date) == patient.birth_date
    except ValueError:
        ok = False
    if not ok:
        birthdate_limiter.hit(key)
        return render(request, "portal_landing.html", token=token, first_name=patient.name.split()[0], status_code=401,
                      error="Tanggal lahir tidak sesuai.")
    birthdate_limiter.reset(key)
    granted = request.session.get("portal", {})
    granted[str(patient.id)] = time.time() + PORTAL_MINUTES * 60
    request.session["portal"] = granted
    audit(db, "portal_pasien", None, patient_id=patient.id, hospital_id=patient.created_by_hospital_id, ip=client_ip(request))
    db.commit()
    return redirect(f"/p/{token}/rekam")


def _require_portal(request: Request, db: Session, token: str) -> Patient:
    patient = _patient_by_token(db, token)
    if not _portal_ok(request, patient):
        raise HTTPException(403, "Sesi pasien berakhir. Pindai ulang barcode lalu verifikasi tanggal lahir.")
    return patient


@router.get("/p/{token}/rekam")
def portal_record(token: str, request: Request, db: Session = Depends(get_db)):
    patient = _require_portal(request, db, token)
    studies = [s for s in patient.studies if s.status not in {"unggah"}]
    return render(request, "portal_record.html", token=token, patient=patient, studies=studies, age=age_years(patient.birth_date))


def _portal_study(patient: Patient, study_id: uuid.UUID) -> Study:
    study = next((s for s in patient.studies if s.id == study_id), None)
    if study is None:
        raise HTTPException(404, "Pemeriksaan tidak ditemukan.")
    return study


@router.get("/p/{token}/pemeriksaan/{study_id}")
def portal_study(token: str, study_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    patient = _require_portal(request, db, token)
    study = _portal_study(patient, study_id)
    return render(request, "portal_study.html", token=token, patient=patient, study=study)


@router.get("/p/{token}/pemeriksaan/{study_id}/slice/{index}.png")
def portal_slice(token: str, study_id: uuid.UUID, index: int, request: Request, db: Session = Depends(get_db)):
    patient = _require_portal(request, db, token)
    study = _portal_study(patient, study_id)
    if not 0 <= index < study.num_slices:
        raise HTTPException(404, "Slice tidak ada.")
    return Response(get_storage().get_bytes(slice_key(study.id, index)), media_type="image/png",
                    headers={"Cache-Control": "private, max-age=3600"})


@router.get("/p/{token}/pemeriksaan/{study_id}/viewer.json")
def portal_viewer_data(token: str, study_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    patient = _require_portal(request, db, token)
    study = _portal_study(patient, study_id)
    return JSONResponse(load_viewer_info(study), headers={"Cache-Control": "private, max-age=300"})


@router.get("/p/{token}/pemeriksaan/{study_id}/slice16/{index}.png")
def portal_slice16(token: str, study_id: uuid.UUID, index: int, request: Request, db: Session = Depends(get_db)):
    patient = _require_portal(request, db, token)
    study = _portal_study(patient, study_id)
    if not 0 <= index < study.num_slices:
        raise HTTPException(404, "Slice tidak ada.")
    try:
        data = get_storage().get_bytes(hf_key(study.id, index))
    except Exception as exc:
        raise HTTPException(404, "Data 16-bit tidak ada.") from exc
    return Response(data, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@router.get("/p/{token}/pemeriksaan/{study_id}/thumb.jpg")
def portal_thumb(token: str, study_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    patient = _require_portal(request, db, token)
    study = _portal_study(patient, study_id)
    if not study.num_slices:
        raise HTTPException(404, "Belum ada citra.")
    return Response(get_storage().get_bytes(thumb_key(study.id)), media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=3600"})


@router.get("/p/{token}/keluar")
def portal_logout(token: str, request: Request, db: Session = Depends(get_db)):
    patient = _patient_by_token(db, token)
    granted = request.session.get("portal", {})
    granted.pop(str(patient.id), None)
    request.session["portal"] = granted
    return redirect(f"/p/{token}")
