import pytest

from atensio_web.gazecsv import CsvError, GazeCsv
from atensio_web.protocol import age_group, evaluate_calibration, fmt_id


def test_age_groups():
    assert [age_group(a) for a in (2, 3, 5, 6, 10, 11)] == [None, "balita", "balita", "usia_sd", "usia_sd", None]


def test_calibration_policy():
    assert evaluate_calibration(180, 3, 1, 180.0, 5, 5)["outcome"] == "lolos"
    d = evaluate_calibration(180, 3, 1, 90.0, 4, 5)
    assert (d["outcome"], d["can_retry"]) == ("ulang", True) and "1 dari 5 titik" in d["reason"]
    d = evaluate_calibration(180, 3, 3, None, 0, 5)
    assert (d["outcome"], d["stop"]) == ("dihentikan", True)


def test_gaze_csv_parse():
    csv = ("# format_versi,2\n# aoi_sosial_xywh,0;0;640;720\n# catatan,a,b\n\n"
           "t_ms,wg_ms,fase,video_time_s,valid,gaze_x,gaze_y,stage_x,stage_y,aoi,head_dx,head_dy,head_scale\n"
           "0,,fiksasi,,1,10,20,10,20,social,,,\n33,,stimulus,0.000,0,,,,,,,,\n"
           "66,,stimulus,0.033,1,700,300,650,300,geometric,0.1,0.2,0.95\n")
    p = GazeCsv.parse(csv)
    assert p.format_version == 2 and p.meta["catatan"] == "a,b"
    assert p.meta_box("aoi_sosial_xywh") == {"x": 0, "y": 0, "w": 640, "h": 720}
    assert len(p.stimulus_rows) == 2
    recs = list(p.sample_records(7))
    assert recs[1]["valid"] is False and recs[1]["stage_x"] is None
    assert recs[2]["stage_x"] == 650.0 and recs[2]["aoi"] == "geometric"
    with pytest.raises(CsvError):
        GazeCsv.parse("# format_versi,2\nt_ms,fase\n1,stimulus\n")


def test_fmt_id():
    assert fmt_id(1234.5, 1) == "1.234,5"


def test_migration_matches_models(tmp_path):
    """Skema hasil migrasi Alembic = skema model (tidak ada perubahan yang lupa dimigrasi)."""
    from alembic import command
    from alembic.config import Config
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from sqlalchemy import create_engine
    from atensio_web.config import BASE_DIR
    from atensio_web.db import Base
    eng = create_engine(f"sqlite:///{tmp_path/'m.db'}")
    cfg = Config(str(BASE_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BASE_DIR / "migrations"))
    with eng.begin() as conn:
        cfg.attributes["connection"] = conn
        cfg.attributes["configure_logger"] = False
        command.upgrade(cfg, "head")
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []
