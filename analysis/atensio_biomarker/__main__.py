"""CLI: python -m atensio_biomarker data/*.csv -o hasil/biomarker.csv [--fiksasi hasil/fiksasi]"""
from __future__ import annotations

import argparse
import sys
from dataclasses import fields
from pathlib import Path

import pandas as pd

from . import Params, extract, read_session


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="atensio_biomarker", description="Ekstraksi biomarker gaze dari CSV Atensio.")
    ap.add_argument("csv", nargs="+", help="file CSV hasil export Atensio")
    ap.add_argument("-o", "--output", default="biomarker.csv", help="file hasil (satu baris per sesi)")
    ap.add_argument("--fiksasi", help="folder untuk menyimpan tabel fiksasi per sesi (opsional)")
    for f in fields(Params):
        ap.add_argument("--" + f.name.replace("_", "-"), type=float, default=f.default)
    a = ap.parse_args(argv)

    p = Params(**{f.name: getattr(a, f.name) for f in fields(Params)})
    rows, failed = [], 0
    if a.fiksasi:
        Path(a.fiksasi).mkdir(parents=True, exist_ok=True)
    for path in a.csv:
        try:
            row, fix = extract(read_session(path), p)
        except Exception as e:  # satu file rusak tidak menghentikan sisanya
            failed += 1
            print(f"GAGAL  {path}: {e}", file=sys.stderr)
            continue
        rows.append(row)
        if a.fiksasi:
            fix.to_csv(Path(a.fiksasi) / (Path(path).stem + "_fiksasi.csv"), index=False)
        status = "lolos QC" if row["qc_lolos"] else "TIDAK lolos QC: " + row["qc_alasan"]
        print(f"OK     {row['kode_subjek'] or path}: SPI={row['spi']}, fiksasi={row['fix_count_total']}, {status}")

    if rows:
        pd.DataFrame(rows).to_csv(a.output, index=False)
        print(f"\n{len(rows)} sesi -> {a.output}" + (f" ({failed} gagal)" if failed else ""))
    return 1 if failed and not rows else 0


if __name__ == "__main__":
    sys.exit(main())
