"""Atomic claim and report for the NOA treatment entry robot.

A row is leased to one robot at a time. After Ctrl+S the row is never returned
to pending automatically: an uncertain save stays needs_review until verified
by a NOA DiagTreat/AllEvents export.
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
from backend.noa_outbox_api import invalidate_outbox_verify_cache
from backend.treatments_api import ensure_treatment_outbox_schema

try:
    IL_TZ = ZoneInfo("Asia/Jerusalem")
except Exception:
    IL_TZ = dt.timezone(dt.timedelta(hours=2))

router = APIRouter(prefix="/api/farms/{farm_id}/robot/treatments", tags=["robot-treatments"])

_SCHEMA_READY: set[str] = set()
OUTCOMES = (
    "prepared_no_save",
    "save_attempted",
    "saved_form_closed",
    "duplicate_skipped",
    "failed",
)


class ClaimTreatmentsBody(BaseModel):
    limit: int = Field(default=20, ge=1, le=100)
    treatment_date: str | None = None
    outbox_ids: list[str] | None = None
    dry_run: bool = False
    lease_seconds: int = Field(default=900, ge=60, le=3600)


class ReportTreatmentBody(BaseModel):
    outbox_id: str
    claim_token: str
    outcome: str
    message: str | None = None


def _now() -> dt.datetime:
    return dt.datetime.now(IL_TZ)


def _digits(value: Any) -> str:
    return re.sub(r"\D", "", str(value or ""))


def _ensure_schema(conn, farm_id: str) -> None:
    if farm_id in _SCHEMA_READY:
        return
    with conn.cursor() as cur:
        ensure_treatment_outbox_schema(cur, farm_id)
        cur.execute(
            """
            ALTER TABLE noa_treatment_outbox ADD COLUMN IF NOT EXISTS claim_token TEXT;
            ALTER TABLE noa_treatment_outbox ADD COLUMN IF NOT EXISTS lease_until TIMESTAMPTZ;
            ALTER TABLE noa_treatment_outbox ADD COLUMN IF NOT EXISTS attempt_count INTEGER NOT NULL DEFAULT 0;
            ALTER TABLE noa_treatment_outbox ADD COLUMN IF NOT EXISTS write_stage TEXT;
            """
        )
    conn.commit()
    _SCHEMA_READY.add(farm_id)


def _require_agent(request: Request, farm_id: str, x_api_key: str | None) -> None:
    if not is_trusted_local_or_agent_request(request, x_api_key, farm_id):
        raise HTTPException(status_code=401, detail="X-API-Key required")


def _ref_exists(cur, table_key: str, code: str) -> bool:
    if not code:
        return False
    cur.execute(
        """
        SELECT 1 FROM farm_reference_rows
        WHERE table_key = %s AND TRIM(COALESCE(item_code, '')) = %s
        LIMIT 1
        """,
        (table_key, code),
    )
    return cur.fetchone() is not None


def _review(cur, outbox_id: str, reason: str) -> None:
    cur.execute(
        """
        UPDATE noa_treatment_outbox
        SET status = 'needs_review', error_message = %s, write_stage = 'needs_review',
            claim_token = NULL, lease_until = NULL, updated_at = NOW()
        WHERE outbox_id = %s::uuid
        """,
        (reason, outbox_id),
    )


@router.post("/claim")
def claim_treatment_rows(
    farm_id: str,
    body: ClaimTreatmentsBody,
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
):
    _require_agent(request, farm_id, x_api_key)
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_schema(conn, farm_id)
        now = _now()
        claimed: list[dict[str, Any]] = []
        rejected: list[dict[str, str]] = []
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE noa_treatment_outbox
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
                UPDATE noa_treatment_outbox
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
            where = [
                "o.farm_id = %s",
                "o.status = 'pending'",
                "(o.lease_until IS NULL OR o.lease_until < NOW())",
            ]
            if body.treatment_date:
                where.append("o.treatment_date = %s")
                params.append(body.treatment_date[:10])
            if body.outbox_ids:
                where.append("o.outbox_id = ANY(%s::uuid[])")
                params.append(body.outbox_ids)
            params.append(body.limit)
            cur.execute(
                f"""
                SELECT o.outbox_id::text AS outbox_id, o.cow_number, o.treatment_date,
                       o.app_drug, o.noa_drug_code, o.noa_drug_name,
                       o.noa_diag_code, o.noa_diag_name, o.noa_treat_code, o.verb,
                       o.dose, o.times_per_day, o.repeat_days, o.notes, o.queue_line
                FROM noa_treatment_outbox o
                WHERE {' AND '.join(where)}
                ORDER BY o.treatment_date, o.cow_number, o.created_at
                LIMIT %s
                FOR UPDATE OF o SKIP LOCKED
                """,
                tuple(params),
            )
            rows = [dict(r) for r in cur.fetchall()]
            for row in rows:
                outbox_id = row["outbox_id"]
                cow = _digits(row.get("cow_number"))
                diag_code = _digits(row.get("noa_diag_code") or "999")
                treat_code = _digits(row.get("noa_treat_code"))
                drug_code = _digits(row.get("noa_drug_code"))
                tdate = row["treatment_date"]
                tday = tdate if isinstance(tdate, dt.date) else dt.date.fromisoformat(str(tdate)[:10])

                problem = None
                if not cow:
                    problem = "cow_number is missing or not numeric"
                elif tday > now.date():
                    problem = "treatment_date is in the future"
                elif not diag_code or not _ref_exists(cur, "diagnoses", diag_code):
                    problem = f"noa_diag_code {diag_code or '(empty)'} is not in NOA diagnoses (875)"
                elif not treat_code or not _ref_exists(cur, "medical_treatments", treat_code):
                    problem = f"noa_treat_code {treat_code or '(empty)'} is not in NOA treatments (910)"
                elif not drug_code or not _ref_exists(cur, "medicines", drug_code):
                    problem = f"noa_drug_code {drug_code or '(empty)'} is not in NOA medicines (877)"

                if problem:
                    if not body.dry_run:
                        _review(cur, outbox_id, problem)
                    rejected.append({"outbox_id": outbox_id, "reason": problem})
                    continue

                token = uuid.uuid4().hex
                if not body.dry_run:
                    cur.execute(
                        """
                        UPDATE noa_treatment_outbox
                        SET claim_token = %s,
                            lease_until = NOW() + (%s || ' seconds')::interval,
                            attempt_count = COALESCE(attempt_count, 0) + 1,
                            write_stage = 'claimed',
                            updated_at = NOW()
                        WHERE outbox_id = %s::uuid
                        """,
                        (token, str(body.lease_seconds), outbox_id),
                    )
                rep_days = max(1, int(row.get("repeat_days") or 1))
                dose_txt = str(row.get("dose") or "").strip()
                verb_txt = str(row.get("verb") or "").strip() or "הזרקה"
                tail = "חזרה אחת" if rep_days == 1 else f"{rep_days} חזרות"
                body_txt = f"{verb_txt} {dose_txt}" if dose_txt and verb_txt not in dose_txt else (dose_txt or verb_txt)
                note_txt = " ".join(str(row.get("notes") or "").split())[:120]
                remark = f"{body_txt}, {tail}" + (f" | {note_txt}" if note_txt else "")
                claimed.append(
                    {
                        "outbox_id": outbox_id,
                        "claim_token": None if body.dry_run else token,
                        "cow_number": cow,
                        "treatment_date": tday.isoformat(),
                        "noa_date": tday.strftime("%d%m%y"),
                        "app_drug": row.get("app_drug"),
                        "noa_diag_code": diag_code,
                        "noa_diag_name": row.get("noa_diag_name"),
                        "noa_treat_code": treat_code,
                        "verb": row.get("verb"),
                        "noa_drug_code": drug_code,
                        "noa_drug_name": row.get("noa_drug_name"),
                        "dose": row.get("dose"),
                        "times_per_day": row.get("times_per_day") or "1",
                        "repeat_days": rep_days,
                        "notes": row.get("notes"),
                        "remark": remark,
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
def report_treatment_row(
    farm_id: str,
    body: ReportTreatmentBody,
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
):
    _require_agent(request, farm_id, x_api_key)
    if body.outcome not in OUTCOMES:
        raise HTTPException(status_code=400, detail="unknown outcome")
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_schema(conn, farm_id)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT outbox_id::text AS outbox_id, status, claim_token, write_stage
                FROM noa_treatment_outbox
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
                UPDATE noa_treatment_outbox
                SET status = %s, write_stage = %s, error_message = %s,
                    claim_token = NULL, lease_until = NULL, updated_at = NOW()
                WHERE outbox_id = %s::uuid
                """,
                (status, stage, body.message, body.outbox_id),
            )
        conn.commit()
        invalidate_outbox_verify_cache(farm_id)
        return {"ok": True, "status": status, "write_stage": stage}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        conn.close()
