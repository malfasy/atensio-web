"""Stimulus satu video: intro tidak dihitung, sisi sosial diseimbangkan antar sesi."""
from __future__ import annotations

from atensio_web import protocol
from atensio_web.config import config
from atensio_web.stimulus import main_video_for, stimulus_config
from conftest import Browser, fixture_csv
from test_flow import attempt, db_session, new_session, upload

HEADER = "t_ms,wg_ms,fase,video_time_s,valid,gaze_x,gaze_y,stage_x,stage_y,aoi,head_dx,head_dy,head_scale"


def csv_for(res: dict, side: str, intro_rows: int = 0) -> str:
    rep = {}
    if side == "kanan":
        rep = {"# aoi_sosial_sisi,left": "# aoi_sosial_sisi,kanan",
               "# aoi_sosial_xywh,0;0;640;720": "# aoi_sosial_xywh,640;0;640;720",
               "# aoi_geometris_xywh,640;0;640;720": "# aoi_geometris_xywh,0;0;640;720"}
    csv = fixture_csv(res["subject"]["code"], res["session"]["uuid"], rep)
    if intro_rows:
        # Intro: anak menatap tengah layar; tidak boleh ikut dihitung biomarker.
        rows = [f"{9000 + i * 33},{9005 + i * 33},intro,{i * 0.033:.3f},1,640,360,640,360,geometric,0,0,1"
                for i in range(intro_rows)]
        csv = csv.replace(HEADER, HEADER + "\n" + "\n".join(rows))
    return csv


def record(b: Browser, side_from_server: bool = True, side: str | None = None, intro_rows: int = 0) -> dict:
    res = new_session(b)
    assert attempt(b, res, 92).json()["outcome"] == "lolos"
    side = side or res["session"]["social_side"]
    r = upload(b, res, csv_for(res, side, intro_rows))
    assert r.status_code == 200, r.text
    return res


def test_social_side_alternates_to_balance(operator):
    a = record(operator)["session"]["social_side"]
    b = record(operator)["session"]["social_side"]
    assert {a, b} == {"kiri", "kanan"}          # 1:0 -> sesi berikutnya sisi lain
    c = record(operator)["session"]["social_side"]
    d = new_session(operator)["session"]["social_side"]
    assert c in protocol.SOCIAL_SIDES and d != c   # seri -> acak, lalu diseimbangkan lagi


def test_excluded_and_unrecorded_sessions_do_not_count(operator, make_user):
    new_session(operator)                          # berjalan, belum terekam: tidak dihitung
    first = record(operator)
    make_user("psi@contoh.id", role="peneliti")
    p = Browser()
    p.login("psi@contoh.id")
    r = p.form(f"/sesi/{first['session']['uuid']}/eksklusi", {"excluded": "1", "exclusion_reason": "anak rewel"})
    assert r.status_code in (200, 303)
    assert db_session(first["session"]["uuid"]).excluded
    sides = {new_session(operator)["session"]["social_side"] for _ in range(12)}
    assert sides == {"kiri", "kanan"}             # tanpa sesi terhitung: selalu seri -> acak


def test_intro_rows_excluded_and_csv_side_stored(operator):
    res = record(operator, side="kanan", intro_rows=40)
    s = db_session(res["session"]["uuid"])
    assert s.social_side == "kanan"
    assert s.n_samples == 330 + 40 and s.n_stimulus_samples == 300
    assert s.aoi_social == {"x": 640, "y": 0, "w": 640, "h": 720}
    assert s.extraction_status == "selesai" and s.current_result.qc_pass
    html = operator.get(res["urls"]["result"]).text
    assert "Sisi sosial" in html and "kanan" in html


def test_intro_does_not_change_biomarkers(operator, make_user):
    plain = db_session(record(operator, side="kiri")["session"]["uuid"]).current_result.metrics
    intro = db_session(record(operator, side="kiri", intro_rows=60)["session"]["uuid"]).current_result.metrics
    for k in ("spi", "tff_social_ms", "fix_count_social", "fix_count_geometric", "glance_count_total"):
        assert plain[k] == intro[k], k


def test_stimulus_files_and_mirror(operator, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "stimulus_dir", tmp_path)
    assert stimulus_config()["mainUrl"] is None
    assert main_video_for("kanan") == {"url": None, "mirror": False}

    (tmp_path / "utama.mp4").write_bytes(b"\0" * 16)
    (tmp_path / "intro.mp4").write_bytes(b"\0" * 16)
    cfg = stimulus_config()
    assert cfg["mainUrl"].startswith("/stimulus/utama.mp4?v=") and cfg["introUrl"].startswith("/stimulus/intro.mp4")
    assert main_video_for("kiri")["mirror"] is False
    assert main_video_for("kanan") == {"url": cfg["mainUrl"], "mirror": True}   # tanpa versi kanan: dicerminkan

    (tmp_path / "utama_sosial_kanan.mp4").write_bytes(b"\0" * 16)
    v = main_video_for("kanan")
    assert v["url"].startswith("/stimulus/utama_sosial_kanan.mp4") and v["mirror"] is False

    monkeypatch.setattr(protocol, "assign_social_side", lambda db: "kanan")
    res = new_session(operator)
    assert res["session"]["social_side"] == "kanan"
    assert res["session"]["main_video"]["url"].startswith("/stimulus/utama_sosial_kanan.mp4")
    html = operator.get("/screening").text
    assert "/stimulus/intro.mp4?v=" in html and "File video stimulus belum dipasang" not in html


def test_side_aliases():
    assert protocol.normalize_side("left") == "kiri" and protocol.normalize_side("RIGHT") == "kanan"
    assert protocol.normalize_side("tengah") is None
