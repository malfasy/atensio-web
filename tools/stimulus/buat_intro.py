"""Pembuat video intro Atensio (10 detik, 1920x1080, 30 fps, tanpa suara).

Fungsi intro (mengikuti Vargas-Cuentas et al., 2017 dan Jensen et al., 2021):
menarik perhatian anak ke TENGAH layar sebelum split-screen sosial vs geometris
dimulai, supaya titik awal pandangan semua anak sama (penting untuk TFF).
Intro direkam aplikasi dengan fase "intro" dan tidak ikut dihitung biomarker.

Isi: bunga warna-warni yang mekar dan berputar di tengah, bintang-bintang kecil
yang mengorbit lalu berkumpul ke pusat, dan pada 1,5 detik terakhir semuanya
mengecil menjadi satu titik di tengah layar.

Jalankan:  python buat_intro.py   (butuh: pip install cairocffi, ffmpeg)
"""
import math
import subprocess
import sys
from pathlib import Path

import cairocffi as cairo

W, H, FPS, DUR = 1920, 1080, 30, 10.0
CX, CY = W / 2, H / 2
BG = (0.953, 0.937, 0.902)            # krem, sama dengan panggung Atensio dan video geometris
COLORS = [(0.90, 0.26, 0.30), (0.98, 0.65, 0.15), (0.20, 0.65, 0.85),
          (0.35, 0.75, 0.40), (0.55, 0.35, 0.85), (0.95, 0.45, 0.65)]


def ease(x):
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def star(ctx, x, y, r, rot):
    ctx.move_to(x + r * math.cos(rot), y + r * math.sin(rot))
    for k in range(1, 10):
        rr = r if k % 2 == 0 else r * 0.45
        a = rot + k * math.pi / 5
        ctx.line_to(x + rr * math.cos(a), y + rr * math.sin(a))
    ctx.close_path()


def frame(ctx, t):
    ctx.set_source_rgb(*BG)
    ctx.paint()
    grow = ease(t / 1.2)                     # mekar di awal
    shrink = 1 - ease((t - (DUR - 1.5)) / 1.3)   # mengecil ke titik di akhir
    s = grow * shrink
    pulse = 1 + 0.08 * math.sin(t * 2 * math.pi * 0.8)

    # Kelopak: dua lapis berputar berlawanan arah.
    for layer, (n, rad, w, speed) in enumerate(((8, 230, 90, 0.35), (6, 150, 70, -0.55))):
        for i in range(n):
            a = i * 2 * math.pi / n + t * speed
            ctx.save()
            ctx.translate(CX, CY)
            ctx.rotate(a)
            ctx.scale(1, 0.42)
            ctx.arc(rad * s * pulse * 0.55, 0, w * s, 0, 2 * math.pi)
            ctx.restore()
            ctx.set_source_rgb(*COLORS[(i + layer * 2) % len(COLORS)])
            ctx.fill()

    # Bintang mengorbit lalu berkumpul ke pusat.
    gather = ease((t - 5.5) / 3.0)
    for i in range(10):
        a = i * 2 * math.pi / 10 - t * 0.9
        orbit = (340 + 30 * math.sin(t * 3 + i)) * (1 - gather) * grow
        x, y = CX + orbit * math.cos(a), CY + orbit * math.sin(a)
        star(ctx, x, y, 30 * s * (1 - 0.6 * gather) + 0.01, t * 2 + i)
        ctx.set_source_rgb(*COLORS[i % len(COLORS)])
        ctx.fill()

    # Pusat: lingkaran kuning dengan cincin putih; tersisa sebagai titik di akhir.
    core = max(14, 70 * s * pulse)
    ctx.arc(CX, CY, core + 10, 0, 2 * math.pi)
    ctx.set_source_rgb(1, 1, 1)
    ctx.fill()
    ctx.arc(CX, CY, core, 0, 2 * math.pi)
    ctx.set_source_rgb(0.98, 0.78, 0.18)
    ctx.fill()


def main(out="intro.mp4"):
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H)
    ctx = cairo.Context(surf)
    ff = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{W}x{H}",
         "-r", str(FPS), "-i", "-", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
         "-pix_fmt", "yuv420p", "-movflags", "+faststart", out], stdin=subprocess.PIPE)
    stride = surf.get_stride()
    assert stride == W * 4
    for f in range(int(DUR * FPS)):
        frame(ctx, f / FPS)
        surf.flush()
        ff.stdin.write(bytes(surf.get_data()))
    ff.stdin.close()
    if ff.wait() != 0:
        sys.exit("ffmpeg gagal")
    print("selesai:", Path(out).resolve())


if __name__ == "__main__":
    main(*sys.argv[1:])
