"""Data awal: superadmin, artikel edukasi, dan (opsional) data demo."""
from __future__ import annotations

import logging
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import BASE_DIR, get_settings
from .models import Article, Hospital, Patient, Study, StudyFile, User
from .security import hash_password

log = logging.getLogger("eco.seed")

ARTICLES = [
    {
        "slug": "mengenal-tumor-otak-gejala-pemeriksaan-dan-penanganannya", "category": "tumor_otak", "modality_tag": "MRI",
        "featured": True, "title": "Mengenal Tumor Otak: Gejala, Pemeriksaan, dan Penanganannya",
        "summary": "Tumor otak dapat dideteksi lebih dini melalui CT Scan dan MRI. Kenali gejala dan pilihan pengobatannya.",
        "body": """Tumor otak adalah pertumbuhan sel abnormal di jaringan otak atau selaput di sekitarnya. Tumor dapat bersifat jinak (misalnya meningioma) maupun ganas (misalnya glioma), dan dapat berasal dari otak sendiri atau merupakan penyebaran dari organ lain.

## Gejala yang perlu diwaspadai
- Sakit kepala yang makin berat, terutama pagi hari, disertai mual atau muntah
- Kejang yang baru pertama kali muncul pada orang dewasa
- Kelemahan atau kesemutan pada satu sisi tubuh
- Gangguan penglihatan, bicara, keseimbangan, atau perubahan perilaku

## Peran CT Scan dan MRI
CT Scan kepala biasanya dilakukan lebih dulu di IGD karena cepat dan dapat menunjukkan massa, perdarahan, atau pembengkakan otak. MRI dengan kontras memberikan gambaran jaringan lunak yang jauh lebih detail sehingga menjadi pemeriksaan utama untuk menentukan lokasi, ukuran, dan karakter tumor sebelum operasi atau radioterapi.

## Penanganan
Pilihan terapi meliputi operasi, radioterapi, kemoterapi, atau kombinasi, tergantung jenis, lokasi, dan kondisi pasien. Diagnosis pasti ditegakkan melalui pemeriksaan patologi jaringan.

Artikel ini untuk edukasi dan tidak menggantikan konsultasi dengan dokter.""",
    },
    {
        "slug": "stroke-kenali-tanda-dan-penanganan-cepatnya", "category": "stroke", "modality_tag": "CT Scan",
        "featured": True, "title": "Stroke: Kenali Tanda dan Penanganan Cepatnya",
        "summary": "Stroke dapat terjadi kapan saja. Ketahui tanda-tanda SeGeRa ke RS dan pentingnya CT Scan kepala segera.",
        "body": """Stroke terjadi ketika aliran darah ke otak tersumbat (stroke iskemik) atau pembuluh darah otak pecah (stroke perdarahan). Setiap menit sangat berharga karena sel otak dapat rusak permanen.

## Kenali tanda SeGeRa ke RS
- Senyum tidak simetris (mulut mencong)
- Gerak separuh tubuh melemah tiba-tiba
- Bicara pelo atau sulit dipahami
- Kebas atau baal separuh tubuh
- Rabun atau penglihatan ganda mendadak
- Sakit kepala hebat yang muncul tiba-tiba

## Mengapa CT Scan kepala harus cepat?
CT Scan kepala tanpa kontras membedakan stroke perdarahan dari stroke sumbatan. Pembedaan ini menentukan terapi: obat penghancur bekuan darah hanya boleh diberikan bila tidak ada perdarahan dan masih dalam periode emas (umumnya beberapa jam pertama sejak gejala muncul).

## Pencegahan
Kendalikan tekanan darah, gula darah, dan kolesterol, berhenti merokok, aktif bergerak, serta rutin memeriksakan kesehatan.

Artikel ini untuk edukasi dan tidak menggantikan konsultasi dengan dokter.""",
    },
    {
        "slug": "kanker-paru-paru-deteksi-dini-dengan-ct-scan", "category": "kanker_paru", "modality_tag": "CT Scan",
        "featured": False, "title": "Kanker Paru-paru: Deteksi Dini dengan CT Scan",
        "summary": "CT Scan dosis rendah membantu menemukan kanker paru-paru lebih awal pada kelompok berisiko tinggi.",
        "body": """Kanker paru-paru sering tidak bergejala pada stadium awal sehingga banyak kasus baru ditemukan saat sudah lanjut. Deteksi dini meningkatkan peluang pengobatan yang berhasil.

## Siapa yang berisiko tinggi?
- Perokok aktif atau mantan perokok berat
- Usia di atas 50 tahun dengan riwayat merokok lama
- Paparan asap rokok, polusi, asbes, atau zat karsinogen di tempat kerja
- Riwayat kanker paru-paru dalam keluarga

## CT Scan dosis rendah (LDCT)
Pedoman internasional merekomendasikan skrining tahunan dengan CT Scan dosis rendah untuk kelompok berisiko tinggi tertentu. LDCT dapat menemukan nodul (bintil) kecil di paru. Sebagian besar nodul bukan kanker, sehingga dokter radiologi akan menilai ukuran, bentuk, dan perubahannya dari waktu ke waktu.

## Gejala yang perlu diperiksakan
Batuk lama yang tidak sembuh, batuk darah, sesak napas, nyeri dada, dan penurunan berat badan tanpa sebab.

Artikel ini untuk edukasi dan tidak menggantikan konsultasi dengan dokter.""",
    },
    {
        "slug": "kelainan-tulang-belakang-yang-perlu-diwaspadai", "category": "tulang_belakang", "modality_tag": "MRI",
        "featured": False, "title": "Kelainan Tulang Belakang yang Perlu Diwaspadai",
        "summary": "Kenali penyebab nyeri punggung, saraf terjepit, dan kapan MRI tulang belakang diperlukan.",
        "body": """Nyeri punggung sangat umum dan sebagian besar membaik dengan istirahat cukup, fisioterapi, dan perbaikan postur. Namun ada kelainan tulang belakang yang memerlukan pemeriksaan lebih lanjut.

## Kelainan yang sering ditemui
- Hernia nukleus pulposus (HNP) atau saraf terjepit
- Spondilosis (pengapuran) dan penyempitan kanal tulang belakang
- Skoliosis atau kelengkungan tulang belakang abnormal
- Patah tulang belakang akibat trauma atau osteoporosis

## Tanda bahaya (red flags)
- Kelemahan tungkai yang makin berat
- Gangguan buang air kecil atau besar
- Nyeri disertai demam, penurunan berat badan, atau riwayat kanker
- Nyeri hebat setelah jatuh atau kecelakaan

## Pemeriksaan pencitraan
MRI menjadi pilihan utama untuk menilai bantalan sendi, saraf, dan sumsum tulang belakang. CT Scan lebih unggul untuk melihat detail tulang, misalnya pada patah tulang.

Artikel ini untuk edukasi dan tidak menggantikan konsultasi dengan dokter.""",
    },
    {
        "slug": "pentingnya-ct-scan-untuk-kesehatan-jantung", "category": "jantung", "modality_tag": "CT Scan",
        "featured": False, "title": "Pentingnya CT Scan untuk Kesehatan Jantung",
        "summary": "CT Scan dapat membantu mendeteksi penyakit jantung koroner sejak dini melalui skor kalsium dan CT angiografi.",
        "body": """Penyakit jantung koroner terjadi akibat penyempitan pembuluh darah jantung oleh plak. Pemeriksaan CT kini menjadi salah satu cara non-invasif untuk menilai kondisi pembuluh koroner.

## Skor kalsium koroner (CAC)
CT tanpa kontras mengukur jumlah kalsium pada dinding pembuluh koroner. Skor yang lebih tinggi menunjukkan risiko kejadian jantung yang lebih besar dan membantu dokter menentukan perlunya terapi pencegahan.

## CT angiografi koroner (CCTA)
Dengan kontras, CT dapat menampilkan pembuluh koroner dan tingkat penyempitannya. Pemeriksaan ini bermanfaat pada pasien nyeri dada dengan risiko rendah hingga menengah.

## Kapan perlu ke dokter?
Segera ke IGD bila nyeri dada terasa berat, menjalar ke lengan, leher, atau rahang, disertai keringat dingin atau sesak napas.

Artikel ini untuk edukasi dan tidak menggantikan konsultasi dengan dokter.""",
    },
    {
        "slug": "pneumonia-kapan-perlu-ct-scan-toraks", "category": "pneumonia", "modality_tag": "CT Scan",
        "featured": False, "title": "Pneumonia: Kapan Perlu CT Scan Toraks?",
        "summary": "Rontgen dada adalah pemeriksaan awal pneumonia; CT Scan toraks membantu pada kasus berat atau tidak membaik.",
        "body": """Pneumonia adalah infeksi yang menyebabkan peradangan pada kantong udara paru. Penyebabnya bisa bakteri, virus, atau jamur.

## Gejala umum
- Demam, menggigil, dan batuk berdahak
- Sesak napas dan napas cepat
- Nyeri dada saat bernapas atau batuk

## Pemeriksaan pencitraan
Rontgen dada umumnya menjadi pemeriksaan awal. CT Scan toraks dipertimbangkan bila gejala berat, hasil rontgen tidak jelas, pasien tidak membaik dengan terapi, atau dicurigai komplikasi seperti abses dan efusi pleura.

## Pencegahan
Vaksinasi (influenza dan pneumokokus sesuai anjuran), cuci tangan, tidak merokok, serta menjaga daya tahan tubuh.

Artikel ini untuk edukasi dan tidak menggantikan konsultasi dengan dokter.""",
    },
    {
        "slug": "batu-ginjal-gejala-ct-scan-dan-peran-ai", "category": "batu_ginjal", "modality_tag": "CT Scan",
        "featured": True, "title": "Batu Ginjal: Gejala, CT Scan Tanpa Kontras, dan Peran AI",
        "summary": "CT Scan tanpa kontras adalah standar emas deteksi batu ginjal. ECO-RADIOLOGY membantu skrining dengan AI.",
        "body": """Batu ginjal (nefrolitiasis) terbentuk dari endapan mineral di dalam ginjal. Batu kecil bisa keluar sendiri, tetapi batu yang lebih besar dapat menyumbat saluran kemih.

## Gejala
- Nyeri hebat di pinggang atau perut samping yang hilang timbul (kolik)
- Kencing berdarah atau berwarna keruh
- Mual, muntah, serta demam bila disertai infeksi

## CT Scan tanpa kontras
CT Scan abdomen tanpa kontras merupakan pemeriksaan paling akurat untuk menemukan batu ginjal, menentukan ukuran dan lokasinya, serta menilai sumbatan (hidronefrosis).

## Peran AI di ECO-RADIOLOGY
ECO-RADIOLOGY memakai model AI hasil riset KK Desi Anggreani (ConvNeXt-Tiny) yang dilatih pada citra CT aksial ginjal. Pada data uji yang terpisah, model deteksi batu ginjal mencapai akurasi 98,6% per citra. Hasil AI ditampilkan bersama heatmap Grad-CAM, yang menandai area sorotan model dan bukan lokasi batu yang tervalidasi, sebagai alat bantu skrining; keputusan akhir tetap berada pada dokter radiologi.

## Pencegahan
Minum air putih cukup, batasi garam dan protein hewani berlebih, serta kontrol rutin bila pernah mengalami batu ginjal.

Artikel ini untuk edukasi dan tidak menggantikan konsultasi dengan dokter.""",
    },
]


def seed_articles(db: Session) -> None:
    if db.scalar(select(func.count(Article.id))):
        return
    for _index, item in enumerate(ARTICLES):
        db.add(Article(**item))
    db.commit()


def seed_superadmin(db: Session) -> None:
    settings = get_settings()
    if not settings.superadmin_password:
        return
    if db.scalar(select(User.id).where(User.role == "superadmin")):
        return
    db.add(User(name="Admin ECO-RADIOLOGY", email=settings.superadmin_email.lower(), role="superadmin",
                password_hash=hash_password(settings.superadmin_password)))
    db.commit()


# Identitas rumah sakit demo sengaja memakai nomor rekaan (awalan 00/DEMO) agar tidak tertukar dengan fasilitas sungguhan
DEMO_HOSPITALS = {
    "RS-DEMO01": dict(
        name="RSUD Demo Makassar", kind="Rumah Sakit", registry_code="0000001", service_type="Rumah Sakit Umum", hospital_class="B",
        ownership="Pemerintah Kota", nib="", license_number="DEMO/IZIN-RS/001", accreditation_status="terakreditasi",
        accreditation_body="KARS", accreditation_level="Paripurna", accreditation_number="DEMO-SERT/001",
        address="Jl. Perintis Kemerdekaan No. 1", village="Tamalanrea Indah", district="Tamalanrea", province_code="73",
        province="Sulawesi Selatan", regency_code="7371", city="Kota Makassar", postal_code="90245", phone="0411000001",
        email="info@rsud-demo.id", website="", director_name="dr. Direktur Demo, M.Kes", pic_name="Admin RSUD Demo",
        pic_position="Kepala Instalasi Radiologi", pic_phone="081200000001"),
    "RS-DEMO02": dict(
        name="RS Rujukan Demo Gowa", kind="Rumah Sakit", registry_code="0000002", service_type="Rumah Sakit Umum", hospital_class="C",
        ownership="Perusahaan swasta", nib="0000000000002", license_number="DEMO/IZIN-RS/002", accreditation_status="terakreditasi",
        accreditation_body="KARS", accreditation_level="Utama", accreditation_number="DEMO-SERT/002",
        address="Jl. Sultan Hasanuddin No. 2", village="Sungguminasa", district="Somba Opu", province_code="73",
        province="Sulawesi Selatan", regency_code="7306", city="Kabupaten Gowa", postal_code="92111", phone="0411000002",
        email="info@rs-rujukan-demo.id", website="", director_name="dr. Pimpinan Demo, MARS", pic_name="Admin RS Rujukan Demo",
        pic_position="Kepala Instalasi Radiologi", pic_phone="081200000002"),
}


def _demo_identity(code: str) -> dict:
    return {**DEMO_HOSPITALS[code], "accreditation_valid_until": date.today() + timedelta(days=3 * 365)}


def complete_demo_identity(db: Session) -> None:
    """Melengkapi data demo yang dibuat sebelum fitur terkait ada: identitas lengkap RS demo, tanda RS uji, dan catatan
    persetujuan pasien demo (tanpa catatan itu kartu QR dan rujukan pasien demo tidak dapat dibuka saat demonstrasi)."""
    from .privacy import record_consent
    from .services import audit

    for code in DEMO_HOSPITALS:
        hospital = db.scalar(select(Hospital).where(Hospital.code == code))
        if hospital is None:
            continue
        hospital.is_test = True
        if not hospital.license_number:
            for field, value in _demo_identity(code).items():
                setattr(hospital, field, value)
        staff = db.scalar(select(User).where(User.hospital_id == hospital.id, User.role == "petugas").order_by(User.created_at)) \
            or db.scalar(select(User).where(User.hospital_id == hospital.id).order_by(User.created_at))
        if staff is None:
            continue
        for patient in db.scalars(select(Patient).where(Patient.created_by_hospital_id == hospital.id)).all():
            if patient.consent is None:
                record_consent(db, patient, staff, {"consent_by": "pasien", "guardian_name": "", "consent_method": "tertulis",
                                                    "consent_obtained_by": staff.name})
                audit(db, "persetujuan_pasien", staff, patient_id=patient.id, hospital_id=hospital.id,
                      detail="data demo: persetujuan dilengkapi otomatis untuk pasien demo")
    db.commit()


def seed_demo(db: Session) -> None:
    from .codes import new_accession
    from .services import create_patient, enqueue, unique_code
    from .storage import get_storage

    settings = get_settings()
    if not settings.seed_demo or not settings.demo_password:
        return
    if db.scalar(select(Hospital.id).where(Hospital.code == "RS-DEMO01")):
        complete_demo_identity(db)
        return
    origin = Hospital(code="RS-DEMO01", status="active", is_test=True, **_demo_identity("RS-DEMO01"))
    target = Hospital(code="RS-DEMO02", status="active", is_test=True, **_demo_identity("RS-DEMO02"))
    db.add_all([origin, target])
    db.flush()
    password = hash_password(settings.demo_password)
    users = [
        User(hospital_id=origin.id, name="Admin RSUD Demo", email="admin@rsud-demo.id", role="admin", password_hash=password),
        User(hospital_id=origin.id, name="dr. Radiolog Demo, Sp.Rad", email="dokter@rsud-demo.id", role="dokter", password_hash=password),
        User(hospital_id=origin.id, name="Petugas Radiologi", email="petugas@rsud-demo.id", role="petugas", password_hash=password),
        User(hospital_id=target.id, name="Admin RS Rujukan", email="admin@rs-rujukan-demo.id", role="admin", password_hash=password),
        User(hospital_id=target.id, name="dr. Radiolog Rujukan, Sp.Rad", email="dokter@rs-rujukan-demo.id", role="dokter", password_hash=password),
    ]
    db.add_all(users)
    db.flush()
    patient = create_patient(db, hospital_id=origin.id, user=users[2], name="Andi Pratama", nik=None,
                             birth_date=date(1993, 6, 15), sex="L", phone="081200000000", address="Jl. Pendidikan No. 10, Makassar")
    from .privacy import record_consent

    record_consent(db, patient, users[2], {"consent_by": "pasien", "guardian_name": "", "consent_method": "tertulis",
                                           "consent_obtained_by": users[2].name})
    samples = BASE_DIR / "samples"
    storage = get_storage()
    for offset, (filename, note) in enumerate([("ct-ginjal-nonstone.jpg", "Kontrol nyeri pinggang"),
                                               ("ct-ginjal-stone.jpg", "Nyeri pinggang kiri hilang timbul, curiga batu ginjal")]):
        path: Path = samples / filename
        if not path.exists():
            continue
        study = Study(accession=unique_code(db, Study.accession, new_accession), patient_id=patient.id, hospital_id=origin.id,
                      modality="CT", region="ginjal", study_date=date.today() - timedelta(days=7 - offset * 6), clinical_info=note,
                      uploaded_by_id=users[2].id, meta={"mode": "deteksi"}, status="diproses")
        db.add(study)
        db.flush()
        key = f"studies/{study.id}/original/{filename}"
        data = path.read_bytes()
        storage.put_bytes(key, data, "image/jpeg")
        import hashlib

        db.add(StudyFile(study_id=study.id, filename=filename, object_key=key, content_type="image/jpeg", size=len(data),
                         sha256=hashlib.sha256(data).hexdigest(), kind="image"))
        enqueue(db, "process", study.id)
    db.commit()
    log.info("Data demo dibuat")


def seed(db: Session) -> None:
    seed_superadmin(db)
    seed_articles(db)
    seed_demo(db)
