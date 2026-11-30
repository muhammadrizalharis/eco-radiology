from __future__ import annotations

MODALITIES = {"CT": "CT Scan", "MRI": "MRI"}

REGIONS = {
    "kepala": "Kepala / Otak",
    "leher": "Leher",
    "thorax": "Thorax / Paru",
    "jantung": "Jantung",
    "abdomen": "Abdomen",
    "ginjal": "Ginjal / Saluran Kemih",
    "hati": "Hati / Hepatobilier",
    "pankreas": "Pankreas",
    "pelvis": "Pelvis",
    "tulang_belakang": "Tulang Belakang",
    "muskuloskeletal": "Muskuloskeletal",
    "lainnya": "Lainnya",
}

REGIONS_EN = {
    "kepala": "head / brain", "leher": "neck", "thorax": "chest / lungs", "jantung": "heart",
    "abdomen": "abdomen", "ginjal": "kidneys / urinary tract", "hati": "liver / hepatobiliary",
    "pankreas": "pancreas", "pelvis": "pelvis", "tulang_belakang": "spine",
    "muskuloskeletal": "musculoskeletal", "lainnya": "body",
}

KIDNEY_REGIONS = {"ginjal", "abdomen"}

# Nama "Jenis Pemeriksaan" seperti di desain (Brain CT Scan, ...), per modalitas & region.
EXAM_NAMES = {
    "kepala": ("Brain CT Scan", "Brain MRI"), "leher": ("Neck CT Scan", "Neck MRI"), "thorax": ("Chest CT Scan", "Chest MRI"),
    "jantung": ("Cardiac CT Scan", "Cardiac MRI"), "abdomen": ("Abdomen CT Scan", "Abdomen MRI"),
    "ginjal": ("Kidney CT Scan", "Kidney MRI"), "hati": ("Liver CT Scan", "Liver MRI"), "pankreas": ("Pancreas CT Scan", "Pancreas MRI"),
    "pelvis": ("Pelvis CT Scan", "Pelvis MRI"), "tulang_belakang": ("Spine CT Scan", "Spine MRI"),
    "muskuloskeletal": ("Musculoskeletal CT Scan", "Musculoskeletal MRI"), "lainnya": ("CT Scan (region lain)", "MRI (region lain)"),
}

# Model spesialis per (modalitas, region); urutan = utama → pendukung.
SPECIALIST_TASKS = {
    ("CT", "kepala"): ["stroke_ct"],
    ("MRI", "kepala"): ["brain_tumor_mri"],
    ("CT", "thorax"): ["lung_cancer_ct", "covid_ct"],
    ("CT", "ginjal"): ["kidney_ct4", "kidney_stone_ct"],
    ("CT", "abdomen"): ["kidney_ct4", "kidney_stone_ct"],
}

# Penyakit spesifik per kelas model spesialis. Kode ICD-10 (WHO) = saran awal; kode final ditetapkan dokter.
DISEASES = {
    "Hemorrhagic": {"name": "Stroke Hemoragik (Perdarahan Intrakranial)", "icd10": "I62.9", "organ": "Otak",
                    "about": "Pecahnya pembuluh darah di dalam rongga kepala sehingga darah menumpuk dan menekan jaringan otak. "
                             "Pada CT tanpa kontras tampak sebagai area hiperdens (lebih terang).",
                    "advice": "Kegawatdaruratan neurologis: segera konsultasi spesialis saraf/bedah saraf dan kendalikan tekanan darah.",
                    "urgent": True},
    "Ischemic": {"name": "Stroke Iskemik (Infark Serebri)", "icd10": "I63.9", "organ": "Otak",
                 "about": "Sumbatan aliran darah ke sebagian otak sehingga jaringan otak mengalami infark. Pada CT tampak area hipodens "
                          "(lebih gelap); pada jam-jam awal CT dapat masih tampak normal.",
                 "advice": "Kegawatdaruratan neurologis: evaluasi segera oleh spesialis saraf (pertimbangan terapi reperfusi sesuai onset).",
                 "urgent": True},
    "Glioma": {"name": "Tumor Otak — Glioma", "icd10": "C71.9", "organ": "Otak",
               "about": "Tumor yang berasal dari sel glia jaringan otak; derajat keganasannya bervariasi dari derajat rendah hingga glioblastoma.",
               "advice": "Rujuk ke bedah saraf/onkologi; konfirmasi dengan MRI kontras dan pemeriksaan histopatologi."},
    "Meningioma": {"name": "Tumor Otak — Meningioma", "icd10": "D32.0", "organ": "Otak",
                   "about": "Tumor yang tumbuh dari selaput pembungkus otak (meningen); umumnya jinak dan tumbuh lambat.",
                   "advice": "Konsultasi bedah saraf untuk observasi berkala atau tindakan sesuai ukuran dan gejala."},
    "Pituitary": {"name": "Tumor Hipofisis (Adenoma Pituitari)", "icd10": "D35.2", "organ": "Otak",
                  "about": "Tumor, umumnya jinak, pada kelenjar hipofisis di dasar otak; dapat mengganggu produksi hormon atau menekan saraf penglihatan.",
                  "advice": "Konsultasi bedah saraf dan endokrinologi; periksa kadar hormon dan lapang pandang."},
    "Adenocarcinoma": {"name": "Kanker Paru — Adenokarsinoma", "icd10": "C34.9", "organ": "Paru",
                       "about": "Jenis kanker paru bukan sel kecil (NSCLC) yang paling sering; umumnya tumbuh di bagian tepi (perifer) paru.",
                       "advice": "Rujuk ke spesialis paru/onkologi; konfirmasi dengan biopsi dan lakukan staging."},
    "Large cell carcinoma": {"name": "Kanker Paru — Karsinoma Sel Besar", "icd10": "C34.9", "organ": "Paru",
                             "about": "Kanker paru bukan sel kecil yang cenderung tumbuh cepat dan dapat muncul di bagian mana pun dari paru.",
                             "advice": "Rujuk ke spesialis paru/onkologi; konfirmasi dengan biopsi dan lakukan staging."},
    "Squamous cell carcinoma": {"name": "Kanker Paru — Karsinoma Sel Skuamosa", "icd10": "C34.9", "organ": "Paru",
                                "about": "Kanker paru bukan sel kecil yang sering berada di dekat saluran napas utama (sentral); berkaitan erat dengan merokok.",
                                "advice": "Rujuk ke spesialis paru/onkologi; konfirmasi dengan bronkoskopi/biopsi dan lakukan staging."},
    "COVID": {"name": "Pneumonia COVID-19", "icd10": "U07.1", "organ": "Paru",
              "about": "Peradangan paru akibat infeksi SARS-CoV-2; pada CT khas berupa ground-glass opacity bilateral di bagian tepi paru.",
              "advice": "Konfirmasi dengan RT-PCR/antigen; tata laksana dan isolasi sesuai derajat klinis."},
    "Cyst": {"name": "Kista Ginjal", "icd10": "N28.1", "organ": "Ginjal",
             "about": "Kantong berisi cairan pada ginjal; sebagian besar berupa kista sederhana yang jinak.",
             "advice": "Radiolog menilai klasifikasi Bosniak; kista sederhana umumnya cukup dipantau."},
    "Stone": {"name": "Batu Ginjal (Nefrolitiasis)", "icd10": "N20.0", "organ": "Ginjal",
              "about": "Endapan mineral padat di dalam ginjal; tampak hiperdens (sangat terang) pada CT.",
              "advice": "Konsultasi urologi; tata laksana bergantung pada ukuran dan lokasi batu."},
    "Tumor": {"name": "Tumor / Massa Ginjal", "icd10": "D41.0", "organ": "Ginjal",
              "about": "Massa padat pada ginjal yang dapat jinak maupun ganas (misalnya karsinoma sel ginjal).",
              "advice": "Rujuk ke urologi; karakterisasi dengan CT/MRI kontras multifase."},
}
NORMAL_NAMES = {"Normal": "Normal (tidak tampak kelainan)", "No tumor": "Tidak tampak tumor otak",
                "Non-COVID": "Tidak tampak pola pneumonia COVID-19", "Non-Stone": "Tidak tampak batu ginjal"}


def disease(cls: str) -> dict:
    """Info penyakit spesifik untuk satu kelas model; kelas normal → {'normal': True}."""
    if cls in DISEASES:
        return {"class": cls, "normal": False, **DISEASES[cls]}
    return {"class": cls, "normal": True, "name": NORMAL_NAMES.get(cls, cls), "icd10": "", "about": "", "advice": ""}


def consistency_note(results) -> str | None:
    """Peringatan bila dua model ginjal menjawab berbeda untuk batu ginjal.

    Pada uji lintas-dataset (notebook paper 06) akurasi model ginjal turun pada citra dari sumber lain, sehingga ketidaksepakatan harus terlihat oleh dokter.
    """
    done = {r.engine.split(":", 1)[-1]: r.details for r in results if r.status == "selesai" and r.details}
    a, b = done.get("kidney_ct4"), done.get("kidney_stone_ct")
    if a and b and (a.get("class") == "Stone") != (b.get("class") == "Stone"):
        return (f"Dua model ginjal memberi jawaban berbeda tentang batu ginjal ({a.get('title')}: {a.get('display')}; {b.get('title')}: {b.get('display')}). "
                "Pada pengujian, akurasi model ginjal turun pada citra dari sumber lain; hasil ini wajib ditelaah dokter.")
    return None


# Uji sistem stroke terpasang pada foto HP layar CT kepala dari satu rumah sakit (notebook paper 06b)
PHOTO_TEST = {"photos": 430, "sensitivity": "53,7"}


def photo_note(study) -> str | None:
    """Peringatan bila citra pemeriksaan berasal dari kamera (foto layar), bukan dari ekspor CT/MRI.

    Model dilatih dan divalidasi pada citra hasil ekspor. Pada foto layar kinerjanya jauh lebih rendah, jadi hasil dari foto
    tidak boleh tampil seolah-olah sama andalnya."""
    meta = study.meta or {}
    count = int(meta.get("camera_photos") or meta.get("photo_cropped") or 0)
    if not count:
        return None
    total = int(meta.get("original_slices") or study.num_slices or count)
    scope = "" if count >= total else f"{count} dari {total} citra berupa foto kamera. "
    return (f"{scope}Model divalidasi pada citra hasil ekspor, bukan foto. Pada uji {PHOTO_TEST['photos']} foto HP layar CT kepala, "
            f"sistem stroke hanya menandai {PHOTO_TEST['sensitivity']}% foto berlabel stroke. Hasil normal tidak menyingkirkan kelainan. "
            "Unggah DICOM atau citra ekspor bila tersedia.")


def exam_label(modality: str, region: str) -> str:
    names = EXAM_NAMES.get(region)
    if not names:
        return f"{MODALITIES.get(modality, modality)} {REGIONS.get(region, region)}"
    return names[1] if modality == "MRI" else names[0]


def exam_options(modality: str) -> list[tuple[str, str, bool]]:
    """[(region, label, ada_model_spesialis)] — region dengan model spesialis ditampilkan lebih dulu."""
    rows = [(r, exam_label(modality, r), (modality, r) in SPECIALIST_TASKS) for r in REGIONS]
    return sorted(rows, key=lambda x: (not x[2], list(REGIONS).index(x[0])))

ANALYSIS_MODES = {
    "deteksi": "Deteksi Penyakit (AI spesialis + AI umum)",
    "deskripsi": "Deskripsi Temuan (AI umum saja)",
}

STUDY_STATUS = {
    "unggah": ("Menunggu unggahan", "muted"),
    "diproses": ("Diproses", "warn"),
    "analisis_ai": ("Analisis AI", "warn"),
    "menunggu_diagnosa": ("Menunggu dokter", "info"),
    "final": ("Selesai", "ok"),
    "gagal": ("Gagal", "danger"),
}

AI_STATUS = {
    "antri": ("Antri", "muted"),
    "proses": ("Diproses", "warn"),
    "selesai": ("Selesai", "ok"),
    "gagal": ("Gagal", "danger"),
    "dilewati": ("Dilewati", "muted"),
}

AI_ENGINES = {
    "medgemma": "AI Radiologi Umum (MedGemma)",
}

ROLES = {
    "superadmin": "Super Admin",
    "admin": "Admin RS",
    "dokter": "Dokter / Radiolog",
    "petugas": "Petugas / Radiografer",
}

HOSPITAL_KINDS = ["Rumah Sakit", "Klinik", "Puskesmas", "Laboratorium Radiologi"]

HOSPITAL_STATUS = {
    "pending": ("Menunggu verifikasi", "warn"),
    "active": ("Aktif", "ok"),
    "suspended": ("Dinonaktifkan", "danger"),
}

REFERRAL_STATUS = {
    "dikirim": ("Dikirim", "warn"),
    "diterima": ("Diterima", "info"),
    "ditolak": ("Ditolak", "danger"),
    "selesai": ("Selesai", "ok"),
}

URGENCY = {"biasa": ("Biasa", "muted"), "segera": ("Segera", "warn"), "darurat": ("Darurat", "danger")}

ACCESS_VIA = {"pendaftaran": "Pendaftar", "barcode": "Scan barcode", "rujukan": "Rujukan"}

ARTICLE_CATEGORIES = {
    "tumor_otak": "Tumor Otak",
    "stroke": "Stroke",
    "kanker_paru": "Kanker Paru-paru",
    "tulang_belakang": "Kelainan Tulang Belakang",
    "jantung": "Penyakit Jantung",
    "pneumonia": "Pneumonia",
    "batu_ginjal": "Batu Ginjal",
    "lainnya": "Lainnya",
}

MONTHS_ID = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]
MONTHS_ID_LONG = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus",
                  "September", "Oktober", "November", "Desember"]
