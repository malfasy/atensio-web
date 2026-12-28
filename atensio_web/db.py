from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import config


class Base(DeclarativeBase):
    pass


def make_engine(url: str):
    if url.startswith("postgresql+psycopg"):
        try:
            import psycopg  # noqa: F401
        except ImportError as e:
            raise RuntimeError("Driver PostgreSQL belum terpasang. Jalankan: "
                               "python -m pip install -r requirements-cloud.txt") from e
    kwargs: dict = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _fk_on(dbapi_conn, _):   # SQLite: aktifkan foreign key
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()
    return engine


def enable_rls(conn) -> list[str]:
    """PostgreSQL: aktifkan Row Level Security di semua tabel skema aktif yang belum.

    Tanpa policy, RLS menolak semua akses peran non-pemilik (mis. anon/authenticated di
    Data API Supabase), sedangkan aplikasi terhubung sebagai pemilik tabel sehingga tetap
    bisa membaca/menulis. Idempoten; dipanggil migrasi 0002 dan `init-db` (tabel baru)."""
    if conn.dialect.name != "postgresql":
        return []
    rows = conn.execute(text(
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') AND NOT c.relrowsecurity "
        "AND pg_get_userbyid(c.relowner) = current_user")).scalars().all()
    for name in rows:
        conn.execute(text(f'ALTER TABLE "{name}" ENABLE ROW LEVEL SECURITY'))
    return list(rows)


engine = make_engine(config.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
