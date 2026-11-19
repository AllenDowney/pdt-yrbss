#!/usr/bin/env python3
"""Write the YRBSS data in the common format (STANDARD.md §8).

Reads each release's national fixed-width file in data/raw, laid out by its SAS input
program (build/sadc.py), and writes data/processed/yrbss-<release>-national.parquet with
the variables this repo has records for. pdt.release reads each file back and compares
every cell with the fixed-width file's, so the conversion is lossless.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "build"))

try:
    from pdt.release import data_source, write_release
except ImportError:
    sys.exit("Needs the PublicDataToolkit library: pip install -e ../PublicDataToolkit, "
             "or run through `make data`.")
import sadc  # noqa: E402
import yaml  # noqa: E402


def read(release, table, names):
    source = data_source(ROOT, release, table)
    path = ROOT / source["path"]
    if not path.exists():
        sys.exit(f"{path} is missing; run make download")
    spec = yaml.safe_load((ROOT / "build" / "slice.yaml").read_text())["releases"][release]
    sources = {s["id"]: s for s in yaml.safe_load((ROOT / "sources.yaml").read_text())["sources"]}
    return sadc.read(path, ROOT / sources[spec["input"]]["path"], names), source["id"]


if __name__ == "__main__":
    write_release(ROOT, read)
