"""Riwayat sesi, replay, hasil (QC), unduh CSV, hitung ulang, eksklusi, ekspor dataset."""
from __future__ import annotations

import json
import math
import os
import re
import tempfile
from datetime import datetime
from types import SimpleNamespace

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session, defer, load_only, selectinload
from starlette.background import BackgroundTask

from ..db import get_db
from ..export import write_export
from ..models import BiomarkerResult, ScreeningSession, Subject, User
from ..protocol import biomarker_rows
from ..security import current_user, flash, researcher, verify_csrf
from ..services import extract_session
from ..stimulus import main_video_for
from ..templating import TZ, render, url
from ..video import video_path
from .common import authorize_view, load_session, require, scope_sessions

router = APIRouter()
PER_PAGE = 25
# Daftar riwayat cukup memuat ringkasan hasil terbaru (bukan tabel fiksasi/metrik lengkap
# semua versi ekstraksi), supaya halaman tetap ringan saat data sudah ratusan sesi.
CURRENT_RESULT_SUMMARY = selectinload(ScreeningSession.results.and_(BiomarkerResult.is_current.is_(True))).options(
    load_only(BiomarkerResult.id, BiomarkerResult.screening_session_id, BiomarkerResult.qc_pass,
              BiomarkerResult.qc_reasons, BiomarkerResult.is_current))


def paginate(db: Session, stmt, page: int, per_page: int):
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    pages = max(1, math.ceil(total / per_page))
    page = min(max(1, page), pages)
    items = list(db.scalars(stmt.limit(per_page).offset((page - 1) * per_page)).unique())
    return SimpleNamespace(items=items, page=page, pages=pages, total=total)


@router.get("/sesi", name="sessions_index")
def sessions_index(request: Request, q: str = "", status: str = "", qc: str = "", page: int = 1,
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    stmt = scope_sessions(select(ScreeningSession).options(
        selectinload(ScreeningSession.subject), selectinload(ScreeningSession.operator), CURRENT_RESULT_SUMMARY,
        defer(ScreeningSession.meta),   # header CSV lengkap tidak dipakai di daftar
    ).order_by(ScreeningSession.id.desc()), user)
    if q.strip():
        stmt = stmt.join(Subject).where(Subject.code.like(f"%{q.strip().upper()}%"))
    if status in ScreeningSession.STATUS_LABELS:
        stmt = stmt.where(ScreeningSession.status == status)
    if qc in ("lolos", "tidak"):
        stmt = stmt.where(exists().where(BiomarkerResult.screening_session_id == ScreeningSession.id,
                                         BiomarkerResult.is_current.is_(True),
                                         BiomarkerResult.qc_pass.is_(qc == "lolos")))
    pg = paginate(db, stmt, page, PER_PAGE)
    return render(request, "sessions/index.html",
                  {"pg": pg, "filters": {"q": q, "status": status, "qc": qc}}, user=user)


@router.get("/ekspor/dataset.zip", name="dataset_export")
def dataset_export(rekaman: int = 1, user: User = Depends(researcher), db: Session = Depends(get_db)):
    """ZIP untuk analisis/training dan cadangan: tabel sesi + biomarker + label, percobaan
    kalibrasi, label per penilai, catatan penghapusan, dan (opsional) semua CSV mentah.
    Ditulis ke file sementara (bukan memori) lalu dihapus setelah terkirim."""
    fd, path = tempfile.mkstemp(prefix="atensio_ekspor_", suffix=".zip")
    os.close(fd)
    try:
        write_export(db, path, include_raw=bool(rekaman))
    except Exception:
        os.unlink(path)
        raise
    name = f"atensio_dataset_{datetime.now(TZ):%Y%m%d_%H%M}{'' if rekaman else '_tanpa-rekaman'}.zip"
    return FileResponse(path, media_type="application/zip", filename=name,
                        headers={"Cache-Control": "private, no-store"},
                        background=BackgroundTask(os.unlink, path))


@router.get("/sesi/{uuid}/replay", name="session_replay")
def session_replay(uuid: str, request: Request, alur: int = 0, user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    s = load_session(db, uuid)
    authorize_view(user, s)
    require(s.is_recorded, 404, "Sesi ini belum punya rekaman.")
    result = s.current_result if user.is_researcher else None
    replay_cfg = {"csvUrl": url(request, "session_csv", uuid=s.uuid), "label": f"sesi ke-{s.session_no}",
                  "fixations": result.fixations if result else [], "video": main_video_for(s.social_side)}
    if user.is_researcher and s.video is not None:
        # Video webcam anak hanya untuk peneliti (data pribadi), diputar sinkron dengan replay.
        replay_cfg["webcam"] = {"url": url(request, "session_video", uuid=s.uuid),
                                "offsetMs": s.video.start_offset_ms or 0}
    # </script> aman: escape '<' di JSON yang ditanam di <script>.
    replay_json = json.dumps(replay_cfg).replace("<", "\\u003c")
    return render(request, "sessions/replay.html", {
        "s": s, "flow": bool(alur), "researcher": user.is_researcher, "result": result,
        "biomarkers": biomarker_rows(result.metrics) if result else [], "replay_json": replay_json,
    }, user=user)


@router.get("/sesi/{uuid}/hasil", name="session_result")
def session_result(uuid: str, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    s = load_session(db, uuid)
    authorize_view(user, s)
    return render(request, "sessions/result.html",
                  {"s": s, "result": s.current_result, "researcher": user.is_researcher}, user=user)


@router.get("/sesi/{uuid}/status", name="session_status")
def session_status(uuid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    s = load_session(db, uuid)
    authorize_view(user, s)
    r = s.current_result
    return {"extraction_status": s.extraction_status, "qc_pass": r.qc_pass if r else None}


@router.get("/sesi/{uuid}/rekaman.csv", name="session_csv")
def session_csv(uuid: str, download: int = 0, user: User = Depends(current_user), db: Session = Depends(get_db)):
    s = load_session(db, uuid)
    authorize_view(user, s)
    rec = s.recording
    require(rec is not None, 404, "Rekaman tidak ditemukan.")
    name = re.sub(r"[^A-Za-z0-9._-]", "_", rec.filename) or "rekaman.csv"
    return Response(rec.csv, media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'{"attachment" if download else "inline"}; filename="{name}"',
        "X-Content-SHA256": rec.sha256, "Cache-Control": "private, no-store"})


@router.get("/sesi/{uuid}/video", name="session_video")
def session_video(uuid: str, download: int = 0, user: User = Depends(researcher), db: Session = Depends(get_db)):
    """Video webcam anak selama tes. Hanya peneliti; mendukung Range (bisa di-seek)."""
    s = load_session(db, uuid)
    v = s.video
    require(v is not None, 404, "Sesi ini tidak punya rekaman video.")
    path = video_path(v)
    require(path.is_file(), 404, "File video tidak ditemukan di server (VIDEO_DIR).")
    name = f"{s.subject.code}_sesi{s.session_no}_webcam.{path.suffix.lstrip('.')}"
    return FileResponse(path, media_type=v.mime, filename=name,
                        content_disposition_type="attachment" if download else "inline",
                        headers={"Cache-Control": "private, no-store"})


@router.post("/sesi/{uuid}/ekstraksi", name="session_extract", dependencies=[Depends(verify_csrf)])
def session_extract(uuid: str, request: Request, user: User = Depends(researcher), db: Session = Depends(get_db)):
    s = load_session(db, uuid)
    require(s.is_recorded, 409, "Sesi ini belum punya rekaman.")
    res = extract_session(db, s)
    if res:
        flash(request, "ok", f"Biomarker dihitung ulang (ekstraktor {res.extractor_version}).")
    else:
        flash(request, "error", f"Ekstraksi gagal: {s.extraction_error}")
    back = request.headers.get("referer") or ""
    if not back.startswith(str(request.base_url)):   # hanya kembali ke halaman situs ini
        back = url(request, "session_result", uuid=uuid)
    return RedirectResponse(back, 303)


@router.post("/sesi/{uuid}/eksklusi", name="session_exclusion", dependencies=[Depends(verify_csrf)])
async def session_exclusion(uuid: str, request: Request, user: User = Depends(researcher),
                            db: Session = Depends(get_db)):
    s = load_session(db, uuid)
    form = await request.form()
    excluded = str(form.get("excluded")) == "1"
    reason = str(form.get("exclusion_reason") or "").strip()[:1000]
    back = url(request, "session_result", uuid=uuid)
    if excluded and not reason:
        flash(request, "error", "Tuliskan alasan eksklusi.")
        return RedirectResponse(back, 303)
    s.excluded, s.exclusion_reason = excluded, (reason if excluded else None)
    db.commit()
    flash(request, "ok", "Sesi ditandai dikecualikan dari analisis." if excluded else "Tanda eksklusi dihapus.")
    return RedirectResponse(back, 303)
