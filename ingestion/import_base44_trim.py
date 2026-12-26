#!/usr/bin/env python3
"""Import historical BakAI-1 Hoof Trim data (official_farm) idempotently into BakAI-II Neon."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import Json, RealDictCursor, execute_batch

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
load_dotenv(REPO_ROOT / ".env.local")
load_dotenv(REPO_ROOT / ".env")

DEFAULT_DATA_JSON = Path(
    r"C:\Users\SagiGurfinkel\.gemini\antigravity\brain\7287238b-9d92-4b8e-bbe5-889aeaa3baab\scratch\trim_export\DATA.json"
)

HOOF_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS trim_rules (
    farm_id VARCHAR(20) PRIMARY KEY DEFAULT '0320013',
    recent_trim_days INTEGER NOT NULL DEFAULT 10,
    urgent_score NUMERIC(6,2) NOT NULL DEFAULT 70,
    urgent_rise NUMERIC(6,2) NOT NULL DEFAULT 25,
    rise_days INTEGER NOT NULL DEFAULT 4,
    medium_min_score NUMERIC(6,2) NOT NULL DEFAULT 60,
    medium_min_rise NUMERIC(6,2) NOT NULL DEFAULT 5,
    queue_min INTEGER NOT NULL DEFAULT 10,
    urgent_top_severe INTEGER NOT NULL DEFAULT 10,
    urgent_top_trend INTEGER NOT NULL DEFAULT 5,
    trend_min_rise NUMERIC(6,2) NOT NULL DEFAULT 10,
    updated_by TEXT,
    updated_note TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS trim_tasks (
    task_id TEXT PRIMARY KEY DEFAULT gen_random_uuid()::text,
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    cow_number VARCHAR(32) NOT NULL,
    group_name TEXT,
    source VARCHAR(40) NOT NULL DEFAULT 'דרישה ידנית',
    request_reason TEXT,
    urgency VARCHAR(24) NOT NULL DEFAULT 'רגיל',
    mobility_score NUMERIC(6,2),
    request_date DATE,
    status VARCHAR(24) NOT NULL DEFAULT 'ממתין',
    needs_followup BOOLEAN NOT NULL DEFAULT FALSE,
    antibiotic_recommended BOOLEAN NOT NULL DEFAULT FALSE,
    followup_due_date DATE,
    trim_date DATE,
    notes TEXT,
    mobility_days TEXT,
    mobility_trend TEXT,
    noa_outbox_sent BOOLEAN NOT NULL DEFAULT FALSE,
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_trim_tasks_queue
    ON trim_tasks (farm_id, status, urgency, mobility_score DESC) WHERE is_deleted = FALSE;
CREATE INDEX IF NOT EXISTS idx_trim_tasks_cow
    ON trim_tasks (farm_id, cow_number, trim_date DESC) WHERE is_deleted = FALSE;

CREATE TABLE IF NOT EXISTS trim_results (
    result_id TEXT PRIMARY KEY DEFAULT gen_random_uuid()::text,
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    task_id TEXT,
    cow_number VARCHAR(32) NOT NULL,
    trim_date DATE,
    leg VARCHAR(32) NOT NULL,
    leg_status VARCHAR(24) NOT NULL DEFAULT 'תקין',
    findings JSONB NOT NULL DEFAULT '[]'::jsonb,
    diagnoses JSONB NOT NULL DEFAULT '[]'::jsonb,
    finding_other TEXT,
    treatment TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_trim_results_task ON trim_results (farm_id, task_id, leg);
CREATE INDEX IF NOT EXISTS idx_trim_results_cow ON trim_results (farm_id, cow_number, trim_date DESC);

CREATE TABLE IF NOT EXISTS trim_rounds (
    id TEXT PRIMARY KEY DEFAULT gen_random_uuid()::text,
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    round_id VARCHAR(64) NOT NULL,
    label TEXT,
    status VARCHAR(24) NOT NULL DEFAULT 'בביצוע',
    planned_cows INTEGER,
    trimmed_count INTEGER NOT NULL DEFAULT 0,
    started_at TIMESTAMPTZ,
    closed_at TIMESTAMPTZ,
    closed_by TEXT,
    note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_id, round_id)
);

CREATE TABLE IF NOT EXISTS trim_round_cows (
    id TEXT PRIMARY KEY DEFAULT gen_random_uuid()::text,
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    round_id VARCHAR(64) NOT NULL,
    cow_number VARCHAR(32) NOT NULL,
    group_name TEXT,
    sort_order INTEGER,
    status VARCHAR(24) NOT NULL DEFAULT 'ממתין',
    trim_date DATE,
    last_trim_date DATE,
    days_since_last_trim INTEGER,
    mobility_score NUMERIC(6,2),
    dim INTEGER,
    lactation INTEGER,
    age_months NUMERIC(6,2),
    pregnancy_days INTEGER,
    notes TEXT,
    marked_at TIMESTAMPTZ,
    marked_by TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_id, round_id, cow_number)
);
"""


def _norm_farm_id(v: Any) -> str:
    s = str(v or "").strip()
    return "0320013" if s == "320013" else (s or "0320013")


def _d10(v: Any) -> str | None:
    if not v:
        return None
    s = str(v).strip()
    return s[:10] if len(s) >= 10 else None


def _num_int(v: Any) -> int | None:
    if v is None or v == "":
        return None
    try:
        return int(round(float(v)))
    except Exception:
        return None


def _num_float(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except Exception:
        return None


def run(data_json_path: Path = DEFAULT_DATA_JSON, farm_id: str = "0320013") -> dict[str, int]:
    payload = json.loads(data_json_path.read_text(encoding="utf-8"))
    official = (payload.get("sources") or {}).get("official_farm", {}).get("entities") or {}

    rules_recs = list((official.get("TrimRules") or {}).get("records") or [])
    rounds_recs = list((official.get("TrimRound") or {}).get("records") or [])
    round_cow_recs = list((official.get("TrimRoundCow") or {}).get("records") or [])
    task_recs = list((official.get("TrimTask") or {}).get("records") or [])
    result_recs = list((official.get("TrimResult") or {}).get("records") or [])

    from backend.auth import resolve_farm_db_conn

    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute(HOOF_SCHEMA_SQL)

        # 1. TrimRules
        for r in rules_recs:
            fid = _norm_farm_id(r.get("farm_id") or farm_id)
            cur.execute(
                """
                INSERT INTO trim_rules (
                    farm_id, recent_trim_days, urgent_score, urgent_rise, rise_days,
                    medium_min_score, medium_min_rise, queue_min, urgent_top_severe,
                    urgent_top_trend, trend_min_rise, updated_by, updated_note
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (farm_id) DO UPDATE SET
                    recent_trim_days = EXCLUDED.recent_trim_days,
                    urgent_score = EXCLUDED.urgent_score,
                    urgent_rise = EXCLUDED.urgent_rise,
                    rise_days = EXCLUDED.rise_days,
                    medium_min_score = EXCLUDED.medium_min_score,
                    medium_min_rise = EXCLUDED.medium_min_rise,
                    queue_min = EXCLUDED.queue_min,
                    urgent_top_severe = EXCLUDED.urgent_top_severe,
                    urgent_top_trend = EXCLUDED.urgent_top_trend,
                    trend_min_rise = EXCLUDED.trend_min_rise,
                    updated_by = COALESCE(EXCLUDED.updated_by, 'import_base44_trim'),
                    updated_note = COALESCE(EXCLUDED.updated_note, 'ייבוא מ-BakAI-1'),
                    updated_at = NOW();
                """,
                (
                    fid,
                    _num_int(r.get("recent_trim_days")) or 10,
                    _num_float(r.get("urgent_score")) or 70.0,
                    _num_float(r.get("urgent_rise")) or 25.0,
                    _num_int(r.get("rise_days")) or 4,
                    _num_float(r.get("medium_min_score")) or 60.0,
                    _num_float(r.get("medium_min_rise")) or 5.0,
                    _num_int(r.get("queue_min")) or 10,
                    _num_int(r.get("urgent_top_severe")) or 10,
                    _num_int(r.get("urgent_top_trend")) or 5,
                    _num_float(r.get("trend_min_rise")) or 10.0,
                    r.get("updated_by"),
                    r.get("updated_note"),
                ),
            )

        # 2. TrimRound
        for r in rounds_recs:
            fid = _norm_farm_id(r.get("farm_id") or farm_id)
            cur.execute(
                """
                INSERT INTO trim_rounds (
                    id, farm_id, round_id, label, status, planned_cows, trimmed_count,
                    started_at, closed_at, closed_by, note, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s::timestamptz, NOW()), COALESCE(%s::timestamptz, NOW()))
                ON CONFLICT (farm_id, round_id) DO UPDATE SET
                    label = EXCLUDED.label,
                    status = EXCLUDED.status,
                    planned_cows = EXCLUDED.planned_cows,
                    trimmed_count = EXCLUDED.trimmed_count,
                    closed_at = COALESCE(EXCLUDED.closed_at, trim_rounds.closed_at),
                    note = COALESCE(EXCLUDED.note, trim_rounds.note);
                """,
                (
                    str(r.get("id") or r.get("round_id")),
                    fid,
                    str(r.get("round_id")),
                    r.get("label"),
                    r.get("status") or "נסגר",
                    _num_int(r.get("planned_cows")),
                    _num_int(r.get("trimmed_count")) or 0,
                    r.get("started_at"),
                    r.get("closed_at"),
                    r.get("closed_by"),
                    r.get("note"),
                    r.get("created_date"),
                    r.get("updated_date"),
                ),
            )

        # 3. TrimRoundCow
        rc_rows = []
        for r in round_cow_recs:
            fid = _norm_farm_id(r.get("farm_id") or farm_id)
            rc_rows.append((
                str(r.get("id")),
                fid,
                str(r.get("round_id")),
                str(r.get("cow_number") or "").strip(),
                r.get("group_name"),
                _num_int(r.get("sort_order")),
                r.get("status") or "טולפה",
                _d10(r.get("trim_date")),
                _d10(r.get("last_trim_date")),
                _num_int(r.get("days_since_last_trim")),
                _num_float(r.get("mobility_score")),
                _num_int(r.get("dim")),
                _num_int(r.get("lactation")),
                _num_float(r.get("age_months")),
                _num_int(r.get("pregnancy_days")),
                r.get("notes"),
                r.get("marked_at"),
                r.get("marked_by"),
                r.get("created_date"),
                r.get("updated_date"),
            ))
        if rc_rows:
            execute_batch(
                cur,
                """
                INSERT INTO trim_round_cows (
                    id, farm_id, round_id, cow_number, group_name, sort_order, status,
                    trim_date, last_trim_date, days_since_last_trim, mobility_score,
                    dim, lactation, age_months, pregnancy_days, notes, marked_at, marked_by,
                    created_at, updated_at
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s::timestamptz, %s, COALESCE(%s::timestamptz, NOW()), COALESCE(%s::timestamptz, NOW())
                )
                ON CONFLICT (farm_id, round_id, cow_number) DO UPDATE SET
                    status = EXCLUDED.status,
                    trim_date = COALESCE(EXCLUDED.trim_date, trim_round_cows.trim_date),
                    notes = COALESCE(EXCLUDED.notes, trim_round_cows.notes);
                """,
                rc_rows,
                page_size=250,
            )

        # 4. TrimTask (retire stale Nov 2026 'ממתין' -> 'בוטל' with migration note)
        task_rows = []
        retired_stale = 0
        for r in task_recs:
            fid = _norm_farm_id(r.get("farm_id") or farm_id)
            st = str(r.get("status") or "ממתין").strip()
            notes = r.get("notes")
            if st in ("ממתין", "בטיפול"):
                st = "בוטל"
                retired_stale += 1
                notes = ((notes + " | ") if notes else "") + "התיישן מ-BakAI-1 — התור החי מנוהל מ-CattleEye ב-BakAI-II"
            task_rows.append((
                str(r.get("id")),
                fid,
                str(r.get("cow_number") or "").strip(),
                r.get("group"),
                r.get("source") or "דרישה ידנית",
                r.get("request_reason"),
                r.get("urgency") or "רגיל",
                _num_float(r.get("mobility_score")),
                _d10(r.get("request_date") or r.get("created_date")),
                st,
                bool(r.get("needs_followup", False)),
                bool(r.get("antibiotic_recommended", False)),
                _d10(r.get("followup_due_date")),
                _d10(r.get("trim_date")),
                notes,
                r.get("mobility_days"),
                r.get("mobility_trend"),
                r.get("created_date"),
                r.get("updated_date"),
            ))
        if task_rows:
            execute_batch(
                cur,
                """
                INSERT INTO trim_tasks (
                    task_id, farm_id, cow_number, group_name, source, request_reason,
                    urgency, mobility_score, request_date, status, needs_followup,
                    antibiotic_recommended, followup_due_date, trim_date, notes,
                    mobility_days, mobility_trend, created_at, updated_at
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    COALESCE(%s::timestamptz, NOW()), COALESCE(%s::timestamptz, NOW())
                )
                ON CONFLICT (task_id) DO NOTHING;
                """,
                task_rows,
                page_size=250,
            )

        # 5. TrimResult (preserves all 1069 records including 21 orphans cleanly)
        res_rows = []
        for r in result_recs:
            fid = _norm_farm_id(r.get("farm_id") or farm_id)
            res_rows.append((
                str(r.get("id")),
                fid,
                str(r.get("task_id")).strip() if r.get("task_id") else None,
                str(r.get("cow_number") or "").strip(),
                _d10(r.get("trim_date")),
                str(r.get("leg") or "").strip(),
                str(r.get("leg_status") or "תקין").strip(),
                Json(list(r.get("findings") or [])),
                Json(list(r.get("diagnoses") or [])),
                r.get("finding_other"),
                r.get("treatment"),
                r.get("created_date"),
                r.get("updated_date"),
            ))
        if res_rows:
            execute_batch(
                cur,
                """
                INSERT INTO trim_results (
                    result_id, farm_id, task_id, cow_number, trim_date, leg,
                    leg_status, findings, diagnoses, finding_other, treatment,
                    created_at, updated_at
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    COALESCE(%s::timestamptz, NOW()), COALESCE(%s::timestamptz, NOW())
                )
                ON CONFLICT (result_id) DO NOTHING;
                """,
                res_rows,
                page_size=250,
            )

        conn.commit()

        counts = {}
        for tbl in ("trim_rules", "trim_rounds", "trim_round_cows", "trim_tasks", "trim_results"):
            cur.execute(f"SELECT COUNT(*) AS cnt FROM {tbl} WHERE farm_id = %s", (farm_id,))
            counts[tbl] = int(cur.fetchone()["cnt"])
        cur.execute(
            """
            SELECT COUNT(*) AS cnt FROM trim_results tr
            WHERE tr.farm_id = %s
              AND (tr.task_id IS NULL OR NOT EXISTS (SELECT 1 FROM trim_tasks tt WHERE tt.task_id = tr.task_id))
            """,
            (farm_id,),
        )
        counts["orphan_results"] = int(cur.fetchone()["cnt"])
        counts["retired_stale_tasks"] = retired_stale
        return counts
    finally:
        conn.close()


if __name__ == "__main__":
    p = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DATA_JSON
    res = run(p, farm_id="0320013")
    print("Hoof import completed:", json.dumps(res, ensure_ascii=False))
