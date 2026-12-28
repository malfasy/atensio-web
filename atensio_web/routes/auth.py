from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..security import (csrf_token, current_user, login_throttle, login_user, logout_user, optional_user,
                        verify_csrf, verify_password)
from ..templating import render

router = APIRouter()


@router.get("/login", name="login")
def login_form(request: Request, user=Depends(optional_user)):
    if user:
        return RedirectResponse("/screening", status_code=303)
    return render(request, "auth/login.html")


@router.post("/login", name="login_post", dependencies=[Depends(verify_csrf)])
async def login(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    email = str(form.get("email", "")).strip().lower()
    password = str(form.get("password", ""))
    ip = request.client.host if request.client else "-"
    if not login_throttle.hit(f"{ip}|{email}"):
        return render(request, "auth/login.html", {"error": "Terlalu banyak percobaan. Tunggu 1 menit.",
                                                   "old": {"email": email}}, status_code=429)
    user = db.scalar(select(User).where(func.lower(User.email) == email))
    if not user or not user.active or not verify_password(password, user.password_hash):
        return render(request, "auth/login.html", {"error": "Email atau kata sandi salah.",
                                                   "old": {"email": email}}, status_code=422)
    login_user(request, user)
    nxt = request.query_params.get("next") or "/screening"
    if not nxt.startswith("/") or nxt.startswith("//"):
        nxt = "/screening"
    return RedirectResponse(nxt, status_code=303)


@router.get("/csrf", name="csrf_refresh")
def csrf_refresh(request: Request, user=Depends(current_user)):
    """Token CSRF sesi login saat ini. Dipakai app.js setelah login ulang di tab lain,
    supaya rekaman yang masih di halaman bisa dikirim tanpa memuat ulang (data hilang).
    Hanya bisa dibaca dari situs ini sendiri (tanpa CORS)."""
    return JSONResponse({"csrf": csrf_token(request)}, headers={"Cache-Control": "no-store"})


@router.post("/logout", name="logout", dependencies=[Depends(verify_csrf)])
def logout(request: Request):
    logout_user(request)
    return RedirectResponse("/login", status_code=303)
