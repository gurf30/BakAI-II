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
vet_robot_router = APIRouter(prefix="/api/farms/{farm_id}/robot/vet", tags=["robot-vet"])

_SCHEMA_READY: set[str] = set()
_VET_SCHEMA_READY: set[str] = set()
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


def _ensure_schema(conn, farm_id: str, table_name: str = "noa_treatment_outbox") -> None:
    ready_set = _VET_SCHEMA_READY if table_name == "noa_vet_outbox" else _SCHEMA_READY
    if farm_id in ready_set:
        return
    with conn.cursor() as cur:
        ensure_treatment_outbox_schema(cur, farm_id)
        cur.execute(
            f"""
            ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS claim_token TEXT;
            ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS lease_until TIMESTAMPTZ;
            ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS attempt_count INTEGER NOT NULL DEFAULT 0;
            ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS write_stage TEXT;
            """
        )
    conn.commit()
    ready_set.add(farm_id)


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


def _review(cur, outbox_id: str, reason: str, table_name: str = "noa_treatment_outbox") -> None:
    cur.execute(
        f"""
        UPDATE {table_name}
        SET status = 'needs_review', error_message = %s, write_stage = 'needs_review',
            claim_token = NULL, lease_until = NULL, updated_at = NOW()
        WHERE outbox_id = %s::uuid
        """,
        (reason, outbox_id),
    )


def _claim_entry_rows(farm_id: str, table_name: str, body: ClaimTreatmentsBody) -> dict[str, Any]:
    """Atomically claim ready treatment or vet outbox rows for NOA 10252 entry."""
    is_vet = table_name == "noa_vet_outbox"
    date_col = "visit_date" if is_vet else "treatment_date"
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_schema(conn, farm_id, table_name)
        now = _now()
        claimed: list[dict[str, Any]] = []
        rejected: list[dict[str, str]] = []
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE {table_name}
                SET status = 'pending', claim_token = NULL, lease_until = NULL,
                    write_stage = 'lease_expired', updated_at = NOW()
                WHERE farm_id = %s AND status = 'pending'
                  AND lease_until IS NOT NULL AND lease_until < NOW()
                  AND COALESCE(write_stage, '') IN ('', 'claimed', 'prepared', 'lease_expired')
                """,
                (farm_id,),
            )
            cur.execute(
                f"""
                UPDATE {table_name}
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
                where.append(f"o.{date_col} = %s")
                params.append(body.treatment_date[:10])
            if body.outbox_ids:
                where.append("o.outbox_id = ANY(%s::uuid[])")
                params.append(body.outbox_ids)
            params.append(body.limit)
            if is_vet:
                select_sql = f"""
                    SELECT o.outbox_id::text AS outbox_id, o.cow_number, o.visit_date AS entry_date,
                           o.noa_diag_code, o.diag_name AS noa_diag_name,
                           o.noa_treat_code, o.treat_name,
                           o.noa_drug_code, o.drug_name AS noa_drug_name,
                           o.vet_bcs, o.notes
                    FROM noa_vet_outbox o
                    WHERE {' AND '.join(where)}
                    ORDER BY o.visit_date, o.cow_number, o.created_at
                    LIMIT %s
                    FOR UPDATE OF o SKIP LOCKED
                """
            else:
                select_sql = f"""
                    SELECT o.outbox_id::text AS outbox_id, o.cow_number, o.treatment_date AS entry_date,
                           o.app_drug, o.noa_drug_code, o.noa_drug_name,
                           o.noa_diag_code, o.noa_diag_name, o.noa_treat_code, o.verb,
                           o.dose, o.times_per_day, o.repeat_days, o.notes, o.queue_line
                    FROM noa_treatment_outbox o
                    WHERE {' AND '.join(where)}
                    ORDER BY o.treatment_date, o.cow_number, o.created_at
                    LIMIT %s
                    FOR UPDATE OF o SKIP LOCKED
                """
            cur.execute(select_sql, tuple(params))
            rows = [dict(r) for r in cur.fetchall()]
            for row in rows:
                outbox_id = row["outbox_id"]
                cow = _digits(row.get("cow_number"))
                default_diag = "499" if (is_vet and str(row.get("noa_diag_name") or "").strip() in ("בסדר", "נבדקה")) else "999"
                diag_code = _digits(row.get("noa_diag_code")) or default_diag
                treat_code = _digits(row.get("noa_treat_code"))
                drug_code = _digits(row.get("noa_drug_code"))
                if is_vet and treat_code == "999":
                    treat_code = ""
                if is_vet and drug_code == "999":
                    drug_code = ""
                tdate = row["entry_date"]
                tday = tdate if isinstance(tdate, dt.date) else dt.date.fromisoformat(str(tdate)[:10])

                problem = None
                if not cow:
                    problem = "cow_number is missing or not numeric"
                elif tday > now.date():
                    problem = "entry_date is in the future"
                elif not diag_code or (diag_code != "999" and not _ref_exists(cur, "diagnoses", diag_code)):
                    problem = f"noa_diag_code {diag_code or '(empty)'} is not in NOA diagnoses (875)"
                elif not is_vet and (not treat_code or not _ref_exists(cur, "medical_treatments", treat_code)):
                    problem = f"noa_treat_code {treat_code or '(empty)'} is not in NOA treatments (910)"
                elif is_vet and treat_code and not _ref_exists(cur, "medical_treatments", treat_code):
                    problem = f"noa_treat_code {treat_code} is not in NOA treatments (910)"
                elif not is_vet and (not drug_code or not _ref_exists(cur, "medicines", drug_code)):
                    problem = f"noa_drug_code {drug_code or '(empty)'} is not in NOA medicines (877)"
                elif is_vet and drug_code and not _ref_exists(cur, "medicines", drug_code):
                    problem = f"noa_drug_code {drug_code} is not in NOA medicines (877)"

                if problem:
                    if not body.dry_run:
                        _review(cur, outbox_id, problem, table_name)
                    rejected.append({"outbox_id": outbox_id, "reason": problem})
                    continue

                token = uuid.uuid4().hex
                if not body.dry_run:
                    cur.execute(
                        f"""
                        UPDATE {table_name}
                        SET claim_token = %s,
                            lease_until = NOW() + (%s || ' seconds')::interval,
                            attempt_count = COALESCE(attempt_count, 0) + 1,
                            write_stage = 'claimed',
                            updated_at = NOW()
                        WHERE outbox_id = %s::uuid
                        """,
                        (token, str(body.lease_seconds), outbox_id),
                    )
                note_txt = " ".join(str(row.get("notes") or "").split())[:120]
                if is_vet:
                    bcs_v = row.get("vet_bcs")
                    bcs_tag = f"צ.ג. {bcs_v}" if (bcs_v is not None and "צ.ג" not in note_txt) else ""
                    remark = " | ".join(x for x in (bcs_tag, note_txt) if x)[:120]
                else:
                    rep_days = max(1, int(row.get("repeat_days") or 1))
                    dose_txt = str(row.get("dose") or "").strip()
                    verb_txt = str(row.get("verb") or "").strip() or "הזרקה"
                    tail = "חזרה אחת" if rep_days == 1 else f"{rep_days} חזרות"
                    body_txt = f"{verb_txt} {dose_txt}" if dose_txt and verb_txt not in dose_txt else (dose_txt or verb_txt)
                    remark = f"{body_txt}, {tail}" + (f" | {note_txt}" if note_txt else "")
                claimed.append(
                    {
                        "outbox_id": outbox_id,
                        "claim_token": None if body.dry_run else token,
                        "cow_number": cow,
                        "treatment_date": tday.isoformat(),
                        "noa_date": tday.strftime("%d%m%y"),
                        "app_drug": row.get("app_drug") or row.get("noa_drug_name"),
                        "noa_diag_code": diag_code,
                        "noa_diag_name": row.get("noa_diag_name"),
                        "noa_treat_code": treat_code,
                        "verb": row.get("verb") or row.get("treat_name"),
                        "noa_drug_code": drug_code,
                        "noa_drug_name": row.get("noa_drug_name"),
                        "dose": row.get("dose"),
                        "times_per_day": row.get("times_per_day") or "1",
                        "repeat_days": max(1, int(row.get("repeat_days") or 1)),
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


def _report_entry_row(farm_id: str, table_name: str, body: ReportTreatmentBody) -> dict[str, Any]:
    """Record NOA 10252 robot outcome for a claimed treatment or vet outbox row."""
    if body.outcome not in OUTCOMES:
        raise HTTPException(status_code=400, detail="unknown outcome")
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_schema(conn, farm_id, table_name)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT outbox_id::text AS outbox_id, status, claim_token, write_stage
                FROM {table_name}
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
                f"""
                UPDATE {table_name}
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


@router.post("/claim")
def claim_treatment_rows(
    farm_id: str,
    body: ClaimTreatmentsBody,
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
):
    _require_agent(request, farm_id, x_api_key)
    return _claim_entry_rows(farm_id, "noa_treatment_outbox", body)


@router.post("/report")
def report_treatment_row(
    farm_id: str,
    body: ReportTreatmentBody,
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
):
    _require_agent(request, farm_id, x_api_key)
    return _report_entry_row(farm_id, "noa_treatment_outbox", body)


@vet_robot_router.post("/claim")
def claim_vet_rows(
    farm_id: str,
    body: ClaimTreatmentsBody,
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
):
    _require_agent(request, farm_id, x_api_key)
    return _claim_entry_rows(farm_id, "noa_vet_outbox", body)


@vet_robot_router.post("/report")
def report_vet_row(
    farm_id: str,
    body: ReportTreatmentBody,
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
):
    _require_agent(request, farm_id, x_api_key)
    return _report_entry_row(farm_id, "noa_vet_outbox", body)
