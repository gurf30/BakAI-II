"""Atomic claim and report for the NOA insemination entry robot.

A row is leased to one robot. After Ctrl+S the row is never returned to pending
automatically: an uncertain save stays needs_review until a NOA export verifies it.
"""
from __future__ import annotations

import datetime as dt
import re
import uuid
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from backend.auth import is_trusted_local_or_agent_request, resolve_farm_db_conn
from backend.insem_api import resolve_inseminator_noa_code, resolve_submission_reason_code

try:
    IL_TZ = ZoneInfo("Asia/Jerusalem")
except Exception:
    IL_TZ = dt.timezone(dt.timedelta(hours=2))

router = APIRouter(prefix="/api/farms/{farm_id}/robot/insem", tags=["robot-insem"])

_SCHEMA_READY = False
OUTCOMES = (
    "prepared_no_save",
    "save_attempted",
    "saved_form_closed",
    "duplicate_skipped",
    "failed",
)


class ClaimBody(BaseModel):
    limit: int = Field(default=20, ge=1, le=100)
    work_date: str | None = None
    outbox_ids: list[str] | None = None
    dry_run: bool = False
    lease_seconds: int = Field(default=900, ge=60, le=3600)


class ReportBody(BaseModel):
    outbox_id: str
    claim_token: str
    outcome: str
    message: str | None = None


def _now() -> dt.datetime:
    return dt.datetime.now(IL_TZ)


def _digits(value: Any) -> str:
    return re.sub(r"\D", "", str(value or ""))


def _ensure_schema(conn) -> None:
    global _SCHEMA_READY
    if _SCHEMA_READY:
        return
    with conn.cursor() as cur:
        cur.execute(
            """
            ALTER TABLE noa_insem_outbox ADD COLUMN IF NOT EXISTS claim_token TEXT;
            ALTER TABLE noa_insem_outbox ADD COLUMN IF NOT EXISTS lease_until TIMESTAMPTZ;
            ALTER TABLE noa_insem_outbox ADD COLUMN IF NOT EXISTS attempt_count INTEGER NOT NULL DEFAULT 0;
            ALTER TABLE noa_insem_outbox ADD COLUMN IF NOT EXISTS write_stage TEXT;
            ALTER TABLE noa_insem_outbox ADD COLUMN IF NOT EXISTS inseminator_noa_code TEXT;
            ALTER TABLE noa_insem_outbox ADD COLUMN IF NOT EXISTS submission_reason TEXT;
            ALTER TABLE noa_insem_outbox ADD COLUMN IF NOT EXISTS submission_reason_code TEXT;
            """
        )
    conn.commit()
    _SCHEMA_READY = True


def _require_agent(request: Request, farm_id: str, x_api_key: str | None) -> None:
    if not is_trusted_local_or_agent_request(request, x_api_key, farm_id):
        raise HTTPException(status_code=401, detail="X-API-Key required")


def _bull_exists(cur, bull_id: str) -> bool:
    cur.execute(
        """
        SELECT 1 FROM farm_reference_rows
        WHERE table_key = 'bulls'
          AND (
            TRIM(COALESCE(item_code, '')) = %s
            OR TRIM(COALESCE(row_data->>'זיהוי פר', '')) = %s
          )
        LIMIT 1
        """,
        (bull_id, bull_id),
    )
    return cur.fetchone() is not None


def _inseminator_exists(cur, code: str) -> bool:
    cur.execute(
        """
        SELECT 1 FROM farm_reference_rows
        WHERE table_key = 'inseminators' AND TRIM(COALESCE(item_code, '')) = %s
        LIMIT 1
        """,
        (code,),
    )
    return cur.fetchone() is not None


def _cap_time(work_date: dt.date, raw: Any, now: dt.datetime) -> str | None:
    text = str(raw or "").strip()
    hhmm = None
    if re.fullmatch(r"\d{4}", text):
        hhmm = text
    elif re.match(r"^\d{1,2}:\d{2}", text):
        parts = text.split(":")
        hhmm = f"{int(parts[0]):02d}{int(parts[1]):02d}"
    if work_date > now.date():
        return None
    if work_date < now.date():
        return hhmm or "1000"
    cap = (now - dt.timedelta(minutes=1)).strftime("%H%M")
    if not hhmm:
        hhmm = min("1000", cap)
    if hhmm > cap:
        hhmm = cap
    return hhmm


def _review(cur, outbox_id: str, reason: str) -> None:
    cur.execute(
        """
        UPDATE noa_insem_outbox
        SET status = 'needs_review', error_message = %s, write_stage = 'needs_review',
            claim_token = NULL, lease_until = NULL, updated_at = NOW()
        WHERE outbox_id = %s::uuid
        """,
        (reason, outbox_id),
    )


@router.post("/claim")
def claim_insem_rows(
    farm_id: str,
    body: ClaimBody,
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
):
    _require_agent(request, farm_id, x_api_key)
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_schema(conn)
        now = _now()
        claimed: list[dict[str, Any]] = []
        rejected: list[dict[str, str]] = []
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE noa_insem_outbox
                SET status = 'pending', claim_token = NULL, lease_until = NULL,
                    write_stage = 'lease_expired', updated_at = NOW()
                WHERE farm_id = %s AND status = 'pending'
                  AND lease_until IS NOT NULL AND lease_until < NOW()
                  AND COALESCE(write_stage, '') IN ('', 'claimed', 'prepared', 'lease_expired')
                """,
                (farm_id,),
            )
            cur.execute(
                """
                UPDATE noa_insem_outbox
                SET status = 'needs_review',
                    error_message = 'save was attempted and the lease expired before a confirmed close',
                    write_stage = 'save_attempted', claim_token = NULL, lease_until = NULL, updated_at = NOW()
                WHERE farm_id = %s AND write_stage = 'save_attempted'
                  AND lease_until IS NOT NULL AND lease_until < NOW()
                  AND status = 'pending'
                """,
                (farm_id,),
            )
            params: list[Any] = [farm_id]
            where = ["o.farm_id = %s", "o.status = 'pending'", "(o.lease_until IS NULL OR o.lease_until < NOW())"]
            if body.work_date:
                where.append("o.work_date = %s")
                params.append(body.work_date[:10])
            if body.outbox_ids:
                where.append("o.outbox_id = ANY(%s::uuid[])")
                params.append(body.outbox_ids)
            params.append(body.limit)
            cur.execute(
                f"""
                SELECT o.outbox_id::text AS outbox_id, o.cow_number, o.work_date, o.company,
                       o.bull_id, o.bull_name, o.inseminator_name, o.inseminator_noa_code,
                       o.submission_reason, o.submission_reason_code, o.attempt_count,
                       ex.insem_time::text AS insem_time, ex.insem_code
                FROM noa_insem_outbox o
                LEFT JOIN insem_executions ex ON ex.exec_id = o.exec_id
                WHERE {' AND '.join(where)}
                ORDER BY o.work_date, o.cow_number
                LIMIT %s
                FOR UPDATE OF o SKIP LOCKED
                """,
                tuple(params),
            )
            rows = [dict(r) for r in cur.fetchall()]
            for row in rows:
                outbox_id = row["outbox_id"]
                bull = _digits(row.get("bull_id"))
                code, _name = resolve_inseminator_noa_code(
                    cur, farm_id, row.get("inseminator_name"), row.get("inseminator_noa_code")
                )
                code = _digits(code)
                reason_code = _digits(row.get("submission_reason_code"))
                if not reason_code:
                    _label, resolved = resolve_submission_reason_code(cur, row.get("submission_reason"))
                    reason_code = _digits(resolved)
                work_date = row["work_date"]
                if hasattr(work_date, "isoformat"):
                    work_day = work_date
                else:
                    work_day = dt.date.fromisoformat(str(work_date)[:10])
                hhmm = _cap_time(work_day, row.get("insem_time"), now)
                problem = None
                if not bull or not bull.isdigit():
                    problem = "bull_id is missing or not numeric"
                elif not _bull_exists(cur, bull):
                    problem = f"bull_id {bull} is not in the NOA bull table"
                elif not code:
                    problem = "inseminator_noa_code is missing"
                elif not _inseminator_exists(cur, code):
                    problem = f"inseminator_noa_code {code} is not in the NOA inseminator table"
                elif not reason_code:
                    problem = "submission_reason_code (table 808) is missing"
                elif hhmm is None:
                    problem = "work_date is in the future"
                if problem:
                    if not body.dry_run:
                        _review(cur, outbox_id, problem)
                    rejected.append({"outbox_id": outbox_id, "reason": problem})
                    continue
                token = uuid.uuid4().hex
                if not body.dry_run:
                    cur.execute(
                        """
                        UPDATE noa_insem_outbox
                        SET claim_token = %s, lease_until = NOW() + (%s || ' seconds')::interval,
                            attempt_count = COALESCE(attempt_count, 0) + 1,
                            write_stage = 'claimed', inseminator_noa_code = %s,
                            submission_reason_code = %s, updated_at = NOW()
                        WHERE outbox_id = %s::uuid
                        """,
                        (token, str(body.lease_seconds), code, reason_code, outbox_id),
                    )
                claimed.append(
                    {
                        "outbox_id": outbox_id,
                        "claim_token": None if body.dry_run else token,
                        "cow_number": str(row["cow_number"]).strip(),
                        "work_date": work_day.isoformat(),
                        "insem_date": work_day.strftime("%d%m%y"),
                        "insem_time": hhmm,
                        "bull_id": bull,
                        "bull_name": row.get("bull_name"),
                        "company": row.get("company"),
                        "inseminator_name": row.get("inseminator_name"),
                        "inseminator_noa_code": code,
                        "submission_reason_code": reason_code,
                        "insem_code": _digits(row.get("insem_code")) or None,
                    }
                )
        conn.commit()
        return {"farm_id": farm_id, "dry_run": body.dry_run, "rows": claimed, "needs_review": rejected}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        conn.close()


@router.post("/report")
def report_insem_row(
    farm_id: str,
    body: ReportBody,
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
):
    _require_agent(request, farm_id, x_api_key)
    if body.outcome not in OUTCOMES:
        raise HTTPException(status_code=400, detail="unknown outcome")
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT outbox_id::text AS outbox_id, status, claim_token, write_stage
                FROM noa_insem_outbox
                WHERE farm_id = %s AND outbox_id = %s::uuid
                FOR UPDATE
                """,
                (farm_id, body.outbox_id),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="outbox row not found")
            if row["status"] in ("sent", "verified", "skipped"):
                return {"ok": True, "status": row["status"], "unchanged": True}
            if (row.get("claim_token") or "") != body.claim_token:
                raise HTTPException(status_code=409, detail="claim_token does not match")
            if row.get("write_stage") == "save_attempted" and body.outcome == "prepared_no_save":
                raise HTTPException(status_code=409, detail="save was already attempted; row stays needs_review")

            status = "pending"
            stage = body.outcome
            if body.outcome == "prepared_no_save":
                status = "pending"
            elif body.outcome == "save_attempted":
                status = "needs_review"
            elif body.outcome == "saved_form_closed":
                status = "sent"
            elif body.outcome == "duplicate_skipped":
                status = "skipped"
            elif body.outcome == "failed":
                status = "needs_review"

            cur.execute(
                """
                UPDATE noa_insem_outbox
                SET status = %s, write_stage = %s, error_message = %s,
                    claim_token = NULL, lease_until = NULL, updated_at = NOW()
                WHERE outbox_id = %s::uuid
                """,
                (status, stage, body.message, body.outbox_id),
            )
        conn.commit()
        return {"ok": True, "status": status, "write_stage": stage}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        conn.close()
