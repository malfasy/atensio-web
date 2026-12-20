"""Buat tests/fixtures/rekaman_contoh.csv: rekaman format_versi 2 seperti hasil public/js/app.js.

Placeholder __KODE__ dan __SESI__ diganti oleh tes (tests/conftest.py) dengan kode subjek dan UUID sesi.
Isi: 30 sampel fiksasi + 10 dtk stimulus @30 Hz (gaze bergantian di AOI sosial/geometris,
beberapa sampel hilang). Jalankan: python tools/make_fixture_csv.py
"""
from pathlib import Path

W, H = 1280, 720
HALF = W // 2
DT = 1000 / 30

head = [
    "# Atensio - rekaman gaze mentah", "# format_versi,2", "# kode_subjek,__KODE__", "# sesi_id,__SESI__",
    "# sesi_ke,1", "# usia_tahun,4", "# kelompok_usia,balita", "# jenis_kelamin,Perempuan", "# site,ITS",
    "# operator,Operator Tes", "# tanggal,2026-12-17T08:00:00.000Z", "# catatan,",
    "# sumber_gaze,webgazer-3.5.3", "# overlay_uji_terlihat_saat_tes,tidak", "# layar_penuh,ya",
    "# viewport_px,1366x768", "# layar_px,1366x768", "# device_pixel_ratio,1",
    "# panggung_viewport_xywh,43;0;1280;720", "# interupsi_geometri,0", "# kamera,1280x720@30fps",
    "# webgazer,3.5.3;ridge;window=75;kalman=ya", "# kalibrasi,15 titik x 5 klik",
    "# kalibrasi_ambang_px,180", "# kalibrasi_maks_percobaan,3", "# kalibrasi_percobaan,1",
    "# kalibrasi_riwayat_format,percobaan;error_px;titik_sah;titik_total;lolos", "# kalibrasi_riwayat,1;92;5;5;1",
    "# jarak_estimasi_cm,58.4", "# jarak_estimasi_stimulus_cm,60.1",
    "# jarak_asumsi,hfov_deg=60;ipd_cm=5.2;kamera_lebar_px=1280;iod_acuan_px=98.8",
    "# kepala_acuan_cx_cy_iod_px,640.0;360.0;98.8", "# kepala_ambang_geser_iod,0.5", "# kepala_ambang_skala,0.15",
    "# kepala_bergeser_persen_stimulus,4", "# validasi_buang_awal_ms,1000",
    "# validasi_titik_format,x;y;n;error_px;akurasi_px;presisi_px;kepala_dx;kepala_dy;kepala_skala",
    "# validasi_titik_sah,5/5", "# validasi_error_px,92", "# validasi_akurasi_px,61", "# validasi_presisi_px,48",
    "# validasi_akhir_status,selesai", "# validasi_akhir_titik_sah,5/5", "# validasi_akhir_error_px,118",
    "# validasi_akhir_pergeseran_px,35", "# fiksasi_status,ok", "# koreksi_sumber,fiksasi",
    "# aoi_koordinat,relatif_panggung_video_px", f"# panggung_lebar,{W}", f"# panggung_tinggi,{H}",
    "# aoi_sosial_sisi,left", f"# aoi_sosial_xywh,0;0;{HALF};{H}", f"# aoi_geometris_xywh,{HALF};0;{W - HALF};{H}",
    "", "t_ms,wg_ms,fase,video_time_s,valid,gaze_x,gaze_y,stage_x,stage_y,aoi,head_dx,head_dy,head_scale",
]
rows = []
t = 0.0
for i in range(30):   # fiksasi sebelum stimulus
    rows.append(f"{t:.0f},{t + 5:.0f},fiksasi,,1,683,360,640,360,geometric,0.010,0.020,1.000")
    t += DT
for i in range(300):  # stimulus 10 dtk
    vt = i * DT / 1000
    block = (i // 45) % 2            # 1,5 dtk sosial, 1,5 dtk geometris, dst.
    if i % 37 in (10, 11, 12):       # sampel hilang
        rows.append(f"{t:.0f},{t + 5:.0f},stimulus,{vt:.3f},0,,,,,,,,")
    else:
        x = 300 + (i % 5) if block == 0 else 950 + (i % 5)
        y = 360 + (i % 3)
        aoi = "social" if block == 0 else "geometric"
        rows.append(f"{t:.0f},{t + 5:.0f},stimulus,{vt:.3f},1,{x + 43},{y},{x},{y},{aoi},0.020,-0.010,0.980")
    t += DT
out = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "rekaman_contoh.csv"
out.write_text("\n".join(head + rows) + "\n")
print(out, len(rows), "baris")
