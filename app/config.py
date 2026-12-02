from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SECRET_KEY = "dev-secret-ganti-di-produksi"  # hanya untuk pengembangan lokal


def _bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "ya", "on"}


@dataclass(frozen=True)
class Settings:
    app_name: str
    database_url: str
    secret_key: str
    public_base_url: str
    storage_backend: str
    s3_endpoint: str
    s3_access_key: str
    s3_secret_key: str
    s3_bucket: str
    s3_region: str
    local_storage_dir: Path
    ollama_url: str
    ollama_fallback_urls: tuple[str, ...]
    vlm_enabled: bool
    vlm_model: str
    vlm_fallback_model: str
    vlm_timeout: int
    vlm_quick_timeout: int
    translate_models: tuple[str, ...]
    ollama_keep_alive: str
    vlm_max_parallel_per_instance: int
    vlm_cache_hours: int
    worker_heartbeat_seconds: int
    worker_lease_seconds: int
    rs_auto_approve: bool
    superadmin_email: str
    admin_login_path: str
    superadmin_password: str
    seed_demo: bool
    demo_password: str
    max_upload_mb: int
    max_preview_slices: int
    viewer_hifi: bool
    session_https_only: bool
    session_hours: int
    session_lock_minutes: int
    csp_extra_script_src: tuple[str, ...]
    csp_extra_connect_src: tuple[str, ...]
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_starttls: bool = True
    privacy_contact: str = ""
    help_email: str = "muhammadrizalharis@if.unismuh.ac.id"
    lesi_enabled: bool = True
    lesi_dir: Path = BASE_DIR / "models" / "lesi"
    lesi_conf: float = 0.25
    lesi_iou: float = 0.7
    lesi_threads: int = 4
    lesi_max_slices: int = 48
    lesi_gate: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings(
        app_name=os.environ.get("APP_NAME", "ECO-RADIOLOGY"),
        database_url=os.environ.get("DATABASE_URL", f"sqlite:///{BASE_DIR / 'eco_radiology.db'}"),
        secret_key=os.environ.get("SECRET_KEY", DEFAULT_SECRET_KEY),
        public_base_url=os.environ.get("PUBLIC_BASE_URL", "http://127.0.0.1:8096").rstrip("/"),
        storage_backend=os.environ.get("STORAGE_BACKEND", "local"),
        s3_endpoint=os.environ.get("S3_ENDPOINT", "http://minio:9000"),
        s3_access_key=os.environ.get("S3_ACCESS_KEY", ""),
        s3_secret_key=os.environ.get("S3_SECRET_KEY", ""),
        s3_bucket=os.environ.get("S3_BUCKET", "eco-radiology"),
        s3_region=os.environ.get("S3_REGION", "us-east-1"),
        local_storage_dir=Path(os.environ.get("LOCAL_STORAGE_DIR", str(BASE_DIR / "storage"))),
        ollama_url=os.environ.get("OLLAMA_URL", "http://127.0.0.1:11436").rstrip("/"),
        ollama_fallback_urls=tuple(u.strip().rstrip("/") for u in os.environ.get("OLLAMA_FALLBACK_URLS", "").split(",") if u.strip()),
        vlm_enabled=_bool("VLM_ENABLED", True),
        vlm_model=os.environ.get("VLM_MODEL", "medgemma1.5:4b"),
        vlm_fallback_model=os.environ.get("VLM_FALLBACK_MODEL", "medgemma:4b"),
        vlm_timeout=int(os.environ.get("VLM_TIMEOUT", "300")),
        # batas waktu putaran pertama bila ada instance Ollama cadangan; 0 = langsung pakai VLM_TIMEOUT
        vlm_quick_timeout=int(os.environ.get("VLM_QUICK_TIMEOUT", "60")),
        translate_models=tuple(m.strip() for m in os.environ.get("TRANSLATE_MODELS", "gemma4:latest,qwen2.5:7b-instruct").split(",") if m.strip()),
        # model tetap dimuat sebentar setelah dipakai: memuat ulang medgemma/gemma ±14 detik per permintaan (kosongkan = bawaan Ollama)
        ollama_keep_alive=os.environ.get("OLLAMA_KEEP_ALIVE", "10m").strip(),
        # permintaan draf serentak dari aplikasi ini per instance Ollama (instance dipakai bersama pengguna lain); 0 = tanpa batas
        vlm_max_parallel_per_instance=int(os.environ.get("VLM_MAX_PARALLEL_PER_INSTANCE", "2")),
        vlm_cache_hours=int(os.environ.get("VLM_CACHE_HOURS", "168")),   # 0 = cache draf mati
        worker_heartbeat_seconds=int(os.environ.get("WORKER_HEARTBEAT_SECONDS", "20")),
        worker_lease_seconds=int(os.environ.get("WORKER_LEASE_SECONDS", "120")),
        rs_auto_approve=_bool("RS_AUTO_APPROVE", False),   # fasilitas baru menunggu verifikasi Super Admin
        superadmin_email=os.environ.get("SUPERADMIN_EMAIL", "superadmin@eco-radiology.local"),
        admin_login_path="/" + os.environ.get("ADMIN_LOGIN_PATH", "masuk-admin").strip("/"),
        superadmin_password=os.environ.get("SUPERADMIN_PASSWORD", ""),
        seed_demo=_bool("SEED_DEMO", False),
        demo_password=os.environ.get("DEMO_PASSWORD", ""),
        max_upload_mb=int(os.environ.get("MAX_UPLOAD_MB", "2048")),
        max_preview_slices=int(os.environ.get("MAX_PREVIEW_SLICES", "600")),
        viewer_hifi=_bool("VIEWER_HIFI", True),
        session_https_only=_bool("SESSION_HTTPS_ONLY", False),
        session_hours=int(os.environ.get("SESSION_HOURS", "12")),
        session_lock_minutes=int(os.environ.get("SESSION_LOCK_MINUTES", "10")),
        csp_extra_script_src=tuple(os.environ.get("CSP_EXTRA_SCRIPT_SRC", "").split()),
        csp_extra_connect_src=tuple(os.environ.get("CSP_EXTRA_CONNECT_SRC", "").split()),
        # Email lupa kata sandi; fitur nonaktif selama SMTP_HOST atau SMTP_FROM kosong
        smtp_host=os.environ.get("SMTP_HOST", "").strip(),
        smtp_port=int(os.environ.get("SMTP_PORT", "587") or "587"),
        smtp_user=os.environ.get("SMTP_USER", "").strip(),
        smtp_password=os.environ.get("SMTP_PASSWORD", ""),
        smtp_from=os.environ.get("SMTP_FROM", "").strip(),
        smtp_starttls=_bool("SMTP_STARTTLS", True),
        # Kontak pengelola data di halaman kebijakan privasi; kosong = teks netral
        privacy_contact=os.environ.get("PRIVACY_CONTACT", "").strip(),
        # Email bantuan akun (lupa kata sandi, kehilangan HP autentikator); "-" = sembunyikan
        help_email=os.environ.get("BANTUAN_EMAIL", "").strip() or "muhammadrizalharis@if.unismuh.ac.id",
        # Bantu deteksi lesi (detektor YOLO11s ONNX di CPU); bobot di LESI_DIR, lihat docs/PEMASANGAN.md
        lesi_enabled=_bool("LESI_ENABLED", True),
        lesi_dir=Path(os.environ.get("LESI_DIR", "").strip() or BASE_DIR / "models" / "lesi"),
        lesi_conf=float(os.environ.get("LESI_CONF", "0.25")),   # ambang keyakinan kotak yang ditampilkan
        lesi_iou=float(os.environ.get("LESI_IOU", "0.7")),      # ambang IoU NMS (sama dengan bawaan Ultralytics)
        lesi_threads=int(os.environ.get("LESI_THREADS", "4")),  # utas ONNX Runtime per proses worker
        lesi_max_slices=int(os.environ.get("LESI_MAX_SLICES", "48")),  # slice maksimum per detektor untuk satu seri
        # true = detektor hanya dijalankan bila model klasifikasi wilayah itu menemukan kelainan (atau tidak tersedia)
        lesi_gate=_bool("LESI_GATE", True),
    )
