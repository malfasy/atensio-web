"""Daftar subjek dan label dari beberapa psikiater (peneliti saja)."""
from __future__ import annotations

import re
from datetime import date

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..db import get_db
from ..models import Subject, SubjectLabel, User
from ..protocol import LABEL_BASES, LABELS
from ..security import flash, researcher, verify_csrf
from ..templating import render, url
from .common import load_subject, require
from .sessions import paginate

router = APIRouter()


@router.get("/subjek", name="subjects_index")
def subjects_index(request: Request, q: str = "", page: int = 1, user: User = Depends(researcher),
                   db: Session = Depends(get_db)):
    stmt = select(Subject).options(selectinload(Subject.labels), selectinload(Subject.sessions),
                                   selectinload(Subject.site)).order_by(Subject.id.desc())
    if q.strip():
        stmt = stmt.where(Subject.code.like(f"%{q.strip().upper()}%"))
    return render(request, "subjects/index.html", {"pg": paginate(db, stmt, page, 30), "q": q}, user=user)


def _show(request: Request, db: Session, user: User, subject: Subject, errors=None, old=None, status=200):
    return render(request, "subjects/show.html", {
        "sub": subject, "consensus": subject.label_consensus(), "errors": errors or {}, "old": old or {},
        "today": date.today().isoformat(),
    }, status_code=status, user=user)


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
