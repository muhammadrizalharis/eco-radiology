from __future__ import annotations

import re
import uuid
from datetime import date
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from .. import codes, privacy
from ..card import card_png, wa_number
from ..config import get_settings
from ..db import get_db
from ..deps import client_ip, flash, redirect, render, require_hospital_user, visible_hospital
from ..labels import MODALITIES
from ..models import Hospital, Patient, PatientAccess, Referral, Study, User
from ..security import verify_csrf
from ..services import age_years, audit, create_patient, has_patient_access, unique_code

router = APIRouter()
PAGE_SIZE = 8


def get_patient(db: Session, user: User, patient_id: uuid.UUID) -> Patient:
    patient = db.get(Patient, patient_id)
    if patient is None or not has_patient_access(db, user, patient.id):
        raise HTTPException(404, "Pasien tidak ditemukan atau belum ada akses. Pindai barcode pasien untuk membuka akses.")
    return patient


def require_consent(patient: Patient) -> None:
    """Kartu, QR, dan rujukan hanya boleh dibagikan setelah persetujuan pasien/wali dicatat."""
    if patient.consent is None:
        raise HTTPException(403, privacy.CONSENT_MISSING)


def patient_url(patient: Patient) -> str:
    return f"{get_settings().public_base_url}/p/{patient.qr_token}"


@router.get("/pasien")
def patient_list(request: Request, q: str = "", rs: str = "", modalitas: str = "", dari: str = "", sampai: str = "",
                 urut: str = "terbaru", page: int = 1, id: str = "", tab: str = "profil",
                 db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    stmt = select(Patient, PatientAccess).join(PatientAccess, PatientAccess.patient_id == Patient.id).where(
        PatientAccess.hospital_id == user.hospital_id)
    term = q.strip()
    if term:
        like = f"%{term}%"
        stmt = stmt.where(or_(Patient.name.ilike(like), Patient.patient_no.ilike(like), Patient.nik.ilike(like),
                              PatientAccess.mrn.ilike(like), Patient.eco_code.ilike(like)))
    study_filter = []
    hospital_uuid = None
    if rs:
        try:
            hospital_uuid = uuid.UUID(rs)
            study_filter.append(Study.hospital_id == hospital_uuid)
        except ValueError:
            pass
    if modalitas in MODALITIES:
        study_filter.append(Study.modality == modalitas)
    for raw, op in ((dari, "ge"), (sampai, "le")):
        try:
            value = date.fromisoformat(raw) if raw else None
        except ValueError:
            value = None
        if value:
            study_filter.append(Study.study_date >= value if op == "ge" else Study.study_date <= value)
    if study_filter:
        condition = exists().where(Study.patient_id == Patient.id, *study_filter)
        if hospital_uuid and len(study_filter) == 1:
            condition = or_(condition, Patient.created_by_hospital_id == hospital_uuid)
        stmt = stmt.where(condition)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    stmt = stmt.order_by(Patient.name if urut == "nama" else Patient.created_at.desc())
    pages = max(1, -(-total // PAGE_SIZE))
    page = min(max(page, 1), pages)
    rows = db.execute(stmt.offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)).all()

    selected = None
    if id:
        try:
            selected = get_patient(db, user, uuid.UUID(id))
        except (ValueError, HTTPException):
            selected = None
    if selected is None and rows:
        selected = rows[0][0]
    detail = {}
    if selected:
        access = db.scalar(select(PatientAccess).where(PatientAccess.patient_id == selected.id,
                                                       PatientAccess.hospital_id == user.hospital_id))
        studies = [s for s in selected.studies if s.status != "unggah"]
        latest = next((s for s in studies if s.num_slices), None)
        referrals = db.scalars(select(Referral).where(Referral.patient_id == selected.id).where(
            or_(Referral.from_hospital_id == user.hospital_id, Referral.to_hospital_id == user.hospital_id))
            .order_by(Referral.created_at.desc())).all()
        detail = {"access": access, "studies": studies, "latest": latest, "referrals": referrals,
                  "accesses": sorted(selected.accesses, key=lambda a: a.created_at),
                  "qr": codes.qr_svg(patient_url(selected), box_size=6) if selected.consent else "",
                  "age": age_years(selected.birth_date)}
        audit(db, "lihat_pasien", user, patient_id=selected.id, ip=client_ip(request))
        db.commit()
    hospitals = db.scalars(select(Hospital).where(Hospital.status == "active", visible_hospital(user)).order_by(Hospital.name)).all()
    filters = {"q": term, "rs": rs, "modalitas": modalitas, "dari": dari, "sampai": sampai, "urut": urut}
    return render(request, "patients.html", db=db, user=user, rows=rows, total=total, page=page, pages=pages,
                  selected=selected, detail=detail, tab=tab, hospitals=hospitals, filters=filters, age_years=age_years,
                  consent_methods=privacy.CONSENT_METHODS, consent_givers=privacy.CONSENT_GIVERS)


def _validate(name: str, nik: str, birth_date: str, sex: str) -> tuple[str | None, date | None]:
    if len(name.strip()) < 3:
        return "Nama pasien minimal 3 huruf.", None
    if nik and not re.fullmatch(r"\d{16}", nik):
        return "NIK harus 16 digit angka.", None
    if sex not in {"L", "P"}:
        return "Pilih jenis kelamin.", None
    try:
        born = date.fromisoformat(birth_date)
    except ValueError:
        return "Tanggal lahir tidak valid.", None
    if born > date.today() or born.year < 1900:
        return "Tanggal lahir tidak valid.", None
    return None, born


@router.get("/pasien/baru")
def new_patient_page(request: Request, db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    return render(request, "patient_form.html", db=db, user=user, form={"consent_by": "pasien"}, patient=None, **_consent_options())


def _consent_options() -> dict:
    return {"consent_methods": privacy.CONSENT_METHODS, "consent_givers": privacy.CONSENT_GIVERS,
            "privacy_version": privacy.PRIVACY_VERSION}


@router.post("/pasien/baru", dependencies=[Depends(verify_csrf)])
def new_patient(request: Request, name: str = Form(...), nik: str = Form(""), birth_date: str = Form(...), sex: str = Form(""),
                phone: str = Form(""), address: str = Form(""), mrn: str = Form(""), consent: str = Form(""),
                consent_by: str = Form("pasien"), guardian_name: str = Form(""), consent_method: str = Form(""),
                consent_obtained_by: str = Form(""), db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    nik = nik.strip()
    form = {"name": name, "nik": nik, "birth_date": birth_date, "sex": sex, "phone": phone, "address": address, "mrn": mrn}
    consent_data, consent_error = privacy.consent_from_form(
        {"consent": consent, "consent_by": consent_by, "guardian_name": guardian_name, "consent_method": consent_method,
         "consent_obtained_by": consent_obtained_by}, user)
    form.update(consent_data)
    error, born = _validate(name, nik, birth_date, sex)
    error = error or consent_error
    if not error and nik and db.scalar(select(Patient.id).where(Patient.nik == nik)):
        error = ("NIK ini sudah terdaftar di ECO-RADIOLOGY. Minta pasien menunjukkan kartu/barcode ECO, "
                 "lalu pindai di menu Pindai QR untuk membuka rekam pencitraannya.")
    if error:
        return render(request, "patient_form.html", db=db, user=user, form=form, patient=None, error=error, status_code=400,
                      **_consent_options())
    patient = create_patient(db, hospital_id=user.hospital_id, user=user, mrn=mrn.strip()[:50], name=name.strip()[:200],
                             nik=nik or None, birth_date=born, sex=sex, phone=phone.strip()[:40], address=address.strip()[:1000])
    audit(db, "pasien_baru", user, patient_id=patient.id, ip=client_ip(request))
    record = privacy.record_consent(db, patient, user, consent_data)
    audit(db, "persetujuan_pasien", user, patient_id=patient.id, detail=privacy.consent_summary(record), ip=client_ip(request))
    db.commit()
    flash(request, f"Pasien {patient.name} terdaftar dengan ID {patient.patient_no}. Cetak kartu atau kirim kartu ke WhatsApp pasien.")
    return redirect(f"/pasien?id={patient.id}&tab=qr")


@router.get("/pasien/{patient_id}/ubah")
def edit_patient_page(patient_id: uuid.UUID, request: Request, db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    patient = get_patient(db, user, patient_id)
    access = db.scalar(select(PatientAccess).where(PatientAccess.patient_id == patient.id, PatientAccess.hospital_id == user.hospital_id))
    form = {"name": patient.name, "nik": patient.nik or "", "birth_date": patient.birth_date.isoformat(), "sex": patient.sex,
            "phone": patient.phone, "address": patient.address, "mrn": access.mrn if access else ""}
    return render(request, "patient_form.html", db=db, user=user, form=form, patient=patient,
                  identity_locked=patient.created_by_hospital_id != user.hospital_id and user.role != "superadmin")


@router.post("/pasien/{patient_id}/ubah", dependencies=[Depends(verify_csrf)])
def edit_patient(patient_id: uuid.UUID, request: Request, name: str = Form(""), nik: str = Form(""), birth_date: str = Form(""),
                 sex: str = Form(""), phone: str = Form(""), address: str = Form(""), mrn: str = Form(""),
                 db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    patient = get_patient(db, user, patient_id)
    access = db.scalar(select(PatientAccess).where(PatientAccess.patient_id == patient.id, PatientAccess.hospital_id == user.hospital_id))
    if patient.created_by_hospital_id == user.hospital_id or user.role == "superadmin":
        nik = nik.strip()
        error, born = _validate(name, nik, birth_date, sex)
        if not error and nik and db.scalar(select(Patient.id).where(Patient.nik == nik, Patient.id != patient.id)):
            error = "NIK sudah dipakai pasien lain."
        if error:
            form = {"name": name, "nik": nik, "birth_date": birth_date, "sex": sex, "phone": phone, "address": address, "mrn": mrn}
            return render(request, "patient_form.html", db=db, user=user, form=form, patient=patient, error=error, status_code=400)
        patient.name, patient.nik, patient.birth_date, patient.sex = name.strip()[:200], nik or None, born, sex
        patient.phone, patient.address = phone.strip()[:40], address.strip()[:1000]
    if access:
        access.mrn = mrn.strip()[:50]
    audit(db, "ubah_pasien", user, patient_id=patient.id, ip=client_ip(request))
    db.commit()
    flash(request, "Data pasien diperbarui.")
    return redirect(f"/pasien?id={patient.id}")


@router.get("/pasien/{patient_id}/kartu")
def patient_card(patient_id: uuid.UUID, request: Request, db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    patient = get_patient(db, user, patient_id)
    require_consent(patient)
    audit(db, "cetak_kartu", user, patient_id=patient.id, ip=client_ip(request))
    db.commit()
    return render(request, "patient_card.html", db=db, user=user, patient=patient, qr=codes.qr_svg(patient_url(patient), box_size=6),
                  barcode=codes.code128_svg(patient.eco_code), url=patient_url(patient), wa=wa_number(patient.phone))


def card_message(patient: Patient, hospital_name: str) -> str:
    return (f"Halo {patient.name},\n\nBerikut Kartu Rekam Pencitraan ECO-RADIOLOGY Anda dari {hospital_name}.\n\n"
            f"ID Pasien: {patient.patient_no}\nKode ECO: {patient.eco_code}\n"
            f"Lihat hasil CT/MRI Anda: {patient_url(patient)}\n(verifikasi dengan tanggal lahir)\n\n"
            "Tunjukkan kode atau QR ini saat berobat/dirujuk agar rumah sakit tujuan dapat langsung melihat citra dan diagnosa Anda. "
            "Jaga kerahasiaan pesan ini.")


@router.get("/pasien/{patient_id}/kartu.png")
def patient_card_png(patient_id: uuid.UUID, request: Request, unduh: int = 0, db: Session = Depends(get_db),
                     user: User = Depends(require_hospital_user)):
    patient = get_patient(db, user, patient_id)
    require_consent(patient)
    audit(db, "unduh_kartu", user, patient_id=patient.id, ip=client_ip(request))
    db.commit()
    data = card_png(name=patient.name, patient_no=patient.patient_no, birth=patient.birth_date.strftime("%d-%m-%Y"),
                    sex="L" if patient.sex == "L" else "P", hospital=patient.created_by_hospital.name, eco_code=patient.eco_code,
                    url=patient_url(patient))
    headers = {"Cache-Control": "no-store"}
    if unduh:
        headers["Content-Disposition"] = f'attachment; filename="Kartu-{patient.patient_no}.png"'
    return Response(data, media_type="image/png", headers=headers)


@router.get("/pasien/{patient_id}/kirim-wa")
def send_card_whatsapp(patient_id: uuid.UUID, request: Request, ke: str = "pasien", db: Session = Depends(get_db),
                       user: User = Depends(require_hospital_user)):
    patient = get_patient(db, user, patient_id)
    require_consent(patient)
    number = wa_number(patient.phone) if ke == "pasien" else None
    audit(db, "kirim_kartu_wa", user, patient_id=patient.id, detail=f"ke {'pasien' if number else 'kontak pilihan'}", ip=client_ip(request))
    db.commit()
    text = quote(card_message(patient, user.hospital.name if user.hospital else patient.created_by_hospital.name))
    return RedirectResponse(f"https://wa.me/{number or ''}?text={text}", status_code=303)


@router.get("/pasien/{patient_id}/qr.png")
def patient_qr_png(patient_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    patient = get_patient(db, user, patient_id)
    require_consent(patient)
    filename = f"QR-{patient.patient_no}.png"
    return Response(codes.qr_png(patient_url(patient), box_size=12), media_type="image/png",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})


@router.post("/pasien/{patient_id}/kode-baru", dependencies=[Depends(verify_csrf)])
def regenerate_codes(patient_id: uuid.UUID, request: Request, db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    patient = get_patient(db, user, patient_id)
    if user.role != "superadmin" and (patient.created_by_hospital_id != user.hospital_id or user.role not in {"admin", "dokter"}):
        raise HTTPException(403, "Hanya admin/dokter RS pendaftar yang dapat mengganti barcode pasien.")
    patient.eco_code = unique_code(db, Patient.eco_code, codes.new_eco_code)
    patient.qr_token = unique_code(db, Patient.qr_token, codes.new_qr_token)
    audit(db, "ganti_barcode", user, patient_id=patient.id, ip=client_ip(request))
    db.commit()
    flash(request, "Barcode baru dibuat. Kartu lama tidak berlaku lagi — cetak ulang kartu pasien.", "info")
    return redirect(f"/pasien?id={patient.id}&tab=qr")


@router.post("/pasien/{patient_id}/persetujuan", dependencies=[Depends(verify_csrf)])
def record_patient_consent(patient_id: uuid.UUID, request: Request, consent: str = Form(""), consent_by: str = Form("pasien"),
                           guardian_name: str = Form(""), consent_method: str = Form(""), consent_obtained_by: str = Form(""),
                           db: Session = Depends(get_db), user: User = Depends(require_hospital_user)):
    """Mencatat persetujuan untuk pasien lama (didaftarkan sebelum persetujuan wajib) atau memperbaruinya."""
    patient = get_patient(db, user, patient_id)
    data, error = privacy.consent_from_form(
        {"consent": consent, "consent_by": consent_by, "guardian_name": guardian_name, "consent_method": consent_method,
         "consent_obtained_by": consent_obtained_by}, user)
    if error:
        flash(request, error, "danger")
        return redirect(f"/pasien?id={patient.id}&tab=profil")
    record = privacy.record_consent(db, patient, user, data)
    audit(db, "persetujuan_pasien", user, patient_id=patient.id, detail=privacy.consent_summary(record), ip=client_ip(request))
    db.commit()
    flash(request, "Persetujuan pasien tercatat. Kartu dan rujukan sekarang dapat dibuat.")
    return redirect(f"/pasien?id={patient.id}&tab=qr")
