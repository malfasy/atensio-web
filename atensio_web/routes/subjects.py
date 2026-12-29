"""Daftar subjek dan label dari beberapa psikiater (peneliti saja)."""
from __future__ import annotations

import re
from datetime import date

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, load_only, selectinload

from ..db import get_db
from ..models import ScreeningSession, SessionRecording, SessionVideo, Subject, SubjectDeletion, SubjectLabel, User
from ..video import remove_files
from ..protocol import LABEL_BASES, LABELS
from ..security import flash, researcher, verify_csrf
from ..templating import render, url
from .common import load_subject, require
from .sessions import paginate

router = APIRouter()


@router.get("/subjek", name="subjects_index")
def subjects_index(request: Request, q: str = "", page: int = 1, user: User = Depends(researcher),
                   db: Session = Depends(get_db)):
    stmt = select(Subject).options(
        selectinload(Subject.labels), selectinload(Subject.site),
        selectinload(Subject.sessions).options(load_only(ScreeningSession.id, ScreeningSession.subject_id,
                                                         ScreeningSession.session_no, ScreeningSession.status)),
    ).order_by(Subject.id.desc())
    if q.strip():
        stmt = stmt.where(Subject.code.like(f"%{q.strip().upper()}%"))
    deletions = list(db.scalars(select(SubjectDeletion).options(selectinload(SubjectDeletion.deleter))
                                .order_by(SubjectDeletion.id.desc()).limit(50)))
    return render(request, "subjects/index.html", {"pg": paginate(db, stmt, page, 30), "q": q,
                                                   "deletions": deletions}, user=user)


def _show(request: Request, db: Session, user: User, subject: Subject, errors=None, old=None, status=200):
    return render(request, "subjects/show.html", {
        "sub": subject, "consensus": subject.label_consensus(), "errors": errors or {}, "old": old or {},
        "today": date.today().isoformat(), "deletion_reasons": SubjectDeletion.REASONS,
    }, status_code=status, user=user)


@router.post("/subjek/{code}/hapus", name="subject_delete", dependencies=[Depends(verify_csrf)])
async def subject_delete(code: str, request: Request, user: User = Depends(researcher), db: Session = Depends(get_db)):
    """Hapus SEMUA data satu subjek (sesi, CSV mentah, sampel, hasil, label), mis. karena
    orang tua menarik persetujuan. Tidak bisa dibatalkan; yang tersisa hanya catatan
    pseudonim di subject_deletions."""
    sub = load_subject(db, code)
    form = await request.form()
    reason = str(form.get("reason") or "")
    note = str(form.get("reason_note") or "").strip()[:1000] or None
    confirm = str(form.get("confirm_code") or "").strip().upper()
    errors = {}
    if reason not in SubjectDeletion.REASONS:
        errors["reason"] = "Pilih alasan penghapusan."
    elif reason == "lainnya" and not note:
        errors["reason_note"] = "Tuliskan alasannya."
    if confirm != sub.code:
        errors["confirm_code"] = f"Ketik {sub.code} persis untuk konfirmasi."
    if errors:
        return _show(request, db, user, sub, errors, {k: str(v) for k, v in form.items() if k != "_token"}, 422)

    n_sessions = db.scalar(select(func.count()).where(ScreeningSession.subject_id == sub.id)) or 0
    n_recordings = db.scalar(select(func.count(SessionRecording.id)).join(ScreeningSession).where(
        ScreeningSession.subject_id == sub.id)) or 0
    n_labels = db.scalar(select(func.count()).where(SubjectLabel.subject_id == sub.id)) or 0
    videos = list(db.scalars(select(SessionVideo.filename).join(ScreeningSession).where(
        ScreeningSession.subject_id == sub.id)))
    db.add(SubjectDeletion(subject_code=sub.code, n_sessions=n_sessions, n_recordings=n_recordings,
                           n_labels=n_labels, reason=reason, reason_note=note, deleted_by=user.id))
    # Hapus di tingkat database (ON DELETE CASCADE ke sesi, rekaman, sampel, hasil, label),
    # tanpa memuat CSV mentah ke memori.
    db.execute(delete(Subject).where(Subject.id == sub.id))
    db.commit()
    remove_files(videos)   # file video webcam di VIDEO_DIR (barisnya ikut terhapus CASCADE)
    flash(request, "ok", f"Semua data {sub.code} dihapus ({n_sessions} sesi, {n_recordings} rekaman, "
                         f"{n_labels} label{f', {len(videos)} video' if videos else ''}). Catatan penghapusan disimpan.")
    return RedirectResponse(url(request, "subjects_index"), 303)


@router.get("/subjek/{code}", name="subject_show")
def subject_show(code: str, request: Request, user: User = Depends(researcher), db: Session = Depends(get_db)):
    return _show(request, db, user, load_subject(db, code))


@router.post("/subjek/{code}/label", name="subject_label_store", dependencies=[Depends(verify_csrf)])
async def subject_label_store(code: str, request: Request, user: User = Depends(researcher),
                              db: Session = Depends(get_db)):
    sub = load_subject(db, code)
    form = {k: str(v) for k, v in (await request.form()).items() if k != "_token"}
    errors = {}
    rater = re.sub(r"\s+", " ", form.get("rater_name", "")).strip()
    if not rater:
        errors["rater_name"] = "Nama penilai wajib diisi."
    elif len(rater) > 120:
        errors["rater_name"] = "Nama penilai maksimal 120 karakter."
    if form.get("label") not in LABELS:
        errors["label"] = "Label tidak dikenal."
    if form.get("basis") not in LABEL_BASES:
        errors["basis"] = "Dasar penilaian tidak dikenal."
    labeled_on = None
    if form.get("labeled_on"):
        try:
            labeled_on = date.fromisoformat(form["labeled_on"])
            if labeled_on > date.today():
                errors["labeled_on"] = "Tanggal penilaian tidak boleh di masa depan."
        except ValueError:
            errors["labeled_on"] = "Tanggal tidak valid."
    notes = form.get("notes", "").strip()[:2000] or None
    if errors:
        return _show(request, db, user, sub, errors, form, status=422)
    row = db.scalar(select(SubjectLabel).where(SubjectLabel.subject_id == sub.id, SubjectLabel.rater_name == rater))
    if row is None:
        row = SubjectLabel(subject_id=sub.id, rater_name=rater)
        db.add(row)
    row.label, row.basis, row.notes, row.labeled_on, row.entered_by = (
        form["label"], form["basis"], notes, labeled_on, user.id)
    db.commit()
    flash(request, "ok", f"Label dari {rater} tersimpan.")
    return RedirectResponse(url(request, "subject_show", code=sub.code), 303)


@router.post("/subjek/{code}/label/{label_id}/hapus", name="subject_label_delete", dependencies=[Depends(verify_csrf)])
def subject_label_delete(code: str, label_id: int, request: Request, user: User = Depends(researcher),
                         db: Session = Depends(get_db)):
    sub = load_subject(db, code)
    row = db.get(SubjectLabel, label_id)
    require(row is not None and row.subject_id == sub.id, 404, "Label tidak ditemukan.")
    db.delete(row)
    db.commit()
    flash(request, "ok", "Label dihapus.")
    return RedirectResponse(url(request, "subject_show", code=sub.code), 303)
