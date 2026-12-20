from __future__ import annotations

from sqlalchemy import select

from atensio_web.db import SessionLocal
from atensio_web.models import ScreeningSession, Subject, SubjectLabel, User
from atensio_web.protocol import get_settings
from conftest import Browser


def test_guest_redirect_and_login(make_user):
    b = Browser()
    r = b.get("/screening", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login")
    r = b.get("/sesi", headers={"Accept": "application/json"})
    assert r.status_code == 401
    make_user("op@contoh.id")
    assert b.login("OP@contoh.id", "salah").status_code == 422
    r = b.login("OP@contoh.id")
    assert r.status_code == 303 and r.headers["location"] == "/screening"


def test_inactive_user_cannot_login(make_user):
    make_user("mati@contoh.id")
    with SessionLocal() as db:
        db.scalar(select(User).where(User.email == "mati@contoh.id")).active = False
        db.commit()
    assert Browser().login("mati@contoh.id").status_code == 422


def test_login_throttle(make_user):
    make_user("op@contoh.id")
    b = Browser()
    codes = [b.login("op@contoh.id", "salah").status_code for _ in range(11)]
    assert codes[-1] == 429


def test_operator_cannot_open_researcher_pages(operator):
    with SessionLocal() as db:
        db.add(Subject(sex="L", code="ATS-0001"))
        db.commit()
    assert operator.get("/subjek").status_code == 403
    assert operator.get("/subjek/ATS-0001").status_code == 403
    assert operator.form("/pengaturan", {}).status_code == 403
    html = operator.get("/pengaturan").text
    assert "Simpan pengaturan" not in html and "Mode developer" not in html


def test_labels_majority(researcher):
    with SessionLocal() as db:
        db.add(Subject(sex="P", code="ATS-0001"))
        db.commit()
    url = "/subjek/ATS-0001/label"
    assert researcher.form(url, {"rater_name": "dr. A", "label": "asd", "basis": "diagnosis_klinis"}).status_code == 303
    researcher.form(url, {"rater_name": "dr. B", "label": "td", "basis": "instrumen_baku"})
    with SessionLocal() as db:
        assert db.scalar(select(Subject)).label_consensus()["label"] is None
    researcher.form(url, {"rater_name": "dr.  C", "label": "asd", "basis": "replay_gaze"})
    with SessionLocal() as db:
        c = db.scalar(select(Subject)).label_consensus()
        assert (c["label"], c["asd"], c["td"], c["raters"]) == ("asd", 2, 1, 3)
    researcher.form(url, {"rater_name": "dr. B", "label": "asd", "basis": "instrumen_baku"})
    with SessionLocal() as db:
        labels = db.scalars(select(SubjectLabel)).all()
        assert len(labels) == 3 and {l.rater_name for l in labels} == {"dr. A", "dr. B", "dr. C"}
    html = researcher.get("/subjek/ATS-0001").text
    assert "Mayoritas: ASD (3/3)" in html and "incorporation bias" in html
    r = researcher.form(url, {"rater_name": "dr. D", "label": "mungkin", "basis": "observasi"})
    assert r.status_code == 422 and "Label tidak dikenal" in r.text
    lid = labels[0].id
    assert researcher.form(f"/subjek/ATS-0001/label/{lid}/hapus", {}).status_code == 303
    with SessionLocal() as db:
        assert len(db.scalars(select(SubjectLabel)).all()) == 2


def test_settings_apply_to_new_sessions_only(researcher):
    old = researcher.api("POST", "/screening/sesi", json={"subject_mode": "baru", "sex": "L", "age_years": 8}).json()
    from atensio_web.protocol import DEFAULTS
    values = {**{k: str(v) for k, v in DEFAULTS.items()}, "calibration_threshold_px": "120"}
    assert researcher.form("/pengaturan", values).status_code == 303
    with SessionLocal() as db:
        assert get_settings(db)["calibration_threshold_px"] == 120
    new = researcher.api("POST", "/screening/sesi", json={"subject_mode": "baru", "sex": "L", "age_years": 8}).json()
    assert old["calibration"]["threshold_px"] == 180 and new["calibration"]["threshold_px"] == 120
    body = {"attempt": 1, "error_px": 150, "valid_points": 5, "total_points": 5}
    assert researcher.api("POST", new["urls"]["calibration"], json=body).json()["pass"] is False
    assert researcher.api("POST", old["urls"]["calibration"], json=body).json()["pass"] is True
    r = researcher.form("/pengaturan", {**values, "calibration_threshold_px": "5"})
    assert r.status_code == 422 and "antara 40 dan 400" in r.text
    html = researcher.get("/pengaturan").text
    assert "2 percobaan kalibrasi" in html


def test_exclusion_keeps_data(researcher):
    with SessionLocal() as db:
        sub = Subject(sex="L", code="ATS-0001")
        db.add(sub)
        db.flush()
        s = ScreeningSession(subject_id=sub.id, session_no=1, age_years=4, age_group="balita",
                             calibration_threshold_px=180, calibration_max_attempts=3)
        db.add(s)
        db.commit()
        uuid = s.uuid
    url = f"/sesi/{uuid}/eksklusi"
    researcher.form(url, {"excluded": "1"})
    with SessionLocal() as db:
        assert db.scalar(select(ScreeningSession)).excluded is False
    researcher.form(url, {"excluded": "1", "exclusion_reason": "anak tertidur"})
    with SessionLocal() as db:
        assert db.scalar(select(ScreeningSession)).excluded is True


def test_cli_user():
    from atensio_web.__main__ import main
    assert main(["user", "Psi@Contoh.id", "--role", "peneliti", "--site", "rsud", "--password", "rahasia-123"]) == 0
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == "psi@contoh.id"))
        assert u.is_researcher and u.site.code == "RSUD"
    assert main(["user", "x@contoh.id", "--password", "pendek"]) == 1


def test_health_and_pages_render(researcher):
    assert researcher.get("/health").json()["status"] == "ok"
    for path in ("/screening", "/sesi", "/subjek", "/pengaturan"):
        assert researcher.get(path).status_code == 200, path
    assert researcher.get("/sesi/tidak-ada/hasil").status_code == 404
