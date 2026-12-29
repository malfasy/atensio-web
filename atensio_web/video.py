"""Rekaman video webcam anak selama tes: simpan, sajikan, hapus.

File disimpan di VIDEO_DIR dengan nama `<uuid sesi>.<ekstensi>`, bukan di database
(2 menit ~ 10-20 MB). Folder ini tidak pernah disajikan sebagai file statis: video hanya
bisa dibuka lewat rute yang mengecek peran peneliti.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from fastapi import UploadFile

from .config import config
from .models import ScreeningSession, SessionVideo

MIME_EXT = {"video/webm": "webm", "video/mp4": "mp4", "video/x-matroska": "mkv"}


class VideoError(ValueError):
    pass


class VideoConflict(VideoError):
    pass


def base_mime(mime: str | None) -> str:
    return (mime or "").split(";")[0].strip().lower()


def video_path(v: SessionVideo) -> Path:
    return config.video_dir / v.filename


async def store_video(s: ScreeningSession, upload: UploadFile, start_offset_ms: float | None,
                      duration_s: float | None) -> tuple[SessionVideo, bool]:
    """Tulis ke file sementara di folder yang sama, hitung SHA-256, lalu ganti nama (atomik).
    Kembali (video, duplikat). Unggah ulang isi yang sama = duplikat (tidak ditulis ulang);
    isi berbeda untuk sesi yang sudah punya video ditolak, file lama tidak ditimpa.
    Pemanggil yang commit; bila commit gagal, panggil remove_files([video.filename])."""
    mime = base_mime(upload.content_type)
    if mime not in MIME_EXT:
        raise VideoError(f"Format video tidak didukung ({mime or 'tanpa tipe'}).")
    limit = config.max_video_mb * 1024 * 1024
    config.video_dir.mkdir(parents=True, exist_ok=True)
    h, size = hashlib.sha256(), 0
    fd, tmp = tempfile.mkstemp(dir=config.video_dir, prefix=".unggah-", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as out:
            while chunk := await upload.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise VideoError(f"Video lebih dari {config.max_video_mb} MB.")
                h.update(chunk)
                out.write(chunk)
        if size == 0:
            raise VideoError("File video kosong.")
        digest = h.hexdigest()
        if s.video is not None:
            if s.video.sha256 == digest:
                return s.video, True
            raise VideoConflict("Sesi ini sudah punya video lain; video tidak ditimpa.")
        name = f"{s.uuid}.{MIME_EXT[mime]}"
        if mime == "video/webm":
            fix_webm_duration(Path(tmp))
        os.replace(tmp, config.video_dir / name)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return SessionVideo(screening_session_id=s.id, filename=name, mime=mime, bytes=size, sha256=digest,
                        start_offset_ms=start_offset_ms, duration_s=duration_s), False


def fix_webm_duration(path: Path) -> bool:
    """WebM dari MediaRecorder tidak menyimpan durasi, jadi pemutar tidak bisa di-seek
    sebelum selesai dimuat. Bila ffmpeg ada di server, tulis ulang kontainernya (tanpa
    encode ulang) supaya durasi tercatat. Tanpa ffmpeg: file asli dipakai apa adanya.
    SHA-256 di database tetap milik file yang diunggah (untuk deteksi unggah ulang)."""
    ff = shutil.which("ffmpeg")
    if not ff:
        return False
    out = path.with_name(path.name + ".remux.webm")
    try:
        r = subprocess.run([ff, "-v", "error", "-y", "-i", str(path), "-c", "copy", str(out)],
                           capture_output=True, timeout=120)
        if r.returncode == 0 and out.stat().st_size > 0:
            os.replace(out, path)
            return True
    except (OSError, subprocess.SubprocessError):
        pass
    finally:
        out.unlink(missing_ok=True)
    return False


def remove_files(names: list[str]) -> None:
    for name in names:
        if name and "/" not in name and "\\" not in name:
            (config.video_dir / name).unlink(missing_ok=True)
