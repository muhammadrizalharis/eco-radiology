"""Pendaftaran fasilitas dengan identitas resmi lengkap, profil fasilitas, dan halaman verifikasi Super Admin."""
from datetime import date, timedelta

from conftest import csrf_of, registration_files, registration_form
from sqlalchemy import select

from app import facility
from app.db import SessionLocal
from app.models import AuditLog, Hospital, User
from app.routes.auth import ADMIN_LOGIN_PATH

TODAY = date(2026, 11, 29)


def valid(**changes) -> dict:
    form = registration_form("RSUD Uji Validasi", "admin@validasi.test", "Validasi123")
    form["accreditation_valid_until"] = (TODAY + timedelta(days=400)).isoformat()
    form.update(changes)
    return form


def errors_of(**changes) -> dict:
    return facility.validate_facility(valid(**changes), today=TODAY)[1]


def test_valid_submission_is_normalised():
    clean, errors = facility.validate_facility(valid(registry_code="73-71-900", nib="1234 5678 90123", phone="(0411) 000-001",
                                                     pic_phone="+62 812-3456-7890", email=" Info@RS-Uji.Test ", website="rs-uji.test/profil",
                                                     postal_code="90 245"), today=TODAY)
    assert errors == {}
    assert clean["registry_code"] == "7371900" and clean["nib"] == "1234567890123"
    assert clean["phone"] == "0411000001" and clean["pic_phone"] == "081234567890"
    assert clean["email"] == "info@rs-uji.test" and clean["website"] == "https://rs-uji.test/profil"
    assert clean["postal_code"] == "90245" and clean["city"] == "Kota Makassar" and clean["province"] == "Sulawesi Selatan"
    assert clean["accreditation_valid_until"] == TODAY + timedelta(days=400) and clean["license_valid_until"] is None


def test_hospital_code_and_licence_rules():
    for code in ("", "737102", "73719001", "73710AB", "7371.02"):
        assert "registry_code" in errors_of(registry_code=code), code
    assert "17 digit" in errors_of(nib="12345678901230001")["nib"]
    assert "13 digit" in errors_of(nib="123456789012")["nib"]
    assert "nib" in errors_of(nib="12345678A0123")
    # NIB boleh kosong hanya untuk fasilitas milik pemerintah
    assert "nib" not in errors_of(nib="", ownership="Pemerintah Provinsi")
    assert "nib" in errors_of(nib="", ownership="Perusahaan swasta")
    assert "nib" not in errors_of(nib="1234567890123", ownership="Perusahaan swasta")
    assert "license_number" in errors_of(license_number="12")
    assert "license_valid_until" in errors_of(license_valid_until="2206-01-01")
    for field in ("service_type", "hospital_class", "ownership", "kind"):
        assert field in errors_of(**{field: "tidak ada"}), field
    assert "specialty" in errors_of(service_type="Rumah Sakit Khusus", specialty="")
    assert errors_of(service_type="Rumah Sakit Khusus", specialty="Ibu dan Anak") == {}


def test_accreditation_rules():
    assert errors_of(accreditation_status="belum", accreditation_body="", accreditation_level="", accreditation_number="",
                     accreditation_valid_until="") == {}
    clean, _ = facility.validate_facility(valid(accreditation_status="proses"), today=TODAY)
    assert clean["accreditation_body"] == "" and clean["accreditation_valid_until"] is None
    assert "accreditation_status" in errors_of(accreditation_status="")
    assert "accreditation_body" in errors_of(accreditation_body="")
    assert "accreditation_body_other" in errors_of(accreditation_body="Lainnya", accreditation_body_other="")
    clean, errors = facility.validate_facility(valid(accreditation_body="Lainnya", accreditation_body_other="Joint Commission International"), today=TODAY)
    assert errors == {} and clean["accreditation_body"] == "Joint Commission International"
    assert "accreditation_level" in errors_of(accreditation_level="Bintang Lima")
    assert "accreditation_number" in errors_of(accreditation_number="")
    assert "lewat" in errors_of(accreditation_valid_until=(TODAY - timedelta(days=1)).isoformat())["accreditation_valid_until"]
    assert "empat tahun" in errors_of(accreditation_valid_until=(TODAY + timedelta(days=366 * 6)).isoformat())["accreditation_valid_until"]
    assert "accreditation_valid_until" in errors_of(accreditation_valid_until="31-12-2027")
    # Seluruh lembaga pada Kepmenkes 321/2026 diterima
    assert len(facility.HOSPITAL_ACCREDITATION_BODIES) == 8
    for body in facility.HOSPITAL_ACCREDITATION_BODIES:
        assert errors_of(accreditation_body=body) == {}, body


def test_address_and_contact_rules():
    assert "tidak berada di" in errors_of(province_code="73", regency_code="3171")["regency_code"]
    assert "province_code" in errors_of(province_code="99")
    assert "regency_code" in errors_of(regency_code="")
    for postal in ("9024", "902455", "9024A", ""):
        assert "postal_code" in errors_of(postal_code=postal), postal
    for phone in ("000001", "0411", "abc", "0011000001"):
        assert "phone" in errors_of(phone=phone), phone
    for phone in ("0411-000001", "(021) 0000-0001", "+62 411 000001", "1500000", "081234567890"):
        assert "phone" not in errors_of(phone=phone), phone
    for phone in ("0411000001", "0812345", "8123456789"):
        assert "pic_phone" in errors_of(pic_phone=phone), phone
    for email in ("info@rs", "info rs@x.id", "@x.id", ""):
        assert "email" in errors_of(email=email), email
    assert "website" in errors_of(website="situs kami")
    for field in ("address", "village", "district", "director_name", "pic_name", "pic_position", "name"):
        assert field in errors_of(**{field: "x"}), field
    regions = facility.regions()
    assert len(regions["provinces"]) == 38 and len(regions["regencies"]) == 514


def test_non_hospital_facility_has_lighter_identity_rules():
    clinic = dict(kind="Klinik", registry_code="", service_type="", hospital_class="", ownership="Perorangan", nib="1234567890123",
                  accreditation_body="", accreditation_body_other="LASKESI")
    clean, errors = facility.validate_facility(valid(**clinic), today=TODAY)
    assert errors == {}
    assert clean["registry_code"] == "" and clean["hospital_class"] == "" and clean["accreditation_body"] == "LASKESI"
    assert "accreditation_body_other" in errors_of(**{**clinic, "accreditation_body_other": ""})


def _post_registration(client, files=None, **changes):
    files = registration_files() if files is None else files
    page = client.get("/daftar")
    form = registration_form(changes.pop("name", "RS Uji Daftar"), changes.pop("admin_email", "admin@daftar.test"), "Daftar12345")
    form.update(changes)
    return client.post("/daftar", data={"csrf_token": csrf_of(page.text), **form}, files=files, follow_redirects=False)


def test_registration_rejects_incomplete_data_and_explains_each_field(make_client):
    client = make_client()
    page = client.get("/daftar")
    assert page.status_code == 200
    for label in ("Kode Rumah Sakit", "Nomor Induk Berusaha", "Lembaga akreditasi", "Kelas rumah sakit", "Kode pos", "Kota Makassar"):
        assert label in page.text, label
    res = _post_registration(client, registry_code="12345", postal_code="12", accreditation_body="", pic_phone="123", agree="",
                             admin_email="admin@tolak.test")
    assert res.status_code == 400
    for message in ("tepat 7 digit", "Kode pos terdiri dari 5 digit", "Pilih lembaga akreditasi", "nomor HP/WhatsApp", "Centang pernyataan",
                    "5 isian perlu diperbaiki"):
        assert message in res.text, message
    # Isian yang sudah benar tidak hilang, kata sandi tidak dikembalikan ke halaman
    assert 'value="RS Uji Daftar"' in res.text and "Daftar12345" not in res.text
    with SessionLocal() as db:
        assert db.scalar(select(User.id).where(User.email == "admin@tolak.test")) is None
        assert db.scalar(select(Hospital.id).where(Hospital.name == "RS Uji Daftar")) is None


def test_registration_stores_identity_and_rejects_duplicate_hospital_code(make_client):
    first, second = make_client(), make_client()
    res = _post_registration(first, name="RS Uji Identitas", admin_email="admin@identitas.test", registry_code="7371555",
                             nib="1234567890123", phone="(0411) 000-001")
    assert res.status_code == 303, res.text[:400]
    with SessionLocal() as db:
        hospital = db.scalar(select(Hospital).where(Hospital.registry_code == "7371555"))
        assert hospital.name == "RS Uji Identitas" and hospital.hospital_class == "C" and hospital.nib == "1234567890123"
        assert hospital.city == "Kota Makassar" and hospital.province == "Sulawesi Selatan" and hospital.phone == "0411000001"
        assert hospital.accreditation_body == "KARS" and hospital.accreditation_valid_until > date.today()
        assert hospital.pic_phone == "081234567890" and hospital.profile_updated_at is not None
        admin = db.scalar(select(User).where(User.email == "admin@identitas.test"))
        assert admin.hospital_id == hospital.id and admin.role == "admin" and admin.name == "Admin RS Uji Identitas"
    res = _post_registration(second, name="RS Peniru", admin_email="admin@peniru.test", registry_code="7371555")
    assert res.status_code == 400 and "sudah terdaftar di ECO-RADIOLOGY" in res.text
    with SessionLocal() as db:
        assert db.scalar(select(Hospital.id).where(Hospital.name == "RS Peniru")) is None


def test_profile_locks_identity_fields_for_hospital_admin(make_client):
    admin, superadmin = make_client(), make_client()
    assert _post_registration(admin, name="RS Uji Profil", admin_email="admin@profil.test", registry_code="7371556").status_code == 303
    page = admin.get("/pengaturan?tab=rs")
    assert page.status_code == 200 and "hanya dapat diubah admin platform" in page.text
    form = registration_form("RS Ganti Nama", "x@x.test", "x")
    form.update(registry_code="7371999", ownership="Perusahaan swasta", accreditation_level="Utama", director_name="dr. Direktur Baru")
    res = admin.post("/pengaturan/rs", data={"csrf_token": csrf_of(page.text), **form}, follow_redirects=False)
    assert res.status_code == 303, res.text[:400]
    with SessionLocal() as db:
        hospital = db.scalar(select(Hospital).where(Hospital.registry_code == "7371556"))
        assert hospital.name == "RS Uji Profil" and hospital.ownership == "Pemerintah Kota"   # terkunci
        assert hospital.accreditation_level == "Utama" and hospital.director_name == "dr. Direktur Baru"
        entry = db.scalar(select(AuditLog).where(AuditLog.action == "ubah_profil_rs", AuditLog.hospital_id == hospital.id))
        assert "accreditation_level" in entry.detail and "director_name" in entry.detail and "name" not in entry.detail.split(": ")[1].split(", ")
        hospital_id = hospital.id
    # Isian yang salah ditolak dan tidak tersimpan
    page = admin.get("/pengaturan?tab=rs")
    res = admin.post("/pengaturan/rs", data={"csrf_token": csrf_of(page.text), **{**form, "postal_code": "1"}}, follow_redirects=False)
    assert res.status_code == 400 and "Kode pos terdiri dari 5 digit" in res.text
    # Super Admin (Mode RS) boleh mengubah isian yang terkunci
    page = superadmin.get(ADMIN_LOGIN_PATH)
    superadmin.post(ADMIN_LOGIN_PATH, data={"csrf_token": csrf_of(page.text), "email": "super@eco.test", "password": "Super12345"})
    csrf = csrf_of(superadmin.get("/admin").text)
    assert superadmin.post("/admin/mode-rs", data={"csrf_token": csrf, "hospital_id": str(hospital_id)}, follow_redirects=False).status_code == 303
    page = superadmin.get("/pengaturan?tab=rs")
    assert "hanya dapat diubah admin platform" not in page.text
    # Kepemilikan non-pemerintah mewajibkan NIB
    res = superadmin.post("/pengaturan/rs", data={"csrf_token": csrf_of(page.text), **form}, follow_redirects=False)
    assert res.status_code == 400 and "NIB wajib diisi untuk fasilitas non-pemerintah" in res.text
    form.update(name="RS Uji Profil Baru", registry_code="7371557", nib="1234567890123")
    res = superadmin.post("/pengaturan/rs", data={"csrf_token": csrf_of(res.text), **form}, follow_redirects=False)
    assert res.status_code == 303, res.text[:400]
    superadmin.get("/keluar")
    with SessionLocal() as db:
        hospital = db.get(Hospital, hospital_id)
        assert hospital.name == "RS Uji Profil Baru" and hospital.registry_code == "7371557" and hospital.ownership == "Perusahaan swasta"


def test_superadmin_verification_page_and_activation(make_client, monkeypatch):
    from app import config
    from app.routes import auth

    base = config.get_settings()
    monkeypatch.setattr(auth, "get_settings", lambda: type(base)(**{**base.__dict__, "rs_auto_approve": False}))
    applicant, superadmin = make_client(), make_client()
    res = _post_registration(applicant, name="RSUD Uji Verifikasi", admin_email="admin@verifikasi.test", registry_code="7371558",
                             email="rsud.uji@gmail.com")
    assert res.status_code == 303 and res.headers["location"] == "/welcome"
    with SessionLocal() as db:
        hospital = db.scalar(select(Hospital).where(Hospital.registry_code == "7371558"))
        assert hospital.status == "pending" and hospital.verified_at is None
        hospital_id = hospital.id
    # Akun yang belum diverifikasi tidak bisa masuk
    page = applicant.get("/welcome")
    res = applicant.post("/welcome", data={"csrf_token": csrf_of(page.text), "email": "admin@verifikasi.test", "password": "Daftar12345"},
                         follow_redirects=False)
    assert res.status_code != 303 or res.headers["location"] != "/dasbor"
    assert applicant.get(f"/admin/rs/{hospital_id}", follow_redirects=False).status_code in {302, 303, 403}

    page = superadmin.get(ADMIN_LOGIN_PATH)
    superadmin.post(ADMIN_LOGIN_PATH, data={"csrf_token": csrf_of(page.text), "email": "super@eco.test", "password": "Super12345"})
    listing = superadmin.get("/admin?status=pending")
    assert "RSUD Uji Verifikasi" in listing.text and "7371558" in listing.text and f"/admin/rs/{hospital_id}" in listing.text
    detail = superadmin.get(f"/admin/rs/{hospital_id}")
    assert detail.status_code == 200
    for text in ("7371558", "KARS — Komisi Akreditasi Rumah Sakit", "Paripurna", "503/IZIN-RS/UJI/2026", "Kota Makassar", "Sulawesi Selatan",
                 "dr. Direktur Uji", "081234567890", "https://sirs.kemkes.go.id/fo/home/profile_rs/7371558",
                 "Awalan Kode RS (7371) sama dengan kode BPS Kota Makassar", "layanan email umum", "NIB tidak diisi"):
        assert text in detail.text, text
    res = superadmin.post(f"/admin/rs/{hospital_id}/status", data={"csrf_token": csrf_of(detail.text), "status": "active",
                                                                    "note": "Dicocokkan dengan RS Online.", "next": f"/admin/rs/{hospital_id}"},
                          follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"] == f"/admin/rs/{hospital_id}"
    with SessionLocal() as db:
        hospital = db.get(Hospital, hospital_id)
        assert hospital.status == "active" and hospital.verified_at is not None and hospital.verified_by
        assert hospital.verification_note == "Dicocokkan dengan RS Online."
    assert "Dicocokkan dengan RS Online." in superadmin.get(f"/admin/rs/{hospital_id}").text
    # Pengalihan setelah aksi hanya ke halaman verifikasi atau daftar RS
    res = superadmin.post(f"/admin/rs/{hospital_id}/status", data={"csrf_token": csrf_of(detail.text), "status": "active", "next": "//jahat.test"},
                          follow_redirects=False)
    assert res.headers["location"] == "/admin"
    superadmin.get("/keluar")
    # Setelah diaktifkan, admin fasilitas bisa masuk
    page = applicant.get("/welcome")
    res = applicant.post("/welcome", data={"csrf_token": csrf_of(page.text), "email": "admin@verifikasi.test", "password": "Daftar12345"},
                         follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"] == "/dasbor"


def test_legacy_hospital_without_identity_is_flagged(make_client):
    with SessionLocal() as db:
        legacy = Hospital(name="RS Data Lama", code="RS-LAMA01", kind="Rumah Sakit", city="Makassar", status="suspended")
        db.add(legacy)
        db.commit()
        notes = facility.verification_notes(legacy)
        assert len(notes) == 1 and notes[0][0] == "warn" and "sebelum formulir identitas lengkap" in notes[0][1]
        assert facility.sirs_url(legacy) is None and not facility.is_complete(legacy)
        assert facility.locked_fields(legacy, superadmin=False) == ["name", "kind"]


def test_verification_notes_flag_inconsistencies():
    class Stub:
        kind, registry_code, regency_code, city, nib = "Rumah Sakit", "6473999", "6571", "Kota Tarakan", "1234567890123"
        license_number, province_code, accreditation_status = "IZIN/1", "65", "terakreditasi"
        license_valid_until, accreditation_valid_until = TODAY - timedelta(days=3), TODAY + timedelta(days=30)
        accreditation_body, accreditation_level, phone, email = "LARS", "Dasar", "081234567890", "info@rsud-contoh.go.id"

    notes = dict((text.split(" ")[0] + " " + text.split(" ")[1], level) for level, text in facility.verification_notes(Stub, today=TODAY))
    texts = " | ".join(text for _, text in facility.verification_notes(Stub, today=TODAY))
    assert "berbeda dari kode BPS Kota Tarakan (6571)" in texts and "daerah pemekaran" in texts   # kode lama Kaltim, bukan kesalahan
    assert "Masa berlaku izin yang diisi sudah lewat" in texts and "berakhir dalam waktu dekat" in texts
    assert "tidak ada dalam daftar Kepmenkes 321/2026" in texts and "skema akreditasi sebelumnya" in texts and "nomor seluler" in texts
    assert notes

    Stub.registry_code = "9999999"
    assert any("data uji RS Online" in text for _, text in facility.verification_notes(Stub, today=TODAY))
    Stub.registry_code = "0000001"
    assert any("bukan kode provinsi yang dikenal" in text for _, text in facility.verification_notes(Stub, today=TODAY))


def test_superadmin_page_reports_backup_status(make_client):
    from datetime import datetime, timezone

    superadmin = make_client()
    page = superadmin.get(ADMIN_LOGIN_PATH)
    superadmin.post(ADMIN_LOGIN_PATH, data={"csrf_token": csrf_of(page.text), "email": "super@eco.test", "password": "Super12345"})
    try:
        with SessionLocal() as db:
            db.query(AuditLog).filter(AuditLog.action == "cadangan").delete()
            db.commit()
        page = superadmin.get("/admin")
        assert page.status_code == 200 and "belum pernah tercatat" in page.text
        with SessionLocal() as db:
            db.add(AuditLog(action="cadangan", detail="Cadangan ke eco-cadangan berhasil: basis data 13 tabel; 374 objek, 17286624 byte"))
            db.commit()
        page = superadmin.get("/admin")
        assert "Cadangan terakhir" in page.text and "basis data 13 tabel; 374 objek" in page.text and "lebih dari dua hari" not in page.text
        with SessionLocal() as db:
            entry = db.scalar(select(AuditLog).where(AuditLog.action == "cadangan"))
            entry.created_at = datetime.now(timezone.utc) - timedelta(hours=60)
            db.commit()
        page = superadmin.get("/admin")
        assert page.status_code == 200 and "lebih dari dua hari lalu" in page.text
    finally:
        superadmin.get("/keluar")
