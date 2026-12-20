"""Tes memakai SQLite sementara, atau PostgreSQL bila TEST_DATABASE_URL diisi, mis.
TEST_DATABASE_URL=postgresql://postgres@localhost:5432/atensio_test pytest"""
from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "analysis"))
_tmp = Path(tempfile.mkdtemp()) / "test.db"
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{_tmp}"
os.environ["APP_ENV"] = "testing"
os.environ["SECRET_KEY"] = "kunci-tes"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from atensio_web.cli_helpers import create_user  # noqa: E402
from atensio_web.db import Base, engine  # noqa: E402
from atensio_web.main import app  # noqa: E402
from atensio_web.security import login_throttle  # noqa: E402

FIXTURE = (ROOT / "tests" / "fixtures" / "rekaman_contoh.csv").read_text()


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    login_throttle.hits.clear()
    yield


class Browser:
    """TestClient + login + token CSRF, meniru browser."""

    def __init__(self):
        self.c = TestClient(app)

    def token(self) -> str:
        html = self.c.get("/login" if not self.logged_in else "/pengaturan").text
        return re.search(r'name="_token" value="([^"]+)"', html).group(1)

    logged_in = False

    def login(self, email: str, password: str = "rahasia-123"):
        r = self.c.post("/login", data={"email": email, "password": password, "_token": self.token()},
                        follow_redirects=False)
        self.logged_in = r.status_code == 303
        return r

    def api(self, method: str, url: str, json=None, files=None, token: str | None = None):
        headers = {"Accept": "application/json", "X-CSRF-TOKEN": token or self.token()}
        return self.c.request(method, url, json=json, files=files, headers=headers)

    def form(self, url: str, data: dict, follow=False):
        return self.c.post(url, data={**data, "_token": self.token()}, follow_redirects=follow)

    def get(self, url: str, **kw):
        return self.c.get(url, **kw)


@pytest.fixture
def make_user():
    def _make(email: str, role: str = "operator", site: str | None = "ITS", name: str | None = None):
        return create_user(email, role, "rahasia-123", name, site)
    return _make


@pytest.fixture
def operator(make_user):
    make_user("op@contoh.id", name="Operator Tes")
    b = Browser()
    assert b.login("op@contoh.id").status_code == 303
    return b


@pytest.fixture
def researcher(make_user):
    make_user("psi@contoh.id", role="peneliti")
    b = Browser()
    assert b.login("psi@contoh.id").status_code == 303
    return b


def fixture_csv(code: str, uuid: str, replace: dict | None = None) -> str:
    csv = FIXTURE.replace("__KODE__", code).replace("__SESI__", uuid)
    for a, b in (replace or {}).items():
        csv = csv.replace(a, b)
    return csv
