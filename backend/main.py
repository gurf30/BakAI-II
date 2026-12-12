import hashlib
import logging
import os
import threading
from pathlib import Path

import psycopg2
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from psycopg2.extras import RealDictCursor
from pydantic import BaseModel

from backend.ai_agent import (
    ask_bakai_chat,
    create_chat_session,
    get_chat_session_messages,
    list_chat_sessions,
)
from ingestion.ingest_afimilk import ingest_afimilk_csv
from ingestion.ingest_afimilk_savefile import ingest_single_savefile as ingest_afimilk_savefile_csv
from ingestion.ingest_icba import ingest_icba_file
from ingestion.ingest_noa_events import (
    LAYOUTS as NOA_EVENT_LAYOUTS,
    ingest_workbook as ingest_noa_events_workbook,
)
from ingestion.ingest_noa_export import ingest_file as ingest_noa_export_file
from ingestion.ingest_noa_herd import ingest_workbook as ingest_noa_herd_workbook
from ingestion.ingest_noa_milkdaily import ingest_workbook as ingest_noa_milkdaily_workbook
from ingestion.ingest_noa_ref import (
    ingest_workbook as ingest_noa_ref_workbook,
    load_catalog as load_ref_catalog,
)

load_dotenv(".env.local")
load_dotenv()
DB_URL = os.getenv("DATABASE_URL")

logger = logging.getLogger("bakai.ingest")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    logger.addHandler(_handler)
logger.setLevel(logging.INFO)
logger.propagate = False

app = FastAPI(title="BakAI 2 Core API", version="0.1.0")


def get_db_conn(farm_id: str):
    # ???? 1 ???? ???? ??????? ?? ????; ????? ???? ?????? ??? ???? bakai_central
    if farm_id != "0320013":
        raise HTTPException(status_code=403, detail="Unauthorized or unknown farm_id")
    return psycopg2.connect(DB_URL, cursor_factory=RealDictCursor)


@app.get("/api/farms/{farm_id}/summary")
def get_herd_summary(farm_id: str):
    conn = get_db_conn(farm_id)
    cur = conn.cursor()
    cur.execute("""
        SELECT
            COUNT(*) FILTER (WHERE herd_status = 'ACTIVE') AS active_cows,
            COUNT(*) FILTER (WHERE herd_status = 'EXITED') AS exited_cows,
            COUNT(*) FILTER (WHERE last_daily_yield > 0 AND herd_status = 'ACTIVE') AS milking_cows,
            MAX(last_milk_date) AS latest_milk_date,
            ROUND(AVG(last_daily_yield) FILTER (WHERE herd_status = 'ACTIVE' AND last_daily_yield > 0), 2) AS avg_daily_yield,
            ROUND(AVG(weekly_ecm) FILTER (WHERE herd_status = 'ACTIVE' AND weekly_ecm > 0), 2) AS avg_weekly_ecm
        FROM cattle_master_state
    """)
    summary = cur.fetchone()
    conn.close()
    return {"farm_id": farm_id, "summary": summary}


@app.get("/api/farms/{farm_id}/cows/{farm_tag}")
def get_cow_card(farm_id: str, farm_tag: str):
    conn = get_db_conn(farm_id)
    cur = conn.cursor()
    cur.execute("""
        SELECT a.animal_uuid, a.gov_id, a.farm_tag, a.birth_date, a.sex, a.breed,
               cms.herd_status, cms.current_group, cms.last_milk_date,
               cms.last_daily_yield, cms.last_milk_source, cms.data_freshness, cms.updated_at
        FROM animals a
        JOIN cattle_master_state cms ON a.animal_uuid = cms.animal_uuid
        WHERE a.farm_tag = %s
    """, (farm_tag,))
    cow = cur.fetchone()
    if not cow:
        conn.close()
        raise HTTPException(status_code=404, detail=f"Cow {farm_tag} not found in farm {farm_id}")

    cur.execute("""
        SELECT event_category, event_date::date AS date, source_system, numeric_value, payload
        FROM events_ledger
        WHERE animal_uuid = %s
        ORDER BY event_date DESC
        LIMIT 14
    """, (cow["animal_uuid"],))
    history = cur.fetchall()
    conn.close()
    return {"farm_id": farm_id, "cow": cow, "recent_events": history}


@app.get("/api/farms/{farm_id}/herd/summary")
def get_herd_group_summary(farm_id: str):
    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT
                COUNT(*) FILTER (WHERE herd_status = 'ACTIVE') AS active_cows,
                COUNT(*) FILTER (WHERE herd_status = 'EXITED') AS exited_cows,
                COUNT(*) FILTER (WHERE herd_status = 'ACTIVE' AND last_daily_yield > 0) AS milking_cows,
                COALESCE(ROUND(SUM(last_daily_yield) FILTER (WHERE herd_status = 'ACTIVE' AND last_daily_yield IS NOT NULL), 1), 0) AS total_daily_milk,
                COALESCE(ROUND(AVG(last_daily_yield) FILTER (WHERE herd_status = 'ACTIVE' AND last_daily_yield > 0), 2), 0) AS avg_daily_yield,
                COUNT(*) FILTER (WHERE herd_status = 'ACTIVE' AND weekly_ecm > 0) AS weekly_ecm_cows,
                COALESCE(ROUND(SUM(weekly_ecm) FILTER (WHERE herd_status = 'ACTIVE' AND weekly_ecm IS NOT NULL), 1), 0) AS total_weekly_ecm,
                COALESCE(ROUND(AVG(weekly_ecm) FILTER (WHERE herd_status = 'ACTIVE' AND weekly_ecm > 0), 2), 0) AS avg_weekly_ecm,
                COUNT(*) FILTER (WHERE herd_status = 'ACTIVE' AND marked_for_exit = TRUE) AS marked_for_exit_count,
                COUNT(*) FILTER (WHERE herd_status = 'ACTIVE' AND needs_review = TRUE) AS needs_review_count,
                MAX(last_milk_date) AS latest_milk_date
            FROM cattle_master_state
        """)
        kpis = dict(cur.fetchone())

        cur.execute("SELECT MAX(event_date::date) AS latest_snapshot_date FROM events_ledger WHERE event_category = 'HERD_SNAPSHOT'")
        snap_row = cur.fetchone()
        kpis["latest_snapshot_date"] = snap_row["latest_snapshot_date"] if snap_row else None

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
                COUNT(*) FILTER (WHERE ls.lactation = 2) AS lactation_2,
                COUNT(*) FILTER (WHERE ls.lactation >= 3) AS lactation_3_plus,
                COUNT(*) FILTER (WHERE ls.lactation >= 2) AS lactation_2_plus,
                ROUND(AVG(cms.last_daily_yield) FILTER (WHERE cms.last_daily_yield > 0), 1) AS avg_milk,
                COALESCE(ROUND(SUM(cms.last_daily_yield) FILTER (WHERE cms.last_daily_yield IS NOT NULL), 1), 0) AS total_milk,
                ROUND(AVG(cms.weekly_ecm) FILTER (WHERE cms.weekly_ecm > 0), 1) AS avg_weekly_ecm,
                COALESCE(ROUND(SUM(cms.weekly_ecm) FILTER (WHERE cms.weekly_ecm IS NOT NULL), 1), 0) AS total_weekly_ecm,
                COUNT(*) FILTER (WHERE cms.marked_for_exit = TRUE) AS marked_for_exit_count
            FROM cattle_master_state cms
            LEFT JOIN latest_snap ls ON ls.animal_uuid = cms.animal_uuid
            WHERE cms.herd_status = 'ACTIVE'
            GROUP BY COALESCE(cms.current_group, 'ללא קבוצה')
            ORDER BY head_count DESC, group_name ASC
        """)
        groups = [dict(r) for r in cur.fetchall()]
        return {"farm_id": farm_id, "kpis": kpis, "groups": groups}
    finally:
        conn.close()


@app.get("/api/farms/{farm_id}/daily-tasks")
def get_daily_tasks(farm_id: str, days: int = 7):
    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT
                a.animal_uuid::text AS animal_uuid,
                a.farm_tag,
                cms.current_group,
                cms.herd_status,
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
                    a.animal_uuid::text AS animal_uuid,
                    a.farm_tag,
                    COALESCE(cms.current_group, e.payload->'fields'->>'שם קבוצה', '') AS current_group,
                    cms.herd_status,
                    e.event_date::date AS event_date,
                    COALESCE(NULLIF(e.payload->'fields'->>'אבחנה', ''), NULLIF(e.payload->'fields'->>'סיבת זימון', ''), '') AS diagnosis,
                    COALESCE(e.payload->'fields'->>'טיפול', '') AS treatment,
                    COALESCE(e.payload->'fields'->>'תרופה', '') AS medication,
                    COALESCE(e.payload->'fields'->>'סיבת זימון', '') AS reason,
                    COALESCE(e.payload->'fields'->>'רופא', '') AS vet_name
                FROM events_ledger e
                JOIN animals a ON a.animal_uuid = e.animal_uuid
                LEFT JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
                WHERE e.event_category = 'DIAG_TREAT'
                  AND e.payload->>'event_type' = 'DIAG_TREAT'
                  AND e.event_date::date >= (%s::date - (%s || ' days')::interval)::date
                ORDER BY e.event_date DESC, a.farm_tag ASC
            """, (as_of_date, days))
            recent_treatments = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            SELECT
                a.animal_uuid::text AS animal_uuid,
                a.farm_tag,
                cms.current_group,
                cms.herd_status,
                e.event_date::date AS visit_date,
                COALESCE(e.payload->'fields'->>'סיבת זימון', '') AS reason,
                COALESCE(e.payload->'fields'->>'סוג זימון', '') AS visit_type,
                COALESCE(e.payload->'fields'->>'בוצע ביקור', '') AS completed
            FROM events_ledger e
            JOIN animals a ON a.animal_uuid = e.animal_uuid
            LEFT JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
            WHERE e.event_category = 'VET_VISIT_DETAIL'
              AND e.event_date::date = (
                  SELECT MAX(event_date::date) FROM events_ledger WHERE event_category = 'VET_VISIT_DETAIL'
              )
            ORDER BY a.farm_tag ASC
        """)
        vet_visit_details = [dict(r) for r in cur.fetchall()]

        return {
            "farm_id": farm_id,
            "window_days": days,
            "as_of_date": as_of_date,
            "vet_visits": vet_visits,
            "vet_visit_details": vet_visit_details,
            "recent_treatments": recent_treatments,
        }
    finally:
        conn.close()


@app.get("/api/farms/{farm_id}/animals")
def list_farm_animals(
    farm_id: str,
    group: str | None = None,
    marked_for_exit: bool | None = None,
    needs_review: bool | None = None,
    milking_only: bool = False,
    recently_treated: bool = False,
    search: str | None = None,
    herd_status: str = "ACTIVE",
):
    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        where_clauses = []
        params: list = []

        if herd_status and herd_status.upper() != "ALL":
            where_clauses.append("cms.herd_status = %s")
            params.append(herd_status.upper())

        if group:
            where_clauses.append("cms.current_group = %s")
            params.append(group)

        if marked_for_exit is not None:
            where_clauses.append("cms.marked_for_exit = %s")
            params.append(marked_for_exit)

        if needs_review is not None:
            where_clauses.append("cms.needs_review = %s")
            params.append(needs_review)

        if milking_only:
            where_clauses.append("(cms.last_daily_yield > 0 OR cms.weekly_ecm > 0 OR cms.current_group LIKE 'חולבות%%')")

        if recently_treated:
            where_clauses.append("""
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
            where_clauses.append("(a.farm_tag ILIKE %s OR COALESCE(a.gov_id, '') ILIKE %s)")
            params.extend([term, term])

        where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""

        cur.execute(f"""
            WITH latest_snap AS (
                SELECT DISTINCT ON (animal_uuid)
                    animal_uuid,
                    NULLIF(payload->>'lactation', '')::int AS lactation,
                    NULLIF(payload->>'days_in_milk', '')::int AS days_in_milk,
                    NULLIF(payload->>'days_pregnant', '')::int AS days_pregnant,
                    NULLIF(payload->>'last_scc', '')::numeric AS last_scc,
                    NULLIF(payload->>'age_months', '')::numeric AS age_months
                FROM events_ledger
                WHERE event_category = 'HERD_SNAPSHOT'
                ORDER BY animal_uuid, event_date DESC
            ),
            recent_diag AS (
                SELECT
                    animal_uuid,
                    COUNT(*) AS treatment_count_7d,
                    MAX(event_date::date) AS last_treatment_date
                FROM events_ledger
                WHERE event_category = 'DIAG_TREAT'
                  AND payload->>'event_type' = 'DIAG_TREAT'
                  AND event_date::date >= (
                      SELECT COALESCE(MAX(event_date::date), CURRENT_DATE) - INTERVAL '7 days'
                      FROM events_ledger
                      WHERE event_category = 'DIAG_TREAT'
                        AND payload->>'event_type' = 'DIAG_TREAT'
                  )
                GROUP BY animal_uuid
            )
            SELECT
                a.animal_uuid::text AS animal_uuid,
                a.farm_tag,
                a.gov_id,
                a.sex,
                a.birth_date,
                cms.herd_status,
                cms.current_group,
                cms.last_milk_date,
                cms.last_daily_yield,
                cms.weekly_ecm,
                cms.marked_for_exit,
                cms.needs_review,
                cms.review_reason,
                ls.lactation,
                ls.days_in_milk,
                ls.days_pregnant,
                ls.last_scc,
                ls.age_months,
                COALESCE(rd.treatment_count_7d, 0) AS treatment_count_7d,
                rd.last_treatment_date
            FROM animals a
            JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
            LEFT JOIN latest_snap ls ON ls.animal_uuid = a.animal_uuid
            LEFT JOIN recent_diag rd ON rd.animal_uuid = a.animal_uuid
            {where_sql}
            ORDER BY
                CASE WHEN a.farm_tag ~ '^\\d+$' THEN a.farm_tag::bigint ELSE 999999999 END ASC,
                a.farm_tag ASC
        """, params)
        animals = [dict(r) for r in cur.fetchall()]
        return {"farm_id": farm_id, "count": len(animals), "animals": animals}
    finally:
        conn.close()


@app.get("/api/farms/{farm_id}/animals/{farm_tag}")
def get_animal_card(farm_id: str, farm_tag: str):
    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT
                a.animal_uuid::text AS animal_uuid,
                a.gov_id,
                a.farm_tag,
                a.rfid_chip,
                a.dam_gov_id,
                a.birth_date,
                a.sex,
                a.breed,
                cms.herd_status,
                cms.current_group,
                cms.last_milk_date,
                cms.last_daily_yield,
                cms.weekly_ecm,
                cms.last_milk_source,
                cms.marked_for_exit,
                cms.needs_review,
                cms.review_reason,
                cms.updated_at
            FROM animals a
            JOIN cattle_master_state cms ON a.animal_uuid = cms.animal_uuid
            WHERE a.farm_tag = %s
            ORDER BY (cms.herd_status = 'ACTIVE') DESC, a.updated_at DESC
            LIMIT 1
        """, (farm_tag.strip(),))
        cow = cur.fetchone()
        if not cow:
            raise HTTPException(status_code=404, detail=f"Cow {farm_tag} not found in farm {farm_id}")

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
            SELECT
                event_id::text AS event_id,
                event_category,
                event_date::date AS date,
                source_system,
                numeric_value,
                payload
            FROM v_canonical_events
            WHERE animal_uuid = %s::uuid
            ORDER BY event_date DESC
            LIMIT 40
        """, (cow_dict["animal_uuid"],))
        history = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            SELECT
                report_at,
                report_date,
                report_slot,
                daily_yield,
                total_milk_yield,
                ecm_today,
                ecm_lactation,
                daily_fat,
                daily_protein,
                peak_milk_yield,
                persistency_pct,
                rumination_minutes,
                eating_minutes,
                iof_21_49,
                iof_21_70,
                dry_quarter
            FROM afimilk_daily_metrics
            WHERE animal_uuid = %s::uuid
            ORDER BY report_at DESC
            LIMIT 10
        """, (cow_dict["animal_uuid"],))
        afimilk_metrics = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            SELECT report_date, daily_rumination_min, daily_eating_min,
                   rumin_deviation_pct, eating_deviation_pct, source_name
            FROM afimilk_rumination_history
            WHERE animal_uuid = %s::uuid
            ORDER BY report_date DESC
            LIMIT 30
        """, (cow_dict["animal_uuid"],))
        rumination_history = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            SELECT milk_date, lactation, days_in_milk, group_name, milk_kg, milkings_count
            FROM noa_daily_milk
            WHERE animal_uuid = %s::uuid
            ORDER BY milk_date DESC
            LIMIT 30
        """, (cow_dict["animal_uuid"],))
        noa_milk_history = [dict(r) for r in cur.fetchall()]
        return {
            "farm_id": farm_id,
            "cow": cow_dict,
            "recent_events": history,
            "afimilk_metrics": afimilk_metrics,
            "rumination_history": rumination_history,
            "noa_milk_history": noa_milk_history,
        }
    finally:
        conn.close()


@app.get("/api/farms/{farm_id}/reference-tables")
def get_reference_tables(farm_id: str):
    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT EXISTS (
                SELECT 1 FROM information_schema.tables
                WHERE table_name = 'farm_reference_tables'
            ) AS has_tbl
        """)
        if not cur.fetchone()["has_tbl"]:
            loaded = []
        else:
            cur.execute("""
                SELECT table_key, catalog_name, title, hebrew_name, command_id,
                       headers, row_count, report_date, source_file, updated_at
                FROM farm_reference_tables
                ORDER BY table_key ASC
            """)
            loaded = [dict(r) for r in cur.fetchall()]
        catalog = load_ref_catalog()
        return {
            "farm_id": farm_id,
            "loaded_count": len(loaded),
            "catalog_total": len(catalog),
            "tables": loaded,
        }
    finally:
        conn.close()


@app.get("/api/farms/{farm_id}/reference-tables/{table_key}")
def get_reference_table_rows(farm_id: str, table_key: str, search: str | None = None):
    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT table_key, catalog_name, title, hebrew_name, command_id,
                   headers, row_count, report_date, source_file, updated_at
            FROM farm_reference_tables
            WHERE table_key = %s
        """, (table_key.strip().lower(),))
        meta = cur.fetchone()
        if not meta:
            raise HTTPException(status_code=404, detail=f"Reference table '{table_key}' not loaded yet")

        if search and search.strip():
            term = f"%{search.strip()}%"
            cur.execute("""
                SELECT row_index, item_code, item_name, is_active, row_data
                FROM farm_reference_rows
                WHERE table_key = %s
                  AND (COALESCE(item_code, '') ILIKE %s OR COALESCE(item_name, '') ILIKE %s OR row_data::text ILIKE %s)
                ORDER BY row_index ASC
            """, (meta["table_key"], term, term, term))
        else:
            cur.execute("""
                SELECT row_index, item_code, item_name, is_active, row_data
                FROM farm_reference_rows
                WHERE table_key = %s
                ORDER BY row_index ASC
            """, (meta["table_key"],))
        rows = [dict(r) for r in cur.fetchall()]
        return {"farm_id": farm_id, "table": dict(meta), "count": len(rows), "rows": rows}
    finally:
        conn.close()


@app.get("/api/farms/{farm_id}/history-coverage")
def get_history_coverage(farm_id: str):
    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT
                COUNT(*) AS total_animals,
                COUNT(*) FILTER (WHERE herd_status = 'ACTIVE') AS active_animals,
                COUNT(*) FILTER (WHERE herd_status = 'EXITED') AS exited_animals,
                MIN(birth_date) AS earliest_birth_date
            FROM animals
        """)
        animal_stats = dict(cur.fetchone())

        cur.execute("""
            SELECT
                COUNT(*) AS total_events,
                MIN(event_date::date) AS earliest_event_date,
                MAX(event_date::date) AS latest_event_date,
                COUNT(DISTINCT animal_uuid) AS distinct_animals_with_events
            FROM events_ledger
        """)
        event_stats = dict(cur.fetchone())

        cur.execute("""
            SELECT
                EXTRACT(YEAR FROM event_date)::int AS year,
                COUNT(*) AS event_count,
                COUNT(DISTINCT animal_uuid) AS distinct_animals
            FROM events_ledger
            GROUP BY 1
            ORDER BY 1 DESC
        """)
        by_year = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            SELECT COUNT(*) AS rows, MIN(report_date) AS min_date, MAX(report_date) AS max_date
            FROM afimilk_daily_metrics
        """)
        afi_stats = dict(cur.fetchone())

        cur.execute("""
            SELECT COUNT(*) AS rows, MIN(report_date) AS min_date, MAX(report_date) AS max_date,
                   COUNT(DISTINCT animal_uuid) AS distinct_animals
            FROM afimilk_rumination_history
        """)
        rum_stats = dict(cur.fetchone())

        cur.execute("""
            SELECT COUNT(*) AS rows, MIN(milk_date) AS min_date, MAX(milk_date) AS max_date,
                   COUNT(DISTINCT animal_uuid) AS distinct_animals
            FROM noa_daily_milk
        """)
        milkdaily_stats = dict(cur.fetchone())

        return {
            "farm_id": farm_id,
            "retention_policy": "PERMANENT_APPEND_ONLY_MIN_5_YEARS",
            "target_years": 5,
            "animals": animal_stats,
            "events": event_stats,
            "events_by_year": by_year,
            "afimilk": afi_stats,
            "afimilk_rumination_history": rum_stats,
            "noa_daily_milk": milkdaily_stats,
        }
    finally:
        conn.close()


@app.get("/api/farms/{farm_id}/onboarding-status")
def get_onboarding_status(farm_id: str):
    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT COUNT(*) AS cnt, MAX(ingested_at) AS last_at, MAX(file_name) AS last_file
            FROM ingestions_log
            WHERE file_type = 'NOA_HERD_ALL' AND status = 'VERIFIED'
        """)
        herd_all = dict(cur.fetchone())
        cur.execute("""
            SELECT COUNT(*) AS cnt
            FROM ingestions_log
            WHERE file_type = 'NOA_HERD' AND status = 'VERIFIED'
        """)
        herd_daily = dict(cur.fetchone())
        done = bool((herd_all.get("cnt") or 0) > 0)
        return {
            "farm_id": farm_id,
            "herd_all_bootstrap_done": done,
            "farm_ready": done,
            "herd_all_verified_count": herd_all.get("cnt") or 0,
            "herd_all_last_file": herd_all.get("last_file"),
            "herd_all_last_ingested_at": herd_all.get("last_at"),
            "herd_daily_verified_count": herd_daily.get("cnt") or 0,
        }
    finally:
        conn.close()


class AskRequest(BaseModel):
    question: str
    session_id: str | None = None


class CreateSessionRequest(BaseModel):
    title: str | None = None


@app.get("/api/farms/{farm_id}/chat/sessions")
def get_farm_chat_sessions(farm_id: str, days: int = 14):
    if farm_id != "0320013":
        raise HTTPException(status_code=403, detail="Unauthorized or unknown farm_id")
    sessions = list_chat_sessions(farm_id=farm_id, days=days)
    return {"farm_id": farm_id, "days": days, "sessions": sessions}


@app.post("/api/farms/{farm_id}/chat/sessions")
def create_farm_chat_session(farm_id: str, req: CreateSessionRequest | None = None):
    if farm_id != "0320013":
        raise HTTPException(status_code=403, detail="Unauthorized or unknown farm_id")
    sess = create_chat_session(farm_id=farm_id, title=(req.title if req else None))
    return {"farm_id": farm_id, "session": sess}


@app.get("/api/farms/{farm_id}/chat/sessions/{session_id}")
def get_farm_chat_session_detail(farm_id: str, session_id: str, days: int = 14):
    if farm_id != "0320013":
        raise HTTPException(status_code=403, detail="Unauthorized or unknown farm_id")
    detail = get_chat_session_messages(farm_id=farm_id, session_id=session_id, days=days)
    if not detail:
        raise HTTPException(status_code=404, detail="Chat session not found")
    return {"farm_id": farm_id, **detail}


@app.post("/api/farms/{farm_id}/ask")
def ask_farm_agent(farm_id: str, req: AskRequest):
    if farm_id != "0320013":
        raise HTTPException(status_code=403, detail="Unauthorized or unknown farm_id")
    result = ask_bakai_chat(question=req.question, farm_id=farm_id, session_id=req.session_id)
    return {"farm_id": farm_id, "question": req.question, **result}


@app.get("/")
def serve_chat_ui():
    return FileResponse("frontend/index.html")


INBOX_DIR = Path("backend/received_files")
INBOX_DIR.mkdir(parents=True, exist_ok=True)
NOA_EVENT_REPORT_TYPES = {layout.prefix.rstrip("_").lower() for layout in NOA_EVENT_LAYOUTS}
_BG_INGEST_LOCK = threading.Lock()


def _run_background_ingestion(saved_path: Path, farm_id: str, report_type: str) -> None:
    """Dispatch a verified upload to the appropriate ingestion module in a serialized worker queue."""
    rtype = report_type.strip().lower()
    logger.info(
        "[INGEST_BG] Queued/starting background ingestion farm_id=%s report_type=%s file=%s",
        farm_id,
        report_type,
        saved_path.name,
    )
    try:
        with _BG_INGEST_LOCK:
            if rtype in ("noa_herd_all", "noa_herd"):
                result = ingest_noa_herd_workbook(saved_path)
                logger.info("[INGEST_BG] Completed ingest_noa_herd (%s) file=%s result=%s", rtype, saved_path.name, result)
            elif rtype in NOA_EVENT_REPORT_TYPES:
                result = ingest_noa_events_workbook(saved_path)
                logger.info("[INGEST_BG] Completed ingest_noa_events file=%s result=%s", saved_path.name, result)
            elif rtype == "icba_milk":
                result = ingest_icba_file(saved_path)
                logger.info("[INGEST_BG] Completed ingest_icba file=%s result=%s", saved_path.name, result)
            elif rtype in ("afimilk_feed_efficiency", "afimilk_feed") or (
                saved_path.suffix.lower() == ".csv" and "יעילות הזנה" in saved_path.name
            ):
                result = ingest_afimilk_csv(saved_path)
                logger.info("[INGEST_BG] Completed ingest_afimilk file=%s result=%s", saved_path.name, result)
            elif rtype in ("afimilk_eat_rumin", "afimilk_distress", "afimilk_ingestion_data") or (
                saved_path.suffix.lower() == ".csv"
                and (
                    "אכילה ורומינציה" in saved_path.name
                    or "במצוקה" in saved_path.name
                    or saved_path.name.lower().startswith("ingestion_data")
                )
            ):
                result = ingest_afimilk_savefile_csv(saved_path)
                logger.info("[INGEST_BG] Completed ingest_afimilk_savefile file=%s result=%s", saved_path.name, result)
            elif rtype == "noa_milkdaily":
                result = ingest_noa_milkdaily_workbook(saved_path)
                logger.info("[INGEST_BG] Completed ingest_noa_milkdaily file=%s result=%s", saved_path.name, result)
            elif rtype == "noa_ref" or (saved_path.suffix.lower() == ".xlsx" and saved_path.name.lower().startswith("noa_ref_")):
                result = ingest_noa_ref_workbook(saved_path)
                logger.info("[INGEST_BG] Completed ingest_noa_ref file=%s result=%s", saved_path.name, result)
            elif saved_path.suffix.lower() == ".xlsx":
                lower_name = saved_path.name.lower()
                if lower_name.startswith("noa_herd_all_"):
                    result = ingest_noa_herd_workbook(saved_path)
                    logger.info(
                        "[INGEST_BG] Completed ingest_noa_herd (noa_herd_all filename match) file=%s result=%s",
                        saved_path.name,
                        result,
                    )
                elif lower_name.startswith("noa_herd_"):
                    result = ingest_noa_herd_workbook(saved_path)
                    logger.info(
                        "[INGEST_BG] Completed ingest_noa_herd (filename match) file=%s result=%s",
                        saved_path.name,
                        result,
                    )
                elif lower_name.startswith("noa_milkdaily_"):
                    result = ingest_noa_milkdaily_workbook(saved_path)
                    logger.info(
                        "[INGEST_BG] Completed ingest_noa_milkdaily (filename match) file=%s result=%s",
                        saved_path.name,
                        result,
                    )
                elif any(lower_name.startswith(layout.prefix) for layout in NOA_EVENT_LAYOUTS):
                    result = ingest_noa_events_workbook(saved_path)
                    logger.info(
                        "[INGEST_BG] Completed ingest_noa_events (filename match) file=%s result=%s",
                        saved_path.name,
                        result,
                    )
                else:
                    status = ingest_noa_export_file(saved_path, report_type)
                    logger.info(
                        "[INGEST_BG] Completed ingest_noa_export file=%s report_type=%s status=%s",
                        saved_path.name,
                        report_type,
                        status,
                    )
            else:
                logger.info(
                    "[INGEST_BG] Skipping automatic ingestion for report_type=%s file=%s",
                    report_type,
                    saved_path.name,
                )
    except Exception:
        logger.exception(
            "[INGEST_BG] Failed background ingestion farm_id=%s report_type=%s file=%s",
            farm_id,
            report_type,
            saved_path.name,
        )


@app.post("/api/farms/{farm_id}/ingest")
async def ingest_farm_file(
    farm_id: str,
    background_tasks: BackgroundTasks,
    report_type: str = Form(...),
    expected_sha256: str = Form(...),
    file: UploadFile = File(...),
):
    if farm_id != "0320013":
        raise HTTPException(status_code=403, detail="Unauthorized or unknown farm_id")

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Empty file rejected")

    actual_sha256 = hashlib.sha256(content).hexdigest()
    if actual_sha256.lower() != expected_sha256.lower():
        raise HTTPException(status_code=422, detail="SHA-256 checksum mismatch")

    safe_filename = Path(file.filename or "upload.bin").name
    farm_dir = INBOX_DIR / farm_id / report_type
    farm_dir.mkdir(parents=True, exist_ok=True)
    saved_path = farm_dir / safe_filename
    saved_path.write_bytes(content)

    background_tasks.add_task(_run_background_ingestion, saved_path, farm_id, report_type)
    logger.info(
        "[INGEST] Verified file and queued background ingestion: farm_id=%s report_type=%s file=%s sha256=%s",
        farm_id,
        report_type,
        safe_filename,
        actual_sha256[:12],
    )

    return {
        "status": "VERIFIED_RECEIVED",
        "farm_id": farm_id,
        "report_type": report_type,
        "filename": safe_filename,
        "bytes": len(content),
        "sha256": actual_sha256,
    }


# === BakAI-II Remote Robot Control & Job Queue ===
def _get_robot_db():
    db_url = os.getenv("DATABASE_URL") or os.getenv("NEON_DATABASE_URL")
    if not db_url:
        raise HTTPException(status_code=500, detail="Database URL not configured")
    conn = psycopg2.connect(db_url)
    with conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS robot_jobs (
                id SERIAL PRIMARY KEY,
                farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
                script_name VARCHAR(100) NOT NULL,
                script_content TEXT NOT NULL,
                status VARCHAR(20) NOT NULL DEFAULT 'pending',
                log_output TEXT,
                created_at TIMESTAMP DEFAULT NOW(),
                completed_at TIMESTAMP
            );
        """)
    conn.commit()
    return conn


def _verify_robot_token(x_api_key: str = Header(default=None)):
    expected = os.getenv("API_KEY") or os.getenv("AGENT_API_KEY") or os.getenv("BAKAI_API_KEY")
    if expected and x_api_key != expected:
        raise HTTPException(status_code=401, detail="Invalid API Key")


class RobotJobCreate(BaseModel):
    farm_id: str = "0320013"
    script_name: str
    script_content: str


class RobotJobResult(BaseModel):
    status: str
    log_output: str


@app.post("/api/robot/jobs")
def create_robot_job(job: RobotJobCreate, x_api_key: str = Header(default=None)):
    _verify_robot_token(x_api_key)
    conn = _get_robot_db()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "INSERT INTO robot_jobs (farm_id, script_name, script_content, status) VALUES (%s, %s, %s, 'pending') RETURNING id, farm_id, script_name, status, created_at;",
                (job.farm_id, job.script_name, job.script_content),
            )
            row = cur.fetchone()
        conn.commit()
        return dict(row)
    finally:
        conn.close()


@app.get("/api/robot/jobs/next")
def get_next_robot_job(farm_id: str = "0320013", x_api_key: str = Header(default=None)):
    _verify_robot_token(x_api_key)
    conn = _get_robot_db()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT id, farm_id, script_name, script_content FROM robot_jobs WHERE farm_id = %s AND status = 'pending' ORDER BY id ASC LIMIT 1;",
                (farm_id,),
            )
            row = cur.fetchone()
            if not row:
                return {"job": None}
            cur.execute("UPDATE robot_jobs SET status = 'running' WHERE id = %s;", (row["id"],))
        conn.commit()
        return {"job": dict(row)}
    finally:
        conn.close()


@app.post("/api/robot/jobs/{job_id}/result")
def submit_robot_job_result(job_id: int, res: RobotJobResult, x_api_key: str = Header(default=None)):
    _verify_robot_token(x_api_key)
    conn = _get_robot_db()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "UPDATE robot_jobs SET status = %s, log_output = %s, completed_at = NOW() WHERE id = %s RETURNING id, status, completed_at;",
                (res.status, res.log_output, job_id),
            )
            row = cur.fetchone()
        conn.commit()
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        return dict(row)
    finally:
        conn.close()


@app.get("/api/robot/jobs/latest-log")
def get_latest_robot_log(farm_id: str = "0320013"):
    conn = _get_robot_db()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT id, script_name, status, log_output, created_at, completed_at FROM robot_jobs WHERE farm_id = %s ORDER BY id DESC LIMIT 1;",
                (farm_id,),
            )
            row = cur.fetchone()
        return dict(row) if row else {"message": "No jobs found"}
    finally:
        conn.close()
