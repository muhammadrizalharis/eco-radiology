from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import codes, mailer
from ..config import get_settings
from ..db import get_db
from ..deps import WITA, client_ip, flash, redirect, referral_peers, render, require_hospital_user
from ..labels import REFERRAL_STATUS, URGENCY
from ..models import Hospital, Referral, User
from ..security import verify_csrf
from ..services import audit, grant_access, unique_code
from .patients import get_patient, patient_url, require_consent

router = APIRouter()


def get_referral(db: Session, user: User, referral_id: uuid.UUID) -> Referral:
    referral = db.get(Referral, referral_id)
    if referral is None or (user.role != "superadmin" and user.hospital_id not in {referral.from_hospital_id, referral.to_hospital_id}):
        raise HTTPException(404, "Rujukan tidak ditemukan.")
    return referral


# Email pemberitahuan rujukan sengaja tidak memuat identitas pasien maupun isi klinis (email bukan saluran yang aman);
# penerima membuka rinciannya lewat tautan yang memerlukan login.
MAIL_FOOTER = ("Demi kerahasiaan, identitas pasien dan isi klinis tidak dicantumkan di email ini.\n"
               "Email ini dikirim otomatis oleh ECO-RADIOLOGY; mohon tidak membalas email ini.")


def _inboxes(*addresses: str) -> list[str]:
    seen, out = set(), []
    for address in addresses:
        address = (address or "").strip()
        if "@" in address and address.lower() not in seen:
            seen.add(address.lower())
            out.append(address)
    return out


def _notify_new_referral(db: Session, referral: Referral) -> None:
    target = referral.to_hospital
    if target.is_test:   # RS uji/demo tidak punya kotak surat sungguhan
        return
    staff = db.scalars(select(User.email).where(User.hospital_id == target.id, User.role.in_(("admin", "dokter")),
                                                User.is_active.is_(True)).order_by(User.email)).all()
    urgency = URGENCY.get(referral.urgency, ("Biasa",))[0]
    sent_at = referral.created_at.astimezone(WITA) if referral.created_at.tzinfo else referral.created_at
    subject = f"{'[' + urgency.upper() + '] ' if referral.urgency != 'biasa' else ''}Rujukan baru {referral.code} dari {referral.from_hospital.name}"
    body = (f"Rumah sakit {target.name} menerima rujukan baru di ECO-RADIOLOGY.\n\n"
            f"Kode rujukan : {referral.code}\n"
            f"Dari         : {referral.from_hospital.name}\n"
            f"Urgensi      : {urgency}\n"
            f"Dikirim      : {sent_at:%d-%m-%Y %H:%M} WITA\n"
            f"Pemeriksaan  : {len(referral.studies) or 'semua'} pemeriksaan citra dibagikan\n\n"
            f"Buka rujukan (perlu login): {get_settings().public_base_url}/rujukan/{referral.id}\n\n{MAIL_FOOTER}")
    for address in _inboxes(target.email, *staff):
        mailer.send(address, subject, body)


def _notify_referral_answered(referral: Referral) -> None:
    if referral.from_hospital.is_test:
        return
    label = REFERRAL_STATUS[referral.status][0].lower()
    subject = f"Rujukan {referral.code} {label} oleh {referral.to_hospital.name}"
    body = (f"Rujukan {referral.code} dari {referral.from_hospital.name} ke {referral.to_hospital.name} kini berstatus {label}.\n\n"
            f"Catatan tanggapan dapat dibaca di platform: {get_settings().public_base_url}/rujukan/{referral.id}\n\n{MAIL_FOOTER}")
    creator = referral.created_by.email if referral.created_by and referral.created_by.is_active else ""
    for address in _inboxes(creator, referral.from_hospital.email):
        mailer.send(address, subject, body)


@router.get("/rujukan")
def referral_list(request: Request, tab: str = "masuk", status: str = "", db: Session = Depends(get_db),
                  user: User = Depends(require_hospital_user)):
    column = Referral.to_hospital_id if tab != "keluar" else Referral.from_hospital_id
    stmt = select(Referral).where(column == user.hospital_id)
    if status in REFERRAL_STATUS:
        stmt = stmt.where(Referral.status == status)
    referrals = db.scalars(stmt.order_by(Referral.created_at.desc()).limit(200)).all()
    counts = {
        "masuk": len(db.scalars(select(Referral.id).where(Referral.to_hospital_id == user.hospital_id, Referral.status == "dikirim")).all()),
    }
    return render(request, "referrals.html", db=db, user=user, referrals=referrals, tab="keluar" if tab == "keluar" else "masuk",
                  status=status, counts=counts)


@router.get("/pasien/{patient_id}/rujuk")
def referral_form(patient_id: uuid.UUID, request: Request, ke: str = "", db: Session = Depends(get_db),
                  user: User = Depends(require_hospital_user)):
    patient = get_patient(db, user, patient_id)
    require_consent(patient)
    hospitals = db.scalars(select(Hospital).where(Hospital.status == "active", Hospital.id != user.hospital_id, referral_peers(user))
                           .order_by(Hospital.name)).all()
    studies = [s for s in patient.studies if s.status not in {"unggah"}]
    return render(request, "referral_form.html", db=db, user=user, patient=patient, hospitals=hospitals, studies=studies,
                  form={"to": ke, "urgency": "biasa"})


@router.post("/pasien/{patient_id}/rujuk", dependencies=[Depends(verify_csrf)])
async def create_referral(patient_id: uuid.UUID, request: Request, db: Session = Depends(get_db),
                          user: User = Depends(require_hospital_user)):
    patient = get_patient(db, user, patient_id)
    require_consent(patient)
    form = await request.form()
    to = str(form.get("to_hospital_id", ""))
    urgency = str(form.get("urgency", "biasa"))
    reason = str(form.get("reason", "")).strip()
    summary = str(form.get("clinical_summary", "")).strip()
    study_ids = {str(v) for v in form.getlist("study_ids")}
    target = None
    try:
        target = db.get(Hospital, uuid.UUID(to))
    except ValueError:
        pass
    error = None
    if target is None or target.status != "active" or target.id == user.hospital_id or target.is_test != bool(user.hospital.is_test):
        error = "Pilih rumah sakit tujuan rujukan."
    elif urgency not in URGENCY:
        error = "Tingkat urgensi tidak valid."
    elif len(reason) < 5:
        error = "Alasan rujukan wajib diisi."
    if error:
        hospitals = db.scalars(select(Hospital).where(Hospital.status == "active", Hospital.id != user.hospital_id, referral_peers(user))
                               .order_by(Hospital.name)).all()
        studies = [s for s in patient.studies if s.status != "unggah"]
        return render(request, "referral_form.html", db=db, user=user, patient=patient, hospitals=hospitals, studies=studies,
                      form={"to": to, "urgency": urgency, "reason": reason, "clinical_summary": summary, "study_ids": study_ids},
                      error=error, status_code=400)
    referral = Referral(code=unique_code(db, Referral.code, codes.new_referral_code), patient_id=patient.id,
                        from_hospital_id=user.hospital_id, to_hospital_id=target.id, created_by_id=user.id,
                        reason=reason[:4000], clinical_summary=summary[:8000], urgency=urgency)
    referral.studies = [s for s in patient.studies if str(s.id) in study_ids]
    db.add(referral)
    grant_access(db, patient, target.id, "rujukan", user)
    audit(db, "buat_rujukan", user, patient_id=patient.id, detail=f"{referral.code} → {target.name}", ip=client_ip(request))
    db.commit()
    _notify_new_referral(db, referral)
    flash(request, f"Rujukan {referral.code} terkirim ke {target.name}. RS tujuan langsung dapat melihat citra & diagnosa pasien.")
    return redirect(f"/rujukan/{referral.id}")


@router.get("/rujukan/{referral_id}")
def referral_detail(referral_id: uuid.UUID, request: Request, db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    referral = get_referral(db, user, referral_id)
    incoming = referral.to_hospital_id == user.hospital_id
    audit(db, "lihat_rujukan", user, patient_id=referral.patient_id, detail=referral.code, ip=client_ip(request))
    db.commit()
    studies = referral.studies or [s for s in referral.patient.studies if s.status != "unggah"]
    return render(request, "referral_detail.html", db=db, user=user, referral=referral, incoming=incoming, studies=studies)


@router.post("/rujukan/{referral_id}/tanggapi", dependencies=[Depends(verify_csrf)])
def respond_referral(referral_id: uuid.UUID, request: Request, action: str = Form(...), note: str = Form(""),
                     db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    referral = get_referral(db, user, referral_id)
    if referral.to_hospital_id != user.hospital_id:
        raise HTTPException(403, "Hanya RS tujuan yang dapat menanggapi rujukan.")
    allowed = {"dikirim": {"diterima", "ditolak"}, "diterima": {"selesai"}}
    if action not in allowed.get(referral.status, set()):
        raise HTTPException(409, "Status rujukan tidak dapat diubah ke tahap tersebut.")
    referral.status = action
    referral.response_note = note.strip()[:4000]
    referral.responded_by_id = user.id
    referral.responded_at = datetime.now(timezone.utc)
    audit(db, f"rujukan_{action}", user, patient_id=referral.patient_id, detail=referral.code, ip=client_ip(request))
    db.commit()
    if action in {"diterima", "ditolak"}:
        _notify_referral_answered(referral)
    flash(request, f"Rujukan {referral.code} ditandai {REFERRAL_STATUS[action][0].lower()}.")
    return redirect(f"/rujukan/{referral.id}")


@router.get("/rujukan/{referral_id}/surat")
def referral_letter(referral_id: uuid.UUID, request: Request, db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    referral = get_referral(db, user, referral_id)
    studies = referral.studies or [s for s in referral.patient.studies if s.status != "unggah"]
    return render(request, "referral_letter.html", db=db, user=user, referral=referral, studies=studies,
                  qr=codes.qr_svg(patient_url(referral.patient), box_size=5), url=patient_url(referral.patient),
                  printed=date.today(), base=get_settings().public_base_url)
