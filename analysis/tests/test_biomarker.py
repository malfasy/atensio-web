"""Tes dengan data sintetis yang jawabannya diketahui. Jalankan: pytest analysis/tests"""
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from atensio_biomarker import Params, detect_fixations, extract, read_session  # noqa: E402
from atensio_biomarker.biomarkers import _glances  # noqa: E402

W, H, HALF = 1200, 600, 600
DT = 1000 / 30


def write_csv(tmp_path, points, cal_err=80, name="s.csv"):
    """points: list of (x, y) atau None (sampel tidak valid), satu per 1/30 dtk."""
    head = [
        "# format_versi,2", "# kode_subjek,ATS-0001", "# usia_tahun,4", "# jenis_kelamin,P",
        "# kelompok,", "# sumber_gaze,webgazer-3.5.3", "# overlay_uji_terlihat_saat_tes,tidak",
        f"# validasi_error_px,{cal_err}", f"# panggung_lebar,{W}", f"# panggung_tinggi,{H}",
        f"# aoi_sosial_xywh,0;0;{HALF};{H}", f"# aoi_geometris_xywh,{HALF};0;{W - HALF};{H}", "",
        "t_ms,wg_ms,fase,video_time_s,valid,gaze_x,gaze_y,stage_x,stage_y,aoi,head_dx,head_dy,head_scale",
        "0,0,fiksasi,,1,600,300,600,300,geometric,,,",
    ]
    for i, p in enumerate(points):
        t = 1000 + i * DT
        vt = f"{i * DT / 1000:.3f}"
        if p is None:
            head.append(f"{t:.0f},,stimulus,{vt},0,,,,,,,,")
        else:
            head.append(f"{t:.0f},,stimulus,{vt},1,{p[0]},{p[1]},{p[0]},{p[1]},,,,")
    f = tmp_path / name
    f.write_text("\n".join(head))
    return f


def hold(x, y, n):
    return [(x, y)] * n


def test_two_clean_fixations(tmp_path):
    pts = hold(200, 300, 15) + [(400, 300), (700, 300)] + hold(900, 300, 21)
    row, fix = extract(read_session(write_csv(tmp_path, pts)))
    assert list(fix["aoi"]) == ["social", "geometric"]
    d_soc, d_geo = fix["duration_ms"].tolist()
    assert d_soc == pytest.approx(14 * DT, abs=1)
    assert d_geo == pytest.approx(20 * DT, abs=1)
    assert row["spi"] == pytest.approx(d_soc / (d_soc + d_geo), abs=1e-3)
    assert row["tff_social_ms"] == pytest.approx(0, abs=1)
    assert row["tff_geometric_ms"] == pytest.approx(17 * DT, abs=1)
    assert row["glance_count_social"] == 1 and row["glance_count_geometric"] == 1
    assert row["qc_lolos"]


def test_missing_data_splits_fixation(tmp_path):
    pts = hold(200, 300, 10) + [None] * 5 + hold(200, 300, 10)
    _, fix = extract(read_session(write_csv(tmp_path, pts)))
    assert len(fix) == 2
    assert fix["end_ms"].iloc[0] < fix["start_ms"].iloc[1]


def test_short_or_dispersed_is_not_fixation(tmp_path):
    # 3 sampel (< 100 ms) dan sampel yang menyebar > 70 px bukan fiksasi
    pts = hold(200, 300, 3) + [(100 + 50 * i, 300) for i in range(12)]
    _, fix = extract(read_session(write_csv(tmp_path, pts)))
    assert len(fix) == 0


def test_dispersion_threshold_inclusive(tmp_path):
    # jitter tepat 35 px di x + 35 px di y = dispersi 70 -> masih satu fiksasi
    pts = [(200 + 35 * (i % 2), 300 + 35 * ((i // 2) % 2)) for i in range(12)]
    _, fix = extract(read_session(write_csv(tmp_path, pts)))
    assert len(fix) == 1


def test_glances():
    assert _glances(["social", "social", "geometric", "social"]) == {"social": 2, "geometric": 1}
    assert _glances(["social", "outside", "social"]) == {"social": 2, "geometric": 0}


def test_velocity(tmp_path):
    # bergerak 10 px per sampel -> 300 px/s
    pts = [(100 + 10 * i, 300) for i in range(30)]
    row, _ = extract(read_session(write_csv(tmp_path, pts)))
    assert row["gaze_velocity_mean_px_s"] == pytest.approx(300, rel=0.02)


def test_qc_fails_on_calibration_and_missing(tmp_path):
    pts = hold(200, 300, 10) + [None] * 30
    row, _ = extract(read_session(write_csv(tmp_path, pts, cal_err=150)))
    assert not row["qc_lolos"]
    assert "error validasi" in row["qc_alasan"] and "sampel valid" in row["qc_alasan"]


def test_never_fixated_aoi_gives_nan_tff(tmp_path):
    row, _ = extract(read_session(write_csv(tmp_path, hold(900, 300, 30))))
    assert math.isnan(row["tff_social_ms"])
    assert row["spi"] == 0


def test_identity_columns_from_header(tmp_path):
    f = write_csv(tmp_path, hold(200, 300, 10))
    text = f.read_text().replace("# usia_tahun,4", "# usia_tahun,4\n# sesi_id,abc-123\n# sesi_ke,2\n# kelompok_usia,balita")
    f.write_text(text)
    row, _ = extract(read_session(f))
    assert (row["sesi_id"], row["sesi_ke"], row["kelompok_usia"]) == ("abc-123", "2", "balita")
