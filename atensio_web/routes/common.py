from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..models import ScreeningSession, Subject, User


class ValidationFailed(Exception):
    """422 dengan format: {"message": ..., "errors": {field: [pesan]}}."""

    def __init__(self, errors: dict[str, str]):
        self.errors = errors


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
