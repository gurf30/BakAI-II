"""Deterministic idempotent ingestion for NOA W234 historical milk reviews per cow (noa_milkreview_detail_*.xlsx)."""

from __future__ import annotations

import argparse
import hashlib
import os
from datetime import date, datetime, timedelta
from pathlib import Path

import polars as pl
import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import Json, execute_values
from pydantic import BaseModel, ConfigDict, Field, field_validator

EXPECTED_HEADERS = [
    "זיהוי בן בקר",
    "תאריך ביקורת",
    "אוכלוסיה",
    "סוג ביקורת",
    "שם פרה",
    "קבוצה",
    "מס תח",
    "תאריך המל",
    "ימים מהמל",
    "1",
    "2",
    "3",
    'סה"כ',
    "אחוז שומן",
    "אחוז חלבון",
    "אחוז לקטוז",
    "תאים סומטים",
    'חמ"מ יומי',
    'שינוי % חמ"מ',
    "סטטוס גניקולוגי",
    "קוד חריג",
    "תאריך יציאה",
]

NOA_MILK_REVIEWS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS noa_milk_reviews (
    review_id BIGSERIAL PRIMARY KEY,
    animal_uuid UUID NOT NULL REFERENCES animals(animal_uuid),
    farm_tag TEXT NOT NULL,
    review_date DATE NOT NULL,
    population TEXT,
    review_type TEXT,
    cow_name TEXT,
    group_name TEXT,
    lactation INTEGER,
    calving_date DATE,
    days_in_milk INTEGER,
    milking_1 NUMERIC(8,2),
    milking_2 NUMERIC(8,2),
    milking_3 NUMERIC(8,2),
    milk_kg NUMERIC(8,2),
    fat_pct NUMERIC(6,2),
    protein_pct NUMERIC(6,2),
    lactose_pct NUMERIC(6,2),
    scc INTEGER,
    ecm_kg NUMERIC(8,2),
    ecm_change_pct NUMERIC(8,2),
    gyn_status TEXT,
    exception_code TEXT,
    exit_date DATE,
    ingestion_id UUID REFERENCES ingestions_log(ingestion_id),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (animal_uuid, review_date)
);
CREATE INDEX IF NOT EXISTS idx_noa_milk_reviews_uuid_date
    ON noa_milk_reviews (animal_uuid, review_date DESC);
CREATE INDEX IF NOT EXISTS idx_noa_milk_reviews_tag_date
    ON noa_milk_reviews (farm_tag, review_date DESC);
CREATE INDEX IF NOT EXISTS idx_noa_milk_reviews_date
    ON noa_milk_reviews (review_date DESC);
"""


class NoaMilkReviewRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    farm_tag: str = Field(min_length=1, max_length=20)
    review_date: date
    population: str | None = None
    review_type: str | None = None
    cow_name: str | None = None
    group_name: str | None = None
    lactation: int | None = None
    calving_date: date | None = None
    days_in_milk: int | None = None
    milking_1: float | None = None
    milking_2: float | None = None
    milking_3: float | None = None
    milk_kg: float | None = None
    fat_pct: float | None = None
    protein_pct: float | None = None
    lactose_pct: float | None = None
    scc: int | None = None
    ecm_kg: float | None = None
    ecm_change_pct: float | None = None
    gyn_status: str | None = None
    exception_code: str | None = None
    exit_date: date | None = None

    @field_validator("farm_tag")
    @classmethod
    def must_be_digits(cls, value: str) -> str:
        if not value.isdigit():
            raise ValueError(f"Non-numeric farm_tag: {value!r}")
        return value


def _connect():
    load_dotenv(Path(__file__).resolve().parents[1] / ".env.local")
    load_dotenv(".env.local")
    url = os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return psycopg2.connect(url, connect_timeout=30)


def ensure_milk_reviews_schema(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(NOA_MILK_REVIEWS_SCHEMA_SQL)
    conn.commit()


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _norm_header(value) -> str:
    s = " ".join(_text(value).split())
    if s in ("1.0", "2.0", "3.0"):
        return s.split(".")[0]
    return s


def _as_date(value) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raw = _text(value)[:10]
    if not raw:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def _opt_int(value) -> int | None:
    s = _text(value)
    if not s or s == "--":
        return None
    try:
        return int(round(float(s)))
    except ValueError:
        return None


def _opt_float(value) -> float | None:
    s = _text(value)
    if not s or s == "--":
        return None
    try:
        return float(s)
    except ValueError:
        return None


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_workbook(path: Path) -> tuple[str, list[NoaMilkReviewRow], list[dict]]:
    frame = pl.read_excel(path, has_header=False)
    if frame.height < 2 or frame.width < len(EXPECTED_HEADERS):
        raise ValueError(f"{path.name} is smaller than expected W234 NOA_MILKREVIEW_DETAIL layout ({frame.shape})")

    header_idx = None
    for idx in range(min(5, frame.height)):
        candidate = [_norm_header(v) for v in frame.row(idx)[: len(EXPECTED_HEADERS)]]
        if candidate == EXPECTED_HEADERS:
            header_idx = idx
            break
    if header_idx is None:
        sample = [_norm_header(v) for v in frame.row(min(1, frame.height - 1))[: len(EXPECTED_HEADERS)]]
        raise ValueError(f"{path.name} headers do not match NOA_MILKREVIEW_DETAIL (W234): got {sample}")

    deduped: dict[tuple[str, date], NoaMilkReviewRow] = {}
    rejected: list[dict] = []
    for i in range(header_idx + 1, frame.height):
        raw = list(frame.row(i))
        tag = _text(raw[0])
        rdate = _as_date(raw[1])
        if not tag and rdate is None:
            continue
        try:
            row = NoaMilkReviewRow(
                farm_tag=tag,
                review_date=rdate,  # type: ignore[arg-type]
                population=_text(raw[2]) or None,
                review_type=_text(raw[3]) or None,
                cow_name=_text(raw[4]) or None,
                group_name=_text(raw[5]) or None,
                lactation=_opt_int(raw[6]),
                calving_date=_as_date(raw[7]),
                days_in_milk=_opt_int(raw[8]),
                milking_1=_opt_float(raw[9]),
                milking_2=_opt_float(raw[10]),
                milking_3=_opt_float(raw[11]),
                milk_kg=_opt_float(raw[12]),
                fat_pct=_opt_float(raw[13]),
                protein_pct=_opt_float(raw[14]),
                lactose_pct=_opt_float(raw[15]),
                scc=_opt_int(raw[16]),
                ecm_kg=_opt_float(raw[17]),
                ecm_change_pct=_opt_float(raw[18]),
                gyn_status=_text(raw[19]) or None,
                exception_code=_text(raw[20]) or None,
                exit_date=_as_date(raw[21]),
            )
            deduped[(row.farm_tag, row.review_date)] = row
        except Exception as exc:
            rejected.append({"excel_row": i + 1, "error": str(exc)})

    return file_sha256(path), list(deduped.values()), rejected


def _resolve_animals(cur, rows: list[NoaMilkReviewRow]) -> dict[tuple[str, date], str]:
    cur.execute("SELECT MAX(event_date::date) FROM events_ledger WHERE event_category = 'HERD_SNAPSHOT'")
    latest_herd_date = cur.fetchone()[0]

    tags = sorted({r.farm_tag for r in rows})
    cur.execute(
        """
        SELECT a.farm_tag, a.animal_uuid::text, a.herd_status, a.birth_date, a.updated_at,
               MAX(e.event_date::date) FILTER (WHERE e.event_category = 'EXIT') AS exit_date
        FROM animals a
        LEFT JOIN events_ledger e ON e.animal_uuid = a.animal_uuid AND e.event_category = 'EXIT'
        WHERE a.farm_tag = ANY(%s)
        GROUP BY a.farm_tag, a.animal_uuid, a.herd_status, a.birth_date, a.updated_at
        ORDER BY a.farm_tag, (a.herd_status = 'ACTIVE') DESC, a.updated_at DESC
        """,
        (tags,),
    )
    candidates: dict[str, list[dict]] = {}
    for farm_tag, uid, hstatus, bdate, _updated_at, edate in cur.fetchall():
        candidates.setdefault(farm_tag, []).append({
            "animal_uuid": uid,
            "herd_status": hstatus,
            "birth_date": bdate,
            "exit_date": edate,
        })

    resolved: dict[tuple[str, date], str] = {}
    missing_to_create: dict[tuple[str, str], tuple[str, str]] = {}
    for r in rows:
        cands = candidates.get(r.farm_tag, [])
        plausible = [c for c in cands if c["birth_date"] is None or c["birth_date"] <= r.review_date]
        in_life = [c for c in plausible if c["exit_date"] is None or r.review_date <= c["exit_date"]]
        # If the row carries an explicit exit_date matching a historical exited candidate, prefer that exact cow
        if r.exit_date is not None and plausible:
            exact_exit = [c for c in plausible if c["exit_date"] == r.exit_date]
            if exact_exit:
                in_life = exact_exit
        pool = in_life or plausible
        if pool:
            resolved[(r.farm_tag, r.review_date)] = pool[0]["animal_uuid"]
        else:
            is_hist = (
                r.exit_date is not None
                or (latest_herd_date is not None and r.review_date < (latest_herd_date - timedelta(days=30)))
            )
            st = "EXITED" if is_hist else "ACTIVE"
            missing_to_create[(r.farm_tag, st)] = (r.farm_tag, st)

    if missing_to_create:
        created = execute_values(
            cur,
            """
            INSERT INTO animals (farm_tag, herd_status, current_group)
            VALUES %s
            RETURNING farm_tag, herd_status, animal_uuid::text
            """,
            [(tag, st, "EXITED" if st == "EXITED" else None) for tag, st in missing_to_create.values()],
            fetch=True,
        )
        created_map = {(tag, st): uid for tag, st, uid in created}
        execute_values(
            cur,
            """
            INSERT INTO cattle_master_state (animal_uuid, farm_tag, herd_status, current_group)
            VALUES %s
            ON CONFLICT (animal_uuid) DO NOTHING
            """,
            [(uid, tag, st, "EXITED" if st == "EXITED" else None) for (tag, st), uid in created_map.items()],
        )
        for r in rows:
            k = (r.farm_tag, r.review_date)
            if k not in resolved:
                is_hist = (
                    r.exit_date is not None
                    or (latest_herd_date is not None and r.review_date < (latest_herd_date - timedelta(days=30)))
                )
                st = "EXITED" if is_hist else "ACTIVE"
                resolved[k] = created_map[(r.farm_tag, st)]

    return resolved


def ingest_workbook(path: Path) -> dict:
    digest, rows, rejected = parse_workbook(path)
    conn = _connect()
    ensure_milk_reviews_schema(conn)
    cur = conn.cursor()
    try:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('ingest_noa_milkreview_detail'))")
        cur.execute(
            """
            INSERT INTO ingestions_log
                (file_name, file_hash, file_type, status, records_processed, coverage_report)
            VALUES (%s, %s, 'NOA_MILKREVIEW_DETAIL', 'PROCESSING', 0, %s)
            ON CONFLICT (file_hash) DO UPDATE SET
                status = CASE
                    WHEN ingestions_log.status = 'VERIFIED'
                         AND ingestions_log.file_type = 'NOA_MILKREVIEW_DETAIL' THEN ingestions_log.status
                    ELSE 'PROCESSING'
                END,
                file_name = EXCLUDED.file_name,
                file_type = 'NOA_MILKREVIEW_DETAIL'
            RETURNING ingestion_id, status
            """,
            (path.name, digest, Json({"rejected": len(rejected)})),
        )
        ingestion_id, status = cur.fetchone()
        if status == "VERIFIED":
            conn.rollback()
            return {"file": path.name, "status": "ALREADY_VERIFIED", "sha256": digest, "rows": 0}

        if rows:
            uuids = _resolve_animals(cur, rows)
            # Deduplicate by (animal_uuid, review_date) inside this batch before UPSERT
            batch_by_key: dict[tuple[str, date], tuple] = {}
            for r in rows:
                uid = uuids[(r.farm_tag, r.review_date)]
                batch_by_key[(uid, r.review_date)] = (
                    uid,
                    r.farm_tag,
                    r.review_date,
                    r.population,
                    r.review_type,
                    r.cow_name,
                    r.group_name,
                    r.lactation,
                    r.calving_date,
                    r.days_in_milk,
                    r.milking_1,
                    r.milking_2,
                    r.milking_3,
                    r.milk_kg,
                    r.fat_pct,
                    r.protein_pct,
                    r.lactose_pct,
                    r.scc,
                    r.ecm_kg,
                    r.ecm_change_pct,
                    r.gyn_status,
                    r.exception_code,
                    r.exit_date,
                    str(ingestion_id),
                )
            execute_values(
                cur,
                """
                INSERT INTO noa_milk_reviews (
                    animal_uuid, farm_tag, review_date, population, review_type, cow_name,
                    group_name, lactation, calving_date, days_in_milk,
                    milking_1, milking_2, milking_3, milk_kg,
                    fat_pct, protein_pct, lactose_pct, scc, ecm_kg, ecm_change_pct,
                    gyn_status, exception_code, exit_date, ingestion_id, updated_at
                )
                VALUES %s
                ON CONFLICT (animal_uuid, review_date) DO UPDATE SET
                    farm_tag = EXCLUDED.farm_tag,
                    population = EXCLUDED.population,
                    review_type = EXCLUDED.review_type,
                    cow_name = EXCLUDED.cow_name,
                    group_name = EXCLUDED.group_name,
                    lactation = EXCLUDED.lactation,
                    calving_date = EXCLUDED.calving_date,
                    days_in_milk = EXCLUDED.days_in_milk,
                    milking_1 = EXCLUDED.milking_1,
                    milking_2 = EXCLUDED.milking_2,
                    milking_3 = EXCLUDED.milking_3,
                    milk_kg = EXCLUDED.milk_kg,
                    fat_pct = EXCLUDED.fat_pct,
                    protein_pct = EXCLUDED.protein_pct,
                    lactose_pct = EXCLUDED.lactose_pct,
                    scc = EXCLUDED.scc,
                    ecm_kg = EXCLUDED.ecm_kg,
                    ecm_change_pct = EXCLUDED.ecm_change_pct,
                    gyn_status = EXCLUDED.gyn_status,
                    exception_code = EXCLUDED.exception_code,
                    exit_date = EXCLUDED.exit_date,
                    ingestion_id = EXCLUDED.ingestion_id,
                    updated_at = NOW()
                """,
                list(batch_by_key.values()),
                template="(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())",
                page_size=2000,
            )

        cur.execute(
            """
            UPDATE ingestions_log
            SET status = 'VERIFIED', records_processed = %s,
                coverage_report = %s
            WHERE ingestion_id = %s
            """,
            (len(rows), Json({"accepted": len(rows), "rejected": len(rejected), "rejected_rows": rejected[:20]}), ingestion_id),
        )
        conn.commit()
        return {
            "file": path.name,
            "status": "VERIFIED",
            "sha256": digest,
            "rows": len(rows),
            "rejected": len(rejected),
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def main():
    parser = argparse.ArgumentParser(description="Ingest NOA W234 historical milk reviews per cow (noa_milkreview_detail_*.xlsx)")
    parser.add_argument("files", nargs="+", help="Path(s) to noa_milkreview_detail_*.xlsx")
    args = parser.parse_args()
    for fp in args.files:
        print(ingest_workbook(Path(fp)))


if __name__ == "__main__":
    main()
