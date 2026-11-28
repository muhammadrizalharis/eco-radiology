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
