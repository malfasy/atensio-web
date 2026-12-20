"""Deteksi fiksasi I-DT (Identification by Dispersion Threshold).

Salvucci & Goldberg (2000). Dispersi jendela D = (max x - min x) + (max y - min y).
Jendela awal mencakup minimal `min_dur_ms`; bila D <= `dispersion_px` jendela
diperluas sampel demi sampel selama D tetap <= ambang, lalu dicatat sebagai satu
fiksasi. Bila tidak, jendela digeser satu sampel.

Sampel tidak valid (wajah/prediksi hilang) dan jeda antar sampel > `max_gap_ms`
memutus rangkaian, sehingga satu fiksasi tidak pernah melintasi data yang hilang.
Durasi fiksasi = waktu sampel terakhir - waktu sampel pertama di jendela.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def _segments(t: np.ndarray, valid: np.ndarray, max_gap_ms: float):
    """Rentang indeks [a, b) berisi sampel valid berturut-turut tanpa jeda panjang."""
    start = None
    for i in range(len(t)):
        if not valid[i]:
            if start is not None:
                yield start, i
                start = None
            continue
        if start is None:
            start = i
        elif t[i] - t[i - 1] > max_gap_ms:
            yield start, i
            start = i
    if start is not None:
        yield start, len(t)


def _dispersion(x: np.ndarray, y: np.ndarray) -> float:
    return float(x.max() - x.min() + y.max() - y.min())


def detect_fixations(samples: pd.DataFrame, dispersion_px: float = 70.0,
                     min_dur_ms: float = 100.0, max_gap_ms: float = 150.0) -> pd.DataFrame:
    """samples: kolom time_ms, valid, x, y (terurut waktu). Hasil: satu baris per fiksasi."""
    t = samples["time_ms"].to_numpy(float)
    x = samples["x"].to_numpy(float)
    y = samples["y"].to_numpy(float)
    valid = samples["valid"].to_numpy(bool)
    out = []
    for a, b in _segments(t, valid, max_gap_ms):
        i = a
        while i < b:
            j = i
            while j < b and t[j] - t[i] < min_dur_ms:
                j += 1
            if j >= b:
                break
            if _dispersion(x[i:j + 1], y[i:j + 1]) <= dispersion_px:
                while j + 1 < b and _dispersion(x[i:j + 2], y[i:j + 2]) <= dispersion_px:
                    j += 1
                out.append({
                    "start_ms": t[i], "end_ms": t[j], "duration_ms": t[j] - t[i],
                    "x": float(x[i:j + 1].mean()), "y": float(y[i:j + 1].mean()),
                    "n_samples": j - i + 1,
                })
                i = j + 1
            else:
                i += 1
    return pd.DataFrame(out, columns=["start_ms", "end_ms", "duration_ms", "x", "y", "n_samples"])
