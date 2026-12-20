"""Penyimpanan rekaman dan ekstraksi biomarker (di dalam proses, memakai modul yang
sama dengan analisis/training: analysis/atensio_biomarker)."""
from __future__ import annotations

import hashlib
import math
from dataclasses import asdict, fields

import atensio_biomarker as ab
from sqlalchemy import delete, insert, update
from sqlalchemy.orm import Session

from .gazecsv import CsvError, GazeCsv
from .models import BiomarkerResult, GazeSample, ScreeningSession, SessionRecording, utcnow
from .protocol import get_settings, normalize_side, scoring_params

CHUNK = 1000
EXTRACTOR_VERSION = ab.__version__


def ingest_recording(db: Session, s: ScreeningSession, csv_text: str, filename: str) -> GazeCsv:
    """Simpan CSV mentah + baris per sampel + ringkasan header. Satu transaksi."""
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

    db.execute(delete(SessionRecording).where(SessionRecording.screening_session_id == s.id))
    db.execute(delete(GazeSample).where(GazeSample.screening_session_id == s.id))
    db.add(SessionRecording(screening_session_id=s.id, filename=filename[:255],
                            format_version=parsed.format_version,
                            sha256=hashlib.sha256(csv_text.encode("utf-8")).hexdigest(),
                            bytes=len(csv_text.encode("utf-8")), csv=csv_text))
    batch: list[dict] = []
    for rec in parsed.sample_records(s.id):
        batch.append(rec)
        if len(batch) >= CHUNK:
            db.execute(insert(GazeSample), batch)
            batch = []
    if batch:
        db.execute(insert(GazeSample), batch)

    s.status = ScreeningSession.RECORDED
    s.recorded_at = utcnow()
    s.gaze_source = "simulasi" if parsed.is_simulated else "webgazer"
    s.calibration_error_px = parsed.meta_num("validasi_error_px") or s.calibration_error_px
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
