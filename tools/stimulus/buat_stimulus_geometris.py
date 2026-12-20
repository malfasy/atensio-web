"""Pembuat stimulus geometris Atensio (sisi non-sosial paradigma GeoPref).

Meniru ciri stimulus Pierce dkk. (2011): pola geometris bergerak ala screensaver,
adegan berganti tiap 2-4 detik, tanpa suara. Tiap video 50 detik, 960x1080 piksel
(separuh panggung 16:9 1920x1080), 30 fps. Jadwal pergantian adegan disimpan ke CSV
supaya klip sisi sosial bisa dipotong pada detik yang sama.

Jalankan:  python buat_stimulus_geometris.py  (butuh: pip install cairocffi, ffmpeg)
"""
import csv
import math
import random
import subprocess
import sys
from pathlib import Path

import cairocffi as cairo

W, H, FPS, DUR = 960, 1080, 30, 50.0
N_VIDEO = 5
CX, CY, R = W / 2, H / 2, 400          # konten di dalam lingkaran r=400 (sisakan tepi ke garis tengah)
BG = (0.953, 0.937, 0.902)            # krem netral, sama dengan panggung Atensio
SEED = 2027
PALETTES = [
    [(0.90, 0.26, 0.30), (0.98, 0.65, 0.15), (0.20, 0.65, 0.85), (0.35, 0.75, 0.40)],
    [(0.55, 0.35, 0.85), (0.95, 0.45, 0.65), (0.15, 0.70, 0.70), (0.98, 0.80, 0.20)],
    [(0.20, 0.45, 0.90), (0.95, 0.55, 0.20), (0.85, 0.25, 0.55), (0.30, 0.75, 0.55)],
    [(0.95, 0.35, 0.25), (0.25, 0.60, 0.95), (0.98, 0.75, 0.15), (0.60, 0.40, 0.85)],
]
PATTERNS = ["cincin", "spiral", "poligon", "bola", "rosette", "grid", "kincir", "orbit"]
PATTERN_DESC = {
    "cincin": "lingkaran konsentris yang mengembang keluar",
    "spiral": "lengan spiral dari titik-titik yang berputar",
    "poligon": "poligon bersarang yang berputar berlawanan arah",
    "bola": "bola warna-warni memantul",
    "rosette": "kelopak (rosette) dua lapis berputar berlawanan",
    "grid": "kotak-kotak berputar dan membesar-mengecil seperti gelombang",
    "kincir": "kincir berwarna berputar pelan",
    "orbit": "lingkaran yang mengorbit pusat dengan ukuran berdenyut",
}


def tri(x):
    """Gelombang segitiga 0..1..0 (untuk pantulan tanpa simulasi)."""
    x = x % 2.0
    return x if x < 1 else 2 - x


def draw(ctx, kind, t, p):
    pal, sp, d = p["pal"], p["speed"], p["dir"]
    ctx.save()
    ctx.translate(CX, CY)
    if kind == "cincin":
        gap, w = 56, 24
        off = (t * 70 * sp) % (gap * len(pal))
        for i in range(-len(pal), int(R / gap) + 2):
            r = i * gap + off
            if 8 < r < R:
                ctx.set_source_rgb(*pal[i % len(pal)])
                ctx.set_line_width(w)
                ctx.arc(0, 0, r, 0, 2 * math.pi)
                ctx.stroke()
    elif kind == "spiral":
        arms = p["n"]
        for a in range(arms):
            ctx.set_source_rgb(*pal[a % len(pal)])
            for k in range(1, 34):
                th = k * 0.22 + a * 2 * math.pi / arms + d * t * 1.1 * sp
                r = k * 11.5
                ctx.arc(r * math.cos(th), r * math.sin(th), 4 + k * 0.55, 0, 2 * math.pi)
                ctx.fill()
    elif kind == "poligon":
        n = p["n"]
        for j, s in enumerate(range(R - 30, 30, -55)):
            ctx.save()
            ctx.rotate(d * (1 if j % 2 else -1) * t * 0.6 * sp + j * 0.2)
            for v in range(n):
                ang = v * 2 * math.pi / n
                (ctx.move_to if v == 0 else ctx.line_to)(s * math.cos(ang), s * math.sin(ang))
            ctx.close_path()
            ctx.set_source_rgb(*pal[j % len(pal)])
            ctx.fill()
            ctx.restore()
    elif kind == "bola":
        for b in p["balls"]:
            x = (tri(b[0] + b[2] * t * sp) * 2 - 1) * (R * 0.85 - b[4])
            y = (tri(b[1] + b[3] * t * sp) * 2 - 1) * (R * 0.85 - b[4])
            ctx.set_source_rgb(*pal[b[5] % len(pal)])
            ctx.arc(x, y, b[4], 0, 2 * math.pi)
            ctx.fill()
    elif kind == "rosette":
        for layer, (rad, cnt, rr) in enumerate([(330, 12, 210), (170, 8, 120)]):
            ctx.save()
            ctx.rotate((1 if layer == 0 else -1) * d * t * 0.7 * sp)
            for k in range(cnt):
                ctx.save()
                ctx.rotate(k * 2 * math.pi / cnt)
                ctx.translate(rad * 0.55, 0)
                ctx.scale(1.0, 0.38)
                ctx.arc(0, 0, rr, 0, 2 * math.pi)
                ctx.restore()
                ctx.set_source_rgb(*pal[(k + layer) % len(pal)])
                ctx.fill()
            ctx.restore()
        ctx.set_source_rgb(*pal[2])
        ctx.arc(0, 0, 40 + 10 * math.sin(t * 3), 0, 2 * math.pi)
        ctx.fill()
    elif kind == "grid":
        n, step = 5, 140
        for i in range(n):
            for j in range(n):
                x, y = (i - 2) * step, (j - 2) * step
                ph = t * 2.2 * sp - (abs(i - 2) + abs(j - 2)) * 0.7
                s = 38 + 22 * math.sin(ph)
                ctx.save()
                ctx.translate(x, y)
                ctx.rotate(d * ph * 0.5)
                ctx.rectangle(-s, -s, 2 * s, 2 * s)
                ctx.set_source_rgb(*pal[(i + j) % len(pal)])
                ctx.fill()
                ctx.restore()
    elif kind == "kincir":
        n = p["n"] * 2
        ctx.rotate(d * t * 0.55 * sp)
        for k in range(n):
            a0, a1 = k * 2 * math.pi / n, (k + 1) * 2 * math.pi / n
            ctx.move_to(0, 0)
            ctx.arc(0, 0, R - 20, a0, a1)
            ctx.close_path()
            ctx.set_source_rgb(*pal[k % len(pal)])
            ctx.fill()
        ctx.set_source_rgb(*BG)
        ctx.arc(0, 0, 70, 0, 2 * math.pi)
        ctx.fill()
    elif kind == "orbit":
        for k in range(7):
            rad = 70 + k * 50
            ang = d * t * (1.6 - k * 0.15) * sp + k * 0.9
            size = 34 + 10 * math.sin(t * 2.5 + k)
            ctx.set_source_rgba(*pal[k % len(pal)], 0.35)
            ctx.set_line_width(5)
            ctx.arc(0, 0, rad, 0, 2 * math.pi)
            ctx.stroke()
            ctx.set_source_rgb(*pal[k % len(pal)])
            ctx.arc(rad * math.cos(ang), rad * math.sin(ang), size, 0, 2 * math.pi)
            ctx.fill()
    ctx.restore()


def schedule(rng):
    """Adegan 2-4 dtk sampai tepat 50 dtk; pola tidak berulang berturut-turut."""
    cuts, t, last = [], 0.0, None
    while DUR - t > 1e-6:
        d = rng.choice([2.0, 2.5, 3.0, 3.5, 4.0])
        rest = DUR - t
        if rest - d < 2.0:          # sisa < 2 dtk: gabungkan ke adegan ini (maks 4 dtk)
            d = rest if rest <= 4.0 else rest - 2.0
        kind = rng.choice([k for k in PATTERNS if k != last])
        pal = rng.choice(PALETTES)
        params = {"pal": pal, "speed": rng.uniform(0.8, 1.2), "dir": rng.choice([-1, 1]),
                  "n": rng.choice([4, 5, 6]),
                  # posisi awal bola tersebar rata (grid 4x3) supaya tidak menggerombol
                  "balls": [((i % 4 + rng.random() * 0.8) / 4, (i // 4 + rng.random() * 0.8) / 3,
                             rng.choice([-1, 1]) * rng.uniform(0.25, 0.45),
                             rng.choice([-1, 1]) * rng.uniform(0.25, 0.45), rng.randint(34, 56), i)
                            for i in range(12)]}
        cuts.append((round(t, 3), round(t + d, 3), kind, params))
        t += d
        last = kind
    return cuts


def render(idx, rng, outdir: Path, preview_times=()):
    cuts = schedule(rng)
    out = outdir / f"geometris_video{idx}.mp4"
    ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgra",
                           "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-an", "-c:v", "libx264",
                           "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                           str(out)], stdin=subprocess.PIPE)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    ctx = cairo.Context(surf)
    ctx.set_antialias(cairo.ANTIALIAS_GOOD)
    lum = []
    stills = {}
    for f in range(int(DUR * FPS)):
        t = f / FPS
        c = next(c for c in cuts if c[0] <= t < c[1] + 1e-9)
        ctx.set_source_rgb(*BG)
        ctx.paint()
        draw(ctx, c[2], t - c[0], c[3])
        surf.flush()
        buf = bytes(surf.get_data())
        ff.stdin.write(buf)
        if f % FPS == 0:   # luminansi rata-rata (sampel 1 frame/dtk)
            px = buf[::4 * 97]
            b, g, r = buf[0::4 * 97], buf[1::4 * 97], buf[2::4 * 97]
            lum.append(sum(0.0722 * x + 0.7152 * y + 0.2126 * z for x, y, z in zip(b, g, r)) / len(b) / 255)
        for pt in preview_times:
            if f == int(pt * FPS):
                stills[pt] = surf.write_to_png(str(outdir / f"_tmp_v{idx}_{pt}.png")) or outdir / f"_tmp_v{idx}_{pt}.png"
    ff.stdin.close()
    if ff.wait() != 0:
        sys.exit("ffmpeg gagal")
    with open(outdir / f"jadwal_adegan_video{idx}.csv", "w", newline="") as fh:
        wr = csv.writer(fh)
        wr.writerow(["adegan", "mulai_s", "selesai_s", "durasi_s", "pola", "deskripsi"])
        for k, (a, b, kind, _) in enumerate(cuts, 1):
            wr.writerow([k, f"{a:.1f}", f"{b:.1f}", f"{b - a:.1f}", kind, PATTERN_DESC[kind]])
    mean = sum(lum) / len(lum)
    sd = (sum((x - mean) ** 2 for x in lum) / len(lum)) ** 0.5
    return out, cuts, mean, sd, stills


if __name__ == "__main__":
    outdir = Path(sys.argv[1] if len(sys.argv) > 1 else "keluaran")
    outdir.mkdir(exist_ok=True)
    rng = random.Random(SEED)
    for i in range(1, N_VIDEO + 1):
        out, cuts, mean, sd, _ = render(i, rng, outdir, preview_times=(5.0,))
        print(f"{out.name}: {len(cuts)} adegan, luminansi rata-rata {mean:.2f} (SD {sd:.2f})")
