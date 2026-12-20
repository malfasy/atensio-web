"""Ekstraksi 6 biomarker gaze + metrik kualitas (QC) dari satu sesi.

Definisi operasional (WAJIB dicocokkan dengan BAB 3 proposal):

1. SPI (social preference index)
   = durasi fiksasi di AOI sosial / (durasi fiksasi AOI sosial + AOI geometris).
   Juga dilaporkan `pct_geometric_fixation` = 1 - SPI (dalam %), untuk ambang
   Pierce et al. (2011): > 69% waktu fiksasi ke geometris.
2. TFF (time to first fixation) = waktu dari onset stimulus sampai fiksasi
   pertama yang jatuh di AOI tsb (ms), per AOI. Kosong (NaN) bila tidak pernah.
3. Total durasi fiksasi per AOI dan total (ms).
4. Jumlah fiksasi per AOI dan total.
5. Glance count = jumlah kunjungan ke AOI: rangkaian fiksasi berturut-turut di
   AOI yang sama dihitung satu glance; fiksasi di luar AOI memutus rangkaian.
6. Kecepatan gaze rata-rata = rata-rata kecepatan titik-ke-titik antar sampel
   valid berurutan (jeda <= max_gap_ms), dalam px/detik dan dalam lebar
   panggung/detik (supaya sebanding antar layar). Tidak dikonversi ke derajat
   sudut pandang karena jarak mata-layar tidak diukur.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from . import __version__
from .idt import detect_fixations
from .io import Session

AOIS = ("social", "geometric")


@dataclass
class Params:
    dispersion_px: float = 70.0       # I-DT, proposal: Δ = 70 px
    min_fix_ms: float = 100.0         # I-DT, proposal: Dmin = 100 ms
    max_gap_ms: float = 150.0         # jeda antar sampel yang dianggap data putus
    # --- ambang QC (sementara; sesuaikan dengan keputusan akhir proposal) ---
    max_calibration_error_px: float = 100.0   # proposal: <= 100 px
    min_valid_ratio: float = 0.50     # proporsi sampel valid minimum
    min_viewed_ratio: float = 0.25    # Xu: trial dieksklusi bila < 25% dilihat
    min_sampling_hz: float = 15.0     # fps efektif minimum


def label_aoi(session: Session, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    lab = np.full(len(x), "outside", dtype=object)
    for name in AOIS:
        lab[session.aoi[name].contains(x, y)] = name
    return lab


def _glances(seq: list[str]) -> dict[str, int]:
    counts = {a: 0 for a in AOIS}
    prev = None
    for a in seq:
        if a in counts and a != prev:
            counts[a] += 1
        prev = a
    return counts


def _velocity(s: pd.DataFrame, max_gap_ms: float) -> np.ndarray:
    t, x, y, v = (s[c].to_numpy() for c in ("time_ms", "x", "y", "valid"))
    dt = np.diff(t)
    ok = v[1:] & v[:-1] & (dt > 0) & (dt <= max_gap_ms)
    dist = np.hypot(np.diff(x), np.diff(y))
    return dist[ok] / (dt[ok] / 1000.0)


def extract(session: Session, p: Params | None = None) -> tuple[dict, pd.DataFrame]:
    """Kembalikan (baris hasil satu sesi, tabel fiksasi berlabel AOI)."""
    p = p or Params()
    s = session.samples
    fix = detect_fixations(s, p.dispersion_px, p.min_fix_ms, p.max_gap_ms)
    fix["aoi"] = label_aoi(session, fix["x"].to_numpy(), fix["y"].to_numpy()) if len(fix) else []

    m = session.meta
    row: dict = {
        "file": session.path.split("/")[-1],
        "kode_subjek": m.get("kode_subjek", ""),
        "sesi_id": m.get("sesi_id", ""),
        "sesi_ke": m.get("sesi_ke", ""),
        "usia_tahun": m.get("usia_tahun", ""),
        "kelompok_usia": m.get("kelompok_usia", ""),
        "jenis_kelamin": m.get("jenis_kelamin", ""),
        "kelompok": m.get("kelompok", ""),
        "tanggal": m.get("tanggal", ""),
    }

    # ---------------- QC ----------------
    n = len(s)
    n_valid = int(s["valid"].sum())
    dur_s = (s["time_ms"].iloc[-1] - s["time_ms"].iloc[0]) / 1000.0 if n > 1 else 0.0
    vs = s[s["valid"]]
    in_aoi = label_aoi(session, vs["x"].to_numpy(), vs["y"].to_numpy()) != "outside"
    viewed = float(in_aoi.sum()) / n if n else 0.0
    hz = n_valid / dur_s if dur_s > 0 else 0.0
    cal = session.meta_num("validasi_error_px")
    simulated = "SIMULASI" in m.get("sumber_gaze", "").upper()
    overlay = m.get("overlay_uji_terlihat_saat_tes", "") == "ya"

    reasons = []
    if simulated:
        reasons.append("sumber gaze simulasi")
    if overlay:
        reasons.append("overlay uji terlihat oleh anak")
    if not np.isfinite(cal):
        reasons.append("error validasi awal tidak tercatat")
    elif cal > p.max_calibration_error_px:
        reasons.append(f"error validasi {cal:.0f} px > {p.max_calibration_error_px:.0f} px")
    if n and n_valid / n < p.min_valid_ratio:
        reasons.append(f"sampel valid {n_valid / n:.0%} < {p.min_valid_ratio:.0%}")
    if viewed < p.min_viewed_ratio:
        reasons.append(f"stimulus dilihat {viewed:.0%} < {p.min_viewed_ratio:.0%}")
    if hz < p.min_sampling_hz:
        reasons.append(f"sampling {hz:.1f} Hz < {p.min_sampling_hz:.0f} Hz")

    row.update({
        "qc_lolos": not reasons,
        "qc_alasan": "; ".join(reasons),
        "durasi_stimulus_s": round(dur_s, 2),
        "n_sampel": n,
        "rasio_sampel_valid": round(n_valid / n, 4) if n else np.nan,
        "rasio_stimulus_dilihat": round(viewed, 4),
        "sampling_hz": round(hz, 2),
        "error_validasi_awal_px": cal,
        "error_validasi_akhir_px": session.meta_num("validasi_akhir_error_px"),
        "pergeseran_validasi_px": session.meta_num("validasi_akhir_pergeseran_px"),
        "kepala_bergeser_persen": session.meta_num("kepala_bergeser_persen_stimulus"),
    })

    # ---------------- Biomarker ----------------
    dur_by = {a: float(fix.loc[fix["aoi"] == a, "duration_ms"].sum()) if len(fix) else 0.0 for a in AOIS}
    cnt_by = {a: int((fix["aoi"] == a).sum()) if len(fix) else 0 for a in AOIS}
    in_total = dur_by["social"] + dur_by["geometric"]
    spi = dur_by["social"] / in_total if in_total > 0 else np.nan

    def tff(a):
        hit = fix[fix["aoi"] == a] if len(fix) else fix
        return float(hit["start_ms"].iloc[0]) if len(hit) else np.nan

    gl = _glances(list(fix["aoi"])) if len(fix) else {a: 0 for a in AOIS}
    vel = _velocity(s, p.max_gap_ms)

    row.update({
        "spi": round(spi, 4) if np.isfinite(spi) else np.nan,
        "pct_geometric_fixation": round(100 * (1 - spi), 2) if np.isfinite(spi) else np.nan,
        "tff_social_ms": tff("social"),
        "tff_geometric_ms": tff("geometric"),
        "fix_dur_social_ms": round(dur_by["social"], 1),
        "fix_dur_geometric_ms": round(dur_by["geometric"], 1),
        "fix_dur_total_ms": round(float(fix["duration_ms"].sum()) if len(fix) else 0.0, 1),
        "fix_count_social": cnt_by["social"],
        "fix_count_geometric": cnt_by["geometric"],
        "fix_count_total": int(len(fix)),
        "glance_count_social": gl["social"],
        "glance_count_geometric": gl["geometric"],
        "glance_count_total": gl["social"] + gl["geometric"],
        "gaze_velocity_mean_px_s": round(float(vel.mean()), 1) if len(vel) else np.nan,
        "gaze_velocity_median_px_s": round(float(np.median(vel)), 1) if len(vel) else np.nan,
        "gaze_velocity_mean_stagew_s": round(float(vel.mean()) / session.stage_w, 4) if len(vel) else np.nan,
    })

    row["extractor_version"] = __version__
    row["params"] = ";".join(f"{k}={v}" for k, v in asdict(p).items())
    return row, fix


def quality_checks(row: dict, p: Params | None = None) -> list[dict]:
    """Rincian QC dengan nilai dan batasnya, untuk ditampilkan seperti nilai rujukan lab."""
    p = p or Params()

    def chk(key, label, value, unit, op, limit, fmt="{:.0f}"):
        ok = value is not None and np.isfinite(value) and (value <= limit if op == "<=" else value >= limit)
        shown = fmt.format(value) if value is not None and np.isfinite(value) else "tidak tercatat"
        return {"key": key, "label": label, "value": None if shown == "tidak tercatat" else float(value),
                "display": shown + (unit if shown != "tidak tercatat" else ""),
                "rule": f"{op} {fmt.format(limit)}{unit}", "pass": bool(ok)}

    pct = "{:.0f}"
    return [
        chk("calibration", "Error validasi awal", row.get("error_validasi_awal_px"), " px", "<=", p.max_calibration_error_px),
        chk("valid_ratio", "Sampel gaze valid", 100 * row.get("rasio_sampel_valid", np.nan), "%", ">=", 100 * p.min_valid_ratio, pct),
        chk("viewed_ratio", "Stimulus dilihat (sampel di AOI)", 100 * row.get("rasio_stimulus_dilihat", np.nan), "%", ">=", 100 * p.min_viewed_ratio, pct),
        chk("sampling", "Sampling rate efektif", row.get("sampling_hz"), " Hz", ">=", p.min_sampling_hz, "{:.1f}"),
    ]
