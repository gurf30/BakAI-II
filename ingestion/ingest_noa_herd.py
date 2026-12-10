"""Deterministic ingest of a NOA herd workbook (noa_herd_*.xlsx) for farm 0320013.

The parser reads the fixed column layout of the NOA screen
"הצגת נתונים וטיפול בבני בקר", validates every row with Pydantic, and
upserts animals, the current herd state, and one HERD_SNAPSHOT event per
animal per report date. Re-running the same file hash is a no-op.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from datetime import date, datetime, timezone
from pathlib import Path

import polars as pl
import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import Json, execute_values
from pydantic import BaseModel, ConfigDict, Field, field_validator

FARM_ID = "0320013"
FILE_TYPE = "NOA_HERD"
SOURCE_SYSTEM = "NOA_HERD"
EVENT_CATEGORY = "HERD_SNAPSHOT"
YES = "\u05db\u05df"

EXPECTED_HEADERS = [
    "#",
    "\u05de\u05e1\u05e4\u05e8 \u05e7\u05d1\u05d5\u05e6\u05d4",
    "\u05d6\u05d9\u05d4\u05d5\u05d9 \u05d1\u05df-\u05d1\u05e7\u05e8",
    "\u05de\u05de\u05e9\u05dc\u05ea\u05d9",
    "\u05de\u05d9\u05df",
    "\u05ea\u05d7\u05dc\u05d5\u05d1\u05d4",
    "\u05e9\u05dd \u05e7\u05d1\u05d5\u05e6\u05d4",
    "\u05de\u05e1\u05e4\u05e8 \u05ea\u05d2",
    "\u05d9\u05de\u05d9 \u05d7\u05dc\u05d9\u05d1\u05d4",
    "\u05d4\u05e4\u05e1\u05e7\u05ea \u05d4\u05d6\u05e8\u05e2\u05d4",
    "\u05de\u05e1\u05d5\u05de\u05e0\u05ea \u05dc\u05d9\u05e6\u05d9\u05d0\u05d4",
    "\u05de\u05e1 \u05d4\u05d6\u05e8 \u05d0\u05d7\u05e8\u05d5\u05e0\u05d4",
    "\u05d9\u05de\u05d9\u05dd \u05de\u05d4\u05d6\u05e8\u05e2\u05d4",
    "\u05d9\u05de\u05d9\u05dd \u05d1\u05d4\u05e8\u05d9\u05d5\u05df",
    "\u05d9\u05de\u05d9\u05dd \u05de\u05d3\u05e8\u05d9\u05e9\u05d4",
    "\u05e8\u05ea\"\u05e1 \u05d0\u05d7\u05e8\u05d5\u05df",
    "\u05de\u05de\u05d5\u05e6\u05e2 \u05d7\u05dc\u05d1 \u05d9\u05d5\u05de\u05d9",
    "\u05d7\u05dc\u05d1 \u05d9\u05d5\u05de\u05d9 \u05d0\u05d7\u05e8\u05d5\u05df",
    "\u05d7\u05de\"\u05de \u05e9\u05d1\u05d5\u05e2\u05d9",
    "\u05d7\u05de\"\u05de \u05de\u05d5\u05d0\u05e8\u05da",
    "\u05d2\u05d9\u05dc \u05d1\u05d7\u05d5\u05d3\u05e9",
    "\u05de\u05d7\u05dc\u05d5\u05ea \u05de\u05d3\u05d1\u05e7\u05d5\u05ea",
]

SEX_MAP = {"\u05e0": "F", "\u05d6": "M"}
TITLE_DATE = re.compile(r"(\d{2})/(\d{2})/(\d{4})")
RECEIVED_DIR = (
    Path(__file__).resolve().parents[1]
    / "backend"
    / "received_files"
    / FARM_ID
    / "noa_herd"
)


def _text(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _number(value):
    text = _text(value).replace(",", "")
    if not text:
        return None
    return float(text)


def _whole(value):
    number = _number(value)
    if number is None:
        return None
    return int(number)


def _yes(value) -> bool:
    return _text(value) == YES


class NoaHerdRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row_no: int = Field(ge=1)
    group_no: str = Field(min_length=1, max_length=20)
    farm_tag: str = Field(min_length=1, max_length=20)
    gov_id: str = Field(pattern=r"^\d{6,20}$")
    sex: str | None = None
    lactation: int | None = Field(default=None, ge=0, le=20)
    group_name: str | None = Field(default=None, max_length=50)
    ear_tag: str | None = Field(default=None, max_length=30)
    days_in_milk: int | None = Field(default=None, ge=0, le=2000)
    breeding_stopped: bool = False
    marked_for_exit: bool = False
    last_insemination_no: int | None = Field(default=None, ge=0, le=50)
    days_since_insemination: int | None = Field(default=None, ge=0, le=2000)
    days_pregnant: int | None = Field(default=None, ge=0, le=400)
    days_since_heat: int | None = Field(default=None, ge=0, le=2000)
    last_scc: float | None = Field(default=None, ge=0)
    avg_daily_milk: float | None = Field(default=None, ge=0, le=120)
    last_daily_milk: float | None = Field(default=None, ge=0, le=120)
    weekly_ecm: float | None = Field(default=None, ge=0, le=120)
    extended_ecm: float | None = Field(default=None, ge=0)
    age_months: float | None = Field(default=None, ge=0, le=300)
    infectious_diseases: str | None = Field(default=None, max_length=80)

    @field_validator("sex", mode="before")
    @classmethod
    def normalize_sex(cls, value):
        text = _text(value)
        if not text:
            return None
        mapped = SEX_MAP.get(text)
        if mapped is None:
            raise ValueError(f"unknown sex {text!r}")
        return mapped

    @field_validator("group_name", "ear_tag", "infectious_diseases", mode="before")
    @classmethod
    def blank_to_none(cls, value):
        text = _text(value)
        return text or None


class HerdWorkbook(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    file_hash: str
    report_date: date
    rows: list[NoaHerdRow]
    rejected: list[dict]


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_report_date(title: str, path: Path) -> date:
    match = TITLE_DATE.search(title or "")
    if match:
        day, month, year = (int(match.group(i)) for i in (1, 2, 3))
        return date(year, month, day)
    named = re.search(r"noa_herd_(\d{4})(\d{2})(\d{2})", path.name)
    if named:
        return date(int(named.group(1)), int(named.group(2)), int(named.group(3)))
    raise ValueError(f"report date missing from title and filename: {path.name}")


def parse_noa_herd_xlsx(path: Path) -> HerdWorkbook:
    frame = pl.read_excel(path, has_header=False)
    if frame.height < 3 or frame.width < len(EXPECTED_HEADERS):
        raise ValueError(f"{path.name} does not have the NOA herd table shape")

    headers = [_text(value) for value in frame.row(1)[: len(EXPECTED_HEADERS)]]
    if headers != EXPECTED_HEADERS:
        raise ValueError(
            "unexpected NOA herd headers: " + json.dumps(headers, ensure_ascii=False)
        )

    report_date = parse_report_date(_text(frame.row(0)[0]), path)
    rows_by_gov: dict[str, NoaHerdRow] = {}
    rejected: list[dict] = []

    for index in range(2, frame.height):
        raw = list(frame.row(index))
        if not _text(raw[2]) and not _text(raw[3]):
            continue
        payload = {
            "row_no": _whole(raw[0]) or (index - 1),
            "group_no": _text(raw[1]),
            "farm_tag": _text(raw[2]),
            "gov_id": _text(raw[3]),
            "sex": raw[4],
            "lactation": _whole(raw[5]),
            "group_name": raw[6],
            "ear_tag": raw[7],
            "days_in_milk": _whole(raw[8]),
            "breeding_stopped": _yes(raw[9]),
            "marked_for_exit": _yes(raw[10]),
            "last_insemination_no": _whole(raw[11]),
            "days_since_insemination": _whole(raw[12]),
            "days_pregnant": _whole(raw[13]),
            "days_since_heat": _whole(raw[14]),
            "last_scc": _number(raw[15]),
            "avg_daily_milk": _number(raw[16]),
            "last_daily_milk": _number(raw[17]),
            "weekly_ecm": _number(raw[18]),
            "extended_ecm": _number(raw[19]),
            "age_months": _number(raw[20]),
            "infectious_diseases": raw[21],
        }
        try:
            row = NoaHerdRow.model_validate(payload)
        except Exception as exc:
            rejected.append({"excel_row": index + 1, "gov_id": _text(raw[3]), "error": str(exc)})
            continue
        rows_by_gov[row.gov_id] = row

    return HerdWorkbook(
        path=str(path),
        file_hash=file_sha256(path),
        report_date=report_date,
        rows=list(rows_by_gov.values()),
        rejected=rejected,
    )


def _connect():
    load_dotenv(Path(__file__).resolve().parents[1] / ".env.local")
    load_dotenv(".env.local")
    url = os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return psycopg2.connect(url, connect_timeout=20)


def ingest_workbook(path: Path) -> dict:
    parsed = parse_noa_herd_xlsx(path)
    if not parsed.rows:
        raise RuntimeError(f"{path.name} produced no valid herd rows")

    conn = _connect()
    cur = conn.cursor()
    try:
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
            (path.name, parsed.file_hash, FILE_TYPE, datetime.combine(parsed.report_date, datetime.min.time(), timezone.utc)),
        )
        ingestion_id, status = cur.fetchone()
        if status == "VERIFIED":
            conn.rollback()
            return {
                "file": path.name,
                "status": "ALREADY_VERIFIED",
                "sha256": parsed.file_hash,
                "rows": 0,
            }

        animal_rows = [
            (
                row.gov_id,
                row.farm_tag,
                row.sex,
                "ACTIVE",
                row.group_name,
            )
            for row in parsed.rows
        ]
        execute_values(
            cur,
            """
            INSERT INTO animals (gov_id, farm_tag, sex, herd_status, current_group)
            VALUES %s
            ON CONFLICT (gov_id) DO UPDATE SET
                farm_tag = EXCLUDED.farm_tag,
                sex = COALESCE(EXCLUDED.sex, animals.sex),
                herd_status = 'ACTIVE',
                current_group = COALESCE(EXCLUDED.current_group, animals.current_group),
                updated_at = NOW()
            """,
            animal_rows,
        )
        cur.execute(
            "SELECT gov_id, animal_uuid FROM animals WHERE gov_id = ANY(%s)",
            ([row.gov_id for row in parsed.rows],),
        )
        uuids = {gov_id: animal_uuid for gov_id, animal_uuid in cur.fetchall()}
        missing = [row.gov_id for row in parsed.rows if row.gov_id not in uuids]
        if missing:
            raise RuntimeError(f"animals missing after upsert: {missing[:5]}")

        state_rows = []
        event_rows = []
        freshness = {
            "source": SOURCE_SYSTEM,
            "farm_id": FARM_ID,
            "report_date": parsed.report_date.isoformat(),
            "file": path.name,
            "sha256": parsed.file_hash,
        }
        event_at = datetime.combine(parsed.report_date, datetime.min.time(), timezone.utc)
        for row in parsed.rows:
            reason = "marked_for_exit" if row.marked_for_exit else None
            state_rows.append(
                (
                    uuids[row.gov_id],
                    row.farm_tag,
                    "ACTIVE",
                    row.group_name,
                    parsed.report_date if row.last_daily_milk is not None else None,
                    row.last_daily_milk,
                    SOURCE_SYSTEM if row.last_daily_milk is not None else None,
                    Json(freshness),
                    row.marked_for_exit,
                    reason,
                )
            )
            event_rows.append(
                (
                    uuids[row.gov_id],
                    EVENT_CATEGORY,
                    event_at,
                    SOURCE_SYSTEM,
                    ingestion_id,
                    row.last_daily_milk,
                    Json(row.model_dump()),
                )
            )

        execute_values(
            cur,
            """
            INSERT INTO cattle_master_state (
                animal_uuid, farm_tag, herd_status, current_group,
                last_milk_date, last_daily_yield, last_milk_source,
                data_freshness, needs_review, review_reason
            ) VALUES %s
            ON CONFLICT (animal_uuid) DO UPDATE SET
                farm_tag = EXCLUDED.farm_tag,
                herd_status = EXCLUDED.herd_status,
                current_group = COALESCE(EXCLUDED.current_group, cattle_master_state.current_group),
                last_milk_date = COALESCE(EXCLUDED.last_milk_date, cattle_master_state.last_milk_date),
                last_daily_yield = COALESCE(EXCLUDED.last_daily_yield, cattle_master_state.last_daily_yield),
                last_milk_source = COALESCE(EXCLUDED.last_milk_source, cattle_master_state.last_milk_source),
                data_freshness = EXCLUDED.data_freshness,
                needs_review = EXCLUDED.needs_review,
                review_reason = EXCLUDED.review_reason,
                updated_at = NOW()
            """,
            state_rows,
        )
        execute_values(
            cur,
            """
            INSERT INTO events_ledger (
                animal_uuid, event_category, event_date, source_system,
                ingestion_id, numeric_value, payload
            ) VALUES %s
            ON CONFLICT (animal_uuid, event_category, event_date, source_system)
            DO UPDATE SET
                ingestion_id = EXCLUDED.ingestion_id,
                numeric_value = EXCLUDED.numeric_value,
                payload = EXCLUDED.payload
            """,
            event_rows,
        )
        coverage = {
            "farm_id": FARM_ID,
            "accepted": len(parsed.rows),
            "rejected": len(parsed.rejected),
            "marked_for_exit": sum(1 for row in parsed.rows if row.marked_for_exit),
            "rejected_rows": parsed.rejected[:20],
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
            "status": "VERIFIED",
            "sha256": parsed.file_hash,
            "rows": len(parsed.rows),
            "rejected": len(parsed.rejected),
            "report_date": parsed.report_date.isoformat(),
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingest NOA herd workbooks for farm 0320013")
    parser.add_argument("paths", nargs="*", help="xlsx files; default is the received noa_herd inbox")
    parser.add_argument("--parse-only", action="store_true", help="validate the workbook and do not write to the database")
    args = parser.parse_args(argv)
    paths = [Path(item) for item in args.paths] if args.paths else sorted(RECEIVED_DIR.glob("noa_herd_*.xlsx"))
    if not paths:
        print(f"[NOA_HERD] no workbooks in {RECEIVED_DIR}")
        return 0

    exit_code = 0
    for path in paths:
        if args.parse_only:
            parsed = parse_noa_herd_xlsx(path)
            print(
                f"[PARSE] {path.name} date={parsed.report_date.isoformat()} "
                f"rows={len(parsed.rows)} rejected={len(parsed.rejected)} sha256={parsed.file_hash[:12]}"
            )
            continue
        try:
            result = ingest_workbook(path)
        except Exception as exc:
            print(f"[FAILED] {path.name}: {exc}")
            exit_code = 1
            continue
        print(
            f"[{result['status']}] {result['file']} rows={result['rows']} sha256={result['sha256'][:12]}"
        )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
