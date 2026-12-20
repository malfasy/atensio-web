"""Jinja2: helper url(), asset(), format tanggal/angka, dan konteks bersama."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.templating import Jinja2Templates

from . import protocol
from .config import config
from .models import ScreeningSession, Subject
from .security import csrf_token, pop_flashes

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
templates = Jinja2Templates(directory=str(HERE / "templates"))
TZ = ZoneInfo(config.timezone)


def local_dt(dt: datetime | None, fmt: str = "%d/%m/%Y %H:%M") -> str:
    if dt is None:
        return "—"
    if dt.tzinfo is None:          # SQLite mengembalikan waktu tanpa zona -> UTC
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(TZ).strftime(fmt)


def asset(path: str) -> str:
    f = STATIC / path
    v = int(f.stat().st_mtime) if f.exists() else 0
    return f"/{path}?v={v}"


def rule_text(rule: str) -> str:
    return (rule or "").replace("<=", "≤").replace(">=", "≥")


def num0(v) -> str:
    try:
        return str(round(float(v)))
    except (TypeError, ValueError):
        return "—"


templates.env.globals.update(
    asset=asset, protocol=protocol, Subject=Subject, ScreeningSession=ScreeningSession,
)
templates.env.filters.update(local_dt=local_dt, rule_text=rule_text, num0=num0)


def url(request: Request, name: str, query: dict | None = None, **params) -> str:
    path = str(request.app.url_path_for(name, **{k: str(v) for k, v in params.items()}))
    q = {k: v for k, v in (query or {}).items() if v not in (None, "")}
    return path + ("?" + urlencode(q) if q else "")


def render(request: Request, name: str, ctx: dict | None = None, status_code: int = 200, user=None):
    base = {
        "request": request,
        "user": user,
        "csrf": csrf_token(request),
        "flashes": pop_flashes(request),
        "errors": {},
        "old": {},
        "url": lambda n, query=None, **p: url(request, n, query, **p),
        "nav": request.scope.get("route").name if request.scope.get("route") else "",
    }
    base.update(ctx or {})
    return templates.TemplateResponse(request, name, base, status_code=status_code)
