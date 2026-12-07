from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON, BigInteger, Boolean, Column, Date, DateTime, Float, ForeignKey, Index, Integer, String, Table, Text,
    UniqueConstraint, Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


class Hospital(Base):
    __tablename__ = "hospitals"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(200))
    code: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    kind: Mapped[str] = mapped_column(String(40), default="Rumah Sakit")
    address: Mapped[str] = mapped_column(Text, default="")
    city: Mapped[str] = mapped_column(String(100), default="")
    phone: Mapped[str] = mapped_column(String(40), default="")
    email: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(20), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    # Identitas resmi (lihat app/facility.py). `code` di atas adalah kode internal platform; `registry_code` kode dari Kemenkes.
    registry_code: Mapped[str] = mapped_column(String(20), default="")
    service_type: Mapped[str] = mapped_column(String(40), default="")
    specialty: Mapped[str] = mapped_column(String(100), default="")
    hospital_class: Mapped[str] = mapped_column(String(20), default="")
    ownership: Mapped[str] = mapped_column(String(60), default="")
    nib: Mapped[str] = mapped_column(String(13), default="")
    license_number: Mapped[str] = mapped_column(String(100), default="")
    license_valid_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    accreditation_status: Mapped[str] = mapped_column(String(20), default="")
    accreditation_body: Mapped[str] = mapped_column(String(120), default="")
    accreditation_level: Mapped[str] = mapped_column(String(20), default="")
    accreditation_number: Mapped[str] = mapped_column(String(100), default="")
    accreditation_valid_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    province_code: Mapped[str] = mapped_column(String(2), default="")
    province: Mapped[str] = mapped_column(String(60), default="")
    regency_code: Mapped[str] = mapped_column(String(4), default="")
    district: Mapped[str] = mapped_column(String(100), default="")
    village: Mapped[str] = mapped_column(String(100), default="")
    postal_code: Mapped[str] = mapped_column(String(5), default="")
    website: Mapped[str] = mapped_column(String(200), default="")
    director_name: Mapped[str] = mapped_column(String(200), default="")
    pic_name: Mapped[str] = mapped_column(String(200), default="")
    pic_position: Mapped[str] = mapped_column(String(100), default="")
    pic_phone: Mapped[str] = mapped_column(String(20), default="")
    profile_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_by: Mapped[str] = mapped_column(String(200), default="")
    verification_note: Mapped[str] = mapped_column(Text, default="")
    # RS uji/demo: disembunyikan dari akun RS sungguhan dan tidak dihitung di statistik platform (lihat deps.hides_test_hospitals)
    is_test: Mapped[bool] = mapped_column(Boolean, default=False)

    users: Mapped[list[User]] = relationship(back_populates="hospital")

    @property
    def full_address(self) -> str:
        region = " ".join(part for part in (self.province, self.postal_code) if part)
        return ", ".join(part for part in (self.address, self.village, self.district, self.city, region) if part)

    @property
    def place(self) -> str:
        """Nama tempat untuk penanggalan surat, tanpa kata Kota/Kabupaten."""
        return re.sub(r"^(Kota|Kabupaten)( Administrasi)? ", "", self.city or "")


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    hospital_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("hospitals.id"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(20))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Satu akun satu perangkat: token sesi aktif, waktu aktivitas terakhir, dan ringkasan perangkat
    session_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    session_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    session_device: Mapped[str] = mapped_column(String(200), default="")
    # Verifikasi dua langkah (TOTP, RFC 6238). `totp_secret` terisi hanya setelah pengguna mengonfirmasi kode pertama.
    # Disimpan terenkripsi ("enc1:…", lihat app/twofa.py) bila kunci enkripsi penyimpanan terpasang.
    totp_secret: Mapped[str | None] = mapped_column(String(128), nullable=True)
    totp_enabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    totp_last_step: Mapped[int | None] = mapped_column(BigInteger, nullable=True)   # cegah kode yang sama dipakai dua kali

    hospital: Mapped[Hospital | None] = relationship(back_populates="users")

    @property
    def totp_enabled(self) -> bool:
        return bool(self.totp_secret and self.totp_enabled_at)

    def can(self, *roles: str) -> bool:
        """Super Admin (pengembang platform) memiliki semua hak peran RS."""
        return self.role == "superadmin" or self.role in roles


class Patient(Base):
    __tablename__ = "patients"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    patient_no: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    eco_code: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    qr_token: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    nik: Mapped[str | None] = mapped_column(String(20), unique=True, nullable=True)
    name: Mapped[str] = mapped_column(String(200))
    birth_date: Mapped[date] = mapped_column(Date)
    sex: Mapped[str] = mapped_column(String(1))
    phone: Mapped[str] = mapped_column(String(40), default="")
    address: Mapped[str] = mapped_column(Text, default="")
    created_by_hospital_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("hospitals.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)

    created_by_hospital: Mapped[Hospital] = relationship()
    studies: Mapped[list[Study]] = relationship(back_populates="patient", order_by="Study.created_at.desc()")
    accesses: Mapped[list[PatientAccess]] = relationship(back_populates="patient")
    consents: Mapped[list[PatientConsent]] = relationship(back_populates="patient", order_by="PatientConsent.consented_at.desc()")

    @property
    def consent(self) -> PatientConsent | None:
        """Persetujuan terbaru; None untuk pasien lama yang belum dicatat persetujuannya."""
        return self.consents[0] if self.consents else None


class PatientConsent(Base):
    """Catatan persetujuan pasien/wali atas pemrosesan data (UU 27/2022 tentang Pelindungan Data Pribadi)."""

    __tablename__ = "patient_consents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), index=True)
    hospital_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("hospitals.id"), nullable=True)
    given_by: Mapped[str] = mapped_column(String(10), default="pasien")     # pasien | wali
    guardian_name: Mapped[str] = mapped_column(String(200), default="")
    method: Mapped[str] = mapped_column(String(10))                         # lisan | tertulis
    obtained_by: Mapped[str] = mapped_column(String(200))                   # petugas yang meminta persetujuan
    recorded_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    policy_version: Mapped[str] = mapped_column(String(20))
    consented_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)

    patient: Mapped[Patient] = relationship(back_populates="consents")
    hospital: Mapped[Hospital | None] = relationship()
    recorded_by: Mapped[User | None] = relationship()


class PatientAccess(Base):
    """Hak akses RS ke rekam pencitraan pasien (pendaftaran, scan barcode, atau rujukan)."""

    __tablename__ = "patient_access"
    __table_args__ = (UniqueConstraint("patient_id", "hospital_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), index=True)
    hospital_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("hospitals.id"), index=True)
    mrn: Mapped[str] = mapped_column(String(50), default="")
    via: Mapped[str] = mapped_column(String(20))
    granted_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)

    patient: Mapped[Patient] = relationship(back_populates="accesses")
    hospital: Mapped[Hospital] = relationship()


class Study(Base):
    __tablename__ = "studies"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    accession: Mapped[str] = mapped_column(String(30), unique=True, index=True)
    # Kosong = "analisis cepat" yang belum dikaitkan ke pasien.
    patient_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("patients.id"), index=True, nullable=True)
    hospital_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("hospitals.id"), index=True)
    modality: Mapped[str] = mapped_column(String(10))
    region: Mapped[str] = mapped_column(String(40))
    study_date: Mapped[date] = mapped_column(Date)
    clinical_info: Mapped[str] = mapped_column(Text, default="")
    contrast: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(30), default="unggah", index=True)
    num_slices: Mapped[int] = mapped_column(Integer, default=0)
    meta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    processing_error: Mapped[str] = mapped_column(Text, default="")
    uploaded_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)

    patient: Mapped[Patient | None] = relationship(back_populates="studies")
    hospital: Mapped[Hospital] = relationship()
    uploaded_by: Mapped[User] = relationship()
    files: Mapped[list[StudyFile]] = relationship(back_populates="study", order_by="StudyFile.created_at")
    ai_results: Mapped[list[AIResult]] = relationship(back_populates="study", order_by="AIResult.created_at")
    diagnoses: Mapped[list[Diagnosis]] = relationship(back_populates="study", order_by="Diagnosis.created_at.desc()")


class StudyFile(Base):
    __tablename__ = "study_files"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    study_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("studies.id"), index=True)
    filename: Mapped[str] = mapped_column(String(300))
    object_key: Mapped[str] = mapped_column(String(400))
    content_type: Mapped[str] = mapped_column(String(100), default="application/octet-stream")
    size: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64), default="")
    kind: Mapped[str] = mapped_column(String(20), default="other")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)

    study: Mapped[Study] = relationship(back_populates="files")


class AIResult(Base):
    __tablename__ = "ai_results"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    study_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("studies.id"), index=True)
    engine: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20), default="antri")
    label: Mapped[str] = mapped_column(String(200), default="")
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    summary: Mapped[str] = mapped_column(Text, default="")
    summary_en: Mapped[str] = mapped_column(Text, default="")
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    heatmap_key: Mapped[str] = mapped_column(String(400), default="")
    model_name: Mapped[str] = mapped_column(String(200), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    study: Mapped[Study] = relationship(back_populates="ai_results")


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    kind: Mapped[str] = mapped_column(String(20))
    study_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("studies.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Sewa (lease) job: worker pemegang memperbarui heartbeat_at; job yang heartbeat-nya kedaluwarsa dikembalikan ke antrean
    worker_id: Mapped[str] = mapped_column(String(80), default="")
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkerHeartbeat(Base):
    """Detak hidup tiap proses worker (untuk pemulihan job dan pemantauan)."""
    __tablename__ = "worker_heartbeats"

    worker_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    hostname: Mapped[str] = mapped_column(String(120), default="")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, index=True)
    status: Mapped[str] = mapped_column(String(20), default="siap")
    current_job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    jobs_done: Mapped[int] = mapped_column(Integer, default=0)


class VLMCache(Base):
    """Cache draf MedGemma untuk permintaan identik (citra, metadata, model, dan versi prompt sama)."""
    __tablename__ = "vlm_cache"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    result: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, index=True)


class Diagnosis(Base):
    __tablename__ = "diagnoses"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    study_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("studies.id"), index=True)
    hospital_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("hospitals.id"))
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    findings: Mapped[str] = mapped_column(Text, default="")
    impression: Mapped[str] = mapped_column(Text, default="")
    diagnosis: Mapped[str] = mapped_column(Text, default="")
    icd10: Mapped[str] = mapped_column(String(20), default="")
    recommendation: Mapped[str] = mapped_column(Text, default="")
    ai_agreement: Mapped[str] = mapped_column(String(20), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)

    study: Mapped[Study] = relationship(back_populates="diagnoses")
    hospital: Mapped[Hospital] = relationship()
    author: Mapped[User] = relationship()


referral_studies = Table(
    "referral_studies",
    Base.metadata,
    Column("referral_id", ForeignKey("referrals.id"), primary_key=True),
    Column("study_id", ForeignKey("studies.id"), primary_key=True),
)


class Referral(Base):
    __tablename__ = "referrals"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    code: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), index=True)
    from_hospital_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("hospitals.id"), index=True)
    to_hospital_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("hospitals.id"), index=True)
    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    reason: Mapped[str] = mapped_column(Text, default="")
    clinical_summary: Mapped[str] = mapped_column(Text, default="")
    urgency: Mapped[str] = mapped_column(String(20), default="biasa")
    status: Mapped[str] = mapped_column(String(20), default="dikirim", index=True)
    response_note: Mapped[str] = mapped_column(Text, default="")
    responded_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    patient: Mapped[Patient] = relationship()
    from_hospital: Mapped[Hospital] = relationship(foreign_keys=[from_hospital_id])
    to_hospital: Mapped[Hospital] = relationship(foreign_keys=[to_hospital_id])
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    responded_by: Mapped[User | None] = relationship(foreign_keys=[responded_by_id])
    studies: Mapped[list[Study]] = relationship(secondary=referral_studies)


class Article(Base):
    __tablename__ = "articles"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    slug: Mapped[str] = mapped_column(String(220), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(40), index=True)
    summary: Mapped[str] = mapped_column(Text, default="")
    body: Mapped[str] = mapped_column(Text, default="")
    modality_tag: Mapped[str] = mapped_column(String(20), default="")
    cover_key: Mapped[str] = mapped_column(String(400), default="")
    featured: Mapped[bool] = mapped_column(Boolean, default=False)
    published: Mapped[bool] = mapped_column(Boolean, default=True)
    views: Mapped[int] = mapped_column(Integer, default=0)
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, index=True)

    author: Mapped[User | None] = relationship()


class RateHit(Base):
    """Satu percobaan gagal yang dihitung pembatas percobaan (lihat security.RateLimiter).

    Disimpan di basis data agar hitungan berlaku untuk semua proses aplikasi dan tidak hilang saat aplikasi dinyalakan ulang.
    Kunci (alamat IP, email, token) hanya disimpan sebagai hash."""
    __tablename__ = "rate_hits"
    __table_args__ = (Index("ix_rate_hits_bucket_key", "bucket", "key_hash"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    bucket: Mapped[str] = mapped_column(String(20))
    key_hash: Mapped[str] = mapped_column(String(64))
    at: Mapped[float] = mapped_column(Float, index=True)   # detik sejak epoch


class RecoveryCode(Base):
    """Kode pemulihan sekali pakai untuk verifikasi dua langkah; hanya hash SHA-256 yang disimpan."""

    __tablename__ = "user_recovery_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PasswordReset(Base):
    """Token atur ulang kata sandi lewat email: sekali pakai, berlaku 30 menit, disimpan sebagai hash."""

    __tablename__ = "password_resets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ip: Mapped[str] = mapped_column(String(64), default="")

    user: Mapped[User] = relationship()


class HospitalDocument(Base):
    """Dokumen izin operasional / sertifikat akreditasi yang diunggah fasilitas. Tidak pernah disajikan publik."""

    __tablename__ = "hospital_documents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    hospital_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("hospitals.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))            # izin | akreditasi
    filename: Mapped[str] = mapped_column(String(255))
    object_key: Mapped[str] = mapped_column(String(500))
    content_type: Mapped[str] = mapped_column(String(100))
    size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    uploaded_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)

    uploaded_by: Mapped[User | None] = relationship()


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    hospital_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("hospitals.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(50))
    patient_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("patients.id"), nullable=True, index=True)
    study_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("studies.id"), nullable=True)
    detail: Mapped[str] = mapped_column(Text, default="")
    ip: Mapped[str] = mapped_column(String(64), default="")

    user: Mapped[User | None] = relationship()
    hospital: Mapped[Hospital | None] = relationship()
    patient: Mapped[Patient | None] = relationship()
