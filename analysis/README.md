# Ekstraksi biomarker Atensio

Modul Python yang membaca CSV hasil export Atensio (format_versi 2) dan menghasilkan
satu baris per sesi: metrik kualitas data (QC) dan 6 biomarker gaze. Modul yang sama
dipakai untuk analisis/training sekarang dan untuk layanan scoring website nanti,
supaya nilai biomarker saat training dan saat dipakai identik.

## Pakai

```bash
cd analysis
pip install -r requirements.txt
python -m atensio_biomarker ../data/*.csv -o biomarker.csv --fiksasi fiksasi/
pytest tests          # tes dengan data sintetis
```

Dari notebook:

```python
from atensio_biomarker import read_session, extract, Params
row, fiksasi = extract(read_session("ATS-0001.csv"), Params(dispersion_px=70))
```

Semua parameter bisa diubah lewat CLI, misalnya `--dispersion-px 90 --min-fix-ms 100`.

## Alur

1. Ambil sampel fase stimulus; waktu = `video_time_s` (sinkron dengan stimulus).
2. Sampel tidak valid dan jeda > 150 ms memutus rangkaian data.
3. I-DT: dispersi (max x - min x) + (max y - min y) <= 70 px, durasi >= 100 ms.
4. Setiap fiksasi dilabeli AOI dari titik pusatnya (geometri AOI dari header CSV).
5. Hitung biomarker dan QC.

## Definisi (cocokkan dengan BAB 3 proposal)

| Kolom | Definisi |
|---|---|
| `spi` | durasi fiksasi sosial / (sosial + geometris) |
| `pct_geometric_fixation` | (1 - SPI) x 100, untuk ambang Pierce > 69% |
| `tff_social_ms`, `tff_geometric_ms` | onset stimulus sampai fiksasi pertama di AOI tsb |
| `fix_dur_*_ms` | total durasi fiksasi per AOI dan total |
| `fix_count_*` | jumlah fiksasi per AOI dan total |
| `glance_count_*` | jumlah kunjungan ke AOI (fiksasi berturut-turut di AOI sama = 1) |
| `gaze_velocity_*` | kecepatan titik-ke-titik antar sampel valid berurutan, px/s dan lebar panggung/s |

Kecepatan tidak dikonversi ke derajat sudut pandang karena jarak mata-layar tidak diukur.

## QC

Sesi ditandai tidak lolos bila: sumber gaze simulasi, overlay uji terlihat anak,
error validasi awal > ambang kalibrasi (dikirim aplikasi web dari Pengaturan; default Params 100 px), sampel valid < 50%, stimulus dilihat (sampel di dalam AOI)
< 25%, atau sampling < 15 Hz. Ambang ini sementara dan bisa diubah lewat `Params`.

## Versi

`__version__` di `atensio_biomarker/__init__.py` ikut tercatat di kolom
`extractor_version`. Naikkan setiap kali definisi atau parameter default berubah.
