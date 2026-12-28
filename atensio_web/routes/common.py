from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..models import ScreeningSession, Subject, User


class ValidationFailed(Exception):
    """422 dengan format: {"message": ..., "errors": {field: [pesan]}}."""

    def __init__(self, errors: dict[str, str]):
        self.errors = errors


async def read_json(request: Request, optional: bool = False) -> dict:
    """Isi JSON sebagai dict. Body rusak/bukan objek -> 422 (bukan 500)."""
    raw = await request.body()
    if not raw.strip():
        if optional:
            return {}
        raise ValidationFailed({"body": "Data kosong."})
    try:
        data = json.loads(raw)
    except ValueError:
        raise ValidationFailed({"body": "Data harus berformat JSON."}) from None
    if not isinstance(data, dict):
        raise ValidationFailed({"body": "Data harus berupa objek JSON."})
    return data


# ---------------------------------------------------------------- cakupan akses
# Peneliti: semua lokasi. Operator: sesi/subjek di lokasinya (site) sendiri; operator tanpa
# site: hanya sesi yang ia jalankan / subjek yang ia daftarkan. Mengubah sesi tetap hanya
# untuk operator yang menjalankannya (authorize_session).
def scope_sessions(stmt, user: User):
    if user.is_researcher:
        return stmt
    if user.site_id is not None:
        return stmt.where(ScreeningSession.site_id == user.site_id)
    return stmt.where(ScreeningSession.operator_id == user.id)


def scope_subjects(stmt, user: User):
    if user.is_researcher:
        return stmt
    if user.site_id is not None:
        return stmt.where(Subject.site_id == user.site_id)
    return stmt.where(Subject.created_by == user.id)


def can_view_session(user: User, s: ScreeningSession) -> bool:
    if user.is_researcher or s.operator_id == user.id:
        return True
    return user.site_id is not None and s.site_id == user.site_id


def authorize_view(user: User, s: ScreeningSession) -> None:
    require(can_view_session(user, s), 403, "Sesi ini dari lokasi lain.")


def require(cond: bool, status: int, message: str) -> None:
    if not cond:
        raise HTTPException(status_code=status, detail=message)


def as_int(data: dict, key: str, errors: dict, label: str, lo: int | None = None, hi: int | None = None,
           required: bool = True, msg_range: str | None = None) -> int | None:
    v = data.get(key)
    if v is None or v == "":
        if required:
            errors[key] = f"{label} wajib diisi."
        return None
    try:
        f = float(v)
        if f != int(f):
            raise ValueError
        i = int(f)
    except (TypeError, ValueError):
        errors[key] = f"{label} harus bilangan bulat."
        return None
    if (lo is not None and i < lo) or (hi is not None and i > hi):
        errors[key] = msg_range or f"{label} harus antara {lo} dan {hi}."
        return None
    return i


def as_float(data: dict, key: str, errors: dict, label: str, lo: float | None = None,
             hi: float | None = None) -> float | None:
    v = data.get(key)
    if v is None or v == "":
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        errors[key] = f"{label} harus angka."
        return None
    if f != f or (lo is not None and f < lo) or (hi is not None and f > hi):
        errors[key] = f"{label} di luar rentang."
        return None
    return f


def as_str(data: dict, key: str, max_len: int) -> str | None:
    v = data.get(key)
    if v is None:
        return None
    s = str(v).strip()
    return s[:max_len] if s else None


def load_session(db: Session, uuid: str) -> ScreeningSession:
    s = db.scalar(select(ScreeningSession).where(ScreeningSession.uuid == uuid).options(
        selectinload(ScreeningSession.subject), selectinload(ScreeningSession.results),
        selectinload(ScreeningSession.operator), selectinload(ScreeningSession.site)))
    require(s is not None, 404, "Sesi tidak ditemukan.")
    return s


def load_subject(db: Session, code: str) -> Subject:
    sub = db.scalar(select(Subject).where(Subject.code == code.upper()))
    require(sub is not None, 404, "Subjek tidak ditemukan.")
    return sub


def authorize_session(user: User, s: ScreeningSession) -> None:
    require(user.is_researcher or s.operator_id == user.id, 403, "Sesi ini milik operator lain.")


def jsonable(d: Any) -> Any:
    return d
