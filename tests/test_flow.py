"""Alur penuh seperti static/js/app.js memanggil server."""
from __future__ import annotations

from sqlalchemy import func, select

from atensio_web.db import SessionLocal
from atensio_web.models import BiomarkerResult, GazeSample, ScreeningSession, Subject
from conftest import Browser, fixture_csv


def new_session(b: Browser, **data):
    body = {"subject_mode": "baru", "sex": "P", "age_years": 4, "note": "ruang terang", **data}
    r = b.api("POST", "/screening/sesi", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def attempt(b: Browser, res: dict, error: float, valid: int = 5):
    return b.api("POST", res["urls"]["calibration"], json={
        "attempt": 1, "error_px": error, "accuracy_px": error * .7, "precision_px": error * .5,
        "valid_points": valid, "total_points": 5, "simulated": False, "distance_cm_est": 58.4})


def upload(b: Browser, res: dict, csv: str | None = None):
    csv = csv if csv is not None else fixture_csv(res["subject"]["code"], res["session"]["uuid"])
    return b.api("POST", res["urls"]["upload"], files={"csv": ("rekaman.csv", csv.encode(), "text/csv")})


def db_session(uuid: str) -> ScreeningSession:
    with SessionLocal() as db:
        s = db.scalar(select(ScreeningSession).where(ScreeningSession.uuid == uuid))
        _ = s.subject, s.recording, s.results
        return s


def test_screening_page_has_config(operator):
    html = operator.get("/screening").text
    assert "window.ATENSIO_CONFIG" in html
    assert '"calibrationThresholdPx": 180' in html
    assert "/assets/webgazer.js" in html


def test_subject_codes_automatic_without_group(operator):
    a = new_session(operator)
    b = new_session(operator, sex="L", age_years=7)
    assert (a["subject"]["code"], b["subject"]["code"]) == ("ATS-0001", "ATS-0002")
    assert (a["session"]["age_group"], b["session"]["age_group"]) == ("balita", "usia_sd")
    assert a["session"]["session_no"] == 1


def test_returning_child_same_subject_new_session(operator):
    first = new_session(operator)
    again = new_session(operator, subject_mode="lama", subject_code="ats-0001", age_years=5)
    assert again["subject"]["code"] == "ATS-0001"
    assert again["session"]["session_no"] == 2
    assert again["session"]["uuid"] != first["session"]["uuid"]
    with SessionLocal() as db:
        assert db.scalar(select(func.count(Subject.id))) == 1


def test_age_outside_range_and_unknown_code(operator):
    r = operator.api("POST", "/screening/sesi", json={"subject_mode": "baru", "sex": "L", "age_years": 11})
    assert r.status_code == 422 and "age_years" in r.json()["errors"]
    assert "rentang studi" in r.json()["message"]
    r = operator.api("POST", "/screening/sesi", json={"subject_mode": "lama", "subject_code": "ATS-9999", "age_years": 4})
    assert r.status_code == 422 and "subject_code" in r.json()["errors"]


def test_calibration_fails_three_times_session_stopped(operator):
    res = new_session(operator)
    j = attempt(operator, res, 240).json()
    assert (j["pass"], j["outcome"], j["can_retry"], j["attempt"], j["threshold_px"]) == (False, "ulang", True, 1, 180)
    assert attempt(operator, res, 120, valid=4).json()["outcome"] == "ulang"
    j = attempt(operator, res, 300).json()
    assert (j["outcome"], j["stop"], j["attempt"]) == ("dihentikan", True, 3)
    s = db_session(res["session"]["uuid"])
    assert s.status == "gagal_kalibrasi" and len(s.calibration_attempts) == 3
    assert attempt(operator, res, 90).status_code == 409
    assert upload(operator, res).status_code == 409
    html = operator.get(res["urls"]["result"]).text
    assert "Dihentikan: kalibrasi gagal" in html and "240 px" in html and "≤ 180 px" in html


def test_full_flow_pass_upload_extract_replay_result(operator, make_user):
    res = new_session(operator)
    assert attempt(operator, res, 260).json()["outcome"] == "ulang"
    assert attempt(operator, res, 92).json()["outcome"] == "lolos"
    r = upload(operator, res)
    assert r.status_code == 200, r.text
    assert r.json()["replay_url"].endswith("/replay?alur=1")

    s = db_session(res["session"]["uuid"])
    assert s.is_recorded and s.n_stimulus_samples == 300 and s.n_samples == 330
    assert abs(s.distance_cm_est - 58.4) < 0.01
    assert s.aoi_social == {"x": 0, "y": 0, "w": 640, "h": 720}
    assert len(s.recording.sha256) == 64
    assert s.extraction_status == "selesai"
    cur = s.current_result
    assert cur.qc_pass and cur.extractor_version == "0.1.1"
    assert cur.params["max_calibration_error_px"] == 180
    assert len(cur.fixations) > 0
    # gaze_samples default kosong (STORE_GAZE_SAMPLES mati); CSV mentah tetap sumber utama
    # dan bisa disalin ke tabel belakangan.
    def n_samples():
        with SessionLocal() as db:
            return db.scalar(select(func.count(GazeSample.id)).where(GazeSample.screening_session_id == s.id))
    assert n_samples() == 0
    from atensio_web.__main__ import main
    assert main(["samples", "--all"]) == 0 and n_samples() == 330
    assert main(["samples", "--all"]) == 0 and n_samples() == 330   # aman diulang

    # Replay operator: tanpa biomarker. Hasil: QC dengan nilai dan batas.
    html = operator.get(res["urls"]["replay_flow"]).text
    assert "Lanjut ke hasil" in html and "Biomarker gaze" not in html
    html = operator.get(res["urls"]["result"]).text
    assert "Data layak dianalisis" in html and "92 px" in html and "≤ 180 px" in html and "SPI" not in html
    r = operator.get(f"/sesi/{s.uuid}/rekaman.csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv") and "# format_versi,2" in r.text

    # Peneliti: biomarker + "belum ada rentang rujukan" + fiksasi untuk replay.
    make_user("psi@contoh.id", role="peneliti")
    p = Browser()
    p.login("psi@contoh.id")
    html = p.get(f"/sesi/{s.uuid}/replay").text
    assert "Biomarker gaze" in html and "belum ada rentang rujukan" in html
    assert "SPI (indeks preferensi sosial)" in html and '"fixations": [{' in html

    html = operator.get("/sesi").text
    assert "ATS-0001" in html and "Lolos" in html
    # Unggah ulang isi yang sama (balasan pertama hilang): sukses, tidak dobel.
    r = upload(operator, res)
    assert r.status_code == 200 and r.json()["duplicate"] is True
    # Isi berbeda: ditolak, rekaman lama tidak ditimpa.
    other = fixture_csv(res["subject"]["code"], res["session"]["uuid"], {"# catatan,": "# catatan,lain"})
    r = upload(operator, res, other)
    assert r.status_code == 409 and "tidak ditimpa" in r.json()["message"]
    assert db_session(s.uuid).recording.sha256 == s.recording.sha256


def test_upload_requires_passed_calibration_and_matching_csv(operator):
    res = new_session(operator)
    r = upload(operator, res)
    assert r.status_code == 422 and "Kalibrasi terakhir" in r.json()["message"]
    attempt(operator, res, 92)
    code, uuid = res["subject"]["code"], res["session"]["uuid"]
    r = upload(operator, res, fixture_csv("ATS-0999", uuid))
    assert r.status_code == 422
    assert r.json()["message"] == "CSV ditolak: Kode subjek di CSV (ATS-0999) tidak sama dengan sesi (ATS-0001)."
    r = upload(operator, res, fixture_csv(code, uuid, {"# format_versi,2": "# format_versi,1"}))
    assert r.status_code == 422
    with SessionLocal() as db:
        assert db.scalar(select(func.count(GazeSample.id))) == 0


def test_extraction_failure_keeps_recording_then_recompute(operator, monkeypatch):
    import atensio_web.services as services
    real = services.compute
    monkeypatch.setattr(services, "compute", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    res = new_session(operator)
    attempt(operator, res, 92)
    assert upload(operator, res).status_code == 200
    s = db_session(res["session"]["uuid"])
    assert s.is_recorded and s.extraction_status == "gagal" and "boom" in s.extraction_error
    assert s.current_result is None

    monkeypatch.setattr(services, "compute", real)
    from atensio_web.__main__ import main
    assert main(["extract", "--failed"]) == 0
    assert db_session(s.uuid).extraction_status == "selesai"
    assert main(["extract", "--all"]) == 0
    with SessionLocal() as db:
        rows = db.scalars(select(BiomarkerResult).where(BiomarkerResult.screening_session_id == s.id)).all()
        assert len(rows) == 2 and sum(r.is_current for r in rows) == 1


def test_cancel_and_update_session(operator):
    res = new_session(operator)
    r = operator.api("PATCH", res["urls"]["update"], json={"age_years": 6, "note": "ralat"})
    assert r.status_code == 200 and r.json()["session"]["age_group"] == "usia_sd"
    r = operator.api("POST", res["urls"]["cancel"], json={"reason": "anak rewel"})
    assert r.json()["status"] == "dibatalkan"
    assert db_session(res["session"]["uuid"]).meta["alasan_dihentikan"] == "anak rewel"
    assert attempt(operator, res, 80).status_code == 409


def test_other_operator_cannot_touch_session(operator, make_user):
    res = new_session(operator)
    make_user("lain@contoh.id")
    other = Browser()
    other.login("lain@contoh.id")
    r = other.api("POST", res["urls"]["calibration"], json={"attempt": 1, "error_px": 80, "valid_points": 5, "total_points": 5})
    assert r.status_code == 403


def test_csrf_required(operator):
    r = operator.c.post("/screening/sesi", json={"subject_mode": "baru", "sex": "L", "age_years": 4},
                        headers={"Accept": "application/json"})
    assert r.status_code == 419
