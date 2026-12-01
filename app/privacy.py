"""Kebijakan privasi & catatan persetujuan pasien (UU 27/2022 tentang Pelindungan Data Pribadi, Permenkes 24/2022)."""
from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from .models import Patient, PatientConsent, User

# Naikkan versi setiap kali isi templates/privacy.html berubah secara berarti; versi dicatat pada setiap persetujuan pasien.
PRIVACY_VERSION = "1.0"
PRIVACY_DATE = date(2026, 12, 1)

CONSENT_METHODS = {"lisan": "Lisan", "tertulis": "Tertulis (formulir ditandatangani)"}
CONSENT_GIVERS = {"pasien": "Pasien sendiri", "wali": "Wali / keluarga"}
CONSENT_MISSING = ("Persetujuan pasien/wali atas pemrosesan data belum dicatat. Catat persetujuan di halaman pasien "
                   "sebelum mencetak/mengirim kartu atau membuat rujukan.")


def consent_from_form(form: dict, user: User) -> tuple[dict, str | None]:
    """Ambil isian persetujuan dari formulir; kembalikan (data, pesan_galat)."""
    data = {
        "consent": form.get("consent") == "1",
        "consent_by": str(form.get("consent_by", "pasien")),
        "guardian_name": str(form.get("guardian_name", "")).strip()[:200],
        "consent_method": str(form.get("consent_method", "")),
        "consent_obtained_by": (str(form.get("consent_obtained_by", "")).strip() or user.name)[:200],
    }
    if not data["consent"]:
        return data, "Centang pernyataan bahwa pasien/wali telah memberikan persetujuan."
    if data["consent_by"] not in CONSENT_GIVERS:
        return data, "Pilih siapa yang memberikan persetujuan."
    if data["consent_by"] == "wali" and len(data["guardian_name"]) < 3:
        return data, "Isi nama wali yang memberikan persetujuan."
    if data["consent_method"] not in CONSENT_METHODS:
        return data, "Pilih cara persetujuan diberikan (lisan atau tertulis)."
    return data, None


def record_consent(db: Session, patient: Patient, user: User, data: dict) -> PatientConsent:
    consent = PatientConsent(patient_id=patient.id, hospital_id=user.hospital_id, given_by=data["consent_by"],
                             guardian_name=data["guardian_name"] if data["consent_by"] == "wali" else "",
                             method=data["consent_method"], obtained_by=data["consent_obtained_by"],
                             recorded_by_id=getattr(user, "real", user).id, policy_version=PRIVACY_VERSION)
    db.add(consent)
    db.flush()
    db.expire(patient, ["consents"])
    return consent


def consent_summary(consent: PatientConsent) -> str:
    who = "pasien" if consent.given_by == "pasien" else f"wali ({consent.guardian_name})"
    return f"oleh {who}, {consent.method}, diminta {consent.obtained_by}, kebijakan v{consent.policy_version}"
