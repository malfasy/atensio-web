"""Sisi geometris Atensio versi kaleidoskop (masukan dr. Zain, 29 Des 2026).

Kaleidoskop simetri 8 lipat (16 segmen bercermin) yang berputar dan "bernapas" dengan
pola yang BERULANG persis setiap PERIODE detik: anak autis cenderung tertarik pada pola
yang teratur dan berulang (Pierce dkk., 2011 memakai pola geometris dinamis serupa
screensaver). Pola berputar 135 derajat per periode (kelipatan 45), sehingga karena simetrinya
gambar kembali identik di akhir tiap periode dan loop tidak terlihat sambungannya.

Keluaran: 960x1080 (separuh layar 1920x1080), 30 fps, tanpa suara, DURASI detik.
Hanya satu periode yang dirender, lalu diulang oleh ffmpeg.

Jalankan:  python buat_kaleidoskop.py [keluaran.mp4]   (butuh: pip install cairocffi, ffmpeg)
"""
import math
import subprocess
import sys
import tempfile
from pathlib import Path

import cairocffi as cairo

W, H, FPS = 960, 1080, 30
PERIODE = 10.0            # detik; pola berulang persis tiap periode
DURASI = 110.0            # 2 menit total dengan intro 10 dtk
CX, CY, R = W / 2, H / 2, 420
N = 8                     # simetri 8 lipat -> 16 segmen
SEG = math.pi / N         # sudut satu segmen
# Latar abu-abu hangat: kecerahan rata-rata sisi geometris diarahkan mendekati sisi sosial.
BG = (0.84, 0.82, 0.77)
PALET = [(0.93, 0.30, 0.33), (0.99, 0.70, 0.20), (0.22, 0.66, 0.88), (0.36, 0.78, 0.45),
         (0.62, 0.40, 0.88), (0.98, 0.52, 0.70), (0.99, 0.93, 0.55), (0.30, 0.85, 0.80)]

# Bentuk dalam koordinat polar segmen: (jenis, r0, amplitudo r, sudut0 (0..1 segmen),
# amplitudo sudut, ukuran, warna, fase). Semua gerak sinus dengan frekuensi kelipatan
# 1/PERIODE, jadi semuanya kembali ke posisi awal di akhir periode.
BENTUK = [
    ("bulat", 80, 40, 0.5, 0.30, 34, 0, 0.00),
    ("bulat", 190, 60, 0.3, 0.25, 26, 2, 0.25),
    ("segitiga", 270, 50, 0.6, 0.30, 40, 1, 0.10),
    ("belah", 340, 35, 0.4, 0.35, 30, 3, 0.55),
    ("bulat", 390, 20, 0.7, 0.20, 18, 6, 0.80),
    ("segitiga", 140, 55, 0.2, 0.40, 28, 4, 0.40),
    ("belah", 230, 70, 0.8, 0.20, 22, 5, 0.65),
    ("bulat", 300, 45, 0.15, 0.30, 16, 7, 0.30),
]


def bentuk(ctx, jenis, x, y, s, rot):
    ctx.save()
    ctx.translate(x, y)
    ctx.rotate(rot)
    if jenis == "bulat":
        ctx.arc(0, 0, s, 0, 2 * math.pi)
    elif jenis == "segitiga":
        for k in range(3):
            a = -math.pi / 2 + k * 2 * math.pi / 3
            (ctx.move_to if k == 0 else ctx.line_to)(s * math.cos(a), s * math.sin(a))
        ctx.close_path()
    else:  # belah ketupat
        ctx.move_to(0, -s * 1.3); ctx.line_to(s * 0.75, 0); ctx.line_to(0, s * 1.3); ctx.line_to(-s * 0.75, 0)
        ctx.close_path()
    ctx.restore()


def isi_segmen(ctx, t):
    """Isi satu segmen (sudut 0..SEG) pada waktu t; dipanggil 2N kali per frame."""
    w = 2 * math.pi / PERIODE
    # Cincin dasar yang berdenyut.
    for i, (rr, col) in enumerate(((150, 2), (300, 0), (400, 4))):
        rad = rr + 18 * math.sin(w * t + i)
        ctx.arc(0, 0, rad, -0.05, SEG + 0.05)
        ctx.arc_negative(0, 0, rad - 10, SEG + 0.05, -0.05)
        ctx.close_path()
        ctx.set_source_rgba(*PALET[col], 0.55)
        ctx.fill()
    for jenis, r0, ar, a0, aa, s, col, fase in BENTUK:
        ph = 2 * math.pi * fase
        r = r0 + ar * math.sin(2 * w * t + ph)
        a = SEG * (a0 + aa * math.sin(3 * w * t + ph))
        size = s * (1 + 0.35 * math.sin(2 * w * t + 2 * ph))
        bentuk(ctx, jenis, r * math.cos(a), r * math.sin(a), size, w * t + ph)
        ctx.set_source_rgb(*PALET[col])
        ctx.fill()


def frame(ctx, t):
    ctx.set_source_rgb(*BG)
    ctx.paint()
    rot = (3 * math.pi / 4) * (t / PERIODE)  # 135 derajat per periode (kelipatan 45) = kembali identik
    ctx.save()
    ctx.translate(CX, CY)
    ctx.arc(0, 0, R, 0, 2 * math.pi)
    ctx.clip()
    ctx.set_source_rgb(0.32, 0.31, 0.40)     # dasar gelap di dalam kaleidoskop
    ctx.paint()
    for k in range(2 * N):
        ctx.save()
        ctx.rotate(rot + k * SEG)
        if k % 2:                            # segmen ganjil dicerminkan -> tepi menyambung
            ctx.rotate(SEG)
            ctx.scale(1, -1)
        eps = 0.004                          # tumpang tindih tipis: tanpa garis sambung
        ctx.move_to(0, 0)
        ctx.arc(0, 0, R + 2, -eps, SEG + eps)
        ctx.close_path()
        ctx.clip()
        isi_segmen(ctx, t)
        ctx.restore()
    ctx.restore()
    # Bingkai lingkaran.
    ctx.arc(CX, CY, R, 0, 2 * math.pi)
    ctx.set_line_width(10)
    ctx.set_source_rgb(0.98, 0.95, 0.88)
    ctx.stroke()


def main(out="geometris_kaleidoskop.mp4"):
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H)
    ctx = cairo.Context(surf)
    assert surf.get_stride() == W * 4
    with tempfile.TemporaryDirectory() as tmp:
        loop = Path(tmp) / "loop.mp4"
        ff = subprocess.Popen(
            ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{W}x{H}",
             "-r", str(FPS), "-i", "-", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
             "-pix_fmt", "yuv420p", str(loop)], stdin=subprocess.PIPE)
        for f in range(int(PERIODE * FPS)):
            frame(ctx, f / FPS)
            surf.flush()
            ff.stdin.write(bytes(surf.get_data()))
        ff.stdin.close()
        if ff.wait() != 0:
            sys.exit("ffmpeg gagal (render loop)")
        n = math.ceil(DURASI / PERIODE) - 1
        r = subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-stream_loop", str(n), "-i", str(loop), "-t", str(DURASI),
             "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
             "-movflags", "+faststart", out])
        if r.returncode != 0:
            sys.exit("ffmpeg gagal (pengulangan)")
    print("selesai:", Path(out).resolve())


if __name__ == "__main__":
    main(*sys.argv[1:])
