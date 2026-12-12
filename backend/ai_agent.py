from __future__ import annotations

import json
import os
import time
from datetime import datetime
from urllib.parse import urlunparse

import httpx
import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import Json, RealDictCursor

load_dotenv(".env.local")
load_dotenv()

MEMORY_DAYS = 14
MAX_HISTORY_MESSAGES = 60
SUMMARIZE_THRESHOLD = 48

_SCHEMA_READY = False


def _get_conn():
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
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_chat_messages_session_created
                    ON chat_messages (session_id, created_at ASC);
            """)
        conn.commit()
        _SCHEMA_READY = True
    finally:
        if own_conn:
            conn.close()


# === Domain Tools (Neon DB) ===

def get_herd_summary(farm_id: str = "0320013") -> dict:
    conn = _get_conn()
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
    conn = _get_conn()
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
    conn = _get_conn()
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
    conn = _get_conn()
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
    conn = _get_conn()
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
                ORDER BY event_date DESC
                LIMIT 20
            """, (cow_dict["animal_uuid"],))
            events = [dict(r) for r in cur.fetchall()]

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
        return json.loads(json.dumps({"cow": cow_dict, "recent_events": events, "afimilk_metrics": afimilk}, default=str))
    finally:
        conn.close()


def get_milk_drop_alerts(drop_percent: float = 20.0, farm_id: str = "0320013") -> list:
    conn = _get_conn()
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
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            allowed = ("INSEM", "INSEMINATION", "CALVING", "ABORTION", "DRY_OFF", "EXIT", "VET_VISIT_DETAIL")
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
    conn = _get_conn()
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
    conn = _get_conn()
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
    conn = _get_conn()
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
    conn = _get_conn()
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
}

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
            "description": "Returns full profile, weekly ECM, daily milk, snapshot metrics (lactation, DIM, SCC, days pregnant), and last 20 ledger events for a specific cow farm_tag.",
            "parameters": {
                "type": "OBJECT",
                "properties": {"farm_tag": {"type": "STRING"}, "farm_id": {"type": "STRING"}},
                "required": ["farm_tag"],
            },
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
    ]
}]

BASE_SYSTEM_INSTRUCTION = """אתה בקאי (BakAI), יועץ ניהול העדר האישי של רפת גורפינקל (משק 0320013).
דבר בעברית טבעית, חמה, מקצועית ונעימה — כמו שותף אמין ברפת, בגובה העיניים ובלי ניסוחים רובוטיים יבשים.

כללי עבודה מחייבים:
1. אמינות מוחלטת: הסתמך אך ורק על נתונים שחזרו מהכלים או מהיסטוריית השיחה. לעולם אל תמציא מספרים, תגים או טיפולים. אם נתון חסר, ציין זאת בבירור.
2. חלב ומדדים: כשמדברים על תנובת חלב, הצג קודם כל את מדד ה-**חמ"מ שבועי** (`weekly_ecm`) וציין לצדו את **חלב יום אחרון** (`last_daily_yield`) כשקיים. קבוצות יבשות, פיטום, עגלות, לול ישן ויונקים אינן חולבות.
3. הפרדת סטטוסים: "מסומנת ליציאה" (`marked_for_exit`) הוא החלטה ניהולית, לא תקלת נתונים (`needs_review`).
4. חוקי מערכת וטבלאות ייחוס: כשנשאלים על תרופות (ימי המתנה חלב/בשר), הגדרות קבוצות, מזריעים, רופאים או כללים בנעה — בדוק ב-`list_reference_tables` ו-`lookup_reference_table` כדי לוודא התאמה מלאה לחוקי הרפת.
5. עיצוב קריא ולחיץ:
   - פתח במשפט סיכום קצר וברור.
   - כשמציגים רשימה של 3+ פרות או קבוצות, סדר בטבלת Markdown קצרה או רשימה נקייה.
   - כתוב מספרי אוזן של פרות בפורמט `#9827` (עם סולמית צמודה לפני המספר) כדי שהמשתמש יוכל ללחוץ עליהם ולפתוח את כרטיס הפרה בלחיצה.
   - סיים בהצעה קצרה ורלוונטית להמשך (למשל בדיקת כרטיס פרה, סינון משנה או זימוני רופא).
"""


def _get_available_models() -> list[str]:
    return [
        "models/gemini-3.5-flash-lite",
        "models/gemini-3.8-flash",
        "models/gemini-3.6-flash",
        "models/gemini-flash-latest",
    ]


def _call_model_with_fallback(headers: dict, payload: dict):
    last_err = ""
    for model_path in _get_available_models():
        url = urlunparse(("https", "generativelanguage.googleapis.com", f"/v1beta/{model_path}:generateContent", "", "", ""))
        for attempt in range(2):
            r = httpx.post(url, headers=headers, json=payload, timeout=35)
            if r.status_code == 200:
                return r.json(), None
            last_err = f"API_HTTP_{r.status_code} ({model_path}): {r.text}"
            if r.status_code in (429, 503):
                time.sleep(1.5)
            else:
                break
    return None, last_err


# === Persistent Multi-Turn Memory Helpers ===

def list_chat_sessions(farm_id: str = "0320013", days: int = MEMORY_DAYS, limit: int = 30) -> list[dict]:
    conn = _get_conn()
    try:
        ensure_chat_schema(conn)
        with conn.cursor() as cur:
            cur.execute("""
                SELECT
                    s.session_id::text AS session_id,
                    s.farm_id,
                    COALESCE(NULLIF(s.title, ''), 'שיחה ללא כותרת') AS title,
                    s.created_at,
                    s.updated_at,
                    COUNT(m.message_id) AS message_count
                FROM chat_sessions s
                LEFT JOIN chat_messages m ON m.session_id = s.session_id
                WHERE s.farm_id = %s
                  AND s.updated_at >= (NOW() - (%s || ' days')::interval)
                GROUP BY s.session_id
                ORDER BY s.updated_at DESC
                LIMIT %s
            """, (farm_id, int(days), int(limit)))
            return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def create_chat_session(farm_id: str = "0320013", title: str | None = None) -> dict:
    conn = _get_conn()
    try:
        ensure_chat_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO chat_sessions (farm_id, title)
                VALUES (%s, %s)
                RETURNING session_id::text AS session_id, farm_id, COALESCE(title, 'שיחה חדשה') AS title, created_at, updated_at
                """,
                (farm_id, title),
            )
            row = dict(cur.fetchone())
        conn.commit()
        row["message_count"] = 0
        return row
    finally:
        conn.close()


def get_chat_session_messages(farm_id: str, session_id: str, days: int = MEMORY_DAYS, limit: int = 200) -> dict | None:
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
            cur.execute(
                """
                SELECT message_id::text AS message_id, role, content, tool_calls, created_at
                FROM chat_messages
                WHERE session_id = %s::uuid
                  AND created_at >= (NOW() - (%s || ' days')::interval)
                ORDER BY created_at ASC
                LIMIT %s
                """,
                (session_id, int(days), int(limit)),
            )
            msgs = [dict(r) for r in cur.fetchall()]
        return {"session": dict(sess), "messages": msgs}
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


def _build_gemini_history(rows: list[dict]) -> list[dict]:
    """Ensure strict user/model role alternation for Gemini generateContent."""
    contents: list[dict] = []
    for r in rows:
        role = "user" if r["role"] == "user" else "model"
        text = (r["content"] or "").strip()
        if not text:
            continue
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"][0]["text"] += "\n\n" + text
        else:
            contents.append({"role": role, "parts": [{"text": text}]})
    while contents and contents[0]["role"] != "user":
        contents.pop(0)
    return contents


def ask_bakai_chat(question: str, farm_id: str = "0320013", session_id: str | None = None) -> dict:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is missing in .env.local")

    headers = {"Content-Type": "application/json", "X-goog-api-key": api_key}
    conn = _get_conn()
    try:
        ensure_chat_schema(conn)
        with conn.cursor() as cur:
            if session_id:
                cur.execute(
                    "SELECT session_id::text AS session_id, title, summary, summarized_count FROM chat_sessions WHERE session_id = %s::uuid AND farm_id = %s",
                    (session_id, farm_id),
                )
                sess = cur.fetchone()
                if not sess:
                    session_id = None
            if not session_id:
                title_preview = question.strip()[:60]
                cur.execute(
                    "INSERT INTO chat_sessions (farm_id, title) VALUES (%s, %s) RETURNING session_id::text AS session_id, title, summary, summarized_count",
                    (farm_id, title_preview),
                )
                sess = cur.fetchone()
                session_id = sess["session_id"]
                conn.commit()

            cur.execute(
                """
                SELECT role, content, created_at
                FROM chat_messages
                WHERE session_id = %s::uuid
                  AND created_at >= (NOW() - (%s || ' days')::interval)
                ORDER BY created_at ASC
                """,
                (session_id, MEMORY_DAYS),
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

            recent_msgs = all_msgs[-MAX_HISTORY_MESSAGES:]
    finally:
        conn.close()

    system_parts = [
        BASE_SYSTEM_INSTRUCTION,
        f"\nהזמן הנוכחי: {datetime.now().strftime('%Y-%m-%d %H:%M')}.",
    ]
    if summary:
        system_parts.append(f"\nסיכום שיחה מוקדמת יותר באותו סשן:\n{summary}")
    full_system = "\n".join(system_parts)

    contents = _build_gemini_history(recent_msgs)
    if contents and contents[-1]["role"] == "user":
        contents[-1]["parts"][0]["text"] += "\n\n" + question.strip()
    else:
        contents.append({"role": "user", "parts": [{"text": question.strip()}]})

    tools_used: list[str] = []
    answer_text = ""

    for _ in range(6):
        payload = {
            "systemInstruction": {"parts": [{"text": full_system}]},
            "contents": contents,
            "tools": TOOL_DECLARATIONS,
            "generationConfig": {"temperature": 0.2},
        }
        data, err = _call_model_with_fallback(headers, payload)
        if err:
            answer_text = err
            break

        cand = data["candidates"][0]["content"]
        contents.append(cand)
        parts = cand.get("parts", [])
        fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]
        if not fn_calls:
            answer_text = "".join(p.get("text", "") for p in parts).strip()
            break

        fn_responses = []
        for fc in fn_calls:
            fn_name = fc["name"]
            fn_args = dict(fc.get("args", {}) or {})
            fn_args["farm_id"] = farm_id
            tools_used.append(fn_name)
            result = TOOLS_MAP[fn_name](**fn_args)
            fn_responses.append({
                "functionResponse": {
                    "name": fn_name,
                    "response": {"result": result},
                }
            })
        contents.append({"role": "user", "parts": fn_responses})
    else:
        answer_text = "לא הצלחתי להשלים את הבדיקה בתוך מספר השלבים המותר. נסה למקד את השאלה."

    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO chat_messages (session_id, role, content) VALUES (%s::uuid, 'user', %s)",
                (session_id, question.strip()),
            )
            cur.execute(
                "INSERT INTO chat_messages (session_id, role, content, tool_calls) VALUES (%s::uuid, 'assistant', %s, %s)",
                (session_id, answer_text, Json(tools_used) if tools_used else None),
            )
            cur.execute(
                """
                UPDATE chat_sessions
                SET title = COALESCE(NULLIF(title, ''), %s),
                    updated_at = NOW()
                WHERE session_id = %s::uuid
                """,
                (question.strip()[:60], session_id),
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

    return {
        "session_id": session_id,
        "title": title_row["title"] if title_row else question.strip()[:60],
        "answer": answer_text,
        "tools_used": tools_used,
        "message_count": msg_count,
    }


def ask_bakai(question: str, farm_id: str = "0320013") -> str:
    """Backward-compatible single-turn helper."""
    res = ask_bakai_chat(question=question, farm_id=farm_id, session_id=None)
    return res["answer"]
