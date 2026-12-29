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
| `tests/` | Tes pytest (alur penuh, kalibrasi, label, pengaturan, migrasi, akses per lokasi, ekspor, hapus subjek) |
| `tools/` | Pembuat CSV contoh, uji alur di Chrome headless |

## Menjalankan di laptop (Windows)

Kebutuhan: Python 3.10 atau lebih baru (yang sudah dites: 3.12, lihat `.python-version`).
Tidak perlu PHP, Composer, atau PostgreSQL di laptop: database lokal memakai SQLite (satu
file `atensio.db`).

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

1. Buat proyek PostgreSQL (mis. Supabase atau Neon). Pilih region **Singapore**
   (`ap-southeast-1`), terdekat dari Indonesia. Simpan kata sandi database.
2. Salin *connection string*. Di Supabase: **Connect → Session pooler** (port 5432; bisa
   dipakai dari jaringan IPv4 biasa, beda dengan "Direct connection" yang hanya IPv6). Isi `.env`:
   ```
   DATABASE_URL=postgresql://postgres.xxxx:PASSWORD@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres?sslmode=require
   ```
3. `.venv\Scripts\python -m pip install -r requirements-cloud.txt` (driver psycopg)
4. `.venv\Scripts\python -m atensio_web init-db`: membuat tabel lewat Alembic **dan
   mengaktifkan Row Level Security** di semua tabel. Supabase otomatis membuka tabel di
   skema `public` lewat REST API (kunci `anon` yang publik); dengan RLS tanpa policy, jalur itu
   tertutup (0 baris, INSERT ditolak), sedangkan aplikasi ini tetap jalan karena terhubung
   sebagai pemilik tabel. Jalankan `init-db` lagi setiap kali ada migrasi baru.
5. Buat akun sungguhan (akun `demo` sengaja ditolak untuk database selain SQLite lokal):
   `.venv\Scripts\python -m atensio_web user email@rs.id --role peneliti --site LAWANG`

CSV mentah tiap sesi disimpan **di database** (`session_recordings`, dengan SHA-256), bukan di
disk server, supaya ikut terbawa ke aplikasi final. Ukuran terukur di PostgreSQL untuk stimulus
90 detik: **±110 KB per sesi (30 Hz) sampai ±180 KB (60 Hz)**, jadi 500 MB cukup untuk ribuan sesi.

Salinan per sampel di tabel `gaze_samples` **mati secara default** (`STORE_GAZE_SAMPLES=false`)
karena membuat tiap sesi ±660 KB–1,3 MB (±6× lebih besar) tanpa menambah informasi: semua
analisis membaca CSV mentah. Bila perlu query SQL per sampel, isi belakangan dari CSV tersimpan:
`python -m atensio_web samples --all`.

Paket gratis Supabase: database 500 MB per proyek, dan proyek di-pause bila seminggu tidak ada
aktivitas (data tetap ada, bisa di-*restore* dari dasbor). Unduh **ekspor dataset** secara
berkala sebagai cadangan (lihat Perintah).

## Deploy ke server

Satu layanan web Python (Render, Railway, Fly.io, VPS, dll.) + database cloud di atas.

- Versi Python: `.python-version` (3.12); Render membacanya otomatis.
- Perintah build: `pip install -r requirements-lock.txt` (versi persis yang sudah dites;
  `requirements-cloud.txt` hanya batas bawah versi)
- Perintah rilis (sekali per deploy): `python -m atensio_web init-db`
- Perintah start: `uvicorn atensio_web.main:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips="*"`
- Environment: `APP_ENV=production`, `DATABASE_URL=...`, `SECRET_KEY=<acak panjang>`.
  Dengan `APP_ENV=production` cookie login otomatis hanya lewat HTTPS dan header HSTS
  dikirim (`SESSION_HTTPS_ONLY` tidak perlu diisi). Wajib HTTPS (kamera tidak jalan di http
  selain localhost).
- Cek kesehatan: `GET /health`

## Alur screening

1. **Data subjek.** Anak baru: kode otomatis `ATS-0001`, ... (tanpa ASD/TD). Anak yang pernah
   ikut: "Sudah pernah ikut" + kodenya → sesi baru (sesi ke-2, dst.). Usia 3–10 tahun,
   kelompok usia otomatis (balita 3–5, usia SD 6–10).
2. **Kalibrasi.** Atur posisi (dengan perkiraan jarak mata–kamera), 15 titik × 5 klik,
   validasi 5 titik baru. Notifikasi: lolos (angka + batas) → lanjut; gagal percobaan 1–2 →
   ulang; gagal ke-3 → sesi dihentikan dan tercatat. Server yang memutuskan dan menyimpan
   **semua** percobaan. Bila koneksi putus saat menyimpan, muncul **Coba simpan lagi**; kiriman
   ulang membawa id percobaan yang sama sehingga tidak dihitung dua kali. Stimulus hanya bisa
   dimulai bila percobaan **terakhir** lolos (model WebGazer yang dipakai = hasil kalibrasi
   terakhir).
3. **Screening.** Fiksasi → intro 10 detik di tengah layar (direkam sebagai fase `intro`,
   tidak dihitung biomarker) → video split-screen sosial vs geometris → validasi
   akhir. Sisi sosial (kiri/kanan) ditentukan server: sisi yang lebih jarang dipakai di antara
   sesi terekam yang tidak dieksklusi, seri → acak, supaya proporsinya mendekati 1:1.
4. **Simpan.** CSV diunggah otomatis → disimpan mentah → QC dan biomarker langsung dihitung.
   Server menolak CSV yang error kalibrasinya tidak sama dengan percobaan yang ia catat. Bila
   gagal, data tetap di halaman; ada tombol coba lagi dan unduh CSV cadangan. Unggah ulang isi
   yang sama dijawab sukses (tidak dobel); isi berbeda ditolak (rekaman tidak ditimpa).
   Bila login kedaluwarsa di tengah sesi: login di tab baru, kembali ke tab ini, tekan Coba
   lagi (token diperbarui lewat `GET /csrf`, data di halaman tidak hilang).
5. **Replay** terbuka dulu, lalu **Hasil**.

Setelah sesi dibuat, identitas subjek (baru/lama, kode, jenis kelamin) terkunci; yang bisa
diubah hanya usia dan catatan. Untuk anak lain: **Batal** (sesi tercatat dibatalkan), lalu
isi data anak berikutnya.

| | Operator | Peneliti |
|---|---|---|
| Screening | ✓ | ✓ |
| Riwayat, replay, hasil (QC dengan nilai dan batas), unduh CSV | lokasinya sendiri* | semua lokasi |
| Mengubah/membatalkan sesi | sesi yang ia jalankan | sesi yang ia jalankan |
| Biomarker + fiksasi di replay ("belum ada rentang rujukan") | | ✓ |
| Subjek & label psikiater (mayoritas, peringatan incorporation bias) | | ✓ |
| Pengaturan protokol, hitung ulang, eksklusi, mode developer | | ✓ |
| Ekspor dataset (ZIP), hapus semua data subjek | | ✓ |

\* Operator tanpa lokasi (`--site` kosong) hanya melihat sesi yang ia jalankan sendiri.
Pencarian "anak lama" juga dibatasi dengan aturan yang sama.

## Perintah

```
python -m atensio_web init-db                        buat/perbarui tabel
python -m atensio_web user EMAIL --role peneliti --site KODE
python -m atensio_web extract --failed               hitung ulang yang belum/gagal
python -m atensio_web extract --all                  hitung ulang semua (mis. versi ekstraktor naik)
python -m atensio_web export [--out FILE.zip]        ekspor dataset + CSV mentah (cadangan/analisis)
python -m atensio_web export --tanpa-rekaman         ekspor tabel saja
python -m atensio_web samples --all                  isi tabel gaze_samples dari CSV tersimpan
```

Hitung ulang tidak menghapus hasil lama; yang terbaru ditandai `is_current`.

**Ekspor dataset** juga ada di halaman Riwayat sesi (peneliti). ZIP berisi
`dataset_sesi.csv` (satu baris per sesi: kalibrasi, QC, biomarker terbaru, label mayoritas,
eksklusi), `kalibrasi_percobaan.csv` (semua percobaan, bahan justifikasi ambang),
`label_penilai.csv` (reliabilitas antar-penilai), `penghapusan_subjek.csv`, folder `rekaman/`
(CSV mentah, byte sama dengan sha256 di database), dan `BACA_SAYA.txt` (keterangan kolom).
File CSV ber-BOM UTF-8 supaya rapi dibuka di Excel; `pandas.read_csv` membacanya langsung.

Mengubah struktur tabel: ubah `atensio_web/models.py`, lalu
`alembic revision --autogenerate -m "keterangan"` dan `python -m atensio_web init-db`.

## Video stimulus

Taruh file di folder `stimulus/` (atau folder lain lewat `STIMULUS_DIR`), lihat
`stimulus/README.md`: `intro.mp4`, `utama.mp4` (sosial di kiri, 1920×1080), dan opsional
`utama_sosial_kanan.mp4`. Tanpa versi kanan, `utama.mp4` dicerminkan untuk sesi sosial-kanan,
jadi klip sosial sebaiknya tanpa teks/logo. Tanpa file sama sekali, slot tampil sebagai
placeholder (10 + 110 detik). File video tidak ikut di-commit; di server, unggah ke
`STIMULUS_DIR`. Kode pembuat intro dan sisi geometris ada di `tools/stimulus/`.

## Rekaman video webcam

Bila operator mencentang **"Orang tua/wali setuju anak direkam video"** di tahap 1, webcam
anak direkam dari fiksasi sampai akhir stimulus (jeda tes ikut menjeda rekaman), lalu
diunggah setelah CSV. Tanpa centang, tidak ada yang direkam. File disimpan di `VIDEO_DIR`
(default `rekaman_video/`, tidak di-commit, tidak pernah disajikan sebagai file statis) dan
metadatanya di tabel `session_videos`. Hanya peneliti yang bisa memutarnya, di halaman replay
(sinkron dengan titik gaze) atau penuh lewat `/sesi/<uuid>/video`. Menghapus subjek ikut
menghapus filenya. Ukuran ±1 MB per 10 detik (WebM ±700 kbps); batas `MAX_VIDEO_MB`.
Di server cloud, `VIDEO_DIR` harus berada di disk yang persisten (bukan disk sementara).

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

Tidak ada nama anak. Kode subjek tidak memuat kelompok diagnosis. Akses per peran dan per
lokasi, cookie login bertanda tangan, CSRF di semua aksi, HTTPS wajib di server (cookie
`Secure` + HSTS otomatis di production). Mode developer tercatat di CSV dan membuat QC tidak
lolos.

Data di cloud: database PostgreSQL di penyedia yang dipilih (disarankan region Singapore).
Row Level Security aktif di semua tabel, jadi REST API otomatis Supabase tidak bisa membaca
atau menulis data walaupun kunci `anon` bocor. Simpan `DATABASE_URL` dan `SECRET_KEY` hanya
di environment server, jangan di Git.

**Penarikan persetujuan / data uji coba:** peneliti membuka halaman subjek → *Hapus semua data
subjek*, memilih alasan, lalu mengetik ulang kode subjek. Semua sesi, CSV mentah, sampel,
hasil, dan label subjek itu terhapus permanen (cascade di database). Yang tersisa hanya
catatan pseudonim (kode, jumlah sesi/rekaman/label, alasan, siapa, kapan) untuk diagram alur
partisipan. Kode subjek yang dihapus tidak dipakai lagi untuk anak lain. Ekspor yang sudah
diunduh sebelumnya tidak ikut terhapus, jadi hapus juga dari salinan itu.

WebGazer.js: Brown HCI, GPLv3 / LGPLv3 (`atensio_web/static/assets/webgazer.js`).
