# Video stimulus Atensio

Taruh file video di folder ini (atau folder lain lewat `STIMULUS_DIR` di `.env`).
File video tidak ikut di-commit ke git.

| File | Isi | Wajib |
|---|---|---|
| `intro.mp4` | Intro penarik perhatian di tengah layar, ±10 detik. Tidak ikut dihitung biomarker. | Tidak (tanpa file: layar tunggu 10 detik) |
| `utama.mp4` | Split-screen 1920×1080, **sosial di kiri**, geometris di kanan, ±110 detik (total 2 menit dengan intro), tanpa suara. | Ya untuk data asli |
| `utama_sosial_kanan.mp4` | Versi sosial di kanan. | Tidak (tanpa file: `utama.mp4` dicerminkan) |

Sisi sosial tiap sesi ditentukan server supaya jumlah anak yang melihat sosial di kiri
dan di kanan seimbang. Durasi stimulus mengikuti durasi file `utama.mp4`.
Setelah mengganti file, muat ulang halaman screening.
