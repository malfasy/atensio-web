"""Perintah administrasi Atensio.

  python -m atensio_web init-db                 buat/perbarui tabel (alembic upgrade head) + RLS
  python -m atensio_web user EMAIL --role peneliti --site ITS [--name ...] [--password ...]
  python -m atensio_web demo                    akun demo (database SQLite lokal saja)
  python -m atensio_web extract --failed | --all | UUID ...
  python -m atensio_web export [--out FILE.zip] [--tanpa-rekaman]
  python -m atensio_web samples --all | UUID ...   isi tabel gaze_samples dari CSV tersimpan
"""
from __future__ import annotations

import argparse
import getpass
import re
import sys
from datetime import datetime

from sqlalchemy import func, or_, select

from .config import BASE_DIR, config
from .db import SessionLocal, enable_rls, engine
from .models import ScreeningSession, Site, User
from .security import hash_password


def init_db() -> int:
    from alembic import command
    from alembic.config import Config as AlembicConfig
    cfg = AlembicConfig(str(BASE_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BASE_DIR / "migrations"))
    command.upgrade(cfg, "head")
    print("Database siap (alembic upgrade head).")
    # Tabel yang ditambah migrasi berikutnya juga harus tertutup dari REST API otomatis.
    with engine.begin() as conn:
        added = enable_rls(conn)
    if added:
        print("Row Level Security diaktifkan untuk: " + ", ".join(added))
    return 0


def upsert_user(email: str, role: str, password: str, name: str | None = None, site: str | None = None) -> User:
    email = email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise ValueError("Email tidak valid.")
    if role not in User.ROLES:
        raise ValueError(f"Peran harus salah satu dari: {', '.join(User.ROLES)}.")
    if len(password) < 8:
        raise ValueError("Kata sandi minimal 8 karakter.")
    with SessionLocal() as db:
        site_id = None
        if site:
            code = site.strip().upper()
            s = db.scalar(select(Site).where(Site.code == code))
            if s is None:
                s = Site(code=code, name=code)
                db.add(s)
                db.flush()
            site_id = s.id
        u = db.scalar(select(User).where(func.lower(User.email) == email))
        if u is None:
            u = User(email=email, name=name or email.split("@")[0], role=role, password_hash="")
            db.add(u)
        u.role, u.active, u.password_hash = role, True, hash_password(password)
        if name:
            u.name = name
        if site_id:
            u.site_id = site_id
        db.commit()
        db.refresh(u)
        return u


def extract(uuids: list[str], failed: bool, all_: bool) -> int:
    from .services import extract_session
    with SessionLocal() as db:
        stmt = select(ScreeningSession).where(ScreeningSession.status == ScreeningSession.RECORDED).order_by(
            ScreeningSession.id)
        if uuids:
            stmt = stmt.where(ScreeningSession.uuid.in_(uuids))
        elif failed:
            stmt = stmt.where(or_(ScreeningSession.extraction_status.is_(None),
                                  ScreeningSession.extraction_status != ScreeningSession.EXTRACTION_DONE))
        elif not all_:
            print("Sebutkan UUID sesi, atau pakai --all / --failed.", file=sys.stderr)
            return 2
        ok = bad = 0
        for s in db.scalars(stmt).all():
            res = extract_session(db, s)
            label = f"{s.subject.code} sesi {s.session_no}"
            if res:
                ok += 1
                print(f"  ✓ {label}: QC {'lolos' if res.qc_pass else 'tidak lolos'}")
            else:
                bad += 1
                print(f"  ✗ {label}: {s.extraction_error}")
        print(f"Selesai: {ok} berhasil, {bad} gagal.")
        return 1 if bad else 0


def export(out: str | None, include_raw: bool) -> int:
    from .export import write_export
    out = out or f"atensio_dataset_{datetime.now():%Y%m%d_%H%M}.zip"
    with SessionLocal() as db:
        n = write_export(db, out, include_raw=include_raw)
    print(f"Ekspor selesai: {out} ({n['sessions']} sesi, {n['recordings']} rekaman mentah, "
          f"{n['attempts']} percobaan kalibrasi, {n['labels']} label).")
    return 0


def samples(uuids: list[str], all_: bool) -> int:
    from .services import fill_gaze_samples
    if not uuids and not all_:
        print("Sebutkan UUID sesi, atau pakai --all.", file=sys.stderr)
        return 2
    with SessionLocal() as db:
        stmt = select(ScreeningSession).where(ScreeningSession.status == ScreeningSession.RECORDED).order_by(
            ScreeningSession.id)
        if uuids:
            stmt = stmt.where(ScreeningSession.uuid.in_(uuids))
        total = 0
        for s in db.scalars(stmt).all():
            total += fill_gaze_samples(db, s)
            db.expunge_all()   # lepas CSV mentah dari memori sebelum sesi berikutnya
        print(f"gaze_samples terisi: {total} baris.")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m atensio_web")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-db", help="buat/perbarui tabel")
    u = sub.add_parser("user", help="buat atau ubah akun")
    u.add_argument("email")
    u.add_argument("--role", default="operator", choices=User.ROLES)
    u.add_argument("--name")
    u.add_argument("--site", help="kode site, mis. ITS (dibuat bila belum ada)")
    u.add_argument("--password", help="kosongkan untuk ditanya")
    sub.add_parser("demo", help="akun demo untuk lokal")
    e = sub.add_parser("extract", help="hitung (ulang) biomarker + QC")
    e.add_argument("uuid", nargs="*")
    e.add_argument("--failed", action="store_true")
    e.add_argument("--all", action="store_true")
    x = sub.add_parser("export", help="ekspor dataset + CSV mentah ke ZIP (analisis/cadangan)")
    x.add_argument("--out", help="nama file ZIP (default atensio_dataset_TANGGAL.zip)")
    x.add_argument("--tanpa-rekaman", action="store_true", help="tanpa CSV mentah (hanya tabel)")
    g = sub.add_parser("samples", help="isi tabel gaze_samples dari CSV tersimpan")
    g.add_argument("uuid", nargs="*")
    g.add_argument("--all", action="store_true")
    a = ap.parse_args(argv)

    if a.cmd == "init-db":
        return init_db()
    if a.cmd == "user":
        pw = a.password or getpass.getpass("Kata sandi (min. 8 karakter): ")
        try:
            usr = upsert_user(a.email, a.role, pw, a.name, a.site)
        except ValueError as err:
            print(err, file=sys.stderr)
            return 1
        print(f"Akun {usr.email} ({usr.role_label}) siap.")
        return 0
    if a.cmd == "demo":
        # Sandi demo tertulis di README: jangan pernah sampai ke database bersama/cloud,
        # walaupun APP_ENV di .env lupa diganti dari "local".
        if not config.is_local or not config.is_sqlite:
            print("Akun demo hanya untuk APP_ENV=local DAN database SQLite lokal "
                  "(DATABASE_URL kosong). Untuk database cloud buat akun sungguhan: "
                  "python -m atensio_web user EMAIL --role ...", file=sys.stderr)
            return 1
        upsert_user("operator@atensio.test", "operator", "atensio-demo", "Operator Demo", "ITS")
        upsert_user("peneliti@atensio.test", "peneliti", "atensio-demo", "Peneliti Demo", "ITS")
        print("Akun demo: operator@atensio.test / peneliti@atensio.test, sandi atensio-demo")
        return 0
    if a.cmd == "extract":
        return extract(a.uuid, a.failed, a.all)
    if a.cmd == "export":
        return export(a.out, not a.tanpa_rekaman)
    if a.cmd == "samples":
        return samples(a.uuid, a.all)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
