"""Pembaca CSV rekaman Atensio (format_versi 2) untuk penyimpanan.

Header "# kunci,nilai", lalu kolom:
t_ms,wg_ms,fase,video_time_s,valid,gaze_x,gaze_y,stage_x,stage_y,aoi,head_dx,head_dy,head_scale
(Perhitungan biomarker memakai pembaca di analysis/atensio_biomarker, bukan ini.)
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

REQUIRED = ("t_ms", "fase", "valid", "stage_x", "stage_y")


class CsvError(ValueError):
    pass


def num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


@dataclass
class GazeCsv:
    meta: dict[str, str] = field(default_factory=dict)
    header: list[str] = field(default_factory=list)
    rows: list[dict[str, str]] = field(default_factory=list)

    @classmethod
    def parse(cls, text: str) -> "GazeCsv":
        out = cls()
        for line in re.split(r"\r\n|\n|\r", text):
            if not line.strip():
                continue
            if line.startswith("#"):
                body = line[1:].lstrip()
                i = body.find(",")
                if i > 0:
                    out.meta[body[:i].strip()] = body[i + 1:].strip()
                continue
            cells = [c.strip() for c in line.split(",")]
            if not out.header:
                out.header = cells
                missing = [c for c in REQUIRED if c not in cells]
                if missing:
                    raise CsvError("Kolom wajib tidak ada: " + ", ".join(missing))
                continue
            out.rows.append({name: (cells[k] if k < len(cells) else "") for k, name in enumerate(out.header)})
        if not out.header:
            raise CsvError("CSV tidak memuat baris kolom data.")
        if not out.rows:
            raise CsvError("CSV tidak memuat sampel gaze.")
        return out

    @property
    def format_version(self) -> int | None:
        v = num(self.meta.get("format_versi"))
        return int(v) if v is not None else None

    def meta_num(self, key: str) -> float | None:
        return num(self.meta.get(key))

    def meta_box(self, key: str) -> dict[str, float] | None:
        parts = (self.meta.get(key) or "").split(";")
        vals = [num(p) for p in parts]
        if len(vals) != 4 or any(v is None for v in vals):
            return None
        return dict(zip(("x", "y", "w", "h"), vals))

    @property
    def stimulus_rows(self) -> list[dict[str, str]]:
        return [r for r in self.rows if r.get("fase") == "stimulus"]

    @property
    def is_simulated(self) -> bool:
        return "SIMULASI" in (self.meta.get("sumber_gaze") or "").upper()

    def stimulus_duration(self) -> float:
        st = self.stimulus_rows
        if len(st) < 2:
            return 0.0
        return max(0.0, ((num(st[-1]["t_ms"]) or 0) - (num(st[0]["t_ms"]) or 0)) / 1000)

    def sample_records(self, session_id: int) -> Iterator[dict[str, Any]]:
        for i, r in enumerate(self.rows):
            aoi = r.get("aoi") or None
            yield {
                "screening_session_id": session_id, "seq": i,
                "t_ms": num(r.get("t_ms")) or 0.0, "wg_ms": num(r.get("wg_ms")),
                "phase": (r.get("fase") or "")[:16], "video_time_s": num(r.get("video_time_s")),
                "valid": r.get("valid") == "1",
                "gaze_x": num(r.get("gaze_x")), "gaze_y": num(r.get("gaze_y")),
                "stage_x": num(r.get("stage_x")), "stage_y": num(r.get("stage_y")),
                "aoi": aoi[:16] if aoi else None,
                "head_dx": num(r.get("head_dx")), "head_dy": num(r.get("head_dy")),
                "head_scale": num(r.get("head_scale")),
            }
