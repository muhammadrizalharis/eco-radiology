import atexit
import base64
import itertools
import os
import re
import shutil
import tempfile
from datetime import date, timedelta
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="eco_test_"))
# Folder uji (database + penyimpanan, ±80 MB) dihapus saat proses uji selesai; dulu tertinggal
# di /tmp setiap kali uji dijalankan dan menumpuk sampai gigabyte.
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
os.environ.update({
    # TEST_DATABASE_URL (basis data PostgreSQL kosong khusus uji) menjalankan uji yang sama di PostgreSQL seperti produksi
    "DATABASE_URL": os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{_TMP / 'test.db'}",
    "STORAGE_BACKEND": "local",
    "LOCAL_STORAGE_DIR": str(_TMP / "storage"),
    "SECRET_KEY": "test-secret",
    "PUBLIC_BASE_URL": "http://testserver",
    "SUPERADMIN_EMAIL": "super@eco.test",
    "SUPERADMIN_PASSWORD": "Super12345",
    "RS_AUTO_APPROVE": "true",
    "SEED_DEMO": "false",
    "VLM_ENABLED": "true",
    # detektor lesi sungguhan (models/lesi) tidak dipakai uji; tests/test_lesi.py memasang detektor palsu
    "LESI_DIR": str(_TMP / "lesi"),
    # seluruh alur web diuji dengan enkripsi penyimpanan aktif (kunci acak sekali pakai)
    "STORAGE_ENCRYPTION_KEY": base64.b64encode(os.urandom(32)).decode(),
})
# Batasi utas komputasi agar uji tidak memakai seluruh inti CPU server bersama
for _var in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
    os.environ.setdefault(_var, "4")
os.environ.pop("STORAGE_ENCRYPTION_KEY_FILE", None)

import torch  # noqa: E402

# torch tanpa batas membuka puluhan utas di server bersama; batasi lewat TORCH_NUM_THREADS (bawaan 4)
torch.set_num_threads(max(1, int(os.environ.get("TORCH_NUM_THREADS", "4"))))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

try:
    import torch  # noqa: E402

    torch.set_num_threads(int(os.environ.get("TORCH_NUM_THREADS", "4")))
except ImportError:  # pragma: no cover
    pass

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "samples"


_codes = itertools.count(7371901)


def registration_form(name: str, email: str, password: str, **overrides) -> dict:
    """Isian pendaftaran fasilitas yang lengkap dan sah; setiap pemanggilan memakai Kode RS berbeda."""
    form = {
        "name": name, "kind": "Rumah Sakit", "registry_code": str(next(_codes)), "service_type": "Rumah Sakit Umum",
        "hospital_class": "C", "ownership": "Pemerintah Kota", "nib": "", "license_number": "503/IZIN-RS/UJI/2026",
        "license_valid_until": "", "accreditation_status": "terakreditasi", "accreditation_body": "KARS",
        "accreditation_level": "Paripurna", "accreditation_number": "KARS-SERT/001/I/2026",
        "accreditation_valid_until": (date.today() + timedelta(days=700)).isoformat(),
        "address": "Jl. Uji Sistem No. 1", "village": "Tamalanrea Indah", "district": "Tamalanrea", "province_code": "73",
        "regency_code": "7371", "postal_code": "90245", "phone": "0411-000001", "email": "info@rs-uji.test", "website": "",
        "director_name": "dr. Direktur Uji", "pic_name": f"Admin {name}", "pic_position": "Kepala Instalasi Radiologi",
        "pic_phone": "081234567890", "admin_email": email, "password": password, "password2": password, "agree": "1",
    }
    form.update(overrides)
    return form


# Berkas kecil yang sah untuk dokumen wajib pendaftaran (izin operasional + sertifikat akreditasi)
TINY_PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
TINY_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def registration_files() -> dict:
    return {"license_file": ("izin operasional.pdf", TINY_PDF, "application/pdf"),
            "accreditation_file": ("sertifikat.png", TINY_PNG, "image/png")}


# Isian persetujuan pasien/wali yang wajib saat mendaftarkan pasien baru
CONSENT = {"consent": "1", "consent_by": "pasien", "consent_method": "lisan", "consent_obtained_by": "Petugas Uji"}


def csrf_of(html: str) -> str:
    match = re.search(r'name="csrf-token" content="([^"]+)"', html) or re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, "token CSRF tidak ditemukan"
    return match.group(1)


INLINE_STYLE = re.compile(r"<[a-zA-Z][^<>]*\sstyle\s*=|<style[\s>]", re.IGNORECASE)


def _no_inline_style(response) -> None:
    """CSP melarang gaya sebaris; setiap halaman HTML yang diminta uji mana pun diperiksa tidak memuat atribut style atau <style>."""
    if "text/html" in response.headers.get("content-type", ""):
        response.read()
        found = INLINE_STYLE.search(response.text)
        assert found is None, f"gaya sebaris di {response.request.url.path}: {response.text[found.start():found.start() + 120]}"


@pytest.fixture(scope="session")
def make_client():
    clients = []

    def factory() -> TestClient:
        client = TestClient(app)
        client.event_hooks = {"request": [], "response": [_no_inline_style]}
        client.__enter__()
        clients.append(client)
        return client

    yield factory
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture(scope="session")
def specialist_dir():
    """Paket model spesialis uji (bobot acak) agar alur web teruji tanpa bergantung pada hasil pelatihan."""
    from scripts.model_uji import build_pack

    return build_pack(_TMP / "specialist")


@pytest.fixture(autouse=True)
def use_specialists(monkeypatch, specialist_dir):
    from app.ai import specialist

    monkeypatch.setattr(specialist, "SPECIALIST_DIR", specialist_dir)
    specialist.registry.cache_clear()
    specialist.get.cache_clear()
    yield
    specialist.registry.cache_clear()
    specialist.get.cache_clear()


@pytest.fixture(autouse=True)
def no_ollama_probe(monkeypatch):
    """Pengujian tidak menghubungi Ollama sungguhan: status model termuat (/api/ps) dianggap tidak diketahui."""
    from app.ai import vlm

    monkeypatch.setattr(vlm, "_loaded_models", lambda url: None)
    monkeypatch.setattr(vlm, "_latency", {})


@pytest.fixture(autouse=True)
def fake_vlm(monkeypatch):
    def analyze(images, modality, region, contrast, clinical):
        return {"summary": "TEMUAN: Tampak batu kecil di ginjal kiri.\nKESAN: Nefrolitiasis sinistra.\nREKOMENDASI: Konsul urologi.",
                "summary_en": "FINDINGS: Small left renal stone.\nIMPRESSION: Left nephrolithiasis.", "model": "fake-medgemma",
                "sections": {"temuan": "Tampak batu kecil di ginjal kiri.", "kesan": "Nefrolitiasis sinistra.", "rekomendasi": "Konsul urologi."},
                "label": "Nefrolitiasis sinistra."}

    monkeypatch.setattr("app.ai.vlm.analyze", analyze)
