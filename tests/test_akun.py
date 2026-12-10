"""Uji fitur akun & kepatuhan: kebijakan privasi, persetujuan pasien, verifikasi dua langkah, lupa kata sandi, dokumen fasilitas."""
import re

import pytest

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


def test_legacy_demo_patients_get_consent_at_startup(make_client, monkeypatch):
    """Pasien demo yang dibuat sebelum fitur persetujuan ada dilengkapi saat aplikasi mulai; pasien RS lain tidak disentuh."""
    from app import seed
    from app.models import Hospital, User

    demo, other = make_client(), make_client()
    register(demo, "RS Demo Persetujuan", "admin@demopersetujuan.test")
    register(other, "RS Bukan Demo Persetujuan", "admin@bukandemo.test")
    assert _new_patient(demo, "Pasien Demo Lama", **CONSENT).status_code == 303
    assert _new_patient(other, "Pasien RS Lain Lama", **CONSENT).status_code == 303
    with SessionLocal() as db:
        hospital = db.scalar(select(Hospital).where(Hospital.name == "RS Demo Persetujuan"))
        hospital.code = "RS-DEMOTST"
        ids = [db.scalar(select(Patient.id).where(Patient.name == name)) for name in ("Pasien Demo Lama", "Pasien RS Lain Lama")]
        for consent in db.scalars(select(PatientConsent).where(PatientConsent.patient_id.in_(ids))):
            db.delete(consent)   # meniru pasien yang dibuat sebelum fitur persetujuan ada
        db.commit()
    monkeypatch.setattr(seed, "DEMO_HOSPITALS", {"RS-DEMOTST": seed.DEMO_HOSPITALS["RS-DEMO01"]})
    try:
        for _ in range(2):   # idempoten: putaran kedua tidak menambah catatan
            with SessionLocal() as db:
                seed.complete_demo_identity(db)
        with SessionLocal() as db:
            demo_consents = db.scalars(select(PatientConsent).where(PatientConsent.patient_id == ids[0])).all()
            staff = db.scalar(select(User).where(User.email == "admin@demopersetujuan.test"))
            assert len(demo_consents) == 1 and demo_consents[0].recorded_by_id == staff.id
            assert demo_consents[0].policy_version == PRIVACY_VERSION and demo_consents[0].method == "tertulis"
            assert db.scalar(select(PatientConsent.id).where(PatientConsent.patient_id == ids[1])) is None
            assert db.get(Hospital, staff.hospital_id).is_test
            assert db.scalar(select(AuditLog.id).where(AuditLog.patient_id == ids[0], AuditLog.action == "persetujuan_pasien",
                                                       AuditLog.detail.contains("data demo")))
        assert demo.get(f"/pasien/{ids[0]}/kartu").status_code == 200
        assert demo.get(f"/pasien/{ids[0]}/rujuk").status_code == 200
    finally:
        with SessionLocal() as db:
            hospital = db.scalar(select(Hospital).where(Hospital.code == "RS-DEMOTST"))
            hospital.code, hospital.is_test = "RS-DMTST-X", False
            db.commit()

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
    from app import totp, twofa

    res = client.post("/pengaturan/2fa/mulai", data={"csrf_token": token(client, "/pengaturan")}, follow_redirects=False)
    assert res.status_code == 303
    page = client.get("/pengaturan").text
    stored = _user(email).totp_secret
    secret = twofa.secret_of(_user(email))
    assert stored.startswith(twofa.SEALED_PREFIX) and secret not in stored   # rahasia disimpan terenkripsi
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
    verify_page = other.get("/masuk/verifikasi").text
    assert "Kehilangan HP dan kode pemulihan" in verify_page and "mailto:muhammadrizalharis@if.unismuh.ac.id" in verify_page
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


def test_totp_secret_encrypted_at_rest_and_legacy_migrated(make_client):
    from app import totp, twofa
    from app.models import User

    rs = make_client()
    register(rs, "RS Rahasia Sandi", "admin@rahasiatotp.test")
    secret, _ = _enable_2fa(rs, "admin@rahasiatotp.test")
    rs.get("/keluar")
    # data lama: rahasia masih teks biasa → tetap bisa masuk, lalu otomatis dienkripsi
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == "admin@rahasiatotp.test"))
        user.totp_secret = secret
        db.commit()
        step = user.totp_last_step
    other = make_client()
    assert _password_step(other, "admin@rahasiatotp.test").headers["location"] == "/masuk/verifikasi"
    assert _code_step(other, totp.hotp(totp._key(secret), step + 1)).status_code == 303
    other.get("/keluar")
    stored = _user("admin@rahasiatotp.test").totp_secret
    assert stored.startswith(twofa.SEALED_PREFIX) and twofa.secret_of(_user("admin@rahasiatotp.test")) == secret
    # migrasi massal saat aplikasi mulai
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == "admin@rahasiatotp.test"))
        user.totp_secret = secret
        db.commit()
        assert twofa.seal_existing(db) >= 1
        assert twofa.seal_existing(db) == 0
        db.refresh(user)
        assert user.totp_secret.startswith(twofa.SEALED_PREFIX) and twofa.secret_of(user) == secret
        # rahasia terikat ke akunnya: disalin ke akun lain tidak dapat dibuka
        stranger = User(email="lain@rahasiatotp.test", totp_secret=user.totp_secret)
        with pytest.raises(twofa.SecretUnavailable):
            twofa.secret_of(stranger)


def test_totp_secret_without_storage_key(monkeypatch):
    from app import totp, twofa
    from app.models import User

    user = User(email="kunci@rahasiatotp.test", totp_enabled_at=None)
    secret = twofa.begin(user)
    sealed = user.totp_secret
    assert sealed.startswith(twofa.SEALED_PREFIX)
    monkeypatch.delenv("STORAGE_ENCRYPTION_KEY")
    with pytest.raises(twofa.SecretUnavailable):
        twofa.secret_of(user)
    user.totp_enabled_at = __import__("datetime").datetime.now()
    assert twofa.check(None, user, totp.totp(secret)) is None   # kunci hilang: kode ditolak, tidak galat 500
    # tanpa kunci sama sekali: rahasia baru tetap disimpan (teks biasa, dengan peringatan di log)
    plain = User(email="polos@rahasiatotp.test")
    secret = twofa.begin(plain)
    assert plain.totp_secret == secret and twofa.secret_of(plain) == secret


def test_admin_door_failures_are_limited_per_email_and_audited(make_client):
    from app.routes.auth import ADMIN_LOGIN_PATH

    client = make_client()
    for attempt in range(5):
        page = client.get(ADMIN_LOGIN_PATH)
        res = client.post(ADMIN_LOGIN_PATH, data={"csrf_token": csrf_of(page.text), "email": "tebak@pintuadmin.test",
                                                  "password": "salah"}, headers={"X-Forwarded-For": f"x.x.x.{attempt}"})
        assert res.status_code == 401
    # IP (X-Forwarded-For) berganti tetap terblokir: batas pintu admin dihitung per email
    page = client.get(ADMIN_LOGIN_PATH)
    res = client.post(ADMIN_LOGIN_PATH, data={"csrf_token": csrf_of(page.text), "email": "tebak@pintuadmin.test", "password": "salah"},
                      headers={"X-Forwarded-For": "x.x.x.99"})
    assert res.status_code == 429 and "15 menit" in res.text
    with SessionLocal() as db:
        rows = db.scalars(select(AuditLog).where(AuditLog.action == "login_admin_gagal",
                                                 AuditLog.detail == "email tebak@pintuadmin.test")).all()
    assert len(rows) == 5 and all(row.user_id is None for row in rows)
    # pintu RS tidak terpengaruh dan tidak dicatat sebagai percobaan Super Admin
    page = client.get("/welcome")
    assert client.post("/welcome", data={"csrf_token": csrf_of(page.text), "email": "tebak@pintuadmin.test",
                                         "password": "salah"}).status_code == 401
    with SessionLocal() as db:
        assert len(db.scalars(select(AuditLog).where(AuditLog.action == "login_admin_gagal",
                                                     AuditLog.detail == "email tebak@pintuadmin.test")).all()) == 5



def _fresh_login_form(client, email, password, ip):
    page = client.get("/welcome")
    return client.post("/welcome", data={"csrf_token": csrf_of(page.text), "email": email, "password": password},
                       headers={"X-Forwarded-For": ip}, follow_redirects=False)


def test_account_lock_spans_ips_warns_owner_and_spares_known_devices(make_client, monkeypatch):
    from app.models import Hospital, User
    from app.routes import auth

    sent = []
    monkeypatch.setattr(auth.mailer, "send", lambda to, subject, body: sent.append((to, subject, body)) or True)
    owner = make_client()
    register(owner, "RS Uji Kunci Akun", "admin@kunciakun.test")
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == "admin@kunciakun.test"))
        db.get(Hospital, user.hospital_id).status = "active"
        user.session_token = None
        db.commit()
    owner.cookies.clear()
    assert _fresh_login_form(owner, "admin@kunciakun.test", "Rahasia123", "x.x.1.1").status_code == 303
    assert owner.cookies.get(auth.DEVICE_COOKIE)        # perangkat ini kini dikenal untuk akun tersebut

    def end_sessions():
        with SessionLocal() as db:
            db.scalar(select(User).where(User.email == "admin@kunciakun.test")).session_token = None
            db.commit()
    end_sessions()

    # Penyerang menebak dari 20 alamat berbeda: batas per IP+email tidak pernah tercapai, batas per akun yang menahan
    attacker = make_client()
    for attempt in range(auth.account_login_limiter.limit):
        assert _fresh_login_form(attacker, "admin@kunciakun.test", "Tebakan123", f"x.x.2.{attempt}").status_code == 401
    locked = _fresh_login_form(attacker, "admin@kunciakun.test", "Rahasia123", "x.x.2.250")
    assert locked.status_code == 429 and "dikunci sementara" in locked.text       # sandi benar pun ditahan di perangkat baru
    assert len(sent) == 1 and sent[0][0] == "admin@kunciakun.test" and "20 percobaan" in sent[0][2]
    with SessionLocal() as db:
        assert len(db.scalars(select(AuditLog).where(AuditLog.action == "login_akun_dikunci",
                                                     AuditLog.detail == "email admin@kunciakun.test")).all()) == 1

    # Pemilik di perangkat yang dikenal tetap bisa masuk, dan keberhasilannya membuka kunci akun
    assert _fresh_login_form(owner, "admin@kunciakun.test", "Rahasia123", "x.x.1.1").status_code == 303
    end_sessions()
    assert _fresh_login_form(attacker, "admin@kunciakun.test", "Rahasia123", "x.x.2.251").status_code == 303
    assert attacker.cookies.get(auth.DEVICE_COOKIE) and len(sent) == 1

    # Email yang tidak terdaftar dikunci dengan pesan yang sama (tidak membocorkan keberadaan akun) tanpa email
    for attempt in range(auth.account_login_limiter.limit):
        _fresh_login_form(attacker, "hantu@kunciakun.test", "Tebakan123", f"x.x.3.{attempt}")
    ghost = _fresh_login_form(attacker, "hantu@kunciakun.test", "Tebakan123", "x.x.3.250")
    assert ghost.status_code == 429 and "dikunci sementara" in ghost.text and len(sent) == 1


def test_login_failures_are_limited_per_address_across_accounts(make_client):
    from app.routes import auth

    client = make_client()
    for n in range(auth.login_ip_limiter.limit):
        assert _fresh_login_form(client, f"daftar{n}@bocor.test", "Bocor123", "x.x.4.4").status_code == 401
    res = _fresh_login_form(client, "lagi@bocor.test", "Bocor123", "x.x.4.4")
    assert res.status_code == 429 and "dari jaringan ini" in res.text
    assert _fresh_login_form(client, "lagi@bocor.test", "Bocor123", "x.x.4.5").status_code == 401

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
    monkeypatch.setattr(mailer, "RESERVED_SUFFIXES", ())   # alamat uji .test boleh "terkirim" ke SMTP palsu ini
    return sent, sessions


def _ask_reset(client, email):
    return client.post("/lupa-sandi", data={"csrf_token": token(client, "/welcome"), "email": email})


def test_forgot_password_disabled_without_smtp(make_client):
    anon = make_client()
    login_page = anon.get("/welcome").text
    assert 'href="/lupa-sandi"' not in login_page and "Hubungi admin rumah sakit" in login_page
    assert "mailto:muhammadrizalharis@if.unismuh.ac.id" in login_page
    forgot = anon.get("/lupa-sandi").text
    assert "belum diaktifkan" in forgot and "informatika.ft.unismuh.ac.id" in forgot
    assert "mailto:muhammadrizalharis@if.unismuh.ac.id" in anon.get("/kebijakan-privasi").text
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


# ---------- dokumen izin & akreditasi ----------

def _register_raw(client, name, email, files, **changes):
    from conftest import registration_form

    form = registration_form(name, email, "Rahasia123", **changes)
    return client.post("/daftar", data={"csrf_token": token(client, "/daftar"), **form}, files=files, follow_redirects=False)


def test_registration_requires_valid_documents(make_client):
    from conftest import TINY_PDF, registration_files

    from app.models import Hospital

    client = make_client()
    page = client.get("/daftar").text
    assert 'enctype="multipart/form-data"' in page and 'name="license_file"' in page and 'name="accreditation_file"' in page
    res = _register_raw(client, "RS Tanpa Dokumen", "admin@tanpadok.test", {})
    assert res.status_code == 400 and "Unggah izin operasional" in res.text and "Unggah sertifikat akreditasi" in res.text
    fake = {"license_file": ("izin.pdf", b"MZ\x90\x00 bukan pdf", "application/pdf"),
            "accreditation_file": ("besar.pdf", b"%PDF-" + b"0" * (5 * 1024 * 1024), "application/pdf")}
    res = _register_raw(client, "RS Dokumen Palsu", "admin@palsu.test", fake)
    assert res.status_code == 400 and "Hanya berkas PDF, JPG, atau PNG" in res.text and "maksimal 5 MB" in res.text
    # belum terakreditasi: sertifikat tidak wajib
    only_license = {"license_file": ("izin.pdf", TINY_PDF, "application/pdf")}
    res = _register_raw(client, "RS Belum Akreditasi", "admin@belumakr.test", only_license, accreditation_status="belum")
    assert res.status_code == 303, res.text[:600]
    with SessionLocal() as db:
        assert db.scalar(select(Hospital.id).where(Hospital.name.in_(["RS Tanpa Dokumen", "RS Dokumen Palsu"]))) is None
    assert registration_files()  # dipakai helper pendaftaran lain


def test_documents_visible_only_to_superadmin_and_own_admin(make_client):
    from conftest import TINY_PDF, TINY_PNG
    from test_flow import login

    from app.models import HospitalDocument, User
    from app.storage import get_storage

    rs = make_client()
    register(rs, "RS Dokumen", "admin@dokumen.test")
    hospital_id = _user("admin@dokumen.test").hospital_id
    with SessionLocal() as db:
        docs = db.scalars(select(HospitalDocument).where(HospitalDocument.hospital_id == hospital_id)).all()
        assert {d.kind for d in docs} == {"izin", "akreditasi"}
        izin = next(d for d in docs if d.kind == "izin")
        assert izin.object_key.startswith(f"hospital-docs/{hospital_id}/") and len(izin.object_key.rsplit("/", 1)[1]) >= 30
        assert izin.filename == "izin operasional.pdf" and izin.content_type == "application/pdf" and izin.size == len(TINY_PDF)
        assert get_storage().get_bytes(izin.object_key) == TINY_PDF

    # admin RS melihat & mengunggah ulang di Pengaturan
    page = rs.get("/pengaturan?tab=rs").text
    assert f"/pengaturan/rs/dokumen/{izin.id}" in page
    own = rs.get(f"/pengaturan/rs/dokumen/{izin.id}")
    assert own.status_code == 200 and own.content == TINY_PDF and own.headers["cache-control"].startswith("no-store")
    bad = rs.post("/pengaturan/rs/dokumen", data={"csrf_token": token(rs, "/pengaturan?tab=rs"), "kind": "izin"},
                  files={"file": ("x.png", b"GIF89a", "image/png")}, follow_redirects=True)
    assert "Hanya berkas PDF, JPG, atau PNG" in bad.text
    res = rs.post("/pengaturan/rs/dokumen", data={"csrf_token": token(rs, "/pengaturan?tab=rs"), "kind": "izin"},
                  files={"file": ("izin baru.png", TINY_PNG, "image/png")}, follow_redirects=True)
    assert "Izin operasional diunggah" in res.text and "versi lama" in res.text

    # dokter RS yang sama, RS lain, dan anonim tidak bisa mengunduh
    rs.post("/pengaturan/pengguna", data={"csrf_token": token(rs, "/pengaturan?tab=pengguna"), "name": "dr. Dok",
                                         "email": "dokter@dokumen.test", "role": "dokter", "password": "Dokter123"})
    doctor = make_client()
    login(doctor, "dokter@dokumen.test", "Dokter123")
    assert doctor.get(f"/pengaturan/rs/dokumen/{izin.id}").status_code == 403
    other = make_client()
    register(other, "RS Lain Dokumen", "admin@laindok.test")
    assert other.get(f"/pengaturan/rs/dokumen/{izin.id}").status_code == 404
    assert other.get(f"/admin/rs/{hospital_id}/dokumen/{izin.id}").status_code in (302, 303, 403)
    anon = make_client()
    assert anon.get(f"/admin/rs/{hospital_id}/dokumen/{izin.id}", follow_redirects=False).status_code in (302, 303, 401, 403)
    assert anon.get(f"/pengaturan/rs/dokumen/{izin.id}", follow_redirects=False).status_code in (302, 303, 401, 403)

    # Super Admin melihat di halaman verifikasi; unduhan tercatat di audit log
    admin = make_client()
    login(admin, "super@eco.test", "Super12345")
    page = admin.get(f"/admin/rs/{hospital_id}").text
    assert f"/admin/rs/{hospital_id}/dokumen/{izin.id}" in page and "Dokumen yang diunggah" in page
    got = admin.get(f"/admin/rs/{hospital_id}/dokumen/{izin.id}")
    assert got.status_code == 200 and got.content == TINY_PDF
    with SessionLocal() as db:
        other_hospital = db.scalar(select(User.hospital_id).where(User.email == "admin@laindok.test"))
        assert db.scalar(select(AuditLog).where(AuditLog.action == "lihat_dokumen_rs", AuditLog.hospital_id == hospital_id))
        assert db.scalar(select(AuditLog).where(AuditLog.action == "unggah_dokumen_rs", AuditLog.hospital_id == hospital_id))
    assert admin.get(f"/admin/rs/{other_hospital}/dokumen/{izin.id}").status_code == 404
    admin.get("/keluar")


def test_no_email_to_reserved_domains_or_test_hospital_accounts(make_client, monkeypatch):
    from app import mailer
    from app.models import Hospital, User

    assert not any(mailer.deliverable(a) for a in ("a@rs.test", "b@contoh.example", "c@x.invalid", "d@example.com", "e@host.localhost"))
    assert mailer.deliverable("admin@rsud-labuang-baji.id") and mailer.deliverable("dokter@gmail.com")

    register(make_client(), "RS Uji Tanpa Email", "admin@tanpa-email.test")
    sent, _ = _smtp(monkeypatch)
    with SessionLocal() as db:
        hospital = db.scalar(select(User).where(User.email == "admin@tanpa-email.test")).hospital
        hospital.is_test = True
        db.commit()
    res = _ask_reset(make_client(), "admin@tanpa-email.test")
    assert res.status_code == 200 and "Jika email tersebut terdaftar" in res.text and sent == []
    with SessionLocal() as db:
        db.query(Hospital).filter(Hospital.name == "RS Uji Tanpa Email").update({"is_test": False})
        db.commit()
    _ask_reset(make_client(), "admin@tanpa-email.test")
    assert len(sent) == 1

    # Rujukan antar-RS uji tidak memicu email ke siapa pun
    from types import SimpleNamespace

    from app.routes import referrals
    test_rs = SimpleNamespace(is_test=True, name="RS Uji", email="info@rs-uji.id")
    calls = []
    monkeypatch.setattr(referrals.mailer, "send", lambda *a: calls.append(a))
    referrals._notify_new_referral(None, SimpleNamespace(to_hospital=test_rs, from_hospital=test_rs))
    referrals._notify_referral_answered(SimpleNamespace(to_hospital=test_rs, from_hospital=test_rs, status="diterima"))
    assert calls == []
