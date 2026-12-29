"""Alur screening 4 tahap: halaman + endpoint JSON yang dipanggil static/js/app.js."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from .. import protocol
from ..config import config
from ..db import get_db
from ..gazecsv import CsvError
from ..models import ScreeningSession, SessionRecording, Subject, User, utcnow
from ..protocol import AGE_MAX, AGE_MIN, age_group, age_group_label, evaluate_calibration, get_settings
from ..security import current_user, verify_csrf
from ..services import csv_sha256, extract_session, ingest_recording
from ..stimulus import main_video_for, stimulus_config
from ..templating import render, url
from ..video import VideoConflict, VideoError, remove_files, store_video
from .common import (ValidationFailed, as_float, as_int, as_str, authorize_session, load_session,
                     read_json, require, scope_subjects)

router = APIRouter()
AGE_MSG = f"Usia di luar rentang studi ({AGE_MIN}–{AGE_MAX} tahun)."


@router.get("/screening", name="screening")
def screening_page(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    s = get_settings(db)
    cfg = {
        "csrf": request.session.get("csrf"),
        "role": user.role,
        "devAllowed": user.is_researcher,
        "calibrationThresholdPx": int(s["calibration_threshold_px"]),
        "calibrationMaxAttempts": int(s["calibration_max_attempts"]),
        "cameraHfovDeg": float(s["camera_hfov_deg"]),
        "childIpdCm": float(s["child_ipd_cm"]),
        "ageGroups": protocol.AGE_GROUPS,
        "ageMin": AGE_MIN, "ageMax": AGE_MAX,
        "stimulus": stimulus_config(),
        # Rekaman webcam selama tes (hanya bila orang tua setuju, dicentang per sesi).
        "video": {"kbps": 700, "maxMb": config.max_video_mb},
        "urls": {
            "sessionStore": url(request, "session_store"),
            "subjectSearch": url(request, "subject_search"),
            "history": url(request, "sessions_index"),
            "login": url(request, "login", {"next": "/screening"}),
            "csrf": url(request, "csrf_refresh"),
        },
    }
    return render(request, "screening/index.html", {"config": cfg}, user=user)


@router.get("/subjek/cari", name="subject_search")
def subject_search(q: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)):
    q = q.strip().upper()
    stmt = scope_subjects(select(Subject).options(selectinload(Subject.sessions))
                          .order_by(Subject.id.desc()).limit(10), user)
    if q:
        stmt = stmt.where(Subject.code.like(f"%{q}%"))
    data = []
    for sub in db.scalars(stmt):
        recorded = [x for x in sub.sessions if x.status == ScreeningSession.RECORDED]
        data.append({"code": sub.code, "sex": sub.sex, "sex_label": sub.sex_label, "sessions": len(recorded),
                     "last_age": sub.sessions[-1].age_years if sub.sessions else None})
    return {"data": data}


def payload(request: Request, s: ScreeningSession) -> dict:
    u = s.uuid
    return {
        "session": {
            "uuid": u, "session_no": s.session_no, "age_years": s.age_years, "age_group": s.age_group,
            "age_group_label": age_group_label(s.age_group), "note": s.note,
            "started_at": s.started_at.isoformat() if s.started_at else None,
            "site": s.site.code if s.site else None, "operator": s.operator.name if s.operator else None,
            "status": s.status,
            "social_side": s.social_side,
            "main_video": main_video_for(s.social_side),
            "video_consent": bool(s.video_consent),
            "has_video": s.video is not None,
        },
        "subject": {"code": s.subject.code, "sex": s.subject.sex, "sex_label": s.subject.sex_label},
        "calibration": {"threshold_px": s.calibration_threshold_px, "max_attempts": s.calibration_max_attempts,
                        "attempts_used": s.attempts_used},
        "urls": {
            "update": url(request, "session_update", uuid=u),
            "calibration": url(request, "session_calibration", uuid=u),
            "cancel": url(request, "session_cancel", uuid=u),
            "upload": url(request, "session_upload", uuid=u),
            "video": url(request, "session_video_upload", uuid=u),
            "replay_flow": url(request, "session_replay", {"alur": 1}, uuid=u),
            "result": url(request, "session_result", uuid=u),
        },
    }


@router.post("/screening/sesi", name="session_store", dependencies=[Depends(verify_csrf)])
async def session_store(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    data = await read_json(request)
    errors: dict[str, str] = {}
    mode = data.get("subject_mode")
    if mode not in ("baru", "lama"):
        errors["subject_mode"] = "Pilih anak baru atau sudah pernah ikut."
    code = (as_str(data, "subject_code", 20) or "").upper()
    sex = data.get("sex")
    subject = None
    if mode == "lama":
        if not code:
            errors["subject_code"] = "Kode subjek wajib diisi."
        else:
            subject = db.scalar(scope_subjects(select(Subject).where(Subject.code == code), user).with_for_update())
            if subject is None:
                errors["subject_code"] = "Kode subjek tidak ditemukan."
    elif mode == "baru" and sex not in Subject.SEXES:
        errors["sex"] = "Jenis kelamin wajib dipilih."
    age = as_int(data, "age_years", errors, "Usia", AGE_MIN, AGE_MAX, msg_range=AGE_MSG)
    note = as_str(data, "note", 2000)
    if errors:
        raise ValidationFailed(errors)

    st = get_settings(db)
    if subject is None:
        subject = Subject(sex=sex, site_id=user.site_id, created_by=user.id)
        db.add(subject)
        db.flush()
        subject.code = protocol.subject_code(subject.id)
    no = (db.scalar(select(func.max(ScreeningSession.session_no)).where(
        ScreeningSession.subject_id == subject.id)) or 0) + 1
    s = ScreeningSession(subject=subject, session_no=no, operator_id=user.id, site_id=user.site_id,
                         age_years=age, age_group=age_group(age), note=note, status=ScreeningSession.RUNNING,
                         started_at=utcnow(), calibration_threshold_px=int(st["calibration_threshold_px"]),
                         calibration_max_attempts=int(st["calibration_max_attempts"]), calibration_attempts=[],
                         social_side=protocol.assign_social_side(db),
                         video_consent=data.get("video_consent") is True)
    db.add(s)
    db.commit()
    return JSONResponse(payload(request, load_session(db, s.uuid)), status_code=201)


@router.patch("/screening/sesi/{uuid}", name="session_update", dependencies=[Depends(verify_csrf)])
async def session_update(uuid: str, request: Request, user: User = Depends(current_user),
                         db: Session = Depends(get_db)):
    s = load_session(db, uuid)
    authorize_session(user, s)
    require(s.status == ScreeningSession.RUNNING, 409, "Sesi sudah tidak berjalan.")
    data = await read_json(request)
    errors: dict[str, str] = {}
    age = as_int(data, "age_years", errors, "Usia", AGE_MIN, AGE_MAX, msg_range=AGE_MSG)
    if errors:
        raise ValidationFailed(errors)
    s.age_years, s.age_group, s.note = age, age_group(age), as_str(data, "note", 2000)
    if "video_consent" in data:
        s.video_consent = data.get("video_consent") is True
    db.commit()
    return payload(request, s)


@router.post("/screening/sesi/{uuid}/kalibrasi", name="session_calibration", dependencies=[Depends(verify_csrf)])
async def session_calibration(uuid: str, request: Request, user: User = Depends(current_user),
                              db: Session = Depends(get_db)):
    s = load_session(db, uuid)
    authorize_session(user, s)
    data = await read_json(request)
    errors: dict[str, str] = {}
    as_int(data, "attempt", errors, "Nomor percobaan", 1)
    error_px = as_float(data, "error_px", errors, "Error", 0)
    acc = as_float(data, "accuracy_px", errors, "Akurasi", 0)
    prec = as_float(data, "precision_px", errors, "Presisi", 0)
    valid = as_int(data, "valid_points", errors, "Titik sah", 0)
    total = as_int(data, "total_points", errors, "Jumlah titik", 0)
    dist = as_float(data, "distance_cm_est", errors, "Perkiraan jarak", 0, 500)
    client_id = as_str(data, "client_attempt_id", 64)
    if valid is not None and total is not None and valid > total:
        errors["total_points"] = "Jumlah titik harus ≥ titik sah."
    if errors:
        raise ValidationFailed(errors)

    db.refresh(s, with_for_update=True)
    # Kiriman ulang percobaan yang sama (balasan sebelumnya hilang di jaringan): jawab
    # dengan keputusan yang sudah tercatat, tanpa menghabiskan jatah percobaan.
    if client_id:
        done = next((a for a in (s.calibration_attempts or []) if a.get("client_id") == client_id), None)
        if done is not None:
            return calibration_reply(s, done)
    require(s.status == ScreeningSession.RUNNING, 409, "Sesi sudah tidak berjalan.")
    require(s.attempts_used < s.calibration_max_attempts, 409, "Batas percobaan kalibrasi sudah habis.")
    attempt = s.attempts_used + 1   # nomor percobaan dari server, bukan dari klien
    d = evaluate_calibration(s.calibration_threshold_px, s.calibration_max_attempts, attempt, error_px, valid, total)
    rec = {
        "attempt": attempt, "error_px": error_px, "accuracy_px": acc, "precision_px": prec,
        "valid_points": valid, "total_points": total, "threshold_px": s.calibration_threshold_px,
        "pass": d["pass"], "simulated": bool(data.get("simulated")), "distance_cm_est": dist,
        "client_id": client_id, "at": utcnow().isoformat(),
    }
    s.calibration_attempts = [*(s.calibration_attempts or []), rec]
    # Error kalibrasi sesi = percobaan yang modelnya sedang dipakai (yang terakhir).
    s.calibration_error_px = error_px if d["pass"] else None
    if d["pass"]:
        s.distance_cm_est = dist
    if d["stop"]:
        s.status = ScreeningSession.CALIBRATION_FAILED
        s.meta = {**(s.meta or {}), "alasan_dihentikan": f"kalibrasi gagal {attempt} kali"}
    db.commit()
    return calibration_reply(s, rec)


def calibration_reply(s: ScreeningSession, a: dict) -> dict:
    d = evaluate_calibration(a["threshold_px"], s.calibration_max_attempts, a["attempt"], a.get("error_px"),
                             a.get("valid_points") or 0, a.get("total_points") or 0)
    return {**d, "attempt": a["attempt"], "attempts_used": s.attempts_used, "max_attempts": s.calibration_max_attempts,
            "threshold_px": a["threshold_px"], "status": s.status}


@router.post("/screening/sesi/{uuid}/batal", name="session_cancel", dependencies=[Depends(verify_csrf)])
async def session_cancel(uuid: str, request: Request, user: User = Depends(current_user),
                         db: Session = Depends(get_db)):
    s = load_session(db, uuid)
    authorize_session(user, s)
    try:
        data = await read_json(request, optional=True)
    except ValidationFailed:
        data = {}
    if s.status == ScreeningSession.RUNNING:
        s.status = ScreeningSession.CANCELLED
        s.meta = {**(s.meta or {}), "alasan_dihentikan": as_str(data, "reason", 300) or "dibatalkan operator"}
        db.commit()
    return {"status": s.status}


@router.post("/screening/sesi/{uuid}/rekaman", name="session_upload", dependencies=[Depends(verify_csrf)])
async def session_upload(uuid: str, request: Request, csv: UploadFile | None = File(None),
                         user: User = Depends(current_user), db: Session = Depends(get_db)):
    s = load_session(db, uuid)
    authorize_session(user, s)
    if csv is None:
        raise ValidationFailed({"csv": "File CSV wajib diunggah."})
    raw = await csv.read(config.max_upload_mb * 1024 * 1024 + 1)
    if len(raw) > config.max_upload_mb * 1024 * 1024:
        raise ValidationFailed({"csv": f"File CSV lebih dari {config.max_upload_mb} MB."})
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        return JSONResponse({"message": f"CSV ditolak: bukan teks UTF-8 ({e.reason})."}, status_code=422)
    done = {"status": ScreeningSession.RECORDED,
            "replay_url": url(request, "session_replay", {"alur": 1}, uuid=s.uuid),
            "result_url": url(request, "session_result", uuid=s.uuid)}
    if s.is_recorded:
        # Unggah ulang isi yang SAMA (mis. balasan pertama hilang, operator klik "coba
        # lagi"): sudah tersimpan, jawab sukses. Isi berbeda: tolak, rekaman tidak ditimpa.
        stored = db.scalar(select(SessionRecording.sha256).where(SessionRecording.screening_session_id == s.id))
        same = stored is not None and stored == csv_sha256(text)
        require(same, 409, "Sesi ini sudah punya rekaman lain; rekaman tidak ditimpa.")
        return {**done, "duplicate": True}
    require(s.status == ScreeningSession.RUNNING, 409, f"Sesi sudah tidak berjalan ({s.status_label}).")
    require(s.calibration_ready, 422, "Kalibrasi terakhir sesi ini belum lolos / belum tercatat di server.")
    try:
        ingest_recording(db, s, text, csv.filename or f"{s.uuid}.csv")
    except CsvError as e:
        db.rollback()
        return JSONResponse({"message": f"CSV ditolak: {e}"}, status_code=422)
    except IntegrityError:   # dua unggahan bersamaan untuk sesi yang sama
        db.rollback()
        return JSONResponse({"message": "Rekaman sesi ini sedang/sudah disimpan. Muat ulang riwayat."}, status_code=409)
    extract_session(db, s)   # QC + biomarker langsung (biasanya < 1 detik)
    return done


@router.post("/screening/sesi/{uuid}/video", name="session_video_upload", dependencies=[Depends(verify_csrf)])
async def session_video_upload(uuid: str, request: Request, video: UploadFile | None = File(None),
                               start_offset_ms: float | None = Form(None), duration_s: float | None = Form(None),
                               user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Video webcam selama tes, diunggah SETELAH CSV. Hanya untuk sesi yang dicentang
    "orang tua setuju direkam". Gagal di sini tidak memengaruhi data gaze."""
    s = load_session(db, uuid)
    authorize_session(user, s)
    require(s.video_consent, 403, "Sesi ini tidak punya persetujuan rekam video; video tidak disimpan.")
    require(s.status in (ScreeningSession.RUNNING, ScreeningSession.RECORDED), 409,
            f"Sesi sudah tidak berjalan ({s.status_label}).")
    if video is None:
        raise ValidationFailed({"video": "File video wajib diunggah."})
    off = start_offset_ms if start_offset_ms is not None and 0 <= start_offset_ms < 3_600_000 else None
    dur = duration_s if duration_s is not None and 0 < duration_s < 3600 else None
    try:
        v, duplicate = await store_video(s, video, off, dur)
    except VideoConflict as e:
        return JSONResponse({"message": str(e)}, status_code=409)
    except VideoError as e:
        return JSONResponse({"message": f"Video ditolak: {e}"}, status_code=422)
    if not duplicate:
        db.add(v)
        try:
            db.commit()
        except IntegrityError:   # dua unggahan bersamaan
            db.rollback()
            remove_files([v.filename])
            return JSONResponse({"message": "Video sesi ini sedang/sudah disimpan."}, status_code=409)
    return {"status": "tersimpan", "duplicate": duplicate, "bytes": v.bytes}
