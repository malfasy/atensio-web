"""Tabel database. Satu database PostgreSQL dipakai bersama oleh aplikasi pengambilan
data dan aplikasi final (syarat pembimbing)."""
from __future__ import annotations

import uuid as uuidlib
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import (JSON, Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text,
                        UniqueConstraint)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

Json = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Site(TimestampMixin, Base):
    """Lokasi pengambilan data (RS, klinik, sekolah)."""
    __tablename__ = "sites"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    city: Mapped[str | None] = mapped_column(String(255))


class User(TimestampMixin, Base):
    __tablename__ = "users"
    ROLE_OPERATOR = "operator"
    ROLE_RESEARCHER = "peneliti"
    ROLES = (ROLE_OPERATOR, ROLE_RESEARCHER)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    email: Mapped[str] = mapped_column(String(255), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default=ROLE_OPERATOR)
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id", ondelete="SET NULL"))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    site: Mapped[Site | None] = relationship(lazy="joined")

    @property
    def is_researcher(self) -> bool:
        return self.role == self.ROLE_RESEARCHER

    @property
    def role_label(self) -> str:
        return "Peneliti" if self.is_researcher else "Operator"


class Subject(TimestampMixin, Base):
    """Satu anak = satu subjek. Anak yang datang lagi = subjek sama, sesi baru.
    Kode otomatis (ATS-0001) tanpa informasi kelompok; label di subject_labels."""
    __tablename__ = "subjects"
    # Kode = id. SQLite tanpa AUTOINCREMENT memakai ulang id terbesar yang dihapus (anak baru
    # akan mendapat kode subjek yang sudah dihapus). PostgreSQL memakai sequence: aman.
    __table_args__ = {"sqlite_autoincrement": True}
    SEXES = {"L": "Laki-laki", "P": "Perempuan"}

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str | None] = mapped_column(String(20), unique=True)
    sex: Mapped[str] = mapped_column(String(1))
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id", ondelete="SET NULL"))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    notes: Mapped[str | None] = mapped_column(Text)

    site: Mapped[Site | None] = relationship()
    sessions: Mapped[list["ScreeningSession"]] = relationship(
        back_populates="subject", order_by="ScreeningSession.session_no", cascade="all, delete-orphan")
    labels: Mapped[list["SubjectLabel"]] = relationship(
        back_populates="subject", order_by="SubjectLabel.rater_name", cascade="all, delete-orphan")

    @property
    def sex_label(self) -> str:
        return self.SEXES.get(self.sex, self.sex)

    def label_consensus(self) -> dict[str, Any]:
        """Label akhir = mayoritas mutlak. "tidak_yakin" dihitung sebagai suara tanpa pilihan."""
        n = len(self.labels)
        asd = sum(1 for l in self.labels if l.label == "asd")
        td = sum(1 for l in self.labels if l.label == "td")
        label = "asd" if n and asd * 2 > n else "td" if n and td * 2 > n else None
        return {"label": label, "asd": asd, "td": td, "unsure": n - asd - td, "raters": n}


class ScreeningSession(TimestampMixin, Base):
    __tablename__ = "screening_sessions"
    __table_args__ = (UniqueConstraint("subject_id", "session_no"),)

    RUNNING, RECORDED, CALIBRATION_FAILED, CANCELLED = "berjalan", "terekam", "gagal_kalibrasi", "dibatalkan"
    STATUS_LABELS = {
        RUNNING: "Berjalan / belum selesai",
        RECORDED: "Terekam",
        CALIBRATION_FAILED: "Dihentikan: kalibrasi gagal",
        CANCELLED: "Dibatalkan",
    }
    EXTRACTION_PENDING, EXTRACTION_DONE, EXTRACTION_FAILED = "menunggu", "selesai", "gagal"

    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[str] = mapped_column(String(36), unique=True, default=lambda: str(uuidlib.uuid4()))
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id", ondelete="CASCADE"))
    session_no: Mapped[int] = mapped_column(Integer)
    operator_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id", ondelete="SET NULL"))

    age_years: Mapped[int] = mapped_column(Integer)          # usia saat sesi
    age_group: Mapped[str] = mapped_column(String(20))       # balita / usia_sd
    note: Mapped[str | None] = mapped_column(Text)

    status: Mapped[str] = mapped_column(String(20), default=RUNNING, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recorded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Ambang yang berlaku saat sesi + SEMUA percobaan (bahan justifikasi ambang).
    calibration_threshold_px: Mapped[int] = mapped_column(Integer)
    calibration_max_attempts: Mapped[int] = mapped_column(Integer)
    calibration_attempts: Mapped[list | None] = mapped_column(Json, default=list)
    calibration_error_px: Mapped[float | None] = mapped_column(Float)

    # Ringkasan dari header CSV.
    gaze_source: Mapped[str | None] = mapped_column(String(20))        # webgazer / simulasi
    validation_post_error_px: Mapped[float | None] = mapped_column(Float)
    drift_px: Mapped[float | None] = mapped_column(Float)
    distance_cm_est: Mapped[float | None] = mapped_column(Float)       # perkiraan kasar
    stage_width_px: Mapped[float | None] = mapped_column(Float)
    stage_height_px: Mapped[float | None] = mapped_column(Float)
    aoi_social: Mapped[dict | None] = mapped_column(Json)
    aoi_geometric: Mapped[dict | None] = mapped_column(Json)
    # Sisi AOI sosial di layar (kiri/kanan), diseimbangkan antar sesi oleh server.
    social_side: Mapped[str | None] = mapped_column(String(10))
    # Orang tua/wali setuju anak direkam video webcam selama tes (dicentang operator).
    video_consent: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    n_samples: Mapped[int | None] = mapped_column(Integer)
    n_stimulus_samples: Mapped[int | None] = mapped_column(Integer)
    stimulus_duration_s: Mapped[float | None] = mapped_column(Float)
    meta: Mapped[dict | None] = mapped_column(Json)                     # seluruh header CSV

    extraction_status: Mapped[str | None] = mapped_column(String(20))
    extraction_error: Mapped[str | None] = mapped_column(Text)

    # Keputusan peneliti untuk analisis (data tidak dihapus).
    excluded: Mapped[bool] = mapped_column(Boolean, default=False)
    exclusion_reason: Mapped[str | None] = mapped_column(Text)

    subject: Mapped[Subject] = relationship(back_populates="sessions")
    operator: Mapped[User | None] = relationship(foreign_keys=[operator_id])
    site: Mapped[Site | None] = relationship()
    recording: Mapped["SessionRecording | None"] = relationship(
        back_populates="session", cascade="all, delete-orphan", uselist=False)
    video: Mapped["SessionVideo | None"] = relationship(
        back_populates="session", cascade="all, delete-orphan", uselist=False)
    results: Mapped[list["BiomarkerResult"]] = relationship(
        back_populates="session", cascade="all, delete-orphan", order_by="BiomarkerResult.id")

    @property
    def current_result(self) -> "BiomarkerResult | None":
        cur = [r for r in self.results if r.is_current]
        return cur[-1] if cur else None

    @property
    def status_label(self) -> str:
        return self.STATUS_LABELS.get(self.status, self.status)

    @property
    def is_recorded(self) -> bool:
        return self.status == self.RECORDED

    @property
    def is_simulated(self) -> bool:
        return self.gaze_source == "simulasi"

    @property
    def attempts_used(self) -> int:
        return len(self.calibration_attempts or [])

    @property
    def has_passed_calibration(self) -> bool:
        return any(a.get("pass") for a in (self.calibration_attempts or []))

    @property
    def calibration_ready(self) -> bool:
        """Percobaan TERAKHIR lolos. Model WebGazer yang dipakai stimulus adalah hasil
        kalibrasi terakhir (tiap percobaan mulai dari model kosong), jadi lolos di
        percobaan sebelumnya tidak cukup bila sesudahnya kalibrasi diulang dan gagal."""
        attempts = self.calibration_attempts or []
        return bool(attempts) and bool(attempts[-1].get("pass"))


class SessionRecording(TimestampMixin, Base):
    """CSV mentah = sumber utama. Disimpan di database supaya ikut ke aplikasi final."""
    __tablename__ = "session_recordings"
    id: Mapped[int] = mapped_column(primary_key=True)
    screening_session_id: Mapped[int] = mapped_column(
        ForeignKey("screening_sessions.id", ondelete="CASCADE"), unique=True)
    filename: Mapped[str] = mapped_column(String(255))
    format_version: Mapped[int | None] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    bytes: Mapped[int] = mapped_column(Integer)
    csv: Mapped[str] = mapped_column(Text)
    session: Mapped[ScreeningSession] = relationship(back_populates="recording")


class SessionVideo(TimestampMixin, Base):
    """Rekaman video webcam anak selama tes (fiksasi s.d. akhir stimulus), untuk melihat
    perilaku. File di VIDEO_DIR (terlalu besar untuk database); di sini metadatanya.
    Sinkron dengan CSV: detik ke-v video = t_ms (start_offset_ms + v*1000). Jeda tes ikut
    menjeda rekaman, jadi jam video sama dengan jam t_ms."""
    __tablename__ = "session_videos"
    id: Mapped[int] = mapped_column(primary_key=True)
    screening_session_id: Mapped[int] = mapped_column(
        ForeignKey("screening_sessions.id", ondelete="CASCADE"), unique=True)
    filename: Mapped[str] = mapped_column(String(255))     # nama file di VIDEO_DIR
    mime: Mapped[str] = mapped_column(String(80))
    bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    start_offset_ms: Mapped[float | None] = mapped_column(Float)
    duration_s: Mapped[float | None] = mapped_column(Float)
    session: Mapped[ScreeningSession] = relationship(back_populates="video")


class GazeSample(Base):
    """Salinan terstruktur CSV, satu baris per sampel (untuk query/analisis)."""
    __tablename__ = "gaze_samples"
    __table_args__ = (UniqueConstraint("screening_session_id", "seq"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    screening_session_id: Mapped[int] = mapped_column(ForeignKey("screening_sessions.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column(Integer)
    t_ms: Mapped[float] = mapped_column(Float)
    wg_ms: Mapped[float | None] = mapped_column(Float)
    phase: Mapped[str] = mapped_column(String(16))
    video_time_s: Mapped[float | None] = mapped_column(Float)
    valid: Mapped[bool] = mapped_column(Boolean)
    gaze_x: Mapped[float | None] = mapped_column(Float)
    gaze_y: Mapped[float | None] = mapped_column(Float)
    stage_x: Mapped[float | None] = mapped_column(Float)
    stage_y: Mapped[float | None] = mapped_column(Float)
    aoi: Mapped[str | None] = mapped_column(String(16))
    head_dx: Mapped[float | None] = mapped_column(Float)
    head_dy: Mapped[float | None] = mapped_column(Float)
    head_scale: Mapped[float | None] = mapped_column(Float)


class BiomarkerResult(TimestampMixin, Base):
    """Hasil ekstraksi. Hitung ulang menambah baris; is_current menandai yang terbaru."""
    __tablename__ = "biomarker_results"
    id: Mapped[int] = mapped_column(primary_key=True)
    screening_session_id: Mapped[int] = mapped_column(
        ForeignKey("screening_sessions.id", ondelete="CASCADE"), index=True)
    extractor_version: Mapped[str] = mapped_column(String(20))
    params: Mapped[dict] = mapped_column(Json)
    qc_pass: Mapped[bool] = mapped_column(Boolean)
    qc_reasons: Mapped[str | None] = mapped_column(Text)
    metrics: Mapped[dict] = mapped_column(Json)
    quality_checks: Mapped[list] = mapped_column(Json)
    fixations: Mapped[list] = mapped_column(Json)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    session: Mapped[ScreeningSession] = relationship(back_populates="results")


class SubjectLabel(TimestampMixin, Base):
    """Label dari beberapa psikiater per subjek. Label akhir = mayoritas."""
    __tablename__ = "subject_labels"
    __table_args__ = (UniqueConstraint("subject_id", "rater_name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id", ondelete="CASCADE"))
    rater_name: Mapped[str] = mapped_column(String(120))
    label: Mapped[str] = mapped_column(String(20))          # asd / td / tidak_yakin
    basis: Mapped[str] = mapped_column(String(30))
    notes: Mapped[str | None] = mapped_column(Text)
    labeled_on: Mapped[date | None] = mapped_column(Date)
    entered_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    subject: Mapped[Subject] = relationship(back_populates="labels")


class SubjectDeletion(Base):
    """Catatan penghapusan data subjek (mis. orang tua menarik persetujuan). Datanya
    sendiri sudah terhapus; yang tersisa hanya kode pseudonim, jumlah, dan alasan,
    untuk pelaporan alur partisipan di skripsi."""
    __tablename__ = "subject_deletions"
    REASONS = {
        "tarik_persetujuan": "Orang tua/wali menarik persetujuan",
        "data_uji": "Data uji coba alat (bukan subjek penelitian)",
        "salah_input": "Salah input / subjek ganda",
        "lainnya": "Lainnya",
    }
    id: Mapped[int] = mapped_column(primary_key=True)
    subject_code: Mapped[str] = mapped_column(String(20))
    n_sessions: Mapped[int] = mapped_column(Integer)
    n_recordings: Mapped[int] = mapped_column(Integer)
    n_labels: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(30))
    reason_note: Mapped[str | None] = mapped_column(Text)
    deleted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    deleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    deleter: Mapped[User | None] = relationship()

    @property
    def reason_label(self) -> str:
        return self.REASONS.get(self.reason, self.reason)


class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Any] = mapped_column(Json)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
