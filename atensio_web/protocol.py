"""Aturan protokol Atensio: kelompok usia, kebijakan kalibrasi, label, pengaturan."""
from __future__ import annotations

import secrets
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import AppSetting, ScreeningSession

SUBJECT_CODE_PREFIX = "ATS"

AGE_GROUPS = {
    "balita": {"label": "Balita (3–5 tahun)", "min": 3, "max": 5},
    "usia_sd": {"label": "Usia SD (6–10 tahun)", "min": 6, "max": 10},
}
AGE_MIN = min(g["min"] for g in AGE_GROUPS.values())
AGE_MAX = max(g["max"] for g in AGE_GROUPS.values())

LABELS = {"asd": "ASD", "td": "TD (tipikal)", "tidak_yakin": "Tidak yakin"}
LABEL_BASES = {
    "diagnosis_klinis": "Diagnosis klinis (DSM-5)",
    "instrumen_baku": "Instrumen baku (mis. ADOS-2, CARS, M-CHAT)",
    "observasi": "Observasi langsung",
    "replay_gaze": "Meninjau replay gaze Atensio",
}


def subject_code(subject_id: int) -> str:
    return f"{SUBJECT_CODE_PREFIX}-{subject_id:04d}"


def age_group(age: int) -> str | None:
    for key, g in AGE_GROUPS.items():
        if g["min"] <= age <= g["max"]:
            return key
    return None


def age_group_label(key: str | None) -> str:
    return AGE_GROUPS.get(key or "", {}).get("label", key or "")


# ---------------------------------------------------------------- stimulus
# Satu video 2 menit (masukan dr. Zain, 29 Des 2026): intro 10 dtk penarik perhatian di
# tengah layar, lalu split-screen sosial vs geometris 110 dtk. Intro direkam (fase "intro")
# tapi TIDAK ikut dihitung biomarker. Durasi di bawah hanya dipakai bila file video
# belum ada (placeholder); bila ada, durasi file yang berlaku.
STIMULUS_INTRO_S = 10
STIMULUS_MAIN_S = 110
STIMULUS_FILES = {"intro": "intro.mp4", "main": "utama.mp4", "main_right": "utama_sosial_kanan.mp4"}

# Sisi sosial diseimbangkan antar anak (Pierce et al., 2011: 50% kiri, 50% kanan).
SOCIAL_SIDES = ("kiri", "kanan")
SOCIAL_SIDE_LABELS = {"kiri": "Sosial di kiri", "kanan": "Sosial di kanan"}
_SIDE_ALIASES = {"kiri": "kiri", "left": "kiri", "kanan": "kanan", "right": "kanan"}


def normalize_side(value: Any) -> str | None:
    return _SIDE_ALIASES.get(str(value or "").strip().lower())


def assign_social_side(db: Session) -> str:
    """Sisi yang lebih jarang dipakai di antara sesi terekam yang tidak dieksklusi;
    seri -> acak. Menjaga proporsi kiri:kanan mendekati 1:1 sepanjang pengambilan data."""
    rows = db.execute(
        select(ScreeningSession.social_side, func.count())
        .where(ScreeningSession.status == ScreeningSession.RECORDED,
               ScreeningSession.excluded.is_(False),
               ScreeningSession.social_side.in_(SOCIAL_SIDES))
        .group_by(ScreeningSession.social_side)).all()
    counts = {side: 0 for side in SOCIAL_SIDES}
    counts.update({side: n for side, n in rows})
    low = min(counts.values())
    return secrets.choice([side for side in SOCIAL_SIDES if counts[side] == low])


# ---------------------------------------------------------------- pengaturan
# Nilai awal. Bisa diubah peneliti; nilai yang berlaku ikut tersimpan di tiap sesi.
DEFAULTS: dict[str, float | int] = {
    # Proposal: <= 100 px; aplikasi sebelumnya 180 px. BELUM final, harus dijustifikasi
    # dengan data (semua percobaan kalibrasi dicatat).
    "calibration_threshold_px": 180,
    "calibration_max_attempts": 3,
    # Asumsi perkiraan jarak mata-kamera.
    "camera_hfov_deg": 60,
    "child_ipd_cm": 5.2,
    # Ambang QC lain (nama field Params di atensio_biomarker).
    "qc_min_valid_ratio": 0.5,
    "qc_min_viewed_ratio": 0.25,
    "qc_min_sampling_hz": 15,
}
# kunci -> (tipe, min, max, label, satuan, penjelasan, step)
SETTING_SPECS: dict[str, tuple] = {
    "calibration_threshold_px": (int, 40, 400, "Ambang error kalibrasi", "px",
        "Lolos bila error validasi ≤ nilai ini dan semua titik sah. Proposal: ≤ 100 px; aplikasi sebelumnya 180 px. Perlu diputuskan dan dijustifikasi dengan data di bawah.", 1),
    "calibration_max_attempts": (int, 1, 5, "Maksimal percobaan kalibrasi", "kali",
        "Gagal sebanyak ini, sesi dihentikan dan dicatat.", 1),
    "camera_hfov_deg": (float, 40, 120, "Sudut pandang horizontal webcam", "°",
        "Asumsi untuk perkiraan jarak mata–kamera. Laptop umumnya 55–78°.", 1),
    "child_ipd_cm": (float, 4, 7, "Jarak antar-pupil anak (asumsi)", "cm",
        "Rata-rata kasar anak 3–10 tahun ±5,0–5,5 cm. Hanya memengaruhi angka jarak.", 0.1),
    "qc_min_valid_ratio": (float, 0, 1, "QC: proporsi sampel valid minimum", "(0–1)",
        "Sampel stimulus dengan wajah/prediksi terdeteksi.", 0.01),
    "qc_min_viewed_ratio": (float, 0, 1, "QC: proporsi stimulus dilihat minimum", "(0–1)",
        "Sampel di dalam AOI sosial/geometris.", 0.01),
    "qc_min_sampling_hz": (float, 1, 60, "QC: sampling rate minimum", "Hz",
        "Sampel valid per detik saat stimulus.", 1),
}


def get_settings(db: Session) -> dict[str, Any]:
    stored = {s.key: s.value for s in db.scalars(select(AppSetting))}
    return {k: stored.get(k, v) for k, v in DEFAULTS.items()}


def validate_settings(form: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    clean, errors = {}, {}
    for key, (typ, lo, hi, label, *_rest) in SETTING_SPECS.items():
        raw = str(form.get(key, "")).strip().replace(",", ".")
        try:
            val = typ(float(raw)) if typ is int else float(raw)
            if typ is int and float(raw) != int(float(raw)):
                raise ValueError
        except ValueError:
            errors[key] = f"{label}: harus berupa angka{' bulat' if typ is int else ''}."
            continue
        if not lo <= val <= hi:
            errors[key] = f"{label}: harus antara {lo} dan {hi}."
            continue
        clean[key] = val
    return clean, errors


def save_settings(db: Session, values: dict[str, Any], user_id: int | None) -> None:
    for k, v in values.items():
        row = db.get(AppSetting, k)
        if row is None:
            db.add(AppSetting(key=k, value=v, updated_by=user_id))
        else:
            row.value, row.updated_by = v, user_id
    db.commit()


def scoring_params(settings: dict[str, Any], calibration_threshold_px: int | None = None) -> dict[str, float]:
    """Parameter Params di atensio_biomarker. Ambang QC kalibrasi = ambang sesi."""
    return {
        "max_calibration_error_px": float(calibration_threshold_px or settings["calibration_threshold_px"]),
        "min_valid_ratio": float(settings["qc_min_valid_ratio"]),
        "min_viewed_ratio": float(settings["qc_min_viewed_ratio"]),
        "min_sampling_hz": float(settings["qc_min_sampling_hz"]),
    }


# ---------------------------------------------------------------- kalibrasi
def evaluate_calibration(threshold_px: int, max_attempts: int, attempt: int, error_px: float | None,
                         valid_points: int, total_points: int) -> dict[str, Any]:
    """Notifikasi kalibrasi (masukan bimbingan): lolos (angka + batas); gagal percobaan
    1..maks-1 boleh ulang; gagal percobaan ke-maks: sesi dihentikan."""
    complete = total_points > 0 and valid_points == total_points
    passed = complete and error_px is not None and error_px <= threshold_px
    reason = None
    if not passed:
        if error_px is None:
            reason = "Validasi tidak menangkap prediksi gaze."
        elif not complete:
            reason = (f"{total_points - valid_points} dari {total_points} titik validasi kurang data "
                      "(wajah/mata tidak terbaca).")
        else:
            reason = f"Error {round(error_px)} px di atas batas {threshold_px} px."
    last = attempt >= max_attempts
    return {
        "pass": passed,
        "outcome": "lolos" if passed else ("dihentikan" if last else "ulang"),
        "can_retry": not passed and not last,
        "stop": not passed and last,
        "reason": reason,
    }


# ---------------------------------------------------------------- tampilan biomarker
# kunci kolom hasil => (label, satuan, desimal, catatan). BELUM ada rentang rujukan.
BIOMARKERS: dict[str, tuple[str, str, int, str | None]] = {
    "spi": ("SPI (indeks preferensi sosial)", "", 3, "durasi fiksasi sosial / (sosial + geometris)"),
    "pct_geometric_fixation": ("Fiksasi ke AOI geometris", "%", 1, "pembanding: ambang Pierce dkk. (2011) > 69%, bukan rujukan lokal"),
    "tff_social_ms": ("TFF AOI sosial", "ms", 0, "onset stimulus sampai fiksasi pertama"),
    "tff_geometric_ms": ("TFF AOI geometris", "ms", 0, None),
    "fix_dur_social_ms": ("Durasi fiksasi sosial", "ms", 0, None),
    "fix_dur_geometric_ms": ("Durasi fiksasi geometris", "ms", 0, None),
    "fix_dur_total_ms": ("Durasi fiksasi total", "ms", 0, None),
    "fix_count_social": ("Jumlah fiksasi sosial", "", 0, None),
    "fix_count_geometric": ("Jumlah fiksasi geometris", "", 0, None),
    "fix_count_total": ("Jumlah fiksasi total", "", 0, None),
    "glance_count_social": ("Glance count sosial", "", 0, "kunjungan ke AOI; fiksasi berurutan di AOI sama = 1"),
    "glance_count_geometric": ("Glance count geometris", "", 0, None),
    "gaze_velocity_mean_px_s": ("Kecepatan gaze rata-rata", "px/s", 0, "bukan derajat sudut pandang"),
    "gaze_velocity_median_px_s": ("Kecepatan gaze median", "px/s", 0, None),
    "gaze_velocity_mean_stagew_s": ("Kecepatan gaze rata-rata", "lebar panggung/s", 3, "sebanding antar layar"),
}


def fmt_id(value: float, decimals: int) -> str:
    """Format angka gaya Indonesia: 1.234,5"""
    s = f"{value:,.{decimals}f}"
    return s.replace(",", "_").replace(".", ",").replace("_", ".")


def biomarker_rows(metrics: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for key, (label, unit, dec, note) in BIOMARKERS.items():
        v = metrics.get(key)
        ok = isinstance(v, (int, float)) and v == v
        rows.append({"label": label, "note": note,
                     "value": (fmt_id(float(v), dec) + (f" {unit}" if unit else "")) if ok else "tidak ada"})
    return rows
