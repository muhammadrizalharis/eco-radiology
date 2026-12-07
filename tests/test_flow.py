"""Uji end-to-end alur ECO-RADIOLOGY: RS → pasien → unggah CT → AI → dokter → barcode → rujukan → portal pasien."""
import re
from datetime import date

from conftest import CONSENT, SAMPLES, csrf_of, registration_files, registration_form
from sqlalchemy import select

from app.db import SessionLocal
from app.models import AIResult, Patient, Study
from app.routes.auth import ADMIN_LOGIN_PATH as ADMIN_DOOR
from app.worker import run_pending


def register(client, name, email, password="Rahasia123"):
    page = client.get("/daftar")
    res = client.post("/daftar", data={"csrf_token": csrf_of(page.text), **registration_form(name, email, password)},
                      files=registration_files(), follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"] == "/dasbor", res.text[:500]


def login(client, email, password, path=None):
    path = path or (ADMIN_DOOR if email == "super@eco.test" else "/welcome")
    page = client.get(path)
    res = client.post(path, data={"csrf_token": csrf_of(page.text), "email": email, "password": password}, follow_redirects=False)
    assert res.status_code == 303, res.text[:300]


def token(client, url="/dasbor"):
    return csrf_of(client.get(url).text)


def test_full_referral_flow(make_client, monkeypatch):
    from app.routes import referrals

    mails = []
    monkeypatch.setattr(referrals.mailer, "send", lambda to, subject, body: mails.append((to, subject, body)) or True)
    rs_a, rs_b, rs_c, dokter_a, anon = (make_client() for _ in range(5))
    register(rs_a, "RSUD Uji Asal", "admin@asal.test")
    register(rs_b, "RS Uji Pemindai", "admin@pindai.test")
    register(rs_c, "RS Uji Rujukan", "admin@rujukan.test")

    # Admin RS A menambah akun dokter
    csrf = token(rs_a, "/pengaturan?tab=pengguna")
    res = rs_a.post("/pengaturan/pengguna", data={"csrf_token": csrf, "name": "dr. Uji", "email": "dokter@asal.test",
                                                  "role": "dokter", "password": "Dokter123"}, follow_redirects=False)
    assert res.status_code == 303
    login(dokter_a, "dokter@asal.test", "Dokter123")

    # Pasien baru
    csrf = token(rs_a, "/pasien/baru")
    res = rs_a.post("/pasien/baru", data={"csrf_token": csrf, "name": "Andi Uji", "nik": "7371010101900001",
                                         "birth_date": "1990-01-01", "sex": "L", **CONSENT}, follow_redirects=False)
    assert res.status_code == 303
    with SessionLocal() as db:
        patient = db.scalar(select(Patient).where(Patient.name == "Andi Uji"))
    assert patient.patient_no.startswith(f"P-{date.today().year}-")

    # NIK ganda ditolak
    res = rs_b.post("/pasien/baru", data={"csrf_token": token(rs_b, "/pasien/baru"), "name": "Andi Lain", "nik": "7371010101900001",
                                         "birth_date": "1990-01-01", "sex": "L", **CONSENT})
    assert res.status_code == 400 and "sudah terdaftar" in res.text

    # Unggah CT ginjal via API bertahap
    headers = {"X-CSRF-Token": token(rs_a, "/diagnosa"), "Accept": "application/json"}
    res = rs_a.post("/api/pemeriksaan", headers=headers, data={"patient_id": str(patient.id), "modality": "CT", "region": "ginjal",
                                                               "mode": "deteksi", "study_date": date.today().isoformat(),
                                                               "clinical_info": "nyeri pinggang kiri"})
    assert res.status_code == 200, res.text
    study_id = res.json()["id"]
    with (SAMPLES / "ct-ginjal-stone.jpg").open("rb") as handle:
        res = rs_a.post(f"/api/pemeriksaan/{study_id}/berkas", headers=headers, files=[("files", ("ct.jpg", handle, "image/jpeg"))])
    assert res.json() == {"stored": 1, "total_files": 1}
    assert rs_a.post(f"/api/pemeriksaan/{study_id}/proses", headers=headers).status_code == 200
    assert rs_a.get(f"/api/pemeriksaan/{study_id}/status").json()["status"] == "diproses"

    assert run_pending() == 2
    with SessionLocal() as db:
        study = db.get(Study, __import__("uuid").UUID(study_id))
        assert study.status == "menunggu_diagnosa" and study.num_slices == 1
        results = {r.engine: r for r in db.scalars(select(AIResult).where(AIResult.study_id == study.id))}
    spec = results["spec:kidney_stone_ct"]
    assert spec.status == "selesai" and spec.details["class"] in ("Stone", "Non-Stone") and 0 < spec.confidence <= 1
    assert results["medgemma"].status == "selesai"

    page = rs_a.get(f"/diagnosa/{study_id}")
    assert page.status_code == 200 and "Detail Hasil" in page.text and "Area Sorotan AI" in page.text and "bukan lokasi lesi yang tervalidasi" in page.text and "Deteksi Batu Ginjal (CT)" in page.text
    assert "ICD-10 N20.0" in page.text if spec.details["class"] == "Stone" else "Tidak tampak batu ginjal" in page.text
    assert "kinerja uji independen: akurasi 93.0% per citra · 97.0% per pemeriksaan" in page.text and "sensitivitas 90.0%" in page.text
    assert "Batu Ginjal (Nefrolitiasis) <i>N20.0</i>" in rs_a.get("/diagnosa").text
    assert rs_a.get(f"/pemeriksaan/{study_id}/slice/0.png").headers["content-type"] == "image/png"
    assert rs_a.get(f"/pemeriksaan/{study_id}/heatmap/{spec.id}.png").status_code == 200
    assert rs_a.get(f"/pemeriksaan/{study_id}/slice/5.png").status_code == 404

    # Hanya dokter yang boleh menetapkan diagnosa
    form = {"impression": "Nefrolitiasis sinistra", "diagnosis": "Batu ginjal kiri", "icd10": "n20.0", "ai_agreement": "setuju"}
    res = rs_a.post(f"/pemeriksaan/{study_id}/diagnosa", data={"csrf_token": token(rs_a), **form}, follow_redirects=False)
    assert res.status_code == 403
    res = dokter_a.post(f"/pemeriksaan/{study_id}/diagnosa", data={"csrf_token": token(dokter_a), **form}, follow_redirects=False)
    assert res.status_code == 303
    with SessionLocal() as db:
        assert db.get(Study, study.id).status == "final"

    # RS B belum punya akses
    assert rs_b.get(f"/diagnosa/{study_id}").status_code == 404
    assert rs_b.get(f"/pemeriksaan/{study_id}/slice/0.png").status_code == 404
    assert rs_b.get(f"/pasien?id={patient.id}").status_code == 200
    assert "Andi Uji" not in rs_b.get(f"/pasien?id={patient.id}").text

    # Scan barcode → akses terbuka
    res = rs_b.post("/pindai", data={"csrf_token": token(rs_b, "/pindai"), "code": patient.eco_code.replace("-", " ").lower()},
                    follow_redirects=False)
    assert res.status_code == 303 and str(patient.id) in res.headers["location"]
    page = rs_b.get(f"/diagnosa/{study_id}")
    assert page.status_code == 200 and "Nefrolitiasis sinistra" in page.text
    assert rs_b.get(f"/pemeriksaan/{study_id}/slice/0.png").status_code == 200
    # RS B tidak boleh menghapus / analisis ulang milik RS A
    assert rs_b.post(f"/pemeriksaan/{study_id}/ai-ulang", data={"csrf_token": token(rs_b)}).status_code == 403

    # QR URL langsung oleh RS yang login
    res = rs_b.get(f"/p/{patient.qr_token}", follow_redirects=False)
    assert res.status_code == 303 and "/pasien?id=" in res.headers["location"]

    # Rujukan A → C
    with SessionLocal() as db:
        from app.models import Hospital

        rs_c_id = db.scalar(select(Hospital.id).where(Hospital.name == "RS Uji Rujukan"))
    csrf = token(rs_a, f"/pasien/{patient.id}/rujuk")
    res = rs_a.post(f"/pasien/{patient.id}/rujuk", data={"csrf_token": csrf, "to_hospital_id": str(rs_c_id), "urgency": "segera",
                                                         "reason": "Perlu ureteroskopi", "study_ids": [study_id]}, follow_redirects=False)
    assert res.status_code == 303
    referral_url = res.headers["location"]
    # RS tujuan diberi tahu lewat email (alamat RS dan admin/dokternya) tanpa identitas pasien maupun isi klinis
    assert sorted(to for to, _, _ in mails) == ["admin@rujukan.test", "info@rs-uji.test"]
    assert all(subject.startswith("[SEGERA] Rujukan baru ") and "RSUD Uji Asal" in subject for _, subject, _ in mails)
    assert all(referral_url in body and "Andi" not in body and "ureteroskopi" not in body for _, _, body in mails)
    mails.clear()
    incoming = rs_c.get("/rujukan?tab=masuk")
    assert "Andi Uji" in incoming.text and "RSUD Uji Asal" in incoming.text
    assert rs_c.get(f"/diagnosa/{study_id}").status_code == 200
    res = rs_c.post(f"{referral_url}/tanggapi", data={"csrf_token": token(rs_c), "action": "diterima", "note": "OK"}, follow_redirects=False)
    assert res.status_code == 303
    assert sorted(to for to, _, _ in mails) == ["admin@asal.test", "info@rs-uji.test"]
    assert all("diterima oleh RS Uji Rujukan" in subject and "Andi" not in body for _, subject, body in mails)
    assert rs_a.post(f"{referral_url}/tanggapi", data={"csrf_token": token(rs_a), "action": "selesai"}).status_code == 403
    assert rs_a.get(f"{referral_url}/surat").status_code == 200
    assert rs_b.get(referral_url).status_code == 404

    # Portal pasien
    landing = anon.get(f"/p/{patient.qr_token}")
    assert landing.status_code == 200 and "Verifikasi tanggal lahir" in landing.text
    csrf = csrf_of(landing.text)
    assert anon.get(f"/p/{patient.qr_token}/rekam").status_code == 403
    assert anon.post(f"/p/{patient.qr_token}/verifikasi", data={"csrf_token": csrf, "birth_date": "1991-01-01"}).status_code == 401
    res = anon.post(f"/p/{patient.qr_token}/verifikasi", data={"csrf_token": csrf, "birth_date": "1990-01-01"}, follow_redirects=False)
    assert res.status_code == 303
    record = anon.get(f"/p/{patient.qr_token}/rekam")
    assert "Nefrolitiasis sinistra" in record.text
    assert anon.get(f"/p/{patient.qr_token}/pemeriksaan/{study_id}/slice/0.png").status_code == 200
    assert anon.get(f"/pemeriksaan/{study_id}/slice/0.png", follow_redirects=False).status_code in (303, 401)

    # Dokumen cetak & halaman utama
    for url in ("/dasbor", "/pasien", f"/pasien?id={patient.id}&tab=qr", f"/pasien?id={patient.id}&tab=hasil",
                f"/pasien?id={patient.id}&tab=riwayat", f"/pasien/{patient.id}/kartu", f"/pasien/{patient.id}/qr.png",
                f"/pemeriksaan/{study_id}/laporan", "/pemeriksaan", "/diagnosa", "/rumah-sakit", "/rujukan?tab=keluar",
                "/pindai", "/berita", "/cari?q=andi", "/pengaturan", "/pengaturan?tab=rs", "/pengaturan?tab=pengguna",
                f"/pasien/{patient.id}/ubah", "/api/statistik?hari=30"):
        res = rs_a.get(url)
        assert res.status_code == 200, url

    # Kartu pasien: gambar PNG dan kirim via WhatsApp (pasien tanpa nomor HP → pilih kontak)
    card = rs_a.get(f"/pasien/{patient.id}/kartu.png?unduh=1")
    assert card.headers["content-type"] == "image/png" and "attachment" in card.headers["content-disposition"]
    res = rs_a.get(f"/pasien/{patient.id}/kirim-wa", follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"].startswith("https://wa.me/?text=")
    assert patient.eco_code in __import__("urllib.parse").parse.unquote(res.headers["location"])
    assert "Kirim Kartu via WhatsApp" in rs_a.get(f"/pasien?id={patient.id}&tab=qr").text

    # Ganti barcode: kode lama tidak berlaku
    old_code = patient.eco_code
    res = dokter_a.post(f"/pasien/{patient.id}/kode-baru", data={"csrf_token": token(dokter_a)}, follow_redirects=False)
    assert res.status_code == 303
    res = rs_c.post("/pindai", data={"csrf_token": token(rs_c, "/pindai"), "code": old_code})
    assert res.status_code == 404


def test_csrf_and_auth_guards(make_client):
    client = make_client()
    assert client.get("/dasbor", follow_redirects=False).headers["location"].startswith("/welcome")
    assert client.get("/", follow_redirects=False).headers["location"] == "/welcome"
    assert client.get("/masuk?next=/pasien", follow_redirects=False).headers["location"] == "/welcome?next=/pasien"
    assert client.post("/welcome", data={"email": "x@y.z", "password": "x"}).status_code == 403
    login_page = client.get("/welcome")
    assert "Selamat Datang" in login_page.text and "Super Admin" not in login_page.text
    res = client.post("/welcome", data={"csrf_token": csrf_of(login_page.text), "email": "nobody@x.test", "password": "salah123"})
    assert res.status_code == 401
    assert client.get("/welcome?next=//evil.example").status_code == 200
    # Super Admin hanya lewat pintu admin (ADMIN_LOGIN_PATH); akun RS hanya lewat /welcome (pesan sama agar pintu admin tidak terungkap)
    page = client.get("/welcome")
    res = client.post("/welcome", data={"csrf_token": csrf_of(page.text), "email": "super@eco.test", "password": "Super12345"})
    assert res.status_code == 401 and "Email atau kata sandi salah" in res.text
    rs = make_client()
    register(rs, "RS Uji Pintu", "admin@pintu.test", "PintuUji123")
    page = client.get(ADMIN_DOOR)
    assert "Masuk Super Admin" in page.text and "Daftarkan Rumah Sakit" not in page.text
    res = client.post(ADMIN_DOOR, data={"csrf_token": csrf_of(page.text), "email": "admin@pintu.test", "password": "PintuUji123"})
    assert res.status_code == 401
    assert rs.get("/keluar", follow_redirects=False).headers["location"] == "/welcome"
    login(rs, "admin@pintu.test", "PintuUji123")
    rs.get("/keluar")
    login(client, "super@eco.test", "Super12345")
    assert client.get("/admin").status_code == 200
    assert client.get("/admin/audit").status_code == 200
    assert client.get(ADMIN_DOOR, follow_redirects=False).headers["location"] == "/dasbor"
    assert client.get("/healthz").json()["db"] is True
    assert client.get("/keluar", follow_redirects=False).headers["location"] == ADMIN_DOOR


def test_superadmin_opens_every_menu_and_feature(make_client):
    """Super Admin (pengembang) dapat membuka semua menu & menjalankan semua fitur RS melalui Mode RS."""
    owner, other, sa = make_client(), make_client(), make_client()
    register(owner, "RS Mode Uji", "admin@modeuji.test")
    register(other, "RS Lain Uji", "admin@lainuji.test")
    login(sa, "super@eco.test", "Super12345")
    with SessionLocal() as db:
        from app.models import Hospital

        own_id = db.scalar(select(Hospital.id).where(Hospital.name == "RS Mode Uji"))
        other_id = db.scalar(select(Hospital.id).where(Hospital.name == "RS Lain Uji"))

    res = sa.post("/admin/mode-rs", data={"csrf_token": token(sa), "hospital_id": str(own_id), "next": "/diagnosa"},
                  follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"] == "/diagnosa"
    assert sa.post("/admin/mode-rs", data={"csrf_token": token(sa), "hospital_id": str(own_id), "next": "//evil.example"},
                   follow_redirects=False).headers["location"] == "/dasbor"
    page = sa.get("/diagnosa")
    assert page.status_code == 200 and "Mode RS" in page.text and "RS Mode Uji" in page.text

    for url in ("/dasbor", "/diagnosa", "/pasien", "/pasien/baru", "/pemeriksaan", "/rumah-sakit", "/rujukan?tab=masuk",
                "/rujukan?tab=keluar", "/pindai", "/berita", "/berita/tulis", "/cari?q=rs", "/pengaturan", "/pengaturan?tab=rs",
                "/pengaturan?tab=pengguna", "/pengaturan/audit", "/admin", "/api/statistik?hari=7"):
        assert sa.get(url).status_code == 200, url
    assert "Profil Rumah Sakit" in sa.get("/pengaturan?tab=rs").text

    # Pasien + unggah CT + AI + diagnosa dokter + rujukan, semuanya oleh Super Admin
    res = sa.post("/pasien/baru", data={"csrf_token": token(sa, "/pasien/baru"), "name": "Budi Mode", "birth_date": "1985-05-05",
                                       "sex": "L", "phone": "0812 1111 2222", **CONSENT}, follow_redirects=False)
    assert res.status_code == 303
    with SessionLocal() as db:
        patient = db.scalar(select(Patient).where(Patient.name == "Budi Mode"))
        assert patient.created_by_hospital_id == own_id
    res = sa.get(f"/pasien/{patient.id}/kirim-wa", follow_redirects=False)
    assert res.headers["location"].startswith("https://wa.me/6281211112222?text=")
    assert sa.get(f"/pasien/{patient.id}/kirim-wa?ke=lain", follow_redirects=False).headers["location"].startswith("https://wa.me/?text=")
    headers = {"X-CSRF-Token": token(sa, "/diagnosa"), "Accept": "application/json"}
    res = sa.post("/api/pemeriksaan", headers=headers, data={"patient_id": str(patient.id), "modality": "CT", "region": "ginjal",
                                                             "mode": "deteksi", "study_date": date.today().isoformat()})
    assert res.status_code == 200, res.text
    study_id = res.json()["id"]
    with (SAMPLES / "ct-ginjal-stone.jpg").open("rb") as handle:
        assert sa.post(f"/api/pemeriksaan/{study_id}/berkas", headers=headers,
                       files=[("files", ("ct.jpg", handle, "image/jpeg"))]).json()["stored"] == 1
    assert sa.post(f"/api/pemeriksaan/{study_id}/proses", headers=headers).status_code == 200
    run_pending()
    page = sa.get(f"/diagnosa/{study_id}")
    assert page.status_code == 200 and 'name="impression"' in page.text
    res = sa.post(f"/pemeriksaan/{study_id}/diagnosa", data={"csrf_token": token(sa), "impression": "Uji Super Admin"},
                  follow_redirects=False)
    assert res.status_code == 303
    res = sa.post(f"/pasien/{patient.id}/rujuk", data={"csrf_token": token(sa, f"/pasien/{patient.id}/rujuk"),
                                                       "to_hospital_id": str(other_id), "urgency": "biasa",
                                                       "reason": "Uji rujukan super admin", "study_ids": [study_id]},
                  follow_redirects=False)
    assert res.status_code == 303
    referral_url = res.headers["location"]
    assert "Buka sebagai RS Lain Uji" in sa.get(referral_url).text
    sa.post("/admin/mode-rs", data={"csrf_token": token(sa), "hospital_id": str(other_id), "next": referral_url})
    res = sa.post(f"{referral_url}/tanggapi", data={"csrf_token": token(sa), "action": "diterima"}, follow_redirects=False)
    assert res.status_code == 303
    # Dalam Mode RS lain pun data RS mana pun tetap bisa dibuka & dikelola
    assert sa.get(f"/diagnosa/{study_id}").status_code == 200
    assert sa.post(f"/pemeriksaan/{study_id}/ai-ulang", data={"csrf_token": token(sa)}, follow_redirects=False).status_code == 303
    assert sa.post(f"/pasien/{patient.id}/kode-baru", data={"csrf_token": token(sa)}, follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        from app.models import User

        superadmin = db.scalar(select(User).where(User.email == "super@eco.test"))
        assert superadmin.hospital_id is None and superadmin.role == "superadmin"
    sa.get("/keluar")


def test_news_pages(make_client):
    client = make_client()
    login(client, "super@eco.test", "Super12345")
    page = client.get("/berita")
    assert page.status_code == 200 and "Artikel Utama" in page.text
    slug = re.search(r'href="/berita/(?!tulis)([a-z0-9-]+)"', page.text).group(1)
    assert client.get(f"/berita/{slug}").status_code == 200
    cover = client.get(f"/berita/{slug}/sampul")
    assert cover.headers["content-type"].startswith("image/svg")
    res = client.post("/berita/tulis", data={"csrf_token": token(client, "/berita/tulis"), "title": "Artikel uji coba sistem",
                                            "category": "lainnya", "summary": "ringkas", "body": "Isi " * 30, "published": "on"},
                      follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"] == "/berita/artikel-uji-coba-sistem"
    client.get("/keluar")


def test_one_account_one_device(make_client):
    from datetime import datetime, timedelta, timezone

    from app.models import User

    phone, laptop, admin = make_client(), make_client(), make_client()
    register(admin, "RS Satu Perangkat", "admin@satuperangkat.test", "SatuAkun123")
    token = csrf_of(admin.get("/pengaturan?tab=pengguna").text)
    admin.post("/pengaturan/pengguna", data={"csrf_token": token, "name": "dr. Satu", "email": "dokter@satuperangkat.test",
                                             "role": "dokter", "password": "Dokter123"})
    login(phone, "dokter@satuperangkat.test", "Dokter123")
    assert phone.get("/api/sesi").json() == {"ok": True}

    # Perangkat kedua ditolak selama sesi pertama masih aktif
    page = laptop.get("/welcome")
    res = laptop.post("/welcome", data={"csrf_token": csrf_of(page.text), "email": "dokter@satuperangkat.test", "password": "Dokter123"})
    assert res.status_code == 409 and "sedang digunakan di perangkat lain" in res.text
    assert "Sedang dipakai" in admin.get("/pengaturan?tab=pengguna").text

    # Logout membebaskan akun → perangkat kedua bisa masuk
    phone.get("/keluar")
    login(laptop, "dokter@satuperangkat.test", "Dokter123")

    # Sesi yang tidak aktif melewati batas boleh diambil alih; perangkat lama otomatis keluar
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == "dokter@satuperangkat.test"))
        u.session_seen_at = datetime.now(timezone.utc) - timedelta(minutes=30)
        db.commit()
    login(phone, "dokter@satuperangkat.test", "Dokter123")
    res = laptop.get("/pasien", follow_redirects=False)
    assert res.status_code == 303 and "sesi=berakhir" in res.headers["location"]
    assert laptop.get("/api/sesi").json()["ended_elsewhere"] is True
    assert "dibuka di perangkat lain" in laptop.get("/welcome").text
    assert "dibuka di perangkat lain" not in laptop.get("/welcome").text

    # Admin RS mengakhiri sesi (mis. HP hilang) → akun langsung bisa dibuka di perangkat lain
    with SessionLocal() as db:
        uid = db.scalar(select(User.id).where(User.email == "dokter@satuperangkat.test"))
    admin.post(f"/pengaturan/pengguna/{uid}/akhiri-sesi", data={"csrf_token": csrf_of(admin.get("/pengaturan?tab=pengguna").text)})
    assert phone.get("/pasien", follow_redirects=False).status_code == 303
    login(laptop, "dokter@satuperangkat.test", "Dokter123")
    laptop.get("/keluar"); admin.get("/keluar")


def test_camera_photo_result_carries_a_caution(make_client, tmp_path):
    """Hasil dari foto kamera tidak boleh tampil sama andalnya dengan hasil dari citra ekspor."""
    import numpy as np
    from PIL import Image

    rs = make_client()
    register(rs, "RS Uji Foto Kamera", "admin@fotokamera.test")
    csrf = token(rs, "/pasien/baru")
    assert rs.post("/pasien/baru", data={"csrf_token": csrf, "name": "Pasien Foto Kamera", "birth_date": "1980-05-05", "sex": "P", **CONSENT},
                   follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        patient_id = str(db.scalar(select(Patient.id).where(Patient.name == "Pasien Foto Kamera")))
    with Image.open(SAMPLES / "ct-ginjal-stone.jpg") as sample:
        pixels = np.asarray(sample.convert("RGB"))
    exif = Image.Exif()
    exif.get_ifd(0x8769).update({0x829A: 1 / 60, 0x829D: 1.8, 0x8827: 200, 0x920A: 5.4})     # data pemotretan, seperti berkas kamera HP
    Image.fromarray(pixels).save(tmp_path / "foto.jpg", exif=exif, quality=95)

    def upload(path, name):
        headers = {"X-CSRF-Token": token(rs, "/diagnosa"), "Accept": "application/json"}
        study_id = rs.post("/api/pemeriksaan", headers=headers, data={"patient_id": patient_id, "modality": "CT", "region": "ginjal", "mode": "deteksi",
                                                                      "study_date": date.today().isoformat()}).json()["id"]
        with path.open("rb") as handle:
            assert rs.post(f"/api/pemeriksaan/{study_id}/berkas", headers=headers, files=[("files", (name, handle, "image/jpeg"))]).json()["stored"] == 1
        assert rs.post(f"/api/pemeriksaan/{study_id}/proses", headers=headers).status_code == 200
        return study_id

    exported, by_exif = upload(SAMPLES / "ct-ginjal-stone.jpg", "ct.jpg"), upload(tmp_path / "foto.jpg", "20250914_122723.jpg")
    run_pending()
    with SessionLocal() as db:
        metas = {key: db.get(Study, __import__("uuid").UUID(key)).meta for key in (exported, by_exif)}
    assert "camera_photos" not in metas[exported] and metas[by_exif]["camera_photos"] == 1

    page = rs.get(f"/diagnosa/{exported}").text
    assert "Hasil dari foto kamera" not in page and ">Belum tervalidasi</span>" not in page and "Confidence</span>" in page
    page = rs.get(f"/diagnosa/{by_exif}").text
    assert "Hasil dari foto kamera" in page and "sistem stroke hanya menandai 53,7%" in page and "Hasil normal tidak menyingkirkan kelainan" in page
    assert ">Belum tervalidasi</span>" in page and "Confidence</span>" not in page          # lencana High/Medium/Low tidak ditampilkan
    assert "1 foto kamera" in page and "tidak berlaku untuk foto kamera" in page
    assert "Perhatian, hasil dari foto kamera" in rs.get(f"/pemeriksaan/{by_exif}/laporan").text
    assert "Perhatian, hasil dari foto kamera" not in rs.get(f"/pemeriksaan/{exported}/laporan").text
    assert "jauh kurang andal" in rs.get("/diagnosa").text                                             # petunjuk di halaman unggah


def test_test_hospitals_are_isolated_from_real_ones(make_client):
    from app.models import Hospital

    real, trial, sa = make_client(), make_client(), make_client()
    register(real, "RSUD Sungguhan Isolasi", "admin@sungguhan.test")
    register(trial, "RS Percobaan Isolasi", "admin@percobaan.test")
    with SessionLocal() as db:
        real_id = db.scalar(select(Hospital.id).where(Hospital.name == "RSUD Sungguhan Isolasi"))
        trial_id = db.scalar(select(Hospital.id).where(Hospital.name == "RS Percobaan Isolasi"))
    login(sa, "super@eco.test", "Super12345")
    try:
        before = sa.get("/admin").text
        assert "RS Percobaan Isolasi" in real.get("/rumah-sakit").text and "RS Percobaan Isolasi" in real.get("/cari?q=Percobaan").text
        res = sa.post(f"/admin/rs/{trial_id}/uji", data={"csrf_token": token(sa, f"/admin/rs/{trial_id}"), "is_test": "1"},
                      follow_redirects=False)
        assert res.status_code == 303 and "UJI" in sa.get(f"/admin/rs/{trial_id}").text
        with SessionLocal() as db:
            assert db.get(Hospital, trial_id).is_test

        # Statistik platform bawaan tidak menghitung RS uji; ?uji=1 menyertakannya
        count = lambda html: int(re.search(r'Rumah Sakit</div><div class="value">(\d+)<', html).group(1))  # noqa: E731
        after, with_test = sa.get("/admin").text, sa.get("/admin?uji=1").text
        assert count(after) == count(before) - 1 and count(with_test) == count(before)
        assert "Sertakan data uji" in after and "Kecualikan data uji" in with_test

        # Akun RS sungguhan tidak melihat RS uji di direktori, pencarian, maupun pilihan rujukan
        assert "RS Percobaan Isolasi" not in real.get("/rumah-sakit").text
        assert real.get(f"/rumah-sakit/{trial_id}").status_code == 404
        assert "RS Percobaan Isolasi" not in real.get("/cari?q=Percobaan").text
        for client, name in ((real, "Pasien Isolasi Nyata"), (trial, "Pasien Isolasi Uji")):
            res = client.post("/pasien/baru", data={"csrf_token": token(client, "/pasien/baru"), "name": name, "nik": "",
                                                    "birth_date": "1990-01-01", "sex": "P", **CONSENT}, follow_redirects=False)
            assert res.status_code == 303
        with SessionLocal() as db:
            real_patient = db.scalar(select(Patient.id).where(Patient.name == "Pasien Isolasi Nyata"))
            trial_patient = db.scalar(select(Patient.id).where(Patient.name == "Pasien Isolasi Uji"))
        form = real.get(f"/pasien/{real_patient}/rujuk").text
        assert str(trial_id) not in form
        res = real.post(f"/pasien/{real_patient}/rujuk", data={"csrf_token": csrf_of(form), "to_hospital_id": str(trial_id),
                                                               "urgency": "biasa", "reason": "Rujukan ke RS uji"})
        assert res.status_code == 400 and "Pilih rumah sakit tujuan" in res.text

        # RS uji masih melihat RS sungguhan, tetapi hanya boleh merujuk ke sesama RS uji
        assert "RSUD Sungguhan Isolasi" in trial.get("/rumah-sakit").text and "RSUD Sungguhan Isolasi" in trial.get("/cari?q=Sungguhan").text
        form = trial.get(f"/pasien/{trial_patient}/rujuk").text
        assert str(real_id) not in form
        res = trial.post(f"/pasien/{trial_patient}/rujuk", data={"csrf_token": csrf_of(form), "to_hospital_id": str(real_id),
                                                                 "urgency": "biasa", "reason": "Rujukan ke RS sungguhan"})
        assert res.status_code == 400
    finally:
        sa.post(f"/admin/rs/{trial_id}/uji", data={"csrf_token": token(sa, f"/admin/rs/{trial_id}"), "is_test": "0"})
        sa.get("/keluar")


def test_superadmin_dashboard_follows_mode_rs(make_client):
    """Dasbor Super Admin dalam Mode RS sama dengan dasbor akun RS yang dipilih, juga bila RS itu RS uji/demo."""
    from app.models import Hospital, User

    busy, quiet, sa = make_client(), make_client(), make_client()
    register(busy, "RS Dasbor Ramai", "admin@dasborramai.test")
    register(quiet, "RS Dasbor Sepi", "admin@dasborsepi.test")
    res = busy.post("/pasien/baru", data={"csrf_token": token(busy, "/pasien/baru"), "name": "Pasien Dasbor Ramai", "nik": "",
                                          "birth_date": "1990-01-01", "sex": "P", **CONSENT}, follow_redirects=False)
    assert res.status_code == 303
    with SessionLocal() as db:
        busy_id = db.scalar(select(Hospital.id).where(Hospital.name == "RS Dasbor Ramai"))
        quiet_id = db.scalar(select(Hospital.id).where(Hospital.name == "RS Dasbor Sepi"))
        patient = db.scalar(select(Patient).where(Patient.name == "Pasien Dasbor Ramai"))
        uploader = db.scalar(select(User.id).where(User.email == "admin@dasborramai.test"))
        study = Study(accession="DASBOR-RAMAI-01", patient_id=patient.id, hospital_id=busy_id, modality="CT", region="ginjal",
                      study_date=date.today(), status="menunggu_diagnosa", uploaded_by_id=uploader)
        db.add(study)
        db.commit()
        study_id, patient_no = study.id, patient.patient_no
    cards = lambda html: re.findall(r'<div class="label">([^<]+)</div>\s*<div class="value">([\d.]+)</div>', html)  # noqa: E731
    login(sa, "super@eco.test", "Super12345")
    try:
        sa.post(f"/admin/rs/{busy_id}/uji", data={"csrf_token": token(sa, f"/admin/rs/{busy_id}"), "is_test": "1"})
        for hospital_id, own, total in ((busy_id, busy, 1), (quiet_id, quiet, 0)):
            res = sa.post("/admin/mode-rs", data={"csrf_token": token(sa), "hospital_id": str(hospital_id), "next": "/dasbor"},
                          follow_redirects=False)
            assert res.status_code == 303
            page = sa.get("/dasbor").text
            values = dict(cards(page))
            assert cards(page) == cards(own.get("/dasbor").text)
            assert values["Total Pasien"] == values["CT Scan &amp; MRI"] == str(total)
            assert (patient_no in page) == bool(total)
            assert sum(sa.get("/api/statistik?hari=7").json()["ct"]) == total
    finally:
        sa.post(f"/admin/rs/{busy_id}/uji", data={"csrf_token": token(sa, f"/admin/rs/{busy_id}"), "is_test": "0"})
        with SessionLocal() as db:
            db.delete(db.get(Study, study_id))
            db.commit()
        sa.get("/keluar")
