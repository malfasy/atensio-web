"""Perbaikan audit 2026-12-24: cakupan akses per lokasi, kalibrasi/unggah idempoten,
JSON rusak, token CSRF baru, guard akun demo, ekspor dataset, hapus data subjek."""
from __future__ import annotations

import csv
import hashlib
import io
import zipfile

from sqlalchemy import func, select

from atensio_web.db import SessionLocal
from atensio_web.models import (BiomarkerResult, GazeSample, ScreeningSession, SessionRecording, Subject,
                                SubjectDeletion, SubjectLabel)
from conftest import Browser
from test_flow import attempt, db_session, new_session, upload


def login(make_user, email: str, **kw) -> Browser:
    make_user(email, **kw)
    b = Browser()
    assert b.login(email).status_code == 303
    return b


def recorded(b: Browser, **data) -> dict:
    res = new_session(b, **data)
    assert attempt(b, res, 92).json()["pass"] is True
    assert upload(b, res).status_code == 200
    return res


# ---------------------------------------------------------------- cakupan akses
def test_operator_sees_only_own_site(operator, make_user):
    res = recorded(operator)                                    # operator di ITS
    uuid, code = res["session"]["uuid"], res["subject"]["code"]
    same_site = login(make_user, "rekan@contoh.id")             # ITS juga
    far = login(make_user, "jauh@contoh.id", site="LAWANG")
    no_site = login(make_user, "lepas@contoh.id", site=None)

    pages = [f"/sesi/{uuid}/replay", f"/sesi/{uuid}/hasil", f"/sesi/{uuid}/rekaman.csv"]
    for path in pages:
        assert same_site.get(path).status_code == 200, path
        assert far.get(path).status_code == 403, path
        assert no_site.get(path).status_code == 403, path
    assert code in same_site.get("/sesi").text
    assert code not in far.get("/sesi").text and "di lokasi Anda" in far.get("/sesi").text
    # Rekan satu lokasi boleh melihat, tetapi tidak mengubah sesi orang lain.
    assert same_site.api("PATCH", res["urls"]["update"], json={"age_years": 5}).status_code == 403

    # Cari subjek dan "anak lama" juga terbatas lokasi.
    assert [s["code"] for s in same_site.get(f"/subjek/cari?q={code}").json()["data"]] == [code]
    assert far.get(f"/subjek/cari?q={code}").json()["data"] == []
    r = far.api("POST", "/screening/sesi", json={"subject_mode": "lama", "subject_code": code, "age_years": 4})
    assert r.status_code == 422 and "subject_code" in r.json()["errors"]

    # Operator tanpa lokasi: hanya sesi/subjek miliknya sendiri.
    mine = new_session(no_site)
    assert no_site.get(f"/sesi/{mine['session']['uuid']}/hasil").status_code == 200
    assert [s["code"] for s in no_site.get("/subjek/cari").json()["data"]] == [mine["subject"]["code"]]


def test_researcher_sees_all_sites(operator, make_user, researcher):
    far = login(make_user, "jauh@contoh.id", site="LAWANG")
    a, b = recorded(operator), recorded(far)
    html = researcher.get("/sesi").text
    assert a["subject"]["code"] in html and b["subject"]["code"] in html
    assert researcher.get(f"/sesi/{b['session']['uuid']}/replay").status_code == 200


# ---------------------------------------------------------------- kalibrasi
def test_calibration_resend_does_not_use_an_attempt(operator):
    res = new_session(operator)
    body = {"attempt": 1, "error_px": 250, "valid_points": 5, "total_points": 5, "client_attempt_id": "k-1"}
    first = operator.api("POST", res["urls"]["calibration"], json=body).json()
    again = operator.api("POST", res["urls"]["calibration"], json=body).json()
    assert first == again and first["attempt"] == 1 and first["outcome"] == "ulang"
    assert len(db_session(res["session"]["uuid"]).calibration_attempts) == 1

    for i, err in ((2, 260), (3, 270)):
        j = operator.api("POST", res["urls"]["calibration"],
                         json={**body, "attempt": i, "error_px": err, "client_attempt_id": f"k-{i}"}).json()
    assert j["stop"] is True and j["status"] == "gagal_kalibrasi"
    # Kiriman ulang percobaan terakhir setelah sesi dihentikan: tetap dijawab, bukan 409.
    r = operator.api("POST", res["urls"]["calibration"], json={**body, "attempt": 3, "error_px": 270,
                                                               "client_attempt_id": "k-3"})
    assert r.status_code == 200 and r.json()["outcome"] == "dihentikan"
    # Percobaan baru (id lain) tetap ditolak.
    r = operator.api("POST", res["urls"]["calibration"], json={**body, "client_attempt_id": "k-4"})
    assert r.status_code == 409


def test_upload_needs_last_attempt_passed(operator):
    res = new_session(operator)
    assert attempt(operator, res, 92).json()["pass"] is True
    assert attempt(operator, res, 240).json()["pass"] is False   # kalibrasi diulang, gagal
    s = db_session(res["session"]["uuid"])
    assert s.has_passed_calibration and not s.calibration_ready and s.calibration_error_px is None
    r = upload(operator, res)
    assert r.status_code == 422 and "Kalibrasi terakhir" in r.json()["message"]
    assert attempt(operator, res, 92).json()["pass"] is True
    assert upload(operator, res).status_code == 200
    assert db_session(res["session"]["uuid"]).calibration_error_px == 92


def test_csv_must_match_server_calibration(operator):
    res = new_session(operator)
    attempt(operator, res, 80)                    # CSV contoh berisi validasi_error_px 92
    r = upload(operator, res)
    assert r.status_code == 422
    assert r.json()["message"] == ("CSV ditolak: Error validasi di CSV (92 px) tidak sama dengan kalibrasi "
                                   "yang tercatat di server (80 px).")
    assert not db_session(res["session"]["uuid"]).is_recorded


def test_bad_request_bodies_are_422(operator):
    res = new_session(operator)
    for raw in (b"{rusak", b"[1, 2]", b""):
        r = operator.c.post(res["urls"]["calibration"], content=raw, headers={
            "Accept": "application/json", "Content-Type": "application/json", "X-CSRF-TOKEN": operator.token()})
        assert r.status_code == 422, raw
        assert "body" in r.json()["errors"]
    r = operator.c.post(res["urls"]["upload"], headers={"Accept": "application/json", "X-CSRF-TOKEN": operator.token()},
                        files={"csv": ("x.csv", b"\xff\xfe\x00rusak", "text/csv")})
    attempt(operator, res, 92)
    r = operator.c.post(res["urls"]["upload"], headers={"Accept": "application/json", "X-CSRF-TOKEN": operator.token()},
                        files={"csv": ("x.csv", b"\xffrusak", "text/csv")})
    assert r.status_code == 422 and "UTF-8" in r.json()["message"]
    # Batal tanpa body tetap boleh.
    r = operator.c.post(res["urls"]["cancel"], headers={"Accept": "application/json", "X-CSRF-TOKEN": operator.token()})
    assert r.status_code == 200 and r.json()["status"] == "dibatalkan"


# ---------------------------------------------------------------- sesi login
def test_csrf_refresh_endpoint(operator):
    assert Browser().get("/csrf", headers={"Accept": "application/json"}).status_code == 401
    r = operator.get("/csrf")
    assert r.headers["cache-control"] == "no-store"
    tok = r.json()["csrf"]
    assert tok == operator.token()
    r = operator.api("POST", "/screening/sesi", json={"subject_mode": "baru", "sex": "L", "age_years": 4}, token=tok)
    assert r.status_code == 201
    html = operator.get("/screening").text
    assert '"csrf": "/csrf"' in html and '"login": "/login?next=%2Fscreening"' in html


def test_https_only_default_in_production(monkeypatch):
    from atensio_web.config import _https_only
    monkeypatch.delenv("SESSION_HTTPS_ONLY", raising=False)
    monkeypatch.setenv("APP_ENV", "production")
    assert _https_only() is True
    monkeypatch.setenv("SESSION_HTTPS_ONLY", "false")
    assert _https_only() is False
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.delenv("SESSION_HTTPS_ONLY")
    assert _https_only() is False


def test_demo_accounts_only_on_local_sqlite(monkeypatch):
    from atensio_web.__main__ import main
    from atensio_web.config import config
    monkeypatch.setattr(config, "database_url", "postgresql+psycopg://u:p@db.contoh.supabase.co/postgres")
    assert main(["demo"]) == 1
    monkeypatch.setattr(config, "database_url", "sqlite:///lokal.db")
    monkeypatch.setattr(config, "app_env", "production")
    assert main(["demo"]) == 1


# ---------------------------------------------------------------- ekspor
def read_zip(data: bytes) -> tuple[zipfile.ZipFile, list[dict]]:
    zf = zipfile.ZipFile(io.BytesIO(data))
    rows = list(csv.DictReader(io.StringIO(zf.read("dataset_sesi.csv").decode("utf-8-sig"))))
    return zf, rows


def test_export_zip_web_and_cli(operator, researcher, tmp_path):
    res = recorded(operator)
    stopped = new_session(operator, sex="L", age_years=7)
    for err in (250, 260, 270):
        attempt(operator, stopped, err)
    researcher.form(f"/subjek/{res['subject']['code']}/label",
                    {"rater_name": "dr. A", "label": "td", "basis": "instrumen_baku"})

    assert operator.get("/ekspor/dataset.zip").status_code == 403
    r = researcher.get("/ekspor/dataset.zip")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert "attachment" in r.headers["content-disposition"] and r.headers["cache-control"] == "private, no-store"
    zf, rows = read_zip(r.content)
    names = set(zf.namelist())
    assert {"dataset_sesi.csv", "kalibrasi_percobaan.csv", "label_penilai.csv", "penghapusan_subjek.csv",
            "BACA_SAYA.txt"} <= names
    assert len(rows) == 2
    ok = next(x for x in rows if x["sesi_id"] == res["session"]["uuid"])
    assert (ok["status"], ok["qc_lolos"], ok["kalibrasi_error_px"], ok["label_akhir"]) == ("terekam", "1", "92.0", "td")
    assert float(ok["spi"]) >= 0 and ok["ekstraktor_versi"] == "0.1.1"
    raw = zf.read(ok["file_rekaman"])
    assert hashlib.sha256(raw).hexdigest() == ok["sha256"] == db_session(ok["sesi_id"]).recording.sha256
    bad = next(x for x in rows if x["sesi_id"] == stopped["session"]["uuid"])
    assert bad["status"] == "gagal_kalibrasi" and bad["file_rekaman"] == "" and bad["kalibrasi_percobaan"] == "3"
    att = list(csv.DictReader(io.StringIO(zf.read("kalibrasi_percobaan.csv").decode("utf-8-sig"))))
    assert len(att) == 4 and [a["lolos"] for a in att if a["sesi_id"] == bad["sesi_id"]] == ["0", "0", "0"]

    zf, _ = read_zip(researcher.get("/ekspor/dataset.zip?rekaman=0").content)
    assert not any(n.startswith("rekaman/") for n in zf.namelist())

    from atensio_web.__main__ import main
    out = tmp_path / "ekspor.zip"
    assert main(["export", "--out", str(out)]) == 0
    zf, rows = read_zip(out.read_bytes())
    assert len(rows) == 2 and sum(n.startswith("rekaman/") for n in zf.namelist()) == 1


# ---------------------------------------------------------------- hapus data subjek
def test_subject_delete_removes_everything(operator, researcher, monkeypatch):
    from atensio_web.config import config
    monkeypatch.setattr(config, "store_gaze_samples", True)
    res = recorded(operator)
    keep = recorded(operator, sex="L")
    code = res["subject"]["code"]
    new_session(operator, subject_mode="lama", subject_code=code, age_years=5)
    researcher.form(f"/subjek/{code}/label", {"rater_name": "dr. A", "label": "asd", "basis": "diagnosis_klinis"})
    url = f"/subjek/{code}/hapus"

    assert operator.form(url, {"reason": "tarik_persetujuan", "confirm_code": code}).status_code == 403
    r = researcher.form(url, {"reason": "tarik_persetujuan", "confirm_code": "ATS-9999"})
    assert r.status_code == 422 and f"Ketik {code} persis" in r.text
    r = researcher.form(url, {"reason": "lainnya", "confirm_code": code})
    assert r.status_code == 422 and "Tuliskan alasannya" in r.text
    with SessionLocal() as db:
        assert db.scalar(select(func.count(Subject.id))) == 2

    r = researcher.form(url, {"reason": "tarik_persetujuan", "confirm_code": code.lower()})
    assert r.status_code == 303 and r.headers["location"] == "/subjek"
    with SessionLocal() as db:
        assert db.scalar(select(Subject).where(Subject.code == code)) is None
        sessions = db.scalars(select(ScreeningSession)).all()
        assert [s.uuid for s in sessions] == [keep["session"]["uuid"]]
        keep_id = sessions[0].id
        for model, col in ((SessionRecording, SessionRecording.screening_session_id),
                           (BiomarkerResult, BiomarkerResult.screening_session_id),
                           (GazeSample, GazeSample.screening_session_id)):
            assert db.scalar(select(func.count()).select_from(model).where(col != keep_id)) == 0, model
        assert db.scalar(select(func.count(GazeSample.id))) == 330      # subjek lain utuh
        assert db.scalar(select(func.count(SubjectLabel.id))) == 0
        d = db.scalar(select(SubjectDeletion))
        assert (d.subject_code, d.n_sessions, d.n_recordings, d.n_labels, d.reason) == (
            code, 2, 1, 1, "tarik_persetujuan")
    html = researcher.get("/subjek").text
    assert "Catatan penghapusan data" in html and "menarik persetujuan" in html
    assert researcher.get(f"/subjek/{code}").status_code == 404
    assert operator.get(f"/sesi/{res['session']['uuid']}/hasil").status_code == 404
    # Kode tidak dipakai ulang untuk anak berikutnya.
    assert new_session(operator)["subject"]["code"] == "ATS-0003"


def test_deleted_code_never_reused(operator, researcher):
    last = new_session(operator)["subject"]["code"]
    r = researcher.form(f"/subjek/{last}/hapus", {"reason": "data_uji", "confirm_code": last})
    assert r.status_code == 303
    assert new_session(operator)["subject"]["code"] != last
