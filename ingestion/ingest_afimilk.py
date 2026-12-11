"""Deterministic, idempotent ingest of AfiFarm feed-efficiency CSV reports
('יעילות הזנה כל הפרות 2 DD-MM-YYYY HH-MM.csv') for farm 0320013.

The report uses a multi-row Hebrew header (typically 4 lines) encoded in
Windows-1255 (or UTF-8), with '--' representing missing values. Every row is
loaded via Polars, validated with Pydantic, and upserted idempotently into
afimilk_daily_metrics keyed by (farm_tag, report_date, report_slot).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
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
FILE_TYPE = "AFIMILK_FEED"
DEFAULT_SOURCE_DIR = Path(r"C:\AIShare\AFIShare")
FILENAME_TS_RE = re.compile(r"(\d{2})-(\d{2})-(\d{4})\s+(\d{2})-(\d{2})")

COLUMN_NAMES = [
    "row_no",
    "farm_tag",
    "group_no",
    "lactation",
    "days_in_milk",
    "insem_count",
    "days_after_insem",
    "gynecological_status",
    "daily_yield",
    "total_milk_yield",
    "ecm_today",
    "ecm_lactation",
    "daily_fat",
    "avg_fat_lactation",
    "daily_protein",
    "avg_protein_lactation",
    "peak_milk_yield",
    "persistency_pct",
    "intake_day_minus_1",
    "intake_day_minus_2",
    "iof_21_49",
    "iof_21_70",
    "iof_21_98",
    "iof_21_147",
    "rumination_minutes",
    "eating_minutes",
    "dry_quarter",
]


def _clean_text(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text == "--":
        return None
    return text


def _clean_float(value) -> float | None:
    text = _clean_text(value)
    if text is None:
        return None
    return float(text.replace(",", ""))


def _clean_int(value) -> int | None:
    num = _clean_float(value)
    if num is None:
        return None
    return int(round(num))


class AfiMilkFeedRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row_no: int = Field(ge=1)
    farm_tag: str = Field(min_length=1, max_length=20)
    group_no: str | None = Field(default=None, max_length=20)
    lactation: int | None = Field(default=None, ge=0, le=25)
    days_in_milk: int | None = Field(default=None, ge=0, le=2500)
    insem_count: int | None = Field(default=None, ge=0, le=60)
    days_after_insem: int | None = Field(default=None, ge=0, le=2500)
    gynecological_status: str | None = Field(default=None, max_length=50)
    daily_yield: float | None = Field(default=None, ge=0, le=150)
    total_milk_yield: float | None = Field(default=None, ge=0)
    ecm_today: float | None = Field(default=None, ge=0, le=150)
    ecm_lactation: float | None = Field(default=None, ge=0)
    daily_fat: float | None = Field(default=None, ge=0, le=15)
    avg_fat_lactation: float | None = Field(default=None, ge=0, le=15)
    daily_protein: float | None = Field(default=None, ge=0, le=15)
    avg_protein_lactation: float | None = Field(default=None, ge=0, le=15)
    peak_milk_yield: float | None = Field(default=None, ge=0, le=150)
    persistency_pct: float | None = Field(default=None, ge=0, le=500)
    intake_day_minus_1: float | None = Field(default=None, ge=-1000, le=1000)
    intake_day_minus_2: float | None = Field(default=None, ge=-1000, le=1000)
    iof_21_49: float | None = None
    iof_21_70: float | None = None
    iof_21_98: float | None = None
    iof_21_147: float | None = None
    rumination_minutes: int | None = Field(default=None, ge=0, le=1440)
    eating_minutes: int | None = Field(default=None, ge=0, le=1440)
    dry_quarter: str | None = Field(default=None, max_length=30)

    @field_validator("farm_tag")
    @classmethod
    def valid_tag(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned.isdigit():
            raise ValueError(f"farm_tag must be numeric: {cleaned!r}")
        return cleaned


class AfiMilkReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    file_hash: str
    report_date: date
    report_slot: str
    report_at: datetime
    rows: list[AfiMilkFeedRow]
    rejected: list[dict]


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def decode_csv_text(raw: bytes) -> str:
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1255", errors="replace")


def parse_report_timestamp(path: Path) -> tuple[date, str, datetime]:
    m = FILENAME_TS_RE.search(path.name)
    if not m:
        raise ValueError(f"Could not parse report date/time from filename: {path.name}")
    day, month, year, hour, minute = (int(m.group(i)) for i in range(1, 6))
    rdate = date(year, month, day)
    rslot = f"{hour:02d}:{minute:02d}"
    rat = datetime(year, month, day, hour, minute, tzinfo=timezone.utc)
    return rdate, rslot, rat


def parse_afimilk_csv(path: Path) -> AfiMilkReport:
    raw = path.read_bytes()
    text = decode_csv_text(raw)
    report_date, report_slot, report_at = parse_report_timestamp(path)

    parsed_csv = list(csv.reader(io.StringIO(text)))
    if len(parsed_csv) < 3:
        raise ValueError(f"{path.name} has too few rows")

    # Verify AfiFarm feed-efficiency header signature across leading header lines
    header_blob = " ".join(" ".join(r) for r in parsed_csv[:5])
    if "פרה" not in header_blob or "ח.מ.מ" not in header_blob:
        raise ValueError(f"{path.name} does not match AfiFarm feed-efficiency header signature")

    # Find first data row (handles 2-row, 3-row, or 4-row wrapped headers)
    data_start = None
    for idx, r in enumerate(parsed_csv[:10]):
        if len(r) >= 27 and r[0].strip().isdigit() and r[1].strip().isdigit():
            data_start = idx
            break
    if data_start is None:
        raise ValueError(f"{path.name} contains no numeric cow rows")

    trimmed_rows = [
        [(r[i] if i < len(r) else "") for i in range(len(COLUMN_NAMES))]
        for r in parsed_csv[data_start:]
        if any(cell.strip() for cell in r)
    ]

    frame = pl.DataFrame(
        trimmed_rows,
        schema={name: pl.Utf8 for name in COLUMN_NAMES},
        orient="row",
    )

    rows_by_tag: dict[str, AfiMilkFeedRow] = {}
    rejected: list[dict] = []

    int_cols = {
        "row_no",
        "lactation",
        "days_in_milk",
        "insem_count",
        "days_after_insem",
        "rumination_minutes",
        "eating_minutes",
    }
    float_cols = {
        "daily_yield",
        "total_milk_yield",
        "ecm_today",
        "ecm_lactation",
        "daily_fat",
        "avg_fat_lactation",
        "daily_protein",
        "avg_protein_lactation",
        "peak_milk_yield",
        "persistency_pct",
        "intake_day_minus_1",
        "intake_day_minus_2",
        "iof_21_49",
        "iof_21_70",
        "iof_21_98",
        "iof_21_147",
    }

    for idx, raw_row in enumerate(frame.iter_rows(named=True)):
        if _clean_text(raw_row.get("farm_tag")) is None:
            continue
        payload: dict = {}
        try:
            for col in COLUMN_NAMES:
                val = raw_row.get(col)
                if col in int_cols:
                    payload[col] = _clean_int(val)
                elif col in float_cols:
                    payload[col] = _clean_float(val)
                else:
                    payload[col] = _clean_text(val)
            model = AfiMilkFeedRow.model_validate(payload)
        except Exception as exc:
            rejected.append({"csv_row": data_start + idx + 1, "farm_tag": raw_row.get("farm_tag"), "error": str(exc)})
            continue
        rows_by_tag[model.farm_tag] = model

    return AfiMilkReport(
        path=str(path),
        file_hash=file_sha256(path),
        report_date=report_date,
        report_slot=report_slot,
        report_at=report_at,
        rows=list(rows_by_tag.values()),
        rejected=rejected,
    )


def _connect():
    load_dotenv(Path(__file__).resolve().parents[1] / ".env.local")
    load_dotenv(".env.local")
    url = os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return psycopg2.connect(url, connect_timeout=20)


def ensure_afimilk_schema(cur) -> None:
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS afimilk_daily_metrics (
            metric_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            animal_uuid UUID REFERENCES animals(animal_uuid),
            farm_tag VARCHAR(20) NOT NULL,
            report_date DATE NOT NULL,
            report_slot VARCHAR(10) NOT NULL,
            report_at TIMESTAMP WITH TIME ZONE NOT NULL,
            ingestion_id UUID REFERENCES ingestions_log(ingestion_id),
            group_no VARCHAR(20),
            lactation INT,
            days_in_milk INT,
            insem_count INT,
            days_after_insem INT,
            gynecological_status VARCHAR(50),
            daily_yield DECIMAL(6,2),
            total_milk_yield DECIMAL(10,2),
            ecm_today DECIMAL(6,2),
            ecm_lactation DECIMAL(10,2),
            daily_fat DECIMAL(6,3),
            avg_fat_lactation DECIMAL(6,3),
            daily_protein DECIMAL(6,3),
            avg_protein_lactation DECIMAL(6,3),
            peak_milk_yield DECIMAL(6,2),
            persistency_pct DECIMAL(6,2),
            intake_day_minus_1 DECIMAL(8,2),
            intake_day_minus_2 DECIMAL(8,2),
            iof_21_49 DECIMAL(8,2),
            iof_21_70 DECIMAL(8,2),
            iof_21_98 DECIMAL(8,2),
            iof_21_147 DECIMAL(8,2),
            rumination_minutes INT,
            eating_minutes INT,
            dry_quarter VARCHAR(30),
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            UNIQUE (farm_tag, report_date, report_slot)
        );
        CREATE INDEX IF NOT EXISTS idx_afimilk_metrics_date
            ON afimilk_daily_metrics (report_date DESC, report_slot DESC);
        CREATE INDEX IF NOT EXISTS idx_afimilk_metrics_animal
            ON afimilk_daily_metrics (animal_uuid, report_date DESC);
        """
    )


def ingest_afimilk_csv(path: Path) -> dict:
    parsed = parse_afimilk_csv(path)
    if not parsed.rows:
        raise RuntimeError(f"{path.name} produced no valid rows")

    conn = _connect()
    cur = conn.cursor()
    try:
        ensure_afimilk_schema(cur)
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
            (path.name, parsed.file_hash, FILE_TYPE, parsed.report_at),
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

        cur.execute(
            "SELECT farm_tag, animal_uuid FROM animals ORDER BY (herd_status = 'ACTIVE') ASC, updated_at ASC"
        )
        tag_map = {tag: uid for tag, uid in cur.fetchall()}

        db_rows = [
            (
                tag_map.get(r.farm_tag),
                r.farm_tag,
                parsed.report_date,
                parsed.report_slot,
                parsed.report_at,
                ingestion_id,
                r.group_no,
                r.lactation,
                r.days_in_milk,
                r.insem_count,
                r.days_after_insem,
                r.gynecological_status,
                r.daily_yield,
                r.total_milk_yield,
                r.ecm_today,
                r.ecm_lactation,
                r.daily_fat,
                r.avg_fat_lactation,
                r.daily_protein,
                r.avg_protein_lactation,
                r.peak_milk_yield,
                r.persistency_pct,
                r.intake_day_minus_1,
                r.intake_day_minus_2,
                r.iof_21_49,
                r.iof_21_70,
                r.iof_21_98,
                r.iof_21_147,
                r.rumination_minutes,
                r.eating_minutes,
                r.dry_quarter,
            )
            for r in parsed.rows
        ]

        execute_values(
            cur,
            """
            INSERT INTO afimilk_daily_metrics (
                animal_uuid, farm_tag, report_date, report_slot, report_at, ingestion_id,
                group_no, lactation, days_in_milk, insem_count, days_after_insem,
                gynecological_status, daily_yield, total_milk_yield, ecm_today, ecm_lactation,
                daily_fat, avg_fat_lactation, daily_protein, avg_protein_lactation,
                peak_milk_yield, persistency_pct, intake_day_minus_1, intake_day_minus_2,
                iof_21_49, iof_21_70, iof_21_98, iof_21_147,
                rumination_minutes, eating_minutes, dry_quarter
            ) VALUES %s
            ON CONFLICT (farm_tag, report_date, report_slot) DO UPDATE SET
                animal_uuid = COALESCE(EXCLUDED.animal_uuid, afimilk_daily_metrics.animal_uuid),
                report_at = EXCLUDED.report_at,
                ingestion_id = EXCLUDED.ingestion_id,
                group_no = EXCLUDED.group_no,
                lactation = EXCLUDED.lactation,
                days_in_milk = EXCLUDED.days_in_milk,
                insem_count = EXCLUDED.insem_count,
                days_after_insem = EXCLUDED.days_after_insem,
                gynecological_status = EXCLUDED.gynecological_status,
                daily_yield = EXCLUDED.daily_yield,
                total_milk_yield = EXCLUDED.total_milk_yield,
                ecm_today = EXCLUDED.ecm_today,
                ecm_lactation = EXCLUDED.ecm_lactation,
                daily_fat = EXCLUDED.daily_fat,
                avg_fat_lactation = EXCLUDED.avg_fat_lactation,
                daily_protein = EXCLUDED.daily_protein,
                avg_protein_lactation = EXCLUDED.avg_protein_lactation,
                peak_milk_yield = EXCLUDED.peak_milk_yield,
                persistency_pct = EXCLUDED.persistency_pct,
                intake_day_minus_1 = EXCLUDED.intake_day_minus_1,
                intake_day_minus_2 = EXCLUDED.intake_day_minus_2,
                iof_21_49 = EXCLUDED.iof_21_49,
                iof_21_70 = EXCLUDED.iof_21_70,
                iof_21_98 = EXCLUDED.iof_21_98,
                iof_21_147 = EXCLUDED.iof_21_147,
                rumination_minutes = EXCLUDED.rumination_minutes,
                eating_minutes = EXCLUDED.eating_minutes,
                dry_quarter = EXCLUDED.dry_quarter
            """,
            db_rows,
        )

        coverage = {
            "farm_id": FARM_ID,
            "accepted": len(parsed.rows),
            "rejected": len(parsed.rejected),
            "report_date": parsed.report_date.isoformat(),
            "report_slot": parsed.report_slot,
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
            "report_slot": parsed.report_slot,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingest AfiFarm feed-efficiency CSVs for farm 0320013")
    parser.add_argument("paths", nargs="*", help="CSV files; defaults to C:\\AIShare\\AFIShare\\יעילות הזנה*.csv")
    parser.add_argument("--parse-only", action="store_true")
    args = parser.parse_args(argv)
    paths = [Path(item) for item in args.paths] if args.paths else sorted(DEFAULT_SOURCE_DIR.glob("יעילות הזנה*.csv"))
    if not paths:
        print(f"[AFIMILK] no feed-efficiency CSV files found in {DEFAULT_SOURCE_DIR}")
        return 0

    exit_code = 0
    for path in paths:
        if args.parse_only:
            parsed = parse_afimilk_csv(path)
            print(
                f"[PARSED] {path.name} date={parsed.report_date} slot={parsed.report_slot} "
                f"rows={len(parsed.rows)} rejected={len(parsed.rejected)}"
            )
            continue
        try:
            res = ingest_afimilk_csv(path)
            print(f"[{res['status']}] {res['file']} rows={res['rows']} sha256={res['sha256'][:12]}")
        except Exception as exc:
            print(f"[FAILED] {path.name}: {exc}")
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
