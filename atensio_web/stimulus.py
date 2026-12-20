"""Video stimulus yang tersedia di STIMULUS_DIR, untuk halaman screening & replay."""
from __future__ import annotations

from typing import Any

from .config import config
from .protocol import STIMULUS_FILES, STIMULUS_INTRO_S, STIMULUS_MAIN_S


def _file_url(name: str) -> str | None:
    f = config.stimulus_dir / name
    if not f.is_file():
        return None
    return f"/stimulus/{name}?v={int(f.stat().st_mtime)}"   # ganti file -> cache browser ikut baru


def stimulus_config() -> dict[str, Any]:
    return {
        "introUrl": _file_url(STIMULUS_FILES["intro"]),
        "mainUrl": _file_url(STIMULUS_FILES["main"]),            # sosial di kiri
        "mainRightUrl": _file_url(STIMULUS_FILES["main_right"]),  # opsional; tanpa ini dicerminkan
        "introSec": STIMULUS_INTRO_S,
        "mainSec": STIMULUS_MAIN_S,
    }


def main_video_for(side: str | None) -> dict[str, Any]:
    """URL video utama untuk sisi sosial tertentu + apakah perlu dicerminkan (CSS)."""
    cfg = stimulus_config()
    if side == "kanan":
        if cfg["mainRightUrl"]:
            return {"url": cfg["mainRightUrl"], "mirror": False}
        return {"url": cfg["mainUrl"], "mirror": bool(cfg["mainUrl"])}
    return {"url": cfg["mainUrl"], "mirror": False}
