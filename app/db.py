from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings

BOOTSTRAP_LOCK_ID = 72130001


class Base(DeclarativeBase):
    pass


def _make_engine(url: str):
    if url.startswith("sqlite"):
        return create_engine(url, connect_args={"check_same_thread": False})
    return create_engine(url, pool_pre_ping=True, pool_size=10, max_overflow=20)


engine = _make_engine(get_settings().database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    from . import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    _add_missing_columns()


def _add_missing_columns() -> None:
    """Migrasi ringan untuk basis data yang sudah berisi data (create_all tidak menambah kolom baru)."""
    timestamp = "TIMESTAMP WITH TIME ZONE" if engine.dialect.name == "postgresql" else "TIMESTAMP"
    def varchar(length: int) -> str:
        return f"VARCHAR({length}) DEFAULT ''"

    wanted = {
        "jobs": {"worker_id": varchar(80), "heartbeat_at": timestamp},
        "users": {"session_token": "VARCHAR(64)", "session_seen_at": timestamp, "session_device": varchar(200),
                  "totp_secret": "VARCHAR(128)", "totp_enabled_at": timestamp, "totp_last_step": "BIGINT"},
        "hospitals": {
            "registry_code": varchar(20), "service_type": varchar(40), "specialty": varchar(100), "hospital_class": varchar(20),
            "ownership": varchar(60), "nib": varchar(13), "license_number": varchar(100), "license_valid_until": "DATE",
            "accreditation_status": varchar(20), "accreditation_body": varchar(120), "accreditation_level": varchar(20),
            "accreditation_number": varchar(100), "accreditation_valid_until": "DATE", "province_code": varchar(2),
            "province": varchar(60), "regency_code": varchar(4), "district": varchar(100), "village": varchar(100),
            "postal_code": varchar(5), "website": varchar(200), "director_name": varchar(200), "pic_name": varchar(200),
            "pic_position": varchar(100), "pic_phone": varchar(20), "profile_updated_at": timestamp, "verified_at": timestamp,
            "verified_by": varchar(200), "verification_note": "TEXT DEFAULT ''", "is_test": "BOOLEAN DEFAULT FALSE",
        },
    }
    # Kolom yang diperlebar (SQLite tidak membatasi panjang VARCHAR, jadi hanya PostgreSQL yang perlu diubah)
    widened = {("users", "totp_secret"): 128}   # rahasia TOTP terenkripsi lebih panjang dari 64 karakter
    existing = inspect(engine)
    with engine.begin() as conn:
        for table, columns in wanted.items():
            found = {c["name"]: c for c in existing.get_columns(table)}
            for name, ddl in columns.items():
                if name not in found:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
                elif engine.dialect.name == "postgresql" and (table, name) in widened:
                    length = getattr(found[name]["type"], "length", None)
                    if length is not None and length < widened[(table, name)]:
                        conn.execute(text(f"ALTER TABLE {table} ALTER COLUMN {name} TYPE VARCHAR({widened[(table, name)]})"))
        # Satu Kode Rumah Sakit hanya boleh dipakai satu fasilitas; isian kosong (data lama) tidak dibatasi
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_hospitals_registry_code ON hospitals (registry_code) "
                          "WHERE registry_code <> ''"))


@contextmanager
def bootstrap_lock() -> Iterator[None]:
    """Serialisasi pembuatan tabel & seed antar proses (uvicorn workers + worker AI)."""
    if engine.dialect.name != "postgresql":
        yield
        return
    with engine.connect() as conn:
        conn.execute(text("SELECT pg_advisory_lock(:id)"), {"id": BOOTSTRAP_LOCK_ID})
        conn.commit()
        try:
            yield
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": BOOTSTRAP_LOCK_ID})
            conn.commit()
