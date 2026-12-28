"""Ekspor dataset (ZIP) untuk analisis/training model dan cadangan berkala.

Isi ZIP:
  dataset_sesi.csv         satu baris per sesi: identitas pseudonim, kalibrasi, QC,
                           biomarker (hasil ekstraksi terbaru), label mayoritas, eksklusi
  kalibrasi_percobaan.csv  satu baris per percobaan kalibrasi (bahan justifikasi ambang)
  label_penilai.csv        label tiap psikiater (untuk reliabilitas antar-penilai)
  penghapusan_subjek.csv   jejak subjek yang datanya dihapus (alur partisipan)
  rekaman/*.csv            CSV mentah format_versi 2 (bila include_raw), sama persis
                           dengan yang tersimpan di database (cek sha256)
  BACA_SAYA.txt            keterangan kolom + versi aplikasi/ekstraktor

Ditulis bertahap ke file (satu CSV mentah di memori per waktu), jadi aman untuk
ratusan sesi di server kecil.
"""
from __future__ import annotations

import csv
import io
import zipfile
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, defer, selectinload

from . import __version__
from .models import BiomarkerResult, ScreeningSession, SessionRecording, Subject, SubjectDeletion
from .protocol import BIOMARKERS, age_group_label
from .services import EXTRACTOR_VERSION
from .templating import TZ

# Kolom QC + biomarker dari BiomarkerResult.metrics (nama kolom = nama di atensio_biomarker).
QC_COLUMNS = ["durasi_stimulus_s", "n_sampel", "rasio_sampel_valid", "rasio_stimulus_dilihat", "sampling_hz",
              "error_validasi_awal_px", "error_validasi_akhir_px", "pergeseran_validasi_px", "kepala_bergeser_persen"]
METRIC_COLUMNS = list(BIOMARKERS) + ["glance_count_total"]

SESSION_COLUMNS = [
    "kode_subjek", "sesi_ke", "sesi_id", "site", "waktu_mulai", "waktu_rekam", "usia_tahun", "kelompok_usia",
    "jenis_kelamin", "status", "sumber_gaze", "dikecualikan", "alasan_eksklusi",
    "kalibrasi_ambang_px", "kalibrasi_percobaan", "kalibrasi_error_px", "validasi_akhir_error_px", "pergeseran_px",
    "jarak_estimasi_cm", "n_sampel_total", "n_sampel_stimulus", "durasi_stimulus_s_header",
    "ekstraksi_status", "ekstraktor_versi", "qc_lolos", "qc_alasan",
    *QC_COLUMNS, *METRIC_COLUMNS,
    "label_akhir", "label_n_asd", "label_n_td", "label_n_tidak_yakin", "label_n_penilai",
    "file_rekaman", "sha256",
]


def iso_local(dt: datetime | None) -> str:
    if dt is None:
        return ""
    if dt.tzinfo is None:          # SQLite: tanpa zona -> UTC
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(TZ).isoformat(timespec="seconds")


def _csv_text(header: list[str], rows: list[list]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    w.writerows(rows)
    return buf.getvalue()


def _cell(v) -> object:
    if v is None:
        return ""
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, float) and v != v:   # NaN
        return ""
    return v


def raw_name(s: ScreeningSession) -> str:
    return f"rekaman/{s.subject.code}_sesi{s.session_no}_{s.uuid[:8]}.csv"


def write_export(db: Session, path: str, include_raw: bool = True) -> dict[str, int]:
    sessions = list(db.scalars(
        select(ScreeningSession)
        .options(selectinload(ScreeningSession.subject).selectinload(Subject.labels),
                 selectinload(ScreeningSession.site),
                 selectinload(ScreeningSession.recording).defer(SessionRecording.csv),
                 selectinload(ScreeningSession.results.and_(BiomarkerResult.is_current.is_(True)))
                 .defer(BiomarkerResult.fixations),
                 defer(ScreeningSession.meta))
        .order_by(ScreeningSession.subject_id, ScreeningSession.session_no)))

    sess_rows, att_rows = [], []
    for s in sessions:
        r = s.current_result
        m = r.metrics if r else {}
        cons = s.subject.label_consensus()
        rec = s.recording
        sess_rows.append([_cell(v) for v in [
            s.subject.code, s.session_no, s.uuid, s.site.code if s.site else "", iso_local(s.started_at),
            iso_local(s.recorded_at), s.age_years, s.age_group, s.subject.sex, s.status, s.gaze_source,
            s.excluded, s.exclusion_reason, s.calibration_threshold_px, s.attempts_used, s.calibration_error_px,
            s.validation_post_error_px, s.drift_px, s.distance_cm_est, s.n_samples, s.n_stimulus_samples,
            s.stimulus_duration_s, s.extraction_status, r.extractor_version if r else "",
            r.qc_pass if r else "", r.qc_reasons if r else "",
            *[m.get(k) for k in QC_COLUMNS], *[m.get(k) for k in METRIC_COLUMNS],
            cons["label"], cons["asd"], cons["td"], cons["unsure"], cons["raters"],
            raw_name(s) if (rec is not None and include_raw) else "", rec.sha256 if rec else "",
        ]])
        for a in s.calibration_attempts or []:
            att_rows.append([_cell(a.get(k)) for k in (
                "attempt", "error_px", "accuracy_px", "precision_px", "valid_points", "total_points",
                "threshold_px", "pass", "simulated", "distance_cm_est", "at")])
            att_rows[-1][0:0] = [s.subject.code, s.session_no, s.uuid]

    subjects = list(db.scalars(select(Subject).options(selectinload(Subject.labels)).order_by(Subject.id)))
    label_rows = [[_cell(v) for v in (sub.code, l.rater_name, l.label, l.basis,
                                      l.labeled_on.isoformat() if l.labeled_on else "", l.notes,
                                      iso_local(l.updated_at))]
                  for sub in subjects for l in sub.labels]
    deletions = list(db.scalars(select(SubjectDeletion).options(selectinload(SubjectDeletion.deleter))
                                .order_by(SubjectDeletion.id)))
    del_rows = [[_cell(v) for v in (d.subject_code, d.n_sessions, d.n_recordings, d.n_labels, d.reason,
                                    d.reason_note, d.deleter.name if d.deleter else "", iso_local(d.deleted_at))]
                for d in deletions]

    n_raw = 0
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        # utf-8-sig: aman dibuka Excel; pandas.read_csv membuang BOM otomatis.
        def put(name: str, text: str) -> None:
            zf.writestr(name, text.encode("utf-8-sig") if name.endswith(".csv") else text.encode("utf-8"))

        put("dataset_sesi.csv", _csv_text(SESSION_COLUMNS, sess_rows))
        put("kalibrasi_percobaan.csv", _csv_text(
            ["kode_subjek", "sesi_ke", "sesi_id", "percobaan", "error_px", "akurasi_px", "presisi_px", "titik_sah",
             "titik_total", "ambang_px", "lolos", "simulasi", "jarak_estimasi_cm", "waktu"], att_rows))
        put("label_penilai.csv", _csv_text(
            ["kode_subjek", "penilai", "label", "dasar", "tanggal_penilaian", "catatan", "diperbarui"], label_rows))
        put("penghapusan_subjek.csv", _csv_text(
            ["kode_subjek", "n_sesi", "n_rekaman", "n_label", "alasan", "catatan", "dihapus_oleh", "waktu"], del_rows))
        if include_raw:
            for s in sessions:
                if s.recording is None:
                    continue
                text = db.scalar(select(SessionRecording.csv).where(SessionRecording.id == s.recording.id))
                zf.writestr(raw_name(s), text.encode("utf-8"))   # byte sama dengan sha256 di database
                n_raw += 1
        zf.writestr("BACA_SAYA.txt", _readme(len(sess_rows), n_raw, include_raw).encode("utf-8"))
    return {"sessions": len(sess_rows), "attempts": len(att_rows), "labels": len(label_rows),
            "deletions": len(del_rows), "recordings": n_raw}


def _readme(n_sessions: int, n_raw: int, include_raw: bool) -> str:
    groups = ", ".join(f"{k} = {age_group_label(k)}" for k in ("balita", "usia_sd"))
    return f"""Ekspor dataset Atensio
Dibuat: {datetime.now(TZ).isoformat(timespec='seconds')}
Aplikasi {__version__}, ekstraktor biomarker {EXTRACTOR_VERSION}
Sesi: {n_sessions}; rekaman mentah: {n_raw if include_raw else 'tidak disertakan'}

dataset_sesi.csv
  Satu baris per sesi (semua status, termasuk gagal kalibrasi / dibatalkan, untuk
  diagram alur partisipan). Untuk analisis biasanya disaring:
  status == "terekam", dikecualikan == 0, qc_lolos == 1, sumber_gaze == "webgazer".
  Biomarker & QC = hasil ekstraksi TERBARU (is_current), versi di kolom ekstraktor_versi.
  kelompok_usia: {groups}. jenis_kelamin: L / P.
  label_akhir: mayoritas mutlak label psikiater (kosong = belum ada mayoritas).
  kalibrasi_error_px: error validasi awal percobaan yang lolos dan dipakai stimulus.
  Satuan px = piksel panggung stimulus; kecepatan gaze juga dalam lebar panggung/detik.
  Belum ada rentang rujukan klinis untuk biomarker ini.

kalibrasi_percobaan.csv  semua percobaan kalibrasi (lolos dan gagal).
label_penilai.csv        label per psikiater; dasar "replay_gaze" berisiko incorporation bias.
penghapusan_subjek.csv   subjek yang datanya sudah dihapus (data mentahnya tidak ada lagi).
rekaman/                 CSV mentah format_versi 2; sha256 tiap file = kolom sha256.
"""
