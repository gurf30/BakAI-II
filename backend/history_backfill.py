"""Multi-farm automatic historical backfill detection and queue API for newly arrived / pension-returned cows."""
from __future__ import annotations

import datetime as dt
import logging
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request
from psycopg2.extras import Json
from pydantic import BaseModel

from backend.auth import (
    is_trusted_local_or_agent_request,
    require_farm_access,
    resolve_farm_db_conn,
)

logger = logging.getLogger("bakai.history_backfill")

router = APIRouter(prefix="/api/farms/{farm_id}/backfill-jobs", tags=["history-backfill"])

MIN_BACKFILL_DATE = dt.date(2016, 1, 1)
DEFAULT_LOOKBACK_DAYS = 365 * 4
RECENT_COOLDOWN_DAYS = 7


def _ensure_history_backfill_schema(cur) -> None:
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS cow_history_backfill_queue (
            id SERIAL PRIMARY KEY,
            farm_id VARCHAR(20) NOT NULL,
            animal_uuid UUID NOT NULL,
            farm_tag VARCHAR(40) NOT NULL,
            trigger_reason VARCHAR(60) NOT NULL,
            from_date DATE NOT NULL,
            to_date DATE NOT NULL,
            needs_milk_daily BOOLEAN NOT NULL DEFAULT FALSE,
            status VARCHAR(20) NOT NULL DEFAULT 'pending',
            details_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            covered_from_date DATE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            completed_at TIMESTAMPTZ,
            UNIQUE (farm_id, animal_uuid)
        );
        """
    )
    cur.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_cow_hist_backfill_farm_status
        ON cow_history_backfill_queue (farm_id, status, from_date);
        """
    )


def _to_int(val: Any) -> int:
    try:
        if val is None or val == "":
            return 0
        return int(float(str(val).strip()))
    except Exception:
        return 0


def _to_float(val: Any) -> float | None:
    try:
        if val is None or val == "":
            return None
        return float(str(val).strip())
    except Exception:
        return None


def _compute_needed_from_date(
    birth_date: dt.date | None,
    age_months: float | None,
    snap_date: dt.date | None,
    today: dt.date,
) -> dt.date:
    if birth_date:
        raw_from = birth_date - dt.timedelta(days=7)
    elif age_months and age_months > 0:
        anchor = snap_date or today
        raw_from = anchor - dt.timedelta(days=round(age_months * 30.4375) + 14)
    else:
        raw_from = today - dt.timedelta(days=DEFAULT_LOOKBACK_DAYS)
    max_from = today - dt.timedelta(days=35)
    return max(MIN_BACKFILL_DATE, min(raw_from, max_from))


def detect_and_queue_history_backfills(cur, farm_id: str) -> dict[str, Any]:
    """Scan a farm's active herd and enqueue full birth-to-date history backfills for newcomer/pension/gap cows."""
    _ensure_history_backfill_schema(cur)
    today = dt.date.today()

    cur.execute(
        """
        WITH latest_snap AS (
            SELECT DISTINCT ON (e.animal_uuid)
                   e.animal_uuid,
                   e.event_date::date AS snap_date,
                   e.payload
            FROM events_ledger e
            WHERE e.event_category = 'HERD_SNAPSHOT'
            ORDER BY e.animal_uuid, e.event_date DESC
        ),
        ev_stats AS (
            SELECT e.animal_uuid,
                   MAX(e.event_date::date) FILTER (
                       WHERE e.event_category = 'NOA_EVENT'
                         AND COALESCE(e.payload->>'event_type', e.payload->'fields'->>'סוג ארוע', '') = 'כניסות'
                   ) AS latest_entry_dt,
                   COUNT(*) FILTER (WHERE e.event_category IN ('INSEM', 'INSEMINATION')) AS insem_cnt,
                   COUNT(*) FILTER (WHERE e.event_category = 'CALVING') AS calv_cnt,
                   COUNT(*) FILTER (WHERE e.event_category = 'ABORTION') AS abort_cnt,
                   COUNT(*) FILTER (
                       WHERE e.event_category NOT IN (
                           'HERD_SNAPSHOT', 'HERD_ALL_SNAPSHOT', 'MILKING', 'AFIMILK_DISTRESS', 'VET_VISIT_DETAIL'
                       )
                   ) AS non_snap_cnt
            FROM events_ledger e
            GROUP BY e.animal_uuid
        )
        SELECT a.animal_uuid::text AS animal_uuid,
               a.farm_tag,
               a.birth_date,
               ls.snap_date,
               ls.payload AS snap_payload,
               COALESCE(es.latest_entry_dt, NULL) AS latest_entry_dt,
               COALESCE(es.insem_cnt, 0) AS insem_cnt,
               COALESCE(es.calv_cnt, 0) AS calv_cnt,
               COALESCE(es.abort_cnt, 0) AS abort_cnt,
               COALESCE(es.non_snap_cnt, 0) AS non_snap_cnt,
               q.status AS q_status,
               q.covered_from_date AS q_covered_from,
               q.completed_at AS q_completed_at,
               q.updated_at AS q_updated_at
        FROM animals a
        JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
        LEFT JOIN latest_snap ls ON ls.animal_uuid = a.animal_uuid
        LEFT JOIN ev_stats es ON es.animal_uuid = a.animal_uuid
        LEFT JOIN cow_history_backfill_queue q
               ON q.farm_id = %s AND q.animal_uuid = a.animal_uuid
        WHERE cms.herd_status = 'ACTIVE'
        ORDER BY a.farm_tag;
        """,
        (farm_id,),
    )
    candidates = cur.fetchall()

    queued: list[dict[str, Any]] = []
    cooldown_cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=RECENT_COOLDOWN_DAYS)

    for row in candidates:
        snap = row.get("snap_payload") or {}
        age_months = _to_float(snap.get("age_months"))
        snap_lac = _to_int(snap.get("lactation"))
        snap_insem = _to_int(snap.get("last_insemination_no"))
        snap_preg = _to_int(snap.get("days_pregnant"))

        insem_cnt = int(row.get("insem_cnt") or 0)
        calv_cnt = int(row.get("calv_cnt") or 0)
        abort_cnt = int(row.get("abort_cnt") or 0)
        non_snap_cnt = int(row.get("non_snap_cnt") or 0)
        latest_entry_dt = row.get("latest_entry_dt")

        q_status = row.get("q_status")
        q_completed_at = row.get("q_completed_at")
        q_updated_at = row.get("q_updated_at")
        q_covered_from = row.get("q_covered_from")

        has_missing_insem = snap_insem > insem_cnt
        has_missing_first_calv = bool(
            snap_lac > 0
            and (calv_cnt + abort_cnt) == 0
            and (row.get("birth_date") is None or row["birth_date"] >= (today - dt.timedelta(days=DEFAULT_LOOKBACK_DAYS)))
        )
        is_recent_entry = bool(latest_entry_dt is not None and latest_entry_dt >= (today - dt.timedelta(days=45)))
        has_unbackfilled_entry = bool(
            latest_entry_dt is not None
            and (q_completed_at is None or latest_entry_dt > q_completed_at.date())
            and (is_recent_entry or non_snap_cnt <= 4 or has_missing_insem)
            and (
                (age_months is not None and age_months >= 1.5)
                or snap_lac > 0
                or snap_insem > 0
                or snap_preg > 0
                or non_snap_cnt <= 4
            )
        )
        has_empty_adult = bool((age_months is not None and age_months >= 2.0) and non_snap_cnt == 0)

        reason = None
        if has_unbackfilled_entry:
            reason = "pension_or_entry"
        elif has_missing_insem or has_missing_first_calv:
            reason = "history_gap"
        elif has_empty_adult:
            reason = "new_in_herd"

        if not reason:
            continue

        # Already queued/running -> keep updating date window if needed, don't duplicate
        # Already done/failed recently without a newer entry event -> respect cooldown unless covered_from was narrower
        needed_from = _compute_needed_from_date(
            row.get("birth_date"), age_months, row.get("snap_date"), today
        )
        if q_status in ("done", "failed") and not has_unbackfilled_entry:
            recently_tried = bool(
                (q_completed_at and q_completed_at > cooldown_cutoff)
                or (q_status == "failed" and q_updated_at and q_updated_at > cooldown_cutoff)
            )
            already_covered = bool(q_covered_from and q_covered_from <= needed_from and q_status == "done")
            if recently_tried or already_covered:
                continue

        if q_status == "running":
            continue

        needs_milk = snap_lac >= 1
        details = {
            "age_months": age_months,
            "birth_date": row["birth_date"].isoformat() if row.get("birth_date") else None,
            "latest_entry_date": latest_entry_dt.isoformat() if latest_entry_dt else None,
            "snap_lactation": snap_lac,
            "recorded_calvings": calv_cnt,
            "snap_insem_no": snap_insem,
            "recorded_insems": insem_cnt,
            "non_snap_events": non_snap_cnt,
        }

        cur.execute(
            """
            INSERT INTO cow_history_backfill_queue (
                farm_id, animal_uuid, farm_tag, trigger_reason,
                from_date, to_date, needs_milk_daily, status, details_json, updated_at
            ) VALUES (%s, %s::uuid, %s, %s, %s, %s, %s, 'pending', %s, NOW())
            ON CONFLICT (farm_id, animal_uuid) DO UPDATE SET
                farm_tag = EXCLUDED.farm_tag,
                trigger_reason = EXCLUDED.trigger_reason,
                from_date = LEAST(cow_history_backfill_queue.from_date, EXCLUDED.from_date),
                to_date = EXCLUDED.to_date,
                needs_milk_daily = cow_history_backfill_queue.needs_milk_daily OR EXCLUDED.needs_milk_daily,
                status = CASE
                    WHEN cow_history_backfill_queue.status = 'running' THEN 'running'
                    ELSE 'pending'
                END,
                details_json = EXCLUDED.details_json,
                updated_at = NOW();
            """,
            (
                farm_id,
                row["animal_uuid"],
                row["farm_tag"],
                reason,
                needed_from,
                today,
                needs_milk,
                Json(details),
            ),
        )
        queued.append(
            {
                "farm_tag": row["farm_tag"],
                "trigger_reason": reason,
                "from_date": needed_from.isoformat(),
                "needs_milk_daily": needs_milk,
                "details": details,
            }
        )

    return {"farm_id": farm_id, "queued_or_updated": len(queued), "cows": queued}


def sync_farm_backfill_queue(farm_id: str) -> dict[str, Any]:
    """Open the farm's DB connection and run automatic newcomer/pension backfill detection."""
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            res = detect_and_queue_history_backfills(cur, farm_id)
        conn.commit()
        return res
    except Exception:
        conn.rollback()
        logger.exception("[BACKFILL_DETECT] Failed for farm_id=%s", farm_id)
        return {"farm_id": farm_id, "queued_or_updated": 0, "error": True}
    finally:
        conn.close()


def _verify_agent_or_farm_user(
    request: Request, farm_id: str, x_api_key: str | None, *, allow_viewer: bool = False
) -> None:
    if is_trusted_local_or_agent_request(request, x_api_key, farm_id):
        return
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=allow_viewer)


@router.get("/pending")
def get_pending_backfill_job(
    farm_id: str,
    request: Request,
    refresh: bool = True,
    x_api_key: str | None = Header(default=None),
):
    """Return a consolidated historical backfill batch for this farm's edge robot."""
    _verify_agent_or_farm_user(request, farm_id, x_api_key, allow_viewer=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            _ensure_history_backfill_schema(cur)
            if refresh:
                detect_and_queue_history_backfills(cur, farm_id)
            cur.execute(
                """
                SELECT id, farm_tag, trigger_reason, from_date, to_date, needs_milk_daily, details_json, status
                FROM cow_history_backfill_queue
                WHERE farm_id = %s AND status IN ('pending', 'running')
                ORDER BY from_date ASC, farm_tag ASC;
                """,
                (farm_id,),
            )
            rows = [dict(r) for r in cur.fetchall()]
        conn.commit()
        pending_rows = [r for r in rows if r["status"] == "pending"]
        if not pending_rows:
            return {"farm_id": farm_id, "has_pending": False, "job": None}

        min_from = min(r["from_date"] for r in pending_rows)
        max_to = max(r["to_date"] for r in pending_rows)
        reports = ["Exits", "Calvings", "Abortions", "DryOff", "Insem", "DiagTreat", "AllEvents"]
        if any(r["needs_milk_daily"] for r in pending_rows):
            reports.append("MilkDaily")

        return {
            "farm_id": farm_id,
            "has_pending": True,
            "job": {
                "job_ids": [r["id"] for r in pending_rows],
                "from_date": min_from.isoformat(),
                "to_date": max_to.isoformat(),
                "reports": reports,
                "cow_count": len(pending_rows),
                "cows": [
                    {
                        "id": r["id"],
                        "farm_tag": r["farm_tag"],
                        "trigger_reason": r["trigger_reason"],
                        "from_date": r["from_date"].isoformat(),
                        "needs_milk_daily": bool(r["needs_milk_daily"]),
                        "details": r["details_json"],
                    }
                    for r in pending_rows
                ],
            },
        }
    finally:
        conn.close()


class BackfillClaimBody(BaseModel):
    job_ids: list[int] | None = None


class BackfillCompleteBody(BaseModel):
    job_ids: list[int] | None = None
    status: str = "done"
    log_output: str | None = None


@router.post("/claim")
def claim_backfill_jobs(
    farm_id: str,
    body: BackfillClaimBody,
    request: Request,
    x_api_key: str | None = Header(default=None),
):
    _verify_agent_or_farm_user(request, farm_id, x_api_key)
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            _ensure_history_backfill_schema(cur)
            if body.job_ids:
                cur.execute(
                    """
                    UPDATE cow_history_backfill_queue
                    SET status = 'running', updated_at = NOW()
                    WHERE farm_id = %s AND id = ANY(%s) AND status = 'pending'
                    RETURNING id;
                    """,
                    (farm_id, body.job_ids),
                )
            else:
                cur.execute(
                    """
                    UPDATE cow_history_backfill_queue
                    SET status = 'running', updated_at = NOW()
                    WHERE farm_id = %s AND status = 'pending'
                    RETURNING id;
                    """,
                    (farm_id,),
                )
            claimed = [r["id"] for r in cur.fetchall()]
        conn.commit()
        return {"farm_id": farm_id, "claimed_ids": claimed}
    finally:
        conn.close()


@router.post("/complete")
def complete_backfill_jobs(
    farm_id: str,
    body: BackfillCompleteBody,
    request: Request,
    x_api_key: str | None = Header(default=None),
):
    _verify_agent_or_farm_user(request, farm_id, x_api_key)
    st = str(body.status or "done").strip().lower()
    if st not in ("done", "failed", "pending"):
        raise HTTPException(status_code=400, detail="Invalid status")
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            _ensure_history_backfill_schema(cur)
            log_note = (body.log_output or "")[:2000]
            where_ids = "AND id = ANY(%s)" if body.job_ids else "AND status IN ('pending', 'running')"
            query_params: list[Any] = [st, st, st, log_note, log_note, farm_id]
            if body.job_ids:
                query_params.append(body.job_ids)
            cur.execute(
                f"""
                UPDATE cow_history_backfill_queue
                SET status = %s,
                    completed_at = CASE WHEN %s = 'done' THEN NOW() ELSE completed_at END,
                    covered_from_date = CASE
                        WHEN %s = 'done' THEN LEAST(COALESCE(covered_from_date, from_date), from_date)
                        ELSE covered_from_date
                    END,
                    details_json = CASE
                        WHEN %s <> '' THEN jsonb_set(details_json, '{{last_log}}', to_jsonb(%s::text), TRUE)
                        ELSE details_json
                    END,
                    updated_at = NOW()
                WHERE farm_id = %s {where_ids}
                RETURNING id;
                """,
                query_params,
            )
            updated = [r["id"] for r in cur.fetchall()]
        conn.commit()
        return {"farm_id": farm_id, "status": st, "updated_ids": updated}
    finally:
        conn.close()


@router.get("")
def list_backfill_jobs(
    farm_id: str,
    request: Request,
    x_api_key: str | None = Header(default=None),
):
    _verify_agent_or_farm_user(request, farm_id, x_api_key, allow_viewer=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            _ensure_history_backfill_schema(cur)
            cur.execute(
                """
                SELECT id, farm_tag, trigger_reason, from_date::text, to_date::text,
                       needs_milk_daily, status, covered_from_date::text,
                       created_at::text, updated_at::text, completed_at::text, details_json
                FROM cow_history_backfill_queue
                WHERE farm_id = %s
                ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'running' THEN 1 WHEN 'failed' THEN 2 ELSE 3 END,
                         updated_at DESC
                LIMIT 200;
                """,
                (farm_id,),
            )
            rows = [dict(r) for r in cur.fetchall()]
        return {"farm_id": farm_id, "items": rows}
    finally:
        conn.close()
