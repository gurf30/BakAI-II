from __future__ import annotations

import argparse
import hashlib
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import polars as pl
import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import Json, execute_values
from pydantic import BaseModel, ConfigDict, Field, field_validator

EXPECTED_HEADERS = ["Cow ID", "Mobility Score", "BCS", "Time"]
HEBREW_HEADER_MAP = {
    "מזהה פרה": "Cow ID",
    "מספר פרה": "Cow ID",
    "פרה": "Cow ID",
    "ציון ניידות": "Mobility Score",
    "ניידות": "Mobility Score",
    "bcs": "BCS",
    "זמן": "Time",
}


def _israel_local_dt(obs_utc: datetime) -> datetime:
    """Convert UTC datetime to Asia/Jerusalem (handles Windows without tzdata)."""
    try:
        from zoneinfo import ZoneInfo
        return obs_utc.astimezone(ZoneInfo("Asia/Jerusalem"))
    except Exception:
        pass
    # Israel DST: Friday before last Sunday of March 02:00 IL (00:00 UTC) -> last Sunday of October 02:00 IL (23:00 UTC prev day)
    y = obs_utc.year
    # Last Sunday of March
    mar31 = datetime(y, 3, 31, tzinfo=timezone.utc)
    last_sun_mar = mar31 - timedelta(days=(mar31.weekday() + 1) % 7)
    dst_start_utc = last_sun_mar - timedelta(days=2)  # Friday 00:00 UTC (02:00 IST)
    # Last Sunday of October
    oct31 = datetime(y, 10, 31, tzinfo=timezone.utc)
    last_sun_oct = oct31 - timedelta(days=(oct31.weekday() + 1) % 7)
    dst_end_utc = last_sun_oct - timedelta(hours=1)  # 23:00 UTC Saturday (02:00 IDT)
    offset_h = 3 if dst_start_utc <= obs_utc < dst_end_utc else 2
    return obs_utc.astimezone(timezone(timedelta(hours=offset_h)))

CATTLEEYE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS cattleeye_observations (
    obs_id BIGSERIAL PRIMARY KEY,
    animal_uuid UUID REFERENCES animals(animal_uuid),
    raw_cow_id TEXT NOT NULL,
    farm_tag TEXT,
    observed_at_utc TIMESTAMPTZ NOT NULL,
    observed_date_il DATE NOT NULL,
    mobility_score NUMERIC(6,2),
    bcs NUMERIC(5,2),
    source_file TEXT,
    ingestion_id UUID REFERENCES ingestions_log(ingestion_id),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (raw_cow_id, observed_at_utc)
);
CREATE INDEX IF NOT EXISTS idx_cattleeye_obs_uuid_date
    ON cattleeye_observations (animal_uuid, observed_date_il DESC, observed_at_utc DESC);
CREATE INDEX IF NOT EXISTS idx_cattleeye_obs_date
    ON cattleeye_observations (observed_date_il DESC);
CREATE TABLE IF NOT EXISTS cattleeye_tags (
    tag_id BIGSERIAL PRIMARY KEY,
    animal_uuid UUID REFERENCES animals(animal_uuid),
    raw_cow_id TEXT NOT NULL UNIQUE,
    farm_tag TEXT,
    mobility_score NUMERIC(6,2),
    tags JSONB NOT NULL DEFAULT '[]'::jsonb,
    synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""


class CattleEyeRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    raw_cow_id: str = Field(min_length=1, max_length=64)
    norm_farm_tag: str = Field(min_length=1, max_length=32)
    observed_at_utc: datetime
    observed_date_il: date
    mobility_score: float | None = None
    bcs: float | None = None

    @field_validator("mobility_score")
    @classmethod
    def check_mobility(cls, v: float | None) -> float | None:
        if v is None:
            return None
        if v < 0 or v > 100:
            raise ValueError(f"Mobility score out of [0,100]: {v}")
        return round(v, 2)

    @field_validator("bcs")
    @classmethod
    def check_bcs(cls, v: float | None) -> float | None:
        if v is None or v <= 0:
            return None
        if v > 5.5:
            raise ValueError(f"BCS out of range: {v}")
        return round(v, 2)


def _connect():
    load_dotenv(Path(__file__).resolve().parents[1] / ".env.local")
    load_dotenv(".env.local")
    url = os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return psycopg2.connect(url, connect_timeout=30)


def ensure_cattleeye_schema(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(CATTLEEYE_SCHEMA_SQL)
    conn.commit()


def _parse_float(value) -> float | None:
    if value is None:
        return None
    s = str(value).strip()
    if not s or s in ("--", "-", "null", "None", "nan", "NaN"):
        return None
    return float(s)


def _parse_utc_iso(value: str) -> datetime:
    s = str(value or "").strip()
    if not s:
        raise ValueError("Empty Time value")
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_csv(path: Path) -> tuple[str, list[CattleEyeRow], int]:
    """Read and validate a raw CattleEye score-history CSV file using Polars + Pydantic."""
    if not path.exists():
        raise FileNotFoundError(f"CattleEye CSV not found: {path}")
    raw_bytes = path.read_bytes()
    digest = hashlib.sha256(raw_bytes).hexdigest()
    if not raw_bytes.strip():
        raise ValueError(f"Empty CattleEye CSV: {path}")

    df = pl.read_csv(
        path,
        encoding="utf8-lossy",
        infer_schema_length=0,
        truncate_ragged_lines=True,
    )
    import re as _re
    raw_cols = [str(c).lstrip("\ufeff").strip() for c in df.columns]
    cols = []
    for c in raw_cols:
        no_niqqud = _re.sub(r"[\u0591-\u05C7]", "", c).strip()
        mapped = HEBREW_HEADER_MAP.get(no_niqqud.lower(), HEBREW_HEADER_MAP.get(no_niqqud, no_niqqud))
        cols.append(mapped)
    if cols != EXPECTED_HEADERS:
        raise ValueError(f"Unexpected CattleEye headers {raw_cols!r} -> {cols!r} (expected {EXPECTED_HEADERS!r})")
    df.columns = cols

    dedup: dict[tuple[str, datetime], CattleEyeRow] = {}
    rejected = 0
    for rec in df.iter_rows(named=True):
        raw_id = str(rec.get("Cow ID") or "").strip()
        time_raw = str(rec.get("Time") or "").strip()
        if not raw_id or not time_raw:
            rejected += 1
            continue
        norm_tag = raw_id.split("_", 1)[0].strip()
        try:
            obs_utc = _parse_utc_iso(time_raw)
            mob = _parse_float(rec.get("Mobility Score"))
            bcs = _parse_float(rec.get("BCS"))
            if bcs is not None and bcs == 0:
                bcs = None
            row = CattleEyeRow(
                raw_cow_id=raw_id,
                norm_farm_tag=norm_tag,
                observed_at_utc=obs_utc,
                observed_date_il=_israel_local_dt(obs_utc).date(),
                mobility_score=mob,
                bcs=bcs,
            )
            dedup[(row.raw_cow_id, row.observed_at_utc)] = row
        except Exception:
            rejected += 1

    return digest, list(dedup.values()), rejected


def _resolve_animals(cur, rows: list[CattleEyeRow]) -> dict[tuple[str, date], tuple[str, str]]:
    """Map (norm_farm_tag, observed_date_il) -> (animal_uuid, farm_tag) without fabricating phantom animals."""
    tags = sorted({r.norm_farm_tag for r in rows})
    if not tags:
        return {}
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
    for ftag, uid, hstatus, bdate, updated_at, edate in cur.fetchall():
        candidates.setdefault(ftag, []).append({
            "animal_uuid": uid,
            "herd_status": hstatus,
            "birth_date": bdate,
            "exit_date": edate,
        })

    resolved: dict[tuple[str, date], tuple[str, str]] = {}
    for r in rows:
        k = (r.norm_farm_tag, r.observed_date_il)
        if k in resolved:
            continue
        cands = candidates.get(r.norm_farm_tag, [])
        if not cands:
            continue
        plausible = [c for c in cands if c["birth_date"] is None or c["birth_date"] <= r.observed_date_il]
        in_life = [c for c in plausible if c["exit_date"] is None or r.observed_date_il <= c["exit_date"]]
        pool = in_life or plausible or cands
        resolved[k] = (pool[0]["animal_uuid"], r.norm_farm_tag)
    return resolved


def ingest_csv(path: Path) -> dict:
    """Idempotently ingest a CattleEye score-history CSV into Neon cattleeye_observations."""
    digest, rows, rejected = parse_csv(path)
    conn = _connect()
    ensure_cattleeye_schema(conn)
    cur = conn.cursor()
    try:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('ingest_cattleeye'))")
        cur.execute(
            """
            INSERT INTO ingestions_log
                (file_name, file_hash, file_type, status, records_processed, coverage_report)
            VALUES (%s, %s, 'CATTLEEYE', 'PROCESSING', 0, %s)
            ON CONFLICT (file_hash) DO UPDATE SET
                status = CASE
                    WHEN ingestions_log.status = 'VERIFIED'
                         AND ingestions_log.file_type = 'CATTLEEYE' THEN ingestions_log.status
                    ELSE 'PROCESSING'
                END,
                file_name = EXCLUDED.file_name,
                file_type = 'CATTLEEYE'
            RETURNING ingestion_id::text, status
            """,
            (path.name, digest, Json({"rejected_rows": rejected})),
        )
        ingestion_id, status = cur.fetchone()
        if status == "VERIFIED":
            conn.rollback()
            return {
                "file": path.name,
                "status": "ALREADY_VERIFIED",
                "ingestion_id": ingestion_id,
                "sha256": digest,
                "rows": 0,
            }

        resolved = _resolve_animals(cur, rows)
        unmapped_ids = sorted({
            r.raw_cow_id for r in rows
            if (r.norm_farm_tag, r.observed_date_il) not in resolved
        })

        payload_tuples = []
        for r in rows:
            match = resolved.get((r.norm_farm_tag, r.observed_date_il))
            uid = match[0] if match else None
            matched_tag = match[1] if match else None
            payload_tuples.append((
                uid,
                r.raw_cow_id,
                matched_tag,
                r.observed_at_utc,
                r.observed_date_il,
                r.mobility_score,
                r.bcs,
                path.name,
                ingestion_id,
            ))

        if payload_tuples:
            execute_values(
                cur,
                """
                INSERT INTO cattleeye_observations (
                    animal_uuid, raw_cow_id, farm_tag,
                    observed_at_utc, observed_date_il,
                    mobility_score, bcs, source_file, ingestion_id
                )
                VALUES %s
                ON CONFLICT (raw_cow_id, observed_at_utc) DO UPDATE SET
                    animal_uuid = COALESCE(cattleeye_observations.animal_uuid, EXCLUDED.animal_uuid),
                    farm_tag = COALESCE(cattleeye_observations.farm_tag, EXCLUDED.farm_tag),
                    mobility_score = COALESCE(cattleeye_observations.mobility_score, EXCLUDED.mobility_score),
                    bcs = COALESCE(cattleeye_observations.bcs, EXCLUDED.bcs),
                    source_file = COALESCE(cattleeye_observations.source_file, EXCLUDED.source_file),
                    updated_at = NOW()
                """,
                payload_tuples,
                page_size=1000,
            )

        cur.execute(
            """
            UPDATE ingestions_log
            SET status = 'VERIFIED',
                records_processed = %s,
                coverage_report = %s
            WHERE ingestion_id = %s::uuid
            """,
            (
                len(rows),
                Json({
                    "verified_rows": len(rows),
                    "rejected_rows": rejected,
                    "mapped_cows": len({v[1] for v in resolved.values()}),
                    "unmapped_cow_ids_count": len(unmapped_ids),
                    "unmapped_sample": unmapped_ids[:15],
                }),
                ingestion_id,
            ),
        )
        conn.commit()
        return {
            "file": path.name,
            "status": "VERIFIED",
            "ingestion_id": ingestion_id,
            "sha256": digest,
            "rows": len(rows),
            "rejected": rejected,
            "unmapped_ids": len(unmapped_ids),
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description="Ingest CattleEye score-history CSV(s) into Neon.")
    parser.add_argument("target", type=Path, help="Path to a score-history CSV file or folder")
    parser.add_argument("--glob", default="score-history-*.csv", help="Filename glob when target is a directory")
    args = parser.parse_args()

    if args.target.is_dir():
        files = sorted(args.target.glob(args.glob))
        print(f"Found {len(files)} matching files in {args.target}")
        for fp in files:
            res = ingest_csv(fp)
            print(f"{fp.name}: {res}")
    else:
        print(ingest_csv(args.target))


if __name__ == "__main__":
    main()
