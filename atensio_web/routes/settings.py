from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import ScreeningSession, User
from ..protocol import SETTING_SPECS, get_settings, save_settings, validate_settings
from ..security import current_user, flash, researcher, verify_csrf
from ..services import EXTRACTOR_VERSION
from ..templating import render, url

router = APIRouter()


def calibration_errors(db: Session) -> list[float]:
    """Error semua percobaan kalibrasi dari kamera asli (bahan menjustifikasi ambang)."""
    out = []
    for attempts in db.scalars(select(ScreeningSession.calibration_attempts)):
        for a in attempts or []:
            if isinstance(a, dict) and isinstance(a.get("error_px"), (int, float)) and not a.get("simulated"):
                out.append(float(a["error_px"]))
    return sorted(out)


def _page(request, db, user, values, errors=None, status=200):
    errs = calibration_errors(db)
    n = len(errs)
    q = (lambda p: round(errs[int((n - 1) * p)])) if n else (lambda p: None)
    thresholds = sorted({100, 160, 180, int(get_settings(db)["calibration_threshold_px"])})
    stats = {"n": n, "median": q(0.5), "p75": q(0.75), "p90": q(0.9),
             "pass": [(t, round(100 * sum(e <= t for e in errs) / n)) for t in thresholds] if n else []}
    return render(request, "settings/show.html", {
        "values": values, "specs": SETTING_SPECS, "can_edit": user.is_researcher, "errors": errors or {},
        "stats": stats, "extractor_version": EXTRACTOR_VERSION,
    }, status_code=status, user=user)


@router.get("/pengaturan", name="settings")
def settings_show(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _page(request, db, user, get_settings(db))


@router.post("/pengaturan", name="settings_update", dependencies=[Depends(verify_csrf)])
async def settings_update(request: Request, user: User = Depends(researcher), db: Session = Depends(get_db)):
    form = dict(await request.form())
    clean, errors = validate_settings(form)
    if errors:
        return _page(request, db, user, {**get_settings(db), **form}, errors, status=422)
    save_settings(db, clean, user.id)
    flash(request, "ok", "Pengaturan protokol disimpan. Berlaku untuk sesi baru; sesi lama tetap memakai nilai saat direkam.")
    return RedirectResponse(url(request, "settings"), 303)
