"""Membaca CSV hasil export Atensio (format_versi 2) menjadi objek Session."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd


@dataclass
class Box:
    x: float
    y: float
    w: float
    h: float

    def contains(self, px: np.ndarray, py: np.ndarray) -> np.ndarray:
        return (px >= self.x) & (px < self.x + self.w) & (py >= self.y) & (py < self.y + self.h)


@dataclass
class Session:
    path: str
    meta: dict
    stage_w: float
    stage_h: float
    aoi: dict            # {"social": Box, "geometric": Box}
    samples: pd.DataFrame  # fase stimulus: time_ms, valid, x, y (px panggung)
    all_rows: pd.DataFrame = field(repr=False, default=None)

    def meta_num(self, key: str) -> float:
        try:
            return float(self.meta.get(key, ""))
        except ValueError:
            return float("nan")


def _box(s: str | None) -> Box | None:
    try:
        p = [float(v) for v in str(s).split(";")]
    except ValueError:
        return None
    return Box(*p) if len(p) == 4 else None


def read_session(path: str | Path) -> Session:
    path = Path(path)
    with open(path, encoding="utf-8") as f:
        return read_session_text(f.read(), path.name)


def read_session_text(text: str, name: str = "sesi.csv") -> Session:
    """Sama dengan read_session, tapi dari isi CSV (dipakai layanan scoring)."""
    path = Path(name)
    meta: dict[str, str] = {}
    body: list[str] = []
    for line in text.splitlines():
        line = line.rstrip("\r\n")
        if not line.strip():
            continue
        if line.startswith("#"):
            kv = line.lstrip("#").strip()
            if "," in kv:
                k, v = kv.split(",", 1)
                meta[k.strip()] = v.strip()
            continue
        body.append(line)
    if not body:
        raise ValueError(f"{path.name}: tidak ada baris data")

    from io import StringIO
    df = pd.read_csv(StringIO("\n".join(body)), dtype=str, keep_default_na=False)
    need = {"t_ms", "fase", "valid", "stage_x", "stage_y"}
    if not need.issubset(df.columns):
        raise ValueError(f"{path.name}: kolom wajib tidak lengkap ({sorted(need - set(df.columns))})")

    stim = df[df["fase"] == "stimulus"].copy()
    if stim.empty:
        raise ValueError(f"{path.name}: tidak ada sampel fase stimulus")

    def num(col):
        return pd.to_numeric(stim[col], errors="coerce") if col in stim else pd.Series(np.nan, index=stim.index)

    t_ms = num("t_ms")
    vt = num("video_time_s")
    # Waktu relatif onset stimulus: pakai waktu video bila ada (sinkron dengan stimulus),
    # selain itu t_ms dikurangi t_ms sampel stimulus pertama.
    time_ms = np.where(vt.notna(), vt * 1000.0, t_ms - t_ms.iloc[0])
    x, y = num("stage_x"), num("stage_y")
    valid = (stim["valid"] == "1") & x.notna() & y.notna()

    samples = pd.DataFrame({
        "time_ms": time_ms.astype(float),
        "valid": valid.to_numpy(),
        "x": x.where(valid).to_numpy(dtype=float),
        "y": y.where(valid).to_numpy(dtype=float),
    }).sort_values("time_ms", kind="stable").reset_index(drop=True)

    w = float(meta.get("panggung_lebar") or "nan")
    h = float(meta.get("panggung_tinggi") or "nan")
    social = _box(meta.get("aoi_sosial_xywh"))
    geometric = _box(meta.get("aoi_geometris_xywh"))
    if social is None or geometric is None or not (w > 0 and h > 0):
        raise ValueError(f"{path.name}: geometri panggung/AOI tidak ada di header CSV")

    return Session(path=str(path), meta=meta, stage_w=w, stage_h=h,
                   aoi={"social": social, "geometric": geometric},
                   samples=samples, all_rows=df)
