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
    "kidney_cae": "AI Batu Ginjal (CNN Autoencoder – riset KK Desi)",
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
