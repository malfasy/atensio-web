# Atensio

Alat skrining dini Gangguan Spektrum Autisme (ASD) pada anak berbasis eye tracking webcam
(WebGazer.js). Mengukur pola atensi visual anak terhadap stimulus sosial vs geometris.

Arsitektur sesuai proposal TA: **antarmuka web JavaScript + WebGazer.js → backend Python
FastAPI → PostgreSQL**. Satu aplikasi Python menangani halaman web, API, dan ekstraksi
biomarker; modul biomarkernya (`analysis/atensio_biomarker`) sama dengan yang dipakai untuk
analisis dan training model, jadi nilainya identik.

| Folder | Isi |
|---|---|
| `atensio_web/` | Aplikasi FastAPI: rute, model database, template Jinja2, `static/` (JS eye tracking, CSS, WebGazer, MediaPipe) |
| `analysis/` | Modul Python `atensio_biomarker`: I-DT (Δ 70 px, 100 ms), 6 biomarker, QC, CLI |
| `migrations/` | Migrasi database (Alembic) |
| `tests/` | Tes pytest (alur penuh, kalibrasi, label, pengaturan, migrasi) |
| `tools/` | Pembuat CSV contoh, uji alur di Chrome headless |

## Menjalankan di laptop (Windows)

Kebutuhan: Python 3.10 atau lebih baru. Tidak perlu PHP, Composer, atau PostgreSQL di laptop:
database lokal memakai SQLite (satu file `atensio.db`).

Buka terminal (PowerShell / terminal VS Code) di folder proyek:

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
copy .env.example .env
.venv\Scripts\python -m atensio_web init-db
.venv\Scripts\python -m atensio_web demo
.venv\Scripts\python -m uvicorn atensio_web.main:app --reload --port 8000
```

Buka **http://localhost:8000** di Chrome. Login demo: `operator@atensio.test` atau
`peneliti@atensio.test`, sandi `atensio-demo`. Kamera hanya diizinkan browser dari
`localhost` atau `https`.

Venv tidak perlu "diaktifkan"; semua perintah memanggil `.venv\Scripts\python` langsung, jadi
tidak terhalang pengaturan keamanan PowerShell. Di Mac/Linux ganti `.venv\Scripts\python`
dengan `.venv/bin/python` dan `copy` dengan `cp`.

Tes: `.venv\Scripts\python -m pytest`

## Database cloud (PostgreSQL)

Aplikasi pengambilan data dan aplikasi final memakai **database yang sama**.

1. Buat proyek PostgreSQL (mis. Supabase atau Neon), salin *connection string*-nya.
2. Isi `.env`:
   ```
   DATABASE_URL=postgresql://USER:PASSWORD@HOST:5432/postgres?sslmode=require
   ```
3. `.venv\Scripts\python -m pip install -r requirements-cloud.txt` (driver psycopg)
4. `.venv\Scripts\python -m atensio_web init-db` (membuat tabel lewat Alembic)
5. Buat akun sungguhan:
   `.venv\Scripts\python -m atensio_web user email@rs.id --role peneliti --site LAWANG`

CSV mentah tiap sesi disimpan **di database** (`session_recordings`, dengan SHA-256), bukan di
disk server, supaya ikut terbawa ke aplikasi final. Salinan per sampel ada di `gaze_samples`.
Satu sesi kira-kira 1–1,5 MB. Catatan paket gratis Supabase: database 500 MB per proyek dan
proyek di-pause bila tidak ada aktivitas seminggu; ekspor/backup data secara berkala.

## Deploy ke server

Satu layanan web Python (Render, Railway, Fly.io, VPS, dll.) + database cloud di atas.

- Perintah build: `pip install -r requirements-cloud.txt`
- Perintah rilis (sekali per deploy): `python -m atensio_web init-db`
- Perintah start: `uvicorn atensio_web.main:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips="*"`
- Environment: `APP_ENV=production`, `DATABASE_URL=...`, `SECRET_KEY=<acak panjang>`,
  `SESSION_HTTPS_ONLY=true`. Wajib HTTPS (kamera tidak jalan di http selain localhost).
- Cek kesehatan: `GET /health`

## Alur screening

1. **Data subjek.** Anak baru: kode otomatis `ATS-0001`, ... (tanpa ASD/TD). Anak yang pernah
   ikut: "Sudah pernah ikut" + kodenya → sesi baru (sesi ke-2, dst.). Usia 3–10 tahun,
   kelompok usia otomatis (balita 3–5, usia SD 6–10).
2. **Kalibrasi.** Atur posisi (dengan perkiraan jarak mata–kamera), 15 titik × 5 klik,
   validasi 5 titik baru. Notifikasi: lolos (angka + batas) → lanjut; gagal percobaan 1–2 →
   ulang; gagal ke-3 → sesi dihentikan dan tercatat. Server yang memutuskan dan menyimpan
   **semua** percobaan.
3. **Screening.** Fiksasi → intro 10 detik di tengah layar (direkam sebagai fase `intro`,
   tidak dihitung biomarker) → video split-screen sosial vs geometris 50 detik → validasi
   akhir. Sisi sosial (kiri/kanan) ditentukan server: sisi yang lebih jarang dipakai di antara
   sesi terekam yang tidak dieksklusi, seri → acak, supaya proporsinya mendekati 1:1.
4. **Simpan.** CSV diunggah otomatis → disimpan mentah + per sampel → QC dan biomarker
   langsung dihitung. Bila gagal, data tetap di halaman; ada tombol coba lagi dan unduh CSV
   cadangan.
5. **Replay** terbuka dulu, lalu **Hasil**.

| | Operator | Peneliti |
|---|---|---|
| Screening, riwayat, replay | ✓ | ✓ |
| Hasil: QC dengan nilai dan batas | ✓ | ✓ |
| Biomarker + fiksasi di replay ("belum ada rentang rujukan") | | ✓ |
| Subjek & label psikiater (mayoritas, peringatan incorporation bias) | | ✓ |
| Pengaturan protokol, hitung ulang, eksklusi, mode developer | | ✓ |

## Perintah

```
python -m atensio_web init-db                        buat/perbarui tabel
python -m atensio_web user EMAIL --role peneliti --site KODE
python -m atensio_web extract --failed               hitung ulang yang belum/gagal
python -m atensio_web extract --all                  hitung ulang semua (mis. versi ekstraktor naik)
```

Hitung ulang tidak menghapus hasil lama; yang terbaru ditandai `is_current`.

Mengubah struktur tabel: ubah `atensio_web/models.py`, lalu
`alembic revision --autogenerate -m "keterangan"` dan `python -m atensio_web init-db`.

## Video stimulus

Taruh file di folder `stimulus/` (atau folder lain lewat `STIMULUS_DIR`), lihat
`stimulus/README.md`: `intro.mp4`, `utama.mp4` (sosial di kiri, 1920×1080), dan opsional
`utama_sosial_kanan.mp4`. Tanpa versi kanan, `utama.mp4` dicerminkan untuk sesi sosial-kanan,
jadi klip sosial sebaiknya tanpa teks/logo. Tanpa file sama sekali, slot tampil sebagai
placeholder (10 + 50 detik). File video tidak ikut di-commit; di server, unggah ke
`STIMULUS_DIR`. Kode pembuat intro dan sisi geometris ada di `tools/stimulus/`.

## Format CSV (format_versi 2)

Header `# kunci,nilai`, lalu kolom
`t_ms,wg_ms,fase,video_time_s,valid,gaze_x,gaze_y,stage_x,stage_y,aoi,head_dx,head_dy,head_scale`.
Header memuat antara lain `kode_subjek`, `sesi_id`, `sesi_ke`, `kelompok_usia`,
`kalibrasi_ambang_px`, `kalibrasi_riwayat` (satu baris per percobaan), `jarak_estimasi_cm`,
`jarak_asumsi`, geometri panggung dan AOI, `aoi_sosial_sisi` (kiri/kanan), dan
`stimulus_file`, `stimulus_dicerminkan`, `stimulus_intro_detik`. Kolom `fase`: `fiksasi`,
`intro`, `stimulus`; hanya `stimulus` yang dihitung biomarker, dengan waktu = `video_time_s`.

## Hal yang masih terbuka

- **Ambang kalibrasi belum final.** Default 180 px; proposal menyebut ≤ 100 px. Ubah di
  Pengaturan. Halaman Pengaturan menampilkan sebaran error semua percobaan (median, P75, P90,
  % lolos di 100/160/180 px) sebagai bahan justifikasi.
- **Perkiraan jarak kasar** (asumsi sudut pandang webcam 60° dan jarak antar-pupil anak
  5,2 cm; bisa meleset ±20% atau lebih). Nilai mentah dan asumsinya dicatat di CSV.
- Klip sisi sosial belum ada; `utama.mp4` saat ini masih contoh (sosial = kotak placeholder).
  Rekaman video webcam tidak dibuat.
- Proposal menulis usia 6–12 tahun; aplikasi masih 3–10 (balita 3–5, usia SD 6–10).
- Skor risiko (model RF/XGBoost + SHAP) ditambahkan setelah model dilatih dan divalidasi.
  Bila dipakai rumah sakit untuk keluar skor risiko, perlu izin edar alat kesehatan berbasis
  perangkat lunak (KMK HK.01.07/MENKES/951/2026) dan kepatuhan UU 27/2022 (PDP).

## Privasi

Tidak ada nama anak. Kode subjek tidak memuat kelompok diagnosis. Akses per peran, cookie
login bertanda tangan, CSRF di semua aksi, HTTPS wajib di server. Mode developer tercatat di
CSV dan membuat QC tidak lolos.

WebGazer.js: Brown HCI, GPLv3 / LGPLv3 (`atensio_web/static/assets/webgazer.js`).
