"""Rekaman video webcam: hanya dengan persetujuan, tidak menimpa, hanya peneliti yang bisa memutar."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from atensio_web.config import config
from atensio_web.db import SessionLocal
from atensio_web.models import ScreeningSession
from conftest import Browser
from test_flow import attempt, new_session, upload


def db_session(uuid: str) -> ScreeningSession:
    with SessionLocal() as db:
        s = db.scalar(select(ScreeningSession).where(ScreeningSession.uuid == uuid))
        _ = s.video
        return s

WEBM = b"\x1a\x45\xdf\xa3" + b"\x00" * 4096   # isi tidak diperiksa; cukup tipe + ukuran


@pytest.fixture(autouse=True)
def video_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "video_dir", tmp_path / "rekaman_video")
    return tmp_path / "rekaman_video"


def recorded(b: Browser, consent: bool = True) -> dict:
    res = new_session(b, video_consent=consent)
    assert res["session"]["video_consent"] is consent
    assert attempt(b, res, 92).json()["outcome"] == "lolos"
    assert upload(b, res).status_code == 200
    return res


def send_video(b: Browser, res: dict, data: bytes = WEBM, mime: str = "video/webm", offset="120"):
    headers = {"Accept": "application/json", "X-CSRF-TOKEN": b.token()}
    return b.c.post(res["urls"]["video"], headers=headers, files={"video": ("cam.webm", data, mime)},
                    data={"start_offset_ms": offset, "duration_s": "131.5"})


def test_upload_and_play_for_researcher_only(operator, researcher, video_dir):
    res = recorded(operator)
    r = send_video(operator, res)
    assert r.status_code == 200 and r.json()["duplicate"] is False, r.text
    s = db_session(res["session"]["uuid"])
    v = s.video
    assert v.bytes == len(WEBM) and v.start_offset_ms == 120 and v.duration_s == 131.5 and v.mime == "video/webm"
    assert (video_dir / f"{s.uuid}.webm").read_bytes() == WEBM

    url = f"/sesi/{s.uuid}/video"
    assert operator.get(url).status_code == 403          # data pribadi: bukan untuk operator
    full = researcher.get(url)
    assert full.status_code == 200 and full.content == WEBM and full.headers["content-type"].startswith("video/webm")
    part = researcher.get(url, headers={"Range": "bytes=0-3"})
    assert part.status_code == 206 and part.content == WEBM[:4]   # bisa di-seek

    replay = researcher.get(res["urls"]["replay_flow"]).text
    assert 'id="rpCam"' in replay and '"webcam"' in replay and '"offsetMs": 120' in replay
    op_replay = operator.get(res["urls"]["replay_flow"]).text
    assert 'id="rpCam"' not in op_replay and '"webcam"' not in op_replay
    assert "tersimpan (0.0 MB)" in operator.get(res["urls"]["result"]).text


def test_no_consent_no_video(operator, video_dir):
    res = recorded(operator, consent=False)
    assert send_video(operator, res).status_code == 403
    assert db_session(res["session"]["uuid"]).video is None
    assert not video_dir.exists() or not any(video_dir.iterdir())
    assert "tidak direkam (tanpa persetujuan)" in operator.get(res["urls"]["result"]).text


def test_consent_can_change_before_test(operator):
    res = new_session(operator, video_consent=False)
    r = operator.api("PATCH", res["urls"]["update"], json={"age_years": 7, "note": "", "video_consent": True})
    assert r.status_code == 200 and r.json()["session"]["video_consent"] is True
    r = operator.api("PATCH", res["urls"]["update"], json={"age_years": 7, "note": ""})
    assert r.json()["session"]["video_consent"] is True    # tidak dikirim = tidak diubah
    assert new_session(operator, video_consent="ya")["session"]["video_consent"] is False   # hanya true


def test_never_overwrites(operator, video_dir):
    res = recorded(operator)
    assert send_video(operator, res).status_code == 200
    again = send_video(operator, res)
    assert again.status_code == 200 and again.json()["duplicate"] is True   # koneksi putus lalu coba lagi
    other = send_video(operator, res, WEBM + b"beda")
    assert other.status_code == 409
    uuid = res["session"]["uuid"]
    assert (video_dir / f"{uuid}.webm").read_bytes() == WEBM
    assert [p.name for p in video_dir.iterdir()] == [f"{uuid}.webm"]      # file sementara ikut dibersihkan


def test_rejects_bad_type_size_and_other_operator(operator, make_user, monkeypatch, video_dir):
    res = recorded(operator)
    assert send_video(operator, res, mime="image/png").status_code == 422
    assert send_video(operator, res, b"").status_code == 422
    monkeypatch.setattr(config, "max_video_mb", 0)
    assert send_video(operator, res).status_code == 422
    monkeypatch.setattr(config, "max_video_mb", 200)
    make_user("op2@contoh.id")
    other = Browser()
    other.login("op2@contoh.id")
    assert send_video(other, res).status_code == 403
    assert db_session(res["session"]["uuid"]).video is None
    assert not any(p.name.endswith(".webm") for p in video_dir.iterdir())


def test_cancelled_session_rejects_video(operator):
    res = new_session(operator, video_consent=True)
    operator.api("POST", res["urls"]["cancel"], json={"reason": "anak rewel"})
    assert send_video(operator, res).status_code == 409


def test_subject_delete_removes_video_file(operator, researcher, video_dir):
    res = recorded(operator)
    assert send_video(operator, res).status_code == 200
    f = video_dir / f"{res['session']['uuid']}.webm"
    assert f.exists()
    code = res["subject"]["code"]
    r = researcher.form(f"/subjek/{code}/hapus", {"reason": "tarik_persetujuan", "confirm_code": code})
    assert r.status_code == 303
    assert not f.exists()
