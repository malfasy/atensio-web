"""Penyimpanan rekaman dan ekstraksi biomarker (di dalam proses, memakai modul yang
sama dengan analisis/training: analysis/atensio_biomarker)."""
from __future__ import annotations

import hashlib
import math
from dataclasses import asdict, fields

import atensio_biomarker as ab
from sqlalchemy import delete, insert, update
from sqlalchemy.orm import Session

from .config import config
from .gazecsv import CsvError, GazeCsv
from .models import BiomarkerResult, GazeSample, ScreeningSession, SessionRecording, utcnow
from .protocol import get_settings, normalize_side, scoring_params

CHUNK = 1000
EXTRACTOR_VERSION = ab.__version__


def csv_sha256(csv_text: str) -> str:
    return hashlib.sha256(csv_text.encode("utf-8")).hexdigest()


def write_gaze_samples(db: Session, session_id: int, parsed: GazeCsv) -> int:
    """Ganti baris gaze_samples satu sesi dengan isi CSV (tanpa commit)."""
    db.execute(delete(GazeSample).where(GazeSample.screening_session_id == session_id))
    n, batch = 0, []
    for rec in parsed.sample_records(session_id):
        batch.append(rec)
        if len(batch) >= CHUNK:
            db.execute(insert(GazeSample), batch)
            n, batch = n + len(batch), []
    if batch:
        db.execute(insert(GazeSample), batch)
        n += len(batch)
    return n


def fill_gaze_samples(db: Session, s: ScreeningSession) -> int:
    """Isi gaze_samples dari CSV mentah tersimpan (untuk query SQL per sampel)."""
    rec = s.recording
    if rec is None:
        return 0
    n = write_gaze_samples(db, s.id, GazeCsv.parse(rec.csv))
    db.commit()
    return n


def ingest_recording(db: Session, s: ScreeningSession, csv_text: str, filename: str) -> GazeCsv:
    """Simpan CSV mentah + ringkasan header (+ baris per sampel bila STORE_GAZE_SAMPLES).
    Satu transaksi."""
    parsed = GazeCsv.parse(csv_text)
    if parsed.format_version != 2:
        raise CsvError(f"format_versi CSV harus 2 (didapat: {parsed.meta.get('format_versi') or 'kosong'}).")
    code = parsed.meta.get("kode_subjek", "")
    if code != s.subject.code:
        raise CsvError(f"Kode subjek di CSV ({code}) tidak sama dengan sesi ({s.subject.code}).")
    if parsed.meta.get("sesi_id", "") != s.uuid:
        raise CsvError("ID sesi di CSV tidak sama dengan sesi ini.")
    stim = parsed.stimulus_rows
    if not stim:
        raise CsvError("CSV tidak berisi sampel fase stimulus.")
    # QC membaca error kalibrasi dari header CSV; pastikan sama dengan percobaan yang
    # dicatat dan diputuskan server (bukan kalibrasi lain).
    csv_err = parsed.meta_num("validasi_error_px")
    if s.calibration_error_px is not None and csv_err is not None and abs(csv_err - s.calibration_error_px) > 1:
        raise CsvError(f"Error validasi di CSV ({round(csv_err)} px) tidak sama dengan kalibrasi yang tercatat "
                       f"di server ({round(s.calibration_error_px)} px).")

    db.execute(delete(SessionRecording).where(SessionRecording.screening_session_id == s.id))
    db.add(SessionRecording(screening_session_id=s.id, filename=filename[:255],
                            format_version=parsed.format_version, sha256=csv_sha256(csv_text),
                            bytes=len(csv_text.encode("utf-8")), csv=csv_text))
    if config.store_gaze_samples:
        write_gaze_samples(db, s.id, parsed)
    else:
        db.execute(delete(GazeSample).where(GazeSample.screening_session_id == s.id))

    s.status = ScreeningSession.RECORDED
    s.recorded_at = utcnow()
    s.gaze_source = "simulasi" if parsed.is_simulated else "webgazer"
    # Error kalibrasi = nilai percobaan yang DIPUTUSKAN lolos oleh server; header CSV
    # hanya cadangan bila (sesi lama) belum tercatat.
    if s.calibration_error_px is None:
        s.calibration_error_px = parsed.meta_num("validasi_error_px")
    s.validation_post_error_px = parsed.meta_num("validasi_akhir_error_px")
    s.drift_px = parsed.meta_num("validasi_akhir_pergeseran_px")
    s.distance_cm_est = parsed.meta_num("jarak_estimasi_cm")
    s.stage_width_px = parsed.meta_num("panggung_lebar")
    s.stage_height_px = parsed.meta_num("panggung_tinggi")
    s.aoi_social = parsed.meta_box("aoi_sosial_xywh")
    s.aoi_geometric = parsed.meta_box("aoi_geometris_xywh")
    # Yang benar-benar tampil di layar (dicatat klien) menang atas penugasan server.
    s.social_side = normalize_side(parsed.meta.get("aoi_sosial_sisi")) or s.social_side
    s.n_samples = len(parsed.rows)
    s.n_stimulus_samples = len(stim)
    s.stimulus_duration_s = round(parsed.stimulus_duration(), 2)
    s.meta = parsed.meta
    s.extraction_status = ScreeningSession.EXTRACTION_PENDING
    s.extraction_error = None
    db.commit()
    return parsed


def _clean(v):
    """NaN/inf -> None, tipe numpy -> tipe Python (supaya bisa disimpan sebagai JSON)."""
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    if hasattr(v, "item"):
        v = v.item()
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return v


def compute(csv_text: str, name: str, params: dict[str, float]) -> dict:
    allowed = {f.name for f in fields(ab.Params)}
    p = ab.Params(**{k: v for k, v in params.items() if k in allowed})
    session = ab.read_session_text(csv_text, name)
    row, fix = ab.extract(session, p)
    return _clean({"extractor_version": ab.__version__, "params": asdict(p), "result": row,
                   "quality_checks": ab.quality_checks(row, p), "fixations": fix.to_dict(orient="records")})


def extract_session(db: Session, s: ScreeningSession) -> BiomarkerResult | None:
    """Hitung QC + biomarker dari CSV mentah tersimpan. Hasil lama ditandai is_current=False."""
    rec = s.recording
    if rec is None:
        s.extraction_status, s.extraction_error = ScreeningSession.EXTRACTION_FAILED, "Sesi belum punya rekaman CSV."
        db.commit()
        return None
    try:
        out = compute(rec.csv, rec.filename, scoring_params(get_settings(db), s.calibration_threshold_px))
    except Exception as e:  # noqa: BLE001 - simpan pesan apa pun untuk peneliti
        db.rollback()
        s.extraction_status = ScreeningSession.EXTRACTION_FAILED
        s.extraction_error = f"{type(e).__name__}: {e}"[:1000]
        db.commit()
        return None
    db.execute(update(BiomarkerResult).where(BiomarkerResult.screening_session_id == s.id).values(is_current=False))
    row = out["result"]
    res = BiomarkerResult(screening_session_id=s.id, extractor_version=str(out["extractor_version"]),
                          params=out["params"], qc_pass=bool(row.get("qc_lolos")), qc_reasons=row.get("qc_alasan"),
                          metrics=row, quality_checks=out["quality_checks"], fixations=out["fixations"],
                          is_current=True, computed_at=utcnow())
    db.add(res)
    s.extraction_status, s.extraction_error = ScreeningSession.EXTRACTION_DONE, None
    db.commit()
    db.refresh(s)
    return res
