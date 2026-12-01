"""Uji fitur akun & kepatuhan: kebijakan privasi, persetujuan pasien, verifikasi dua langkah, lupa kata sandi, dokumen fasilitas."""
from conftest import CONSENT
from sqlalchemy import select
from test_flow import register, token

from app.db import SessionLocal
from app.models import AuditLog, Patient, PatientConsent
from app.privacy import PRIVACY_VERSION


def _new_patient(client, name, **extra):
    data = {"csrf_token": token(client, "/pasien/baru"), "name": name, "birth_date": "1991-02-03", "sex": "P", **extra}
    return client.post("/pasien/baru", data=data, follow_redirects=False)


def test_privacy_page_is_public_and_linked(make_client):
    anon = make_client()
    page = anon.get("/kebijakan-privasi")
    assert page.status_code == 200
    for text in ("Kebijakan Privasi", "27 Tahun 2022", "24 Tahun 2022", f"Versi {PRIVACY_VERSION}", "bukan diagnosis",
                 "Hak pasien", "Masa simpan"):
        assert text in page.text, text
    assert "/kebijakan-privasi" in anon.get("/welcome").text
    assert "/kebijakan-privasi" in anon.get("/daftar").text
    rs = make_client()
    register(rs, "RS Privasi", "admin@privasi.test")
    assert 'href="/kebijakan-privasi"' in rs.get("/dasbor").text


def test_privacy_contact_is_configurable(make_client, monkeypatch):
    import dataclasses

    from app.config import get_settings
    from app.routes import auth

    custom = dataclasses.replace(get_settings(), privacy_contact="Unit Pelindungan Data Contoh")
    monkeypatch.setattr(auth, "get_settings", lambda: custom)
    assert "Unit Pelindungan Data Contoh" in make_client().get("/kebijakan-privasi").text


def test_new_patient_requires_consent_and_records_it(make_client):
    rs = make_client()
    register(rs, "RS Persetujuan", "admin@setuju.test")
    res = _new_patient(rs, "Tanpa Persetujuan")
    assert res.status_code == 400 and "Centang pernyataan" in res.text
    res = _new_patient(rs, "Wali Tanpa Nama", **{**CONSENT, "consent_by": "wali"})
    assert res.status_code == 400 and "nama wali" in res.text
    res = _new_patient(rs, "Pasien Setuju", **{**CONSENT, "consent_method": "tertulis", "consent_obtained_by": "Ners Uji"})
    assert res.status_code == 303
    with SessionLocal() as db:
        patient = db.scalar(select(Patient).where(Patient.name == "Pasien Setuju"))
        consent = patient.consent
        assert consent.method == "tertulis" and consent.obtained_by == "Ners Uji" and consent.policy_version == PRIVACY_VERSION
        assert consent.consented_at is not None and consent.recorded_by_id is not None
        log = db.scalar(select(AuditLog).where(AuditLog.patient_id == patient.id, AuditLog.action == "persetujuan_pasien"))
        assert log and "tertulis" in log.detail
    detail = rs.get(f"/pasien?id={patient.id}").text
    assert "Persetujuan data" in detail and "Ners Uji" in detail and "Belum dicatat" not in detail
    assert rs.get(f"/pasien/{patient.id}/kartu").status_code == 200


def test_legacy_patient_without_consent_is_blocked_until_recorded(make_client):
    rs = make_client()
    register(rs, "RS Pasien Lama", "admin@lama.test")
    assert _new_patient(rs, "Pasien Lama Uji", **CONSENT).status_code == 303
    with SessionLocal() as db:
        patient = db.scalar(select(Patient).where(Patient.name == "Pasien Lama Uji"))
        for consent in db.scalars(select(PatientConsent).where(PatientConsent.patient_id == patient.id)):
            db.delete(consent)   # meniru pasien yang didaftarkan sebelum fitur ini ada
        db.commit()
        pid = patient.id
    page = rs.get(f"/pasien?id={pid}")
    assert page.status_code == 200 and "Belum dicatat" in page.text and f"/pasien/{pid}/persetujuan" in page.text
    for url in (f"/pasien/{pid}/kartu", f"/pasien/{pid}/kartu.png", f"/pasien/{pid}/kirim-wa", f"/pasien/{pid}/qr.png",
                f"/pasien/{pid}/rujuk"):
        assert rs.get(url, follow_redirects=False).status_code == 403, url
    res = rs.post(f"/pasien/{pid}/rujuk", data={"csrf_token": token(rs, "/pasien"), "reason": "uji"}, follow_redirects=False)
    assert res.status_code == 403

    res = rs.post(f"/pasien/{pid}/persetujuan", data={"csrf_token": token(rs, "/pasien")}, follow_redirects=False)
    assert res.status_code == 303
    with SessionLocal() as db:
        assert db.scalar(select(PatientConsent).where(PatientConsent.patient_id == pid)) is None
    res = rs.post(f"/pasien/{pid}/persetujuan", data={"csrf_token": token(rs, "/pasien"), **CONSENT, "consent_by": "wali",
                                                      "guardian_name": "Ibu Wali"}, follow_redirects=False)
    assert res.status_code == 303
    with SessionLocal() as db:
        consent = db.scalar(select(PatientConsent).where(PatientConsent.patient_id == pid))
        assert consent.given_by == "wali" and consent.guardian_name == "Ibu Wali"
        assert db.scalar(select(AuditLog.id).where(AuditLog.patient_id == pid, AuditLog.action == "persetujuan_pasien"))
    assert rs.get(f"/pasien/{pid}/kartu").status_code == 200
    assert rs.get(f"/pasien/{pid}/rujuk").status_code == 200
