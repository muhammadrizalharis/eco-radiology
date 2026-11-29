"""Identitas resmi fasilitas kesehatan: pilihan formulir, validasi isian, dan catatan bagi verifikator.

Dasar aturan (diperiksa November 2026):
- Kode Rumah Sakit: tujuh digit; dua digit pertama kode provinsi, dua digit berikutnya kode kabupaten/kota
  (kodefikasi BPS), tiga digit terakhir nomor urut (Kepmenkes 844/2006). Tiga digit terakhir bukan digit periksa,
  dan kode lama tidak diubah saat wilayah dimekarkan, jadi awalan hanya dipakai sebagai catatan, bukan penolakan.
- Lembaga akreditasi rumah sakit: Kepmenkes HK.01.07/MENKES/321/2026.
- Tingkat kelulusan: Paripurna, Utama, Madya (Keputusan Dirjen Pelayanan Kesehatan HK.02.02/D/43961/2024);
  Dasar dan Perdana berasal dari skema sebelumnya.
- Sertifikat akreditasi berlaku empat tahun (Permenkes 12/2020).
- NIB: tiga belas digit; nomor izin dari OSS adalah NIB ditambah empat digit.
- Daftar provinsi dan kabupaten/kota: Badan Pusat Statistik (lihat scripts/perbarui_wilayah.py).
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

HOSPITAL = "Rumah Sakit"
KINDS = [HOSPITAL, "Klinik", "Puskesmas", "Laboratorium Radiologi"]
SERVICE_TYPES = ["Rumah Sakit Umum", "Rumah Sakit Khusus"]
CLASSES = ["A", "B", "C", "D", "D Pratama", "Non Kelas", "Belum ditetapkan"]
GOVERNMENT_OWNERS = ["Kementerian Kesehatan", "Kementerian/Lembaga lain", "Pemerintah Provinsi", "Pemerintah Kabupaten",
                     "Pemerintah Kota", "TNI AD", "TNI AL", "TNI AU", "POLRI"]
PRIVATE_OWNERS = ["BUMN", "Perusahaan swasta", "Yayasan/organisasi sosial atau keagamaan", "Perorangan", "Swasta lainnya"]
OWNERSHIPS = GOVERNMENT_OWNERS + PRIVATE_OWNERS
ACCREDITATION_STATUS = {
    "terakreditasi": "Terakreditasi",
    "proses": "Sedang proses akreditasi/re-akreditasi",
    "belum": "Belum terakreditasi",
}
OTHER_BODY = "Lainnya"
HOSPITAL_ACCREDITATION_BODIES = {
    "KARS": "Komisi Akreditasi Rumah Sakit",
    "LAFKI": "Lembaga Akreditasi Fasilitas Kesehatan Indonesia",
    "LARS-DHP": "Lembaga Akreditasi Rumah Sakit Damar Husada Paripurna",
    "LAM-KPRS": "Lembaga Akreditasi Mutu Keselamatan Pasien Rumah Sakit",
    "LARSI": "Lembaga Akreditasi Rumah Sakit Indonesia",
    "BAMUTU RS": "Badan Akreditasi Mutu Rumah Sakit",
    "LAL-KES": "Lembaga Akreditasi Layanan Kesehatan",
    "LARSQI": "Lembaga Akreditasi Rumah Sakit Quantum Indonesia",
}
ACCREDITATION_LEVELS = ["Paripurna", "Utama", "Madya", "Dasar", "Perdana"]
SIRS_PROFILE_URL = "https://sirs.kemkes.go.id/fo/home/profile_rs/{code}"
# Dua digit awal Kode RS yang dipakai RS Online (termasuk awalan lama: 20 Kepulauan Riau, 93–96 Papua)
KNOWN_CODE_PREFIXES = {*range(11, 22), *range(31, 37), 51, 52, 53, *range(61, 66), *range(71, 77), 81, 82, *range(91, 98)}

REGION_FILE = Path(__file__).resolve().parent / "static" / "data" / "wilayah.json"
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")
HOST_RE = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+")

# Isian yang hanya boleh diubah Super Admin setelah fasilitas terdaftar
LOCKED_FIELDS = ("name", "kind", "registry_code", "ownership")
FACILITY_FIELDS = ("name", "kind", "registry_code", "service_type", "specialty", "hospital_class", "ownership", "nib",
                   "license_number", "license_valid_until", "accreditation_status", "accreditation_body",
                   "accreditation_level", "accreditation_number", "accreditation_valid_until", "address", "village",
                   "district", "province_code", "province", "regency_code", "city", "postal_code", "phone", "email",
                   "website", "director_name", "pic_name", "pic_position", "pic_phone")


@lru_cache
def regions() -> dict:
    data = json.loads(REGION_FILE.read_text(encoding="utf-8"))
    provinces = {p["kode"]: p for p in data["provinsi"]}
    regencies = {r["kode"]: {**r, "provinsi": p["kode"]} for p in data["provinsi"] for r in p["kabkota"]}
    return {"provinces": provinces, "regencies": regencies, "list": data["provinsi"], "source": data["sumber"]}


def form_options() -> dict:
    return {"kinds": KINDS, "service_types": SERVICE_TYPES, "classes": CLASSES, "government_owners": GOVERNMENT_OWNERS,
            "private_owners": PRIVATE_OWNERS, "accreditation_status": ACCREDITATION_STATUS,
            "accreditation_bodies": HOSPITAL_ACCREDITATION_BODIES, "other_body": OTHER_BODY,
            "accreditation_levels": ACCREDITATION_LEVELS, "provinces": regions()["list"], "hospital": HOSPITAL}


def _text(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _digits(value: object) -> str:
    return re.sub(r"[\s.\-/]", "", str(value or ""))


def normalize_phone(value: object) -> str:
    """Membuang pemisah dan mengubah awalan +62/62 menjadi 0."""
    phone = re.sub(r"[\s.\-()]", "", str(value or ""))
    if phone.startswith("+62"):
        phone = "0" + phone[3:]
    elif phone.startswith("62") and len(phone) >= 10:
        phone = "0" + phone[2:]
    return phone


def is_phone(phone: str) -> bool:
    return bool(re.fullmatch(r"0[2-9]\d{7,11}", phone) or re.fullmatch(r"1500\d{3}|150\d{3}|140\d{2}", phone))


def is_mobile(phone: str) -> bool:
    return bool(re.fullmatch(r"08\d{8,11}", phone))


def _date(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value or "").strip())
    except ValueError:
        return None


def validate_facility(raw: dict, *, today: date | None = None) -> tuple[dict, dict[str, str]]:
    """Mengembalikan (isian yang sudah dirapikan, kesalahan per nama isian)."""
    today = today or date.today()
    errors: dict[str, str] = {}
    clean: dict[str, object] = {}

    name = _text(raw.get("name"))
    if len(name) < 5:
        errors["name"] = "Tulis nama resmi fasilitas sesuai izin, minimal 5 karakter."
    elif len(name) > 200:
        errors["name"] = "Nama terlalu panjang (maksimal 200 karakter)."
    clean["name"] = name

    kind = _text(raw.get("kind"))
    if kind not in KINDS:
        errors["kind"] = "Pilih jenis fasilitas."
    clean["kind"] = kind
    is_hospital = kind == HOSPITAL

    code = _digits(raw.get("registry_code")) if is_hospital else _text(raw.get("registry_code"))
    if is_hospital:
        if not code:
            errors["registry_code"] = "Kode Rumah Sakit wajib diisi."
        elif not re.fullmatch(r"\d{7}", code):
            errors["registry_code"] = "Kode Rumah Sakit terdiri dari tepat 7 digit angka, misalnya 7371026."
    elif code and not re.fullmatch(r"[A-Za-z0-9 .\-/]{3,20}", code):
        errors["registry_code"] = "Kode fasilitas hanya boleh berisi huruf dan angka, 3–20 karakter."
    clean["registry_code"] = code

    service_type, specialty, hospital_class = _text(raw.get("service_type")), _text(raw.get("specialty")), _text(raw.get("hospital_class"))
    if is_hospital:
        if service_type not in SERVICE_TYPES:
            errors["service_type"] = "Pilih jenis pelayanan rumah sakit."
        if service_type == "Rumah Sakit Khusus" and len(specialty) < 3:
            errors["specialty"] = "Tulis kekhususannya, misalnya Ibu dan Anak, Mata, atau Jiwa."
        if service_type != "Rumah Sakit Khusus":
            specialty = ""
        if hospital_class not in CLASSES:
            errors["hospital_class"] = "Pilih kelas rumah sakit. Pilih “Belum ditetapkan” bila belum ada."
    else:
        service_type = specialty = hospital_class = ""
    clean.update(service_type=service_type, specialty=specialty[:100], hospital_class=hospital_class)

    ownership = _text(raw.get("ownership"))
    if ownership not in OWNERSHIPS:
        errors["ownership"] = "Pilih kepemilikan fasilitas."
    clean["ownership"] = ownership

    nib = _digits(raw.get("nib"))
    if nib:
        if not nib.isdigit():
            errors["nib"] = "NIB hanya berisi angka."
        elif len(nib) == 17:
            errors["nib"] = "Itu nomor izin (17 digit). NIB adalah 13 digit pertamanya."
        elif len(nib) != 13:
            errors["nib"] = f"NIB terdiri dari 13 digit; yang diisi {len(nib)} digit."
    elif ownership in PRIVATE_OWNERS:
        errors["nib"] = "NIB wajib diisi untuk fasilitas non-pemerintah."
    clean["nib"] = nib

    license_number = _text(raw.get("license_number"))
    if len(license_number) < 5:
        errors["license_number"] = "Tulis nomor izin operasional atau perizinan berusaha sesuai dokumennya."
    elif len(license_number) > 100:
        errors["license_number"] = "Nomor izin terlalu panjang (maksimal 100 karakter)."
    clean["license_number"] = license_number

    license_until_raw = _text(raw.get("license_valid_until"))
    license_until = _date(license_until_raw)
    if license_until_raw and license_until is None:
        errors["license_valid_until"] = "Tanggal tidak valid."
    elif license_until and not (date(2000, 1, 1) <= license_until <= today + timedelta(days=366 * 10)):
        errors["license_valid_until"] = "Periksa tahun masa berlaku izin."
    clean["license_valid_until"] = license_until

    status = _text(raw.get("accreditation_status"))
    body, body_other = _text(raw.get("accreditation_body")), _text(raw.get("accreditation_body_other"))
    level, number = _text(raw.get("accreditation_level")), _text(raw.get("accreditation_number"))
    valid_raw = _text(raw.get("accreditation_valid_until"))
    valid_until = _date(valid_raw)
    if status not in ACCREDITATION_STATUS:
        errors["accreditation_status"] = "Pilih status akreditasi."
    if status == "terakreditasi":
        if is_hospital and body in HOSPITAL_ACCREDITATION_BODIES:
            pass
        elif (not is_hospital or body == OTHER_BODY) and 2 <= len(body_other) <= 120:
            body = body_other
        elif is_hospital and body != OTHER_BODY:
            errors["accreditation_body"] = "Pilih lembaga akreditasi."
        else:
            errors["accreditation_body_other"] = "Tulis nama lembaga akreditasi."
        if level not in ACCREDITATION_LEVELS:
            errors["accreditation_level"] = "Pilih tingkat kelulusan."
        if not 3 <= len(number) <= 100:
            errors["accreditation_number"] = "Tulis nomor sertifikat akreditasi sesuai dokumennya."
        if valid_until is None:
            errors["accreditation_valid_until"] = "Isi tanggal akhir masa berlaku sertifikat."
        elif valid_until < today:
            errors["accreditation_valid_until"] = "Sertifikat sudah lewat masa berlakunya. Pilih status “Sedang proses akreditasi/re-akreditasi”."
        elif valid_until > today + timedelta(days=366 * 5):
            errors["accreditation_valid_until"] = "Sertifikat akreditasi berlaku empat tahun; periksa tahunnya."
    else:
        body = level = number = ""
        valid_until = None
    clean.update(accreditation_status=status, accreditation_body=body, accreditation_level=level,
                 accreditation_number=number, accreditation_valid_until=valid_until)

    address = _text(raw.get("address"))
    if len(address) < 8:
        errors["address"] = "Tulis alamat lengkap: nama jalan dan nomor."
    clean["address"] = address[:300]
    for field, label in (("village", "kelurahan/desa"), ("district", "kecamatan")):
        value = _text(raw.get(field))
        if len(value) < 3:
            errors[field] = f"Isi nama {label}."
        clean[field] = value[:100]

    known = regions()
    province_code, regency_code = _text(raw.get("province_code")), _text(raw.get("regency_code"))
    province, regency = known["provinces"].get(province_code), known["regencies"].get(regency_code)
    if province is None:
        errors["province_code"] = "Pilih provinsi."
    if regency is None:
        errors["regency_code"] = "Pilih kabupaten/kota."
    elif province is not None and regency["provinsi"] != province_code:
        errors["regency_code"] = f"{regency['nama']} tidak berada di {province['nama']}."
    clean.update(province_code=province_code if province else "", province=province["nama"] if province else "",
                 regency_code=regency_code if regency else "", city=regency["nama"] if regency else "")

    postal_code = _digits(raw.get("postal_code"))
    if not re.fullmatch(r"\d{5}", postal_code):
        errors["postal_code"] = "Kode pos terdiri dari 5 digit angka."
    clean["postal_code"] = postal_code

    phone = normalize_phone(raw.get("phone"))
    if not is_phone(phone):
        errors["phone"] = "Tulis nomor telepon lengkap dengan kode area, misalnya 0411-872120."
    clean["phone"] = phone

    email = _text(raw.get("email")).lower()
    if not EMAIL_RE.fullmatch(email) or len(email) > 200:
        errors["email"] = "Email resmi fasilitas tidak valid."
    clean["email"] = email

    website = _text(raw.get("website")).lower()
    if website:
        host = re.sub(r"^https?://", "", website).split("/")[0]
        if " " in website or not HOST_RE.fullmatch(host) or len(website) > 200:
            errors["website"] = "Alamat situs tidak valid, contoh: rsud-contoh.go.id"
        elif not website.startswith(("http://", "https://")):
            website = "https://" + website
    clean["website"] = website

    director = _text(raw.get("director_name"))
    if len(director) < 3:
        errors["director_name"] = "Isi nama direktur atau pimpinan fasilitas."
    clean["director_name"] = director[:200]

    pic_name, pic_position = _text(raw.get("pic_name")), _text(raw.get("pic_position"))
    if len(pic_name) < 3:
        errors["pic_name"] = "Isi nama lengkap penanggung jawab akun."
    if len(pic_position) < 3:
        errors["pic_position"] = "Isi jabatan penanggung jawab akun di fasilitas ini."
    pic_phone = normalize_phone(raw.get("pic_phone"))
    if not is_mobile(pic_phone):
        errors["pic_phone"] = "Tulis nomor HP/WhatsApp aktif, misalnya 081234567890."
    clean.update(pic_name=pic_name[:200], pic_position=pic_position[:100], pic_phone=pic_phone)
    return clean, errors


def is_complete(hospital) -> bool:
    """Apakah identitas resmi sudah diisi (fasilitas lama terdaftar sebelum formulir lengkap ada)."""
    return bool(hospital.license_number and hospital.province_code and hospital.accreditation_status)


def verification_notes(hospital, *, today: date | None = None) -> list[tuple[str, str]]:
    """Catatan otomatis untuk Super Admin: ('ok' | 'info' | 'warn', teks). Tidak pernah menolak pendaftaran."""
    today = today or date.today()
    if not is_complete(hospital):
        return [("warn", "Fasilitas ini terdaftar sebelum formulir identitas lengkap berlaku. Minta admin fasilitas melengkapinya di Pengaturan → Profil RS.")]
    notes: list[tuple[str, str]] = []
    code = hospital.registry_code
    if hospital.kind == HOSPITAL:
        if not code:
            notes.append(("warn", "Kode Rumah Sakit kosong."))
        elif not re.fullmatch(r"\d{7}", code):
            notes.append(("warn", "Kode Rumah Sakit tidak berformat 7 digit."))
        elif code == "9999999":
            notes.append(("warn", "Kode 9999999 adalah data uji RS Online, bukan rumah sakit sungguhan."))
        elif int(code[:2]) not in KNOWN_CODE_PREFIXES:
            notes.append(("warn", f"Dua digit awal Kode RS ({code[:2]}) bukan kode provinsi yang dikenal."))
        elif code[:4] == hospital.regency_code:
            notes.append(("ok", f"Awalan Kode RS ({code[:4]}) sama dengan kode BPS {hospital.city}."))
        else:
            notes.append(("info", f"Awalan Kode RS ({code[:4]}) berbeda dari kode BPS {hospital.city} ({hospital.regency_code}). "
                                  "Ini wajar pada rumah sakit lama atau daerah pemekaran; cocokkan nama dan alamatnya di RS Online."))
    if not hospital.nib:
        notes.append(("info", "NIB tidak diisi (diperbolehkan untuk fasilitas milik pemerintah)."))
    if hospital.license_valid_until and hospital.license_valid_until < today:
        notes.append(("warn", f"Masa berlaku izin yang diisi sudah lewat ({hospital.license_valid_until:%d-%m-%Y})."))
    if hospital.accreditation_status == "terakreditasi":
        until = hospital.accreditation_valid_until
        if until and until < today:
            notes.append(("warn", f"Sertifikat akreditasi sudah lewat masa berlakunya ({until:%d-%m-%Y})."))
        elif until and until < today + timedelta(days=180):
            notes.append(("info", f"Sertifikat akreditasi berakhir dalam waktu dekat ({until:%d-%m-%Y})."))
        if hospital.kind == HOSPITAL and hospital.accreditation_body not in HOSPITAL_ACCREDITATION_BODIES:
            notes.append(("info", f"Lembaga akreditasi “{hospital.accreditation_body}” tidak ada dalam daftar Kepmenkes 321/2026."))
        if hospital.accreditation_level in {"Dasar", "Perdana"} and hospital.kind == HOSPITAL:
            notes.append(("info", f"Tingkat “{hospital.accreditation_level}” berasal dari skema akreditasi sebelumnya."))
    else:
        notes.append(("info", f"Status akreditasi: {ACCREDITATION_STATUS.get(hospital.accreditation_status, '—')}."))
    if is_mobile(hospital.phone):
        notes.append(("info", "Telepon fasilitas yang diisi adalah nomor seluler."))
    if hospital.email.split("@")[-1] in {"gmail.com", "yahoo.com", "yahoo.co.id", "outlook.com", "hotmail.com"}:
        notes.append(("info", "Email fasilitas memakai layanan email umum, bukan domain instansi."))
    return notes


def sirs_url(hospital) -> str | None:
    if hospital.kind == HOSPITAL and re.fullmatch(r"\d{7}", hospital.registry_code or ""):
        return SIRS_PROFILE_URL.format(code=hospital.registry_code)
    return None


def form_values(hospital) -> dict[str, str]:
    """Nilai isian formulir dari data tersimpan (tanggal menjadi teks ISO; lembaga di luar daftar menjadi “Lainnya”)."""
    values = {}
    for field in FACILITY_FIELDS:
        value = getattr(hospital, field)
        values[field] = value.isoformat() if isinstance(value, date) else (value or "")
    body = values["accreditation_body"]
    if body and (hospital.kind != HOSPITAL or body not in HOSPITAL_ACCREDITATION_BODIES):
        values["accreditation_body"], values["accreditation_body_other"] = OTHER_BODY, body
    return values


def locked_fields(hospital, *, superadmin: bool) -> list[str]:
    """Isian identitas yang sudah terisi hanya boleh diubah Super Admin."""
    return [] if superadmin else [field for field in LOCKED_FIELDS if getattr(hospital, field)]
