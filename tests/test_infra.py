"""Infrastruktur: enkripsi penyimpanan, banyak worker (klaim atomik & sewa job), pemilihan instance Ollama, cache draf, pemantauan."""
import dataclasses
import importlib.util
import io
import os
import stat
import sys
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest
from sqlalchemy import select

from app.enkripsi import CHUNK, HEADER_LEN, MAGIC, Cipher, StorageCryptoError, is_encrypted
from app.storage import MARKER_KEY, EncryptedStorage, LocalStorage, check_encryption_state

ROOT = Path(__file__).resolve().parent.parent


def _load_script(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module", autouse=True)
def database():
    from app.db import init_db

    init_db()   # bila berkas ini dijalankan sendiri, tabel belum dibuat oleh startup aplikasi


def _cipher() -> Cipher:
    return Cipher(os.urandom(32))


# ---------------------------------------------------------------- enkripsi
@pytest.mark.parametrize("size", [0, 1, 1000, CHUNK - 1, CHUNK, CHUNK + 1, 2 * CHUNK + 5])
def test_cipher_roundtrip(size):
    cipher = _cipher()
    data = os.urandom(size)
    sealed = cipher.encrypt_bytes(data)
    assert is_encrypted(sealed)
    if size >= 16:
        assert data[:16] not in sealed
    assert cipher.decrypt_bytes(sealed) == data
    # dekripsi bertahap dari potongan berukuran sembarang (seperti body S3)
    pieces = [sealed[i:i + 7777] for i in range(0, len(sealed), 7777)]
    assert b"".join(cipher.decrypt_iter(pieces)) == data


def test_cipher_small_chunks_and_random_data_key():
    cipher = _cipher()
    data = os.urandom(5000)
    sealed = b"".join(cipher.encrypt_iter(io.BytesIO(data).read, chunk=256))
    assert cipher.decrypt_bytes(sealed) == data
    assert cipher.encrypt_bytes(data) != cipher.encrypt_bytes(data)   # kunci data & nonce acak per objek


def test_cipher_detects_tampering_truncation_and_wrong_key():
    cipher = _cipher()
    data = os.urandom(3000)
    sealed = b"".join(cipher.encrypt_iter(io.BytesIO(data).read, chunk=1000))
    tampered = bytearray(sealed)
    tampered[HEADER_LEN + 10] ^= 1
    with pytest.raises(StorageCryptoError):
        cipher.decrypt_bytes(bytes(tampered))
    with pytest.raises(StorageCryptoError):   # potongan terakhir dibuang
        cipher.decrypt_bytes(sealed[:HEADER_LEN + 1016 * 2])
    with pytest.raises(StorageCryptoError):
        cipher.decrypt_bytes(sealed[:-1])
    with pytest.raises(StorageCryptoError, match="kunci lain"):
        _cipher().decrypt_bytes(sealed)


def test_encrypted_storage_reads_legacy_and_writes_encrypted(tmp_path):
    raw = LocalStorage(tmp_path)
    raw.put_bytes("lama/a.png", b"citra polos lama", "image/png")
    store = EncryptedStorage(raw, _cipher())
    assert store.get_bytes("lama/a.png") == b"citra polos lama"
    store.put_bytes("baru/b.png", b"citra baru", "image/png")
    store.put_file("baru/c.dcm", io.BytesIO(b"x" * (CHUNK + 3)), "application/dicom")
    assert raw.get_bytes("baru/b.png").startswith(MAGIC)
    assert b"citra baru" not in raw.get_bytes("baru/b.png")
    assert store.get_bytes("baru/b.png") == b"citra baru"
    assert b"".join(store.stream("baru/c.dcm", 1000)) == b"x" * (CHUNK + 3)
    target = tmp_path / "unduh.dcm"
    store.download_to("baru/c.dcm", target)
    assert target.read_bytes() == b"x" * (CHUNK + 3)
    # tanpa kunci: objek polos tetap terbaca, objek terenkripsi menolak dengan pesan jelas
    plain = EncryptedStorage(raw, None)
    assert plain.get_bytes("lama/a.png") == b"citra polos lama"
    with pytest.raises(StorageCryptoError):
        plain.get_bytes("baru/b.png")
    with pytest.raises(ValueError):
        store.delete_prefix("_eco/")


def test_startup_refuses_half_configured_encryption(tmp_path):
    raw = LocalStorage(tmp_path)
    assert "tidak aktif" in check_encryption_state(raw, None)
    cipher = _cipher()
    assert "penanda baru" in check_encryption_state(raw, cipher)
    assert raw.exists(MARKER_KEY)
    assert "aktif" in check_encryption_state(raw, cipher)
    with pytest.raises(StorageCryptoError, match="tidak terpasang"):
        check_encryption_state(raw, None)
    with pytest.raises(StorageCryptoError, match="berbeda"):
        check_encryption_state(raw, _cipher())


def test_verify_storage_encryption_fails_fast_without_key(monkeypatch, tmp_path):
    from app import storage

    raw = LocalStorage(tmp_path)
    check_encryption_state(raw, _cipher())
    monkeypatch.setattr(storage, "get_raw_storage", lambda: raw)
    monkeypatch.delenv("STORAGE_ENCRYPTION_KEY")
    with pytest.raises(StorageCryptoError):
        storage.verify_storage_encryption()
    monkeypatch.setenv("STORAGE_ENCRYPTION_KEY_FILE", str(tmp_path / "tidak-ada.env"))
    with pytest.raises(StorageCryptoError, match="tidak dapat dibaca"):
        storage.verify_storage_encryption()


def test_key_file_command(tmp_path, monkeypatch, capsys):
    from app import kunci

    target = tmp_path / "rahasia" / "kunci.env"
    assert kunci.main(["buat", str(target)]) == 0
    out = capsys.readouterr().out.strip()
    assert out == str(target.resolve())
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert "STORAGE_ENCRYPTION_KEY=" in target.read_text() and target.read_text().split("=", 1)[1].strip() not in out
    assert kunci.main(["buat", str(target)]) == 1   # kunci lama tidak pernah ditimpa
    monkeypatch.delenv("STORAGE_ENCRYPTION_KEY")
    monkeypatch.setenv("STORAGE_ENCRYPTION_KEY_FILE", str(target))
    assert len(kunci.load_master_key()) == 32
    monkeypatch.setenv("STORAGE_ENCRYPTION_KEY", "abc")
    with pytest.raises(StorageCryptoError, match="salah satu"):
        kunci.load_master_key()


def test_migration_script_dry_run_idempotent(tmp_path):
    migrate = _load_script("enkripsi_objek")
    raw = LocalStorage(tmp_path / "objek")
    originals = {f"studies/{i}/slice.png": os.urandom(100 + i * 5000) for i in range(4)}
    for key, data in originals.items():
        raw.put_bytes(key, data, "image/png")
    cipher = _cipher()
    already = cipher.encrypt_bytes(b"sudah terenkripsi")
    raw.put_bytes("studies/x/baru.png", already, "image/png")

    counts = migrate.run(raw, cipher, dry_run=True, workdir=tmp_path)
    assert counts["akan_dienkripsi"] == 4 and counts["sudah"] == 1 and counts["dienkripsi"] == 0
    assert not raw.exists(MARKER_KEY)
    assert all(raw.get_bytes(k) == v for k, v in originals.items())

    counts = migrate.run(raw, cipher, dry_run=False, limit=2, workdir=tmp_path)   # berhenti di tengah, lalu dilanjutkan
    assert counts["dienkripsi"] == 2 and counts["galat"] == 0
    counts = migrate.run(raw, cipher, dry_run=False, workdir=tmp_path)
    assert counts["dienkripsi"] == 2 and counts["sudah"] == 3 and counts["galat"] == 0
    counts = migrate.run(raw, cipher, dry_run=False, workdir=tmp_path)
    assert counts["dienkripsi"] == 0 and counts["sudah"] == 5

    store = EncryptedStorage(raw, cipher)
    for key, data in originals.items():
        assert raw.get_bytes(key).startswith(MAGIC)
        assert store.get_bytes(key) == data
    assert raw.get_bytes("studies/x/baru.png") == already   # objek yang sudah terenkripsi tidak disentuh
    with pytest.raises(StorageCryptoError):
        migrate.run(raw, None, dry_run=False, workdir=tmp_path)
    assert list(tmp_path.glob("eco_enkripsi_*")) == []


def test_migration_skips_object_changed_meanwhile(tmp_path, monkeypatch):
    migrate = _load_script("enkripsi_objek")
    raw = LocalStorage(tmp_path / "objek")
    raw.put_bytes("a.png", b"lama", "image/png")
    cipher = _cipher()
    original = migrate._download

    def download_then_change(storage, key, target):
        original(storage, key, target)
        raw.put_bytes(key, b"diubah aplikasi saat migrasi berjalan", "image/png")

    monkeypatch.setattr(migrate, "_download", download_then_change)
    assert migrate.encrypt_object(raw, cipher, "a.png", tmp_path) == "berubah"
    assert raw.get_bytes("a.png") == b"diubah aplikasi saat migrasi berjalan"


def test_app_flow_runs_with_encryption_enabled():
    from app.storage import get_storage

    store = get_storage()
    assert store.encrypted
    key = f"uji/{uuid.uuid4()}.bin"
    store.put_bytes(key, b"rahasia pasien", "application/octet-stream")
    assert store.raw.get_bytes(key).startswith(MAGIC)
    assert store.get_bytes(key) == b"rahasia pasien"
    store.delete_prefix("uji/")


# ---------------------------------------------------------------- banyak worker
def _job_study(db) -> uuid.UUID:
    """Satu pemeriksaan pemegang job uji, karena PostgreSQL menegakkan foreign key jobs.study_id."""
    from datetime import date

    from app.models import Hospital, Study, User

    study_id = db.scalar(select(Study.id).where(Study.accession == "UJI-JOB"))
    if study_id is None:
        hospital = Hospital(name="RS Uji Antrean", code="RS-UJIJOB", status="suspended", is_test=True)
        user = User(hospital=hospital, name="Petugas Uji Antrean", email="antrean@uji.test", password_hash="-", role="petugas", is_active=False)
        study = Study(accession="UJI-JOB", hospital=hospital, uploaded_by=user, modality="CT", region="Kepala", study_date=date.today())
        db.add_all([hospital, user, study])
        db.flush()
        study_id = study.id
    return study_id


def _make_jobs(count: int, kind: str = "uji") -> list[uuid.UUID]:
    from app.db import SessionLocal
    from app.models import Job

    with SessionLocal() as db:
        study_id = _job_study(db)
        jobs = [Job(kind=kind, study_id=study_id) for _ in range(count)]
        db.add_all(jobs)
        db.commit()
        return [job.id for job in jobs]


def _cleanup(ids):
    from app.db import SessionLocal
    from app.models import Job

    with SessionLocal() as db:
        db.query(Job).filter(Job.id.in_(ids)).delete(synchronize_session=False)
        db.commit()


def test_two_workers_claim_concurrently_without_double_processing():
    from app.db import SessionLocal
    from app.models import Job
    from app.services import claim_job, finish_job

    ids = _make_jobs(30)
    claimed: dict[str, list] = {"w1": [], "w2": []}
    barrier = threading.Barrier(2)
    errors = []

    def worker(name):
        try:
            barrier.wait()
            while True:
                with SessionLocal() as db:
                    job = claim_job(db, name)
                    if job is None:
                        return
                    assert job.worker_id == name and job.status == "running"
                    claimed[name].append(job.id)
                    assert finish_job(db, job.id, name, "done")
        except Exception as exc:   # pragma: no cover - dilaporkan di bawah
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in claimed]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert not errors
    mine = [i for i in claimed["w1"] + claimed["w2"] if i in set(ids)]
    assert sorted(mine) == sorted(ids)               # setiap job diambil tepat satu kali
    assert len(mine) == len(set(mine))
    with SessionLocal() as db:
        rows = db.query(Job).filter(Job.id.in_(ids)).all()
        assert {r.status for r in rows} == {"done"} and {r.attempts for r in rows} == {1}
    _cleanup(ids)


def test_claim_is_compare_and_set(monkeypatch):
    """Worker yang kalah balapan (baris sudah diambil worker lain di antara SELECT dan UPDATE) tidak ikut memprosesnya."""
    from app import services
    from app.db import SessionLocal, engine
    from app.models import Job

    if engine.dialect.name == "postgresql":
        pytest.skip("Di PostgreSQL baris dikunci FOR UPDATE SKIP LOCKED sehingga balapan ini tidak bisa terjadi "
                    "(dicakup test_two_workers_claim_concurrently_without_double_processing)")

    first, second = _make_jobs(2)
    with SessionLocal() as db:
        db.query(Job).filter(Job.id == first).update({"created_at": datetime(2000, 1, 1, tzinfo=timezone.utc)})
        db.commit()
    real_execute = None
    stolen = []

    def steal_once(self, statement, *args, **kwargs):
        if not stolen and getattr(statement, "is_update", False) and statement.table.name == "jobs":
            stolen.append(True)
            with SessionLocal() as other:
                other.query(Job).filter(Job.id == first).update({"status": "running", "worker_id": "lain"})
                other.commit()
        return real_execute(self, statement, *args, **kwargs)

    from sqlalchemy.orm import Session

    real_execute = Session.execute
    monkeypatch.setattr(Session, "execute", steal_once)
    with SessionLocal() as db:
        job = services.claim_job(db, "saya")
    monkeypatch.undo()
    assert job is not None and job.id == second and job.worker_id == "saya"
    with SessionLocal() as db:
        assert db.get(Job, first).worker_id == "lain"
    _cleanup([first, second])


def test_expired_lease_is_requeued_then_failed_after_max_attempts():
    from app.db import SessionLocal
    from app.models import Job, Study
    from app.services import MAX_JOB_ATTEMPTS, claim_job, finish_job, renew_job_leases, requeue_expired_leases

    (job_id,) = _make_jobs(1)
    with SessionLocal() as db:
        db.query(Job).filter(Job.id == job_id).update({"created_at": datetime(2000, 1, 1, tzinfo=timezone.utc)})
        db.commit()
    for attempt in range(1, MAX_JOB_ATTEMPTS + 1):
        with SessionLocal() as db:
            job = claim_job(db, f"mati-{attempt}")
            assert job.id == job_id and job.attempts == attempt
            assert renew_job_leases(db, f"mati-{attempt}") == 1
            assert requeue_expired_leases(db, 120) == 0          # detak masih baru: tidak diambil alih
            old = datetime.now(timezone.utc) - timedelta(seconds=600)
            db.query(Job).filter(Job.id == job_id).update({"heartbeat_at": old})
            db.commit()
            assert requeue_expired_leases(db, 120) == 1
            assert not finish_job(db, job_id, f"mati-{attempt}", "done")   # worker lama tidak boleh menutup job lagi
            job = db.get(Job, job_id, populate_existing=True)
            assert job.status == ("failed" if attempt == MAX_JOB_ATTEMPTS else "pending")
            assert job.worker_id == ""
    with SessionLocal() as db:
        study = db.get(Study, db.get(Job, job_id).study_id)
        assert study.status == "gagal" and "worker berhenti berulang kali" in study.processing_error
    _cleanup([job_id])


def test_legacy_running_job_without_heartbeat_is_recovered():
    from app.db import SessionLocal
    from app.models import Job
    from app.services import requeue_expired_leases

    (job_id,) = _make_jobs(1)
    with SessionLocal() as db:
        db.query(Job).filter(Job.id == job_id).update(
            {"status": "running", "attempts": 1, "heartbeat_at": None,
             "started_at": datetime.now(timezone.utc) - timedelta(hours=1)})
        db.commit()
        assert requeue_expired_leases(db, 120) == 1
        assert db.get(Job, job_id, populate_existing=True).status == "pending"
    _cleanup([job_id])


def test_worker_heartbeat_and_maintenance(monkeypatch):
    from app import worker
    from app.db import SessionLocal
    from app.models import Job, WorkerHeartbeat

    (job_id,) = _make_jobs(1)
    with SessionLocal() as db:
        db.query(Job).filter(Job.id == job_id).update(
            {"status": "running", "worker_id": "w-uji", "attempts": 1,
             "heartbeat_at": datetime.now(timezone.utc) - timedelta(seconds=100)})
        db.commit()
    worker.beat("w-uji", "bekerja")
    with SessionLocal() as db:
        row = db.get(WorkerHeartbeat, "w-uji")
        assert row is not None and row.status == "bekerja"
        hb = db.get(Job, job_id).heartbeat_at
        hb = hb if hb.tzinfo else hb.replace(tzinfo=timezone.utc)
        assert datetime.now(timezone.utc) - hb < timedelta(seconds=10)   # sewa diperpanjang oleh detak
        row.seen_at = datetime.now(timezone.utc) - timedelta(days=2)
        db.commit()
    worker.maintenance(lease_seconds=120)
    with SessionLocal() as db:
        assert db.get(WorkerHeartbeat, "w-uji") is None
        assert db.get(Job, job_id).status == "running"
    _cleanup([job_id])


def test_configure_threads(monkeypatch):
    import torch

    from app import worker

    before = torch.get_num_threads()
    try:
        monkeypatch.setenv("TORCH_NUM_THREADS", "3")
        assert worker.configure_threads() == 3 and torch.get_num_threads() == 3
        monkeypatch.setenv("TORCH_NUM_THREADS", "auto")
        monkeypatch.setenv("WORKER_REPLICAS", "4")
        expected = max(1, len(os.sched_getaffinity(0)) // 4)
        assert worker.configure_threads() == expected
    finally:
        torch.set_num_threads(before)


# ---------------------------------------------------------------- Ollama
def _vlm_settings(monkeypatch, **changes):
    from app.ai import vlm
    from app.config import get_settings

    settings = dataclasses.replace(get_settings(), **({"ollama_url": "http://a", "ollama_fallback_urls": ("http://b", "http://c"),
                                                       "vlm_timeout": 300, "vlm_quick_timeout": 60} | changes))
    monkeypatch.setattr(vlm, "get_settings", lambda: settings)
    monkeypatch.setattr(vlm, "_failed_at", {})
    monkeypatch.setattr(vlm, "_local_slots", {})
    return vlm


def test_instances_prefer_warm_then_fast(monkeypatch):
    vlm = _vlm_settings(monkeypatch)
    loaded = {"http://a": frozenset(), "http://b": None, "http://c": frozenset({"medgemma1.5:4b"})}
    monkeypatch.setattr(vlm, "_loaded_models", loaded.get)
    assert vlm._instances("medgemma1.5:4b") == ["http://c", "http://a", "http://b"]
    assert vlm._instances() == ["http://a", "http://b", "http://c"]       # tanpa model: urutan konfigurasi
    monkeypatch.setattr(vlm, "_loaded_models", lambda url: None)
    monkeypatch.setattr(vlm, "_latency", {"http://a": 90.0, "http://b": 5.0})
    assert vlm._instances("medgemma1.5:4b") == ["http://b", "http://c", "http://a"]
    vlm._failed_at["http://b"] = vlm.time.monotonic()
    assert vlm._instances("medgemma1.5:4b")[-1] == "http://b"             # instance yang baru gagal tetap paling akhir


def test_loaded_models_reads_api_ps_with_cache(monkeypatch):
    import httpx

    from app.ai import vlm

    monkeypatch.undo()   # fixture autouse menggantikan _loaded_models; uji fungsi aslinya
    monkeypatch.setattr(vlm, "_ps_cache", {})
    calls = []

    def fake_get(url, timeout):
        calls.append(url)
        if "mati" in url:
            raise httpx.ConnectError("down")
        return httpx.Response(200, json={"models": [{"name": "medgemma1.5:4b"}]}, request=httpx.Request("GET", url))

    monkeypatch.setattr(vlm.httpx, "get", fake_get)
    assert vlm._loaded_models("http://hidup") == frozenset({"medgemma1.5:4b"})
    assert vlm._loaded_models("http://hidup") == frozenset({"medgemma1.5:4b"})
    assert vlm._loaded_models("http://mati") is None
    assert calls == ["http://hidup/api/ps", "http://mati/api/ps"]
    assert vlm._is_warm("http://hidup", "medgemma1.5:4b") and not vlm._is_warm("http://mati", "medgemma1.5:4b")


def test_keep_alive_sent_and_slot_limit_skips_busy_instance(monkeypatch):
    import httpx

    vlm = _vlm_settings(monkeypatch, ollama_fallback_urls=("http://b",), vlm_max_parallel_per_instance=1, ollama_keep_alive="10m")
    bodies, calls = [], []

    def fake_post(url, json, timeout):
        calls.append(url)
        bodies.append(json)
        return httpx.Response(200, json={"message": {"content": "KESAN: normal"}}, request=httpx.Request("POST", url))

    monkeypatch.setattr(vlm.httpx, "post", fake_post)
    with vlm._instance_slot("http://a") as got:          # proses lain di aplikasi ini sedang memakai satu-satunya slot di a
        assert got
        with vlm._instance_slot("http://a") as again:
            assert not again
        assert vlm._chat("m", [{"role": "user", "content": "x"}]) == "KESAN: normal"
    assert calls == ["http://b/api/chat"]
    assert bodies[0]["keep_alive"] == "10m"
    assert "http://b" in vlm._latency


def test_waits_for_free_slot_when_all_busy(monkeypatch):
    import httpx

    vlm = _vlm_settings(monkeypatch, ollama_fallback_urls=(), vlm_max_parallel_per_instance=1)
    monkeypatch.setattr(vlm, "SLOT_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(vlm.httpx, "post", lambda url, json, timeout: httpx.Response(
        200, json={"message": {"content": "KESAN: normal"}}, request=httpx.Request("POST", url)))
    holder = vlm._instance_slot("http://a")
    assert holder.__enter__()
    timer = threading.Timer(0.3, lambda: holder.__exit__(None, None, None))
    timer.start()
    assert vlm._chat("m", [{"role": "user", "content": "x"}]) == "KESAN: normal"
    timer.join()


def test_cache_key_depends_on_images_and_metadata():
    from app.ai import vlm

    image = np.zeros((32, 32), dtype=np.uint8)
    other = image.copy()
    other[0, 0] = 1
    base = vlm.cache_key([image], "CT", "Abdomen", False, "nyeri pinggang")
    assert base == vlm.cache_key([image.copy()], "CT", "Abdomen", False, "nyeri pinggang")
    assert base != vlm.cache_key([other], "CT", "Abdomen", False, "nyeri pinggang")
    assert base != vlm.cache_key([image], "CT", "Abdomen", True, "nyeri pinggang")
    assert base != vlm.cache_key([image], "CT", "Abdomen", False, "")


def test_draft_cache_hit_and_bypass(monkeypatch):
    from app import worker
    from app.ai import vlm
    from app.db import SessionLocal

    calls = []

    def fake_analyze(images, modality, region, contrast, clinical):
        calls.append(1)
        return {"summary": f"draf {len(calls)}", "summary_en": "", "label": "x", "model": "m", "sections": {}}

    monkeypatch.setattr(vlm, "analyze", fake_analyze)
    study = type("S", (), {"modality": "CT", "region": "Kepala", "contrast": False, "clinical_info": str(uuid.uuid4())})()
    images = [np.full((16, 16), 7, dtype=np.uint8)]
    with SessionLocal() as db:
        assert worker._cached_draft(db, images, study, True)["summary"] == "draf 1"
        assert worker._cached_draft(db, images, study, True)["summary"] == "draf 1"     # dari cache
        assert worker._cached_draft(db, images, study, False)["summary"] == "draf 2"    # analisis ulang: cache dilewati
        assert worker._cached_draft(db, images, study, True)["summary"] == "draf 2"     # cache diperbarui
    assert len(calls) == 2


# ---------------------------------------------------------------- pemantauan
def test_monitor_alerts_only_on_state_change():
    pantau = _load_script("pantau")
    Check = pantau.Check
    state = {}
    ok = [Check("worker", True, "3 hidup"), Check("disk", True, "50%")]
    bad = [Check("worker", False, "0 hidup"), Check("disk", True, "50%")]

    state, problems, recovered = pantau.evaluate(ok, state, 2)
    assert problems == [] and recovered == []
    state, problems, recovered = pantau.evaluate(bad, state, 2)
    assert problems == [] and recovered == []                 # satu kegagalan belum dilaporkan (ambang 2)
    state, problems, recovered = pantau.evaluate(bad, state, 2)
    assert problems == ["worker: 0 hidup"] and recovered == []
    state, problems, recovered = pantau.evaluate(bad, state, 2)
    assert problems == [] and recovered == []                 # tidak mengirim ulang selama masalah berlangsung
    state, problems, recovered = pantau.evaluate(ok, state, 2)
    assert problems == [] and recovered == ["worker: 3 hidup"]
    state, problems, recovered = pantau.evaluate(ok, state, 2)
    assert problems == [] and recovered == []


def test_monitor_notify_channels(monkeypatch):
    pantau = _load_script("pantau")
    config = pantau.Config(env={}, env_file=Path("/nonexistent"))
    assert pantau.notify(config, "s", "b")[0].startswith("tidak ada saluran")

    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            sent.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def starttls(self, context=None):
            sent.append("starttls")

        def login(self, user, password):
            sent.append(("login", user))

        def send_message(self, message):
            sent.append(("send", message["To"], message["Subject"]))

    monkeypatch.setattr(pantau.smtplib, "SMTP", FakeSMTP)
    config = pantau.Config(env={"ALERT_EMAIL_TO": "a@x.test, b@x.test", "SMTP_HOST": "smtp.x.test", "SMTP_PORT": "587",
                                "SMTP_USER": "u", "SMTP_PASSWORD": "p", "SMTP_FROM": "eco@x.test"}, env_file=Path("/nonexistent"))
    assert pantau.notify(config, "[ECO] MASALAH", "isi") == ["terkirim: email ke 2 penerima"]
    assert ("send", "a@x.test, b@x.test", "[ECO] MASALAH") in sent and "starttls" in sent

    def broken_urlopen(request, timeout=None):
        raise pantau.urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, None)

    monkeypatch.setattr(pantau.urllib.request, "urlopen", broken_urlopen)
    config = pantau.Config(env={"TELEGRAM_BOT_TOKEN": "123:RAHASIA", "TELEGRAM_CHAT_ID": "42"}, env_file=Path("/nonexistent"))
    result = pantau.notify(config, "s", "b")
    assert result[0].startswith("GAGAL telegram") and "RAHASIA" not in result[0]


def test_admin_dashboard_shows_service_status(make_client):
    from app import worker
    from app.routes.auth import ADMIN_LOGIN_PATH
    from conftest import csrf_of

    worker.beat("w-dasbor-uji", "siap")
    client = make_client()
    page = client.get(ADMIN_LOGIN_PATH)
    response = client.post(ADMIN_LOGIN_PATH, data={"csrf_token": csrf_of(page.text), "email": "super@eco.test",
                                                   "password": "Super12345"}, follow_redirects=False)
    assert response.status_code == 303
    html = client.get("/admin").text
    client.get("/keluar")   # satu akun hanya boleh satu sesi aktif; bebaskan untuk pengujian lain
    assert "Status layanan" in html and "w-dasbor-uji" in html


def test_healthz_reports_worker_freshness_without_internals(make_client):
    from app import worker
    from app.db import SessionLocal
    from app.models import WorkerHeartbeat

    client = make_client()
    with SessionLocal() as db:
        db.query(WorkerHeartbeat).delete()
        db.commit()
    res = client.get("/healthz")
    data = res.json()
    assert res.status_code == 503 and data["status"] == "terganggu" and data["worker"] is False
    assert data["db"] is True and data["storage"] is True and data["detak_terakhir_detik"] is None
    worker.beat("w-healthz-uji")
    res = client.get("/healthz")
    data = res.json()
    assert res.status_code == 200 and data["status"] == "ok" and data["worker"] is True and data["worker_hidup"] >= 1
    assert 0 <= data["detak_terakhir_detik"] < 60 and res.headers["cache-control"] == "no-store"
    assert set(data) == {"status", "db", "storage", "worker", "worker_hidup", "detak_terakhir_detik", "ai_umum", "ai_spesialis",
                         "ai_deteksi_lesi", "penyimpanan_terenkripsi"}
    assert isinstance(data["ai_spesialis"], int) and isinstance(data["ai_deteksi_lesi"], int)
    head = client.head("/healthz")   # sebagian layanan uptime memakai HEAD
    assert head.status_code == 200 and head.content == b""
    # detak lama (worker mati) → terganggu lagi
    with SessionLocal() as db:
        row = db.get(WorkerHeartbeat, "w-healthz-uji")
        row.seen_at = datetime.now(timezone.utc) - timedelta(minutes=10)
        db.commit()
    res = client.get("/healthz")
    assert res.status_code == 503 and res.json()["worker_hidup"] == 0 and res.json()["detak_terakhir_detik"] >= 590
    worker.beat("w-healthz-uji")


def test_monitor_heartbeat_ping_only_when_healthy(monkeypatch):
    pantau = _load_script("pantau")
    calls = []

    def fake_get(url, timeout=10):
        calls.append(url)
        return 200, b"OK"

    monkeypatch.setattr(pantau, "http_get", fake_get)
    ok = [pantau.Check("aplikasi", True, "baik"), pantau.Check("worker", True, "3 hidup")]
    bad = [pantau.Check("aplikasi", True, "baik"), pantau.Check("worker", False, "0 hidup")]
    assert pantau.ping_heartbeat(pantau.Config(env={}, env_file=Path("/nonexistent")), ok) is None
    config = pantau.Config(env={"PANTAU_HEARTBEAT_URL": "https://hc.contoh.test/ping/RAHASIA"}, env_file=Path("/nonexistent"))
    assert pantau.ping_heartbeat(config, bad) == "heartbeat tidak dikirim (ada masalah)" and calls == []
    assert pantau.ping_heartbeat(config, ok) == "heartbeat terkirim" and calls == ["https://hc.contoh.test/ping/RAHASIA"]

    def broken_get(url, timeout=10):
        raise pantau.urllib.error.URLError("RAHASIA")

    monkeypatch.setattr(pantau, "http_get", broken_get)
    result = pantau.ping_heartbeat(config, ok)
    assert result.startswith("heartbeat GAGAL") and "RAHASIA" not in result

    # Peringatan non-utama (jalur_edge) tidak menahan heartbeat
    monkeypatch.setattr(pantau, "http_get", fake_get)
    warn = ok + [pantau.Check("jalur_edge", False, "1 dari 2 alamat", essential=False)]
    assert pantau.ping_heartbeat(config, warn) == "heartbeat terkirim"


def test_monitor_public_site_checked_per_address(monkeypatch):
    pantau = _load_script("pantau")
    healthy = b'{"db": true, "storage": true, "worker": true, "penyimpanan_terenkripsi": true}'
    answers = {}

    def fake_get_via(url, ip, timeout=10):
        assert url == "https://situs.contoh.test/healthz"
        result = answers[ip]
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(pantau, "routable_addresses", lambda host, port: ["192.0.2.1", "192.0.2.2"])
    monkeypatch.setattr(pantau, "http_get_via", fake_get_via)

    def run():
        return {c.name: c for c in pantau.check_public("https://situs.contoh.test/")}

    answers.update({"192.0.2.1": (200, healthy), "192.0.2.2": (200, healthy)})
    checks = run()
    assert checks["situs_publik"].ok and "lewat 2 dari 2 alamat" in checks["situs_publik"].detail
    assert checks["jalur_edge"].ok and not checks["jalur_edge"].essential

    # Satu alamat edge memutus koneksi dari server: situs tetap baik, yang dilaporkan jalur_edge
    answers["192.0.2.1"] = ConnectionResetError(104, "Connection reset by peer")
    checks = run()
    assert checks["situs_publik"].ok and "lewat 1 dari 2 alamat" in checks["situs_publik"].detail
    assert not checks["jalur_edge"].ok and "192.0.2.1" in checks["jalur_edge"].detail and "lewat 192.0.2.2" in checks["jalur_edge"].detail
    state, problems, _ = pantau.evaluate(list(checks.values()), {}, 1)
    assert [p.split(":")[0] for p in problems] == ["jalur_edge"]

    # Semua alamat gagal: situs_publik bermasalah
    answers["192.0.2.2"] = TimeoutError("timed out")
    checks = run()
    assert not checks["situs_publik"].ok and "tidak terjangkau lewat 2 alamat" in checks["situs_publik"].detail

    # Terjangkau tetapi jawabannya buruk: situs_publik bermasalah walau jalurnya baik
    answers.update({"192.0.2.1": (503, b'{"db": false, "storage": true}'), "192.0.2.2": (503, b'{"db": false, "storage": true}')})
    checks = run()
    assert not checks["situs_publik"].ok and "db=False" in checks["situs_publik"].detail and checks["jalur_edge"].ok

    # Nama domain tidak bisa dicari, atau tidak ada alamat yang punya rute
    def no_dns(host, port):
        raise pantau.socket.gaierror(-2, "Name or service not known")

    monkeypatch.setattr(pantau, "routable_addresses", no_dns)
    assert [(c.name, c.ok) for c in pantau.check_public("https://situs.contoh.test")] == [("situs_publik", False)]
    monkeypatch.setattr(pantau, "routable_addresses", lambda host, port: [])
    assert "tidak ada alamat IP" in pantau.check_public("https://situs.contoh.test")[0].detail


def test_monitor_http_get_via_pins_address():
    """http_get_via menghubungi alamat IP yang diberikan, tetapi tetap mengirim nama host asli di header Host."""
    from http.server import BaseHTTPRequestHandler, HTTPServer

    pantau = _load_script("pantau")
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers["Host"]))
            body = b'{"db": true, "storage": true}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        status, body = pantau.http_get_via(f"http://situs.contoh.test:{port}/healthz", "127.0.0.1", timeout=5)
        assert status == 200 and pantau.judge_healthz("situs_publik", status, body).ok
        assert seen == [("/healthz", f"situs.contoh.test:{port}")]
        assert pantau.routable_addresses("127.0.0.1", port) == ["127.0.0.1"]
    finally:
        server.shutdown()
        server.server_close()


def test_monitor_admin_login_check_alerts_immediately(monkeypatch):
    pantau = _load_script("pantau")
    config = pantau.Config(env={}, env_file=Path("/nonexistent"))
    monkeypatch.setattr(pantau, "psql", lambda config, sql, variables=None: "2" if "login_admin_gagal" in sql else "0")
    check = pantau.check_admin_logins(config)
    assert check.name == "login_admin" and check.ok
    monkeypatch.setattr(pantau, "psql", lambda config, sql, variables=None: "7")
    check = pantau.check_admin_logins(config)
    assert not check.ok and check.threshold == 1
    _state, problems, _ = pantau.evaluate([check], {}, 3)
    assert problems and problems[0].startswith("login_admin:")   # tanpa menunggu PANTAU_GAGAL_BERTURUT
    assert pantau.check_admin_logins(pantau.Config(env={"PANTAU_LOGIN_ADMIN_MAKS": "0"}, env_file=Path("/nonexistent"))) is None


def test_worker_loads_models_at_start():
    """Model dimuat saat worker mulai, bukan saat pemeriksaan pertama datang (start dingin setelah pemasangan ulang)."""
    from app import worker
    from app.ai import specialist

    specialist.get.cache_clear()
    assert worker.warm_models() == ["kidney_stone_ct"]   # detektor lesi tidak terpasang di lingkungan uji
    assert specialist.get.cache_info().currsize == 1
