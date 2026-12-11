"""Idempotent receipt log for NOA export workbooks other than the herd list.

The herd workbook has its own animal parser. Every other daily export is stored
as a verified file: SHA-256, column headers, and row count. Re-running the same
hash does not write again.
"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path

import polars as pl
import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import Json

FARM_ID = "0320013"
RECEIVED = Path(__file__).resolve().parents[1] / "backend" / "received_files" / FARM_ID
SKIP_TYPES = {"noa_herd", "ICBA_MILK"}
OWNED_PREFIXES = (
    "noa_herd_",
    "noa_allevents_",
    "noa_diagtreat_",
    "noa_insem_",
    "noa_calvings_",
    "noa_abortions_",
    "noa_dryoff_",
    "noa_exits_",
    "noa_milkreviews_",
    "noa_vetvisits_",
)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def summarize(path: Path) -> dict:
    frame = pl.read_excel(path, has_header=False)
    headers = []
    if frame.height > 1:
        headers = ["" if value is None else str(value).strip() for value in frame.row(1)]
    return {
        "rows": max(frame.height - 2, 0),
        "columns": frame.width,
        "headers": headers[:40],
        "title": "" if frame.height == 0 or frame.row(0)[0] is None else str(frame.row(0)[0]),
    }


def ingest_file(path: Path, report_type: str) -> str:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env.local")
    load_dotenv(".env.local")
    url = os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    digest = file_sha256(path)
    summary = summarize(path)
    conn = psycopg2.connect(url, connect_timeout=20)
    cur = conn.cursor()
    try:
        cur.execute(
            """
            INSERT INTO ingestions_log (file_name, file_hash, file_type, status, coverage_report, records_processed)
            VALUES (%s, %s, %s, 'VERIFIED', %s, %s)
            ON CONFLICT (file_hash) DO UPDATE SET
                status = CASE
                    WHEN ingestions_log.status = 'VERIFIED' THEN ingestions_log.status
                    ELSE 'VERIFIED'
                END
            RETURNING status, (xmax = 0) AS inserted
            """,
            (path.name, digest, report_type.upper(), Json(summary), summary["rows"]),
        )
        status, inserted = cur.fetchone()
        conn.commit()
        if not inserted and status == "VERIFIED":
            return "ALREADY_VERIFIED"
        return "VERIFIED"
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("paths", nargs="*")
    args = parser.parse_args()
    paths = [Path(item) for item in args.paths]
    if not paths and RECEIVED.exists():
        for folder in sorted(RECEIVED.iterdir()):
            if not folder.is_dir() or folder.name in SKIP_TYPES:
                continue
            paths.extend(sorted(folder.glob("*.xlsx")))
    paths = [path for path in paths if not path.name.lower().startswith(OWNED_PREFIXES)]
    if not paths:
        print("[NOA_EXPORT] no workbooks to record")
        return 0
    code = 0
    for path in paths:
        report_type = path.parent.name
        try:
            status = ingest_file(path, report_type)
        except Exception as exc:
            print(f"[FAILED] {path.name}: {exc}")
            code = 1
            continue
        print(f"[{status}] {report_type} {path.name}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
