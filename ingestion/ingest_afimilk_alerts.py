from __future__ import annotations

import argparse
import csv
import hashlib
import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import Json, execute_values
from pydantic import BaseModel, ConfigDict, Field

from ingestion.ingest_afimilk_savefile import (
    ingest_single_savefile,
    parse_distress_file,
)

ALERTS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS afimilk_live_feed_status (
    feed_key VARCHAR(40) PRIMARY KEY,
    last_report_at TIMESTAMPTZ NOT NULL,
    last_file_name TEXT NOT NULL,
    active_count INT NOT NULL DEFAULT 0,
    active_cows JSONB NOT NULL DEFAULT '[]'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS afimilk_ready_for_insem (
    ready_id BIGSERIAL PRIMARY KEY,
    animal_uuid UUID REFERENCES animals(animal_uuid),
    farm_tag VARCHAR(20) NOT NULL,
    cow_flags VARCHAR(16) NOT NULL DEFAULT '',
    report_date DATE NOT NULL,
    first_seen_at TIMESTAMPTZ NOT NULL,
    last_seen_at TIMESTAMPTZ NOT NULL,
    branch TEXT,
    group_no VARCHAR(20),
    gynecological_status TEXT,
    lactation INT,
    insem_count INT,
    age_months NUMERIC(6,2),
    days_in_milk INT,
    avg_daily_milk NUMERIC(6,2),
    days_after_heat INT,
    days_after_insem INT,
    heat_onset TEXT,
    heat_end TEXT,
    insem_window TEXT,
    conception_chance TEXT,
    activity_dev_1 INT,
    activity_dev_2 INT,
    days_since_group_change INT,
    days_since_trim INT,
    days_after_preg_check INT,
    rec_bull_1_id TEXT,
    rec_bull_1_name TEXT,
    rec_bull_2_id TEXT,
    rec_bull_2_name TEXT,
    alert_code TEXT,
    source_file TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_tag, report_date)
);
CREATE INDEX IF NOT EXISTS idx_afi_ready_date
    ON afimilk_ready_for_insem (report_date DESC, last_seen_at DESC);
CREATE TABLE IF NOT EXISTS afimilk_health_anomalies (
    anom_id BIGSERIAL PRIMARY KEY,
    animal_uuid UUID REFERENCES animals(animal_uuid),
    farm_tag VARCHAR(20) NOT NULL,
    cow_flags VARCHAR(16) NOT NULL DEFAULT '',
    report_date DATE NOT NULL,
    report_at TIMESTAMPTZ NOT NULL,
    group_no VARCHAR(20),
    days_in_milk INT,
    eats_flag VARCHAR(16),
    avg_daily_milk NUMERIC(6,2),
    yield_rate_dev_1 INT,
    yield_rate_dev_2 INT,
    cond_dev_1 INT,
    cond_dev_2 INT,
    pct_dev_1 INT,
    pct_dev_2 INT,
    daily_yield_dev_pct INT,
    daily_yield NUMERIC(6,2),
    alert_code TEXT,
    source_file TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_tag, report_date)
);
CREATE INDEX IF NOT EXISTS idx_afi_health_anom_date
    ON afimilk_health_anomalies (report_date DESC, report_at DESC);
"""


def _israel_tz_for_naive(naive_dt: datetime) -> timezone:
    """Return IST (+02:00) or IDT (+03:00) without requiring external tzdata."""
    try:
        from zoneinfo import ZoneInfo
        dt_aware = naive_dt.replace(tzinfo=ZoneInfo("Asia/Jerusalem"))
        return timezone(dt_aware.utcoffset())
    except Exception:
        pass
    y = naive_dt.year
    mar31 = datetime(y, 3, 31)
    last_sun_mar = mar31 - timedelta(days=(mar31.weekday() + 1) % 7)
    dst_start = (last_sun_mar - timedelta(days=2)).replace(hour=2)
    oct31 = datetime(y, 10, 31)
    last_sun_oct = oct31 - timedelta(days=(oct31.weekday() + 1) % 7)
    dst_end = last_sun_oct.replace(hour=2)
    return timezone(timedelta(hours=3 if dst_start <= naive_dt < dst_end else 2))


def parse_report_dt_from_name(name: str) -> datetime | None:
    m = re.search(r"(\d{2}-\d{2}-\d{4})\s+(\d{2})-(\d{2})", name)
    if not m:
        return None
    naive = datetime.strptime(f"{m.group(1)} {m.group(2)}:{m.group(3)}", "%d-%m-%Y %H:%M")
    return naive.replace(tzinfo=_israel_tz_for_naive(naive))


def _decode_csv_lines(path: Path) -> list[str]:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1255", "utf-8"):
        try:
            return raw.decode(enc).splitlines()
        except UnicodeDecodeError:
            continue
    return raw.decode("cp1255", errors="replace").splitlines()


def _clean_cell(val: str | None) -> str:
    if not val:
        return ""
    return val.strip()


def _opt_str(val: str | None) -> str | None:
    s = _clean_cell(val)
    return None if s in ("", "--", "-") else s


def _opt_int(val: str | None) -> int | None:
    s = _clean_cell(val)
    if s in ("", "--", "-"):
        return None
    try:
        return int(float(s))
    except ValueError:
        return None


def _opt_float(val: str | None) -> float | None:
    s = _clean_cell(val)
    if s in ("", "--", "-"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _split_cow_tag_and_flags(raw: str | None) -> tuple[str | None, str]:
    s = _clean_cell(raw)
    m = re.match(r"^(\d+)\s*(.*)$", s)
    if not m:
        return None, ""
    return m.group(1), m.group(2).strip()


class ReadyInsemRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    farm_tag: str = Field(min_length=1, max_length=20)
    cow_flags: str = ""
    report_date: date
    report_at: datetime
    branch: str | None = None
    group_no: str | None = None
    gynecological_status: str | None = None
    lactation: int | None = None
    insem_count: int | None = None
    age_months: float | None = None
    days_in_milk: int | None = None
    avg_daily_milk: float | None = None
    days_after_heat: int | None = None
    days_after_insem: int | None = None
    heat_onset: str | None = None
    heat_end: str | None = None
    insem_window: str | None = None
    conception_chance: str | None = None
    activity_dev_1: int | None = None
    activity_dev_2: int | None = None
    days_since_group_change: int | None = None
    days_since_trim: int | None = None
    days_after_preg_check: int | None = None
    rec_bull_1_id: str | None = None
    rec_bull_1_name: str | None = None
    rec_bull_2_id: str | None = None
    rec_bull_2_name: str | None = None
    alert_code: str | None = None


class HealthAnomalyRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    farm_tag: str = Field(min_length=1, max_length=20)
    cow_flags: str = ""
    report_date: date
    report_at: datetime
    group_no: str | None = None
    days_in_milk: int | None = None
    eats_flag: str | None = None
    avg_daily_milk: float | None = None
    yield_rate_dev_1: int | None = None
    yield_rate_dev_2: int | None = None
    cond_dev_1: int | None = None
    cond_dev_2: int | None = None
    pct_dev_1: int | None = None
    pct_dev_2: int | None = None
    daily_yield_dev_pct: int | None = None
    daily_yield: float | None = None
    alert_code: str | None = None


def _connect(farm_id: str | None = None):
    from ingestion.db_conn import get_farm_ingestion_conn
    return get_farm_ingestion_conn(farm_id, connect_timeout=30)


def ensure_alerts_schema(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(ALERTS_SCHEMA_SQL)
    conn.commit()


def _resolve_active_uuids(cur, tags: list[str]) -> dict[str, str]:
    if not tags:
        return {}
    cur.execute(
        """
        SELECT farm_tag, animal_uuid::text
        FROM animals
        WHERE farm_tag = ANY(%s)
        ORDER BY farm_tag, (herd_status = 'ACTIVE') DESC, updated_at DESC
        """,
        (tags,),
    )
    out: dict[str, str] = {}
    for ftag, uid in cur.fetchall():
        out.setdefault(ftag, uid)
    return out


def _upsert_live_feed_status(
    cur,
    feed_key: str,
    report_at: datetime,
    file_name: str,
    active_cows: list[dict],
) -> None:
    cur.execute(
        """
        INSERT INTO afimilk_live_feed_status (
            feed_key, last_report_at, last_file_name, active_count, active_cows, updated_at
        )
        VALUES (%s, %s, %s, %s, %s, NOW())
        ON CONFLICT (feed_key) DO UPDATE SET
            last_report_at = EXCLUDED.last_report_at,
            last_file_name = EXCLUDED.last_file_name,
            active_count = EXCLUDED.active_count,
            active_cows = EXCLUDED.active_cows,
            updated_at = NOW()
        WHERE afimilk_live_feed_status.last_report_at <= EXCLUDED.last_report_at
        """,
        (feed_key, report_at, file_name, len(active_cows), Json(active_cows)),
    )


def parse_ready_for_insem_file(path: Path) -> tuple[datetime | None, list[ReadyInsemRow]]:
    rep_dt = parse_report_dt_from_name(path.name)
    if rep_dt is None:
        return None, []
    lines = _decode_csv_lines(path)
    out: list[ReadyInsemRow] = []
    for row in csv.reader(lines[3:]):
        if len(row) < 16 or not _clean_cell(row[0]).isdigit():
            continue
        tag, flags = _split_cow_tag_and_flags(row[1])
        if not tag:
            continue
        # Handle optional missing tail columns gracefully
        def col(idx: int) -> str | None:
            return row[idx] if idx < len(row) else None

        out.append(
            ReadyInsemRow(
                farm_tag=tag,
                cow_flags=flags,
                report_date=rep_dt.date(),
                report_at=rep_dt,
                branch=_opt_str(col(2)),
                group_no=_opt_str(col(3)),
                gynecological_status=_opt_str(col(4)),
                lactation=_opt_int(col(5)),
                insem_count=_opt_int(col(6)),
                age_months=_opt_float(col(7)),
                days_in_milk=_opt_int(col(8)),
                avg_daily_milk=_opt_float(col(9)),
                days_after_heat=_opt_int(col(10)),
                days_after_insem=_opt_int(col(11)),
                heat_onset=_opt_str(col(12)),
                heat_end=_opt_str(col(13)),
                insem_window=_opt_str(col(14)),
                conception_chance=_opt_str(col(15)),
                activity_dev_1=_opt_int(col(16)),
                activity_dev_2=_opt_int(col(17)),
                days_since_group_change=_opt_int(col(18)),
                days_since_trim=_opt_int(col(19)),
                days_after_preg_check=_opt_int(col(20)),
                rec_bull_1_id=_opt_str(col(21)),
                rec_bull_1_name=_opt_str(col(22)),
                rec_bull_2_id=_opt_str(col(23)),
                rec_bull_2_name=_opt_str(col(24)),
                alert_code=_opt_str(col(25)),
            )
        )
    return rep_dt, out


def parse_health_anomalies_file(path: Path) -> tuple[datetime | None, list[HealthAnomalyRow]]:
    rep_dt = parse_report_dt_from_name(path.name)
    if rep_dt is None:
        return None, []
    lines = _decode_csv_lines(path)
    out: list[HealthAnomalyRow] = []
    for row in csv.reader(lines[3:]):
        if len(row) < 14 or not _clean_cell(row[0]).isdigit():
            continue
        tag, flags = _split_cow_tag_and_flags(row[1])
        if not tag:
            continue

        def col(idx: int) -> str | None:
            return row[idx] if idx < len(row) else None

        out.append(
            HealthAnomalyRow(
                farm_tag=tag,
                cow_flags=flags,
                report_date=rep_dt.date(),
                report_at=rep_dt,
                group_no=_opt_str(col(2)),
                days_in_milk=_opt_int(col(3)),
                eats_flag=_opt_str(col(4)),
                avg_daily_milk=_opt_float(col(5)),
                yield_rate_dev_1=_opt_int(col(6)),
                yield_rate_dev_2=_opt_int(col(7)),
                cond_dev_1=_opt_int(col(8)),
                cond_dev_2=_opt_int(col(9)),
                pct_dev_1=_opt_int(col(10)),
                pct_dev_2=_opt_int(col(11)),
                daily_yield_dev_pct=_opt_int(col(12)),
                daily_yield=_opt_float(col(13)),
                alert_code=_opt_str(col(14)),
            )
        )
    return rep_dt, out


def record_distress_snapshot(
    report_at: datetime,
    file_name: str,
    active_cows: list[dict],
    farm_id: str | None = None,
) -> None:
    conn = _connect(farm_id)
    ensure_alerts_schema(conn)
    cur = conn.cursor()
    try:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('ingest_afimilk_alerts'))")
        _upsert_live_feed_status(cur, "DISTRESS", report_at, file_name, active_cows)
        conn.commit()
    finally:
        conn.close()


def _live_payload_ready(rows: list[ReadyInsemRow]) -> list[dict]:
    return [
        {
            "farm_tag": r.farm_tag,
            "cow_flags": r.cow_flags,
            "group_no": r.group_no,
            "gynecological_status": r.gynecological_status,
            "lactation": r.lactation,
            "insem_count": r.insem_count,
            "days_in_milk": r.days_in_milk,
            "avg_daily_milk": r.avg_daily_milk,
            "days_after_heat": r.days_after_heat,
            "days_after_insem": r.days_after_insem,
            "heat_onset": r.heat_onset,
            "heat_end": r.heat_end,
            "insem_window": r.insem_window,
            "conception_chance": r.conception_chance,
            "activity_dev_1": r.activity_dev_1,
            "activity_dev_2": r.activity_dev_2,
            "rec_bull_1_name": r.rec_bull_1_name,
            "alert_code": r.alert_code,
        }
        for r in rows
    ]


def _live_payload_anomaly(rows: list[HealthAnomalyRow]) -> list[dict]:
    return [
        {
            "farm_tag": r.farm_tag,
            "cow_flags": r.cow_flags,
            "group_no": r.group_no,
            "days_in_milk": r.days_in_milk,
            "eats_flag": r.eats_flag,
            "avg_daily_milk": r.avg_daily_milk,
            "yield_rate_dev_1": r.yield_rate_dev_1,
            "yield_rate_dev_2": r.yield_rate_dev_2,
            "cond_dev_1": r.cond_dev_1,
            "cond_dev_2": r.cond_dev_2,
            "pct_dev_1": r.pct_dev_1,
            "pct_dev_2": r.pct_dev_2,
            "daily_yield_dev_pct": r.daily_yield_dev_pct,
            "daily_yield": r.daily_yield,
            "alert_code": r.alert_code,
        }
        for r in rows
    ]


def _scalar(row):
    if row is None:
        return None
    if isinstance(row, dict):
        return next(iter(row.values()), None)
    return row[0]


def sync_ready_insem_to_candidates(
    cur,
    farm_id: str,
    work_date: date,
    *,
    include_live_feed: bool = True,
) -> int:
    """Upsert AfiFarm READY_INSEM cows for work_date into insem_candidates without overwriting worker edits."""
    cur.execute("SELECT to_regclass('public.insem_candidates');")
    if not _scalar(cur.fetchone()):
        return 0

    total = 0
    cur.execute(
        """
        INSERT INTO insem_candidates (
            farm_id, work_date, cow_number, group_num, lactation, insem_count,
            days_in_milk, gynec_status, source, heat_onset, insem_window,
            conception_chance, is_heifer, status
        )
        SELECT
            %s,
            %s,
            r.farm_tag,
            NULLIF(COALESCE(NULLIF(r.group_no, ''), NULLIF(a.current_group, ''), ''), ''),
            r.lactation,
            r.insem_count,
            r.days_in_milk,
            r.gynecological_status,
            'afimilk_heat',
            r.heat_onset,
            r.insem_window,
            r.conception_chance,
            (COALESCE(r.lactation, -1) = 0 OR COALESCE(r.group_no, a.current_group, '') LIKE '%%עגל%%'),
            'pending'
        FROM afimilk_ready_for_insem r
        LEFT JOIN animals a ON a.animal_uuid = r.animal_uuid
        WHERE r.report_date = %s
          AND COALESCE(r.farm_tag, '') <> ''
          AND NOT (
              COALESCE(r.gynecological_status, '') ~ '(הריון|הרה)'
              AND COALESCE(r.gynecological_status, '') !~ 'שלילי'
          )
        ON CONFLICT (farm_id, work_date, cow_number) DO UPDATE SET
            group_num = COALESCE(EXCLUDED.group_num, insem_candidates.group_num),
            lactation = COALESCE(EXCLUDED.lactation, insem_candidates.lactation),
            insem_count = COALESCE(EXCLUDED.insem_count, insem_candidates.insem_count),
            days_in_milk = COALESCE(EXCLUDED.days_in_milk, insem_candidates.days_in_milk),
            gynec_status = COALESCE(EXCLUDED.gynec_status, insem_candidates.gynec_status),
            heat_onset = COALESCE(EXCLUDED.heat_onset, insem_candidates.heat_onset),
            insem_window = COALESCE(EXCLUDED.insem_window, insem_candidates.insem_window),
            conception_chance = COALESCE(EXCLUDED.conception_chance, insem_candidates.conception_chance),
            updated_at = NOW()
        WHERE COALESCE(insem_candidates.is_deleted, FALSE) = FALSE
          AND (
              insem_candidates.group_num IS DISTINCT FROM COALESCE(EXCLUDED.group_num, insem_candidates.group_num)
              OR insem_candidates.lactation IS DISTINCT FROM COALESCE(EXCLUDED.lactation, insem_candidates.lactation)
              OR insem_candidates.insem_count IS DISTINCT FROM COALESCE(EXCLUDED.insem_count, insem_candidates.insem_count)
              OR insem_candidates.days_in_milk IS DISTINCT FROM COALESCE(EXCLUDED.days_in_milk, insem_candidates.days_in_milk)
              OR insem_candidates.gynec_status IS DISTINCT FROM COALESCE(EXCLUDED.gynec_status, insem_candidates.gynec_status)
              OR insem_candidates.heat_onset IS DISTINCT FROM COALESCE(EXCLUDED.heat_onset, insem_candidates.heat_onset)
              OR insem_candidates.insem_window IS DISTINCT FROM COALESCE(EXCLUDED.insem_window, insem_candidates.insem_window)
              OR insem_candidates.conception_chance IS DISTINCT FROM COALESCE(EXCLUDED.conception_chance, insem_candidates.conception_chance)
          );
        """,
        (farm_id, work_date, work_date),
    )
    total += max(cur.rowcount or 0, 0)

    if include_live_feed:
        cur.execute(
            """
            INSERT INTO insem_candidates (
                farm_id, work_date, cow_number, group_num, lactation, insem_count,
                days_in_milk, gynec_status, source, heat_onset, insem_window,
                conception_chance, is_heifer, status
            )
            SELECT DISTINCT ON (BTRIM(elem->>'farm_tag'))
                %s,
                %s,
                NULLIF(BTRIM(elem->>'farm_tag'), ''),
                NULLIF(BTRIM(COALESCE(elem->>'group_no', '')), ''),
                NULLIF(elem->>'lactation', '')::int,
                NULLIF(elem->>'insem_count', '')::int,
                NULLIF(elem->>'days_in_milk', '')::int,
                NULLIF(elem->>'gynecological_status', ''),
                'afimilk_heat',
                NULLIF(elem->>'heat_onset', ''),
                NULLIF(elem->>'insem_window', ''),
                NULLIF(elem->>'conception_chance', ''),
                (COALESCE(NULLIF(elem->>'lactation', '')::int, -1) = 0 OR COALESCE(elem->>'group_no', '') LIKE '%%עגל%%'),
                'pending'
            FROM afimilk_live_feed_status lfs,
                 LATERAL jsonb_array_elements(COALESCE(lfs.active_cows, '[]'::jsonb)) AS elem
            WHERE lfs.feed_key = 'READY_INSEM'
              AND (lfs.last_report_at AT TIME ZONE 'Asia/Jerusalem')::date = %s
              AND COALESCE(BTRIM(elem->>'farm_tag'), '') <> ''
              AND NOT (
                  COALESCE(elem->>'gynecological_status', '') ~ '(הריון|הרה)'
                  AND COALESCE(elem->>'gynecological_status', '') !~ 'שלילי'
              )
            ORDER BY BTRIM(elem->>'farm_tag')
            ON CONFLICT (farm_id, work_date, cow_number) DO UPDATE SET
                group_num = COALESCE(EXCLUDED.group_num, insem_candidates.group_num),
                lactation = COALESCE(EXCLUDED.lactation, insem_candidates.lactation),
                insem_count = COALESCE(EXCLUDED.insem_count, insem_candidates.insem_count),
                days_in_milk = COALESCE(EXCLUDED.days_in_milk, insem_candidates.days_in_milk),
                gynec_status = COALESCE(EXCLUDED.gynec_status, insem_candidates.gynec_status),
                heat_onset = COALESCE(EXCLUDED.heat_onset, insem_candidates.heat_onset),
                insem_window = COALESCE(EXCLUDED.insem_window, insem_candidates.insem_window),
                conception_chance = COALESCE(EXCLUDED.conception_chance, insem_candidates.conception_chance),
                updated_at = NOW()
            WHERE COALESCE(insem_candidates.is_deleted, FALSE) = FALSE
              AND (
                  insem_candidates.group_num IS DISTINCT FROM COALESCE(EXCLUDED.group_num, insem_candidates.group_num)
                  OR insem_candidates.lactation IS DISTINCT FROM COALESCE(EXCLUDED.lactation, insem_candidates.lactation)
                  OR insem_candidates.insem_count IS DISTINCT FROM COALESCE(EXCLUDED.insem_count, insem_candidates.insem_count)
                  OR insem_candidates.days_in_milk IS DISTINCT FROM COALESCE(EXCLUDED.days_in_milk, insem_candidates.days_in_milk)
                  OR insem_candidates.gynec_status IS DISTINCT FROM COALESCE(EXCLUDED.gynec_status, insem_candidates.gynec_status)
                  OR insem_candidates.heat_onset IS DISTINCT FROM COALESCE(EXCLUDED.heat_onset, insem_candidates.heat_onset)
                  OR insem_candidates.insem_window IS DISTINCT FROM COALESCE(EXCLUDED.insem_window, insem_candidates.insem_window)
                  OR insem_candidates.conception_chance IS DISTINCT FROM COALESCE(EXCLUDED.conception_chance, insem_candidates.conception_chance)
              );
            """,
            (farm_id, work_date, work_date),
        )
        total += max(cur.rowcount or 0, 0)

    return total


def ingest_single_alert_file(path: Path, farm_id: str | None = None) -> dict:
    """Ingest one READY_INSEM, HEALTH_ANOMALIES, or DISTRESS CSV into Neon cleanly."""
    name = path.name
    digest = hashlib.sha256(path.read_bytes()).hexdigest()

    if "במצוקה" in name:
        alerts = parse_distress_file(path)
        rep_dt = parse_report_dt_from_name(name) or datetime.now(timezone.utc)
        live_cows = [
            {
                "farm_tag": a.farm_tag,
                "group_no": a.group_no,
                "branch": a.branch,
                "gynecological_status": a.gynecological_status,
                "duration_text": a.duration_text,
                "start_at": a.start_at.isoformat(),
                "recent_health_events": a.recent_health_events,
            }
            for a in alerts
        ]
        res = {"status": "UPDATED_LIVE", "rows": len(alerts), "sha256": digest}
        if alerts:
            res["distress_ingest"] = ingest_single_savefile(path, farm_id=farm_id)
        record_distress_snapshot(rep_dt, name, live_cows, farm_id=farm_id)
        return res

    is_ready = "מוכנות להזרעה" in name
    is_anom = "בריאות-שתי חריגות" in name
    if not (is_ready or is_anom):
        raise ValueError(f"Unrecognized AfiFarm alert CSV filename: {name}")

    ftype = "AFIMILK_READY_INSEM" if is_ready else "AFIMILK_HEALTH_ANOMALIES"
    conn = _connect(farm_id)
    ensure_alerts_schema(conn)
    cur = conn.cursor()
    try:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('ingest_afimilk_alerts'))")
        cur.execute(
            """
            INSERT INTO ingestions_log
                (file_name, file_hash, file_type, status, records_processed, coverage_report)
            VALUES (%s, %s, %s, 'PROCESSING', 0, '{}'::jsonb)
            ON CONFLICT (file_hash) DO UPDATE SET
                status = CASE
                    WHEN ingestions_log.status = 'VERIFIED'
                         AND ingestions_log.file_type = EXCLUDED.file_type THEN ingestions_log.status
                    ELSE 'PROCESSING'
                END,
                file_name = EXCLUDED.file_name,
                file_type = EXCLUDED.file_type
            RETURNING ingestion_id, status
            """,
            (name, digest, ftype),
        )
        ingestion_id, status = cur.fetchone()
        if status == "VERIFIED":
            conn.rollback()
            return {"file": name, "status": "ALREADY_VERIFIED", "sha256": digest, "rows": 0}

        synced_cands = 0
        if is_ready:
            rep_dt, rows = parse_ready_for_insem_file(path)
            tags = sorted({r.farm_tag for r in rows})
            uuids = _resolve_active_uuids(cur, tags)
            if rows:
                execute_values(
                    cur,
                    """
                    INSERT INTO afimilk_ready_for_insem (
                        animal_uuid, farm_tag, cow_flags, report_date, first_seen_at, last_seen_at,
                        branch, group_no, gynecological_status, lactation, insem_count, age_months,
                        days_in_milk, avg_daily_milk, days_after_heat, days_after_insem,
                        heat_onset, heat_end, insem_window, conception_chance,
                        activity_dev_1, activity_dev_2, days_since_group_change, days_since_trim,
                        days_after_preg_check, rec_bull_1_id, rec_bull_1_name,
                        rec_bull_2_id, rec_bull_2_name, alert_code, source_file, updated_at
                    )
                    VALUES %s
                    ON CONFLICT (farm_tag, report_date) DO UPDATE SET
                        animal_uuid = COALESCE(EXCLUDED.animal_uuid, afimilk_ready_for_insem.animal_uuid),
                        cow_flags = EXCLUDED.cow_flags,
                        first_seen_at = LEAST(afimilk_ready_for_insem.first_seen_at, EXCLUDED.first_seen_at),
                        last_seen_at = GREATEST(afimilk_ready_for_insem.last_seen_at, EXCLUDED.last_seen_at),
                        branch = EXCLUDED.branch,
                        group_no = EXCLUDED.group_no,
                        gynecological_status = EXCLUDED.gynecological_status,
                        lactation = EXCLUDED.lactation,
                        insem_count = EXCLUDED.insem_count,
                        age_months = EXCLUDED.age_months,
                        days_in_milk = EXCLUDED.days_in_milk,
                        avg_daily_milk = EXCLUDED.avg_daily_milk,
                        days_after_heat = EXCLUDED.days_after_heat,
                        days_after_insem = EXCLUDED.days_after_insem,
                        heat_onset = EXCLUDED.heat_onset,
                        heat_end = EXCLUDED.heat_end,
                        insem_window = EXCLUDED.insem_window,
                        conception_chance = EXCLUDED.conception_chance,
                        activity_dev_1 = EXCLUDED.activity_dev_1,
                        activity_dev_2 = EXCLUDED.activity_dev_2,
                        days_since_group_change = EXCLUDED.days_since_group_change,
                        days_since_trim = EXCLUDED.days_since_trim,
                        days_after_preg_check = EXCLUDED.days_after_preg_check,
                        rec_bull_1_id = EXCLUDED.rec_bull_1_id,
                        rec_bull_1_name = EXCLUDED.rec_bull_1_name,
                        rec_bull_2_id = EXCLUDED.rec_bull_2_id,
                        rec_bull_2_name = EXCLUDED.rec_bull_2_name,
                        alert_code = EXCLUDED.alert_code,
                        source_file = EXCLUDED.source_file,
                        updated_at = NOW()
                    """,
                    [
                        (
                            uuids.get(r.farm_tag), r.farm_tag, r.cow_flags, r.report_date, r.report_at, r.report_at,
                            r.branch, r.group_no, r.gynecological_status, r.lactation, r.insem_count, r.age_months,
                            r.days_in_milk, r.avg_daily_milk, r.days_after_heat, r.days_after_insem,
                            r.heat_onset, r.heat_end, r.insem_window, r.conception_chance,
                            r.activity_dev_1, r.activity_dev_2, r.days_since_group_change, r.days_since_trim,
                            r.days_after_preg_check, r.rec_bull_1_id, r.rec_bull_1_name,
                            r.rec_bull_2_id, r.rec_bull_2_name, r.alert_code, name,
                        )
                        for r in rows
                    ],
                    template="(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())",
                )
            if rep_dt:
                _upsert_live_feed_status(cur, "READY_INSEM", rep_dt, name, _live_payload_ready(rows))
                synced_cands = sync_ready_insem_to_candidates(cur, farm_id, rep_dt.date(), include_live_feed=False)
                if synced_cands > 0:
                    cur.execute("SELECT to_regclass('public.app_state_versions');")
                    if _scalar(cur.fetchone()):
                        cur.execute(
                            """
                            INSERT INTO app_state_versions (farm_id, app_key, version, updated_at)
                            VALUES (%s, 'insem', 1, NOW())
                            ON CONFLICT (farm_id, app_key) DO UPDATE SET
                                version = app_state_versions.version + 1,
                                updated_at = NOW();
                            """,
                            (farm_id,),
                        )
        else:
            rep_dt, rows = parse_health_anomalies_file(path)
            tags = sorted({r.farm_tag for r in rows})
            uuids = _resolve_active_uuids(cur, tags)
            if rows:
                execute_values(
                    cur,
                    """
                    INSERT INTO afimilk_health_anomalies (
                        animal_uuid, farm_tag, cow_flags, report_date, report_at,
                        group_no, days_in_milk, eats_flag, avg_daily_milk,
                        yield_rate_dev_1, yield_rate_dev_2, cond_dev_1, cond_dev_2,
                        pct_dev_1, pct_dev_2, daily_yield_dev_pct, daily_yield,
                        alert_code, source_file, updated_at
                    )
                    VALUES %s
                    ON CONFLICT (farm_tag, report_date) DO UPDATE SET
                        animal_uuid = COALESCE(EXCLUDED.animal_uuid, afimilk_health_anomalies.animal_uuid),
                        cow_flags = EXCLUDED.cow_flags,
                        report_at = GREATEST(afimilk_health_anomalies.report_at, EXCLUDED.report_at),
                        group_no = EXCLUDED.group_no,
                        days_in_milk = EXCLUDED.days_in_milk,
                        eats_flag = EXCLUDED.eats_flag,
                        avg_daily_milk = EXCLUDED.avg_daily_milk,
                        yield_rate_dev_1 = EXCLUDED.yield_rate_dev_1,
                        yield_rate_dev_2 = EXCLUDED.yield_rate_dev_2,
                        cond_dev_1 = EXCLUDED.cond_dev_1,
                        cond_dev_2 = EXCLUDED.cond_dev_2,
                        pct_dev_1 = EXCLUDED.pct_dev_1,
                        pct_dev_2 = EXCLUDED.pct_dev_2,
                        daily_yield_dev_pct = EXCLUDED.daily_yield_dev_pct,
                        daily_yield = EXCLUDED.daily_yield,
                        alert_code = EXCLUDED.alert_code,
                        source_file = EXCLUDED.source_file,
                        updated_at = NOW()
                    WHERE afimilk_health_anomalies.report_at <= EXCLUDED.report_at
                    """,
                    [
                        (
                            uuids.get(r.farm_tag), r.farm_tag, r.cow_flags, r.report_date, r.report_at,
                            r.group_no, r.days_in_milk, r.eats_flag, r.avg_daily_milk,
                            r.yield_rate_dev_1, r.yield_rate_dev_2, r.cond_dev_1, r.cond_dev_2,
                            r.pct_dev_1, r.pct_dev_2, r.daily_yield_dev_pct, r.daily_yield,
                            r.alert_code, name,
                        )
                        for r in rows
                    ],
                    template="(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())",
                )
            if rep_dt:
                _upsert_live_feed_status(cur, "HEALTH_ANOMALIES", rep_dt, name, _live_payload_anomaly(rows))

        cur.execute(
            """
            UPDATE ingestions_log
            SET status = 'VERIFIED', records_processed = %s,
                coverage_report = %s
            WHERE ingestion_id = %s
            """,
            (len(rows), Json({"rows": len(rows), "report_at": rep_dt.isoformat() if rep_dt else None}), ingestion_id),
        )
        conn.commit()
        if is_ready and synced_cands > 0:
            try:
                from backend.insem_api import invalidate_insem_cache
                invalidate_insem_cache(farm_id)
            except Exception:
                pass
        return {"file": name, "status": "VERIFIED", "file_type": ftype, "sha256": digest, "rows": len(rows), "candidates_synced": synced_cands}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def bulk_ingest_history(
    afishare_dir: Path = Path(r"C:\Users\SagiGurfinkel\OneDrive\AIShare\AFIShare"),
    savefile_dir: Path = Path(r"C:\AFIFARM\SAVEFILE"),
    farm_id: str | None = None,
) -> dict:
    """Fast deduplicated backfill of all ready-for-insem, health-anomalies, and recent distress CSVs."""
    ready_files = sorted(afishare_dir.glob("מוכנות להזרעה 2 *.csv"), key=lambda p: parse_report_dt_from_name(p.name) or datetime.min.replace(tzinfo=timezone.utc))
    anom_files = sorted(afishare_dir.glob("בריאות-שתי חריגות 2 *.csv"), key=lambda p: parse_report_dt_from_name(p.name) or datetime.min.replace(tzinfo=timezone.utc))
    dist_files = sorted(savefile_dir.glob("בעלי חיים במצוקה 2 *.csv"), key=lambda p: parse_report_dt_from_name(p.name) or datetime.min.replace(tzinfo=timezone.utc))

    # Aggregate in memory by (farm_tag, report_date) keeping first_seen_at / last_seen_at
    ready_map: dict[tuple[str, date], tuple[datetime, datetime, ReadyInsemRow, str]] = {}
    latest_ready_dt: datetime | None = None
    latest_ready_name: str = ""
    latest_ready_rows: list[ReadyInsemRow] = []

    for fp in ready_files:
        rep_dt, rows = parse_ready_for_insem_file(fp)
        if rep_dt is None:
            continue
        if latest_ready_dt is None or rep_dt >= latest_ready_dt:
            latest_ready_dt = rep_dt
            latest_ready_name = fp.name
            latest_ready_rows = rows
        for r in rows:
            k = (r.farm_tag, r.report_date)
            if k not in ready_map:
                ready_map[k] = (rep_dt, rep_dt, r, fp.name)
            else:
                fs, ls, prev_r, _ = ready_map[k]
                new_fs = min(fs, rep_dt)
                if rep_dt >= ls:
                    ready_map[k] = (new_fs, rep_dt, r, fp.name)
                else:
                    ready_map[k] = (new_fs, ls, prev_r, _)

    anom_map: dict[tuple[str, date], tuple[HealthAnomalyRow, str]] = {}
    latest_anom_dt: datetime | None = None
    latest_anom_name: str = ""
    latest_anom_rows: list[HealthAnomalyRow] = []

    for fp in anom_files:
        rep_dt, rows = parse_health_anomalies_file(fp)
        if rep_dt is None:
            continue
        if latest_anom_dt is None or rep_dt >= latest_anom_dt:
            latest_anom_dt = rep_dt
            latest_anom_name = fp.name
            latest_anom_rows = rows
        for r in rows:
            k = (r.farm_tag, r.report_date)
            if k not in anom_map or rep_dt >= anom_map[k][0].report_at:
                anom_map[k] = (r, fp.name)

    # Check newest non-empty and newest overall distress files
    nonempty_recent_dist = [f for f in dist_files[-300:] if f.stat().st_size > 180]
    for dfp in nonempty_recent_dist[-10:]:
        ingest_single_savefile(dfp, farm_id=farm_id)

    latest_dist_file = dist_files[-1] if dist_files else None
    latest_dist_dt = parse_report_dt_from_name(latest_dist_file.name) if latest_dist_file else None
    latest_dist_rows = parse_distress_file(latest_dist_file) if latest_dist_file else []

    conn = _connect(farm_id)
    ensure_alerts_schema(conn)
    cur = conn.cursor()
    try:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('ingest_afimilk_alerts'))")
        all_tags = sorted({t for (t, _) in ready_map} | {t for (t, _) in anom_map})
        uuids = _resolve_active_uuids(cur, all_tags)

        if ready_map:
            execute_values(
                cur,
                """
                INSERT INTO afimilk_ready_for_insem (
                    animal_uuid, farm_tag, cow_flags, report_date, first_seen_at, last_seen_at,
                    branch, group_no, gynecological_status, lactation, insem_count, age_months,
                    days_in_milk, avg_daily_milk, days_after_heat, days_after_insem,
                    heat_onset, heat_end, insem_window, conception_chance,
                    activity_dev_1, activity_dev_2, days_since_group_change, days_since_trim,
                    days_after_preg_check, rec_bull_1_id, rec_bull_1_name,
                    rec_bull_2_id, rec_bull_2_name, alert_code, source_file, updated_at
                )
                VALUES %s
                ON CONFLICT (farm_tag, report_date) DO UPDATE SET
                    animal_uuid = COALESCE(EXCLUDED.animal_uuid, afimilk_ready_for_insem.animal_uuid),
                    cow_flags = EXCLUDED.cow_flags,
                    first_seen_at = LEAST(afimilk_ready_for_insem.first_seen_at, EXCLUDED.first_seen_at),
                    last_seen_at = GREATEST(afimilk_ready_for_insem.last_seen_at, EXCLUDED.last_seen_at),
                    branch = EXCLUDED.branch,
                    group_no = EXCLUDED.group_no,
                    gynecological_status = EXCLUDED.gynecological_status,
                    lactation = EXCLUDED.lactation,
                    insem_count = EXCLUDED.insem_count,
                    age_months = EXCLUDED.age_months,
                    days_in_milk = EXCLUDED.days_in_milk,
                    avg_daily_milk = EXCLUDED.avg_daily_milk,
                    days_after_heat = EXCLUDED.days_after_heat,
                    days_after_insem = EXCLUDED.days_after_insem,
                    heat_onset = EXCLUDED.heat_onset,
                    heat_end = EXCLUDED.heat_end,
                    insem_window = EXCLUDED.insem_window,
                    conception_chance = EXCLUDED.conception_chance,
                    activity_dev_1 = EXCLUDED.activity_dev_1,
                    activity_dev_2 = EXCLUDED.activity_dev_2,
                    days_since_group_change = EXCLUDED.days_since_group_change,
                    days_since_trim = EXCLUDED.days_since_trim,
                    days_after_preg_check = EXCLUDED.days_after_preg_check,
                    rec_bull_1_id = EXCLUDED.rec_bull_1_id,
                    rec_bull_1_name = EXCLUDED.rec_bull_1_name,
                    rec_bull_2_id = EXCLUDED.rec_bull_2_id,
                    rec_bull_2_name = EXCLUDED.rec_bull_2_name,
                    alert_code = EXCLUDED.alert_code,
                    source_file = EXCLUDED.source_file,
                    updated_at = NOW()
                """,
                [
                    (
                        uuids.get(r.farm_tag), r.farm_tag, r.cow_flags, r.report_date, fs, ls,
                        r.branch, r.group_no, r.gynecological_status, r.lactation, r.insem_count, r.age_months,
                        r.days_in_milk, r.avg_daily_milk, r.days_after_heat, r.days_after_insem,
                        r.heat_onset, r.heat_end, r.insem_window, r.conception_chance,
                        r.activity_dev_1, r.activity_dev_2, r.days_since_group_change, r.days_since_trim,
                        r.days_after_preg_check, r.rec_bull_1_id, r.rec_bull_1_name,
                        r.rec_bull_2_id, r.rec_bull_2_name, r.alert_code, fname,
                    )
                    for (fs, ls, r, fname) in ready_map.values()
                ],
                template="(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())",
                page_size=1000,
            )

        if anom_map:
            execute_values(
                cur,
                """
                INSERT INTO afimilk_health_anomalies (
                    animal_uuid, farm_tag, cow_flags, report_date, report_at,
                    group_no, days_in_milk, eats_flag, avg_daily_milk,
                    yield_rate_dev_1, yield_rate_dev_2, cond_dev_1, cond_dev_2,
                    pct_dev_1, pct_dev_2, daily_yield_dev_pct, daily_yield,
                    alert_code, source_file, updated_at
                )
                VALUES %s
                ON CONFLICT (farm_tag, report_date) DO UPDATE SET
                    animal_uuid = COALESCE(EXCLUDED.animal_uuid, afimilk_health_anomalies.animal_uuid),
                    cow_flags = EXCLUDED.cow_flags,
                    report_at = GREATEST(afimilk_health_anomalies.report_at, EXCLUDED.report_at),
                    group_no = EXCLUDED.group_no,
                    days_in_milk = EXCLUDED.days_in_milk,
                    eats_flag = EXCLUDED.eats_flag,
                    avg_daily_milk = EXCLUDED.avg_daily_milk,
                    yield_rate_dev_1 = EXCLUDED.yield_rate_dev_1,
                    yield_rate_dev_2 = EXCLUDED.yield_rate_dev_2,
                    cond_dev_1 = EXCLUDED.cond_dev_1,
                    cond_dev_2 = EXCLUDED.cond_dev_2,
                    pct_dev_1 = EXCLUDED.pct_dev_1,
                    pct_dev_2 = EXCLUDED.pct_dev_2,
                    daily_yield_dev_pct = EXCLUDED.daily_yield_dev_pct,
                    daily_yield = EXCLUDED.daily_yield,
                    alert_code = EXCLUDED.alert_code,
                    source_file = EXCLUDED.source_file,
                    updated_at = NOW()
                WHERE afimilk_health_anomalies.report_at <= EXCLUDED.report_at
                """,
                [
                    (
                        uuids.get(r.farm_tag), r.farm_tag, r.cow_flags, r.report_date, r.report_at,
                        r.group_no, r.days_in_milk, r.eats_flag, r.avg_daily_milk,
                        r.yield_rate_dev_1, r.yield_rate_dev_2, r.cond_dev_1, r.cond_dev_2,
                        r.pct_dev_1, r.pct_dev_2, r.daily_yield_dev_pct, r.daily_yield,
                        r.alert_code, fname,
                    )
                    for (r, fname) in anom_map.values()
                ],
                template="(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())",
                page_size=1000,
            )

        if latest_ready_dt:
            _upsert_live_feed_status(cur, "READY_INSEM", latest_ready_dt, latest_ready_name, _live_payload_ready(latest_ready_rows))
            sync_ready_insem_to_candidates(cur, "0320013", latest_ready_dt.date(), include_live_feed=True)
        if latest_anom_dt:
            _upsert_live_feed_status(cur, "HEALTH_ANOMALIES", latest_anom_dt, latest_anom_name, _live_payload_anomaly(latest_anom_rows))
        if latest_dist_file and latest_dist_dt:
            dist_live = [
                {
                    "farm_tag": a.farm_tag,
                    "group_no": a.group_no,
                    "branch": a.branch,
                    "gynecological_status": a.gynecological_status,
                    "duration_text": a.duration_text,
                    "start_at": a.start_at.isoformat(),
                    "recent_health_events": a.recent_health_events,
                }
                for a in latest_dist_rows
            ]
            _upsert_live_feed_status(cur, "DISTRESS", latest_dist_dt, latest_dist_file.name, dist_live)

        conn.commit()
        return {
            "ready_files_scanned": len(ready_files),
            "ready_daily_rows": len(ready_map),
            "ready_latest": {"at": str(latest_ready_dt), "cows": len(latest_ready_rows)},
            "anom_files_scanned": len(anom_files),
            "anom_daily_rows": len(anom_map),
            "anom_latest": {"at": str(latest_anom_dt), "cows": len(latest_anom_rows)},
            "distress_latest": {"file": latest_dist_file.name if latest_dist_file else None, "cows": len(latest_dist_rows)},
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main():
    ap = argparse.ArgumentParser(description="Ingest AfiFarm ready-for-insem, health-anomalies, and distress CSVs.")
    ap.add_argument("--bulk", action="store_true", help="Bulk ingest history from OneDrive AFIShare + SAVEFILE")
    ap.add_argument("file", nargs="?", type=Path, help="Single CSV file path")
    args = ap.parse_args()
    if args.bulk:
        print(bulk_ingest_history())
    elif args.file:
        print(ingest_single_alert_file(args.file))
    else:
        ap.error("Provide either --bulk or a file path")


if __name__ == "__main__":
    main()
