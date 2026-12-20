"""Fungsi yang dipakai CLI dan tes."""
from __future__ import annotations

from .__main__ import upsert_user


def create_user(email: str, role: str, password: str, name: str | None = None, site: str | None = None):
    return upsert_user(email, role, password, name, site)
