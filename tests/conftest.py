import os
import re
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="eco_test_"))
os.environ.update({
    "DATABASE_URL": f"sqlite:///{_TMP / 'test.db'}",
    "STORAGE_BACKEND": "local",
    "LOCAL_STORAGE_DIR": str(_TMP / "storage"),
    "SECRET_KEY": "test-secret",
    "PUBLIC_BASE_URL": "http://testserver",
    "SUPERADMIN_EMAIL": "super@eco.test",
    "SUPERADMIN_PASSWORD": "Super12345",
    "RS_AUTO_APPROVE": "true",
    "SEED_DEMO": "false",
    "VLM_ENABLED": "true",
})

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "samples"


def csrf_of(html: str) -> str:
    match = re.search(r'name="csrf-token" content="([^"]+)"', html) or re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, "token CSRF tidak ditemukan"
    return match.group(1)


@pytest.fixture(scope="session")
def make_client():
    clients = []

    def factory() -> TestClient:
        client = TestClient(app)
        client.__enter__()
        clients.append(client)
        return client

    yield factory
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture(autouse=True)
def fake_vlm(monkeypatch):
    def analyze(images, modality, region, contrast, clinical):
        return {"summary": "TEMUAN: Tampak batu kecil di ginjal kiri.\nKESAN: Nefrolitiasis sinistra.\nREKOMENDASI: Konsul urologi.",
                "summary_en": "FINDINGS: Small left renal stone.\nIMPRESSION: Left nephrolithiasis.", "model": "fake-medgemma",
                "sections": {"temuan": "Tampak batu kecil di ginjal kiri.", "kesan": "Nefrolitiasis sinistra.", "rekomendasi": "Konsul urologi."},
                "label": "Nefrolitiasis sinistra."}

    monkeypatch.setattr("app.ai.vlm.analyze", analyze)
