"""Konfigurasi dari environment (.env). Satu tempat untuk semua nilai yang beda antar mesin."""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _bool(v: str | None, default: bool = False) -> bool:
    if v is None or v == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "ya", "on")


def _database_url(raw: str | None) -> str:
    """Terima URL gaya Supabase/Heroku (postgres://...) dan arahkan ke driver psycopg 3."""
    url = raw or f"sqlite:///{BASE_DIR / 'atensio.db'}"
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


def _secret_key() -> str:
    key = os.getenv("SECRET_KEY")
    if key:
        return key
    if os.getenv("APP_ENV", "local") not in ("local", "testing"):
        raise RuntimeError("SECRET_KEY wajib diisi di .env untuk APP_ENV selain local.")
    f = BASE_DIR / ".secret_key"
    if not f.exists():
        f.write_text(secrets.token_urlsafe(48))
    return f.read_text().strip()


def _https_only() -> bool:
    """Cookie login hanya lewat HTTPS. Default: aktif di production (tidak bisa lupa),
    mati di laptop. Bisa dipaksa lewat SESSION_HTTPS_ONLY."""
    return _bool(os.getenv("SESSION_HTTPS_ONLY"), os.getenv("APP_ENV", "local") == "production")


@dataclass
class Config:
    app_env: str = field(default_factory=lambda: os.getenv("APP_ENV", "local"))
    database_url: str = field(default_factory=lambda: _database_url(os.getenv("DATABASE_URL")))
    # Wajib diisi di server. Untuk lokal dibuat sekali dan disimpan di file .secret_key.
    secret_key: str = field(default_factory=lambda: _secret_key())
    # true di server ber-HTTPS: cookie login hanya dikirim lewat HTTPS (+ header HSTS).
    https_only: bool = field(default_factory=_https_only)
    session_hours: int = field(default_factory=lambda: int(os.getenv("SESSION_HOURS", "8")))
    timezone: str = field(default_factory=lambda: os.getenv("APP_TIMEZONE", "Asia/Jakarta"))
    max_upload_mb: int = field(default_factory=lambda: int(os.getenv("MAX_UPLOAD_MB", "50")))
    # Salinan per sampel di tabel gaze_samples. Default mati: CSV mentah di
    # session_recordings sudah sumber utama, dan salinan ini memakan sebagian besar kuota
    # database. Bisa diisi belakangan: python -m atensio_web samples --all
    store_gaze_samples: bool = field(default_factory=lambda: _bool(os.getenv("STORE_GAZE_SAMPLES"), False))
    # Folder video stimulus (intro.mp4, utama.mp4, opsional utama_sosial_kanan.mp4).
    stimulus_dir: Path = field(default_factory=lambda: Path(os.getenv("STIMULUS_DIR") or BASE_DIR / "stimulus"))
    # Rekaman video webcam anak (data pribadi): di luar static/, hanya bisa dibuka peneliti.
    video_dir: Path = field(default_factory=lambda: Path(os.getenv("VIDEO_DIR") or BASE_DIR / "rekaman_video"))
    max_video_mb: int = field(default_factory=lambda: int(os.getenv("MAX_VIDEO_MB", "200")))

    @property
    def is_local(self) -> bool:
        return self.app_env in ("local", "testing")

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


config = Config()
