"""Alembic: URL database diambil dari DATABASE_URL (.env), sama dengan aplikasi."""
from logging.config import fileConfig

from alembic import context

from atensio_web.config import config as app_config
from atensio_web.db import Base, make_engine
from atensio_web import models  # noqa: F401  (mendaftarkan tabel)

cfg = context.config
if cfg.config_file_name is not None and cfg.attributes.get("configure_logger", True):
    fileConfig(cfg.config_file_name, disable_existing_loggers=False)
target_metadata = Base.metadata


def run_offline() -> None:
    context.configure(url=app_config.database_url, target_metadata=target_metadata, literal_binds=True,
                      render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()


def run_online() -> None:
    connectable = cfg.attributes.get("connection") or make_engine(app_config.database_url)
    if hasattr(connectable, "connect"):
        with connectable.connect() as connection:
            context.configure(connection=connection, target_metadata=target_metadata, render_as_batch=True)
            with context.begin_transaction():
                context.run_migrations()
    else:
        context.configure(connection=connectable, target_metadata=target_metadata, render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_offline()
else:
    run_online()
