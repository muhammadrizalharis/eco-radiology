"""Antarmuka dua bahasa: kamus lengkap, pemilihan bahasa, halaman Inggris tanpa sisa teks Indonesia, dan teks hasil analisis."""
import re
from datetime import date
from types import SimpleNamespace

from conftest import CONSENT, SAMPLES
from sqlalchemy import select
from test_flow import login, register, token

from app import i18n, teks_hasil
from app.db import SessionLocal
from app.models import Patient
from app.worker import run_pending

# Kata yang hampir pasti menandakan teks antarmuka berbahasa Indonesia yang lolos dari terjemahan
INDONESIAN = re.compile(r"\b(dan|yang|untuk|belum|tidak|dengan|pasien|Pasien|Rumah Sakit|Pemeriksaan|Simpan|Kembali|Lihat|Unggah|"
                        r"Hasil|Tanggal|Dokter|Rujukan|Pengaturan|Keluar|Cari|Kirim|Hapus|Diagnosa|Citra|Jenis|Kelamin|Laki-laki|"
                        r"Perempuan|Menunggu|Selesai|Diproses|Keyakinan|Kesan|Temuan|Rekomendasi|sebelum|sesudah|atau)\b")


def visible_text(html: str) -> str:
    html = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S)
    html = re.sub(r"<[^>]+>", "\n", html)
    return re.sub(r"[ \t]+", " ", html)


def leftovers(html: str, allowed: tuple[str, ...] = ()) -> list[str]:
    lines = [line.strip() for line in visible_text(html).split("\n") if line.strip()]
    return [line for line in lines if INDONESIAN.search(line) and not any(a in line for a in allowed)]


def test_english_dictionary_covers_interface():
    found = i18n.template_strings()
    for key, sources in i18n.dynamic_strings().items():
        found.setdefault(key, set()).update(sources)
    assert i18n.missing(found) == {}, "teks antarmuka baru belum punya padanan di app/bahasa/en.json (jalankan: python -m app.i18n)"
    assert not [k for k, v in i18n.dictionary().items() if "{" in v or "}" in v]


def test_every_template_compiles_in_english():
    from app.deps import templates_for

    env = templates_for("en").env
    for path in i18n.TEMPLATES_DIR.glob("*.html"):
        env.get_template(path.name)
    source = i18n.translate_template('<p title="Simpan">Simpan</p>{{ x }}{% if a == \'Simpan\' %}{% endif %}', "t.html")
    assert source == '<p title="Save">Save</p>{{ (x)|tr }}{% if a == \'Simpan\' %}{% endif %}'   # logika Jinja tidak disentuh
    assert i18n.translate_template("<p>Simpan</p>", "privacy.html") == "<p>Simpan</p>"
    # kunci berkonteks "templat|teks" mendahului kunci umum; spasi di tepi teks dipertahankan oleh `tr`
    assert i18n.translate_template("<h1>Rujukan</h1>", "referral_detail.html") == "<h1>Referral</h1>"
    assert i18n.translate_template("<h1>Rujukan</h1>", "referrals.html") == "<h1>Referrals</h1>"
    assert i18n.tr(" — draf AI umum") == " — general AI draft"


def test_language_choice_cookie_and_safe_redirect(make_client):
    client = make_client()
    page = client.get("/welcome")
    assert '<html lang="id">' in page.text and "Selamat Datang" in page.text and "English" in page.text
    page = client.get("/welcome?lang=en")
    assert '<html lang="en">' in page.text and "Welcome" in page.text and "Selamat Datang" not in page.text
    assert client.cookies.get(i18n.COOKIE) == "en"
    assert "Welcome" in client.get("/welcome").text   # diingat di cookie
    res = client.get("/bahasa/id?next=/welcome", follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"] == "/welcome" and client.cookies.get(i18n.COOKIE) == "id"
    assert "Selamat Datang" in client.get("/welcome").text
    for bad in ("//evil.example", "https://evil.example", "/\\evil.example"):
        assert client.get(f"/bahasa/en?next={bad}", follow_redirects=False).headers["location"] == "/"
    client.get("/bahasa/id")


def test_english_interface_through_main_flow(make_client):
    rs, other = make_client(), make_client()
    register(rs, "RS Bilingual Asal", "admin@bilingual.test")
    register(other, "RS Bilingual Tujuan", "admin@bilingualtujuan.test")
    rs.get("/dasbor?lang=en")
    other.get("/dasbor?lang=en")
    res = rs.post("/pasien/baru", data={"csrf_token": token(rs, "/pasien/baru"), "name": "Budi Santoso", "nik": "",
                                        "birth_date": "1985-03-04", "sex": "L", **CONSENT}, follow_redirects=False)
    assert res.status_code == 303
    with SessionLocal() as db:
        patient = db.scalar(select(Patient).where(Patient.name == "Budi Santoso"))
    headers = {"X-CSRF-Token": token(rs, "/diagnosa"), "Accept": "application/json"}
    res = rs.post("/api/pemeriksaan", headers=headers, data={"patient_id": str(patient.id), "modality": "CT", "region": "ginjal",
                                                             "mode": "deteksi", "study_date": date.today().isoformat()})
    study_id = res.json()["id"]
    with (SAMPLES / "ct-ginjal-stone.jpg").open("rb") as handle:
        rs.post(f"/api/pemeriksaan/{study_id}/berkas", headers=headers, files=[("files", ("ct.jpg", handle, "image/jpeg"))])
    rs.post(f"/api/pemeriksaan/{study_id}/proses", headers=headers)
    run_pending()

    res = rs.post("/pengaturan/pengguna", data={"csrf_token": token(rs, "/pengaturan?tab=pengguna"), "name": "dr. Bilingual",
                                                "email": "dokter@bilingual.test", "role": "dokter", "password": "Dokter123"},
                  follow_redirects=False)
    assert res.status_code == 303
    doctor = make_client()
    login(doctor, "dokter@bilingual.test", "Dokter123")
    view = doctor.get(f"/diagnosa/{study_id}?lang=en").text
    assert "Physician Diagnosis" in view and "Left nephrolithiasis" in view and "Use AI draft" in view
    assert 'data-impression="Left nephrolithiasis."' in view and "Nefrolitiasis sinistra" not in view
    assert "Kidney Stone Detection (CT)" in view and "Original text (English)" not in view
    pages = {
        "/dasbor": ("Examination Statistics", "Latest AI Analyses"),
        f"/pasien?id={patient.id}": ("Patient Profile", "Examination History"),
        f"/pasien?id={patient.id}&tab=qr": ("Patient Data QR Code", "Print Patient Card"),
        f"/diagnosa/{study_id}": ("AI Analysis Results", "Examination Information"),
        f"/pemeriksaan/{study_id}/laporan": ("Radiology Examination Report", "Physician Diagnosis"),
        "/diagnosa": ("Upload Medical Images", "Start Analysis"),
        "/pasien": ("Patients", "New Patient"),
        "/pindai": ("Scan Patient QR", "Open Imaging Record"),
        "/rumah-sakit": ("Hospital Directory", "Incoming Referrals"),
        "/rujukan": ("Incoming Referrals", "Outgoing Referrals"),
        f"/pasien/{patient.id}/rujuk": ("Create Referral", "Receiving hospital"),
        f"/pasien/{patient.id}/kartu": ("Imaging Record Card", "Scan to view CT/MRI results"),
        "/pengaturan": ("My Account", "Two-step verification"),
    }
    from app.models import Article, Hospital

    with SessionLocal() as db:   # judul artikel, nama RS, dan nama pasien adalah data, bukan teks antarmuka
        data = tuple(db.scalars(select(Article.title)).all()) + tuple(db.scalars(select(Hospital.name)).all()) \
            + tuple(db.scalars(select(Patient.name)).all())
    allowed = ("ECO-RADIOLOGY",) + data
    problems = {}
    for url, expected in pages.items():
        page = rs.get(url)
        assert page.status_code == 200, url
        assert '<html lang="en">' in page.text, url
        for text in expected:
            assert text in page.text, (url, text)
        if leftovers(page.text, allowed):
            problems[url] = leftovers(page.text, allowed)
    assert problems == {}, "\n".join(f"{u}: {x}" for u, xs in problems.items() for x in xs)

    res = rs.post(f"/pasien/{patient.id}/rujuk", data={"csrf_token": token(rs, f"/pasien/{patient.id}/rujuk"),
                                                       "to_hospital_id": _hospital_id("RS Bilingual Tujuan"), "urgency": "segera",
                                                       "reason": "Further urology work-up", "study_ids": [study_id]},
                  follow_redirects=False)
    referral = res.headers["location"]
    page = other.get(referral).text
    assert "Referral" in page and "Accept" in page and "Urgent" in page and leftovers(page, allowed) == []
    portal = make_client()
    with SessionLocal() as db:
        qr = db.get(Patient, patient.id).qr_token
    landing = portal.get(f"/p/{qr}?lang=en").text
    assert "Verify date of birth" in landing and leftovers(landing, allowed) == []
    assert "Selamat datang" in rs.get("/dasbor?lang=id").text   # kembali ke bahasa Indonesia


def _hospital_id(name: str) -> str:
    from app.models import Hospital

    with SessionLocal() as db:
        return str(db.scalar(select(Hospital.id).where(Hospital.name == name)))


def test_result_texts_follow_language():
    spec = SimpleNamespace(engine="spec:kidney_stone_ct", status="selesai", label="Batu Ginjal (Nefrolitiasis)", summary="ringkasan ID",
                           summary_en="", error="", study=SimpleNamespace(num_slices=10),
                           details={"title": "Deteksi Batu Ginjal (CT)", "display": "Batu Ginjal (Nefrolitiasis)", "normal": False,
                                    "confidence": 0.951, "slice": 3, "slices_abnormal": 2, "slices_analyzed": 10,
                                    "location": "Ginjal kiri", "disease": {"icd10": "N20.0"}})
    assert teks_hasil.label(spec, "id") == "Batu Ginjal (Nefrolitiasis)" and teks_hasil.summary(spec, "id") == "ringkasan ID"
    assert teks_hasil.label(spec, "en") == "Kidney Stone (Nephrolithiasis)"
    assert teks_hasil.summary(spec, "en") == ("Kidney Stone Detection (CT): indicates Kidney Stone (Nephrolithiasis) (ICD-10 N20.0) with "
                                              "confidence 95.1% on slice 4; 2 of 10 slices show an abnormal pattern. Model highlighted "
                                              "area: Left kidney.")
    normal = SimpleNamespace(**{**vars(spec), "details": {**spec.details, "normal": True, "display": "Tidak tampak batu ginjal"}})
    assert teks_hasil.label(normal, "en") == "No abnormality detected — No kidney stone seen"
    lesion = SimpleNamespace(engine="lesi", status="dilewati", label="", summary="", summary_en="", study=spec.study,
                             error="Detektor lesi (Batu ginjal) tidak dijalankan karena ...", details={"skipped": ["kssd"], "detections": []})
    assert teks_hasil.error(lesion, "en").startswith("Lesion detectors (Kidney stone) were not run")
    draft = SimpleNamespace(engine="medgemma", status="selesai", label="Nefrolitiasis sinistra.", summary="TEMUAN: ...",
                            summary_en="FINDINGS: Small stone.\nIMPRESSION: Left nephrolithiasis. Follow up.\nRECOMMENDATION: Urology.",
                            error="", details={"sections": {"temuan": "x", "kesan": "y", "rekomendasi": "z"}}, study=spec.study)
    assert teks_hasil.label(draft, "en") == "Left nephrolithiasis."
    assert teks_hasil.draft_sections(draft, "en") == {"temuan": "Small stone.", "kesan": "Left nephrolithiasis. Follow up.",
                                                      "rekomendasi": "Urology."}
    assert teks_hasil.draft_sections(draft, "id") == {"temuan": "x", "kesan": "y", "rekomendasi": "z"}
