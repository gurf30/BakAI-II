"""Atomic queue, sync, claim, and report for NOA 10031 Body Condition Score (BCS) entry robot.

Supports two sources into NOA 10031 (הערכות מצב גופני -> בחירת פרות להערכת מצב גופני):
1. `vet` (`eval_mode='מקצועי'`, `evaluator_name='ביקור רופא'`):
   Synced automatically when vet visit summary is finalized (`finish_vet_visit`) or on demand.
2. `cattleeye` (`eval_mode='עצמאי'`, `evaluator_name='קאטלאיי'`):
   Synced weekly during off-hours (3-day CattleEye BCS average rounded to nearest 0.25 step in [1.00..5.00]).
"""
from __future__ import annotations

import datetime as dt
import re
import uuid
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from backend.auth import is_trusted_local_or_agent_request, require_farm_access, resolve_farm_db_conn

try:
    IL_TZ = ZoneInfo("Asia/Jerusalem")
except Exception:
    IL_TZ = dt.timezone(dt.timedelta(hours=2))

router = APIRouter(prefix="/api/farms/{farm_id}/robot/bcs", tags=["robot-bcs"])

_SCHEMA_READY: set[str] = set()
OUTCOMES = (
    "prepared_no_save",
    "save_attempted",
    "saved_form_closed",
    "duplicate_skipped",
    "failed",
)


def _today_il() -> dt.date:
    return dt.datetime.now(IL_TZ).date()


def _digits(v: Any) -> str:
    return re.sub(r"\D", "", str(v or ""))


def _round_bcs_quarter(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        num = float(str(val).strip().replace(",", ".").replace(":", "."))
    except Exception:
        return None
    if num < 1.0 or num > 5.0:
        return None
    q = round(num * 4.0) / 4.0
    if q < 1.0 or q > 5.0:
        return None
    return round(q, 2)


def ensure_bcs_outbox_schema(cur, farm_id: str | None = None) -> None:
    key = str(farm_id or "__default__")
    if key in _SCHEMA_READY:
        return
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS noa_bcs_outbox (
            outbox_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            farm_id TEXT NOT NULL,
            cow_number TEXT NOT NULL,
            eval_date DATE NOT NULL,
            bcs_score NUMERIC(4,2) NOT NULL,
            eval_mode TEXT NOT NULL DEFAULT 'עצמאי',
            evaluator_name TEXT NOT NULL DEFAULT 'קאטלאיי',
            source_kind TEXT NOT NULL DEFAULT 'vet',
            source_ref_id TEXT,
            notes TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            claim_token TEXT,
            lease_until TIMESTAMPTZ,
            attempt_count INTEGER NOT NULL DEFAULT 0,
            write_stage TEXT,
            error_message TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX IF NOT EXISTS idx_noa_bcs_outbox_farm_status
            ON noa_bcs_outbox (farm_id, status, eval_date DESC);
        CREATE INDEX IF NOT EXISTS idx_noa_bcs_outbox_farm_cow_date
            ON noa_bcs_outbox (farm_id, cow_number, eval_date DESC);
        """
    )
    _SCHEMA_READY.add(key)


def _already_has_noa_bcs(cur, cow_number: str, min_date: dt.date, max_date: dt.date) -> bool:
    cur.execute(
        """
        SELECT 1
        FROM events_ledger e
        JOIN animals a ON a.animal_uuid = e.animal_uuid
        WHERE a.farm_tag = %s
          AND e.event_date::date BETWEEN %s AND %s
          AND COALESCE(e.source_system, '') = 'NOA_EVENTS'
          AND (
              e.event_category = 'BCS'
              OR (e.event_category = 'NOA_EVENT'
                  AND COALESCE(e.payload->>'event_type', e.payload->'fields'->>'סוג ארוע', '') = 'מצב גופני')
              OR (e.event_category = 'DIAG_TREAT'
                  AND NULLIF(TRIM(COALESCE(e.payload->'fields'->>'מצב גופני', '')), '') IS NOT NULL)
          )
        LIMIT 1;
        """,
        (cow_number, min_date, max_date),
    )
    return cur.fetchone() is not None


def sync_vet_visit_bcs_to_outbox(cur, farm_id: str, vdate: dt.date) -> dict[str, int]:
    """Queue vet_visit_cows rows having vet_bcs into noa_bcs_outbox (מקצועי / ביקור רופא)."""
    from backend.vet_api import _extract_vet_bcs

    ensure_bcs_outbox_schema(cur, farm_id)
    cur.execute(
        """
        SELECT id::text AS id, cow_number, reason, vet_bcs, vet_notes
        FROM vet_visit_cows
        WHERE farm_id = %s
          AND visit_date = %s
          AND COALESCE(is_deleted, FALSE) = FALSE;
        """,
        (farm_id, vdate),
    )
    cows = [dict(r) for r in cur.fetchall()]
    added = 0
    already_in_noa = 0
    already_sent = 0
    for c in cows:
        cow = _digits(c.get("cow_number"))
        if not cow:
            continue
        raw_bcs = c.get("vet_bcs")
        if raw_bcs is None:
            raw_bcs = _extract_vet_bcs(c.get("vet_notes"), c.get("reason"))
        bcs_q = _round_bcs_quarter(raw_bcs)
        if bcs_q is None:
            continue

        if _already_has_noa_bcs(cur, cow, vdate, vdate):
            cur.execute(
                """
                UPDATE noa_bcs_outbox
                SET status = 'verified', error_message = NULL, updated_at = NOW()
                WHERE farm_id = %s AND cow_number = %s AND eval_date = %s
                  AND status IN ('pending', 'needs_review', 'sent');
                """,
                (farm_id, cow, vdate),
            )
            already_in_noa += 1
            continue

        cur.execute(
            """
            SELECT outbox_id::text AS outbox_id, status
            FROM noa_bcs_outbox
            WHERE farm_id = %s AND cow_number = %s AND eval_date = %s AND source_kind = 'vet'
              AND status IN ('sent', 'verified', 'skipped')
            LIMIT 1;
            """,
            (farm_id, cow, vdate),
        )
        if cur.fetchone():
            already_sent += 1
            continue

        cur.execute(
            """
            DELETE FROM noa_bcs_outbox
            WHERE farm_id = %s AND cow_number = %s AND eval_date = %s AND source_kind = 'vet'
              AND status IN ('pending', 'needs_review', 'failed');
            """,
            (farm_id, cow, vdate),
        )
        cur.execute(
            """
            INSERT INTO noa_bcs_outbox (
                farm_id, cow_number, eval_date, bcs_score,
                eval_mode, evaluator_name, source_kind, source_ref_id, notes, status
            ) VALUES (%s, %s, %s, %s, 'מקצועי', 'ביקור רופא', 'vet', %s, %s, 'pending');
            """,
            (farm_id, cow, vdate, bcs_q, c["id"], c.get("reason") or "ביקור רופא"),
        )
        added += 1

    return {"added": added, "already_in_noa": already_in_noa, "already_sent": already_sent}


def sync_cattleeye_bcs_to_outbox(
    cur,
    farm_id: str,
    target_date: dt.date | None = None,
    min_interval_days: int = 6,
) -> dict[str, Any]:
    """Queue weekly CattleEye BCS scores (3-day avg rounded to 0.25) with עצמאי / קאטלאיי."""
    ensure_bcs_outbox_schema(cur, farm_id)
    if target_date is None:
        cur.execute("SELECT MAX(observed_date_il) AS dt FROM cattleeye_observations WHERE bcs IS NOT NULL")
        row = cur.fetchone()
        latest_ce = row["dt"] if row and row.get("dt") else None
        today = _today_il()
        target_date = latest_ce if (latest_ce and latest_ce <= today) else today

    window_start = target_date - dt.timedelta(days=2)
    dedup_since = target_date - dt.timedelta(days=max(1, int(min_interval_days)))
    dedup_until = target_date + dt.timedelta(days=max(0, int(min_interval_days) - 1))

    cur.execute(
        """
        WITH active_obs AS (
            SELECT COALESCE(NULLIF(TRIM(a.farm_tag), ''), NULLIF(TRIM(c.farm_tag), ''), NULLIF(TRIM(c.raw_cow_id), '')) AS cow_number,
                   c.bcs,
                   c.observed_date_il
            FROM cattleeye_observations c
            LEFT JOIN animals a ON a.animal_uuid = c.animal_uuid
            LEFT JOIN cattle_master_state cms ON cms.animal_uuid = c.animal_uuid
            WHERE c.bcs IS NOT NULL
              AND c.bcs BETWEEN 1.0 AND 5.0
              AND c.observed_date_il BETWEEN %s AND %s
              AND COALESCE(cms.herd_status, 'ACTIVE') = 'ACTIVE'
        ),
        recent_bcs AS (
            SELECT cow_number,
                   AVG(bcs)::numeric(6,3) AS avg_bcs,
                   COUNT(*) AS obs_cnt,
                   MAX(observed_date_il) AS last_obs_date
            FROM active_obs
            WHERE COALESCE(cow_number, '') ~ '^[0-9]+$'
            GROUP BY 1
        )
        SELECT cow_number, avg_bcs, obs_cnt, last_obs_date
        FROM recent_bcs
        ORDER BY cow_number::bigint, cow_number;
        """,
        (window_start, target_date),
    )
    candidates = [dict(r) for r in cur.fetchall()]

    added = 0
    skipped_recent_noa = 0
    skipped_existing_outbox = 0
    skipped_invalid = 0

    cur.execute(
        """
        SELECT DISTINCT a.farm_tag AS cow_number
        FROM events_ledger e
        JOIN animals a ON a.animal_uuid = e.animal_uuid
        WHERE e.event_date::date BETWEEN %s AND %s
          AND COALESCE(e.source_system, '') = 'NOA_EVENTS'
          AND (
              e.event_category = 'BCS'
              OR (e.event_category = 'NOA_EVENT'
                  AND COALESCE(e.payload->>'event_type', e.payload->'fields'->>'סוג ארוע', '') = 'מצב גופני')
              OR (e.event_category = 'DIAG_TREAT'
                  AND NULLIF(TRIM(COALESCE(e.payload->'fields'->>'מצב גופני', '')), '') IS NOT NULL)
          );
        """,
        (dedup_since, dedup_until),
    )
    noa_existing = {_digits(r["cow_number"]) for r in cur.fetchall() if _digits(r.get("cow_number"))}

    cur.execute(
        """
        SELECT DISTINCT cow_number
        FROM noa_bcs_outbox
        WHERE farm_id = %s
          AND eval_date BETWEEN %s AND %s
          AND status IN ('pending', 'sent', 'verified', 'skipped');
        """,
        (farm_id, dedup_since, dedup_until),
    )
    outbox_existing = {_digits(r["cow_number"]) for r in cur.fetchall() if _digits(r.get("cow_number"))}

    to_insert: list[tuple[str, str, dt.date, float, str, str]] = []
    source_ref = f"cattleeye:{target_date.isoformat()}"
    for c in candidates:
        cow = _digits(c.get("cow_number"))
        if not cow:
            continue
        bcs_q = _round_bcs_quarter(c.get("avg_bcs"))
        if bcs_q is None:
            skipped_invalid += 1
            continue

        if cow in noa_existing:
            skipped_recent_noa += 1
            continue

        if cow in outbox_existing:
            skipped_existing_outbox += 1
            continue

        note_txt = f"ממוצע {c['obs_cnt']} תצפיות CattleEye ({window_start.strftime('%d/%m')}–{target_date.strftime('%d/%m')})"
        to_insert.append((farm_id, cow, target_date, bcs_q, source_ref, note_txt))
        added += 1

    if to_insert:
        cow_list = [row[1] for row in to_insert]
        cur.execute(
            """
            DELETE FROM noa_bcs_outbox
            WHERE farm_id = %s AND eval_date = %s AND source_kind = 'cattleeye'
              AND status IN ('needs_review', 'failed')
              AND cow_number = ANY(%s);
            """,
            (farm_id, target_date, cow_list),
        )
        cur.executemany(
            """
            INSERT INTO noa_bcs_outbox (
                farm_id, cow_number, eval_date, bcs_score,
                eval_mode, evaluator_name, source_kind, source_ref_id, notes, status
            ) VALUES (%s, %s, %s, %s, 'עצמאי', 'קאטלאיי', 'cattleeye', %s, %s, 'pending');
            """,
            to_insert,
        )

    return {
        "eval_date": target_date.isoformat(),
        "candidates": len(candidates),
        "added": added,
        "skipped_recent_noa": skipped_recent_noa,
        "skipped_existing_outbox": skipped_existing_outbox,
        "skipped_invalid": skipped_invalid,
    }


def _require_agent(request: Request, farm_id: str, x_api_key: str | None) -> None:
    if not is_trusted_local_or_agent_request(request, x_api_key, farm_id):
        raise HTTPException(status_code=401, detail="X-API-Key required")


class SyncCattleEyeBcsBody(BaseModel):
    eval_date: str | None = None
    min_interval_days: int = Field(default=6, ge=1, le=30)


class SyncVetBcsBody(BaseModel):
    visit_date: str


class ClaimBcsBody(BaseModel):
    limit: int = Field(default=150, ge=1, le=300)
    eval_date: str | None = None
    source_kind: str | None = None  # 'vet' | 'cattleeye' | None (any)
    outbox_ids: list[str] | None = None
    dry_run: bool = False
    lease_seconds: int = Field(default=1200, ge=60, le=3600)


class ReportBcsBody(BaseModel):
    outbox_id: str
    claim_token: str
    outcome: str
    message: str | None = None


class ReportBcsBatchBody(BaseModel):
    items: list[ReportBcsBody]


@router.post("/sync-cattleeye")
def sync_cattleeye_endpoint(
    farm_id: str,
    body: SyncCattleEyeBcsBody,
    request: Request,
    x_api_key: str | None = Header(default=None),
):
    if not is_trusted_local_or_agent_request(request, x_api_key, farm_id):
        require_farm_access(request, farm_id, allow_viewer=False, allow_worker=True)
    target_d = dt.date.fromisoformat(body.eval_date[:10]) if body.eval_date else None
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        res = sync_cattleeye_bcs_to_outbox(cur, farm_id, target_date=target_d, min_interval_days=body.min_interval_days)
        conn.commit()
        return {"ok": True, **res}
    finally:
        conn.close()


@router.post("/sync-vet")
def sync_vet_bcs_endpoint(
    farm_id: str,
    body: SyncVetBcsBody,
    request: Request,
    x_api_key: str | None = Header(default=None),
):
    if not is_trusted_local_or_agent_request(request, x_api_key, farm_id):
        require_farm_access(request, farm_id, allow_viewer=False, allow_worker=True)
    vdate = dt.date.fromisoformat(body.visit_date[:10])
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        res = sync_vet_visit_bcs_to_outbox(cur, farm_id, vdate)
        conn.commit()
        return {"ok": True, "visit_date": vdate.isoformat(), **res}
    finally:
        conn.close()


@router.post("/claim")
def claim_bcs_rows(
    farm_id: str,
    body: ClaimBcsBody,
    request: Request,
    x_api_key: str | None = Header(default=None),
):
    _require_agent(request, farm_id, x_api_key)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        ensure_bcs_outbox_schema(cur, farm_id)
        cur.execute(
            """
            UPDATE noa_bcs_outbox
            SET status = 'pending', claim_token = NULL, lease_until = NULL,
                write_stage = 'lease_expired', updated_at = NOW()
            WHERE farm_id = %s AND status = 'pending'
              AND lease_until IS NOT NULL AND lease_until < NOW()
              AND COALESCE(write_stage, '') IN ('', 'claimed', 'prepared', 'lease_expired');
            """,
            (farm_id,),
        )
        cur.execute(
            """
            UPDATE noa_bcs_outbox
            SET status = 'needs_review',
                error_message = 'save was attempted and the lease expired before confirmation',
                write_stage = 'save_attempted', claim_token = NULL, lease_until = NULL, updated_at = NOW()
            WHERE farm_id = %s AND status = 'pending' AND write_stage = 'save_attempted'
              AND lease_until IS NOT NULL AND lease_until < NOW();
            """,
            (farm_id,),
        )

        params: list[Any] = [farm_id]
        where = [
            "farm_id = %s",
            "status = 'pending'",
            "(lease_until IS NULL OR lease_until < NOW())",
        ]
        if body.eval_date:
            where.append("eval_date = %s")
            params.append(body.eval_date[:10])
        if body.source_kind:
            where.append("source_kind = %s")
            params.append(body.source_kind.strip())
        if body.outbox_ids:
            where.append("outbox_id = ANY(%s::uuid[])")
            params.append(body.outbox_ids)
        params.append(body.limit)

        cur.execute(
            f"""
            SELECT outbox_id::text AS outbox_id, cow_number, eval_date,
                   bcs_score, eval_mode, evaluator_name, source_kind, notes
            FROM noa_bcs_outbox
            WHERE {' AND '.join(where)}
            ORDER BY eval_date, source_kind, eval_mode, evaluator_name,
                     (CASE WHEN cow_number ~ '^[0-9]+$' THEN cow_number::bigint ELSE 0 END), cow_number
            LIMIT %s
            FOR UPDATE SKIP LOCKED;
            """,
            tuple(params),
        )
        rows = [dict(r) for r in cur.fetchall()]
        claimed: list[dict[str, Any]] = []
        for r in rows:
            oid = r["outbox_id"]
            cow = _digits(r.get("cow_number"))
            ed = r["eval_date"]
            ed_date = ed if isinstance(ed, dt.date) else dt.date.fromisoformat(str(ed)[:10])
            bcs_q = _round_bcs_quarter(r.get("bcs_score"))
            if not cow or bcs_q is None:
                continue
            token = uuid.uuid4().hex
            if not body.dry_run:
                cur.execute(
                    """
                    UPDATE noa_bcs_outbox
                    SET claim_token = %s,
                        lease_until = NOW() + (%s || ' seconds')::interval,
                        attempt_count = COALESCE(attempt_count, 0) + 1,
                        write_stage = 'claimed',
                        updated_at = NOW()
                    WHERE outbox_id = %s::uuid;
                    """,
                    (token, str(body.lease_seconds), oid),
                )
            claimed.append(
                {
                    "outbox_id": oid,
                    "claim_token": None if body.dry_run else token,
                    "cow_number": cow,
                    "eval_date": ed_date.isoformat(),
                    "noa_date": ed_date.strftime("%d%m%y"),
                    "noa_date_slash": ed_date.strftime("%d/%m/%y"),
                    "bcs_score": f"{bcs_q:.2f}",
                    "eval_mode": r.get("eval_mode") or "עצמאי",
                    "evaluator_name": r.get("evaluator_name") or "קאטלאיי",
                    "source_kind": r.get("source_kind") or "vet",
                    "notes": r.get("notes") or "",
                }
            )
        conn.commit()
        return {
            "farm_id": farm_id,
            "dry_run": body.dry_run,
            "rows": claimed,
            "needs_review": [],
        }
    finally:
        conn.close()


@router.post("/report")
def report_bcs_row(
    farm_id: str,
    body: ReportBcsBody,
    request: Request,
    x_api_key: str | None = Header(default=None),
):
    _require_agent(request, farm_id, x_api_key)
    if body.outcome not in OUTCOMES:
        raise HTTPException(status_code=400, detail=f"invalid outcome: {body.outcome}")
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            ensure_bcs_outbox_schema(cur, farm_id)
            cur.execute(
                """
                SELECT status, claim_token
                FROM noa_bcs_outbox
                WHERE farm_id = %s AND outbox_id = %s::uuid
                FOR UPDATE;
                """,
                (farm_id, body.outbox_id),
            )
            cur_row = cur.fetchone()
            if not cur_row:
                raise HTTPException(status_code=404, detail="outbox row not found")
            if cur_row["claim_token"] and cur_row["claim_token"] != body.claim_token:
                raise HTTPException(status_code=409, detail="claim_token mismatch")

            status = "pending"
            write_stage = body.outcome
            err = body.message
            if body.outcome == "prepared_no_save":
                status = "pending"
                write_stage = "prepared"
                err = None
            elif body.outcome in ("saved_form_closed", "duplicate_skipped"):
                status = "sent"
            elif body.outcome in ("save_attempted", "failed"):
                status = "needs_review"

            cur.execute(
                """
                UPDATE noa_bcs_outbox
                SET status = %s,
                    write_stage = %s,
                    error_message = %s,
                    claim_token = NULL,
                    lease_until = NULL,
                    updated_at = NOW()
                WHERE farm_id = %s AND outbox_id = %s::uuid;
                """,
                (status, write_stage, err, farm_id, body.outbox_id),
            )
        conn.commit()
        return {"ok": True, "outbox_id": body.outbox_id, "status": status, "write_stage": write_stage}
    finally:
        conn.close()


@router.post("/report-batch")
def report_bcs_batch(
    farm_id: str,
    body: ReportBcsBatchBody,
    request: Request,
    x_api_key: str | None = Header(default=None),
):
    _require_agent(request, farm_id, x_api_key)
    if not body.items:
        return {"ok": True, "updated": 0}
    for it in body.items:
        if it.outcome not in OUTCOMES:
            raise HTTPException(status_code=400, detail=f"invalid outcome: {it.outcome}")

    conn = resolve_farm_db_conn(farm_id)
    updated = 0
    try:
        with conn.cursor() as cur:
            ensure_bcs_outbox_schema(cur, farm_id)
            params: list[tuple[str, str, str | None, str, str, str]] = []
            for it in body.items:
                status = "pending"
                write_stage = it.outcome
                err = it.message
                if it.outcome == "prepared_no_save":
                    status = "pending"
                    write_stage = "prepared"
                    err = None
                elif it.outcome in ("saved_form_closed", "duplicate_skipped"):
                    status = "sent"
                elif it.outcome in ("save_attempted", "failed"):
                    status = "needs_review"
                params.append((status, write_stage, err, farm_id, it.outbox_id, it.claim_token))
            cur.executemany(
                """
                UPDATE noa_bcs_outbox
                SET status = %s,
                    write_stage = %s,
                    error_message = %s,
                    claim_token = NULL,
                    lease_until = NULL,
                    updated_at = NOW()
                WHERE farm_id = %s AND outbox_id = %s::uuid
                  AND (claim_token IS NULL OR claim_token = %s);
                """,
                params,
            )
            updated = len(params)
        conn.commit()
        return {"ok": True, "updated": updated}
    finally:
        conn.close()
