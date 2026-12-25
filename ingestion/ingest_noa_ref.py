"""Deterministic, idempotent ingest of NOA reference & system tables (noa_ref_*.xlsx).

Reads Excel exports produced by edge_agent/robot_runner/ref_tables/Bakai2_GenericExport.ps1,
validates structure with Polars + Pydantic, enriches metadata from noa_tables_catalog.json,
and stores both table metadata (farm_reference_tables) and normalized rows (farm_reference_rows)
in Neon PostgreSQL so farm rules (groups, medicines, diagnoses, vets, inseminators, etc.)
are available to the backend and AI agent.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import threading
import time
from datetime import date, datetime, timezone
from pathlib import Path

import polars as pl
import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import Json, execute_values
from pydantic import BaseModel, ConfigDict, Field

FARM_ID = "0320013"
FILE_TYPE = "NOA_REF"
CATALOG_PATH = (
    Path(__file__).resolve().parents[1]
    / "edge_agent"
    / "robot_runner"
    / "ref_tables"
    / "noa_tables_catalog.json"
)
RECEIVED_NOA_EXPORT = (
    Path(__file__).resolve().parents[1]
    / "backend"
    / "received_files"
    / FARM_ID
    / "NOA_EXPORT"
)
RECEIVED_NOA_REF = (
    Path(__file__).resolve().parents[1]
    / "backend"
    / "received_files"
    / FARM_ID
    / "noa_ref"
)

TITLE_DATE_RE = re.compile(r"(\d{2})/(\d{2})/(\d{4})")
FILENAME_KEY_RE = re.compile(r"^noa_ref_([a-z0-9_]+?)_(\d{8})_\d{6}\.xlsx$", re.IGNORECASE)

CODE_COLUMN_CANDIDATES = (
    "קוד קבוצה",
    "קוד תרופה",
    "קוד",
    "מספר",
    "קוד אבחנה",
    "קוד טיפול",
    "קוד מזריע",
    "קוד פרה",
    "קוד סיבה",
    "מזהה",
)
NAME_COLUMN_CANDIDATES = (
    "שם קבוצה",
    "שם תרופה",
    "שם טבלה",
    "שם",
    "שם מזריע",
    "שם רופא",
    "שם עובד",
    "שם ספק",
    "שם מזון",
    "תאור",
    "תיאור",
    "אבחנה",
    "טיפול",
)


class RefRowModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row_index: int = Field(ge=1)
    item_code: str | None = Field(default=None, max_length=64)
    item_name: str | None = None
    is_active: bool | None = None
    row_data: dict[str, str | None]


class RefWorkbook(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    file_hash: str
    table_key: str
    title: str
    report_date: date | None
    headers: list[str]
    rows: list[RefRowModel]


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_catalog() -> dict[str, dict]:
    if not CATALOG_PATH.exists():
        return {}
    entries = json.loads(CATALOG_PATH.read_text(encoding="utf-8-sig"))
    by_key: dict[str, dict] = {}
    for entry in entries:
        prefix = str(entry.get("prefix", "")).lower()
        key = prefix[len("noa_ref_"):] if prefix.startswith("noa_ref_") else prefix
        if key:
            by_key[key] = entry
    return by_key


def _pick_first(row_dict: dict[str, str | None], candidates: tuple[str, ...]) -> str | None:
    for col in candidates:
        if col in row_dict and row_dict[col]:
            return row_dict[col]
    # Fallback: substring match on headers
    for col, val in row_dict.items():
        if val and any(tok in col for tok in ("קוד", "מספר")):
            return val
    return None


def _pick_name(row_dict: dict[str, str | None]) -> str | None:
    for col in NAME_COLUMN_CANDIDATES:
        if col in row_dict and row_dict[col]:
            return row_dict[col]
    for col, val in row_dict.items():
        if val and ("שם" in col or "תאור" in col or "תיאור" in col):
            return val
    # Fallback: second non-empty column if available
    non_empty = [v for v in row_dict.values() if v]
    return non_empty[1] if len(non_empty) > 1 else (non_empty[0] if non_empty else None)


def _infer_active(row_dict: dict[str, str | None]) -> bool | None:
    for col in ("זמין לשימוש", "בשימוש רפתן", "פעיל"):
        if col in row_dict and row_dict[col] is not None:
            val = row_dict[col].strip()
            if val in ("1", "כן", "true", "True"):
                return True
            if val in ("0", "לא", "false", "False"):
                return False
    return None


def _detect_table_key_and_date(path: Path, title: str, headers: list[str]) -> tuple[str, date | None]:
    m = FILENAME_KEY_RE.match(path.name)
    table_key = m.group(1).lower() if m else path.stem.lower()

    # Guard: preliminary 10186 index workbook had prefix noa_ref_inseminators
    if "רשימת טבלאות המערכת" in title or headers == ["קוד", "שם טבלה"]:
        table_key = "system_tables_index"

    tm = TITLE_DATE_RE.search(title or "")
    if tm:
        d, mo, y = (int(tm.group(i)) for i in (1, 2, 3))
        return table_key, date(y, mo, d)
    if m:
        ds = m.group(2)
        return table_key, date(int(ds[:4]), int(ds[4:6]), int(ds[6:8]))
    return table_key, None


def parse_noa_ref_xlsx(path: Path) -> RefWorkbook:
    frame = pl.read_excel(path, has_header=False)
    if frame.height < 2 or frame.width < 1:
        raise ValueError(f"{path.name} is empty or has no header row")

    title = _text(frame.row(0)[0])
    raw_headers = [_text(v) for v in frame.row(1)]
    while raw_headers and not raw_headers[-1]:
        raw_headers.pop()
    if not raw_headers:
        raise ValueError(f"{path.name} has empty headers on row 2")

    # Deduplicate header names if any blank/duplicate header exists
    headers: list[str] = []
    seen: dict[str, int] = {}
    for idx, h in enumerate(raw_headers):
        base = h or f"col_{idx + 1}"
        count = seen.get(base, 0) + 1
        seen[base] = count
        headers.append(base if count == 1 else f"{base}_{count}")

    table_key, report_date = _detect_table_key_and_date(path, title, headers)

    rows: list[RefRowModel] = []
    for r_idx in range(2, frame.height):
        raw = list(frame.row(r_idx))[: len(headers)]
        row_dict = {
            headers[i]: (_text(raw[i]) or None) if i < len(raw) else None
            for i in range(len(headers))
        }
        if not any(v is not None for v in row_dict.values()):
            continue
        rows.append(
            RefRowModel(
                row_index=len(rows) + 1,
                item_code=_pick_first(row_dict, CODE_COLUMN_CANDIDATES),
                item_name=_pick_name(row_dict),
                is_active=_infer_active(row_dict),
                row_data=row_dict,
            )
        )

    return RefWorkbook(
        path=str(path),
        file_hash=file_sha256(path),
        table_key=table_key,
        title=title,
        report_date=report_date,
        headers=headers,
        rows=rows,
    )


def _connect(farm_id: str | None = None):
    from ingestion.db_conn import get_farm_ingestion_conn

    return get_farm_ingestion_conn(farm_id, connect_timeout=20)


_REF_SCHEMA_READY_FARMS: set[str] = set()
_REF_SCHEMA_LOCK = threading.Lock()
_REF_ADVISORY_LOCK_KEY = 7287238


def ensure_ref_schema(cur, farm_id: str | None = None) -> None:
    schema_key = (farm_id or "__default__").strip() or "__default__"
    if schema_key in _REF_SCHEMA_READY_FARMS:
        return
    with _REF_SCHEMA_LOCK:
        if schema_key in _REF_SCHEMA_READY_FARMS:
            return
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS farm_reference_tables (
                table_key VARCHAR(64) PRIMARY KEY,
                catalog_name VARCHAR(80),
                title TEXT,
                hebrew_name TEXT,
                command_id INT,
                headers JSONB NOT NULL,
                row_count INT NOT NULL DEFAULT 0,
                report_date DATE,
                source_file TEXT,
                ingestion_id UUID REFERENCES ingestions_log(ingestion_id),
                updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS farm_reference_rows (
                ref_row_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                table_key VARCHAR(64) NOT NULL REFERENCES farm_reference_tables(table_key) ON DELETE CASCADE,
                row_index INT NOT NULL,
                item_code VARCHAR(64),
                item_name TEXT,
                is_active BOOLEAN,
                row_data JSONB NOT NULL,
                updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
                UNIQUE (table_key, row_index)
            );

            CREATE INDEX IF NOT EXISTS idx_farm_ref_rows_table_code
                ON farm_reference_rows (table_key, item_code);
            CREATE INDEX IF NOT EXISTS idx_farm_ref_rows_table_name
                ON farm_reference_rows (table_key, item_name);
            """
        )
        _REF_SCHEMA_READY_FARMS.add(schema_key)


def _ingest_workbook_once(
    path: Path,
    parsed: RefWorkbook,
    catalog_name: str,
    hebrew_name: str,
    command_id: int | None,
    farm_id: str | None = None,
) -> dict:
    conn = _connect(farm_id)
    cur = conn.cursor()
    try:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (_REF_ADVISORY_LOCK_KEY,))
        ensure_ref_schema(cur, farm_id=farm_id)
        exported_at = (
            datetime.combine(parsed.report_date, datetime.min.time(), timezone.utc)
            if parsed.report_date
            else None
        )
        cur.execute(
            """
            INSERT INTO ingestions_log
                (file_name, file_hash, file_type, status, source_exported_at)
            VALUES (%s, %s, %s, 'PROCESSING', %s)
            ON CONFLICT (file_hash) DO UPDATE SET
                status = CASE
                    WHEN ingestions_log.status = 'VERIFIED' THEN ingestions_log.status
                    ELSE 'PROCESSING'
                END,
                file_name = EXCLUDED.file_name,
                file_type = EXCLUDED.file_type
            RETURNING ingestion_id, status
            """,
            (path.name, parsed.file_hash, f"NOA_REF_{parsed.table_key.upper()}", exported_at),
        )
        ingestion_id, status = cur.fetchone()
        if status == "VERIFIED":
            cur.execute(
                "SELECT 1 FROM farm_reference_tables WHERE table_key = %s",
                (parsed.table_key,),
            )
            if cur.fetchone():
                conn.rollback()
                return {
                    "file": path.name,
                    "table_key": parsed.table_key,
                    "status": "ALREADY_VERIFIED",
                    "sha256": parsed.file_hash,
                    "rows": 0,
                }

        cur.execute(
            """
            INSERT INTO farm_reference_tables (
                table_key, catalog_name, title, hebrew_name, command_id,
                headers, row_count, report_date, source_file, ingestion_id, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
            ON CONFLICT (table_key) DO UPDATE SET
                catalog_name = EXCLUDED.catalog_name,
                title = EXCLUDED.title,
                hebrew_name = EXCLUDED.hebrew_name,
                command_id = COALESCE(EXCLUDED.command_id, farm_reference_tables.command_id),
                headers = EXCLUDED.headers,
                row_count = EXCLUDED.row_count,
                report_date = EXCLUDED.report_date,
                source_file = EXCLUDED.source_file,
                ingestion_id = EXCLUDED.ingestion_id,
                updated_at = NOW()
            """,
            (
                parsed.table_key,
                catalog_name,
                parsed.title,
                hebrew_name,
                command_id,
                Json(parsed.headers),
                len(parsed.rows),
                parsed.report_date,
                path.name,
                ingestion_id,
            ),
        )

        cur.execute("DELETE FROM farm_reference_rows WHERE table_key = %s", (parsed.table_key,))
        if parsed.rows:
            execute_values(
                cur,
                """
                INSERT INTO farm_reference_rows (
                    table_key, row_index, item_code, item_name, is_active, row_data
                ) VALUES %s
                """,
                [
                    (
                        parsed.table_key,
                        r.row_index,
                        r.item_code,
                        r.item_name,
                        r.is_active,
                        Json(r.row_data),
                    )
                    for r in parsed.rows
                ],
            )

        coverage = {
            "farm_id": FARM_ID,
            "table_key": parsed.table_key,
            "rows": len(parsed.rows),
            "headers": parsed.headers,
        }
        cur.execute(
            """
            UPDATE ingestions_log
            SET status = 'VERIFIED', records_processed = %s, coverage_report = %s
            WHERE ingestion_id = %s
            """,
            (len(parsed.rows), Json(coverage), ingestion_id),
        )
        conn.commit()
        return {
            "file": path.name,
            "table_key": parsed.table_key,
            "status": "VERIFIED",
            "sha256": parsed.file_hash,
            "rows": len(parsed.rows),
            "report_date": parsed.report_date.isoformat() if parsed.report_date else None,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def ingest_workbook(path: Path, farm_id: str | None = None) -> dict:
    parsed = parse_noa_ref_xlsx(path)
    catalog = load_catalog()
    meta = catalog.get(parsed.table_key, {})
    catalog_name = meta.get("name") or parsed.table_key
    hebrew_name = meta.get("description") or parsed.title or parsed.table_key
    command_id = meta.get("command_id")

    for attempt in range(4):
        try:
            return _ingest_workbook_once(path, parsed, catalog_name, hebrew_name, command_id, farm_id=farm_id)
        except psycopg2.errors.DeadlockDetected:
            if attempt == 3:
                raise
            time.sleep(0.35 * (attempt + 1))


def discover(paths: list[str]) -> list[Path]:
    if paths:
        return [Path(p) for p in paths]
    found: list[Path] = []
    for folder in (RECEIVED_NOA_REF, RECEIVED_NOA_EXPORT):
        if folder.exists():
            found.extend(sorted(folder.glob("noa_ref_*.xlsx")))
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingest NOA reference/system tables (noa_ref_*.xlsx)")
    parser.add_argument("paths", nargs="*")
    parser.add_argument("--parse-only", action="store_true")
    args = parser.parse_args(argv)

    paths = discover(args.paths)
    if not paths:
        print("[NOA_REF] no reference workbooks found")
        return 0

    exit_code = 0
    for path in paths:
        try:
            if args.parse_only:
                parsed = parse_noa_ref_xlsx(path)
                print(
                    f"[PARSED] key={parsed.table_key} file={path.name} "
                    f"rows={len(parsed.rows)} cols={len(parsed.headers)}"
                )
                continue
            res = ingest_workbook(path)
            print(
                f"[{res['status']}] key={res['table_key']} file={res['file']} "
                f"rows={res['rows']} sha256={res['sha256'][:12]}"
            )
        except Exception as exc:
            print(f"[FAILED] {path.name}: {exc}")
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
