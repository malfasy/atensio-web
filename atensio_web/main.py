"""Aplikasi FastAPI Atensio. Jalankan: uvicorn atensio_web.main:app --reload"""
from __future__ import annotations

from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from . import __version__
from .config import config
from .routes import auth, screening, sessions, settings, subjects
from .routes.common import ValidationFailed
from .security import CsrfFailed, Forbidden, LoginRequired, optional_user, wants_json
from .services import EXTRACTOR_VERSION
from .templating import STATIC, render


def create_app() -> FastAPI:
    app = FastAPI(title="Atensio", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(SessionMiddleware, secret_key=config.secret_key, session_cookie="atensio_session",
                       max_age=config.session_hours * 3600, same_site="lax", https_only=config.https_only)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("Permissions-Policy", "camera=(self), microphone=()")
        if config.https_only:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return resp

    for r in (auth.router, screening.router, sessions.router, subjects.router, settings.router):
        app.include_router(r)

    @app.get("/", include_in_schema=False)
    def root():
        return RedirectResponse("/screening", status_code=302)

    @app.get("/health", include_in_schema=False)
    def health():
        return {"status": "ok", "app_version": __version__, "extractor_version": EXTRACTOR_VERSION}

    # Berkas statis di akar URL, sama seperti public/ (WebGazer memuat ./mediapipe/...).
    for d in ("js", "css", "assets", "mediapipe"):
        app.mount(f"/{d}", StaticFiles(directory=STATIC / d), name=f"static_{d}")
    # Video stimulus: di luar static/ supaya bisa diganti tanpa menyentuh kode.
    config.stimulus_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/stimulus", StaticFiles(directory=config.stimulus_dir), name="stimulus")

    @app.get("/favicon.png", include_in_schema=False)
    @app.get("/robots.txt", include_in_schema=False)
    def root_files(request: Request):
        from fastapi.responses import FileResponse
        return FileResponse(STATIC / request.url.path.lstrip("/"))

    # ------------------------------------------------------------ penanganan error
    @app.exception_handler(LoginRequired)
    async def _login_required(request: Request, exc: LoginRequired):
        if wants_json(request):
            return JSONResponse({"message": "Sesi login berakhir. Silakan login lagi."}, status_code=401)
        return RedirectResponse(f"/login?next={quote(str(request.url.path))}", status_code=303)

    @app.exception_handler(CsrfFailed)
    async def _csrf(request: Request, exc: CsrfFailed):
        msg = "Sesi halaman kedaluwarsa. Muat ulang halaman lalu coba lagi."
        if wants_json(request) or request.headers.get("x-csrf-token") is not None:
            return JSONResponse({"message": msg}, status_code=419)
        return render(request, "error.html", {"code": 419, "message": msg}, status_code=419)

    @app.exception_handler(Forbidden)
    async def _forbidden(request: Request, exc: Forbidden):
        if wants_json(request):
            return JSONResponse({"message": exc.message}, status_code=403)
        return render(request, "error.html", {"code": 403, "message": exc.message}, status_code=403,
                      user=_user(request))

    @app.exception_handler(ValidationFailed)
    async def _validation(request: Request, exc: ValidationFailed):
        first = next(iter(exc.errors.values()), "Data tidak valid.")
        return JSONResponse({"message": first, "errors": {k: [v] for k, v in exc.errors.items()}}, status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        msg = exc.detail if isinstance(exc.detail, str) else "Terjadi kesalahan."
        if exc.status_code == 404 and msg == "Not Found":
            msg = "Halaman tidak ditemukan."
        if wants_json(request) or request.method != "GET":
            return JSONResponse({"message": msg}, status_code=exc.status_code)
        return render(request, "error.html", {"code": exc.status_code, "message": msg},
                      status_code=exc.status_code, user=_user(request))

    return app


def _user(request: Request):
    from .db import SessionLocal
    db = SessionLocal()
    try:
        u = optional_user(request, db)
        if u is not None:
            _ = u.site  # muat relasi sebelum sesi DB ditutup
        return u
    finally:
        db.close()


app = create_app()
