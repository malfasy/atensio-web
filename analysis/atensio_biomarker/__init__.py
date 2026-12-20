"""Ekstraksi biomarker gaze Atensio dari CSV mentah.

Modul ini dipakai di dua tempat dengan kode yang SAMA:
  1. analisis offline + training model (notebook / CLI)
  2. layanan scoring di website (nanti)
Naikkan __version__ setiap kali definisi atau parameter berubah; nilainya
ikut tercatat di setiap baris hasil (kolom extractor_version).
"""
__version__ = "0.1.1"  # 0.1.1: kolom identitas sesi_id/sesi_ke/kelompok_usia (definisi biomarker sama)

from .io import read_session, read_session_text, Session  # noqa: E402,F401
from .idt import detect_fixations  # noqa: E402,F401
from .biomarkers import extract, quality_checks, Params  # noqa: E402,F401
