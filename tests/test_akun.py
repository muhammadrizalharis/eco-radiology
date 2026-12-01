"""Uji fitur akun & kepatuhan: kebijakan privasi, persetujuan pasien, verifikasi dua langkah, lupa kata sandi, dokumen fasilitas."""
import re

from conftest import CONSENT, csrf_of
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


# ---------- verifikasi dua langkah ----------

def test_totp_matches_rfc6238_vectors():
    from app import totp

    key = b"12345678901234567890"
    for at, expected in ((59, "94287082"), (1111111109, "07081804"), (1111111111, "14050471"), (1234567890, "89005924"),
                         (2000000000, "69279037"), (20000000000, "65353130")):
        assert totp.hotp(key, at // 30, 8) == expected
    secret = totp.new_secret()
    now = 1_700_000_000
    code = totp.totp(secret, now)
    step = totp.verify(secret, code, at=now)
    assert step == now // 30
    assert totp.verify(secret, code, at=now, last_step=step) is None  # tidak bisa diulang
    assert totp.verify(secret, code, at=now + 300) is None
    assert totp.verify(secret, "abc") is None
    uri = totp.provisioning_uri(secret, "a@b.test")
    assert uri.startswith("otpauth://totp/ECO-RADIOLOGY%3Aa%40b.test?") and f"secret={secret}" in uri


def _user(email):
    from app.models import User

    with SessionLocal() as db:
        return db.scalar(select(User).where(User.email == email))


def _enable_2fa(client, email):
    from app import totp

    res = client.post("/pengaturan/2fa/mulai", data={"csrf_token": token(client, "/pengaturan")}, follow_redirects=False)
    assert res.status_code == 303
    page = client.get("/pengaturan").text
    secret = _user(email).totp_secret
    assert secret and secret in page and "<svg" in page and _user(email).totp_enabled is False
    bad = client.post("/pengaturan/2fa/aktifkan", data={"csrf_token": token(client, "/pengaturan"), "code": "000000"}, follow_redirects=True)
    assert "Kode tidak cocok" in bad.text and _user(email).totp_enabled is False
    res = client.post("/pengaturan/2fa/aktifkan", data={"csrf_token": token(client, "/pengaturan"), "code": totp.totp(secret)})
    assert res.status_code == 200 and "hanya ditampilkan" in res.text
    codes = re.findall(r"<li>([a-z2-9]{5}-[a-z2-9]{5})</li>", res.text)
    assert len(codes) == 10
    assert "hanya ditampilkan" not in client.get("/pengaturan").text  # kode pemulihan tampil sekali saja
    return secret, codes


def _password_step(client, email, password="Rahasia123", door="/welcome"):
    res = client.post(door, data={"csrf_token": csrf_of(client.get(door).text), "email": email, "password": password},
                      follow_redirects=False)
    return res


def _code_step(client, code):
    return client.post("/masuk/verifikasi", data={"csrf_token": csrf_of(client.get("/masuk/verifikasi").text), "code": code},
                       follow_redirects=False)


def test_two_factor_enable_login_recovery_and_disable(make_client):
    from app import totp
    from app.models import RecoveryCode

    rs = make_client()
    register(rs, "RS Dua Langkah", "admin@duafa.test")
    secret, codes = _enable_2fa(rs, "admin@duafa.test")
    with SessionLocal() as db:
        stored = db.scalars(select(RecoveryCode.code_hash)).all()
        assert not set(codes) & set(stored)  # disimpan sebagai hash
        assert db.scalar(select(AuditLog).where(AuditLog.action == "2fa_aktif"))
    rs.get("/keluar")

    other = make_client()
    res = _password_step(other, "admin@duafa.test")
    assert res.status_code == 303 and res.headers["location"] == "/masuk/verifikasi"
    assert other.get("/dasbor", follow_redirects=False).status_code in (302, 303, 401)  # belum masuk
    assert _code_step(other, "123456").status_code == 401
    # kode yang sudah dipakai saat aktivasi tidak bisa dipakai lagi (langkah waktu sama)
    used_step = _user("admin@duafa.test").totp_last_step
    res = _code_step(other, totp.hotp(totp._key(secret), used_step))
    assert res.status_code == 401
    # kode langkah berikutnya diterima (masih dalam toleransi jendela)
    res = _code_step(other, totp.hotp(totp._key(secret), used_step + 1))
    assert res.status_code == 303 and res.headers["location"] == "/dasbor"
    assert other.get("/dasbor").status_code == 200
    other.get("/keluar")

    # kode pemulihan: sekali pakai
    third = make_client()
    _password_step(third, "admin@duafa.test")
    res = _code_step(third, codes[0].upper())
    assert res.status_code == 303
    assert "Sisa kode: 9" in third.get("/dasbor").text
    third.get("/keluar")
    fourth = make_client()
    _password_step(fourth, "admin@duafa.test")
    assert _code_step(fourth, codes[0]).status_code == 401
    assert _code_step(fourth, codes[1]).status_code == 303

    # nonaktifkan butuh sandi + kode
    res = fourth.post("/pengaturan/2fa/nonaktifkan", data={"csrf_token": token(fourth, "/pengaturan"), "password": "salah",
                                                           "code": codes[2]}, follow_redirects=True)
    assert "tidak cocok" in res.text and _user("admin@duafa.test").totp_enabled
    res = fourth.post("/pengaturan/2fa/nonaktifkan", data={"csrf_token": token(fourth, "/pengaturan"), "password": "Rahasia123",
                                                           "code": codes[2]}, follow_redirects=True)
    assert "dinonaktifkan" in res.text and not _user("admin@duafa.test").totp_enabled
    with SessionLocal() as db:
        assert db.scalar(select(AuditLog).where(AuditLog.action == "2fa_nonaktif"))
        assert db.scalar(select(AuditLog).where(AuditLog.action == "login", AuditLog.detail == "dengan kode pemulihan"))
    fourth.get("/keluar")
    fifth = make_client()
    assert _password_step(fifth, "admin@duafa.test").headers["location"] == "/dasbor"


def test_two_factor_attempts_are_rate_limited(make_client):
    rs = make_client()
    register(rs, "RS Batas Kode", "admin@bataskode.test")
    secret, _ = _enable_2fa(rs, "admin@bataskode.test")
    rs.get("/keluar")
    other = make_client()
    _password_step(other, "admin@bataskode.test")
    for _ in range(5):
        assert _code_step(other, "000000").status_code == 401
    from app import totp

    res = _code_step(other, totp.totp(secret, __import__("time").time() + 30))
    assert res.status_code == 429


def test_superadmin_can_reset_hospital_two_factor(make_client):
    from test_flow import login

    rs = make_client()
    register(rs, "RS Reset Dua", "admin@resetdua.test")
    _enable_2fa(rs, "admin@resetdua.test")
    target = _user("admin@resetdua.test")
    rs_other = make_client()
    res = rs_other.post(f"/admin/pengguna/{target.id}/reset-2fa", data={"csrf_token": token(rs_other, "/welcome")}, follow_redirects=False)
    assert res.status_code in (302, 303, 401, 403) and _user("admin@resetdua.test").totp_enabled
    admin = make_client()
    login(admin, "super@eco.test", "Super12345")
    page = admin.get(f"/admin/rs/{target.hospital_id}").text
    assert f"/admin/pengguna/{target.id}/reset-2fa" in page
    res = admin.post(f"/admin/pengguna/{target.id}/reset-2fa", data={"csrf_token": token(admin, f"/admin/rs/{target.hospital_id}")},
                     follow_redirects=False)
    assert res.status_code == 303 and not _user("admin@resetdua.test").totp_enabled
    with SessionLocal() as db:
        assert db.scalar(select(AuditLog).where(AuditLog.action == "reset_2fa", AuditLog.detail == "admin@resetdua.test"))
    admin.get("/keluar")  # Super Admin hanya boleh satu sesi; bebaskan untuk uji lain


def test_server_command_resets_two_factor(make_client):
    from app import akun

    rs = make_client()
    register(rs, "RS Perintah", "admin@perintah.test")
    _enable_2fa(rs, "admin@perintah.test")
    assert akun.main(["reset-2fa", "ADMIN@perintah.test"]) == 0
    assert not _user("admin@perintah.test").totp_enabled
    assert akun.main(["reset-2fa", "tidakada@perintah.test"]) == 1
    assert akun.main([]) == 2


# ---------- lupa kata sandi ----------

def _smtp(monkeypatch):
    """SMTP palsu: konfigurasi diisi, pengiriman ditangkap tanpa koneksi jaringan."""
    import dataclasses

    from app import mailer
    from app.config import get_settings

    configured = dataclasses.replace(get_settings(), smtp_host="smtp.contoh.test", smtp_from="noreply@contoh.test",
                                     smtp_user="u", smtp_password="p")
    monkeypatch.setattr(mailer, "get_settings", lambda: configured)
    sent, sessions = [], []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            sessions.append((host, port))

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def starttls(self, context=None):
            sessions.append("starttls")

        def login(self, user, password):
            sessions.append(("login", user))

        def send_message(self, message):
            sent.append(message)

    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(mailer, "_spawn", lambda target: target())
    return sent, sessions


def _ask_reset(client, email):
    return client.post("/lupa-sandi", data={"csrf_token": token(client, "/welcome"), "email": email})


def test_forgot_password_disabled_without_smtp(make_client):
    anon = make_client()
    login_page = anon.get("/welcome").text
    assert 'href="/lupa-sandi"' not in login_page and "Hubungi admin rumah sakit" in login_page
    assert "belum diaktifkan" in anon.get("/lupa-sandi").text
    assert _ask_reset(anon, "siapa@saja.test").status_code == 404


def test_forgot_password_flow_with_fake_smtp(make_client, monkeypatch):
    from app.models import PasswordReset

    rs = make_client()
    register(rs, "RS Lupa Sandi", "admin@lupa.test")
    sent, sessions = _smtp(monkeypatch)
    anon = make_client()
    assert 'href="/lupa-sandi"' in anon.get("/welcome").text

    unknown = _ask_reset(anon, "tidakada@lupa.test")
    known = _ask_reset(make_client(), "ADMIN@lupa.test")
    assert unknown.status_code == known.status_code == 200
    neutral = "Jika email tersebut terdaftar"
    assert neutral in unknown.text and neutral in known.text
    assert len(sent) == 1 and sent[0]["To"] == "admin@lupa.test"
    assert ("smtp.contoh.test", 587) in sessions and "starttls" in sessions
    body = sent[0].get_content()
    link_token = re.search(r"/reset-sandi/([A-Za-z0-9_-]+)", body).group(1)
    with SessionLocal() as db:
        stored = db.scalar(select(PasswordReset).where(PasswordReset.user.has(email="admin@lupa.test")))
        assert stored.token_hash != link_token and len(stored.token_hash) == 64

    form = anon.get(f"/reset-sandi/{link_token}")
    assert form.status_code == 200
    weak = anon.post(f"/reset-sandi/{link_token}", data={"csrf_token": csrf_of(form.text), "password": "pendek", "password2": "pendek"})
    assert weak.status_code == 400 and "minimal 8" in weak.text
    ok = anon.post(f"/reset-sandi/{link_token}", data={"csrf_token": csrf_of(form.text), "password": "SandiBaru99",
                                                       "password2": "SandiBaru99"}, follow_redirects=False)
    assert ok.status_code == 303
    # sesi lama di perangkat lain berakhir
    assert rs.get("/dasbor", follow_redirects=False).status_code in (302, 303)
    # tautan sekali pakai
    assert anon.get(f"/reset-sandi/{link_token}").status_code == 400
    with SessionLocal() as db:
        assert db.scalar(select(AuditLog).where(AuditLog.action == "reset_sandi", AuditLog.detail == "lewat email"))
    assert _password_step(make_client(), "admin@lupa.test", "Rahasia123").status_code == 401
    assert _password_step(make_client(), "admin@lupa.test", "SandiBaru99").status_code == 303


def test_reset_token_expires_and_is_replaced(make_client, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from app.models import PasswordReset

    register(make_client(), "RS Kedaluwarsa", "admin@kedaluwarsa.test")
    sent, _ = _smtp(monkeypatch)
    _ask_reset(make_client(), "admin@kedaluwarsa.test")
    _ask_reset(make_client(), "admin@kedaluwarsa.test")
    first, second = (re.search(r"/reset-sandi/(\S+)", m.get_content()).group(1) for m in sent)
    anon = make_client()
    assert anon.get(f"/reset-sandi/{first}").status_code == 400   # diganti tautan yang lebih baru
    assert anon.get(f"/reset-sandi/{second}").status_code == 200
    with SessionLocal() as db:
        for row in db.scalars(select(PasswordReset).where(PasswordReset.used_at.is_(None))):
            row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    assert anon.get(f"/reset-sandi/{second}").status_code == 400
    assert anon.get("/reset-sandi/asal-tebak").status_code == 400


def test_forgot_password_is_rate_limited(make_client, monkeypatch):
    sent, _ = _smtp(monkeypatch)
    client = make_client()
    codes = [_ask_reset(client, "batas@lupa.test").status_code for _ in range(6)]
    assert codes[:5] == [200] * 5 and codes[5] == 429
