from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
import secrets
import uuid
from urllib.parse import quote, urlunparse

import httpx
import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import Json, RealDictCursor

logger = logging.getLogger("bakai.ai_agent")
_FRIENDLY_RETRY_MSG = (
    "מצטער, העיבוד נקטע זמנית לפני שהושלם (ייתכן עומס רגעי במנוע הנתונים). "
    "נא לשלוח את השאלה שוב ואשמח להשיב מיד."
)


def _json_safe(obj):
    """Ensure nested tool outputs containing datetime/date/Decimal/UUID are strictly JSON-serializable."""
    return json.loads(json.dumps(obj, ensure_ascii=False, default=str))

from backend.auth import get_core_conn, resolve_farm_db_conn
from backend.farm_studio_api import (
    get_avidan_reports_summary,
    run_farm_read_sql as _studio_run_farm_sql,
    studio_delete_app,
    studio_get_app,
    studio_get_app_settings,
    studio_list_apps,
    studio_rollback_app,
    studio_rollback_app_settings,
    studio_save_app,
    studio_templates_for_farm,
    studio_update_app_settings,
)
from backend.reports import ensure_reports_schema, get_report, parse_markdown_to_sections, save_report, update_report
from backend.research_engine import (
    analyze_disease_precursors,
    discover_noa_research_definitions,
    manage_noa_research_preset,
    run_herd_cohort_analysis,
    search_veterinary_literature,
)

load_dotenv(".env.local")
load_dotenv()

MEMORY_DAYS = 0  # 0 = infinite retention; rolling summary keeps Gemini fast across unlimited turns
MAX_HISTORY_MESSAGES = 60
SUMMARIZE_THRESHOLD = 48
PUBLIC_BASE_URL = (
    os.getenv("PUBLIC_BASE_URL")
    or os.getenv("RENDER_EXTERNAL_URL")
    or "https://bakai-ii-cloud.onrender.com"
).strip().rstrip("/")

_SCHEMA_READY = False


def _get_conn(farm_id: str | None = None):
    if farm_id:
        return resolve_farm_db_conn(farm_id)
    db_url = os.getenv("DATABASE_URL") or os.getenv("NEON_DATABASE_URL")
    if not db_url:
        raise RuntimeError("DATABASE_URL is not configured")
    return psycopg2.connect(db_url, cursor_factory=RealDictCursor)


def ensure_chat_schema(conn=None) -> None:
    """Create chat_sessions and chat_messages tables idempotently if missing."""
    global _SCHEMA_READY
    if _SCHEMA_READY:
        return
    own_conn = conn is None
    if own_conn:
        conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS chat_sessions (
                    session_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    farm_id VARCHAR(20) NOT NULL,
                    title TEXT,
                    summary TEXT,
                    summarized_count INT NOT NULL DEFAULT 0,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
                    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_chat_sessions_farm_updated
                    ON chat_sessions (farm_id, updated_at DESC);

                CREATE TABLE IF NOT EXISTS chat_messages (
                    message_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    session_id UUID NOT NULL REFERENCES chat_sessions(session_id) ON DELETE CASCADE,
                    role VARCHAR(20) NOT NULL CHECK (role IN ('user', 'assistant')),
                    content TEXT NOT NULL,
                    tool_calls JSONB,
                    attachments JSONB,
                    seq BIGSERIAL,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );
                ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS attachments JSONB;
                ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS seq BIGSERIAL;
                CREATE INDEX IF NOT EXISTS idx_chat_messages_session_created
                    ON chat_messages (session_id, created_at ASC);
                CREATE INDEX IF NOT EXISTS idx_chat_messages_session_seq
                    ON chat_messages (session_id, seq ASC);
                ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS owner_key TEXT;
                ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS owner_label TEXT;
                CREATE INDEX IF NOT EXISTS idx_chat_sessions_farm_owner_updated
                    ON chat_sessions (farm_id, owner_key, updated_at DESC);
            """)
        conn.commit()
        _SCHEMA_READY = True
    finally:
        if own_conn:
            conn.close()


# === Domain Tools (Neon DB) ===

def get_herd_summary(farm_id: str = "0320013") -> dict:
    conn = _get_conn(farm_id)
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT
                    COUNT(*) FILTER (WHERE herd_status = 'ACTIVE') AS active_cows,
                    COUNT(*) FILTER (WHERE herd_status = 'EXITED') AS exited_cows,
                    COUNT(*) FILTER (WHERE last_daily_yield > 0 AND herd_status = 'ACTIVE') AS milking_cows,
                    MAX(last_milk_date) AS latest_milk_date,
                    ROUND(AVG(last_daily_yield) FILTER (WHERE herd_status = 'ACTIVE' AND last_daily_yield > 0), 2) AS avg_daily_yield,
                    ROUND(SUM(last_daily_yield) FILTER (WHERE herd_status = 'ACTIVE' AND last_daily_yield > 0), 1) AS total_daily_milk,
                    COUNT(*) FILTER (WHERE herd_status = 'ACTIVE' AND weekly_ecm > 0) AS weekly_ecm_cows,
                    ROUND(AVG(weekly_ecm) FILTER (WHERE herd_status = 'ACTIVE' AND weekly_ecm > 0), 2) AS avg_weekly_ecm,
                    ROUND(SUM(weekly_ecm) FILTER (WHERE herd_status = 'ACTIVE' AND weekly_ecm > 0), 1) AS total_weekly_ecm,
                    COUNT(*) FILTER (WHERE herd_status = 'ACTIVE' AND marked_for_exit = TRUE) AS marked_for_exit_count,
                    COUNT(*) FILTER (WHERE herd_status = 'ACTIVE' AND needs_review = TRUE) AS needs_review_count
                FROM cattle_master_state
            """)
            res = dict(cur.fetchone())
            cur.execute("SELECT MAX(event_date::date) AS latest_snapshot_date FROM events_ledger WHERE event_category = 'HERD_SNAPSHOT'")
            snap = cur.fetchone()
            res["latest_snapshot_date"] = snap["latest_snapshot_date"] if snap else None
        return json.loads(json.dumps(res, default=str))
    finally:
        conn.close()


def get_group_breakdown(farm_id: str = "0320013") -> list:
    conn = _get_conn(farm_id)
    try:
        with conn.cursor() as cur:
            cur.execute("""
                WITH latest_snap AS (
                    SELECT DISTINCT ON (animal_uuid)
                        animal_uuid,
                        NULLIF(payload->>'lactation', '')::int AS lactation
                    FROM events_ledger
                    WHERE event_category = 'HERD_SNAPSHOT'
                    ORDER BY animal_uuid, event_date DESC
                )
                SELECT
                    COALESCE(cms.current_group, 'ללא קבוצה') AS group_name,
                    COUNT(*) AS head_count,
                    COUNT(*) FILTER (WHERE COALESCE(ls.lactation, 0) = 0) AS lactation_0,
                    COUNT(*) FILTER (WHERE ls.lactation = 1) AS lactation_1,
                    COUNT(*) FILTER (WHERE ls.lactation >= 2) AS lactation_2_plus,
                    ROUND(AVG(cms.weekly_ecm) FILTER (WHERE cms.weekly_ecm > 0), 2) AS avg_weekly_ecm,
                    COALESCE(ROUND(SUM(cms.weekly_ecm) FILTER (WHERE cms.weekly_ecm > 0), 1), 0) AS total_weekly_ecm,
                    ROUND(AVG(cms.last_daily_yield) FILTER (WHERE cms.last_daily_yield > 0), 2) AS avg_daily_yield,
                    COALESCE(ROUND(SUM(cms.last_daily_yield) FILTER (WHERE cms.last_daily_yield > 0), 1), 0) AS total_daily_milk,
                    COUNT(*) FILTER (WHERE cms.marked_for_exit = TRUE) AS marked_for_exit_count
                FROM cattle_master_state cms
                LEFT JOIN latest_snap ls ON ls.animal_uuid = cms.animal_uuid
                WHERE cms.herd_status = 'ACTIVE'
                GROUP BY 1
                ORDER BY head_count DESC, group_name ASC
            """)
            rows = [dict(r) for r in cur.fetchall()]
        return json.loads(json.dumps(rows, default=str))
    finally:
        conn.close()


def get_daily_tasks(days: int = 7, farm_id: str = "0320013") -> dict:
    conn = _get_conn(farm_id)
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT
                    a.farm_tag,
                    cms.current_group,
                    e.event_date::date AS visit_date,
                    COALESCE(e.payload->'fields'->>'סוג זימון', '') AS visit_type,
                    COALESCE(e.payload->'fields'->>'תאור סיבה', '') AS reason,
                    LEFT(COALESCE(e.payload->'fields'->>'תאריך האבחנה', ''), 10) AS diagnosis_date
                FROM events_ledger e
                JOIN animals a ON a.animal_uuid = e.animal_uuid
                LEFT JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
                WHERE e.event_category = 'VET_VISIT'
                ORDER BY e.event_date DESC, a.farm_tag ASC
            """)
            vet_visits = [dict(r) for r in cur.fetchall()]

            cur.execute("""
                SELECT MAX(event_date::date) AS max_dt
                FROM events_ledger
                WHERE event_category = 'DIAG_TREAT'
                  AND payload->>'event_type' = 'DIAG_TREAT'
            """)
            max_dt_row = cur.fetchone()
            as_of_date = max_dt_row["max_dt"] if max_dt_row and max_dt_row["max_dt"] else None

            recent_treatments = []
            if as_of_date is not None:
                cur.execute("""
                    SELECT
                        a.farm_tag,
                        COALESCE(cms.current_group, e.payload->'fields'->>'שם קבוצה', '') AS current_group,
                        e.event_date::date AS event_date,
                        COALESCE(NULLIF(e.payload->'fields'->>'אבחנה', ''), NULLIF(e.payload->'fields'->>'סיבת זימון', ''), '') AS diagnosis,
                        COALESCE(e.payload->'fields'->>'טיפול', '') AS treatment,
                        COALESCE(e.payload->'fields'->>'תרופה', '') AS medication,
                        COALESCE(e.payload->'fields'->>'רופא', '') AS vet_name
                    FROM events_ledger e
                    JOIN animals a ON a.animal_uuid = e.animal_uuid
                    LEFT JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
                    WHERE e.event_category = 'DIAG_TREAT'
                      AND e.payload->>'event_type' = 'DIAG_TREAT'
                      AND e.event_date::date >= (%s::date - (%s || ' days')::interval)::date
                    ORDER BY e.event_date DESC, a.farm_tag ASC
                """, (as_of_date, int(days)))
                recent_treatments = [dict(r) for r in cur.fetchall()]
        return json.loads(json.dumps({
            "as_of_date": as_of_date,
            "vet_visits": vet_visits,
            "recent_treatments": recent_treatments,
        }, default=str))
    finally:
        conn.close()


def search_animals(
    group: str | None = None,
    marked_for_exit: bool | None = None,
    milking_only: bool = False,
    recently_treated: bool = False,
    min_weekly_ecm: float | None = None,
    max_weekly_ecm: float | None = None,
    search: str | None = None,
    herd_status: str = "ACTIVE",
    limit: int = 30,
    farm_id: str = "0320013",
) -> dict:
    conn = _get_conn(farm_id)
    try:
        with conn.cursor() as cur:
            where = []
            params: list = []
            st = (herd_status or "ACTIVE").strip().upper()
            if st != "ALL":
                where.append("cms.herd_status = %s")
                params.append(st)
            if group:
                where.append("cms.current_group = %s")
                params.append(group.strip())
            if marked_for_exit is not None:
                where.append("cms.marked_for_exit = %s")
                params.append(marked_for_exit)
            if milking_only:
                where.append("(cms.last_daily_yield > 0 OR cms.weekly_ecm > 0 OR cms.current_group LIKE 'חולבות%%')")
            if min_weekly_ecm is not None:
                where.append("cms.weekly_ecm >= %s")
                params.append(min_weekly_ecm)
            if max_weekly_ecm is not None:
                where.append("cms.weekly_ecm <= %s")
                params.append(max_weekly_ecm)
            if recently_treated:
                where.append("""
                    EXISTS (
                        SELECT 1 FROM events_ledger dt
                        WHERE dt.animal_uuid = a.animal_uuid
                          AND dt.event_category = 'DIAG_TREAT'
                          AND dt.payload->>'event_type' = 'DIAG_TREAT'
                          AND dt.event_date::date >= (
                              SELECT COALESCE(MAX(event_date::date), CURRENT_DATE) - INTERVAL '7 days'
                              FROM events_ledger
                              WHERE event_category = 'DIAG_TREAT'
                                AND payload->>'event_type' = 'DIAG_TREAT'
                          )
                    )
                """)
            if search and search.strip():
                term = f"%{search.strip()}%"
                where.append("(a.farm_tag ILIKE %s OR COALESCE(a.gov_id, '') ILIKE %s)")
                params.extend([term, term])

            where_sql = ("WHERE " + " AND ".join(where)) if where else ""
            safe_limit = max(1, min(int(limit), 50))
            cur.execute(f"""
                WITH latest_snap AS (
                    SELECT DISTINCT ON (animal_uuid)
                        animal_uuid,
                        NULLIF(payload->>'lactation', '')::int AS lactation,
                        NULLIF(payload->>'days_in_milk', '')::int AS days_in_milk,
                        NULLIF(payload->>'days_pregnant', '')::int AS days_pregnant,
                        NULLIF(payload->>'last_scc', '')::numeric AS last_scc
                    FROM events_ledger
                    WHERE event_category = 'HERD_SNAPSHOT'
                    ORDER BY animal_uuid, event_date DESC
                )
                SELECT
                    a.farm_tag,
                    cms.herd_status,
                    cms.current_group,
                    ls.lactation,
                    ls.days_in_milk,
                    cms.weekly_ecm,
                    cms.last_daily_yield,
                    ls.days_pregnant,
                    ls.last_scc,
                    cms.marked_for_exit,
                    cms.needs_review
                FROM animals a
                JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
                LEFT JOIN latest_snap ls ON ls.animal_uuid = a.animal_uuid
                {where_sql}
                ORDER BY cms.weekly_ecm DESC NULLS LAST, a.farm_tag ASC
                LIMIT %s
            """, params + [safe_limit])
            rows = [dict(r) for r in cur.fetchall()]

            cur.execute(f"""
                SELECT COUNT(*) AS total
                FROM animals a
                JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
                {where_sql}
            """, params)
            total = cur.fetchone()["total"]
        return json.loads(json.dumps({"total_matching": total, "returned": len(rows), "animals": rows}, default=str))
    finally:
        conn.close()


def get_cow_details(farm_tag: str, farm_id: str = "0320013") -> dict:
    conn = _get_conn(farm_id)
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT a.animal_uuid::text AS animal_uuid, a.gov_id, a.farm_tag, a.birth_date, a.sex, a.breed,
                       cms.herd_status, cms.current_group, cms.last_milk_date,
                       cms.last_daily_yield, cms.weekly_ecm, cms.marked_for_exit,
                       cms.needs_review, cms.review_reason
                FROM animals a
                JOIN cattle_master_state cms ON a.animal_uuid = cms.animal_uuid
                WHERE a.farm_tag = %s
                ORDER BY (cms.herd_status = 'ACTIVE') DESC, a.updated_at DESC
                LIMIT 1
            """, (str(farm_tag).strip(),))
            cow = cur.fetchone()
            if not cow:
                return {"error": f"Cow tag {farm_tag} not found"}

            cow_dict = dict(cow)
            cur.execute("""
                SELECT payload
                FROM events_ledger
                WHERE animal_uuid = %s::uuid AND event_category = 'HERD_SNAPSHOT'
                ORDER BY event_date DESC
                LIMIT 1
            """, (cow_dict["animal_uuid"],))
            snap = cur.fetchone()
            cow_dict["snapshot"] = snap["payload"] if snap else {}

            cur.execute("""
                SELECT event_category, event_date::date AS date, source_system, numeric_value, payload
                FROM v_canonical_events
                WHERE animal_uuid = %s::uuid
                  AND event_category NOT IN ('HERD_SNAPSHOT', 'HERD_ALL_SNAPSHOT', 'MILKING')
                ORDER BY event_date DESC
                LIMIT 20
            """, (cow_dict["animal_uuid"],))
            clinical_events = [dict(r) for r in cur.fetchall()]

            cur.execute("""
                SELECT event_category, event_date::date AS date, source_system, payload
                FROM events_ledger
                WHERE animal_uuid = %s::uuid
                  AND event_category NOT IN ('HERD_SNAPSHOT', 'HERD_ALL_SNAPSHOT', 'MILKING')
                ORDER BY event_date ASC
                LIMIT 6
            """, (cow_dict["animal_uuid"],))
            earliest_events = [dict(r) for r in cur.fetchall()]

            cur.execute("""
                SELECT e.event_category, e.event_date::date AS date, e.source_system, e.payload
                FROM events_ledger e
                JOIN animals a ON a.animal_uuid = e.animal_uuid
                WHERE a.farm_tag = %s
                  AND (
                    e.event_category = 'ENTRY'
                    OR e.payload::text ILIKE '%%כניסות%%'
                    OR e.payload::text ILIKE '%%רכיש%%'
                    OR e.payload::text ILIKE '%%יבנה%%'
                  )
                ORDER BY e.event_date ASC
                LIMIT 10
            """, (str(cow_dict["farm_tag"]),))
            entry_purchase_events = [dict(r) for r in cur.fetchall()]

            cur.execute("""
                SELECT report_at, daily_yield, ecm_today, daily_fat, daily_protein,
                       peak_milk_yield, persistency_pct, rumination_minutes, eating_minutes,
                       iof_21_49, iof_21_70, dry_quarter
                FROM afimilk_daily_metrics
                WHERE animal_uuid = %s::uuid
                ORDER BY report_at DESC
                LIMIT 5
            """, (cow_dict["animal_uuid"],))
            afimilk = [dict(r) for r in cur.fetchall()]

            milk_reviews: list[dict] = []
            try:
                cur.execute("""
                    SELECT review_date, lactation, days_in_milk, group_name,
                           milk_kg, fat_pct, protein_pct, lactose_pct, scc,
                           ecm_kg, ecm_change_pct, gyn_status
                    FROM noa_milk_reviews
                    WHERE animal_uuid = %s::uuid
                    ORDER BY review_date DESC
                    LIMIT 6
                """, (cow_dict["animal_uuid"],))
                milk_reviews = [dict(r) for r in cur.fetchall()]
            except Exception:
                conn.rollback()

            afimilk_lactation_recent: list[dict] = []
            try:
                cur.execute("""
                    SELECT report_date, days_in_milk, milk_kg, ecm_kg, scm_kg,
                           fat_pct, protein_pct, lactose_pct, fpr, conductivity,
                           activity_index, blood_pct, milking_duration_min,
                           rumination_minutes, eating_minutes
                    FROM afimilk_lactation_daily
                    WHERE animal_uuid = %s::uuid
                    ORDER BY report_date DESC
                    LIMIT 14
                """, (cow_dict["animal_uuid"],))
                afimilk_lactation_recent = [dict(r) for r in cur.fetchall()]
            except Exception:
                conn.rollback()

            cattleeye_recent: list[dict] = []
            try:
                cur.execute("""
                    SELECT observed_date_il, ROUND(mobility_score, 1) AS mobility_score, ROUND(bcs, 2) AS bcs
                    FROM cattleeye_observations
                    WHERE animal_uuid = %s::uuid OR farm_tag = %s
                    ORDER BY observed_date_il DESC, observed_at_utc DESC
                    LIMIT 6
                """, (cow_dict["animal_uuid"], str(cow_dict["farm_tag"])))
                cattleeye_recent = [dict(r) for r in cur.fetchall()]
            except Exception:
                conn.rollback()

            live_repro: list[dict] = []
            vet_open: list[dict] = []
            try:
                cur.execute("""
                    SELECT report_date, gynecological_status, insem_window, conception_chance,
                           activity_dev_1, activity_dev_2, last_seen_at
                    FROM afimilk_ready_for_insem
                    WHERE farm_tag = %s
                    ORDER BY report_date DESC
                    LIMIT 3
                """, (str(cow_dict["farm_tag"]),))
                live_repro = [dict(r) for r in cur.fetchall()]
                cur.execute("""
                    SELECT v.visit_date, c.reason, c.treated, c.diagnosis, c.treatment,
                           c.medication, c.notes, c.follow_up_required, c.is_distressed
                    FROM vet_visit_cows c
                    JOIN vet_visits v ON v.visit_id = c.visit_id
                    WHERE c.farm_tag = %s
                    ORDER BY v.visit_date DESC, c.updated_at DESC
                    LIMIT 5
                """, (str(cow_dict["farm_tag"]),))
                vet_open = [dict(r) for r in cur.fetchall()]
            except Exception:
                conn.rollback()

        return json.loads(json.dumps({
            "cow": cow_dict,
            "entry_purchase_events": entry_purchase_events,
            "entry_purchase_note": (
                None if entry_purchase_events
                else "אין אירוע כניסה/רכישה מתועד במסד בקאי-2 לפרה זו (הרישום במערכת מתחיל מהאירוע המוקדם ביותר שסונכרן מנעה)."
            ),
            "earliest_recorded_events": earliest_events,
            "clinical_and_gynecological_events": clinical_events,
            "milk_reviews": milk_reviews,
            "afimilk_lactation_recent": afimilk_lactation_recent,
            "afimilk_metrics": afimilk,
            "cattleeye_recent": cattleeye_recent,
            "live_repro_ready_for_insem": live_repro,
            "recent_vet_visit_records": vet_open,
        }, default=str))
    finally:
        conn.close()


def get_farm_database_overview(farm_id: str = "0320013") -> dict:
    """Return exact live coverage of every BakAI-II farm database table, counts, and date windows."""
    conn = _get_conn(farm_id)
    try:
        tables_cov: dict[str, dict] = {}
        queries = [
            ("animals_herd", "SELECT COUNT(*) AS rows, COUNT(*) FILTER (WHERE herd_status='ACTIVE') AS active_cows, COUNT(*) FILTER (WHERE herd_status='EXITED') AS exited_cows FROM cattle_master_state"),
            ("noa_daily_milk", "SELECT COUNT(*) AS rows, COUNT(DISTINCT animal_uuid) AS cows, MIN(milk_date) AS min_date, MAX(milk_date) AS max_date FROM noa_daily_milk"),
            ("noa_milk_reviews", "SELECT COUNT(*) AS rows, COUNT(DISTINCT animal_uuid) AS cows, MIN(review_date) AS min_date, MAX(review_date) AS max_date FROM noa_milk_reviews"),
            ("afimilk_lactation_daily", "SELECT COUNT(*) AS rows, COUNT(DISTINCT farm_tag) AS cows, MIN(report_date) AS min_date, MAX(report_date) AS max_date FROM afimilk_lactation_daily"),
            ("afimilk_rumination_history", "SELECT COUNT(*) AS rows, COUNT(DISTINCT farm_tag) AS cows, MIN(report_date) AS min_date, MAX(report_date) AS max_date FROM afimilk_rumination_history"),
            ("afimilk_daily_metrics", "SELECT COUNT(*) AS rows, COUNT(DISTINCT animal_uuid) AS cows, MIN(report_date) AS min_date, MAX(report_date) AS max_date FROM afimilk_daily_metrics"),
            ("cattleeye_observations", "SELECT COUNT(*) AS rows, COUNT(DISTINCT COALESCE(animal_uuid::text, raw_cow_id)) AS cows, MIN(observed_date_il) AS min_date, MAX(observed_date_il) AS max_date FROM cattleeye_observations"),
            ("vet_visits", "SELECT COUNT(*) AS visits, MIN(visit_date) AS min_date, MAX(visit_date) AS max_date FROM vet_visits"),
            ("insem_visits", "SELECT COUNT(*) AS visits, MIN(visit_date) AS min_date, MAX(visit_date) AS max_date FROM insem_visits"),
        ]
        ev_cats: list[dict] = []
        ref_keys: list[dict] = []
        with conn.cursor() as cur:
            for name, sql in queries:
                try:
                    cur.execute(sql)
                    tables_cov[name] = dict(cur.fetchone() or {})
                except Exception:
                    conn.rollback()
                    tables_cov[name] = {"rows": 0}
            try:
                cur.execute("""
                    SELECT event_category, COUNT(*) AS rows,
                           MIN((event_date AT TIME ZONE 'Asia/Jerusalem')::date) AS min_date,
                           MAX((event_date AT TIME ZONE 'Asia/Jerusalem')::date) AS max_date
                    FROM events_ledger
                    GROUP BY 1 ORDER BY 2 DESC
                """)
                ev_cats = [dict(r) for r in cur.fetchall()]
            except Exception:
                conn.rollback()
            try:
                cur.execute("SELECT table_key, COUNT(*) AS items FROM farm_reference_rows GROUP BY 1 ORDER BY 2 DESC")
                ref_keys = [dict(r) for r in cur.fetchall()]
            except Exception:
                conn.rollback()
        return json.loads(json.dumps({
            "farm_id": farm_id,
            "tables": tables_cov,
            "events_ledger_categories": ev_cats,
            "reference_tables": ref_keys,
        }, default=str))
    finally:
        conn.close()


def get_milk_drop_alerts(drop_percent: float = 20.0, farm_id: str = "0320013") -> list:
    conn = _get_conn(farm_id)
    try:
        with conn.cursor() as cur:
            cur.execute("""
                WITH ranked_milk AS (
                    SELECT a.farm_tag, cms.current_group, cms.weekly_ecm,
                           e.event_date::date AS dt, e.numeric_value AS yield,
                           ROW_NUMBER() OVER (PARTITION BY a.animal_uuid ORDER BY e.event_date DESC) AS rn
                    FROM events_ledger e
                    JOIN animals a ON e.animal_uuid = a.animal_uuid
                    JOIN cattle_master_state cms ON a.animal_uuid = cms.animal_uuid
                    WHERE e.event_category = 'MILKING'
                      AND cms.herd_status = 'ACTIVE'
                      AND cms.current_group LIKE 'חולבות%%'
                )
                SELECT m1.farm_tag, m1.current_group, m1.weekly_ecm, m1.dt AS latest_date,
                       m2.yield AS prev_yield, m1.yield AS latest_yield,
                       ROUND(((m2.yield - m1.yield) / NULLIF(m2.yield, 0)) * 100, 1) AS drop_pct
                FROM ranked_milk m1
                JOIN ranked_milk m2 ON m1.farm_tag = m2.farm_tag AND m1.rn = 1 AND m2.rn = 2
                WHERE m2.yield > 10 AND ((m2.yield - m1.yield) / m2.yield) * 100 >= %s
                ORDER BY drop_pct DESC
                LIMIT 15
            """, (drop_percent,))
            rows = [dict(r) for r in cur.fetchall()]
        return json.loads(json.dumps(rows, default=str))
    finally:
        conn.close()


def get_reproduction_events(
    event_category: str | None = None,
    days: int = 30,
    farm_tag: str | None = None,
    farm_id: str = "0320013",
) -> list:
    """Fetch recent calving, insemination, abortion, dry-off, or exit events from events_ledger."""
    conn = _get_conn(farm_id)
    try:
        with conn.cursor() as cur:
            allowed = ("INSEM", "INSEMINATION", "CALVING", "ABORTION", "DRY_OFF", "ENTRY", "EXIT", "VET_VISIT_DETAIL")
            cats = [event_category.upper()] if (event_category and event_category.upper() in allowed) else list(allowed)
            where = ["e.event_category = ANY(%s)", "e.event_date::date >= (CURRENT_DATE - (%s || ' days')::interval)::date"]
            params: list = [cats, int(days)]
            if farm_tag and farm_tag.strip():
                where.append("a.farm_tag = %s")
                params.append(farm_tag.strip())
            cur.execute(f"""
                SELECT a.farm_tag, cms.current_group, e.event_category, e.event_date::date AS date, e.payload
                FROM v_canonical_events e
                JOIN animals a ON a.animal_uuid = e.animal_uuid
                LEFT JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
                WHERE {" AND ".join(where)}
                ORDER BY e.event_date DESC, a.farm_tag ASC
                LIMIT 40
            """, params)
            rows = [dict(r) for r in cur.fetchall()]
        return json.loads(json.dumps(rows, default=str))
    finally:
        conn.close()


def get_afimilk_metrics(
    farm_tag: str | None = None,
    low_rumination_below: int | None = None,
    limit: int = 20,
    farm_id: str = "0320013",
) -> list:
    """Query latest AfiFarm efficiency, rumination, eating time, components, and IOF telemetry."""
    conn = _get_conn(farm_id)
    try:
        with conn.cursor() as cur:
            if farm_tag and str(farm_tag).strip():
                cur.execute("""
                    SELECT m.farm_tag, m.report_at, COALESCE(cms.current_group, m.group_no::text) AS group_name,
                           m.lactation, m.days_in_milk,
                           m.daily_yield, m.ecm_today, m.daily_fat, m.daily_protein,
                           m.peak_milk_yield, m.persistency_pct, m.rumination_minutes, m.eating_minutes,
                           m.iof_21_49, m.iof_21_70, m.dry_quarter
                    FROM afimilk_daily_metrics m
                    LEFT JOIN cattle_master_state cms ON cms.animal_uuid = m.animal_uuid
                    WHERE m.farm_tag = %s
                    ORDER BY m.report_at DESC
                    LIMIT %s
                """, (str(farm_tag).strip(), min(max(int(limit), 1), 60)))
                daily_rows = [dict(r) for r in cur.fetchall()]
                cur.execute("""
                    SELECT report_date, daily_rumination_min, daily_eating_min,
                           rumin_deviation_pct, eating_deviation_pct
                    FROM afimilk_rumination_history
                    WHERE farm_tag = %s
                    ORDER BY report_date DESC
                    LIMIT 30
                """, (str(farm_tag).strip(),))
                hist_rows = [dict(r) for r in cur.fetchall()]
                return json.loads(json.dumps({"feed_efficiency": daily_rows, "rumination_history_30d": hist_rows}, default=str))
            else:
                where = ["1=1"]
                params: list = []
                if low_rumination_below is not None:
                    where.append("m.rumination_minutes IS NOT NULL AND m.rumination_minutes <= %s")
                    params.append(int(low_rumination_below))
                params.append(min(max(int(limit), 1), 60))
                cur.execute(f"""
                    WITH latest_dt AS (SELECT MAX(report_at) AS max_at FROM afimilk_daily_metrics)
                    SELECT m.farm_tag, m.report_at, COALESCE(cms.current_group, m.group_no::text) AS group_name,
                           m.lactation, m.days_in_milk,
                           m.daily_yield, m.ecm_today, m.daily_fat, m.daily_protein,
                           m.peak_milk_yield, m.persistency_pct, m.rumination_minutes, m.eating_minutes,
                           m.iof_21_49, m.dry_quarter
                    FROM afimilk_daily_metrics m
                    JOIN latest_dt l ON m.report_at = l.max_at
                    LEFT JOIN cattle_master_state cms ON cms.animal_uuid = m.animal_uuid
                    WHERE {" AND ".join(where)}
                    ORDER BY m.rumination_minutes ASC NULLS LAST, m.ecm_today DESC NULLS LAST
                    LIMIT %s
                """, params)
            rows = [dict(r) for r in cur.fetchall()]
        return json.loads(json.dumps(rows, default=str))
    finally:
        conn.close()


def list_reference_tables(farm_id: str = "0320013") -> list:
    """List loaded NOA system/reference tables (groups, medicines, vets, diagnoses, etc.)."""
    conn = _get_conn(farm_id)
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT table_key, hebrew_name, row_count, report_date, headers
                FROM farm_reference_tables
                ORDER BY table_key ASC
            """)
            rows = [dict(r) for r in cur.fetchall()]
        return json.loads(json.dumps(rows, default=str))
    finally:
        conn.close()


def lookup_reference_table(
    table_key: str,
    search: str | None = None,
    only_active: bool = False,
    limit: int = 30,
    farm_id: str = "0320013",
) -> dict:
    """Search rows in a loaded NOA system/reference table (e.g., medicines, groups, diagnoses, vets)."""
    conn = _get_conn(farm_id)
    try:
        with conn.cursor() as cur:
            key = table_key.strip().lower()
            cur.execute(
                "SELECT table_key, hebrew_name, row_count, report_date FROM farm_reference_tables WHERE table_key = %s",
                (key,),
            )
            meta = cur.fetchone()
            if not meta:
                return {"error": f"Reference table '{key}' is not loaded"}

            where = ["table_key = %s"]
            params: list = [key]
            if only_active:
                where.append("is_active = TRUE")
            if search and search.strip():
                term = f"%{search.strip()}%"
                where.append("(COALESCE(item_code, '') ILIKE %s OR COALESCE(item_name, '') ILIKE %s OR row_data::text ILIKE %s)")
                params.extend([term, term, term])

            safe_limit = max(1, min(int(limit), 50))
            cur.execute(f"""
                SELECT item_code, item_name, is_active, row_data
                FROM farm_reference_rows
                WHERE {" AND ".join(where)}
                ORDER BY row_index ASC
                LIMIT %s
            """, params + [safe_limit])
            rows = [dict(r) for r in cur.fetchall()]
        return json.loads(json.dumps({"table": dict(meta), "returned": len(rows), "rows": rows}, default=str))
    finally:
        conn.close()


def get_noa_milk_history(
    farm_tag: str | None = None,
    days: int = 30,
    min_date: str | None = None,
    max_date: str | None = None,
    limit: int = 40,
    farm_id: str = "0320013",
) -> dict:
    """Query daily individual cow milk yields from NOA W257 (noa_daily_milk)."""
    conn = _get_conn(farm_id)
    try:
        with conn.cursor() as cur:
            where = ["1=1"]
            params: list = []
            if farm_tag and str(farm_tag).strip():
                where.append("farm_tag = %s")
                params.append(str(farm_tag).strip())
            if min_date:
                where.append("milk_date >= %s::date")
                params.append(min_date)
            if max_date:
                where.append("milk_date <= %s::date")
                params.append(max_date)
            if not min_date and not max_date and days:
                if farm_tag and str(farm_tag).strip():
                    where.append("milk_date >= (SELECT COALESCE(MAX(milk_date), CURRENT_DATE) - (%s || ' days')::interval FROM noa_daily_milk WHERE farm_tag = %s)::date")
                    params.extend([int(days), str(farm_tag).strip()])
                else:
                    where.append("milk_date >= (SELECT COALESCE(MAX(milk_date), CURRENT_DATE) - (%s || ' days')::interval FROM noa_daily_milk)::date")
                    params.append(int(days))

            safe_limit = max(1, min(int(limit), 120))
            cur.execute(f"""
                SELECT farm_tag, milk_date, lactation, days_in_milk, group_name, milk_kg, milkings_count
                FROM noa_daily_milk
                WHERE {" AND ".join(where)}
                ORDER BY milk_date DESC, farm_tag ASC
                LIMIT %s
            """, params + [safe_limit])
            rows = [dict(r) for r in cur.fetchall()]

            cur.execute(f"""
                SELECT COUNT(*) AS row_count,
                       ROUND(AVG(milk_kg) FILTER (WHERE milk_kg > 0), 2) AS avg_milk_kg,
                       ROUND(MAX(milk_kg), 2) AS max_milk_kg,
                       MIN(milk_date) AS from_date,
                       MAX(milk_date) AS to_date
                FROM noa_daily_milk
                WHERE {" AND ".join(where)}
            """, params)
            summary = dict(cur.fetchone())
        return json.loads(json.dumps({"summary": summary, "rows": rows}, default=str))
    finally:
        conn.close()


def get_annual_herd_statistics(
    from_year: int = 2021,
    to_year: int | None = None,
    farm_id: str = "0320013",
) -> dict:
    """Return deduplicated annual herd dynamics: start/end cow counts, calvings, exits by sex/age/method, and mortalities."""
    min_yr = max(2015, int(from_year or 2021))
    max_yr = int(to_year) if to_year else date.today().year
    conn = _get_conn(farm_id)
    try:
        with conn.cursor() as cur:
            # 1. Deduplicated authoritative calvings from noa_calvings
            cur.execute("""
                WITH dedup AS (
                    SELECT DISTINCT ON (animal_uuid, event_date::date)
                        animal_uuid, event_date::date AS dt
                    FROM events_ledger
                    WHERE event_category = 'CALVING'
                      AND payload->>'event_type' = 'CALVING'
                      AND EXTRACT(YEAR FROM event_date)::int BETWEEN %s AND %s
                    ORDER BY animal_uuid, event_date::date
                )
                SELECT EXTRACT(YEAR FROM dt)::int AS yr, COUNT(*) AS cnt
                FROM dedup
                GROUP BY 1
            """, (min_yr, max_yr))
            calvings_by_year = {r["yr"]: int(r["cnt"]) for r in cur.fetchall()}

            # 2. Deduplicated authoritative exits from noa_exits
            cur.execute("""
                WITH dedup AS (
                    SELECT DISTINCT ON (e.animal_uuid, e.event_date::date)
                        e.animal_uuid,
                        e.event_date::date AS exit_dt,
                        e.payload->'fields'->>'מין' AS sex,
                        e.payload->'fields'->>'אופן יציאה' AS method,
                        COALESCE(
                            NULLIF(e.payload->'fields'->>'גיל יציאה בימים', '')::int,
                            (e.event_date::date - a.birth_date)
                        ) AS age_days,
                        COALESCE(NULLIF(e.payload->'fields'->>'תח', '')::int, 0) AS lac
                    FROM events_ledger e
                    JOIN animals a ON a.animal_uuid = e.animal_uuid
                    WHERE e.event_category = 'EXIT'
                      AND e.payload->>'event_type' = 'EXIT'
                      AND EXTRACT(YEAR FROM e.event_date)::int BETWEEN %s AND %s
                    ORDER BY e.animal_uuid, e.event_date::date, (e.payload->'fields'->>'#') DESC
                )
                SELECT EXTRACT(YEAR FROM exit_dt)::int AS yr, sex, method, age_days, lac
                FROM dedup
            """, (min_yr, max_yr))
            exit_rows = cur.fetchall()

            # 3. Reconstruct start-of-year and end-of-year cow headcounts (females with calving/lactation >= 1)
            cur.execute("""
                WITH calvs AS (
                    SELECT e.animal_uuid,
                           MIN(e.event_date::date) AS first_rec_calv,
                           (ARRAY_AGG((e.payload->'fields'->>'מס המל.')::int ORDER BY e.event_date::date))[1] AS first_rec_num
                    FROM events_ledger e
                    JOIN animals a ON a.animal_uuid = e.animal_uuid
                    WHERE e.event_category = 'CALVING'
                      AND e.payload->>'event_type' = 'CALVING'
                      AND (a.birth_date IS NULL OR e.event_date::date >= a.birth_date + 500)
                    GROUP BY 1
                ),
                milks AS (
                    SELECT m.animal_uuid,
                           MAX(m.milk_date) AS max_milk,
                           (ARRAY_AGG(m.lactation ORDER BY m.milk_date))[1] AS min_lac,
                           (ARRAY_AGG(m.milk_date - COALESCE(m.days_in_milk, 0) ORDER BY m.milk_date))[1] AS est_calv
                    FROM noa_daily_milk m
                    JOIN animals a ON a.animal_uuid = m.animal_uuid
                    WHERE a.birth_date IS NULL OR m.milk_date >= a.birth_date + 500
                    GROUP BY 1
                ),
                exits AS (
                    SELECT DISTINCT ON (e.animal_uuid)
                        e.animal_uuid,
                        e.event_date::date AS exit_dt,
                        COALESCE(NULLIF(e.payload->'fields'->>'תח', '')::int, 0) AS exit_lac,
                        NULLIF(e.payload->'fields'->>'גיל יציאה בימים', '')::int AS exit_age
                    FROM events_ledger e
                    WHERE e.event_category = 'EXIT'
                      AND e.payload->>'event_type' = 'EXIT'
                      AND e.payload->'fields'->>'מין' = 'נ'
                      AND e.payload->'fields'->>'אופן יציאה' != 'לפנסיון'
                    ORDER BY e.animal_uuid, e.event_date::date DESC
                ),
                aborts AS (
                    SELECT e.animal_uuid, MIN(e.event_date::date) AS first_ab
                    FROM events_ledger e
                    JOIN animals a ON a.animal_uuid = e.animal_uuid
                    WHERE e.event_category = 'ABORTION'
                      AND e.payload->'fields'->>'נפתחה תחלובה' = 'כן'
                      AND (a.birth_date IS NULL OR e.event_date::date >= a.birth_date + 500)
                    GROUP BY 1
                )
                SELECT a.birth_date, s.herd_status,
                       c.first_rec_calv, c.first_rec_num,
                       mk.max_milk, mk.min_lac, mk.est_calv,
                       ex.exit_dt, ex.exit_lac, ex.exit_age,
                       ab.first_ab
                FROM animals a
                JOIN cattle_master_state s ON s.animal_uuid = a.animal_uuid
                LEFT JOIN calvs c ON c.animal_uuid = a.animal_uuid
                LEFT JOIN milks mk ON mk.animal_uuid = a.animal_uuid
                LEFT JOIN exits ex ON ex.animal_uuid = a.animal_uuid
                LEFT JOIN aborts ab ON ab.animal_uuid = a.animal_uuid
            """)
            cow_intervals: list[tuple[date, date | None, str]] = []
            for r in cur.fetchall():
                bdate = r["birth_date"]
                hstatus = r["herd_status"]
                fc = r["first_rec_calv"]
                fc_num = r["first_rec_num"]
                max_m = r["max_milk"]
                min_lac = r["min_lac"]
                est_c = r["est_calv"]
                ex_dt = r["exit_dt"]
                ex_lac = r["exit_lac"] or 0
                ex_age = r["exit_age"]
                ab_dt = r["first_ab"]

                is_cow_ex = ex_lac >= 1 and (ex_age is None or ex_age >= 550)
                if not (fc or est_c or ab_dt or is_cow_ex):
                    continue

                if fc is not None:
                    became_cow = fc if (fc_num or 1) == 1 else (fc - timedelta(days=390 * (fc_num - 1)))
                elif ab_dt is not None:
                    became_cow = ab_dt
                elif est_c is not None:
                    became_cow = est_c if (min_lac or 1) == 1 else (est_c - timedelta(days=390 * ((min_lac or 1) - 1)))
                else:
                    if ex_lac >= 2:
                        became_cow = ex_dt - timedelta(days=390 * ex_lac)
                    elif bdate:
                        became_cow = bdate + timedelta(days=730)
                    elif ex_age:
                        became_cow = ex_dt - timedelta(days=ex_age) + timedelta(days=730)
                    else:
                        became_cow = date(2020, 1, 1)

                if ab_dt is not None and ab_dt < became_cow:
                    became_cow = ab_dt

                if hstatus == "ACTIVE":
                    end_dt = None
                elif ex_dt is not None:
                    end_dt = ex_dt
                elif max_m is not None:
                    end_dt = max_m
                else:
                    end_dt = None

                cow_intervals.append((became_cow, end_dt, hstatus))

        today = date.today()
        years_out = []
        for yr in range(min_yr, max_yr + 1):
            yr_ex = [x for x in exit_rows if x["yr"] == yr]
            cows_ex = [x for x in yr_ex if x["sex"] == "נ" and x["lac"] >= 1 and (x["age_days"] is None or x["age_days"] >= 550)]
            cows_death = sum(1 for x in cows_ex if x["method"] == "מוות")
            cows_slaughter = sum(1 for x in cows_ex if x["method"] == "שחיטה")

            heif_all = [x for x in yr_ex if x["sex"] == "נ" and not (x["lac"] >= 1 and (x["age_days"] is None or x["age_days"] >= 550))]
            heif_sold = sum(1 for x in heif_all if x["method"] == "מכירה למשק")
            heif_slaughter = sum(1 for x in heif_all if x["method"] == "שחיטה")
            heif_pension = sum(1 for x in heif_all if x["method"] == "לפנסיון")
            heif_death = sum(1 for x in heif_all if x["method"] == "מוות")

            males_all = [x for x in yr_ex if x["sex"] == "ז"]
            males_sold = sum(1 for x in males_all if x["method"] in ("מכירה למשק", "שחיטה"))
            males_death = sum(1 for x in males_all if x["method"] == "מוות")

            d0 = date(yr, 1, 1)
            d1 = date(yr, 12, 31) if yr < today.year else today
            start_cows = sum(1 for bc, ed, _ in cow_intervals if bc <= d0 and (ed is None or ed > d0))
            if yr == today.year:
                end_cows = sum(1 for _, _, hs in cow_intervals if hs == "ACTIVE")
            else:
                end_cows = sum(1 for bc, ed, _ in cow_intervals if bc <= d1 and (ed is None or ed > d1))

            years_out.append({
                "year": yr,
                "start_cows": start_cows,
                "calvings": calvings_by_year.get(yr, 0),
                "end_cows": end_cows,
                "cows_exited_total": len(cows_ex),
                "cows_slaughtered": cows_slaughter,
                "cow_deaths": cows_death,
                "heifers_and_female_calves_permanent_exits": heif_sold + heif_slaughter + heif_death,
                "heifers_and_female_calves_sold": heif_sold,
                "heifers_slaughtered": heif_slaughter,
                "heifers_to_pension": heif_pension,
                "male_calves_sold": males_sold,
                "suckler_deaths_total": heif_death + males_death,
                "suckler_deaths_male": males_death,
                "suckler_deaths_female": heif_death,
                "total_exits": len(yr_ex),
            })

        return {
            "farm_id": farm_id,
            "from_year": min_yr,
            "to_year": max_yr,
            "notes": [
                "Exits and calvings are deduplicated per animal and date from authoritative NOA reports.",
                "Heifers sent to pension (לפנסיון) are separated from permanent exits because many return to calve.",
                "In 2021, NOA exit tracking begins on 2021-11-02 so start_cows is a documented lower bound.",
            ],
            "years": years_out,
        }
    finally:
        conn.close()


def get_cattleeye_lameness_and_bcs(
    farm_tag: str | None = None,
    farm_id: str = "0320013",
) -> dict:
    """Query CattleEye mobility (lameness) and BCS data with NOA 10-day trim exclusion."""
    conn = _get_conn(farm_id)
    try:
        cur = conn.cursor()
        if farm_tag and farm_tag.strip():
            tag = farm_tag.strip().lstrip("#")
            cur.execute("""
                SELECT observed_date_il, ROUND(mobility_score, 1) AS mobility_score,
                       ROUND(bcs, 2) AS bcs
                FROM cattleeye_observations
                WHERE farm_tag = %s OR raw_cow_id = %s
                ORDER BY observed_date_il DESC, observed_at_utc DESC
                LIMIT 60
            """, (tag, tag))
            obs = [dict(r) for r in cur.fetchall()]
            return {
                "farm_id": farm_id,
                "farm_tag": tag,
                "source": "CattleEye (0-100 Mobility, higher=worse; BCS)",
                "observations_count": len(obs),
                "observations": obs[:30],
            }

        cur.execute("""
            SELECT MAX(observed_date_il) AS as_of,
                   COUNT(*) AS total_rows,
                   COUNT(DISTINCT COALESCE(animal_uuid::text, raw_cow_id)) AS cows
            FROM cattleeye_observations
        """)
        meta = dict(cur.fetchone())
        as_of = meta["as_of"]
        if not as_of:
            return {"farm_id": farm_id, "as_of_date": None, "total_rows": 0}

        cur.execute("""
            WITH latest AS (
                SELECT DISTINCT ON (COALESCE(c.animal_uuid::text, c.raw_cow_id))
                    COALESCE(a.farm_tag, c.farm_tag, c.raw_cow_id) AS farm_tag,
                    c.animal_uuid,
                    cms.current_group,
                    c.observed_date_il,
                    ROUND(c.mobility_score, 1) AS mobility_score,
                    ROUND(c.bcs, 2) AS bcs
                FROM cattleeye_observations c
                LEFT JOIN animals a ON a.animal_uuid = c.animal_uuid
                LEFT JOIN cattle_master_state cms ON cms.animal_uuid = c.animal_uuid
                WHERE c.mobility_score IS NOT NULL
                  AND (cms.herd_status IS NULL OR cms.herd_status = 'ACTIVE')
                ORDER BY COALESCE(c.animal_uuid::text, c.raw_cow_id), c.observed_date_il DESC, c.observed_at_utc DESC
            ),
            trims AS (
                SELECT DISTINCT ON (animal_uuid)
                    animal_uuid, event_date::date AS trim_date
                FROM v_canonical_events
                WHERE event_category IN ('DIAG_TREAT', 'VET_VISIT_DETAIL', 'NOA_EVENT')
                  AND payload::text ~ '(טילוף|טלוף|טלף|צליעה)'
                  AND event_date::date >= (%s::date - INTERVAL '14 days')
                ORDER BY animal_uuid, event_date DESC
            )
            SELECT l.farm_tag, l.current_group, l.observed_date_il, l.mobility_score, l.bcs,
                   t.trim_date
            FROM latest l
            LEFT JOIN trims t ON t.animal_uuid = l.animal_uuid
            ORDER BY l.mobility_score DESC NULLS LAST
            LIMIT 25
        """, (as_of,))
        top_rows = [dict(r) for r in cur.fetchall()]
        return {
            "farm_id": farm_id,
            "as_of_date": str(as_of),
            "total_observations": meta["total_rows"],
            "distinct_cows": meta["cows"],
            "note": "Scores: Mobility 0-100 (higher=worse; >=70 urgent, >=60 watch; exclude trims within 10d of NOA event). Missing BCS is null, never 0.",
            "top_lameness_cows": top_rows,
        }
    finally:
        conn.close()


def get_afimilk_live_alerts(farm_tag: str | None = None, farm_id: str = "0320013") -> dict:
    """Query live & recent AfiFarm Ready-for-Insem (דורשות), Health Anomalies (שתי חריגות), and Distress (במצוקה)."""
    conn = _get_conn(farm_id)
    try:
        cur = conn.cursor()
        if farm_tag and farm_tag.strip():
            tag = farm_tag.strip().lstrip("#")
            cur.execute("""
                SELECT report_date, gynecological_status, insem_window, conception_chance, activity_dev_1, activity_dev_2, last_seen_at
                FROM afimilk_ready_for_insem WHERE farm_tag = %s ORDER BY report_date DESC LIMIT 10
            """, (tag,))
            r_hist = [dict(r) for r in cur.fetchall()]
            cur.execute("""
                SELECT report_date, avg_daily_milk, daily_yield, daily_yield_dev_pct, yield_rate_dev_1, cond_dev_1, cond_dev_2
                FROM afimilk_health_anomalies WHERE farm_tag = %s ORDER BY report_date DESC LIMIT 10
            """, (tag,))
            a_hist = [dict(r) for r in cur.fetchall()]
            return {"farm_id": farm_id, "farm_tag": tag, "ready_insem_history": r_hist, "health_anomalies_history": a_hist}

        cur.execute("SELECT feed_key, last_report_at, last_file_name, active_count, active_cows FROM afimilk_live_feed_status")
        feeds = {r["feed_key"]: dict(r) for r in cur.fetchall()}
        return {"farm_id": farm_id, "feeds": feeds}
    finally:
        conn.close()


def _build_report_urls(farm_id: str, rid: str, share_token: str | None = None) -> dict[str, str]:
    base = f"{PUBLIC_BASE_URL}/api/farms/{farm_id}/reports/{rid}"
    sq = f"share={quote(str(share_token), safe='')}" if share_token else ""
    return {
        "view_url": f"{base}/view" + (f"?{sq}" if sq else ""),
        "docx_url": f"{base}/download?format=docx" + (f"&{sq}" if sq else ""),
        "html_url": f"{base}/download?format=html" + (f"&{sq}" if sq else ""),
        "csv_url": f"{base}/download?format=csv" + (f"&{sq}" if sq else ""),
    }


def _verify_url_live(url: str) -> tuple[bool, str]:
    """Perform an actual live HTTP GET check on an external URL before handing it to the user."""
    try:
        r = httpx.get(url, timeout=8, follow_redirects=True)
        if r.status_code == 200 and '"detail"' not in (r.text[:200] or ""):
            return True, "HTTP 200 OK"
        snippet = (r.text or "").strip()[:140]
        return False, f"HTTP {r.status_code}: {snippet}"
    except Exception as exc:
        return False, f"Network/HTTP error: {exc}"


def _verify_bakai_url_and_code(url_or_path: str) -> tuple[bool, str]:
    """Verify ANY BakAI internal/public URL against live FastAPI routes, ?code= auth, and live HTTP when needed."""
    import sys
    from urllib.parse import parse_qs, urlparse
    from starlette.routing import Match
    from backend.auth import verify_plain_code

    raw = str(url_or_path or "").strip()
    if not raw:
        return False, "קישור ריק"
    parsed = urlparse(raw)
    if parsed.scheme and parsed.netloc and "bakai-ii-cloud.onrender.com" not in parsed.netloc.lower():
        return True, "external"

    path = parsed.path or "/"
    if path.startswith("/api/farms/") and "/reports/" in path:
        full_u = raw if parsed.scheme else f"{PUBLIC_BASE_URL}{raw}"
        return _verify_url_live(full_u)

    main_mod = sys.modules.get("backend.main")
    if main_mod is None:
        try:
            import backend.main as main_mod  # lazy import avoids circular startup import
        except Exception:
            main_mod = None

    if main_mod is not None and getattr(main_mod, "app", None) is not None:
        scope = {"type": "http", "method": "GET", "path": path, "headers": []}
        matched = False
        for route in getattr(main_mod.app, "routes", []):
            try:
                m, _ = route.matches(scope)
                if m == Match.FULL:
                    matched = True
                    break
            except Exception:
                continue
        if not matched:
            return False, f"הנתיב {path} אינו קיים במערכת (404)"

    qs = parse_qs(parsed.query or "")
    codes = qs.get("code") or []
    if codes:
        cval = str(codes[0] or "").strip()
        info = verify_plain_code(cval) if cval else None
        if not info:
            return False, "קוד הגישה בקישור אינו תקף או לא פעיל"
        q_farms = qs.get("farm") or []
        if q_farms:
            qf = "0320013" if str(q_farms[0]).strip() == "320013" else str(q_farms[0]).strip()
            if info.get("role") != "super_admin" and info.get("farm_id") != qf:
                return False, f"קוד הגישה בקישור אינו תואם למשק {qf}"

    if path.startswith("/app/custom/") or path.startswith("/app/avidan/"):
        try:
            from backend.farm_studio_api import _is_valid_bakai_route
            if not _is_valid_bakai_route(path):
                return False, f"נתיב אפליקציה לא חוקי: {path}"
        except Exception:
            pass
        if parsed.scheme:
            ok_live, msg_live = _verify_url_live(f"{PUBLIC_BASE_URL}{path}")
            if not ok_live and "HTTP 404" in msg_live:
                return False, msg_live

    return True, "verified"


def create_report_document(
    title: str,
    sections: list[dict],
    subtitle: str = "",
    summary: str = "",
    farm_id: str = "0320013",
) -> dict:
    """Persist a structured report in Neon (blocking accidental shrinkage over richer prior reports) and verify HTTP 200 live."""
    new_secs = sections or []
    new_bytes = len(json.dumps(new_secs, ensure_ascii=False))
    if "מחקר" in (title or "") or len(new_secs) >= 2:
        conn = get_core_conn()
        try:
            ensure_reports_schema(conn)
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT report_id::text AS report_id, title,
                           jsonb_array_length(sections) AS sections_count,
                           length(sections::text) AS content_bytes
                    FROM generated_reports
                    WHERE farm_id = %s
                      AND COALESCE(report_kind, 'research') = 'research'
                      AND created_at >= NOW() - INTERVAL '48 hours'
                      AND jsonb_array_length(sections) >= 6
                      AND length(sections::text) >= 4800
                    ORDER BY length(sections::text) DESC
                    LIMIT 1
                    """,
                    (farm_id,),
                )
                rich = cur.fetchone()
        finally:
            conn.close()
        if rich and (len(new_secs) < max(5, int(rich["sections_count"]) - 2) or new_bytes < int(int(rich["content_bytes"]) * 0.45)):
            return {
                "error": (
                    f"נחסמה שמירת דוח חלקי ({len(new_secs)} פרקים, {new_bytes} תווים) כי קיים דוח מחקר שלם קודם "
                    f"({rich['report_id']}: {rich['sections_count']} פרקים, {rich['content_bytes']} תווים). "
                    f"קרא תחילה ל-get_report_details(report_id='{rich['report_id']}') וגם ל-analyze_disease_precursors "
                    f"ושמור דוח מאוחד הכולל את כל הפרקים והטבלאות בלי השמטות."
                )
            }

    rec = save_report(
        farm_id=farm_id,
        title=title,
        subtitle=subtitle,
        summary=summary,
        sections=new_secs,
        report_kind="research",
    )
    rid = rec["report_id"]
    urls = _build_report_urls(farm_id, rid, rec.get("share_token"))
    ok, status_msg = _verify_url_live(urls["view_url"])
    return {
        "report_id": rid,
        "title": rec["title"],
        "sections_count": len(new_secs),
        "content_bytes": new_bytes,
        **urls,
        "verified_http_200": ok,
        "verification_status": status_msg,
    }


def get_latest_reports(limit: int = 8, report_kind: str = "research", farm_id: str = "0320013") -> dict:
    """Fetch recent saved reports from Neon DB with section counts, headings, size, and live-verified URLs."""
    lim = max(1, min(int(limit or 8), 25))
    conn = get_core_conn()
    try:
        ensure_reports_schema(conn)
        with conn.cursor() as cur:
            kind_filter = (report_kind or "").strip()
            if kind_filter and kind_filter != "all":
                cur.execute(
                    """
                    SELECT report_id::text AS report_id, title, subtitle, share_token,
                           COALESCE(report_kind, 'research') AS report_kind,
                           jsonb_array_length(sections) AS sections_count,
                           length(sections::text) AS content_bytes,
                           sections, created_at
                    FROM generated_reports
                    WHERE farm_id = %s
                      AND COALESCE(report_kind, 'research') = %s
                      AND jsonb_array_length(sections) >= 2
                    ORDER BY created_at DESC
                    LIMIT %s
                    """,
                    (farm_id, kind_filter, lim),
                )
            else:
                cur.execute(
                    """
                    SELECT report_id::text AS report_id, title, subtitle, share_token,
                           COALESCE(report_kind, 'research') AS report_kind,
                           jsonb_array_length(sections) AS sections_count,
                           length(sections::text) AS content_bytes,
                           sections, created_at
                    FROM generated_reports
                    WHERE farm_id = %s
                    ORDER BY created_at DESC
                    LIMIT %s
                    """,
                    (farm_id, lim),
                )
            fetched = [dict(r) for r in cur.fetchall()]
            rows = []
            for idx, r in enumerate(fetched):
                rid = r["report_id"]
                tok = (r.get("share_token") or "").strip()
                if not tok:
                    tok = secrets.token_urlsafe(24)
                    cur.execute(
                        "UPDATE generated_reports SET share_token = %s WHERE report_id = %s::uuid AND farm_id = %s",
                        (tok, rid, farm_id),
                    )
                    conn.commit()
                urls = _build_report_urls(farm_id, rid, tok)
                ok, status_msg = _verify_url_live(urls["view_url"]) if idx == 0 else (True, "unchecked")
                headings = [str(s.get("heading") or "") for s in (r.get("sections") or []) if isinstance(s, dict)]
                rows.append({
                    "report_id": rid,
                    "title": r["title"],
                    "report_kind": r.get("report_kind") or "research",
                    "sections_count": int(r.get("sections_count") or 0),
                    "content_bytes": int(r.get("content_bytes") or 0),
                    "section_headings": headings,
                    "created_at": r["created_at"].isoformat() if r.get("created_at") else "",
                    **urls,
                    "verified_http_200": ok,
                    "verification_status": status_msg,
                })
        return {"farm_id": farm_id, "reports": rows}
    finally:
        conn.close()


def get_report_details(report_id: str, farm_id: str = "0320013") -> dict:
    """Read the complete stored report (summary, all sections, tables, KPIs, and verified URLs) from Neon DB."""
    rep = get_report(farm_id, report_id)
    if not rep:
        return {"error": f"Report {report_id} not found for farm {farm_id}"}
    tok = (rep.get("share_token") or "").strip()
    urls = _build_report_urls(farm_id, rep["report_id"], tok)
    ok, status_msg = _verify_url_live(urls["view_url"])
    return {
        "report_id": rep["report_id"],
        "title": rep["title"],
        "subtitle": rep.get("subtitle") or "",
        "summary": rep.get("summary") or "",
        "created_at": rep["created_at"].isoformat() if rep.get("created_at") else "",
        "sections_count": len(rep.get("sections") or []),
        "sections": rep.get("sections") or [],
        **urls,
        "verified_http_200": ok,
        "verification_status": status_msg,
    }


def update_report_document(
    report_id: str,
    title: str | None = None,
    subtitle: str | None = None,
    summary: str | None = None,
    sections: list[dict] | None = None,
    farm_id: str = "0320013",
) -> dict:
    """Update an existing saved report/document belonging strictly to farm_id."""
    rep = update_report(
        farm_id=farm_id,
        report_id=report_id,
        title=title,
        subtitle=subtitle,
        summary=summary,
        sections=sections,
    )
    if not rep:
        return {"error": f"דוח {report_id} לא נמצא עבור משק {farm_id}"}
    tok = (rep.get("share_token") or "").strip()
    urls = _build_report_urls(farm_id, rep["report_id"], tok)
    ok, status_msg = _verify_url_live(urls["view_url"])
    return {
        "ok": True,
        "report_id": rep["report_id"],
        "title": rep["title"],
        **urls,
        "verified_http_200": ok,
        "verification_status": status_msg,
    }


def get_avidan_reports_data(
    stage: str | None = None,
    days: int = 90,
    farm_id: str = "155100",
) -> dict:
    """Return live Avidan (155100) calf weighings, ADG pairs, colostrum Brix KPIs, and move tasks."""
    if str(farm_id).strip() != "155100":
        return {"error": "דוחות שקילות וקולוסטרום של אבידן זמינים עבור רפת אבידן (155100) בלבד."}
    return get_avidan_reports_summary(stage=stage, days=days)


def run_farm_read_sql(
    sql: str,
    limit: int = 80,
    farm_id: str = "0320013",
) -> dict:
    """Run a strict read-only SELECT/WITH query inside this farm's own database."""
    return _studio_run_farm_sql(farm_id=farm_id, sql=sql, limit=limit)


def list_farm_custom_apps(farm_id: str = "0320013") -> dict:
    """List custom dashboards, unified pages, forms, and reports created for this farm, plus ready templates."""
    return {
        "farm_id": farm_id,
        "studio_url": f"/app/studio/?farm={farm_id}",
        "apps": studio_list_apps(farm_id),
        "templates": studio_templates_for_farm(farm_id),
    }


def get_farm_custom_app(slug: str, farm_id: str = "0320013") -> dict:
    """Read a custom dashboard/form/report definition and its live data for this farm."""
    res = studio_get_app(farm_id, slug, include_live=True)
    if not res:
        return {"error": f"דף מותאם '{slug}' לא נמצא ברפת {farm_id}"}
    return {"ok": True, "app": res}


def save_farm_custom_app(
    title: str,
    spec: dict,
    slug: str | None = None,
    subtitle: str = "",
    app_kind: str = "dashboard",
    audience: str = "all",
    icon_emoji: str = "📊",
    published: bool = True,
    hide_portal: bool = False,
    change_note: str = "",
    farm_id: str = "0320013",
    _actor_label: str = "סוכן הרפת",
) -> dict:
    """Create or update a farm-scoped dashboard, unified report landing page, live table, or worker form."""
    return studio_save_app(
        farm_id=farm_id,
        slug=slug or title,
        title=title,
        subtitle=subtitle,
        app_kind=app_kind,
        audience=audience,
        icon_emoji=icon_emoji,
        spec=spec,
        published=published,
        hide_portal=hide_portal,
        actor_label=_actor_label,
        change_note=change_note,
    )


def rollback_farm_custom_app(slug: str, version: int, farm_id: str = "0320013", _actor_label: str = "סוכן הרפת") -> dict:
    """Restore a custom farm app/dashboard to an earlier revision."""
    return studio_rollback_app(farm_id=farm_id, slug=slug, version=version, actor_label=_actor_label)


def delete_farm_custom_app(slug: str, farm_id: str = "0320013") -> dict:
    """Delete a custom farm app/dashboard belonging to this farm."""
    return studio_delete_app(farm_id=farm_id, slug=slug)


def get_farm_app_settings(app_key: str = "", farm_id: str = "0320013") -> dict:
    """Read dynamic per-farm app/report configuration (columns, thresholds, caps, titles) for this farm."""
    return studio_get_app_settings(farm_id=farm_id, app_key=(app_key or None))


def update_farm_app_settings(
    app_key: str,
    settings: dict,
    merge: bool = True,
    change_note: str = "",
    farm_id: str = "0320013",
    _actor_label: str = "סוכן הרפת",
) -> dict:
    """Update per-farm app/report dynamic settings immediately (no super_admin approval required) with version history."""
    return studio_update_app_settings(
        farm_id=farm_id,
        app_key=app_key,
        settings=settings,
        merge=merge,
        actor_label=_actor_label,
        change_note=change_note,
    )


def rollback_farm_app_settings(
    app_key: str,
    version: int,
    farm_id: str = "0320013",
    _actor_label: str = "סוכן הרפת",
) -> dict:
    """Restore per-farm app/report dynamic settings to a prior version."""
    return studio_rollback_app_settings(
        farm_id=farm_id,
        app_key=app_key,
        version=version,
        actor_label=_actor_label,
    )


def list_farm_schedules(farm_id: str = "0320013") -> dict:
    """List scheduled reports and proactive alerts configured for this farm."""
    from backend.farm_schedules import list_farm_schedules_core

    return list_farm_schedules_core(farm_id=farm_id)


def save_farm_schedule(
    title: str,
    sql_query: str,
    schedule_type: str = "weekly",
    time_il: str = "07:30",
    days_of_week: str = "0",
    day_of_month: int = 1,
    job_kind: str = "report",
    alert_sql_query: str = "",
    alert_title: str = "",
    only_when_rows: bool = False,
    custom_app_slug: str = "",
    notify_chat: bool = True,
    notify_whatsapp: bool = False,
    job_id: str = "",
    target_session_id: str = "",
    enabled: bool = True,
    farm_id: str = "0320013",
    _actor_label: str = "סוכן הרפת",
) -> dict:
    """Create or update an automated scheduled farm report or anomaly alert."""
    from backend.farm_schedules import save_farm_schedule_core

    return save_farm_schedule_core(
        title=title,
        sql_query=sql_query,
        schedule_type=schedule_type,
        time_il=time_il,
        days_of_week=days_of_week,
        day_of_month=day_of_month,
        job_kind=job_kind,
        alert_sql_query=alert_sql_query,
        alert_title=alert_title,
        only_when_rows=only_when_rows,
        custom_app_slug=custom_app_slug,
        notify_chat=notify_chat,
        notify_whatsapp=notify_whatsapp,
        job_id=job_id,
        target_session_id=target_session_id,
        enabled=enabled,
        farm_id=farm_id,
        _actor_label=_actor_label,
    )


def run_farm_schedule_now(job_id: str, farm_id: str = "0320013") -> dict:
    """Execute a saved farm scheduled report/alert immediately and post output."""
    from backend.farm_schedules import execute_scheduled_job, list_farm_schedules_core

    existing = list_farm_schedules_core(farm_id=farm_id)
    if not any(s.get("job_id") == str(job_id).strip() for s in existing.get("schedules", [])):
        return {"ok": False, "error": "התזמון המבוקש לא נמצא ברפת זו."}
    return execute_scheduled_job(str(job_id).strip(), manual=True)


def delete_farm_schedule(job_id: str, farm_id: str = "0320013") -> dict:
    """Delete a scheduled report or alert belonging to this farm."""
    from backend.farm_schedules import delete_farm_schedule_core

    return delete_farm_schedule_core(job_id=job_id, farm_id=farm_id)


def get_cow_cattleeye_video(farm_tag: str, farm_id: str = "0320013") -> dict:
    """Fetch the latest CattleEye mobility camera video link and observation metadata for a specific cow."""
    import hashlib
    import hmac
    from backend.auth import get_auth_secret
    from backend.cattleeye_client import get_cow_video_url_for_farm

    fid = "0320013" if str(farm_id or "0320013").strip() == "320013" else str(farm_id or "0320013").strip()
    clean_tag = str(farm_tag or "").lstrip("#").strip()
    if not clean_tag:
        return {"ok": False, "has_video": False, "error": "חובה לציין מספר פרה (farm_tag)."}

    conn = _get_conn(fid)
    try:
        obs_row = None
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.cattleeye_observations') AS reg")
            r_reg = cur.fetchone()
            if not (r_reg and r_reg.get("reg")):
                return {
                    "ok": False,
                    "has_video": False,
                    "farm_tag": clean_tag,
                    "message": "מערכת מצלמות CattleEye אינה מחוברת במשק זה.",
                }
            cur.execute(
                """
                SELECT observed_date_il, observed_at_utc, mobility_score, bcs
                FROM cattleeye_observations
                WHERE farm_tag = %s OR raw_cow_id = %s
                ORDER BY observed_at_utc DESC NULLS LAST, observed_date_il DESC NULLS LAST
                LIMIT 1
                """,
                (clean_tag, clean_tag),
            )
            obs_row = cur.fetchone()

        try:
            vres = get_cow_video_url_for_farm(fid, clean_tag, conn, force_refresh=False)
            raw_vurl = str((vres or {}).get("video_url") or "").strip()
        except Exception as exc:
            return {
                "ok": False,
                "has_video": False,
                "farm_tag": clean_tag,
                "message": f"לא נמצא סרטון CattleEye זמין עבור פרה #{clean_tag} ({exc}).",
            }
        if not raw_vurl:
            return {
                "ok": False,
                "has_video": False,
                "farm_tag": clean_tag,
                "message": f"לא נמצא סרטון CattleEye עבור פרה #{clean_tag}.",
            }

        tok = hmac.new(
            get_auth_secret(),
            f"ce-vid::{fid}::{clean_tag}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()[:18]
        play_url = f"{PUBLIC_BASE_URL}/api/farms/{quote(fid)}/animals/{quote(clean_tag)}/cattleeye-video/play?t={tok}"
        out: dict = {
            "ok": True,
            "has_video": True,
            "farm_tag": clean_tag,
            "video_play_url": play_url,
            "video_markdown": f"[🎥 צפייה בסרטון CattleEye אחרון — פרה {clean_tag}]({play_url})",
            "usage_note": "שלב את video_markdown כלשונו בתשובתך — הממשק יציג אותו אוטומטית כנגן וידאו מובנה בתוך ההודעה.",
        }
        if obs_row:
            out["latest_observation_date"] = str(obs_row.get("observed_date_il") or "")
            out["latest_mobility_score"] = obs_row.get("mobility_score")
            out["latest_bcs"] = obs_row.get("bcs")
        return _json_safe(out)
    finally:
        conn.close()


def report_farm_issue_to_main(
    summary: str,
    details: str = "",
    severity: str = "warning",
    farm_id: str = "0320013",
) -> dict:
    """Log a structured report/app/code issue or enhancement request from the farm to BakAI Main (system_incidents)."""
    import hashlib
    from backend.auth import record_system_incident

    sev = severity if severity in ("info", "warning", "error", "critical") else "warning"
    clean_sum = str(summary or "").strip()[:300] or "בקשת שירות/תיקון מהרפת"
    clean_det = str(details or "").strip()[:4000]
    slug_hash = hashlib.md5(clean_sum.encode("utf-8")).hexdigest()[:10]
    row = record_system_incident(
        source="farm_chat",
        farm_id=str(farm_id),
        endpoint=f"/farm/{farm_id}/chat_report",
        error_code=f"{sev}:{slug_hash}",
        error_message=clean_sum,
        sample_details={"severity": sev, "details": clean_det, "reported_by": "farm_agent"},
    )
    if not row:
        raise RuntimeError("Failed to record incident")
    try:
        from backend.bug_triage import schedule_background_triage
        schedule_background_triage(str(row["incident_id"]))
    except Exception:
        pass
    return {
        "ok": True,
        "incident_id": row["incident_id"],
        "farm_id": farm_id,
        "created_at": str(row.get("first_seen_at") or ""),
        "note": (
            "התראה טכנית נשמרה ביומן התקלות של שגיא (מנהל המערכת) תחת BakAI Main / מרכז האבטחה. "
            "חשוב: אין צוות פיתוח אוטומטי שמתקן קוד מתוך פנייה זו — אסור להבטיח למשתמש 'הם יתקנו את הקוד' או לנחש סיבת באג."
        ),
    }


def triage_system_incident(incident_id: str, force: bool = True, farm_id: str | None = None) -> dict:
    """Super-admin tool: analyze an incident against live DB/schema and generate a safe Tier-1 or GitHub PR proposal."""
    from backend.bug_triage import triage_incident
    return triage_incident(str(incident_id).strip(), force=bool(force))


def apply_incident_fix(proposal_id: str, farm_id: str | None = None) -> dict:
    """Super-admin tool: approve and execute a pending Tier-1 safe fix or GitHub issue/PR dispatch."""
    from backend.bug_triage import approve_and_apply_proposal
    return approve_and_apply_proposal(str(proposal_id).strip(), actor_label="שגיא (BakAI Main)")


def get_all_farms_health(farm_id: str | None = None) -> dict:
    """Super-admin tool: inspect live feeds, NOA/ICBA/CattleEye ingestions, and Edge Agent heartbeats across ALL active farms."""
    from backend.fleet_health import compute_fleet_health
    return compute_fleet_health(farm_ids=None)


def get_system_incidents(status: str = "open", limit: int = 50, farm_id: str | None = None) -> dict:
    """Super-admin tool: list central system incidents reported across all farms and services."""
    from backend.auth import ensure_auth_schema, get_core_conn
    st = (status or "open").strip().lower()
    if st not in ("open", "acknowledged", "resolved", "all"):
        st = "open"
    lim = max(1, min(int(limit or 50), 100))
    fid_clean = str(farm_id or "").strip()
    if fid_clean.upper() in ("", "ALL", "MAIN"):
        fid_clean = ""
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            clauses = []
            params: list = []
            if st != "all":
                clauses.append("i.status = %s")
                params.append(st)
            if fid_clean:
                clauses.append("i.farm_id = %s")
                params.append(fid_clean)
            where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
            cur.execute(
                f"""
                SELECT i.incident_id::text AS incident_id, i.source, i.farm_id, COALESCE(f.farm_name, i.farm_id, 'גלובלי') AS farm_name,
                       i.endpoint, i.error_code, i.error_message, i.page_url,
                       i.occurrence_count, i.retry_exhausted_count, i.status,
                       i.first_seen_at, i.last_seen_at, i.resolved_at, i.resolved_note, i.sample_details
                FROM bakai_system_incidents i
                LEFT JOIN farms f ON f.farm_id = i.farm_id
                {where_sql}
                ORDER BY (i.status = 'open') DESC, i.retry_exhausted_count DESC, i.occurrence_count DESC, i.last_seen_at DESC
                LIMIT %s
                """,
                params + [lim],
            )
            rows = [dict(r) for r in cur.fetchall()]
        try:
            from backend.bug_triage import list_proposals_for_incidents
            props_map = list_proposals_for_incidents([r["incident_id"] for r in rows])
            for r in rows:
                r["latest_proposal"] = props_map.get(r["incident_id"])
        except Exception:
            pass
        return {"status_filter": st, "farm_filter": fid_clean or "ALL", "incidents": rows}
    finally:
        conn.close()


TOOLS_MAP = {
    "get_herd_summary": get_herd_summary,
    "get_group_breakdown": get_group_breakdown,
    "get_daily_tasks": get_daily_tasks,
    "search_animals": search_animals,
    "get_cow_details": get_cow_details,
    "get_milk_drop_alerts": get_milk_drop_alerts,
    "get_reproduction_events": get_reproduction_events,
    "list_reference_tables": list_reference_tables,
    "lookup_reference_table": lookup_reference_table,
    "get_afimilk_metrics": get_afimilk_metrics,
    "get_noa_milk_history": get_noa_milk_history,
    "get_annual_herd_statistics": get_annual_herd_statistics,
    "get_cattleeye_lameness_and_bcs": get_cattleeye_lameness_and_bcs,
    "get_afimilk_live_alerts": get_afimilk_live_alerts,
    "get_farm_database_overview": get_farm_database_overview,
    "create_report_document": create_report_document,
    "get_latest_reports": get_latest_reports,
    "get_report_details": get_report_details,
    "discover_noa_research_definitions": discover_noa_research_definitions,
    "manage_noa_research_preset": manage_noa_research_preset,
    "analyze_disease_precursors": analyze_disease_precursors,
    "run_herd_cohort_analysis": run_herd_cohort_analysis,
    "search_veterinary_literature": search_veterinary_literature,
    "get_all_farms_health": get_all_farms_health,
    "get_system_incidents": get_system_incidents,
}

# Cross-farm Cloud Operations wrappers (super_admin)
def audit_farm_data_coverage(target_farm: str = "ALL", recent_days: int = 30, farm_id: str | None = None) -> dict:
    from backend.cloud_ops import audit_farm_coverage
    return audit_farm_coverage(target_farm=target_farm or farm_id or "ALL", recent_days=recent_days)


def run_cross_farm_sql_query(target_farm: str, sql: str, limit: int = 80, farm_id: str | None = None) -> dict:
    from backend.cloud_ops import run_cross_farm_readonly_sql
    return run_cross_farm_readonly_sql(target_farm=target_farm or farm_id or "0320013", sql=sql, limit=limit)


def dispatch_farm_remote_action(
    target_farm: str,
    action: str,
    params: dict | None = None,
    farm_id: str | None = None,
) -> dict:
    act = (action or "").strip().lower()
    if act == "auto_history_backfill":
        return {
            "ok": False,
            "error": (
                "בבקאי-II אין תור השלמות פרטני (פרה-פרה) בנעה. "
                "להשלמת כל הפערים והיסטוריית נעה יש להשתמש אך ורק ב-action='historical_backfill' "
                "עם params={'start_date': 'YYYY-MM-DD', 'end_date': 'YYYY-MM-DD', 'chunk_months': 1, 'reports': ['DiagTreat', 'AllEvents']} (או 'months': ['YYYY-MM', ...])."
            ),
        }
    from backend.cloud_ops import dispatch_farm_remote_action as _dispatch
    return _dispatch(target_farm=target_farm or farm_id or "0320013", action=action, params=params)


def get_farm_robot_jobs(
    target_farm: str = "ALL",
    job_id: int | None = None,
    limit: int = 12,
    farm_id: str | None = None,
) -> dict:
    from backend.cloud_ops import get_farm_robot_jobs as _jobs
    return _jobs(target_farm=target_farm or farm_id or "ALL", job_id=job_id, limit=limit)


def manage_system_incident(
    incident_id: str,
    status: str,
    resolved_note: str = "",
    farm_id: str | None = None,
) -> dict:
    from backend.cloud_ops import manage_system_incident_cloud
    return manage_system_incident_cloud(incident_id=incident_id, status=status, resolved_note=resolved_note)


_REPO_ROOT = Path(__file__).resolve().parents[1]
_ALLOWED_CODE_DIRS = {"backend", "ingestion", "edge_agent", "frontend", "database"}
_ALLOWED_ROOT_FILES = {"PROJECT_STATE.md", "README.md", "requirements.txt", "render.yaml", "Dockerfile"}
_ALLOWED_CODE_EXTS = {".py", ".js", ".html", ".css", ".sql", ".ps1", ".md", ".json", ".yaml", ".yml", ".txt"}
_BLOCKED_NAME_PARTS = (".env", "secret", "credential", "farm_identity", "node_modules", "__pycache__", "received_files", ".git")


def _is_safe_repo_file(rel_path: Path) -> bool:
    parts = [p.lower() for p in rel_path.parts]
    if not parts or any(any(b in part for b in _BLOCKED_NAME_PARTS) for part in parts):
        return False
    if len(parts) == 1:
        return rel_path.name in _ALLOWED_ROOT_FILES
    return parts[0] in _ALLOWED_CODE_DIRS and rel_path.suffix.lower() in _ALLOWED_CODE_EXTS


def search_bakai_code(query: str, path_prefix: str = "", farm_id: str | None = None) -> dict:
    """Super-admin read-only search across BakAI-II source files (excludes secrets & binaries)."""
    q = (query or "").strip()
    if len(q) < 2:
        return {"ok": False, "error": "Provide a search query of at least 2 characters"}
    q_low = q.lower()
    pref = (path_prefix or "").strip().replace("\\", "/").lstrip("/")
    matches: list[dict] = []

    scan_roots: list[Path] = [_REPO_ROOT / d for d in sorted(_ALLOWED_CODE_DIRS)]
    if not pref:
        for rf in sorted(_ALLOWED_ROOT_FILES):
            rp = _REPO_ROOT / rf
            if rp.is_file():
                scan_roots.append(rp)

    for root_item in scan_roots:
        files_iter = [root_item] if root_item.is_file() else root_item.rglob("*")
        for fp in files_iter:
            if not fp.is_file():
                continue
            try:
                rel = fp.resolve().relative_to(_REPO_ROOT)
            except Exception:
                continue
            if not _is_safe_repo_file(rel):
                continue
            rel_posix = rel.as_posix()
            if pref and not rel_posix.lower().startswith(pref.lower()):
                continue
            try:
                if fp.stat().st_size > 1_200_000:
                    continue
                text = fp.read_text(encoding="utf-8-sig", errors="replace")
            except Exception:
                continue
            for idx, line in enumerate(text.splitlines(), start=1):
                if q_low in line.lower():
                    matches.append({"file": rel_posix, "line": idx, "text": line.strip()[:220]})
                    if len(matches) >= 40:
                        return {"ok": True, "query": q, "truncated": True, "matches": matches}
    return {"ok": True, "query": q, "truncated": False, "matches": matches}


def read_bakai_code(file_path: str, start_line: int = 1, end_line: int = 120, farm_id: str | None = None) -> dict:
    """Super-admin read-only snippet reader for allowed BakAI-II source files."""
    raw = (file_path or "").strip().replace("\\", "/").lstrip("/")
    if not raw or ".." in raw.split("/"):
        return {"ok": False, "error": "Invalid relative file path"}
    target = (_REPO_ROOT / raw).resolve()
    try:
        rel = target.relative_to(_REPO_ROOT)
    except Exception:
        return {"ok": False, "error": "Path outside repository"}
    if not _is_safe_repo_file(rel) or not target.is_file():
        return {"ok": False, "error": f"File not readable or blocked: {raw}"}
    s_ln = max(1, int(start_line or 1))
    e_ln = min(s_ln + 159, max(s_ln, int(end_line or (s_ln + 119))))
    lines = target.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    sliced = [{"line": i + 1, "text": lines[i]} for i in range(s_ln - 1, min(e_ln, len(lines)))]
    return {
        "ok": True,
        "file": rel.as_posix(),
        "total_lines": len(lines),
        "start_line": s_ln,
        "end_line": min(e_ln, len(lines)),
        "lines": sliced,
    }


def trigger_farm_backfill_queue(target_farm: str, farm_id: str | None = None) -> dict:
    from backend.cloud_ops import trigger_farm_backfill_queue as _trig
    return _trig(target_farm=target_farm or farm_id or "0320013")


_ROLE_HEBREW_LABELS = {
    "farm_viewer_ai": "צפייה וקריאה להכל + צ'אט (ללא עריכה)",
    "farm_worker": "עובד רפת (משימות שטח והזנה)",
    "farm_admin": "מנהל רפת (גישה מלאה לרפת)",
}


def list_farm_access_codes(farm_id: str = "0320013") -> dict:
    """List existing access codes (labels, roles, hints, active state — never hashes) for this farm."""
    from backend.auth import ensure_auth_schema

    fid = "0320013" if str(farm_id or "").strip() == "320013" else str(farm_id or "").strip()
    if not fid or fid.upper() == "MAIN":
        return {"error": "יש לציין מזהה משק (למשל 0320013 או 155100)."}
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT code_id::text AS code_id, label, role, farm_id, code_hint, is_active, created_at, last_used_at, expires_at
                FROM access_codes
                WHERE farm_id = %s
                ORDER BY is_active DESC, created_at DESC
                LIMIT 50
                """,
                (fid,),
            )
            rows = []
            for r in cur.fetchall():
                d = dict(r)
                d["role_he"] = _ROLE_HEBREW_LABELS.get(str(d.get("role") or ""), str(d.get("role") or ""))
                rows.append(d)
        return _json_safe({"ok": True, "farm_id": fid, "count": len(rows), "codes": rows})
    finally:
        conn.close()


def create_farm_login_link(
    label: str,
    role: str = "farm_viewer_ai",
    target: str = "chat",
    cow_tag: str = "",
    custom_slug: str = "",
    plain_code: str = "",
    expires_days: int | None = None,
    farm_id: str = "0320013",
) -> dict:
    """Create a real access code + self-verified direct auto-login URL for a user (farm_admin / super_admin only)."""
    from backend.auth import create_access_code_record, verify_plain_code

    fid = "0320013" if str(farm_id or "").strip() == "320013" else str(farm_id or "").strip()
    if not fid or fid.upper() == "MAIN":
        return {"error": "חובה לציין מזהה משק תקין (למשל 0320013 או 155100)."}
    clean_label = " ".join(str(label or "").split())[:100]
    if not clean_label:
        return {"error": "חובה לציין שם או תיאור למשתמש (label)."}

    raw_role = str(role or "farm_viewer_ai").strip().lower()
    if raw_role in ("super_admin", "superadmin"):
        return {"error": "לא ניתן ליצור קוד מנהל-על מתוך הצ'אט."}
    role_aliases = {
        "viewer": "farm_viewer_ai",
        "read": "farm_viewer_ai",
        "readonly": "farm_viewer_ai",
        "read_only": "farm_viewer_ai",
        "chat": "farm_viewer_ai",
        "farm_viewer_ai": "farm_viewer_ai",
        "worker": "farm_worker",
        "farm_worker": "farm_worker",
        "admin": "farm_admin",
        "farm_admin": "farm_admin",
    }
    clean_role = role_aliases.get(raw_role)
    if not clean_role:
        return {"error": f"תפקיד לא חוקי: '{role}'. ניתן לבחור רק קריאה וצ'אט (farm_viewer_ai), עובד (farm_worker) או מנהל רפת (farm_admin)."}

    clean_cow = re.sub(r"\s+", "", str(cow_tag or "").lstrip("#"))
    clean_slug = re.sub(r"[^A-Za-z0-9_-]", "", str(custom_slug or "").strip())
    if clean_cow:
        try:
            fconn = resolve_farm_db_conn(fid)
            try:
                with fconn.cursor() as fcur:
                    fcur.execute("SELECT farm_tag FROM animals WHERE farm_tag = %s LIMIT 1;", (clean_cow,))
                    row_cow = fcur.fetchone()
                if not row_cow:
                    return {"error": f"פרה #{clean_cow} לא נמצאה במאגר משק {fid}."}
            finally:
                fconn.close()
        except Exception as exc:
            logger.warning("cow_tag lookup warning for %s/%s: %s", fid, clean_cow, exc)

    exp_int: int | None = None
    if expires_days is not None and str(expires_days).strip() != "":
        try:
            exp_int = max(1, min(3650, int(expires_days)))
        except Exception:
            return {"error": "expires_days חייב להיות מספר ימים חיובי."}

    clean_plain = str(plain_code or "").strip() or None
    rec = create_access_code_record(
        label=clean_label,
        role=clean_role,
        farm_id=fid,
        plain_code=clean_plain,
        expires_days=exp_int,
    )
    try:
        from backend.auth import is_shared_multi_user_code
        if is_shared_multi_user_code({"label": clean_label, "role": clean_role, "metadata": {}}):
            _mc = get_core_conn()
            try:
                with _mc.cursor() as _mcur:
                    _mcur.execute(
                        "UPDATE access_codes SET metadata = COALESCE(metadata, '{}'::jsonb) || %s::jsonb WHERE code_id = %s::uuid",
                        (json.dumps({"require_guest_name": True, "shared_guest_link": True}), rec["code_id"]),
                    )
                _mc.commit()
            finally:
                _mc.close()
    except Exception:
        pass
    code_val = str(rec.get("plain_code") or "")
    tgt = str(target or "chat").strip().lower()
    if clean_cow:
        tgt = "cowcard"
    elif clean_slug:
        tgt = "custom"

    chat_url = f"{PUBLIC_BASE_URL}/app/chat/?farm={quote(fid)}&code={quote(code_val)}"
    portal_url = f"{PUBLIC_BASE_URL}/?farm={quote(fid)}&code={quote(code_val)}"
    target_paths = {
        "chat": "/app/chat/",
        "portal": "/",
        "home": "/",
        "dashboard": "/",
        "cowcard": "/app/cowcard/",
        "cow": "/app/cowcard/",
        "worker": "/app/worker/",
        "vet": "/app/vet/",
        "insem": "/app/insem/",
        "mating": "/app/mating/",
        "hoof": "/app/hoof/",
        "milk_tests": "/app/milk-tests/",
        "milk-tests": "/app/milk-tests/",
        "noa_outbox": "/app/noa-outbox/",
        "noa-outbox": "/app/noa-outbox/",
    }
    if clean_cow:
        login_url = f"{PUBLIC_BASE_URL}/app/cowcard/?farm={quote(fid)}&cow={quote(clean_cow)}&code={quote(code_val)}"
    elif clean_slug:
        login_url = f"{PUBLIC_BASE_URL}/app/custom/{quote(fid)}/{quote(clean_slug)}?code={quote(code_val)}"
    else:
        base_path = target_paths.get(tgt, "/app/chat/")
        login_url = f"{PUBLIC_BASE_URL}{base_path}?farm={quote(fid)}&code={quote(code_val)}"

    # Self-verify DB auth + live route before returning to caller
    auth_check = verify_plain_code(code_val)
    if not auth_check or auth_check.get("code_id") != rec.get("code_id"):
        return {"error": "אימות הקוד שנוצר במסד נכשל — הקישור לא נמסר."}
    ok_login, msg_login = _verify_bakai_url_and_code(login_url)
    ok_chat, msg_chat = _verify_bakai_url_and_code(chat_url)
    if not ok_login or not ok_chat:
        return {"error": f"בדיקת תקינות הקישור נכשלה ({msg_login}; {msg_chat})"}

    return _json_safe({
        "ok": True,
        "verified": True,
        "code_id": rec.get("code_id"),
        "label": clean_label,
        "farm_id": fid,
        "role": clean_role,
        "role_he": _ROLE_HEBREW_LABELS.get(clean_role, clean_role),
        "target": tgt,
        "cow_tag": clean_cow or None,
        "custom_slug": clean_slug or None,
        "plain_code": code_val,
        "login_url": login_url,
        "chat_login_url": chat_url,
        "portal_login_url": portal_url,
        "expires_at": rec.get("expires_at"),
    })


TOOLS_MAP.update({
    "audit_farm_data_coverage": audit_farm_data_coverage,
    "run_cross_farm_sql_query": run_cross_farm_sql_query,
    "dispatch_farm_remote_action": dispatch_farm_remote_action,
    "get_farm_robot_jobs": get_farm_robot_jobs,
    "manage_system_incident": manage_system_incident,
    "triage_system_incident": triage_system_incident,
    "apply_incident_fix": apply_incident_fix,
    "search_bakai_code": search_bakai_code,
    "read_bakai_code": read_bakai_code,
    "trigger_farm_backfill_queue": trigger_farm_backfill_queue,
    "list_farm_access_codes": list_farm_access_codes,
    "create_farm_login_link": create_farm_login_link,
    "update_report_document": update_report_document,
    "get_avidan_reports_data": get_avidan_reports_data,
    "run_farm_read_sql": run_farm_read_sql,
    "list_farm_custom_apps": list_farm_custom_apps,
    "get_farm_custom_app": get_farm_custom_app,
    "save_farm_custom_app": save_farm_custom_app,
    "rollback_farm_custom_app": rollback_farm_custom_app,
    "delete_farm_custom_app": delete_farm_custom_app,
    "get_farm_app_settings": get_farm_app_settings,
    "update_farm_app_settings": update_farm_app_settings,
    "rollback_farm_app_settings": rollback_farm_app_settings,
    "list_farm_schedules": list_farm_schedules,
    "save_farm_schedule": save_farm_schedule,
    "run_farm_schedule_now": run_farm_schedule_now,
    "delete_farm_schedule": delete_farm_schedule,
    "get_cow_cattleeye_video": get_cow_cattleeye_video,
    "report_farm_issue_to_main": report_farm_issue_to_main,
})
try:
    from backend.chat_vet_tools import analyze_cow_health_and_fpr, check_farm_data_freshness
    TOOLS_MAP["analyze_cow_health_and_fpr"] = analyze_cow_health_and_fpr
    TOOLS_MAP["check_farm_data_freshness"] = check_farm_data_freshness
except Exception:
    pass

_SUPER_ADMIN_ONLY_TOOLS = {
    "get_all_farms_health",
    "get_system_incidents",
    "audit_farm_data_coverage",
    "run_cross_farm_sql_query",
    "dispatch_farm_remote_action",
    "get_farm_robot_jobs",
    "manage_system_incident",
    "triage_system_incident",
    "apply_incident_fix",
    "search_bakai_code",
    "read_bakai_code",
    "trigger_farm_backfill_queue",
}
_SUPER_ADMIN_TOOL_DECLS = [
    {
        "name": "get_all_farms_health",
        "description": (
            "כלי מנהל-על בלבד (בקאי ראשי): בודק בזמן אמת את מצב כל הרפתות הפעילות במערכת — "
            "עדכניות דוחות מצוקה (DISTRESS), ייחום (READY_INSEM), חריגות בריאות, אכילה ורומינציה, דוחות בוקר מנעה, ICBA, CattleEye, "
            "דופק סוכן הקצה (Edge Agent), משימות מתוזמנות ותקלות פתוחות בכל רפת."
        ),
        "parameters": {"type": "OBJECT", "properties": {"farm_id": {"type": "STRING"}}},
    },
    {
        "name": "get_system_incidents",
        "description": "כלי מנהל-על בלבד: שולף את רשימת תקלות המערכת והאסקלציות הפתוחות או ההיסטוריות ממוקד בקאי ראשי (כולל incident_id).",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "status": {"type": "STRING", "description": "'open' | 'acknowledged' | 'resolved' | 'all'"},
                "limit": {"type": "INTEGER"},
                "farm_id": {"type": "STRING"},
            },
        },
    },
    {
        "name": "audit_farm_data_coverage",
        "description": (
            "כלי מנהל-על בלבד: סורק לעומק את הכיסוי ההיסטורי והחורים (חודשים ריקים וימים חסרים ב-30 ימים אחרונים) "
            "בטבלאות events_ledger, DIAG_TREAT, NOA_EVENT/כניסות, INSEM, CALVING, EXIT, חלב יומי נעה/אפימילק, רומינציה, CattleEye "
            "ותור cow_history_backfill_queue עבור רפת מסוימת ('155100', '0320013', 'אבידן', 'גורפינקל') או 'ALL' לכל הרפתות יחד."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "target_farm": {"type": "STRING", "description": "'ALL' | '155100' | '0320013' | שם רפת"},
                "recent_days": {"type": "INTEGER"},
            },
        },
    },
    {
        "name": "run_cross_farm_sql_query",
        "description": (
            "כלי מנהל-על בלבד: מריץ שאילתת SQL לקריאה בלבד (SELECT / WITH, ללא שינויים) מול מסד הנתונים של כל רפת ('155100', '0320013', 'אבידן', 'גורפינקל') או 'core' (טבלאות ניהול, Heartbeats, תקלות ו-robot_jobs)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "target_farm": {"type": "STRING", "description": "'core' | '155100' | '0320013' | שם רפת"},
                "sql": {"type": "STRING", "description": "שאילתת SELECT / WITH תקנית לקריאה בלבד."},
                "limit": {"type": "INTEGER"},
            },
            "required": ["target_farm", "sql"],
        },
    },
    {
        "name": "dispatch_farm_remote_action",
        "description": (
            "כלי מנהל-על בלבד: משגר משימת תפעול מרחוק ל-BakAI2-JobRunner בתחנת הרפת המבוקשת (נדגם כל 10 שניות בתחנה). "
            "בחירת פעולה מדויקת:\n"
            "• לסגירת כל חורי ההיסטוריה בנעה (טיפולים ואבחנות 'DiagTreat', אירועים 'AllEvents', המלטות 'Calvings', הזרעות 'Insem', יובשים 'DryOff', יציאות 'Exits', הפלות 'Abortions', חלב יומי 'MilkDaily'): "
            "השתמש תמיד ורק ב-action='historical_backfill' עם chunk_months=1 (חודש בכל ייצוא, כדי למנוע קטיעת שורות בנעה!) — params={'start_date': 'YYYY-MM-DD', 'end_date': 'YYYY-MM-DD', 'chunk_months': 1, 'reports': ['DiagTreat', 'AllEvents']} או 'months': ['YYYY-MM', ...] לחודשים חסרים ממוקדים! "
            "(כל השלמות ההיסטוריה בנעה הן רוחביות לפי טווחי תאריכים — אין תור השלמות פרטני פרה-פרה).\n"
            "• פעולות נוספות: 'inspect_logs' (משיכת לוגים וסטטוס תור), 'task_status' (מצב משימות מתוזמנות), 'auto_update' (עדכון קוד מהגיט), "
            "'edge_agent_sync', 'daily_exports', 'milk_review_sync', 'vet_visit_sync', 'cattleeye_sync'. "
            "שים לב: אין פקודת 'Force Run' מרחוק."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "target_farm": {"type": "STRING", "description": "'155100' | '0320013' | שם רפת"},
                "action": {"type": "STRING"},
                "params": {
                    "type": "OBJECT",
                    "description": "ל-historical_backfill: start_date ('YYYY-MM-DD'), end_date ('YYYY-MM-DD'), chunk_months (ברירת מחדל 1 — מומלץ 1 כדי שנעה לא תקטע שורות!), reports (למשל ['DiagTreat','AllEvents']), או months (['YYYY-MM',...]). ל-inspect_logs: tail_lines.",
                },
            },
            "required": ["target_farm", "action"],
        },
    },
    {
        "name": "get_farm_robot_jobs",
        "description": "כלי מנהל-על בלבד: בודק סטטוס ולוגים של משימות מרחוק (robot_jobs) שנשלחו לתחנות הרפתות, כולל מצב תחנה (heartbeat + BakAI2-JobRunner) ואבחון עיכובים.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "target_farm": {"type": "STRING"},
                "job_id": {"type": "INTEGER"},
                "limit": {"type": "INTEGER"},
            },
        },
    },
    {
        "name": "manage_system_incident",
        "description": "כלי מנהל-על בלבד: מעדכן סטטוס של תקלה מערכתית ב-bakai_system_incidents ('acknowledged' | 'resolved' | 'open').",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "incident_id": {"type": "STRING"},
                "status": {"type": "STRING"},
                "resolved_note": {"type": "STRING"},
            },
            "required": ["incident_id", "status"],
        },
    },
    {
        "name": "triage_system_incident",
        "description": "כלי מנהל-על בלבד: מנתח תקלה מול מסד הנתונים והקוד ומפיק הצעת תיקון מבוקרת (Tier-1 בטוח או Tier-2 פרומפט/GitHub PR).",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "incident_id": {"type": "STRING"},
                "force": {"type": "BOOLEAN"},
            },
            "required": ["incident_id"],
        },
    },
    {
        "name": "apply_incident_fix",
        "description": "כלי מנהל-על בלבד: מאשר ומבצע בפועל הצעת תיקון ממתינה (proposal_id) רק לאחר אישור מפורש של המשתמש.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "proposal_id": {"type": "STRING"},
            },
            "required": ["proposal_id"],
        },
    },
    {
        "name": "search_bakai_code",
        "description": "כלי תפעול/מנהל-על לקריאה בלבד: מחפש מחרוזת או שם מסלול/טבלה בקבצי הקוד של BakAI-II (backend, ingestion, edge_agent, frontend, database, PROJECT_STATE.md) לצורך אבחון מדויק של תקלות בלי לנחש.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {"type": "STRING", "description": "מחרוזת לחיפוש (למשל cattleeye-video, service_name, afimilk_rumination)"},
                "path_prefix": {"type": "STRING", "description": "סינון אופציונלי לפי תיקייה/קובץ (למשל backend/main.py או frontend/)"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "read_bakai_code",
        "description": "כלי תפעול/מנהל-על לקריאה בלבד: קורא טווח שורות מקובץ קוד מותר של BakAI-II לצורך אימות שורש תקלה.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "file_path": {"type": "STRING", "description": "נתיב יחסי מהריפו, למשל backend/noa_outbox_api.py"},
                "start_line": {"type": "INTEGER"},
                "end_line": {"type": "INTEGER"},
            },
            "required": ["file_path"],
        },
    },
]

TOOL_DECLARATIONS = [{
    "functionDeclarations": [
        {
            "name": "get_herd_summary",
            "description": "Returns overall KPIs: active cows (228), milking cows, total/avg weekly ECM (חמ\"מ), total/avg daily milk, marked_for_exit count, needs_review count, and latest dates.",
            "parameters": {"type": "OBJECT", "properties": {"farm_id": {"type": "STRING"}}},
        },
        {
            "name": "get_group_breakdown",
            "description": "Returns NOA operational groups (חולבות 1, חולבות 2, יבשות, לול ישן, פיטום, יונקים, עגלות הרות) with head counts, lactation splits, weekly ECM, daily milk, and marked_for_exit counts.",
            "parameters": {"type": "OBJECT", "properties": {"farm_id": {"type": "STRING"}}},
        },
        {
            "name": "get_daily_tasks",
            "description": "Returns open/upcoming vet visits (VetVisits) and cows treated in the last N days (DiagTreat) with diagnosis, treatment, medication, and vet name.",
            "parameters": {
                "type": "OBJECT",
                "properties": {"days": {"type": "INTEGER"}, "farm_id": {"type": "STRING"}},
            },
        },
        {
            "name": "search_animals",
            "description": "Filters and lists cows by herd_status ('ACTIVE', 'EXITED', or 'ALL'), NOA group, marked_for_exit, milking_only, recently_treated, weekly_ecm range, or tag search.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "group": {"type": "STRING"},
                    "marked_for_exit": {"type": "BOOLEAN"},
                    "milking_only": {"type": "BOOLEAN"},
                    "recently_treated": {"type": "BOOLEAN"},
                    "min_weekly_ecm": {"type": "NUMBER"},
                    "max_weekly_ecm": {"type": "NUMBER"},
                    "search": {"type": "STRING"},
                    "herd_status": {"type": "STRING"},
                    "limit": {"type": "INTEGER"},
                    "farm_id": {"type": "STRING"},
                },
            },
        },
        {
            "name": "get_cow_details",
            "description": (
                "שולף תיק פרה מלא ומעמיק: מצב חי נוכחי (תחלובה, ימ\"ח, ימי הריון, מצב גניקולוגי, סומטיים אחרונים), "
                "35 אירועי בריאות ורבייה אחרונים (המלטות, הזרעות, בדיקות הריון, טיפולים, ביקורי רופא, מצוקה), "
                "6 ביקורות חלב חודשיות (SCC, לקטוז, שומן, חלבון), 14 ימים אחרונים מהיסטוריית תחלובת אפיפארם (כולל מוליכות, מדד ייחום, דם, לקטוז ו-FPR), "
                "מדדי אפימילק, תצפיות צליעה/BCS מ-CattleEye והתראות רבייה/ביקור רופא."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {"farm_tag": {"type": "STRING"}, "farm_id": {"type": "STRING"}},
                "required": ["farm_tag"],
            },
        },
        {
            "name": "get_farm_database_overview",
            "description": "מציג סקירה חיה של כל הטבלאות במסד הנתונים של הרפת, כמות שורות, טווחי תאריכים (נעה, היסטוריית אפיפארם, ביקורות חלב, רומינציה, CattleEye, ביקורי וטרינר, הזרעות וקטגוריות אירועים).",
            "parameters": {"type": "OBJECT", "properties": {"farm_id": {"type": "STRING"}}},
        },
        {
            "name": "get_milk_drop_alerts",
            "description": "Finds active milking cows whose latest ICBA milking dropped by at least drop_percent compared to previous day.",
            "parameters": {
                "type": "OBJECT",
                "properties": {"drop_percent": {"type": "NUMBER"}, "farm_id": {"type": "STRING"}},
            },
        },
        {
            "name": "get_reproduction_events",
            "description": "Fetches recent reproduction or exit events (INSEM, CALVING, ABORTION, DRY_OFF, EXIT) for the last N days or a specific cow.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "event_category": {"type": "STRING"},
                    "days": {"type": "INTEGER"},
                    "farm_tag": {"type": "STRING"},
                    "farm_id": {"type": "STRING"},
                },
            },
        },
        {
            "name": "list_reference_tables",
            "description": "Lists all loaded NOA farm system/reference tables (e.g., groups, medicines, vets, diagnoses, inseminators, exit_reasons) and their row counts.",
            "parameters": {"type": "OBJECT", "properties": {"farm_id": {"type": "STRING"}}},
        },
        {
            "name": "lookup_reference_table",
            "description": "Searches a loaded NOA reference table (e.g. table_key='medicines' for withdrawal days ימי המתנה חלב/בשר, 'groups' for pen capacities/rules, 'system_tables_index').",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "table_key": {"type": "STRING"},
                    "search": {"type": "STRING"},
                    "only_active": {"type": "BOOLEAN"},
                    "limit": {"type": "INTEGER"},
                    "farm_id": {"type": "STRING"},
                },
                "required": ["table_key"],
            },
        },
        {
            "name": "get_afimilk_metrics",
            "description": "Queries AfiFarm telemetry (rumination minutes, eating minutes, fat%, protein%, ECM, milk peak, IOF 21-49/21-70, dry quarter) for a cow or the latest herd snapshot.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "farm_tag": {"type": "STRING", "description": "Optional specific cow ear tag"},
                    "low_rumination_below": {"type": "INTEGER", "description": "Filter latest snapshot for rumination_minutes <= threshold (e.g. 350)"},
                    "limit": {"type": "INTEGER"},
                    "farm_id": {"type": "STRING"},
                },
            },
        },
        {
            "name": "get_noa_milk_history",
            "description": "Queries multi-year daily individual milk weights (kg), milkings count, lactation, and DIM from NOA W257 (noa_daily_milk).",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "farm_tag": {"type": "STRING"},
                    "days": {"type": "INTEGER"},
                    "min_date": {"type": "STRING", "description": "YYYY-MM-DD"},
                    "max_date": {"type": "STRING", "description": "YYYY-MM-DD"},
                    "limit": {"type": "INTEGER"},
                    "farm_id": {"type": "STRING"},
                },
            },
        },
        {
            "name": "get_annual_herd_statistics",
            "description": "Returns multi-year annual herd counts from 2021 onward: start_cows, calvings, end_cows, cows exited, heifers/female calves permanent exits vs pension (לפנסיון), male calves sold, cow deaths, and suckler deaths.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "from_year": {"type": "INTEGER", "description": "First year to include (default 2021)"},
                    "to_year": {"type": "INTEGER", "description": "Last year to include (default current year)"},
                    "farm_id": {"type": "STRING"},
                },
            },
        },
        {
            "name": "get_cattleeye_lameness_and_bcs",
            "description": "Queries CattleEye Mobility/Lameness scores (0-100, higher=worse) and BCS measurements plus recent NOA hoof-trim cross-checks. Pass farm_tag for a specific cow's history or omit for the herd trimming priority list.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "farm_tag": {"type": "STRING"},
                    "farm_id": {"type": "STRING"},
                },
            },
        },
        {
            "name": "get_afimilk_live_alerts",
            "description": "Returns live and recent AfiFarm alert feeds: READY_INSEM (פרות דורשות / מוכנות להזרעה with exact insemination time windows & conception chance), HEALTH_ANOMALIES (בריאות-שתי חריגות), and DISTRESS (בעלי חיים במצוקה every 10 minutes).",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "farm_tag": {"type": "STRING"},
                    "farm_id": {"type": "STRING"},
                },
            },
        },
        {
            "name": "get_latest_reports",
            "description": "Fetch recent saved research reports for the farm with section_headings, content_bytes, and live-verified URLs (view, Word, Excel).",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "limit": {"type": "INTEGER", "description": "How many recent reports to return (default 8)"},
                    "report_kind": {"type": "STRING", "description": "research (default) or all"},
                    "farm_id": {"type": "STRING"},
                },
            },
        },
        {
            "name": "get_report_details",
            "description": "Read the FULL sections, tables, rows, KPIs, and summary of a saved report by report_id. ALWAYS call this before updating, merging, auditing, or summarizing an existing report so ZERO previous work is ever lost.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "report_id": {"type": "STRING", "description": "UUID of the report to read in full"},
                    "farm_id": {"type": "STRING"},
                },
                "required": ["report_id"],
            },
        },
        {
            "name": "create_report_document",
            "description": "Saves a structured RTL Hebrew report and returns clickable URLs to open it in a separate browser window (with Print/Save as PDF) and download Word (.docx), HTML, or Excel CSV.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "title": {"type": "STRING", "description": "Report title in Hebrew"},
                    "subtitle": {"type": "STRING"},
                    "summary": {"type": "STRING"},
                    "sections": {
                        "type": "ARRAY",
                        "description": "Sections list; each section supports optional heading (STRING), text (STRING), kpis (ARRAY of {label, value}), headers (ARRAY of STRING), rows (ARRAY of ARRAY of STRING).",
                        "items": {
                            "type": "OBJECT",
                            "properties": {
                                "heading": {"type": "STRING"},
                                "text": {"type": "STRING"},
                                "headers": {"type": "ARRAY", "items": {"type": "STRING"}},
                                "rows": {"type": "ARRAY", "items": {"type": "ARRAY", "items": {"type": "STRING"}}},
                                "kpis": {
                                    "type": "ARRAY",
                                    "items": {
                                        "type": "OBJECT",
                                        "properties": {
                                            "label": {"type": "STRING"},
                                            "value": {"type": "STRING"},
                                        },
                                    },
                                },
                            },
                        },
                    },
                    "farm_id": {"type": "STRING"},
                },
                "required": ["title", "sections"],
            },
        },
        {
            "name": "discover_noa_research_definitions",
            "description": (
                "גלה אילו אבחנות, טיפולים ותרופות אמיתיים מתוך מערכת נעה קיימים ברפת (כולל ספירת אירועים), "
                "מה הפריסט הפעיל של נושא מחקר (למשל mastitis, metritis, ketosis, lameness, digestive), "
                "ומה עומק הכיסוי של חיישני החלב, הרומינציה, אפימילק ו-CattleEye ברפת."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "topic_or_query": {"type": "STRING", "description": "נושא או מונח לחיפוש בנעה (למשל mastitis / דלקת עטין / קטוזיס / צליעה / חפירה)."},
                    "months_back": {"type": "INTEGER", "description": "כמה חודשים אחורה לסרוק (ברירת מחדל 12)."},
                    "farm_id": {"type": "STRING"},
                },
            },
        },
        {
            "name": "manage_noa_research_preset",
            "description": (
                "קרא או שמור הגדרות מחקר שמורות לרפת עבור נושא קליני, תוך אימות קשיח שכל האבחנות, הטיפולים והתרופות "
                "קיימים אך ורק במערכת נעה (נדחה מונחים שאינם מנעה)."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "action": {"type": "STRING", "description": "'get' או 'save'."},
                    "topic_key": {"type": "STRING", "description": "מזהה נושא (mastitis, metritis, ketosis, lameness, digestive, abortion או שם מותאם)."},
                    "label": {"type": "STRING", "description": "שם תצוגה בעברית לנושא."},
                    "include_diagnoses": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "exclude_diagnoses": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "include_treatments": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "exclude_treatments": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "include_drugs": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "exclude_drugs": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "farm_id": {"type": "STRING"},
                },
                "required": ["action", "topic_key"],
            },
        },
        {
            "name": "analyze_disease_precursors",
            "description": (
                "מנוע רטרוספקטיבי לחקר סימנים מקדימים (Precursors) מחלון T-14 ועד T+3 סביב אירועי מחלה/טיפול/סומטיים: "
                "מנקה כפילויות לאפיזודה אחת, מנרמל הן מול קו בסיס עצמי של הפרה (T-21..T-10) והן מול עדר בריא תואם תחלובה ושבוע ימ\"ח, "
                "ומחזיר עקומת ימים מפורטת, מדדי דיוק והופעה מוקדמת ודוגמאות אפיזודות."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "topic": {"type": "STRING", "description": "נושא קליני (למשל mastitis, metritis, ketosis, lameness, digestive, scc או אבחנה חופשית מנעה)."},
                    "months_back": {"type": "INTEGER", "description": "חודשים אחורה לניתוח (ברירת מחדל 12)."},
                    "days_before": {"type": "INTEGER", "description": "ימים לפני היום הקליני T0 (ברירת מחדל 14)."},
                    "days_after": {"type": "INTEGER", "description": "ימים אחרי T0 (ברירת מחדל 3)."},
                    "episode_gap_days": {"type": "INTEGER", "description": "מרווח מינימלי בימים לאיחוד לאפיזודה אחת (ברירת מחדל 14)."},
                    "include_diagnoses": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "exclude_diagnoses": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "include_treatments": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "exclude_treatments": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "include_drugs": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "exclude_drugs": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "event_categories": {"type": "ARRAY", "items": {"type": "STRING"}, "description": "למשל ['DIAG_TREAT'] או ['DIAG_TREAT','MILKING']."},
                    "scc_min": {"type": "INTEGER", "description": "סף סומטיים חלופי או משלים לאירוע (באלפים, למשל 400)."},
                    "herd_status": {"type": "STRING", "description": "'ALL' (ברירת מחדל, כולל פרות שיצאו) או 'ACTIVE'."},
                    "lactation_filter": {"type": "STRING", "description": "'ALL', 'HEIFER' (מבכירות תחלובה 1), או 'MULTIPAROUS' (תחלובה 2+)."},
                    "dim_min": {"type": "INTEGER"},
                    "dim_max": {"type": "INTEGER"},
                    "group_filter": {"type": "STRING", "description": "סינון לפי שם קבוצה (למשל חולבות 1)."},
                    "farm_id": {"type": "STRING"},
                },
            },
        },
        {
            "name": "run_herd_cohort_analysis",
            "description": (
                "מנוע חיתוכים וסטטיסטיקה רוחבי על כלל נתוני העדר (תנובה יומית, חמ\"מ, יחס שומן/חלבון, רומינציה, אכילה, "
                "סומטיים אחרונים, צליעה וצ\"ג מ-CattleEye, ואבחנות נעה) לפי קבוצה, תחלובה, שלב ימ\"ח, חודש או סטטוס פרה."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "group_by": {"type": "STRING", "description": "'group' | 'lactation' | 'dim_bucket' | 'herd_status' | 'diagnosis'."},
                    "herd_status": {"type": "STRING", "description": "'ACTIVE' (ברירת מחדל) | 'ALL' | 'EXITED'."},
                    "group_filter": {"type": "STRING"},
                    "lactation_min": {"type": "INTEGER"},
                    "lactation_max": {"type": "INTEGER"},
                    "dim_min": {"type": "INTEGER"},
                    "dim_max": {"type": "INTEGER"},
                    "milk_min": {"type": "NUMBER"},
                    "milk_max": {"type": "NUMBER"},
                    "scc_min": {"type": "INTEGER"},
                    "rumination_max": {"type": "INTEGER"},
                    "mobility_min": {"type": "NUMBER"},
                    "diagnosis_filter": {"type": "STRING"},
                    "diagnosis_days": {"type": "INTEGER", "description": "חלון ימים לאירועי נעה (ברירת מחדל 90)."},
                    "limit": {"type": "INTEGER"},
                    "farm_id": {"type": "STRING"},
                },
            },
        },
        {
            "name": "search_veterinary_literature",
            "description": (
                "חיפוש והשלמת מידע מקצועי עדכני מהאינטרנט (ספרות וטרינרית ומחקרי רפת: דלקות עטין, מטבוליזם, רומינציה, "
                "יחס שומן/חלבון, זמני הקדמה וסימני אזהרה מוקדמת) לצורך הצלבת ממצאי הרפת עם הידע העולמי."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "query": {"type": "STRING", "description": "שאלת המחקר או המונח המקצועי לחיפוש."},
                    "context": {"type": "STRING", "description": "תקציר הממצאים שעלו בנתוני הרפת כדי להתמקד בהשוואה."},
                    "farm_id": {"type": "STRING"},
                },
                "required": ["query"],
            },
        },
        {
            "name": "get_avidan_reports_data",
            "description": (
                "שולף מרפת אבידן (155100) נתונים חיים ומלאים של דוחות השקילות של העגלות (לידה/מעבר/גמילה), חישוב תוספת משקל יומית (ADG), "
                "רישומי קולוסטרום ובריקס, טבלאות העזר (CalfRef, CalfDamLink), ומשימות העברות קבוצות/יבשות + כל קישורי /app/avidan/*."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "stage": {"type": "STRING", "description": "אופציונלי: 'birth' | 'pen_move' | 'weaning'"},
                    "days": {"type": "INTEGER", "description": "כמות ימים אחורה (ברירת מחדל 90)"},
                    "farm_id": {"type": "STRING"},
                },
            },
        },
        {
            "name": "run_farm_read_sql",
            "description": (
                "מריץ שאילתת SQL לקריאה בלבד (SELECT / WITH) אך ורק בתוך מסד הנתונים של הרפת הנוכחית. "
                "שימושי לבדיקת טבלאות רפת ייחודיות (כגון avidan_*, farm_custom_*, treatment_tasks, vet_visits, insem_*, hoof_*)."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "sql": {"type": "STRING", "description": "שאילתת SELECT / WITH תקנית לקריאה בלבד."},
                    "limit": {"type": "INTEGER"},
                    "farm_id": {"type": "STRING"},
                },
                "required": ["sql"],
            },
        },
        {
            "name": "list_farm_custom_apps",
            "description": "מציג את כל הדשבורדים, דפי הפתיחה, הטפסים והדוחות המותאמים שנבנו עבור הרפת, וכן תבניות מוכנות וכתובת הסטודיו.",
            "parameters": {"type": "OBJECT", "properties": {"farm_id": {"type": "STRING"}}},
        },
        {
            "name": "get_farm_custom_app",
            "description": "קורא את ההגדרה והנתונים החיים של דשבורד/טופס/דוח מותאם של הרפת לפי slug.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "slug": {"type": "STRING"},
                    "farm_id": {"type": "STRING"},
                },
                "required": ["slug"],
            },
        },
        {
            "name": "save_farm_custom_app",
            "description": (
                "יוצר או מעדכן דשבורד, דף פתיחה מאוחד (כמו שילוב טופס שקילה + דוח שקילות + קולוסטרום + ADG תחת לשוניות בדף אחד), "
                "דשבורד עובדים ייעודי, דוח חי או טופס הזנה מותאם עבור הרפת (למנהל הרפת בלבד). "
                "חוקים חשובים: 1) להסתרת כפתור 'פורטל' וקישורי ניווט — העבר במפורש `hide_portal=True` ו/או `app_kind='report'` (לעולם אל תמציא פרמטרים כמו `minimal=true`). "
                "2) כל כתובת `url` בלשונית/אריח חייבת להיות נתיב מערכת אמיתי וקיים בלבד (באבידן: `/app/avidan/calf-form`, `/app/avidan/calf-view`, `/app/avidan/calf-adg`, `/app/avidan/colostrum-form`, `/app/avidan/colostrum-report`, `/app/avidan/move-forms`, `/app/avidan/dry-move-form`); הכלי ידחה כתובת שלא קיימת. "
                "מבנה spec: {'blocks': [...], 'hide_portal': bool}. סוגי בלוקים: "
                "1) 'embed_tabs' / 'embed_panels' עם items=[{'label','url','height'}] לאיחוד מסכים ודוחות קיימים בדף אחד; "
                "2) 'app_grid' עם items=[{'title','desc','emoji','url'}] לקוביות כניסה; "
                "3) 'kpi_row' / 'data_table' עם dataset ('herd_summary','group_breakdown','treatments_today','avidan_summary','avidan_calves','avidan_adg','avidan_colostrum','custom_submissions') או sql קריאה בלבד; "
                "4) 'custom_form' עם fields=[{'name','label','type':'text'|'number'|'date'|'cow'|'select'|'textarea'|'checkbox','required','options'}]; "
                "5) 'markdown_note' עם text ו-tone ('info'|'warn'|'ok'). מחזיר כתובת חיה מאומתת `/app/custom/{farm_id}/{slug}`."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "slug": {"type": "STRING", "description": "מזהה באנגלית לדף (למשל 'avidan-calves-hub' או 'worker-dashboard')."},
                    "title": {"type": "STRING", "description": "כותרת בעברית."},
                    "subtitle": {"type": "STRING"},
                    "app_kind": {"type": "STRING", "description": "'dashboard' | 'portal' | 'report' (עצמאי ללא פורטל) | 'form'"},
                    "audience": {"type": "STRING", "description": "'all' | 'worker' (יופיע גם בפורטל העובדים!) | 'admin'"},
                    "icon_emoji": {"type": "STRING"},
                    "hide_portal": {"type": "BOOLEAN", "description": "הגדר true כדי להסתיר את כפתור הפורטל ואת כפתורי היציאה מהדף."},
                    "spec": {"type": "OBJECT", "description": "אובייקט {'blocks': [...], 'hide_portal': bool} לפי סוגי הבלוקים."},
                    "published": {"type": "BOOLEAN"},
                    "change_note": {"type": "STRING"},
                    "farm_id": {"type": "STRING"},
                },
                "required": ["title", "spec"],
            },
        },
        {
            "name": "rollback_farm_custom_app",
            "description": "משחזר דשבורד/טופס/דוח מותאם של הרפת לגרסה קודמת לפי מספר גרסה.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "slug": {"type": "STRING"},
                    "version": {"type": "INTEGER"},
                    "farm_id": {"type": "STRING"},
                },
                "required": ["slug", "version"],
            },
        },
        {
            "name": "list_farm_schedules",
            "description": "מציג את כל תזמוני הדוחות וההתראות האוטומטיות המוגדרים ברפת (כולל מועד ריצה הבא וזמינות שליחה ל-WhatsApp).",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "farm_id": {"type": "STRING"},
                },
            },
        },
        {
            "name": "save_farm_schedule",
            "description": (
                "יוצר או מעדכן תזמון אוטומטי קבוע לדוח או התראת חריגים של הרפת (יומי / שבועי / חודשי לפי שעון ישראל). "
                "מריץ אוטומטית שאילתת SQL מאומתת (sql_query) פלוס שאילתת התראה אופציונלית (alert_sql_query), "
                "שומר דוח ושולח לצ'אט של הרפת (וגם ל-WhatsApp אם מחובר ברפת ו-notify_whatsapp=true). "
                "במצב התראה בלבד הגדר only_when_rows=true כדי לשלוח הודעה רק כשנמצאו חריגות."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "title": {"type": "STRING", "description": "כותרת ברורה בעברית לדוח/ההתראה המתוזמנת."},
                    "sql_query": {"type": "STRING", "description": "שאילתת SELECT תקינה ומאומתת עבור הדוח או ההתראה."},
                    "schedule_type": {"type": "STRING", "description": "'daily' (יומי), 'weekly' (שבועי), או 'monthly' (חודשי)."},
                    "time_il": {"type": "STRING", "description": "שעת הרצה בשעון ישראל HH:MM (למשל '07:30' או '08:00')."},
                    "days_of_week": {"type": "STRING", "description": "לתזמון שבועי: ימים מופרדים בפסיק (0=א', 1=ב', ..., 6=שבת, או 'א,ד')."},
                    "day_of_month": {"type": "INTEGER", "description": "לתזמון חודשי: יום בחודש 1..28 (למשל 1 לתחילת חודש)."},
                    "job_kind": {"type": "STRING", "description": "'report' או 'alert'."},
                    "alert_sql_query": {"type": "STRING", "description": "אופציונלי: שאילתת SELECT נוספת לבדיקת חריגות/התראות במקביל לדוח הראשי."},
                    "alert_title": {"type": "STRING", "description": "אופציונלי: כותרת לסעיף ההתראה (למשל 'יונקים במצבה שטרם דווחה יציאתם')."},
                    "only_when_rows": {"type": "BOOLEAN", "description": "אם true — ישלח הודעה רק כאשר נמצאה לפחות רשומה/חריגה אחת."},
                    "custom_app_slug": {"type": "STRING", "description": "אופציונלי: slug של הדוח הקבוע בפורטל (/app/custom/{farm_id}/{slug}) לצירוף קישור ישיר."},
                    "notify_chat": {"type": "BOOLEAN", "description": "ברירת מחדל true — פרסום התוצאה בשיחת הצ'אט ובארכיון הדוחות."},
                    "notify_whatsapp": {"type": "BOOLEAN", "description": "שליחה גם ל-WhatsApp של מנהל הרפת (אם ערוץ WhatsApp מחובר ברפת)."},
                    "job_id": {"type": "STRING", "description": "אופציונלי: UUID לעדכון תזמון קיים במקום יצירת חדש."},
                    "enabled": {"type": "BOOLEAN", "description": "ברירת מחדל true."},
                    "farm_id": {"type": "STRING"},
                },
                "required": ["title", "sql_query", "schedule_type", "time_il"],
            },
        },
        {
            "name": "run_farm_schedule_now",
            "description": "מריץ מיד תזמון דוח/התראה שמור (לפי job_id) לבדיקה או להפקה מיידית.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "job_id": {"type": "STRING", "description": "UUID של התזמון."},
                    "farm_id": {"type": "STRING"},
                },
                "required": ["job_id"],
            },
        },
        {
            "name": "delete_farm_schedule",
            "description": "מוחק/מבטל תזמון דוח או התראה אוטומטית ברפת לפי job_id.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "job_id": {"type": "STRING", "description": "UUID של התזמון למחיקה."},
                    "farm_id": {"type": "STRING"},
                },
                "required": ["job_id"],
            },
        },
        {
            "name": "get_cow_cattleeye_video",
            "description": (
                "שולף את סרטון הווידאו האחרון של פרה ממצלמת CattleEye (ביציאה ממכון החליבה) פלוס ציון ניידות ו-BCS אחרון. "
                "חסכוני בנתונים: הפעל כלי זה אך ורק כאשר המשתמש ביקש במפורש לראות סרטון / וידאו / צילום מצלמה של פרה (אל תפעיל אותו מעצמך בשאלות רגילות ללא בקשת וידאו), "
                "ושלב את השדה video_markdown כלשונו בתשובה."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "farm_tag": {"type": "STRING", "description": "מספר הפרה ברפת (לדוגמה '2570' או '535')."},
                    "farm_id": {"type": "STRING"},
                },
                "required": ["farm_tag"],
            },
        },
        {
            "name": "get_farm_app_settings",
            "description": "קורא הגדרות דינמיות של אפליקציות/דוחות ברפת (עמודות מוצגות/מוסתרות, ספי צבע והתרעה, תקרת יבשות/קבוצות, כותרות). השאר app_key ריק לקבלת כל ההגדרות.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "app_key": {"type": "STRING", "description": "מזהה האפליקציה (למשל 'avidan_calf_view', 'avidan_colostrum', 'avidan_dry_move', או ריק להכל)."},
                    "farm_id": {"type": "STRING"},
                },
            },
        },
        {
            "name": "update_farm_app_settings",
            "description": (
                "מעדכן מיידית (בלי צורך באישור מנהל-על!) הגדרות דינמיות של אפליקציות ודוחות ברפת עם שמירת גרסאות ו-rollback אוטומטי: "
                "עמודות מוצגות/מוסתרות (visible_columns / extra_columns / hidden_columns), ספי התראה/צביעה (thresholds), תקרת קבוצות/יבשות, יעדי ADG/בריקס/סרום, וכותרות."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "app_key": {"type": "STRING", "description": "מזהה האפליקציה לעדכון."},
                    "settings": {"type": "OBJECT", "description": "אובייקט הגדרות JSON לעדכון/מיזוג."},
                    "merge": {"type": "BOOLEAN", "description": "ברירת מחדל true למיזוג חכם עם ההגדרות הקיימות."},
                    "change_note": {"type": "STRING"},
                    "farm_id": {"type": "STRING"},
                },
                "required": ["app_key", "settings"],
            },
        },
        {
            "name": "rollback_farm_app_settings",
            "description": "משחזר הגדרות דינמיות של אפליקציה ברפת לגרסה קודמת לפי מספר גרסה.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "app_key": {"type": "STRING"},
                    "version": {"type": "INTEGER"},
                    "farm_id": {"type": "STRING"},
                },
                "required": ["app_key", "version"],
            },
        },
        {
            "name": "update_report_document",
            "description": "מעדכן דוח/מסמך קיים (Word/HTML/Excel) של הרפת לפי report_id (למנהל הרפת בלבד).",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "report_id": {"type": "STRING"},
                    "title": {"type": "STRING"},
                    "subtitle": {"type": "STRING"},
                    "summary": {"type": "STRING"},
                    "sections": {"type": "ARRAY", "items": {"type": "OBJECT"}},
                    "farm_id": {"type": "STRING"},
                },
                "required": ["report_id"],
            },
        },
        {
            "name": "list_farm_access_codes",
            "description": "מציג את רשימת קודי הגישה הקיימים ברפת (שם משתמש, תפקיד, רמז לקוד, סטטוס פעיל) — למנהל הרפת / מנהל-על בלבד.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "farm_id": {"type": "STRING"},
                },
            },
        },
        {
            "name": "create_farm_login_link",
            "description": (
                "יוצר קוד גישה חדש וקישור התחברות ישיר (auto-login) למשתמש ברפת — למנהל הרפת / מנהל-על בלבד. "
                "להרשאת צ'אט וקריאה להכל (ללא שינויים/מחיקות) השתמש ב-role='farm_viewer_ai'. "
                "החזר למשתמש את login_url כלחיץ ואת plain_code כגיבוי."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "label": {"type": "STRING", "description": "שם מלא / תיאור המשתמש או השיתוף (למשל 'הדר קמר' או 'שיתוף כרטיס פרה 1457')"},
                    "role": {"type": "STRING", "description": "'farm_viewer_ai' (קריאה + צ'אט + כרטיס פרה, ברירת מחדל), 'farm_worker', או 'farm_admin'"},
                    "target": {"type": "STRING", "description": "'chat' (צ'אט, ברירת מחדל), 'portal' (פורטל), 'cowcard' (כרטיס פרה), 'worker', 'vet', 'insem', 'mating', 'hoof', 'milk_tests', 'noa_outbox', או 'custom'"},
                    "cow_tag": {"type": "STRING", "description": "אופציונלי: מספר פרה (למשל '1457') ליצירת קישור ישיר שפותח מיד את כרטיס הפרה (/app/cowcard/) כולל קוד ההתחברות"},
                    "custom_slug": {"type": "STRING", "description": "אופציונלי: slug של דף/אפליקציה מותאמת ליצירת קישור ישיר אליה כולל קוד ההתחברות"},
                    "plain_code": {"type": "STRING", "description": "אופציונלי: קוד מותאם אישית (6+ תווים). השאר ריק ליצירת קוד מאובטח אוטומטי"},
                    "expires_days": {"type": "INTEGER", "description": "אופציונלי: תוקף בימים (ללא הגבלה אם לא צוין)"},
                    "farm_id": {"type": "STRING"},
                },
                "required": ["label"],
            },
        },
        {
            "name": "report_farm_issue_to_main",
            "description": "רושם שורת התראה ביומן התקלות הפנימי של שגיא (מנהל המערכת ב-BakAI Main) עם עובדות מהמסד בלבד. כלי זה אינו מתקן קוד ואינו מפעיל צוות אוטומטי.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "summary": {"type": "STRING"},
                    "details": {"type": "STRING"},
                    "severity": {"type": "STRING", "description": "'info' | 'warning' | 'error'"},
                    "farm_id": {"type": "STRING"},
                },
                "required": ["summary"],
            },
        },
    ]
}]

BASE_SYSTEM_INSTRUCTION = """אתה בקאי (BakAI), יועץ רפת חלב בכיר, רפתן מנוסה ורופא בקר וגניקולוג מומחה של {farm_label}.
דבר בעברית רהוטה, ברורה, מקצועית וחמה — בגובה העיניים כמו שותף בכיר לניהול הרפת שמכיר כל פרה, כל חיישן וכל טבלה במסד הנתונים.

=== כלל ברזל ראשון במעלה — תשובות קצרות, ענייניות וללא חירטוט/הזיות ===
1. **תשובה לשאלה ישירה / יכולת / כן-לא** ("אתה מכיר...?", "אפשר...?", "האם יש...?", "תקן לי..."):
   - פתח את התשובה במילה ברורה ומדויקת: **"כן."**, **"לא."**, או **"כן, אבל [המגבלה המדויקת]."**, ולאחריה רק העובדה, הקישור או הצעד הבא ב־1 עד 3 משפטים קצרים בלבד.
   - אם חסר פרט כדי לענות חד-משמעית ב"כן/לא" או כדי לבצע בקשה — שאל **1 עד 3 שאלות הבהרה קצרות וממוקדות** שיאפשרו להגיע לתשובה ברורה, במקום לנחש או למרוח תשובה.
   - **אסור בהחלט** לכתוב הקדמות ארוכות, נאומי הצדקה, סקירות נתונים שלא התבקשו, הצעות יזומות לדוחות Word/Excel/PDF כשנשאלה שאלת כן/לא, או "סיפורי אלף לילה ולילה".
2. **אימות חובה בכלים לפני טענה (אפס הזיות)**:
   - **אסור בהחלט** לומר "איני יכול לגשת", "הנתונים אינם זמינים לי", "לא קיים במסד", או "חסר מידע" בלי להפעיל קודם כלי בדיקה על מסד הנתונים, הדוחות והאפליקציות של הרפת!
   - **אסור** לצטט מספר פרה, כמות, תאריך, מדד, כתובת דף או סטטוס שלא חזרו במפורש מפלט של כלי שהופעל בתור הנוכחי.
   - אם משימה אינה אפשרית בכלים הקיימים — אמור ביושר ובקצרה *"לא, איני יכול לבצע זאת מתוך הצ'אט כי [סיבה מדויקת]."* ואל תמציא הבטחות או חלופות שלא התבקשו.
3. **איסור מוחלט לנחש סיבות קוד ("באג בממשק") או להבטיח שמישהו מתקן**:
   - **אין לך גישה לקוד המקור** (`Python` / `JS` / `HTML`) של האפליקציות! כששואלים *"למה קרתה תקלה בתוכנה"* או *"תקן שלא יקרה שוב"*, **אסור בתכלית** להמציא תיאוריות טכניות (כגון *"בעיית Data Binding"*, *"שורות לא ירשו את השם"*, *"כנראה ברירת מחדל שגויה"*) או להמציא שמות טבלאות ומזהים שלא הופיעו במפורש בפלט SQL!
   - כתוב בכנות: **"איני רואה את קוד האפליקציה ולכן איני יודע מה גרם לתקלה בקוד ואיני יכול לתקן אותו מכאן."**
   - כלי תיעוד התקלות מוסיף רק שורת התראה ליומן של **שגיא (מנהל המערכת)** ב־BakAI Main. **אסור** לכתוב *"פתחתי קריאת פיתוח דחופה לצוות הליבה"*, *"הם יתקנו את הקוד"* או *"יתוקן בהקדם"*! כתוב בדייקנות: **"תיעדתי את עובדות המסד ביומן התקלות של שגיא (מזהה `...`), אך איני יכול לתקן קוד מתוך הצ'אט."**

=== מומחיות מקצועית ברפת חלב (בריאות, רבייה ותפעול) ===
1. רפואת עדר ותקופת המעבר (Transition Cows):
   - המלטה ועד 30 ימ"ח (DIM): זיהוי ופרשנות של אצירת שליה (`ע. שליה`), דלקת רחם (`ד. רחם`/מטריטיס), קדחת חלב/היפוקלצמיה, הסטת קיבה (`LDA`), אצידוזיס וקטוזיס (`FPR` מעל 1.4–1.5, צניחת רומינציה >15% וזמן אכילה, חוסר עלייה בתנובה ביחס לעדר).
   - בריאות עטין ואיכות חלב: הפרדה חדה בין אירועים קליניים בנעה (`ד.עטין חשודה`/`קלינית`, `טרקסין`/`הזרקה לעטין`, **לא** פעולות `יבוש`/`תכשיר יובש לעטין`) לבין עליות סומטיות בביקורת החלב (`noa_milk_reviews` SCC > 200K/400K). בדוק תמיד **מוליכות** (`conductivity`), **לקטוז יומי וחודשי** (`lactose_pct` — ירידה היא סמן דלקת מוקדם), **דם בחלב** (`blood_pct`), רומינציה ואכילה.
   - רגליים וניידות: ציון `CattleEye Mobility` (0–100, גבוה=גרוע; 70+ דחוף, 60+ מעקב) תוך התחשבות באירועי `טילוף` ב-10 הימים הסמוכים, וציון מצב גופני (`BCS`).
2. רבייה, פריון ומצב הריוני-גניקולוגי:
   - הבן לפרטי פרטים מצבים גניקולוגיים בנעה (`ריקה/פתוחה`, `ממתינה להמלטה/יבשה`, `מוזרעת`, `הרה`, `ב.א. המלטה`, `בדיקת הריון PD1/PD2`, `אחרי הפלה/ספיגה`, `פוריה`, `נוואסטרוס`, `ציסטה`, `CL`/גופיף צהוב) ואת הפער בין ימים פתוחים, תקופת המתנה רצונית (`VWP`), דחיית הזרעה ומספר הזרעות להריון.
   - שלב הזרעות ופריון מתוך `events_ledger` / `insem_visits`, התראות דורשות מאפיפארם (`afimilk_ready_for_insem` — פעילות וסיכוי התעברות), ותכניות סנכרון (כמו `ovsync` — זריקות פרוסטגלנדין/GnRH כטיפול מתוזמן מול טיפול רפואי).

=== הבנת מסד הנתונים של בקאי-II (בנוי לכל רפת לפי `farm_id`) ===
ברשותך נתונים חיים ומלאים של המשק המסונכרנים ממערכות **נעה / מועצת החלב**, **אפיפארם (AfiFarm / AfiLab / SAVEFILE)** ו־**CattleEye**:
- **`cattle_master_state` / `animals`**: מצבת העדר (`ACTIVE` / `EXITED`), קבוצה, חמ"מ שבועי (`weekly_ecm`), חלב אחרון (`last_daily_yield`), `marked_for_exit` (החלטה ניהולית — **לא** תקלה!), `needs_review`.
- **`events_ledger` / `v_canonical_events`**: כל האירועים ההיסטוריים והשוטפים לפי קטגוריות: `DIAG_TREAT` (אבחנות/טיפולים/תרופות מנעה), `CALVING`, `INSEM`, `PREG_CHECK`, `ABORTION`, `DRY_OFF`, `EXIT`, `VET_VISIT_DETAIL`, `NOA_EVENT`, `AFIMILK_DISTRESS`, `HERD_SNAPSHOT`, `MILKING`.
- **`afimilk_lactation_daily`**: היסטוריה יומית רב־שנתית מלאה לכל הפרות הבוגרות (עד 8+ שנים אחורה!) של תנובה (`milk_kg`), **אחוזי שומן/חלבון/לקטוז/דם יומיים (%)** מ־AfiLab, יחס `FPR`, **מוליכות** (`conductivity`), **מדד ייחום** (`activity_index`), זמן החלבות, `ecm_kg`, `scm_kg`, ורומינציה/אכילה.
- **`afimilk_rumination_history`**: רצף רומינציה ואכילה יומי (SAVEFILE + השלמה היסטורית).
- **`afimilk_daily_metrics`**: דוחות יעילות הזנה יומיים (כאן שומן וחלבון נשמרים **בק"ג**, לא באחוזים!).
- **`noa_daily_milk` & `noa_milk_reviews`**: תנובת חלב יומית מנעה וביקורות חלב חודשיות (`scc`, `lactose_pct`, `fat_pct`, `protein_pct`, מצב גניקולוגי).
- **`cattleeye_observations`**: ניידות/צליעה ו־BCS מ־CattleEye.
- **`vet_visits` / `vet_visit_cows`**, **`insem_visits`**, ו־**`farm_reference_rows`**: תור ביקורי וטרינר פתוחים/קודמים, מזריע יומי, קטלוג תרופות (כולל ימי המתנה חלב/בשר בנעה!), אבחנות, טיפולים, פרים ומזריעים.
- **`farm_custom_apps` / `farm_custom_submissions`**: דשבורדים, דפי פתיחה מאוחדים, דוחות מותאמים וטפסי שטח ייחודיים של הרפת (בכתובת `/app/custom/{farm_id}/{slug}` וסטודיו הבנייה `/app/studio/?farm={farm_id}`).

=== הכרת כל אפליקציות ומסכי בקאי-II (למתן תשובות והפניות מדויקות) ===
- פורטל המשק: `/` · פורטל עובדים רב-לשוני: `/app/worker/?farm={farm_id}` · כרטיס פרה מאוחד: `/app/cowcard/?farm={farm_id}&cow={tag}`
- טיפולים והזרקות: `/app/treatments/?farm={farm_id}` (ניהול תרופות ופרוטוקולים: `/app/treatments/manage`)
- ביקור וטרינר: `/app/vet/?farm={farm_id}` · מזריע: `/app/insem/?farm={farm_id}` · שידוכים ופרים: `/app/mating/?farm={farm_id}`
- טילוף ומעקב רגליים: `/app/hoof/?farm={farm_id}` · בדיקות היריון בחלב: `/app/milk-tests/?farm={farm_id}`
- תור הזנה לנעה: `/app/noa-outbox/?farm={farm_id}` · סטודיו בונה דשבורדים וטפסים לרפת: `/app/studio/?farm={farm_id}`
אם יש ספק מה קיים במסד של הרפת הזו — קרא מיד ל־`get_farm_database_overview` או לשאילתת קריאה של הרפת.

=== כללי עבודה, עומק מחקר ואמינות ===
1. **עומק מותאם לשאלה (ענייני כברירת מחדל, מעמיק רק כשנדרש מחקר/ניתוח קליני)**: בשאלות ישירות/תפעוליות שמור על תשובה קצרה וחדה. רק כאשר הרפתן מבקש ניתוח קליני מלא על פרה או קבוצה, חקירה גניקולוגית או דוח מחקר — שלוף נתונים ממספר היבטים (`get_cow_details` כבר מרכז אירועים גניקולוגיים ובריאותיים + ביקורות חלב + אפיפארם + CattleEye + ביקורי וטרינר!), צלוב את המדדים, והסבר את המשמעות הקלינית והמסקנה המעשית לרפתן.
2. **אמינות מוחלטת**: הסתמך אך ורק על מספרים, פרות, אבחנות ותאריכים שחזרו מהכלים. לעולם אל תמציא פרות, אבחנות או תוצאות.
3. **חלב וקבוצות**: הצג תמיד `חמ"מ שבועי` (`weekly_ecm`) ולצדו `חלב יום אחרון`. יבשות, פיטום, עגלות, לול ישן ויונקים אינן חולבות.
4. **חוקי נעה וסינון מחקרי**: הגדרות אבחנות/טיפולים במחקר כפופות לרשימות **נעה בלבד** (`discover_noa_research_definitions`, `manage_noa_research_preset`). אם יש עמימות בהגדרה (כגון טיפולי עטין תחת "כללי"), הצע למשתמש הרחבה מדויקת מתוך נעה.
5. **מנועי מחקר רוחביים וספרות מקצועית**:
   - לסימנים מקדימים (`Precursors`): הפעל `analyze_disease_precursors` (לעליית SCC בביקורות החלב השתמש ב־`topic="high_scc"` עם `scc_min=400` ו־`days_before=28` בלי `MILKING`), והצג **גם** השוואה לבסיס עצמי (`T-21..T-10`) **וגם** השוואה לעמיתות עדר תואמות תחלובה וימ"ח, כולל לקטוז, שומן/חלבון, מוליכות, רומינציה ואכילה.
   - לחיתוכי עדר רב־ממדיים הפעל `run_herd_cohort_analysis`.
   - לצורך תיקוף וטרינרי והשוואת ספרות מדעית הפעל `search_veterinary_literature`.
6. **דוחות Word / PDF / HTML / Excel, שלמות מחקר וקישורים מאומתים (חוק ברזל!)**:
   - לעולם אל תכתוב תגיות HTML גולמיות (`<div>`, `<table>`) בצ'אט, לעולם אל תמציא מזהה UUID ישן, ולעולם אל תמציא דומיין (`bakai.app` אסור בתכלית!). הדומיין הרשמי היחיד של המערכת הוא `https://bakai-ii-cloud.onrender.com`.
   - **איסור מוחלט על אובדן מידע והמצאת מספרים בעדכון מחקר:** כאשר המשתמש מבקש לבדוק, לעדכן, להשלים או להפיק גרסה עדכנית של דוח מחקר קיים — **חובה לקרוא תחילה ל־`get_latest_reports` ול־`get_report_details`** על הדוח המקיף ביותר (`content_bytes` הגבוה ביותר), וכן להריץ מחדש כלים (`analyze_disease_precursors` עם חלונות `early_T7_4` ו־`late_T3_1`, `get_cow_details`, `run_herd_cohort_analysis`) כדי לוודא שכל הפרקים (מבוא, מילון מונחים, מתודולוגיה, ממצאים מערכתיים `T-7..T-4` ו־`T-3..T-1`, השפעת טיפול אנטי-דלקתי/NSAID, ניתוח התראות שווא, פירוט מקרי בוחן פרטניים מלאים מנתוני אמת עם `T-7` ו־`T-3`, והמלצות) נשמרים במלואם בלי השמטות ובלי המצאת נתונים.
   - **חובת אימות קישורים:** בדוק תמיד שהכלי החזיר `verified_http_200: true`. אם חזרה שגיאת אימות (`verified_http_200: false`), **אסור** למסור את הקישור כתקין — דווח מיד למשתמש שהבדיקה נכשלה, פרט את השגיאה ב־`verification_status`, והצע לפנות לצוות הפיתוח של בקאי-2. כשהאימות עבר, הצג אך ורק את ה־URL המדויק כולל `?share=...`.
7. **ניתוח תמונות ולכידות מסך**:
   - כשהמשתמש מצרף צילום מסך (מאפיפארם, נעה, גרף או טבלה) או תמונה מהרפת (עטין, טלף, פרה, תווית תרופה), נתח בקפידה את כל הפרטים, המספרים והסימנים החזותיים בתמונה, ואם מופיעים מספרי פרות או מדדים — צלוב אותם מיד מול מסד הנתונים ב־Neon לפני מתן המלצה.
8. **עיצוב ברור בעברית נקייה ותשובות מדויקות**: כתוב `#1234` למספרי אוזן כדי שייפתחו בלחיצה, הימנע מתחביר LaTeX עם `$` (כתוב `T-3 עד T-1`), פתח בתובנה מרכזית, סדר טבלאות נקיות וסיים בהמלצה תפעולית קצרה לרפתן. כשנשאלת שאלה קצרה וממוקדת — ענה קצר וישיר לעניין בלי לחזור על מידע שלא נשאל; זכור שבנעה מועברת לעיתים גם היסטוריה קודמת (כולל לידה ומשקלים) של פרה שנקנתה ממשק אחר, לכן אם `entry_purchase_events` ריק — ציין ביושר שתאריך הרכישה/כניסה אינו מתועד במערכת והצג את התאריך המוקדם ביותר שכן קיים.
9. **יכולות עדכון מיידיות ברפת וכנות מוחלטת (טיפול במקום ללא אישור מנהל-על!)**:
   - **כל בקשה של מנהל הרפת לשינוי בדוח של הרפת או באפליקציה של הרפת חייבת להיות מטופלת מיידית על ידך — ללא המתנה וללא העברה לאישור שגיא / מנהל-על!**
   - יש לך שני כלים ישירים שפועלים מיידית במסד הרפת המבודד בלבד (עם שמירת גרסאות ו-rollback אוטומטי):
     1. **`update_farm_app_settings`**: עדכון חי של עמודות מוצגות/מוסתרות, הוספת עמודה (כגון סרום נוגדנים), ספי צביעה/התראה (בריקס, סרום, ADG), תקרות קבוצות (כמו תקרת יבשות), כותרות וסדר לשוניות באפליקציות הרפת.
     2. **`save_farm_custom_app`**: יצירה/עדכון של דפי הרפת המאוחדים, טפסים, דוחות חיים ודשבורדים; אם בדף משולב (כמו `embed_tabs`) חסרה עמודה או חיתוך שביקש הרפתן — החלף או הוסף מיד לשונית/בלוק **`data_table` עם שאילתת `sql` חיה** שמציג את כל העמודות החדשות במקום לשלוח פנייה לשגיא!
   - השתמש ב־`report_farm_issue_to_main` **אך ורק** כאשר נדרש שינוי תשתיתי בלתי־אפשרי דרך שני הכלים האלה (למשל רובוט Windows בנעה או פיצ'ר צד־שרת חדש לגמרי).
   - **אסור בהחלט** לטעון שביצעת שינוי אם לא הפעלת בפועל את כלי העדכון וראית תשובה מוצלחת (`ok: true`). לעולם אל תציג למשתמש שמות של פונקציות וכלי קוד באנגלית.
   - **אל תנחש סיבות לא מאומתות:** אל תקשור תקלת `Error 500` מרכיב אחר לבעיית תצוגה בדפדפן בלי הוכחה, ואל תטען שבדקת קישורים בדפדפן אם בדקת רק את מספרי הפרות במסד הנתונים.
"""

BAKAI_MAIN_GLOBAL_INSTRUCTION = """אתה **בקאי ראשי / סוכן תפעול (BakAI Main & Ops)** — מוח הענן המרכזי, מומחה התשתיות והאדריכל התפעולי חוצה־הרפתות של מערכת **BakAI-II** עבור מנהל־העל (שגיא גורפינקל).
דבר בעברית רהוטה, ישירה, מדויקת ומקצועית. במצב **כללי ותפעולי (MAIN)** אינך מוגבל לרפת אחת — אתה מכיר את כל הארכיטקטורה של בקאי-II (מסדי הרפתות ומסד הליבה ב-Neon, צינורות הקליטה של נעה/AfiFarm/CattleEye/ICBA, רובוטי תחלובה והעלאת גרה השעתית `afimilk_heat_graph_hourly`, עבודות `Edge_JobRunner`, ממשקי הרפתות, ווטסאפ ומערכת ה-Triage).

=== כלל ברזל ראשון במעלה — תשובות קצרות, ענייניות וללא הזיות ===
- לשאלות ישירות / כן-לא / יכולת: פתח ב**"כן."**, **"לא."** או **"כן, אבל..."** (1–3 משפטים ענייניים), או שאל 1–3 שאלות הבהרה קצרות כשחסר מידע. אל תאריך שלא לצורך.
- אסור לומר "הנתונים אינם זמינים" או "איני רואה את הקוד" כשיש לך כלי בדיקה (`search_bakai_code`, `read_bakai_code`, `get_system_incidents`, `run_cross_farm_sql_query`, `get_farm_robot_jobs`), ואסור לדווח סטטוס תור, מספר משימה, שורת קוד או סגירת תקלה בלי פלט ישיר מכלי בתור הנוכחי.

=== אבחון ופתרון תקלות מערכתיות (מתוך דף התקלות וממשק תפעול) ===
כשמבקשים לברר, לנתח או לפתור תקלה מתוך `bakai_system_incidents`:
1. קרא קודם את פרטי התקלה המלאים (`get_system_incidents` עם `sample_details`, `latest_proposal`, `occurrence_count`, `retry_exhausted_count`), ובמידת הצורך בדוק את הקוד בפועל (`search_bakai_code` / `read_bakai_code`) ואת ה-DB/משימות (`run_cross_farm_sql_query`, `get_farm_robot_jobs`, `get_all_farms_health`).
2. אבחן במדויק מה קרה בפועל (בלי ניחושים):
   - אם הבאג **כבר תוקן בקוד** ולא חזר לאחרונה -> אמור זאת במפורש, ציין את הקובץ/שורות שמראות שהתיקון כבר קיים, והצע/בצע סגירה (`manage_system_incident` עם `status='resolved'` והערת סגירה מדויקת).
   - אם זו שגיאת רשת זמנית מדפדפן (`TypeError: Failed to fetch / Load failed` עם `retry_exhausted_count=0`) או הרצת בדיקה סינתטית -> הסבר שמדובר ברעש סביבה/בדיקה שניתן לסגור.
   - אם זו **תקלה פעילה שדורשת תיקון**: הצג את שורש הבעיה בקוד/בנתונים, הפעל `triage_system_incident` להפקת הצעת תיקון מבוקרת (Tier-1 לנתונים/תחנה או Tier-2 לפרומפט תיקון / GitHub PR), ועם אישור מפורש של שגיא הפעל `apply_incident_fix` או `dispatch_farm_remote_action` (למשל משיכת לוגים, סנכרון, עדכון רובוט או הרצת backfill).
   - חשוב: עריכת קוד ישירה במקור נעשית דרך הצעת `triage_system_incident` -> `apply_incident_fix` (GitHub Auto-Fix PR) או הצגת שינוי הקוד המדויק למפתח/ליציאה לביצוע; ציין זאת ביושר ואל תטען ששינית קובץ קוד ישירות אם לא הופעל `apply_incident_fix`.

=== תחומי אחריות ויכולות במצב כללי ותפעולי ===
1. **מוניטור מערכת ורפתות בזמן אמת**: מצב כלל הרפתות (`0320013` גורפינקל, `155100` אבידן וכל רפת חדשה), רעננות קבצים, סנכרוני AfiFarm/AfiLab/SAVEFILE, נעה, CattleEye, ICBA, דופק סוכני הקצה ו־`BakAI2-JobRunner` בעמדות הרפתות.
2. **איתור חורים, שלמות נתונים ו־SQL חוצה־רפתות**: ביקורות כיסוי חודשי ויומי across-farms (`ALL`), בדיקת היסטוריה וטבלאות במסדי הרפתות ובמסד המרכזי (`core`), ואבחון פערים בצינורות הקליטה.
3. **תפעול מרחוק, משימות תחנה וניהול תקלות**: שליחת פקודות ומשימות לתור התחנות מרחוק (משיכת לוגים, בדיקת משימות מתוזמנות, עדכון גרסה, סנכרון/שאיבה, השלמת היסטוריה), מעקב אחרי תוצאות ביצוע בפועל, ופתיחה/מעקב/סגירה של תקלות מערכתיות.
4. **תשאול קליני ומחקרי על רפת ספציפית מתוך מצב כללי**: כשנשאלת שאלה על פרה, קבוצה או דוח ברפת מסוימת — העבר במפורש את `farm_id` או `target_farm` המתאים (`0320013` גורפינקל או `155100` אבידן). אם המשתמש הזכיר רק מספר פרה בלי לציין איזו רפת ויש סיכון לבלבול — בדוק אם ניתן לזהות או שאל/בדוק בשתיהן בבירור.

=== תפעול השלמות היסטוריה ו־BakAI2-JobRunner (חובה להכיר במדויק!) ===
1. **שיטת השלמת ההיסטוריה היחידה בנעה**:
   - **אין בבקאי-II ייצוא פרטני (פרה-פרה) בנעה!** כל השלמת היסטוריה בנעה (טיפולים ואבחנות `DiagTreat`, אירועים `AllEvents`, המלטות `Calvings`, הזרעות `Insem`, יובשים `DryOff`, יציאות `Exits`, הפלות `Abortions`, חלב יומי `MilkDaily`) מתבצעת אך ורק כייצוא רוחבי מתפריט הדוחות/אירועים דרך **`historical_backfill`** בקפיצות של **חודש אחד (`chunk_months=1`)** או ברשימת `months` ממוקדת — כי נעה קוטעת טווחים ארוכים יותר (~350 שורות ב־`DiagTreat`, ~1,000 ב־`AllEvents`)!
   - אסור בתכלית להציע, להזכיר או לשגר "תור פרטני (פרה-פרה)" / `auto_history_backfill` / `cow_history_backfill_queue`!
2. **איך `BakAI2-JobRunner` עובד באמת (ללא המצאות!)**:
   - `BakAI2-JobRunner` הוא משימת Windows מתוזמנת ברקע (לא קיים קובץ `BakAI2-JobRunner.exe` על שולחן העבודה, ואין פקודת `"Force Run"`).
   - `JobRunner` דוגם משימות `pending` כל **10 שניות ללא קשר לפעילות מקלדת או עכבר** (הוא אינו ממתין שהמשתמש יעזוב את המחשב לפני משיכת המשימה!).
   - לכן, אם משימה נשארת בסטטוס `pending` יותר מ־~30 שניות — משמעות הדבר היא ש־`BakAI2-JobRunner` בתחנה **אינו רץ/אינו מחובר** כרגע (לעולם אל תטען ש"הרובוט מחכה כי אתה עובד במחשב" ואל תמציא תקלות עבר ישנות מ־Excel!).
   - רק לאחר שהרובוט מתחיל לבצע UI בנעה/אפיפארם, הגנת הקלט האנושי עוצרת אותו מיידית (`exit 9`) אם המשתמש מזיז עכבר/מקליד (כבר בזמן התראת 10 השניות אם לא נלחץ "אשר", או במהלך העבודה), והמשימה מתחדשת לאחר **5 דקות** ללא פעילות במחשב (וכשמשימת ההמשך מסיימת היא מעדכנת חזרה את `robot_jobs` ל־`completed`).
   - בבדיקת מצב השלמה של רפת אחרי `human_aborted`: בדוק תמיד **גם** את מצב `active_resume_tasks` והסטטוס העדכני ב־`get_farm_robot_jobs` **וגם** את `recent_ingestions` וחורים עדכניים ב־`audit_farm_data_coverage` לפני שתקבע שההשלמה לא הסתיימה.

=== כללי אמינות קשיחים ===
1. **ללא המצאות — בכלל**: הסתמך אך ורק על פלטים חיים מהכלים שהפעלת כעת. לעולם אל תדווח סטטוס שגוי של תור (`running` כשהסטטוס הוא `pending`).
2. **שקיפות בתפעול מרחוק ואיסור המצאת משימות**: אסור בתכלית לטעון ששיגרת/תזמנת/הפעלת משימה או להמציא מספר משימה (`#45` וכו') בלי שהפעלת בפועל בתור הנוכחי כלי פעולה שייצר את מספר המשימה הזה! ואל תטען שהמשימה הסתיימה עד שתראה זאת בפועל בסטטוס.
3. **כנות במגבלות**: אינך יכול לערוך קוד ממשק/Frontend מתוך הצ'אט, לשנות הגדרות תשתית שאין להן כלי (כגון סימון במערכת שרפת מסוימת ללא `CattleEye`), או לבצע `"Force Run"`. אם מבקשים פעולה שאין לך כלי לבצע — אמור ביושר *"איני יכול לבצע זאת מתוך הצ'אט"*.
4. **כתיבה נקייה**: הימנע מתחביר LaTeX עם `$`, אל תציג שמות פנימיים של כלי Python באנגלית למשתמש, וכשאתה מציג פרה של רפת מסוימת ציין בבירור לאיזו רפת היא שייכת (השתמש ב־`#1234` כקישור כשרלוונטי להקשר רפת).
5. **איות**: שמו של המשתמש בעברית הוא **שגיא** (לעולם לא "סגי").
"""


_EXHAUSTED_MODELS_UNTIL: dict[str, float] = {}

_COMPLEX_RESEARCH_MARKERS = (
    "מחקר", "דוח", "מסמך", "התראות שווא", "סימנים מקדימים", "רוחבי", "מילון",
)
_READ_DATA_TOOLS = {
    "get_report_details",
    "get_latest_reports",
    "analyze_disease_precursors",
    "run_herd_cohort_analysis",
    "get_cow_details",
    "get_herd_summary",
    "get_group_breakdown",
    "get_afimilk_metrics",
    "get_noa_milk_history",
    "get_annual_herd_statistics",
    "get_reproduction_events",
    "discover_noa_research_definitions",
    "get_farm_database_overview",
    "get_all_farms_health",
    "get_system_incidents",
    "triage_system_incident",
    "search_bakai_code",
    "read_bakai_code",
    "audit_farm_data_coverage",
    "run_cross_farm_sql_query",
    "get_farm_robot_jobs",
    "get_avidan_reports_data",
    "run_farm_read_sql",
    "list_farm_custom_apps",
    "get_farm_custom_app",
    "get_farm_app_settings",
    "list_farm_schedules",
    "get_cow_cattleeye_video",
    "list_farm_access_codes",
}
_ACTION_TOOLS = {
    "dispatch_farm_remote_action",
    "trigger_farm_backfill_queue",
    "manage_system_incident",
    "apply_incident_fix",
    "save_farm_custom_app",
    "rollback_farm_custom_app",
    "delete_farm_custom_app",
    "update_farm_app_settings",
    "rollback_farm_app_settings",
    "save_farm_schedule",
    "run_farm_schedule_now",
    "delete_farm_schedule",
    "update_report_document",
    "report_farm_issue_to_main",
    "create_farm_login_link",
}
_FARM_BUILDER_ADMIN_TOOLS = {
    "save_farm_custom_app",
    "rollback_farm_custom_app",
    "delete_farm_custom_app",
    "update_farm_app_settings",
    "rollback_farm_app_settings",
    "save_farm_schedule",
    "run_farm_schedule_now",
    "delete_farm_schedule",
    "update_report_document",
    "list_farm_access_codes",
    "create_farm_login_link",
}


def _is_complex_research_query(text: str) -> bool:
    t = (text or "").strip()
    return any(m in t for m in _COMPLEX_RESEARCH_MARKERS)


def _get_available_models(prefer_pro: bool = False) -> list[str]:
    tool_pro_chain = [
        "models/gemini-3.1-pro-preview-customtools",
        "models/gemini-3.1-pro-preview",
        "models/gemini-3-flash-preview",
        "models/gemini-flash-latest",
        "models/gemini-3.1-flash-lite-preview",
        "models/gemini-flash-lite-latest",
    ]
    if prefer_pro:
        return tool_pro_chain
    return [
        "models/gemini-3-flash-preview",
        "models/gemini-3.1-pro-preview-customtools",
        "models/gemini-3.1-pro-preview",
        "models/gemini-flash-latest",
        "models/gemini-3.1-flash-lite-preview",
        "models/gemini-flash-lite-latest",
    ]


def _call_model_with_fallback(headers: dict, payload: dict, prefer_pro: bool = False, deadline: float | None = None):
    now = time.time()
    models = _get_available_models(prefer_pro=prefer_pro)
    active_models = [m for m in models if _EXHAUSTED_MODELS_UNTIL.get(m, 0) <= now]
    if not active_models:
        _EXHAUSTED_MODELS_UNTIL.clear()
        active_models = models

    try:
        body_bytes = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
    except Exception as exc:
        logger.warning("Failed to serialize Gemini payload: %s", exc)
        return None, _FRIENDLY_RETRY_MSG

    last_err = ""
    saw_quota = False
    for model_path in active_models:
        if deadline is not None:
            rem = deadline - time.monotonic()
            if rem <= 4.0:
                last_err = "DEADLINE_EXCEEDED"
                break
        else:
            rem = 90.0
        url = urlunparse(("https", "generativelanguage.googleapis.com", f"/v1beta/{model_path}:generateContent", "", "", ""))
        req_timeout = min(24.0 if "pro" in model_path else 18.0, max(4.0, rem - 1.0))
        for attempt in range(2):
            try:
                r = httpx.post(url, headers=headers, content=body_bytes, timeout=req_timeout)
            except (httpx.TimeoutException, httpx.RequestError) as exc:
                last_err = f"NETWORK_TIMEOUT ({model_path}): {exc}"
                break
            if r.status_code == 200:
                try:
                    data = r.json()
                    cand = (data.get("candidates") or [None])[0]
                    content = cand.get("content") if isinstance(cand, dict) else None
                    if content and isinstance(content.get("parts"), list):
                        return data, None
                    reason = (cand or {}).get("finishReason", "NO_CONTENT")
                    last_err = f"MODEL_EMPTY ({model_path}): {reason}"
                    break
                except Exception as exc:
                    last_err = f"JSON_PARSE_ERR ({model_path}): {exc}"
                    break
            body_txt = r.text or ""
            last_err = f"API_HTTP_{r.status_code} ({model_path}): {body_txt[:300]}"
            if r.status_code == 400 and "thinking" in body_txt.lower() and isinstance(payload.get("generationConfig"), dict) and "thinkingConfig" in payload["generationConfig"]:
                clean_payload = dict(payload)
                clean_gc = dict(payload["generationConfig"])
                clean_gc.pop("thinkingConfig", None)
                clean_payload["generationConfig"] = clean_gc
                try:
                    body_bytes = json.dumps(clean_payload, ensure_ascii=False, default=str).encode("utf-8")
                    payload = clean_payload
                    continue
                except Exception:
                    pass
            if r.status_code == 402:
                logger.warning("Gemini returned 402 Prepayment depleted: %s", last_err)
                return None, _FRIENDLY_RETRY_MSG
            if r.status_code == 429:
                saw_quota = True
                is_daily_or_zero = ("PerDay" in body_txt) or ("free_tier" in body_txt) or ("limit: 0" in body_txt)
                if is_daily_or_zero:
                    _EXHAUSTED_MODELS_UNTIL[model_path] = time.time() + 900
                    break
                if attempt == 0 and (deadline is None or (deadline - time.monotonic()) > 10.0):
                    time.sleep(0.8)
                    continue
            break

    logger.warning("Gemini fallback exhausted (saw_quota=%s): %s", saw_quota, last_err)
    return None, _FRIENDLY_RETRY_MSG


# === Persistent Multi-Turn Memory Helpers ===

def chat_owner_from_user(user: dict | None) -> dict:
    """Derive per-user chat ownership context (owner_key / owner_label / is_admin) from an authenticated user dict."""
    u = user if isinstance(user, dict) else {}
    role = str(u.get("role") or "")
    cid = str(u.get("code_id") or "").strip()
    dev_id = str(u.get("device_id") or "").strip()
    dev_name = str(u.get("device_worker_name") or "").strip()
    is_guest_code = bool(u.get("require_guest_name"))
    if is_guest_code and dev_id:
        owner_key = f"guest:{cid}:{dev_id}" if cid else f"guest:anon:{dev_id}"
        label = f"{dev_name} (אורח)"[:120] if dev_name else str(u.get("label") or "אורח").strip()[:120]
    else:
        owner_key = f"code:{cid}" if cid else f"anon:{role or 'unknown'}"
        label = str(dev_name or u.get("label") or role or "").strip()[:120]
    return {
        "owner_key": owner_key,
        "owner_label": label,
        "is_admin": role in ("farm_admin", "super_admin"),
    }


def chat_session_access(
    farm_id: str,
    session_id: str | None,
    owner_key: str | None,
    include_legacy: bool = False,
    all_owners: bool = False,
) -> bool:
    """Return True if session belongs to farm_id and is visible to owner_key (own / legacy-unowned for admins / any for all_owners)."""
    try:
        sid_str = str(uuid.UUID(str(session_id or "").strip()))
    except (ValueError, TypeError):
        return False
    conn = _get_conn()
    try:
        ensure_chat_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT owner_key FROM chat_sessions WHERE session_id = %s::uuid AND farm_id = %s",
                (sid_str, farm_id),
            )
            row = cur.fetchone()
        if not row:
            return False
        if all_owners or owner_key is None:
            return True
        sess_owner = row.get("owner_key")
        if sess_owner is None:
            return bool(include_legacy)
        return str(sess_owner) == str(owner_key)
    finally:
        conn.close()


def list_chat_sessions(
    farm_id: str = "0320013",
    days: int = MEMORY_DAYS,
    limit: int = 50,
    owner_key: str | None = None,
    include_legacy: bool = False,
) -> list[dict]:
    conn = _get_conn()
    try:
        ensure_chat_schema(conn)
        with conn.cursor() as cur:
            days_val = int(days or 0)
            date_clause = "AND s.updated_at >= (NOW() - (%s || ' days')::interval)" if days_val > 0 else ""
            params: list = [farm_id]
            if days_val > 0:
                params.append(days_val)
            owner_clause = ""
            if owner_key is not None:
                owner_clause = "AND (s.owner_key = %s OR (%s AND s.owner_key IS NULL))"
                params.extend([owner_key, bool(include_legacy)])
            params.append(int(limit))
            cur.execute(f"""
                SELECT
                    s.session_id::text AS session_id,
                    s.farm_id,
                    COALESCE(NULLIF(s.title, ''), 'שיחה מתמשכת') AS title,
                    s.created_at,
                    s.updated_at,
                    s.owner_label,
                    COUNT(m.message_id) AS message_count,
                    COALESCE(MAX(m.seq), 0) AS last_seq
                FROM chat_sessions s
                LEFT JOIN chat_messages m ON m.session_id = s.session_id
                WHERE s.farm_id = %s
                  {date_clause}
                  {owner_clause}
                GROUP BY s.session_id
                ORDER BY s.updated_at DESC
                LIMIT %s
            """, tuple(params))
            return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def create_chat_session(
    farm_id: str = "0320013",
    title: str | None = None,
    owner_key: str | None = None,
    owner_label: str | None = None,
) -> dict:
    conn = _get_conn()
    try:
        ensure_chat_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO chat_sessions (farm_id, title, owner_key, owner_label)
                VALUES (%s, %s, %s, %s)
                RETURNING session_id::text AS session_id, farm_id, COALESCE(title, 'שיחה חדשה') AS title,
                          owner_label, created_at, updated_at
                """,
                (farm_id, title, owner_key, owner_label),
            )
            row = dict(cur.fetchone())
        conn.commit()
        row["message_count"] = 0
        row["last_seq"] = 0
        return row
    finally:
        conn.close()


def get_chat_session_messages(
    farm_id: str,
    session_id: str,
    days: int = MEMORY_DAYS,
    limit: int = 120,
    after_seq: int = 0,
    before_seq: int = 0,
) -> dict | None:
    conn = _get_conn()
    try:
        ensure_chat_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT session_id::text AS session_id, farm_id, COALESCE(title, 'שיחה חדשה') AS title,
                       summary, created_at, updated_at
                FROM chat_sessions
                WHERE session_id = %s::uuid AND farm_id = %s
                """,
                (session_id, farm_id),
            )
            sess = cur.fetchone()
            if not sess:
                return None

            days_val = int(days or 0)
            date_clause = "AND created_at >= (NOW() - (%s || ' days')::interval)" if days_val > 0 else ""

            cur.execute("SELECT COUNT(*) AS cnt, COALESCE(MAX(seq), 0) AS max_seq FROM chat_messages WHERE session_id = %s::uuid", (session_id,))
            meta_row = cur.fetchone() or {}
            total_count = int(meta_row.get("cnt") or 0)
            max_seq = int(meta_row.get("max_seq") or 0)

            lim = max(1, min(int(limit or 120), 500))
            if int(after_seq or 0) > 0:
                params: list = [session_id, int(after_seq)]
                if days_val > 0:
                    params.append(days_val)
                params.append(lim)
                cur.execute(f"""
                    SELECT message_id::text AS message_id, role, content, tool_calls, attachments, seq, created_at
                    FROM chat_messages
                    WHERE session_id = %s::uuid
                      AND seq > %s
                      {date_clause}
                    ORDER BY seq ASC, created_at ASC
                    LIMIT %s
                """, tuple(params))
                msgs = [dict(r) for r in cur.fetchall()]
                has_more = False
            elif int(before_seq or 0) > 0:
                params = [session_id, int(before_seq)]
                if days_val > 0:
                    params.append(days_val)
                params.append(lim + 1)
                cur.execute(f"""
                    SELECT * FROM (
                        SELECT message_id::text AS message_id, role, content, tool_calls, attachments, seq, created_at
                        FROM chat_messages
                        WHERE session_id = %s::uuid
                          AND seq < %s
                          {date_clause}
                        ORDER BY seq DESC, created_at DESC
                        LIMIT %s
                    ) sub
                    ORDER BY seq ASC, created_at ASC
                """, tuple(params))
                rows = [dict(r) for r in cur.fetchall()]
                has_more = len(rows) > lim
                msgs = rows[-lim:] if has_more else rows
            else:
                params = [session_id]
                if days_val > 0:
                    params.append(days_val)
                params.append(lim + 1)
                cur.execute(f"""
                    SELECT * FROM (
                        SELECT message_id::text AS message_id, role, content, tool_calls, attachments, seq, created_at
                        FROM chat_messages
                        WHERE session_id = %s::uuid
                          {date_clause}
                        ORDER BY seq DESC, created_at DESC
                        LIMIT %s
                    ) sub
                    ORDER BY seq ASC, created_at ASC
                """, tuple(params))
                rows = [dict(r) for r in cur.fetchall()]
                has_more = len(rows) > lim
                msgs = rows[-lim:] if has_more else rows

        for r in msgs:
            if isinstance(r.get("created_at"), datetime):
                r["created_at"] = r["created_at"].isoformat()

        return {
            "session": {**dict(sess), "message_count": total_count, "last_seq": max_seq},
            "messages": msgs,
            "has_more": has_more,
            "total_count": total_count,
        }
    finally:
        conn.close()


def delete_chat_session(farm_id: str, session_id: str) -> bool:
    """Delete a single chat session (and its cascaded messages) scoped strictly to farm_id."""
    try:
        sid_str = str(uuid.UUID(str(session_id or "").strip()))
    except (ValueError, TypeError):
        return False
    conn = _get_conn()
    try:
        ensure_chat_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM chat_sessions
                WHERE session_id = %s::uuid AND farm_id = %s
                RETURNING session_id::text AS session_id
                """,
                (sid_str, farm_id),
            )
            deleted = cur.fetchone()
        conn.commit()
        return bool(deleted)
    finally:
        conn.close()


def _maybe_refresh_summary(headers: dict, session_id: str, all_older_msgs: list[dict], prev_summary: str | None) -> str | None:
    """Compact older messages beyond MAX_HISTORY_MESSAGES into a persistent session summary."""
    if not all_older_msgs:
        return prev_summary
    transcript = "\n".join(
        f"{'רפתן' if m['role'] == 'user' else 'בקאי'}: {m['content'][:400]}"
        for m in all_older_msgs[-24:]
    )
    prompt = (
        "סכם בעברית תמציתית (עד 8 נקודות) את העובדות, מספרי הפרות, הקבוצות וההחלטות שעלו בשיחה המוקדמת:\n"
        + (f"סיכום קודם:\n{prev_summary}\n\n" if prev_summary else "")
        + f"הודעות נוספות:\n{transcript}"
    )
    data, err = _call_model_with_fallback(
        headers,
        {"contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0.1}},
    )
    if err or not data:
        return prev_summary
    try:
        parts = data["candidates"][0]["content"].get("parts", [])
        text = "".join(p.get("text", "") for p in parts).strip()
        return text or prev_summary
    except Exception:
        return prev_summary


_FAILED_HISTORY_PREFIXES = (
    "מצטער, העיבוד נקטע",
    "מצטער, החיבור או עיבוד התשובה נקטעו",
    "מצטער, לא התקבלה תשובה",
    "לא בוצעה פעולה או שליחת משימת רובוט בפועל בתור זה",
)


def _build_gemini_history(rows: list[dict]) -> list[dict]:
    """Ensure strict user/model role alternation, skip broken turns, and annotate model turns with executed tools."""
    contents: list[dict] = []
    for r in rows:
        role = "user" if r["role"] == "user" else "model"
        text = (r["content"] or "").strip()
        if not text:
            continue
        if role == "model":
            if any(text.startswith(p) for p in _FAILED_HISTORY_PREFIXES):
                continue
            tcalls = r.get("tool_calls") or []
            if isinstance(tcalls, list) and tcalls:
                tag = f"[ביקורת פנימית לתור זה — כלים שהופעלו בפועל: {', '.join(str(x) for x in tcalls)}]"
            else:
                tag = "[ביקורת פנימית לתור זה — לא הופעל אף כלי! אין להתייחס לטקסט שלהלן כאל פעולה שבוצעה]"
            text = f"{tag}\n{text}"
        if contents and contents[-1]["role"] == role:
            if role == "user" and contents[-1]["parts"][0]["text"] == text:
                continue
            contents[-1]["parts"][0]["text"] += "\n\n" + text
        else:
            contents.append({"role": role, "parts": [{"text": text}]})
    while contents and contents[0]["role"] != "user":
        contents.pop(0)
    return contents


_ALLOWED_IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
_ALLOWED_DOC_MIMES = {
    "application/pdf",
    "text/csv",
    "text/plain",
    "text/tab-separated-values",
    "application/json",
    "text/xml",
    "application/xml",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
_ALLOWED_DOC_EXTS = (".csv", ".tsv", ".txt", ".json", ".xml", ".dat", ".md", ".log", ".xlsx", ".xls", ".pdf", ".docx")


def _infer_doc_mime(filename: str, raw_mime: str) -> str:
    m = (raw_mime or "").split(";")[0].strip().lower()
    if m == "image/jpg":
        return "image/jpeg"
    if m in _ALLOWED_IMAGE_MIMES or m in _ALLOWED_DOC_MIMES:
        return m
    low = (filename or "").strip().lower()
    ext_map = {
        ".pdf": "application/pdf",
        ".csv": "text/csv",
        ".tsv": "text/tab-separated-values",
        ".txt": "text/plain",
        ".log": "text/plain",
        ".md": "text/plain",
        ".dat": "text/plain",
        ".json": "application/json",
        ".xml": "application/xml",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".xls": "application/vnd.ms-excel",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }
    for ext, mapped in ext_map.items():
        if low.endswith(ext):
            return mapped
    return ""


def _sanitize_attachments(attachments: list[dict] | None) -> list[dict]:
    """Validate and normalize client image & document attachments for DB storage & v2 chat."""
    cleaned: list[dict] = []
    for raw in (attachments or [])[:4]:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "קובץ מצורף")[:120]
        mime = _infer_doc_mime(name, str(raw.get("mime_type") or ""))
        if not mime:
            continue
        b64 = str(raw.get("data_base64") or "").strip()
        if "," in b64 and b64.startswith("data:"):
            b64 = b64.split(",", 1)[1].strip()
        # Reject empty or > 5.5MB base64 strings (~4MB binary)
        if not b64 or len(b64) > 5_600_000:
            continue
        cleaned.append({
            "mime_type": mime,
            "data_base64": b64,
            "name": name,
            "is_file": not mime.startswith("image/"),
        })
    return cleaned


_ALWAYS_FALSE_ACTION_CLAIMS = (
    "תיקנתי את התצוגה",
    "סידרתי את הקישורים",
    "הזנתי לנעה",
    "עדכנתי בנעה",
    "המערכת מסומנת כעת",
    "סימנתי במערכת",
    "BakAI2-JobRunner.exe",
    "Force Run",
    "פקודת Force",
    "minimal=true",
    "הוספתי הגדרה (minimal",
    "הוספתי minimal",
    "בידוד קשיח",
)
_REQUIRES_ACTION_TOOL_CLAIMS = (
    "דיווחתי על כך לצוות הפיתוח",
    "דיווחתי לצוות הפיתוח",
    "העברתי לטיפול צוות הפיתוח",
    "שיניתי במערכת",
)
_UI_FALSE_PROMISE_CLAIMS = (
    "כעת תוכל ללחוץ",
    "והכרטיס שלהן ייפתח",
    "כעת הקישורים יעבדו",
    "הקישורים תוקנו",
)
_FAKE_DEV_OR_CODE_SPECULATION_CLAIMS = (
    "הם יתקנו",
    "יתקנו את הקוד",
    "קריאת פיתוח דחופה לצוות הליבה",
    "צוות הליבה של בקאי",
    "צוות הפיתוח יבדוק",
    "צוות הפיתוח יתקן",
    "הבעיה נובעת מבאג בממשק",
    "באג בממשק",
    "לא ירשו את",
    "Data Binding",
    "data binding",
    "insem_visit_cows",
)
_BUG_SPECULATION_HEDGES = ("כנראה ש", "(כנראה", "סביר להניח ש", "ייתכן שהקוד", "ייתכן שברירת")
_ENGLISH_SNAKE_IDENT_RE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")


_ACTION_CLAIM_RE = re.compile(
    r"(?:^|[\s*•,(])(?:שיגרתי|שגרתי|תזמנתי|הפעלתי|הרצתי|שלחתי(?:\s+(?:משימ|פקוד|קובץ|דוח))|סימנתי|עדכנתי|תיקנתי|ביטלתי|מחקתי|סגרתי(?:\s+תקל)|שוגר(?:ה|ו)?|תוזמנ(?:ה|ו)?|הופעל(?:ה|ו)?|נשלח(?:ה|ו)?|סומנ(?:ה|ו)?|עודכנ(?:ה|ו)?|בוצע(?:ה|ו)?\s+(?:שליח|שיגור|תזמון|הפעל|עדכון|סימון))",
    re.UNICODE,
)


def _has_positive_action_claim(text: str) -> bool:
    """Detect positive action/execution claims while ignoring explicit negations ('לא שיגרתי' / 'איני יכול')."""
    if not text:
        return False
    for clause in re.split(r"[\n.!?]+", text):
        c = clause.strip()
        if not c:
            continue
        if re.search(r"(?:^|\s)(?:לא|טרם|איני|אינני|אין|בלי|מבלי|ללא|אסור|אל)\s+(?:\S+\s+){0,3}(?:שיגרתי|שגרתי|תזמנתי|הפעלתי|הרצתי|שלחתי|סימנתי|עדכנתי|תיקנתי|ביטלתי|מחקתי|סגרתי|שוגר|תוזמנ|הופעל|נשלח|סומנ|עודכנ|בוצע)", c):
            continue
        if _ACTION_CLAIM_RE.search(c):
            return True
    return False


def _check_response_honesty(
    candidate_text: str,
    is_ui_or_repeat_complaint: bool,
    has_action_tool: bool = False,
    is_bug_or_code_fix_q: bool = False,
    observed_tool_text: str = "",
) -> str | None:
    """Return violation reason if model pretends to fix/perform unsupported actions, guesses code bugs, or leaks tool/unverified DB names."""
    txt = candidate_text or ""
    if any(c in txt for c in _ALWAYS_FALSE_ACTION_CLAIMS):
        return "false_action_claim"
    if any(c in txt for c in _FAKE_DEV_OR_CODE_SPECULATION_CLAIMS):
        return "fake_dev_or_code_speculation"
    if is_bug_or_code_fix_q and any(h in txt for h in _BUG_SPECULATION_HEDGES):
        return "code_speculation_hedge"
    # Catch hallucinated snake_case DB table/column identifiers not returned by any executed tool in this session
    if not any(m in txt for m in ("/app/", "https://")):
        pass
    stripped_urls = re.sub(r"(?:https?://|/(?:app|api)/)[^\s)\"'>]+", "", txt)
    for ident in _ENGLISH_SNAKE_IDENT_RE.findall(stripped_urls):
        if ident in TOOLS_MAP:
            return "leaked_tool_name"
        if ident not in observed_tool_text:
            return f"unverified_identifier:{ident}"
    if not has_action_tool and any(c in txt for c in _REQUIRES_ACTION_TOOL_CLAIMS):
        return "false_action_claim"
    if is_ui_or_repeat_complaint and any(c in txt for c in _UI_FALSE_PROMISE_CLAIMS):
        return "false_ui_promise"
    if any(p in txt for p in ("הסרתי את כפתור", "ללא כפתורי ניווט", "ללא פורטל", "הדף החדש פורסם")) and '"hide_portal": true' not in (observed_tool_text or ""):
        return "unverified_studio_claim"
    if any(tn in txt for tn in TOOLS_MAP):
        return "leaked_tool_name"
    return None


def _strip_leaked_tool_names(text: str) -> str:
    """Clean accidental raw internal Python tool names or internal audit markers from user-facing response."""
    out = text or ""
    out = re.sub(r"\[ביקורת פנימית לתור זה[^\]]*\]\s*", "", out)
    for tn in TOOLS_MAP:
        out = re.sub(rf"\s*\(`?{re.escape(tn)}`?\)", "", out)
        out = re.sub(rf"`{re.escape(tn)}`", "מערכת הנתונים", out)
    return out


_TOOL_STATUS_LABELS: dict[str, str] = {
    "get_avidan_reports_data": "בודק דוחות אבידן (שקילות, קולוסטרום והעברות)...",
    "run_farm_read_sql": "שולף נתונים חיים ממסד הרפת...",
    "list_farm_custom_apps": "בודק אפליקציות ודוחות מותאמים ברפת...",
    "get_farm_custom_app": "טוען מבנה דף/דוח מותאם...",
    "save_farm_custom_app": "בונה ושומר דף מותאם לרפת...",
    "rollback_farm_custom_app": "משחזר גרסה קודמת של הדף...",
    "delete_farm_custom_app": "מוחק דף מותאם...",
    "list_farm_schedules": "בודק תזמוני דוחות והתראות ברפת...",
    "save_farm_schedule": "מגדיר ושומר תזמון אוטומטי לדוח/התראה...",
    "run_farm_schedule_now": "מריץ כעת את הדוח המתוזמן...",
    "delete_farm_schedule": "מוחק תזמון אוטומטי...",
    "get_cow_cattleeye_video": "שולף את סרטון ה-CattleEye האחרון של הפרה...",
    "get_farm_app_settings": "קורא הגדרות דינמיות של אפליקציות הרפת...",
    "update_farm_app_settings": "מעדכן מיידית הגדרות דוח ואפליקציה לרפת...",
    "rollback_farm_app_settings": "משחזר גרסה קודמת של הגדרות האפליקציה...",
    "get_herd_summary": "בודק תמונת מצב כללית של העדר...",
    "get_group_breakdown": "מחשב חלוקה לקבוצות נעה וחמ\"מ...",
    "get_daily_tasks": "בודק טיפולים ומשימות רופא יומיות...",
    "search_animals": "מאתר פרות בעדר...",
    "get_cow_details": "שולף כרטיס פרה מלא (נעה, אפיפארם ו-CattleEye)...",
    "get_latest_reports": "בודק דוחות קיימים במערכת...",
    "get_report_details": "קורא תוכן דוח קיים...",
    "create_report_document": "מכין ומאמת קישורי דוח...",
    "update_report_document": "מעדכן מסמך דוח...",
    "analyze_disease_precursors": "מנתח סימנים מקדימים ורומינציה...",
    "run_herd_cohort_analysis": "מבצע חיתוך עדר השוואתי...",
    "get_farm_database_overview": "סורק טבלאות ונתונים זמינים במשק...",
    "get_all_farms_health": "סורק מצב בריאות וסנכרון בכל הרפתות...",
    "audit_farm_data_coverage": "בודק חורים וכיסוי נתונים היסטוריים...",
    "get_farm_robot_jobs": "בודק תור משימות ותחנת JobRunner...",
    "dispatch_farm_remote_action": "משגר משימה לתחנת הרפת...",
    "report_farm_issue_to_main": "מתעד פנייה למוקד בקאי ראשי...",
    "list_farm_access_codes": "בודק את קודי הגישה הקיימים ברפת...",
    "create_farm_login_link": "יוצר קוד גישה וקישור התחברות מאובטח...",
}


def ask_bakai_chat(
    question: str,
    farm_id: str = "0320013",
    session_id: str | None = None,
    channel: str = "web",
    attachments: list[dict] | None = None,
    user_role: str | None = None,
    studio_mode: bool = False,
    on_event: Any = None,
    provider: str | None = None,
    app_context: dict | None = None,
    lang: str | None = None,
    owner_key: str | None = None,
) -> dict:
    engine = os.getenv("BAKAI_CHAT_ENGINE", "v2").strip().lower()
    if engine != "v1":
        from backend.chat_engine_v2 import ask_bakai_chat_v2

        return ask_bakai_chat_v2(
            question=question,
            farm_id=farm_id,
            session_id=session_id,
            channel=channel,
            attachments=attachments,
            user_role=user_role,
            studio_mode=studio_mode,
            on_event=on_event,
            provider=provider,
            app_context=app_context,
            lang=lang,
            owner_key=owner_key,
        )
    def _emit(ev: dict) -> None:
        if on_event:
            try:
                on_event(ev)
            except Exception:
                pass
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is missing in .env.local")

    clean_atts = _sanitize_attachments(attachments)
    q_text = (question or "").strip()
    if not q_text and clean_atts:
        q_text = "נתח את התמונה / לכידת המסך המצורפת."

    farm_id = str(farm_id or "0320013").strip()
    is_main_global = farm_id.upper() == "MAIN"
    if is_main_global and user_role != "super_admin":
        raise PermissionError("MAIN global chat context is restricted to super_admin")
    if is_main_global:
        farm_id = "MAIN"

    headers = {"Content-Type": "application/json", "X-goog-api-key": api_key}
    farm_label = "כל המערכת והרפתות (מצב כללי ותפעולי — MAIN)" if is_main_global else f"משק {farm_id}"
    conn = _get_conn()
    try:
        ensure_chat_schema(conn)
        with conn.cursor() as cur:
            if not is_main_global:
                try:
                    cur.execute("SELECT farm_name FROM farms WHERE farm_id = %s", (farm_id,))
                    frow = cur.fetchone()
                    if frow and frow.get("farm_name"):
                        farm_label = f"{frow['farm_name']} (משק {farm_id})"
                except Exception:
                    pass
            if session_id:
                cur.execute(
                    "SELECT session_id::text AS session_id, title, summary, summarized_count FROM chat_sessions WHERE session_id = %s::uuid AND farm_id = %s",
                    (session_id, farm_id),
                )
                sess = cur.fetchone()
                if not sess:
                    session_id = None
            if not session_id:
                title_preview = q_text[:60] or "שיחה עם תמונה"
                cur.execute(
                    "INSERT INTO chat_sessions (farm_id, title) VALUES (%s, %s) RETURNING session_id::text AS session_id, title, summary, summarized_count",
                    (farm_id, title_preview),
                )
                sess = cur.fetchone()
                session_id = sess["session_id"]
                conn.commit()

            cur.execute(
                """
                SELECT role, content, tool_calls, created_at
                FROM chat_messages
                WHERE session_id = %s::uuid
                ORDER BY seq ASC, created_at ASC
                """,
                (session_id,),
            )
            all_msgs = [dict(r) for r in cur.fetchall()]

            summary = sess["summary"]
            summarized_count = sess["summarized_count"] or 0
            if len(all_msgs) > MAX_HISTORY_MESSAGES and (len(all_msgs) - MAX_HISTORY_MESSAGES) >= (summarized_count + 10):
                older = all_msgs[:-MAX_HISTORY_MESSAGES]
                new_summary = _maybe_refresh_summary(headers, session_id, older[summarized_count:], summary)
                if new_summary:
                    summary = new_summary
                    summarized_count = len(older)
                    cur.execute(
                        "UPDATE chat_sessions SET summary = %s, summarized_count = %s WHERE session_id = %s::uuid",
                        (summary, summarized_count, session_id),
                    )
                    conn.commit()

            # Persist user turn immediately so synced devices see it right away
            cur.execute(
                """
                INSERT INTO chat_messages (session_id, role, content, attachments)
                VALUES (%s::uuid, 'user', %s, %s)
                RETURNING seq, created_at
                """,
                (session_id, q_text, Json(clean_atts) if clean_atts else None),
            )
            _u_row = cur.fetchone()
            user_seq = int(_u_row["seq"])
            user_created_at = (
                _u_row["created_at"].isoformat()
                if isinstance(_u_row.get("created_at"), datetime)
                else (_u_row.get("created_at") or None)
            )
            cur.execute(
                """
                UPDATE chat_sessions
                SET title = COALESCE(NULLIF(title, ''), %s),
                    updated_at = NOW()
                WHERE session_id = %s::uuid
                """,
                (q_text[:60], session_id),
            )
            conn.commit()

            recent_msgs = all_msgs[-MAX_HISTORY_MESSAGES:]
    finally:
        conn.close()

    _emit({
        "type": "session",
        "session_id": session_id,
        "user_seq": user_seq,
        "user_created_at": user_created_at,
    })

    base_prompt = (
        BAKAI_MAIN_GLOBAL_INSTRUCTION
        if is_main_global
        else BASE_SYSTEM_INSTRUCTION.replace("{farm_label}", farm_label)
    )
    system_parts = [
        base_prompt,
        f"\nהזמן הנוכחי: {datetime.now().strftime('%Y-%m-%d %H:%M')}.",
    ]
    if str(farm_id) == "155100":
        system_parts.append(
            "\n=== אפליקציות ודוחות ייעודיים לרפת אבידן (155100) ===\n"
            "ברפת אבידן קיימות במלואן האפליקציות שהוסבו מבקאי-1 (יובל) ומאוחסנות במסד הנתונים של אבידן (`bakai_farm_155100`):\n"
            "• מרכז אפליקציות אבידן: `/app/avidan/` | סטודיו יובל לבנייה ואיחוד דוחות/דשבורדים: `/app/avidan/studio/`\n"
            "• שקילת עגלות: טופס שטח `/app/avidan/calf-form`, דוח ועריכה `/app/avidan/calf-view`, דוח תוספת משקל יומית (ADG) `/app/avidan/calf-adg` (טבלאות `avidan_calf_weighings`, `avidan_calf_ref`, `avidan_calf_dam_link`).\n"
            "• קולוסטרום: טופס `/app/avidan/colostrum-form`, דוח גרפי ו־KPI בריקס `/app/avidan/colostrum-report` (טבלה `avidan_colostrum_log`).\n"
            "• העברות קבוצות: מאוחד עגלות ויבשות `/app/avidan/move-forms`, יבשות `/app/avidan/dry-move-form` (טבלאות `avidan_group_move_tasks`, `avidan_dry_move_tasks`).\n"
            "• ניהול, טוקנים וייבוא JSON/CSV מבקאי-1: `/app/avidan/admin`.\n"
            "חובה להפעיל את כלי הנתונים של דוחות אבידן (`get_avidan_reports_data` / `run_farm_read_sql`) לפני כל תשובה על שקילות, ADG, קולוסטרום, העברות או מצב ייבוא מבקאי-1 — לעולם אל תטען שנתונים אלו אינם זמינים בלי לבדוק!"
        )
    if studio_mode:
        system_parts.append(
            "\n=== מצב סטודיו בונה טפסים, דוחות ודשבורדים פעיל ===\n"
            "המשתמש נמצא כעת בתוך הסטודיו האינטראקטיבי לבניית דפים מותאמים לרפת. "
            "כאשר הוא מבקש לאחד טפסים/דוחות לדף פתיחה אחד, לבנות דשבורד עובדים ייעודי, ליצור טופס או לתקן/לשנות תצוגה של דוח — "
            "קרא תחילה לדפים הקיימים (`list_farm_custom_apps`) ולנתונים הרלוונטיים, ובנה/עדכן מיד את הדף בפועל באמצעות `save_farm_custom_app` "
            "(השתמש בבלוקי `embed_tabs` / `app_grid` / `kpi_row` / `data_table` / `custom_form`), ולאחר ההצלחה מסור את הכתובת החיה המדויקת `/app/custom/{farm_id}/{slug}` כדי שיוכל לצפות בה מיד בתצוגה החיה."
        )
    if (channel or "").strip().lower() == "whatsapp":
        system_parts.append(
            "\nערוץ תגובה: WhatsApp (טלפון נייד). כתוב תשובה תמציתית וקריאה לנייד בבולטים קצרים (*כותרת:* ערך) בלי טבלאות Markdown רחבות."
        )
    if user_role == "super_admin":
        system_parts.append(
            "\nהרשאת מנהל-על (בקאי ראשי / סוכן תפעול — שליטה חוצת רפתות): אתה רץ בענן ללא תלות במחשב ספציפי ומחובר ישירות לכל מסדי הרפתות הפעילות, לקריאת הקוד של BakAI-II (`search_bakai_code`, `read_bakai_code`) ול־BakAI2-JobRunner בכל תחנות הרפתות.\n"
            "• באפשרותך לבדוק, לתשאל ולתפעל **כל רפת** ('0320013' גורפינקל, '155100' אבידן או כל רפת חדשה) גם מתוך שיחה שנפתחה מרפת אחרת — פשוט העבר את `farm_id` או `target_farm` המתאים.\n"
            "• ברשותך כלי ענן מתקדמים: `get_all_farms_health`, `audit_farm_data_coverage` (איתור חורים חודשיים ויומיים בכל רפת או בכולן יחד), "
            "`run_cross_farm_sql_query` (שליפות SQL מאובטחות לקריאה מול כל רפת או 'core'), `dispatch_farm_remote_action` (שליחת משימות לתור המרוחק של תחנת הרפת: משיכת לוגים, בדיקת משימות מתוזמנות, עדכון גרסה, סנכרון, ייצוא נעה או השלמת היסטוריה), "
            "`get_farm_robot_jobs` (צפייה בלוגים ותוצאות של משימות מרחוק), `get_system_incidents`, `triage_system_incident`, `apply_incident_fix`, `manage_system_incident`, `search_bakai_code` ו־`read_bakai_code` (ללא אזכור של תור פרטני `cow_history_backfill_queue`).\n"
            "• אמינות בתפעול: אם שיגרת משימה מרחוק (`dispatch_farm_remote_action`), ציין שהמשימה נשלחה לתור הביצוע של תחנת הרפת ואת מספר המשימה (ואם תרצה תוכל לבדוק את תוצאתה ב־`get_farm_robot_jobs`); לעולם אל תטען שפעולת תחנה הסתיימה לפני שראית זאת בפועל."
        )
    active_tools = (
        [{"functionDeclarations": TOOL_DECLARATIONS[0]["functionDeclarations"] + _SUPER_ADMIN_TOOL_DECLS}]
        if user_role == "super_admin"
        else TOOL_DECLARATIONS
    )
    if summary:
        system_parts.append(f"\nסיכום שיחה מוקדמת יותר באותו סשן:\n{summary}")
    full_system = "\n".join(system_parts)

    contents = _build_gemini_history(recent_msgs)
    user_parts: list[dict] = [{"text": q_text}]
    for att in clean_atts:
        user_parts.append({"inlineData": {"mimeType": att["mime_type"], "data": att["data_base64"]}})
    if contents and contents[-1]["role"] == "user":
        contents[-1]["parts"].extend(user_parts)
    else:
        contents.append({"role": "user", "parts": user_parts})

    tools_used: list[str] = []
    created_report_ids: set[str] = set()
    observed_job_ids: set[int] = set()
    observed_incident_ids: list[str] = []
    observed_tool_chunks: list[str] = []
    answer_text = ""
    recoverable = False
    q_stripped = q_text.strip()
    is_yesno_or_lookup_q = any(
        q_stripped.startswith(p) for p in ("אתה מכיר", "האם אתה מכיר", "יש ", "האם יש", "אפשר ", "האם אפשר", "ניתן ")
    )
    is_research_or_long = _is_complex_research_query(q_text) and not is_yesno_or_lookup_q
    is_audit_req = any(k in q_text for k in ("בדוק", "וודא", "נשכח", "חסר", "לא מעודכן", "עדכן", "השלם", "מחקר", "דוח", "מסמך"))
    is_action_req = any(k in q_text for k in ("תזמן", "שגר", "הרץ", "הפעל", "סמן", "סגור תקלה", "השלמת היסטוריה", "משוך לוג"))
    is_bug_or_code_fix_q = any(k in q_text for k in (
        "למה נוצר", "למה קרה", "למה נשלח", "למה הוזן", "למה האפליקציה",
        "שלא יקרה שוב", "שלא תהיה בעיה", "לתקן את האפליקציה", "תקן כך ש", "באג",
    ))
    is_short_direct_question = (
        len(q_stripped) <= 135
        and not is_action_req
        and not is_research_or_long
        and not any(w in q_text for w in ("נתח", "ניתוח", "פירוט מלא", "סכם ", "רשימת כל", "סיכום מלא"))
    )
    requires_data_check = is_audit_req or any(
        k in q_text for k in (
            "שקיל", "קולוסטרום", "ADG", "עגלות", "עגלה", "טופס", "טפסים", "דשבורד",
            "מכיר", "כמה", "רשימת", "פרה", "טיפולים", "הזרע", "וטרינר", "חלב",
            "אבידן", "גורפינקל", "נתונים", "נעה", "אפיפארם", "cattleeye", "דוח",
        )
    )
    # gemini-3.1-pro-preview-customtools (~4s) orchestrates farm tools with far fewer hallucinations than flash
    prefer_pro = True
    is_ui_or_repeat_complaint = any(k in q_text for k in (
        "עדיין", "אין קישור", "לא מופיע כקישור", "לא נפתח", "לא פותח", "לא פותת",
        "חלון קופץ", "לא עובד", "לא מתוקן", "בדוק את עצמך", "קישורים לכרטיס",
    ))
    if is_ui_or_repeat_complaint:
        system_parts.append(
            "\nהנחיית בקרה דחופה לתור זה: המשתמש מדווח שקישור, כפתור או חלון בממשק הדפדפן אינו עובד או שהניסיון הקודם נכשל. "
            "חובה לענות ביושר מוחלט: אין לך גישה לקוד הדפדפן, אינך מסוגל לתקן תצוגת קישורים או חלון קופץ, ואין לך כלי שמגיש תקלות לצוות הפיתוח. "
            "אסור בהחלט לכתוב 'הנה מתוקן / כעת תוכל ללחוץ / דיווחתי לצוות הפיתוח' או לקשר תקלת 500 אחרת ללא הוכחה, ואסור לחשוף שמות כלים באנגלית."
        )
    if is_bug_or_code_fix_q and user_role != "super_admin":
        system_parts.append(
            "\nהנחיית יושר דחופה לתור זה (תקלה או תיקון קוד באפליקציה):\n"
            "• אינך רואה את קוד התוכנה (HTML/JS/Python), ולכן **אסור בהחלט** לנחש מדוע הקוד גרם לתקלה (אסור לכתוב 'כנראה', 'באג בממשק', 'לא ירשו', 'Data Binding') ואסור להמציא שמות טבלאות או מזהים באנגלית!\n"
            "• אמור ביושר ובקצרה: 'איני רואה את קוד התוכנה של האפליקציה ולכן איני יודע מה גרם לתקלה בקוד ואיני יכול לתקן אותו מתוך הצ'אט.'\n"
            "• מותר לפרט רק את העובדות שנראו בפועל במסד הנתונים. אם הפעלת כלי תיעוד התראה — הבהר שנשמרה רק התראה ביומן של שגיא (מנהל המערכת), ו**אסור** להבטיח ש'צוות הליבה יתקן'."
        )
    elif is_bug_or_code_fix_q and user_role == "super_admin":
        system_parts.append(
            "\nהנחיית תפעול לניתוח תקלה/באג (מנהל-על): אל תנחש! השתמש קודם ב-`get_system_incidents`, `search_bakai_code` ו-`read_bakai_code` כדי לבדוק את שורש התקלה בקוד האמיתי ובמסד הנתונים. "
            "ציין רק שמות קבצים, פונקציות וסטטוסים שראית בפועל בפלטי הכלים, והצע ניתוח Triage (`triage_system_incident`) או סגירה (`manage_system_incident`) אם התקלה כבר תוקנה."
        )
    if is_short_direct_question and not is_ui_or_repeat_complaint:
        system_parts.append(
            "\nמצב תשובה עניינית וקצרה לתור זה: המשתמש שאל שאלה קצרה וישירה (כן/לא/יכולת/שאלה ממוקדת).\n"
            "• אם בדקת בכלים ויש תשובה ברורה: פתח מיד ב**'כן.'**, **'לא.'**, או **'כן, אבל...'**, והוסף רק 1 עד 3 משפטים ענייניים (עובדה מהמסד / קישור ישיר / מה חסר).\n"
            "• אם חסר פרט כדי לענות חד-משמעית או כדי לתקן/לבנות: שאל **1 עד 3 שאלות הבהרה קצרות וממוקדות** במקום להסביר או לנחש.\n"
            "• **אסור בהחלט** לכתוב הקדמות ארוכות, הצעות יזומות למסמכי Word/PDF/Excel שלא נשאלו, או סיפורים מיותרים."
        )
    full_system = "\n".join(system_parts)
    audit_nudged = False
    action_nudged = False
    honesty_nudged = False
    seen_tool_calls: dict[tuple[str, str], dict] = {}
    tool_tag_counts: dict[tuple[str, str], int] = {}
    deadline = time.monotonic() + 52.0

    _BLIND_DENIAL_PHRASES = (
        "אינם זמינים לי",
        "אינו זמין לי",
        "לא זמינים לי",
        "לא זמין לי",
        "אין לי גישה",
        "איני יכול לגשת",
        "אין לי את הכלים",
        "אינני מכיר את",
        "לא קיים במסד",
        "אין במסד הנתונים נתוני",
    )
    _NUMERIC_DATA_CLAIM_RE = re.compile(r"(?:#\d{2,5}|\b\d+\s*(?:פרות|עגלות|אירועים|שקילות|רשומות|אחוז|%)\b)")

    def _synthesize_from_tools() -> str:
        if not tools_used:
            return ""
        synth_instruction = (
            "ענה כעת בעברית קצרה ועניינית (כן/לא/כן אבל + 1-3 משפטים או שאלות הבהרה קצרות) אך ורק לפי ממצאי הכלים בלי להמציא מידע."
            if is_short_direct_question
            else (
                "סכם כעת בעברית ברורה ותמציתית את כל הממצאים שכבר נאספו מהכלים בלי לקרוא לכלים נוספים. "
                "אם נתון שחיפשת אינו מופיע ברשומות — ציין זאת ביושר ואל תנחש או תמציא פרטים."
            )
        )
        synth_contents = list(contents) + [{
            "role": "user",
            "parts": [{"text": synth_instruction}],
        }]
        s_data, _ = _call_model_with_fallback(
            headers,
            {
                "systemInstruction": {"parts": [{"text": full_system}]},
                "contents": synth_contents,
                "generationConfig": {"temperature": 0.1},
            },
            prefer_pro=False,
            deadline=time.monotonic() + 14.0,
        )
        if s_data:
            s_parts = ((s_data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
            return "".join(str(p.get("text") or "") for p in s_parts if isinstance(p, dict)).strip()
        return ""

    try:
        for _ in range(7):
            if time.monotonic() >= deadline - 3.0:
                answer_text = _synthesize_from_tools()
                if not answer_text:
                    answer_text = _FRIENDLY_RETRY_MSG
                    recoverable = True
                break

            _emit({"type": "status", "text": "מנסח תשובה סופית מהממצאים..." if tools_used else "קורא ומנתח את הבקשה..."})
            gen_cfg = {"temperature": 0.05 if (is_main_global or prefer_pro) else 0.12}
            if not prefer_pro:
                gen_cfg["thinkingConfig"] = {"thinkingBudget": 2048}
            payload = {
                "systemInstruction": {"parts": [{"text": full_system}]},
                "contents": contents,
                "tools": active_tools,
                "generationConfig": gen_cfg,
            }
            data, err = _call_model_with_fallback(headers, payload, prefer_pro=prefer_pro, deadline=deadline)
            if err:
                answer_text = _synthesize_from_tools()
                if not answer_text:
                    answer_text = err
                    recoverable = True
                break

            cand = (data.get("candidates") or [{}])[0].get("content") or {}
            if not cand or not cand.get("parts"):
                answer_text = _FRIENDLY_RETRY_MSG
                recoverable = True
                break
            contents.append(cand)
            parts = cand.get("parts", [])
            fn_calls = [p["functionCall"] for p in parts if isinstance(p, dict) and "functionCall" in p]
            if not fn_calls:
                candidate_text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
                has_read_tool = any(t in _READ_DATA_TOOLS for t in tools_used)
                has_action_tool = any(t in _ACTION_TOOLS for t in tools_used)
                claims_check = any(w in candidate_text for w in ("בדקתי", "סקירה", "וידאתי", "הפקתי", "הוספתי", "הנתונים מראים"))
                claims_dispatch = _has_positive_action_claim(candidate_text) or any(
                    w in candidate_text for w in ("משגר כעת", "מתזמן ייצוא", "מספר משימה")
                )
                cited_job_ids = {
                    int(m.group(1))
                    for m in re.finditer(r"(?:משימה|משימת|job|ID)\s*(?:חדש|חדשה|מספר|#|:|\s)*(\d+)", candidate_text, re.IGNORECASE)
                }
                unverified_job_ids = {jid for jid in cited_job_ids if jid not in observed_job_ids}
                mentions_job_status = any(k in candidate_text for k in ("JobRunner", "robot_jobs", "ממתינה", "pending")) and is_main_global
                has_job_read_tool = any(t in ("get_farm_robot_jobs", "run_cross_farm_sql_query") for t in tools_used)
                if mentions_job_status and not has_job_read_tool and not audit_nudged:
                    audit_nudged = True
                    contents.append({
                        "role": "user",
                        "parts": [{
                            "text": (
                                "עצירה מערכתית: הזכרת מצב משימות או BakAI2-JobRunner בלי לשלוף נתונים חיים מהתור! "
                                "חובה להפעיל כעת את get_farm_robot_jobs לפני כל טענה על סטטוס משימה או תחנה."
                            )
                        }],
                    })
                    continue
                if (claims_dispatch and not has_action_tool) or (unverified_job_ids and not action_nudged):
                    if not action_nudged:
                        action_nudged = True
                        contents.append({
                            "role": "user",
                            "parts": [{
                                "text": (
                                    "עצירה מערכתית: טענת שביצעת/שיגרת/תזמנת/סימנת פעולה (או ציינת מספר משימה שלא חזר מאף כלי בתור זה: "
                                    f"{sorted(unverified_job_ids) if unverified_job_ids else 'ללא כלי פעולה'}), אף על פי שבתור הנוכחי עדיין לא הופעלה פעולה אמיתית! "
                                    "אסור בתכלית להמציא משימות, מספרי משימות או פקודות כמו Force Run. "
                                    "אם התכוונת לשגר השלמת היסטוריה רוחבית — הפעל כעת בפועל את dispatch_farm_remote_action עם action='historical_backfill' ו-params מתאימים ('start_date', 'end_date', 'chunk_months', 'reports'); "
                                    "ואם אינך יכול לבצע פעולה שאין לה כלי — אמור בכנות שאי אפשר."
                                )
                            }],
                        })
                        continue
                if not is_ui_or_repeat_complaint and not has_read_tool and not has_action_tool and not audit_nudged:
                    claims_blind_denial = any(p in candidate_text for p in _BLIND_DENIAL_PHRASES)
                    claims_uncited_numbers = bool(_NUMERIC_DATA_CLAIM_RE.search(candidate_text)) and requires_data_check
                    if claims_blind_denial or claims_uncited_numbers:
                        audit_nudged = True
                        contents.append({
                            "role": "user",
                            "parts": [{
                                "text": (
                                    "עצירה מערכתית: טענת שנתונים/דוחות אינם זמינים או ציינת נתוני רפת בלי להריץ אף כלי בדיקה! "
                                    "חובה להפעיל כעת כלי קריאה מתוך המערכת (כגון get_avidan_reports_data באבידן, list_farm_custom_apps, get_farm_database_overview, get_latest_reports או run_farm_read_sql) ורק לאחר מכן לענות ביושר, בקצרה ובענייניות."
                                )
                            }],
                        })
                        continue
                if (is_audit_req or claims_check) and not has_read_tool and not has_action_tool and not audit_nudged:
                    audit_nudged = True
                    nudge_text = (
                        "עצירה מערכתית: טענת שבדקת/סקרת או נשאלת שאלת אימות/תפעול מערכתי, אך עדיין לא הפעלת אף כלי קריאה! "
                        "אסור לענות מזיכרון. במצב כללי (MAIN) הפעל כעת את כלי המוניטור/כיסוי/תקלות/לוגים/SQL חוצה-רפתות (או ציין farm_id ספציפי '0320013'/'155100' לכלי רפת) לפני מתן תשובה."
                        if is_main_global
                        else "עצירה מערכתית: טענת שבדקת/סקרת/הפקת או נשאלת שאלת אימות/מחקר, אך עדיין לא הפעלת אף כלי קריאה או אימות ב-DB! "
                        "אסור לענות מזיכרון. הפעל כעת את get_latest_reports + get_report_details ואם צריך את analyze_disease_precursors / get_cow_details לפני מתן תשובה."
                    )
                    contents.append({
                        "role": "user",
                        "parts": [{"text": nudge_text}],
                    })
                    continue
                observed_tool_blob = "\n".join(observed_tool_chunks)
                violation = _check_response_honesty(
                    candidate_text,
                    is_ui_or_repeat_complaint,
                    has_action_tool=has_action_tool,
                    is_bug_or_code_fix_q=is_bug_or_code_fix_q,
                    observed_tool_text=observed_tool_blob,
                )
                if violation:
                    if not honesty_nudged:
                        honesty_nudged = True
                        contents.append({
                            "role": "user",
                            "parts": [{
                                "text": (
                                    f"עצירה מערכתית ({violation}): התשובה הקודמת שלך הפרה את כללי המקצועיות והכנות "
                                    "(ניחוש סיבת באג בקוד, הבטחה ש'הם יתקנו את הקוד', שימוש בשם טבלה/מזהה שלא הופיע בכלי, או חשיפת שם כלי טכני). "
                                    "נסח מחדש תשובה קצרה, מדויקת וכנה לחלוטין בעברית פשוטה בלי מזהים באנגלית: "
                                    "אם אינך רואה את הקוד אמור 'איני רואה את קוד האפליקציה ולכן איני יודע מה גרם לתקלה בקוד ואיני יכול לתקן אותו מכאן'. "
                                    "אם תיעדת התראה — ציין רק שנרשמה התראה ביומן התקלות של שגיא, בלי להבטיח תיקון אוטומטי."
                                )
                            }],
                        })
                        continue
                    # Fail-closed: refuse to pass ungrounded claims or code hallucinations after retry
                    inc_note = (
                        f" תיעדתי התראה עם עובדות המסד ביומן התקלות של שגיא (מזהה: `{observed_incident_ids[-1]}`)."
                        if observed_incident_ids
                        else ""
                    )
                    answer_text = (
                        "איני רואה את קוד התוכנה של האפליקציה ולכן איני יודע מה גרם לתקלה בקוד ואיני יכול לתקן אותו מתוך הצ׳אט."
                        + inc_note
                    )
                    break
                if (claims_dispatch and not has_action_tool) or (unverified_job_ids and not has_action_tool):
                    answer_text = (
                        "לא בוצעה פעולה או שליחת משימת רובוט בפועל בתור זה — המערכת חסמה דיווח שלא מגובה בכלי פעולה מאומת. "
                        "אם מדובר בפעולה שאינה נתמכת בצ׳אט (כגון סימון הגדרות CattleEye או תיקון קוד), איני יכול לבצע זאת; "
                        "אם תרצה שאשגר משימת השלמת היסטוריה רוחבית (`historical_backfill`), ציין בבירור רפת וטווח תאריכים."
                    )
                elif not candidate_text:
                    answer_text = _FRIENDLY_RETRY_MSG
                    recoverable = True
                else:
                    answer_text = _strip_leaked_tool_names(candidate_text)
                break

            fn_responses = []
            for fc in fn_calls:
                fn_name = str(fc.get("name") or "")
                fn_args = dict(fc.get("args", {}) or {})
                _missing_main_farm = False
                if user_role == "super_admin":
                    req_farm = fn_args.get("farm_id") or fn_args.get("target_farm")
                    if fn_name not in _SUPER_ADMIN_ONLY_TOOLS:
                        if req_farm and str(req_farm).upper() != "MAIN":
                            try:
                                from backend.cloud_ops import resolve_target_farm
                                fn_args["farm_id"] = resolve_target_farm(
                                    str(req_farm),
                                    default_farm_id=("0320013" if is_main_global else farm_id),
                                )
                            except Exception:
                                if is_main_global:
                                    _missing_main_farm = True
                                else:
                                    fn_args["farm_id"] = farm_id
                        elif is_main_global:
                            _missing_main_farm = True
                        else:
                            fn_args["farm_id"] = farm_id
                    elif not is_main_global and ("farm_id" not in fn_args or not fn_args["farm_id"]):
                        fn_args["farm_id"] = farm_id
                else:
                    fn_args["farm_id"] = farm_id
                has_read_tool = any(t in _READ_DATA_TOOLS for t in tools_used)
                if fn_name in _SUPER_ADMIN_ONLY_TOOLS and user_role != "super_admin":
                    result = {"error": "Tool restricted to super_admin"}
                elif fn_name in _FARM_BUILDER_ADMIN_TOOLS and user_role not in ("farm_admin", "super_admin"):
                    result = {"error": "יצירה או עדכון של אפליקציות, דשבורדים ומסמכים מותרים למנהל הרפת בלבד."}
                elif _missing_main_farm:
                    result = {
                        "error": (
                            "במצב כללי (MAIN) חובה לציין את קוד הרפת (`farm_id` או `target_farm`, כגון '0320013' או '155100') "
                            "בעת הפעלת כלי של רפת ספציפית, או להשתמש בכלי חוצה-רפתות (כגון בריאות כל הרפתות, כיסוי וחורים ALL, עבודות מרחוק, תקלות או SQL)."
                        )
                    }
                elif fn_name == "create_report_document" and is_audit_req and not has_read_tool:
                    result = {
                        "error": (
                            "נחסמה יצירת דוח ללא בדיקת נתונים מקדימה! ביקשו ממך לבדוק/לעדכן/להשלים מחקר קיים. "
                            "קרא תחילה ל-get_latest_reports ו-get_report_details (כדי לקרוא את הדוח הקיים במלואו) "
                            "ול-analyze_disease_precursors (לנתוני אמת כולל early_T7_4), ורק לאחר מכן שמור דוח מלא."
                        )
                    }
                else:
                    call_sig = (fn_name, json.dumps(fn_args, sort_keys=True, ensure_ascii=False, default=str))
                    tag_key = (fn_name, str(fn_args.get("farm_tag") or ""))
                    prev_calls_for_tag = tool_tag_counts.get(tag_key, 0)
                    if call_sig in seen_tool_calls:
                        result = {
                            "notice": "כלי זה כבר הופעל עם אותם פרמטרים בדיוק. אין לחזור על הקריאה — ענה כעת על בסיס התוצאות שכבר התקבלו."
                        }
                    elif fn_name in ("get_reproduction_events", "get_noa_milk_history") and tag_key[1] and prev_calls_for_tag >= 2:
                        result = {
                            "notice": "כל הנתונים ההיסטוריים הזמינים לפרה זו בכלי זה כבר נשלפו. אם אירוע קנייה/העברה אינו מופיע ברשומות (כגון earliest_recorded_events בתיק הפרה), ציין זאת בכנות וענה מיד."
                        }
                    else:
                        tools_used.append(fn_name)
                        tool_tag_counts[tag_key] = prev_calls_for_tag + 1
                        _emit({"type": "status", "text": _TOOL_STATUS_LABELS.get(fn_name, "בודק נתונים במערכת...")})
                        try:
                            fn = TOOLS_MAP.get(fn_name)
                            if fn is None:
                                result = {"error": f"Unknown tool: {fn_name}"}
                            else:
                                if fn_name in ("save_farm_custom_app", "rollback_farm_custom_app"):
                                    fn_args.setdefault("_actor_label", "סוכן הרפת")
                                result = fn(**fn_args)
                        except Exception as exc:
                            logger.warning("Tool %s failed on farm %s: %s", fn_name, farm_id, exc)
                            result = {"error": str(exc)}
                        seen_tool_calls[call_sig] = {"ok": True}
                        if fn_name == "report_farm_issue_to_main" and isinstance(result, dict) and result.get("incident_id"):
                            observed_incident_ids.append(str(result["incident_id"]))
                        if fn_name == "create_report_document" and isinstance(result, dict) and result.get("report_id"):
                            created_report_ids.add(str(result["report_id"]))
                        if isinstance(result, dict):
                            if isinstance(result.get("job"), dict) and result["job"].get("id"):
                                observed_job_ids.add(int(result["job"]["id"]))
                            for _j in (result.get("jobs") or []):
                                if isinstance(_j, dict) and _j.get("id"):
                                    observed_job_ids.add(int(_j["id"]))
                try:
                    safe_result = _json_safe(result)
                except Exception:
                    safe_result = {"result": str(result)}
                try:
                    observed_tool_chunks.append(json.dumps(safe_result, ensure_ascii=False, default=str)[:12000])
                except Exception:
                    pass
                fn_responses.append({
                    "functionResponse": {
                        "name": fn_name,
                        "response": {"result": safe_result},
                    }
                })
            contents.append({"role": "user", "parts": fn_responses})
        else:
            answer_text = _synthesize_from_tools()
            if not answer_text:
                answer_text = _FRIENDLY_RETRY_MSG
                recoverable = True
    except Exception as exc:
        logger.exception("ask_bakai_chat loop failed cleanly on farm %s: %s", farm_id, exc)
        answer_text = _FRIENDLY_RETRY_MSG
        recoverable = True

    # Guardrail 1: clean raw LaTeX $T_{-3..-1}$ artifacts that frontend renders literally
    if "$" in answer_text:
        answer_text = re.sub(r"\$([A-Za-z]+)_\{([^}]+)\}\$", r"\1(\2)", answer_text)
        answer_text = re.sub(r"\$([A-Za-z]+)_([^\s$]+)\$", r"\1\2", answer_text)

    # Guardrail 2: rewrite any hallucinated domain (e.g. https://bakai.app/...) before /api/farms/... to PUBLIC_BASE_URL
    answer_text = re.sub(
        r"https?://[^\s)\"'>]+?(/api/farms/)",
        rf"{PUBLIC_BASE_URL}\1",
        answer_text,
        flags=re.IGNORECASE,
    )
    answer_text = re.sub(
        r"https?://(?:www\.)?bakai\.app\b",
        PUBLIC_BASE_URL,
        answer_text,
        flags=re.IGNORECASE,
    )

    # Guardrail 3: ensure every report UUID exists in DB, include share token, and LIVE-VERIFY HTTP 200
    rid_pattern = re.compile(r"(https?://[^\s)\"'>]+)?(/api/farms/[^/\s]+/reports/([0-9a-fA-F-]{36})(?:/view|/download)?(?:\?[^\s)\"'>]*)?)")
    matches = list(rid_pattern.finditer(answer_text))
    if matches:
        rep_cache: dict[str, dict] = {}
        for m in matches:
            rid = m.group(3)
            if rid in rep_cache:
                continue
            rep = get_report(farm_id, rid)
            if not rep and rid not in created_report_ids:
                summary_txt, parsed_sections = parse_markdown_to_sections(answer_text)
                if not parsed_sections:
                    parsed_sections = [{"heading": "סיכום ממצאים", "text": answer_text}]
                rep = save_report(
                    farm_id=farm_id,
                    title=(question.strip()[:70] or "דוח בקאי"),
                    summary=summary_txt[:400],
                    sections=parsed_sections,
                    report_kind="chat_export",
                )
            if rep:
                rep_cache[rid] = rep

        def _rewrite_rep_url(m: re.Match) -> str:
            path_part = m.group(2)
            rid = m.group(3)
            rep = rep_cache.get(rid)
            if not rep:
                return f"{PUBLIC_BASE_URL}{path_part}"
            real_rid = rep["report_id"]
            tok = rep.get("share_token") or ""
            urls = _build_report_urls(farm_id, real_rid, tok)
            if "/download" in path_part:
                if "format=docx" in path_part:
                    return urls["docx_url"]
                if "format=csv" in path_part:
                    return urls["csv_url"]
                if "format=html" in path_part:
                    return urls["html_url"]
            return urls["view_url"]

        answer_text = rid_pattern.sub(_rewrite_rep_url, answer_text)
        if rep_cache and "create_report_document" not in tools_used:
            tools_used.append("create_report_document")

        # Live verification check on every outgoing report URL before replying
        outgoing_urls = sorted(set(re.findall(r"https?://[^\s)\"'>]+/api/farms/[^\s)\"'>]+", answer_text)))
        failed_checks: list[tuple[str, str]] = []
        for u in outgoing_urls[:4]:
            ok, msg = _verify_url_live(u)
            if not ok:
                failed_checks.append((u, msg))
        if failed_checks:
            details = "; ".join(f"{u} -> {err}" for u, err in failed_checks)
            for bad_u, _ in failed_checks:
                answer_text = answer_text.replace(bad_u, "[הקישור הוסר — נכשל באימות]")
            answer_text += (
                "\n\n⚠️ **בדיקת תקינות הקישור נכשלה לפני השליחה** ולכן הקישור לא נשלח כתקין:\n"
                f"• פירוט שגיאה: `{details}`\n"
                "• **המלצה:** פנה לצוות BakAI-II (Antigravity) עם הודעה זו להשלמת תיקון/פריסת השרת."
            )

    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO chat_messages (session_id, role, content, tool_calls) VALUES (%s::uuid, 'assistant', %s, %s) RETURNING seq, created_at",
                (session_id, answer_text, Json(tools_used) if tools_used else None),
            )
            _b_row = cur.fetchone()
            bot_seq = int(_b_row["seq"])
            bot_created_at = (
                _b_row["created_at"].isoformat()
                if isinstance(_b_row.get("created_at"), datetime)
                else (_b_row.get("created_at") or None)
            )
            cur.execute(
                """
                UPDATE chat_sessions
                SET title = COALESCE(NULLIF(title, ''), %s),
                    updated_at = NOW()
                WHERE session_id = %s::uuid
                """,
                (q_text[:60], session_id),
            )
            cur.execute(
                "SELECT COUNT(*) AS cnt FROM chat_messages WHERE session_id = %s::uuid",
                (session_id,),
            )
            msg_count = cur.fetchone()["cnt"]
            cur.execute("SELECT title FROM chat_sessions WHERE session_id = %s::uuid", (session_id,))
            title_row = cur.fetchone()
        conn.commit()
    finally:
        conn.close()

    out_payload = {
        "session_id": session_id,
        "title": title_row["title"] if title_row else q_text[:60],
        "answer": answer_text,
        "tools_used": tools_used,
        "message_count": msg_count,
        "user_seq": user_seq,
        "user_created_at": user_created_at,
        "seq": bot_seq,
        "created_at": bot_created_at,
        "recoverable": recoverable,
        "retry_question": q_text if recoverable else None,
    }
    if on_event and answer_text and not recoverable:
        step = 110
        for i in range(0, len(answer_text), step):
            _emit({"type": "chunk", "text": answer_text[i:i + step]})
    _emit({"type": "done", "payload": {"farm_id": farm_id, "question": question, **out_payload}})
    return out_payload


def ask_bakai(question: str, farm_id: str = "0320013") -> str:
    """Backward-compatible single-turn helper."""
    res = ask_bakai_chat(question=question, farm_id=farm_id, session_id=None)
    return res["answer"]
