# Atensio

Alat skrining dini Gangguan Spektrum Autisme (ASD) pada anak berbasis *eye-tracking* webcam.
Mengukur pola atensi visual anak terhadap stimulus sosial-vs-geometris menggunakan WebGazer.js.

Ini **kerangka frontend (Layer 1)** dari arsitektur tiga lapis pada proposal. Backend
(FastAPI) dan database (PostgreSQL) menyusul setelah alur eye-tracking terbukti jalan.

## Menjalankan

Browser hanya mengizinkan akses webcam dari `http://localhost` atau `https://`,
BUKAN dari `file://` (buka HTML langsung). Jadi app perlu disajikan lewat
*local server* kecil. Tidak perlu XAMPP, hosting, atau domain — localhost sudah
cukup dan dianggap "secure context" oleh browser sama seperti HTTPS.

**Cara cepat (VS Code - direkomendasikan):**
1. Install ekstensi **Live Server** (oleh Ritwick Dey) di VS Code.
2. Klik kanan `index.html` -> **Open with Live Server**.
3. Terbuka otomatis di `http://127.0.0.1:5500` -> itu local server-nya.

**Cara manual (terminal, kalau ada Python):**
```bash
cd atensio-project
python -m http.server 5500
# lalu buka http://localhost:5500
```

Buka di **Google Chrome**. Chrome akan minta izin kamera; izinkan.

> Cek address bar: harus `http://localhost...` atau `http://127.0.0.1...`.
> Kalau masih `file:///...`, berarti belum lewat local server dan kamera bisa ditolak.
>
> XAMPP TIDAK diperlukan (itu untuk PHP/MySQL). Kalau tetap mau pakai, taruh folder
> di `htdocs/` lalu buka `http://localhost/atensio-project/` — hasilnya sama saja.

## Struktur

```
atensio-project/
├── index.html              # kerangka halaman + 4 view screening
├── css/
│   └── style.css           # styling, palet dari logo, Poppins, mode gelap/terang
├── js/
│   ├── app.js              # navigasi, alur, kalibrasi, perekaman, CSV, history
│   └── webgazer-adapter.js # pembungkus API WebGazer
├── assets/
│   ├── logo.png            # logo AtenSio (hati + rumah)
│   └── webgazer.js         # library WebGazer resmi (bundle lokal)
└── README.md
```

## Tampilan

- Font **Poppins** (Google Fonts).
- Palet diambil dari logo: sage `#BAC7B6`, soft blue `#B8C9DD`.
- Sidebar: **Screening** dan **History**; Pengaturan + toggle mode gelap/terang di
  bagian bawah. Sidebar bisa diciutkan (tombol tiga garis) dan jadi drawer di layar kecil.
- Stepper di atas: Data Input -> Kalibrasi -> Screening -> Export Output.

## Status fitur

Sudah jalan (WebGazer.js asli, bukan simulasi):
- Sidebar collapsible (Dashboard, Screening, Riwayat, Pengaturan) + mode gelap/terang
- Alur 4 tahap: data pasien -> kalibrasi -> tes -> hasil
- **Sesi layar penuh**: dari "Mulai kalibrasi" sampai rekaman selesai, kalibrasi,
  validasi, fiksasi, dan stimulus memakai panggung 16:9 yang SAMA (tanpa scroll) dengan
  bilah kontrol pemeriksa di bawah. Ukuran viewport dikunci saat titik kalibrasi pertama
  muncul; keluar layar penuh / ukuran jendela berubah menghentikan kalibrasi, menjeda
  stimulus, dan memutus validasi akhir (jumlahnya dicatat `# interupsi_geometri`).
- **Atur posisi**: sebelum titik kalibrasi, pratinjau kamera besar di tengah layar +
  kotak umpan balik WebGazer (hijau = kedua mata di dalam kotak, merah = di luar).
  Hanya di fase ini anak melihat wajahnya sendiri.
- **Kalibrasi 15 titik** nyata dengan target maskot emoji besar yang muncul bergantian
  (satu per satu). Tiap posisi diklik 5x (atau Spasi) saat anak menatapnya, memanggil
  `webgazer.recordScreenPosition(x, y, 'click')` di pusat posisi target (dihitung dari
  persen panggung, jadi animasi maskot tidak menggeser data; 1 klik = 1 sampel; klik
  saat wajah tidak terdeteksi tidak dihitung). Klik dalam 0,8 dtk setelah maskot pindah
  diabaikan (mata anak belum sampai di target). Window regresi ridge WebGazer
  3.5.3 bawaannya hanya 50 sampel klik terakhir, jadi adapter memperbesarnya ke 75
  (modifikasi field internal `windowSize`, dipasang ulang setiap `clearData()`)
  supaya 15 x 5 = 75 sampel semuanya dipakai. Tiap subjek mulai dari model
  kosong (`clearData()`).
- **Validasi awal & akhir** (target maskot, hanya ditatap) di 5 titik BARU (bukan titik kalibrasi; 30/70% x 20/80% +
  tengah-atas), 2,5 dtk per titik, sampel langsung dari `setGazeListener`, 1 dtk
  pertama tiap titik dibuang (waktu reaksi + gerak mata + lag Kalman). Dilaporkan error
  (rata-rata jarak sampel ke target), akurasi (jarak pusat sebaran ke target), presisi
  (sebaran), dan pose kepala. Titik dengan < 10 sampel tidak sah. Lolos = semua titik
  sah dan error <= 180 px; maks 3 percobaan. Validasi akhir (setelah stimulus, bisa
  dilewati) memakai titik yang sama dan menghitung **pergeseran** = jarak pusat gaze akhir
  ke pusat gaze awal per titik.
- **Pemantau posisi kepala**: acuan = rata-rata posisi & jarak antar-mata di gambar
  kamera selama klik kalibrasi (WebGazer hanya melihat isi potongan mata, jadi kepala
  yang bergeser membuat prediksi meleset). Saat validasi & tes, pemeriksa mendapat
  peringatan teks di bilah kontrol bila pusat mata bergeser > 0,5 jarak antar-mata atau
  jarak ke kamera berubah > 15%, atau wajah tidak terdeteksi. Pose per sampel dicatat
  di CSV (`head_dx`, `head_dy`, `head_scale`).
- **Fiksasi sebelum stimulus**: titik di tengah panggung; pemeriksa menekan "Anak menatap
  titik" (atau Spasi) saat anak melihatnya, gaze 0,2–1,2 dtk setelahnya diukur. Bila
  sah dan stabil (presisi <= 150 px), offset-nya (target - pusat gaze) menggantikan
  koreksi validasi awal untuk `stage_x/stage_y`/AOI selama stimulus (drift correction).
  Tanpa konfirmasi 10 dtk, stimulus jalan dengan koreksi validasi awal. Koordinat
  `gaze_x/gaze_y` di CSV selalu mentah, jadi koreksi bisa diulang offline.
- **Perekaman gaze** nyata dari webcam via `webgazer.setGazeListener`, termasuk baris
  saat wajah tidak terdeteksi (`valid=0`) dan `wg_ms` (waktu WebGazer setelah frame
  kamera ditangkap)
- **Pause / Resume** stimulus via `webgazer.pause()` / `webgazer.resume()` (durasi jeda
  tidak dihitung ke linimasa)
- Kalibrasi **tidak** disimpan antar sesi (`webgazer.saveDataAcrossSessions(false)`):
  data kalibrasi anak lain tidak terbawa, dan crop gambar mata tidak tersimpan di browser
- **Hapus kalibrasi** via `webgazer.clearData()` di Pengaturan
- Di luar fase atur posisi semua tampilan WebGazer disembunyikan dari anak, dan kursor
  disembunyikan di panggung selama pengukuran. Titik gaze WebGazer tidak pernah tampil.
  Smoothing Kalman (`applyKalmanFilter`) aktif.
- **Mode developer** (Pengaturan, default mati; untuk menguji alat, bukan data anak). Hanya
  menampilkan, tidak mengubah model/kalibrasi/metrik:
  - bilah kontrol menampilkan data langsung: koordinat gaze mentah, koreksi, Hz, wajah
    terdeteksi, pose kepala, jumlah sampel di model;
  - setelah validasi awal & akhir: **peta validasi** (target, prediksi tiap sampel,
    rata-rata, garis bias, error per titik). Titik langsung sengaja tidak tampil SAAT
    validasi karena mata cenderung mengejarnya;
  - tombol **Uji gaze** setelah validasi: titik pandangan langsung + ekor 1 dtk + jarak ke
    ujung kursor dan ke 9 titik acuan. Klik/gerak mouse di sini tidak melatih model
    (listener mouse WebGazer sudah dilepas);
  - saat stimulus: titik gaze + garis AOI (statusnya dicatat `# overlay_uji_terlihat_saat_tes`).
  Saat menyala, formulir data subjek menampilkan peringatan dan bilah kontrol bergaris oranye.
- Header CSV (format_versi 2) memuat geometri sesi (layar penuh, viewport, layar, DPR,
  posisi panggung), kamera aktual, konfigurasi WebGazer, acuan & ambang posisi kepala,
  validasi awal/akhir per titik, fiksasi, dan koreksi yang dipakai.
- Simpan sesi ke Riwayat (localStorage) + export CSV data gaze
- Fallback: kalau `webgazer.js` gagal dimuat, aplikasi otomatis mode simulasi; CSV-nya
  ditandai `# sumber_gaze,SIMULASI ...` supaya tidak tercampur dengan data asli

Masih placeholder / menyusul:
- **Slot video stimulus** masih kosong. Untuk memasang video asli, lihat bagian di bawah.
- **Biomarker & skor risiko** (SPI, TFF, durasi/jumlah fiksasi, glance count, kecepatan
  gaze) belum dihitung. Perlu pipeline di backend (I-DT -> AOI -> biomarker -> model).

## Arsitektur integrasi WebGazer

Semua pemanggilan WebGazer dibungkus di `js/webgazer-adapter.js` (objek
`window.Atensio.gazer`), jadi `js/app.js` tidak memanggil `webgazer.*` langsung.
Ini memudahkan ganti/tes dan menjaga mode simulasi tetap jalan. Pemetaan API:

| Atensio.gazer         | WebGazer resmi                        |
|-----------------------|---------------------------------------|
| `init(opts)`          | `begin()` + set `params.*`            |
| `onGaze(cb)`          | `setGazeListener(cb)`                 |
| `offGaze()`           | `clearGazeListener()`                 |
| `recordClick(x,y)`    | `recordScreenPosition(x,y,'click')`  |
| `pause()` / `resume()`| `pause()` / `resume()`               |
| `end()`               | `end()`                              |
| `clearData()`         | `clearData()`                        |
| `showVideo/...`       | `showVideo/showFaceOverlay/...`      |

Default: tracker MediaPipe Facemesh + regresi ridge (bawaan WebGazer).

> **Catatan model:** file model MediaPipe Facemesh (WASM + data) ada di
> `mediapipe/face_mesh/` dan dimuat lokal, jadi eye-tracking jalan offline.

## Memasang video stimulus (nanti)

Di `index.html` bagian `#videoStage`, ganti `#videoPh` dengan:
```html
<video id="stimVideo" playsinline style="width:100%;height:100%;object-fit:contain;"></video>
```
Set `src`-nya ke file di `assets/`. `app.js` otomatis memakai `stimVideo.duration`
sebagai durasi stimulus dan `stimVideo.currentTime` sebagai `video_time` di CSV, serta
memutar/menjeda video seiring tombol tes (video baru diputar setelah fiksasi). Bila
nanti ada beberapa video, panggil fiksasi (`runFixation`) sebelum tiap video supaya
tiap video punya data koreksi pergeseran sendiri.

## Parameter protokol (halaman Pengaturan)

Webcam >=720p 25-30fps, jarak mata-layar 50-70 cm, kalibrasi 15 titik x 5 klik dengan
error <=180 px (maks 3 percobaan), AOI >=15% layar, fiksasi I-DT dispersion 70 px / durasi
minimum 100 ms, pencahayaan >=300 lux.

## Privasi

Semua data (identitas subjek anonim + rekaman gaze) tersimpan di `localStorage`
perangkat ini saja. Tidak ada data yang dikirim ke server mana pun pada versi ini.
