"""Login (cookie sesi bertanda tangan), peran, CSRF, dan pesan flash."""
from __future__ import annotations

import hmac
import secrets
import time
from collections import defaultdict, deque

import bcrypt
from fastapi import Depends, Request
from sqlalchemy.orm import Session

from .db import get_db
from .models import User


# ---------------------------------------------------------------- kata sandi
def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode("utf-8"), bcrypt.gensalt()).decode()


def verify_password(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode("utf-8"), hashed.encode("utf-8"))
    except ValueError:
        return False


# ---------------------------------------------------------------- pengecualian
class LoginRequired(Exception):
    """Belum login: halaman -> redirect ke /login; API -> 401 JSON."""


class Forbidden(Exception):
    def __init__(self, message: str = "Tidak diizinkan."):
        self.message = message


class CsrfFailed(Exception):
    """Token CSRF salah/kedaluwarsa -> 419 (ditangani app.js)."""


def wants_json(request: Request) -> bool:
    return "application/json" in request.headers.get("accept", "") or request.url.path.startswith("/api/")


# ---------------------------------------------------------------- pengguna
def login_user(request: Request, user: User) -> None:
    request.session.clear()
    request.session["uid"] = user.id
    request.session["csrf"] = secrets.token_urlsafe(32)
    request.session["at"] = int(time.time())


def logout_user(request: Request) -> None:
    request.session.clear()


def optional_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    uid = request.session.get("uid")
    if not uid:
        return None
    user = db.get(User, uid)
    if user is None or not user.active:
        request.session.clear()
        return None
    return user


def current_user(user: User | None = Depends(optional_user)) -> User:
    if user is None:
        raise LoginRequired()
    return user


def researcher(user: User = Depends(current_user)) -> User:
    if not user.is_researcher:
        raise Forbidden("Halaman ini hanya untuk peran: peneliti.")
    return user


# ---------------------------------------------------------------- CSRF
def csrf_token(request: Request) -> str:
    tok = request.session.get("csrf")
    if not tok:
        tok = request.session["csrf"] = secrets.token_urlsafe(32)
    return tok


async def verify_csrf(request: Request) -> None:
    """Untuk POST/PATCH/PUT/DELETE: header X-CSRF-TOKEN (fetch) atau field _token (form)."""
    expected = request.session.get("csrf")
    sent = request.headers.get("x-csrf-token")
    if not sent and "form" in request.headers.get("content-type", ""):
        sent = (await request.form()).get("_token")
    if not expected or not sent or not hmac.compare_digest(str(sent), str(expected)):
        raise CsrfFailed()


# ---------------------------------------------------------------- flash
def flash(request: Request, kind: str, message: str) -> None:
    request.session.setdefault("_flash", []).append([kind, message])


def pop_flashes(request: Request) -> list[list[str]]:
    return request.session.pop("_flash", [])


# ---------------------------------------------------------------- batas percobaan login
class LoginThrottle:
    """Maks. 10 percobaan per menit per (IP, email). Di memori; cukup untuk satu proses."""

    def __init__(self, limit: int = 10, window_s: int = 60):
        self.limit, self.window = limit, window_s
        self.hits: dict[str, deque] = defaultdict(deque)

    def hit(self, key: str) -> bool:
        now = time.monotonic()
        q = self.hits[key]
        while q and now - q[0] > self.window:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        return True


login_throttle = LoginThrottle()
