"""BakAI-II NOA Manual Entry & Robot Outbox API (/api/farms/{farm_id}/noa-outbox/*).

Provides clean structured tables for human operators to manually enter records
into NOA until automated NOA writeback robots are enabled, tracking status cleanly
across Treatments, Vet Visits, and Inseminations, and automatically reconciling
the last 7 days of app records against NOA events_ledger so nothing unreported is missed.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
import threading
import time
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from psycopg2.extras import RealDictCursor
from pydantic import BaseModel

from backend.auth import get_core_conn, require_farm_access, resolve_farm_db_conn
from backend.cloud_ops import _iso, dispatch_farm_remote_action
from backend.insem_api import resolve_inseminator_noa_code, resolve_submission_reason_code
from backend.treatments_api import (
    _enqueue_noa_outbox,
    _invalidate_treat_cache,
    build_treatment_queue_line,
    ensure_treatment_outbox_schema,
)

try:
    IL_TZ = ZoneInfo("Asia/Jerusalem")
except Exception:
    IL_TZ = dt.timezone(dt.timedelta(hours=2))

router = APIRouter(prefix="/api/farms/{farm_id}/noa-outbox", tags=["noa-outbox"])

ALLOWED_STATUSES = ("pending", "needs_review", "sent", "verified", "skipped", "failed")
_LAST_RECONCILE: dict[str, float] = {}
_LAST_VERIFY: dict[str, float] = {}
_TREAT_CAT_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_SCHEMA_OUTBOX_READY: set[str] = set()
_RECONCILE_LOCK = threading.Lock()


def _ensure_outbox_columns(cur, farm_id: str) -> None:
    with _RECONCILE_LOCK:
        if farm_id in _SCHEMA_OUTBOX_READY:
            return
    ensure_treatment_outbox_schema(cur, farm_id)
    cur.execute("""
        ALTER TABLE insem_executions ADD COLUMN IF NOT EXISTS insem_code TEXT;
        ALTER TABLE insem_executions ADD COLUMN IF NOT EXISTS inseminator_noa_code TEXT;
        ALTER TABLE insem_executions ADD COLUMN IF NOT EXISTS noa_bull_id TEXT;
        ALTER TABLE insem_executions ADD COLUMN IF NOT EXISTS noa_bull_name TEXT;
        ALTER TABLE noa_insem_outbox ADD COLUMN IF NOT EXISTS inseminator_noa_code TEXT;
        ALTER TABLE noa_insem_outbox ADD COLUMN IF NOT EXISTS submission_reason TEXT;
        ALTER TABLE noa_insem_outbox ADD COLUMN IF NOT EXISTS submission_reason_code TEXT;
    """)
    cur.connection.commit()
    with _RECONCILE_LOCK:
        _SCHEMA_OUTBOX_READY.add(farm_id)


def invalidate_outbox_verify_cache(farm_id: str | None = None) -> None:
    with _RECONCILE_LOCK:
        if farm_id:
            _LAST_VERIFY.pop(farm_id, None)
            _LAST_RECONCILE.pop(farm_id, None)
        else:
            _LAST_VERIFY.clear()
            _LAST_RECONCILE.clear()


def _today_il() -> dt.date:
    return dt.datetime.now(IL_TZ).date()


def _d10(v: Any) -> str | None:
    if v is None:
        return None
    return v.isoformat()[:10] if hasattr(v, "isoformat") else str(v)[:10]


def _iso(v: Any) -> str | None:
    if v is None:
        return None
    return v.isoformat() if hasattr(v, "isoformat") else str(v)


def _drug_matches_noa(app_drug: str, noa_drug_name: str | None, fields: dict[str, Any]) -> bool:
    hay = " ".join([
        str(fields.get("תרופה") or ""),
        str(fields.get("טיפול") or ""),
        str(fields.get("אבחנה") or ""),
        str(fields.get("תאור הארוע") or ""),
    ]).lower()
    if not hay.strip():
        return False
    d_up = (app_drug or "").upper()
    if noa_drug_name:
        full_noa = " ".join(str(noa_drug_name).split()).lower()
        if len(full_noa) >= 3 and full_noa != "כללי" and full_noa in hay:
            return True
        tok = full_noa.split()[0] if full_noa else ""
        if len(tok) >= 3 and tok != "כללי" and tok in hay:
            return True
    # Common transliteration/prefix hints between app drug names and NOA Hebrew catalog
    hints = {
        "MARBOCYL": ("מרבוסיל", "marbocyl"),
        "TERREXINE": ("טרקסין", "terrexine"),
        "KETOPROSOL": ("קטופרוסול", "ketoprosol"),
        "PROPYLENE": ("פרופילן", "propylene"),
        "PENICILLIN": ("פניצילין", "penicillin"),
        "AMOX": ("אמוקסי", "amox"),
        "METRICURE": ("מטריקור", "metricure"),
        "EXCENEL": ("אקסנל", "אקסאנל", "excenel"),
        "ACTIONIS": ("אקטיוניס", "צפטיופור", "actionis"),
        "RIMADYL": ("רימדיל", "rimadyl"),
        "FLUNIXIN": ("פלוניקסין", "flunixin"),
    }
    for key, alts in hints.items():
        if key in d_up and any(a in hay for a in alts):
            return True
    return False


def verify_open_outboxes_against_noa(cur, farm_id: str) -> dict[str, int]:
    """Verify existing open outbox rows against NOA events_ledger and prune deleted/empty rows."""
    res = {"treatments": 0, "vet": 0, "insem": 0, "cleaned": 0}

    # --- A. Treatments: remove orphaned deleted tasks, then mark NOA-entered courses verified ---
    cur.execute("""
        DELETE FROM noa_treatment_outbox o
        USING treatment_tasks t
        WHERE o.farm_id = %s
          AND o.status IN ('pending', 'needs_review')
          AND o.task_id = t.id
          AND COALESCE(t.is_deleted, FALSE) = TRUE
          AND NOT EXISTS (
              SELECT 1 FROM treatment_tasks t2
              WHERE t2.farm_id = o.farm_id
                AND t2.cow_number = o.cow_number
                AND COALESCE(t2.start_date, t2.injection_date) = o.treatment_date
                AND UPPER(t2.drug) = UPPER(o.app_drug)
                AND COALESCE(t2.is_deleted, FALSE) = FALSE
          );
    """, (farm_id,))
    res["cleaned"] += cur.rowcount

    # Collapse any multi-day follow-up outbox rows onto the course's first day (start_date)
    cur.execute("""
        SELECT o.outbox_id::text AS outbox_id, o.cow_number, t.start_date, o.app_drug,
               o.noa_diag_code, o.noa_treat_code, o.noa_drug_code,
               o.verb, o.dose, o.repeat_days, o.notes
        FROM noa_treatment_outbox o
        JOIN treatment_tasks t ON t.id = o.task_id
        WHERE o.farm_id = %s
          AND o.status IN ('pending', 'needs_review')
          AND t.start_date IS NOT NULL
          AND o.treatment_date > t.start_date
        ORDER BY o.treatment_date ASC;
    """, (farm_id,))
    follow_rows = [dict(r) for r in cur.fetchall()]
    for r in follow_rows:
        cur.execute("""
            SELECT 1 FROM noa_treatment_outbox
            WHERE farm_id = %s AND cow_number = %s AND treatment_date = %s::date
              AND UPPER(app_drug) = UPPER(%s)
            LIMIT 1;
        """, (farm_id, r["cow_number"], r["start_date"], r["app_drug"]))
        if cur.fetchone():
            cur.execute(
                "DELETE FROM noa_treatment_outbox WHERE farm_id = %s AND outbox_id = %s::uuid;",
                (farm_id, r["outbox_id"]),
            )
            res["cleaned"] += cur.rowcount
        else:
            ql = build_treatment_queue_line(
                cow_number=r["cow_number"],
                treatment_date=r["start_date"],
                diag_code=r.get("noa_diag_code"),
                noa_treat_code=r.get("noa_treat_code"),
                noa_drug_code=r.get("noa_drug_code"),
                verb=r.get("verb"),
                dose=r.get("dose"),
                repeat_days=r.get("repeat_days"),
                notes=r.get("notes"),
            )
            cur.execute("""
                UPDATE noa_treatment_outbox
                SET treatment_date = %s::date, queue_line = %s, updated_at = NOW()
                WHERE farm_id = %s AND outbox_id = %s::uuid;
            """, (r["start_date"], ql, farm_id, r["outbox_id"]))
            res["cleaned"] += cur.rowcount

    cur.execute("""
        SELECT o.outbox_id::text AS outbox_id, o.cow_number, o.treatment_date,
               o.app_drug, o.noa_drug_name, o.repeat_days, t.end_date
        FROM noa_treatment_outbox o
        LEFT JOIN treatment_tasks t ON t.id = o.task_id
        WHERE o.farm_id = %s
          AND o.status IN ('pending', 'needs_review', 'sent');
    """, (farm_id,))
    open_tr = [dict(r) for r in cur.fetchall()]
    if open_tr:
        cows = sorted({str(r["cow_number"]).strip() for r in open_tr if r.get("cow_number")})
        min_d = min(r["treatment_date"] for r in open_tr if r.get("treatment_date"))
        if cows and min_d:
            cur.execute("""
                SELECT a.farm_tag, e.event_date::date AS d, e.payload
                FROM events_ledger e
                JOIN animals a ON a.animal_uuid = e.animal_uuid
                WHERE a.farm_tag = ANY(%s)
                  AND COALESCE(e.source_system, '') = 'NOA_EVENTS'
                  AND e.event_category IN ('DIAG_TREAT', 'VET_VISIT_DETAIL')
                  AND e.event_date::date >= %s;
            """, (cows, min_d - dt.timedelta(days=1)))
            noa_diag_by_cow: dict[str, list[tuple[dt.date, dict[str, Any]]]] = {}
            for r in cur.fetchall():
                noa_diag_by_cow.setdefault(str(r["farm_tag"]).strip(), []).append(
                    (r["d"], (r.get("payload") or {}).get("fields") or {})
                )
            matched_tr_ids = []
            for r in open_tr:
                cow = str(r["cow_number"] or "").strip()
                s_dt = r["treatment_date"]
                end_dt = r.get("end_date")
                if not end_dt:
                    rep_days = max(1, int(r.get("repeat_days") or 1))
                    end_dt = s_dt + dt.timedelta(days=rep_days - 1)
                if any(
                    (s_dt - dt.timedelta(days=1)) <= d <= (end_dt + dt.timedelta(days=1))
                    and _drug_matches_noa(r.get("app_drug") or "", r.get("noa_drug_name"), flds)
                    for d, flds in noa_diag_by_cow.get(cow, [])
                ):
                    matched_tr_ids.append(r["outbox_id"])
            if matched_tr_ids:
                cur.execute("""
                    UPDATE noa_treatment_outbox
                    SET status = 'verified', error_message = NULL, updated_at = NOW()
                    WHERE farm_id = %s AND outbox_id::text = ANY(%s);
                """, (farm_id, matched_tr_ids))
                res["treatments"] += cur.rowcount

    # --- B. Vet Visits: clean deleted/empty rows, then mark NOA-entered rows verified ---
    cur.execute("""
        DELETE FROM noa_vet_outbox o
        WHERE o.farm_id = %s
          AND o.status IN ('pending', 'needs_review')
          AND (
              EXISTS (
                  SELECT 1 FROM vet_visit_cows vc
                  WHERE vc.id = o.cow_visit_id AND COALESCE(vc.is_deleted, FALSE) = TRUE
              )
              OR (
                  NULLIF(TRIM(COALESCE(o.diag_name, '')), '') IS NULL
                  AND NULLIF(TRIM(COALESCE(o.treat_name, '')), '') IS NULL
                  AND NULLIF(TRIM(COALESCE(o.drug_name, '')), '') IS NULL
                  AND o.vet_bcs IS NULL
                  AND NOT EXISTS (
                      SELECT 1 FROM vet_visit_cows vc
                      WHERE vc.id = o.cow_visit_id
                        AND (
                            jsonb_array_length(COALESCE(vc.diagnoses_json, '[]'::jsonb)) > 0
                            OR jsonb_array_length(COALESCE(vc.treatments_json, '[]'::jsonb)) > 0
                            OR vc.vet_bcs IS NOT NULL
                        )
                  )
              )
          );
    """, (farm_id,))
    res["cleaned"] += cur.rowcount

    cur.execute("""
        UPDATE noa_vet_outbox o
        SET status = 'verified', error_message = NULL, updated_at = NOW()
        WHERE o.farm_id = %s
          AND o.status IN ('pending', 'needs_review', 'sent')
          AND EXISTS (
              SELECT 1 FROM events_ledger e
              JOIN animals a ON a.animal_uuid = e.animal_uuid
              WHERE a.farm_tag = o.cow_number
                AND e.event_date::date = o.visit_date
                AND COALESCE(e.source_system, '') = 'NOA_EVENTS'
                AND COALESCE(e.payload->>'source_app', '') <> 'BakAI-II Vet'
                AND (
                    e.event_category = 'DIAG_TREAT'
                    OR (
                        (COALESCE(o.diag_name, '') IN ('', 'נבדקה', 'בסדר') AND o.treat_name IS NULL AND o.vet_bcs IS NOT NULL)
                        AND (
                            e.event_category = 'BCS'
                            OR (e.event_category = 'NOA_EVENT'
                                AND COALESCE(e.payload->>'event_type', e.payload->'fields'->>'סוג ארוע', '') = 'מצב גופני')
                        )
                    )
                )
          );
    """, (farm_id,))
    res["vet"] += cur.rowcount

    # --- C. Inseminations: mark pending/needs_review/sent rows verified when NOA has matching INSEM ---
    cur.execute("""
        UPDATE noa_insem_outbox o
        SET status = 'verified', error_message = NULL, updated_at = NOW()
        WHERE o.farm_id = %s
          AND o.status IN ('pending', 'needs_review', 'sent')
          AND EXISTS (
              SELECT 1 FROM events_ledger e
              JOIN animals a ON a.animal_uuid = e.animal_uuid
              WHERE a.farm_tag = o.cow_number
                AND e.event_date::date = o.work_date
                AND e.event_category = 'INSEM'
                AND COALESCE(e.source_system, '') = 'NOA_EVENTS'
                AND COALESCE(e.payload->>'source_app', '') = ''
                AND (
                    (
                        NULLIF(LTRIM(COALESCE(o.bull_id, ''), '0'), '') IS NOT NULL
                        AND NULLIF(LTRIM(COALESCE(e.payload->'fields'->>'מספר פר', ''), '0'), '')
                            = NULLIF(LTRIM(COALESCE(o.bull_id, ''), '0'), '')
                    )
                    OR (
                        NULLIF(REPLACE(COALESCE(o.bull_name, ''), ' ', ''), '') IS NOT NULL
                        AND NULLIF(REPLACE(COALESCE(e.payload->'fields'->>'שם פר', ''), ' ', ''), '')
                            = NULLIF(REPLACE(COALESCE(o.bull_name, ''), ' ', ''), '')
                    )
                )
          );
    """, (farm_id,))
    res["insem"] += cur.rowcount

    # --- D. Body Condition Score (10031): mark pending/needs_review/sent rows verified when NOA has matching BCS ---
    from backend.robot_bcs_api import ensure_bcs_outbox_schema

    ensure_bcs_outbox_schema(cur, farm_id)
    cur.execute("""
        UPDATE noa_bcs_outbox o
        SET status = 'verified', error_message = NULL, updated_at = NOW()
        WHERE o.farm_id = %s
          AND o.status IN ('pending', 'needs_review', 'sent')
          AND EXISTS (
              SELECT 1 FROM events_ledger e
              JOIN animals a ON a.animal_uuid = e.animal_uuid
              WHERE a.farm_tag = o.cow_number
                AND e.event_date::date = o.eval_date
                AND COALESCE(e.source_system, '') = 'NOA_EVENTS'
                AND (
                    e.event_category = 'BCS'
                    OR (e.event_category = 'NOA_EVENT'
                        AND COALESCE(e.payload->>'event_type', e.payload->'fields'->>'סוג ארוע', '') = 'מצב גופני')
                    OR (e.event_category = 'DIAG_TREAT'
                        AND NULLIF(TRIM(COALESCE(e.payload->'fields'->>'מצב גופני', '')), '') IS NOT NULL)
                )
          );
    """, (farm_id,))
    res["bcs"] = res.get("bcs", 0) + cur.rowcount

    return res


def ensure_outboxes_verified(
    cur, farm_id: str, *, force: bool = False, min_interval_sec: float = 30.0
) -> dict[str, int]:
    """Verify open outbox rows at most once per `min_interval_sec`, committing only if changes occurred."""
    _ensure_outbox_columns(cur, farm_id)
    now_m = time.monotonic()
    should_run = force
    if not should_run:
        with _RECONCILE_LOCK:
            last_t = _LAST_VERIFY.get(farm_id, 0.0)
            if (now_m - last_t) >= min_interval_sec:
                _LAST_VERIFY[farm_id] = now_m
                should_run = True
    else:
        with _RECONCILE_LOCK:
            _LAST_VERIFY[farm_id] = now_m

    if not should_run:
        return {"treatments": 0, "vet": 0, "insem": 0, "cleaned": 0}

    counts = verify_open_outboxes_against_noa(cur, farm_id)
    if any(counts.values()):
        cur.connection.commit()
    return counts


def _reconcile_recent_unreported(cur, farm_id: str, days: int = 7) -> dict[str, int]:
    """Verify open outboxes against NOA, then scan last `days` of app records missing in events_ledger."""
    _ensure_outbox_columns(cur, farm_id)
    today = _today_il()
    since = today - dt.timedelta(days=days)
    added = {"treatments": 0, "vet": 0, "insem": 0}
    verify_open_outboxes_against_noa(cur, farm_id)

    # --- 1. Treatments: group manual/vet/calf courses from last 7 days ---
    cur.execute("""
        SELECT t.*, dc.noa_name AS catalog_noa_name
        FROM treatment_tasks t
        LEFT JOIN LATERAL (
            SELECT noa_name FROM drug_catalog
            WHERE farm_id = t.farm_id
              AND (UPPER(name) = UPPER(t.drug) OR UPPER(t.drug) LIKE UPPER(name) || '-%%')
            ORDER BY LENGTH(name) DESC LIMIT 1
        ) dc ON TRUE
        WHERE t.farm_id = %s
          AND COALESCE(t.is_deleted, FALSE) = FALSE
          AND t.section = 'treatment'
          AND t.source IN ('manual', 'vet', 'calf')
          AND COALESCE(t.start_date, t.injection_date) BETWEEN %s AND %s
        ORDER BY COALESCE(t.start_date, t.injection_date) ASC, t.injection_date ASC;
    """, (farm_id, since, today))
    tasks = [dict(r) for r in cur.fetchall()]

    courses: dict[tuple[str, str, str], dict[str, Any]] = {}
    for t in tasks:
        cow = str(t["cow_number"]).strip()
        sdate = _d10(t.get("start_date") or t.get("injection_date")) or ""
        drug = str(t.get("drug") or "").strip()
        k = (cow, sdate, drug.upper())
        if k not in courses:
            rep = dict(t)
            rep["injection_date"] = t.get("start_date") or t.get("injection_date")
            courses[k] = rep

    if courses:
        cur.execute("""
            SELECT a.farm_tag, e.event_date::date AS d, e.payload
            FROM events_ledger e
            JOIN animals a ON a.animal_uuid = e.animal_uuid
            WHERE COALESCE(e.source_system, '') = 'NOA_EVENTS'
              AND e.event_category IN ('DIAG_TREAT', 'VET_VISIT_DETAIL')
              AND e.event_date::date >= %s;
        """, (since - dt.timedelta(days=1),))
        noa_diag_by_cow: dict[str, list[tuple[dt.date, dict[str, Any]]]] = {}
        for r in cur.fetchall():
            noa_diag_by_cow.setdefault(str(r["farm_tag"]).strip(), []).append(
                (r["d"], (r.get("payload") or {}).get("fields") or {})
            )

        cur.execute("""
            SELECT cow_number, treatment_date::text AS td, app_drug
            FROM noa_treatment_outbox
            WHERE farm_id = %s AND treatment_date >= %s;
        """, (farm_id, since - dt.timedelta(days=1)))
        existing_outbox = {
            (str(r["cow_number"]).strip(), str(r["td"])[:10], str(r["app_drug"]).strip().upper())
            for r in cur.fetchall()
        }

        for (cow, sdate, dup), task in courses.items():
            if (cow, sdate, dup) in existing_outbox:
                continue
            s_dt = dt.date.fromisoformat(sdate)
            end_dt = task.get("end_date") or s_dt
            if isinstance(end_dt, str):
                end_dt = dt.date.fromisoformat(end_dt[:10])
            already_in_noa = any(
                (s_dt - dt.timedelta(days=1)) <= d <= (end_dt + dt.timedelta(days=1))
                and _drug_matches_noa(dup, task.get("catalog_noa_name"), flds)
                for d, flds in noa_diag_by_cow.get(cow, [])
            )
            if not already_in_noa:
                _enqueue_noa_outbox(cur, farm_id, task)
                added["treatments"] += 1

    # --- 2. Queue completed or app-documented vet cows from last 7 days with clinical findings missing in events_ledger ---
    cur.execute("""
        SELECT vc.id::text AS cow_visit_id, vc.cow_number, v.visit_date,
               vc.diagnoses_json, vc.treatments_json, vc.vet_bcs, vc.vet_notes
        FROM vet_visit_cows vc
        JOIN vet_visits v ON v.visit_id = vc.visit_id
        WHERE vc.farm_id = %s
          AND v.visit_date BETWEEN %s AND %s
          AND COALESCE(vc.is_deleted, FALSE) = FALSE
          AND (jsonb_array_length(COALESCE(vc.diagnoses_json, '[]'::jsonb)) > 0
               OR jsonb_array_length(COALESCE(vc.treatments_json, '[]'::jsonb)) > 0
               OR vc.vet_bcs IS NOT NULL)
          AND NOT EXISTS (
              SELECT 1 FROM noa_vet_outbox o
              WHERE o.farm_id = vc.farm_id AND o.cow_visit_id = vc.id
          );
    """, (farm_id, since, today))
    vet_candidates = [dict(r) for r in cur.fetchall()]
    for vc in vet_candidates:
        diags = vc.get("diagnoses_json") or []
        treats = vc.get("treatments_json") or []
        pure_bcs_only = (
            vc.get("vet_bcs") is not None
            and not treats
            and all(str(x or "").strip() in ("", "נבדקה", "בסדר") for x in diags)
        )
        cur.execute("""
            SELECT 1 FROM events_ledger e
            JOIN animals a ON a.animal_uuid = e.animal_uuid
            WHERE a.farm_tag = %s
              AND e.event_date::date = %s
              AND COALESCE(e.source_system, '') = 'NOA_EVENTS'
              AND COALESCE(e.payload->>'source_app', '') <> 'BakAI-II Vet'
              AND (
                  e.event_category = 'DIAG_TREAT'
                  OR (%s AND (
                      e.event_category = 'BCS'
                      OR (e.event_category = 'NOA_EVENT'
                          AND COALESCE(e.payload->>'event_type', e.payload->'fields'->>'סוג ארוע', '') = 'מצב גופני')
                  ))
              )
            LIMIT 1;
        """, (vc["cow_number"], vc["visit_date"], pure_bcs_only))
        if cur.fetchone():
            continue
        diags = vc.get("diagnoses_json") or []
        treats = vc.get("treatments_json") or []
        diag_name = ", ".join(str(x) for x in diags if x) or None
        first_diag = str(diags[0] or "").strip() if diags else ""
        mapped_diag_code = None
        if first_diag in ("נבדקה", "בסדר"):
            mapped_diag_code = 499
        elif first_diag:
            cur.execute(
                """
                SELECT item_code FROM farm_reference_rows
                WHERE table_key = 'diagnoses' AND TRIM(item_name) = %s AND item_code ~ '^[0-9]+$'
                LIMIT 1
                """,
                (first_diag,),
            )
            d_hit = cur.fetchone()
            if d_hit:
                mapped_diag_code = int(d_hit["item_code"])
        first_t = treats[0] if treats and isinstance(treats[0], dict) else {}
        cur.execute("""
            INSERT INTO noa_vet_outbox (
                farm_id, cow_visit_id, cow_number, visit_date, event_kind,
                diag_name, noa_diag_code, treat_name, drug_name, vet_bcs, notes, status
            ) VALUES (%s, %s::uuid, %s, %s, 'vet_exam', %s, %s, %s, %s, %s, %s, 'pending');
        """, (
            farm_id, vc["cow_visit_id"], vc["cow_number"], vc["visit_date"],
            diag_name, mapped_diag_code, first_t.get("treatment"), first_t.get("drug"),
            vc.get("vet_bcs"), vc.get("vet_notes"),
        ))
        added["vet"] += 1

    # --- 3. Inseminations: executions from last 7 days missing in events_ledger/outbox ---
    cur.execute("""
        SELECT ex.exec_id::text AS exec_id, ex.cow_number, ex.work_date, ex.company,
               ex.bull_id, ex.bull_name, ex.inseminator_name, ex.inseminator_noa_code,
               COALESCE(c.submission_reason, c.source, 'פדומטר') AS siba
        FROM insem_executions ex
        LEFT JOIN insem_candidates c ON c.candidate_id = ex.candidate_id
        WHERE ex.farm_id = %s
          AND ex.work_date BETWEEN %s AND %s
          AND NOT EXISTS (
              SELECT 1 FROM noa_insem_outbox o
              WHERE o.farm_id = ex.farm_id AND o.exec_id = ex.exec_id
          );
    """, (farm_id, since, today))
    for ex in cur.fetchall():
        cur.execute("""
            SELECT 1 FROM events_ledger e
            JOIN animals a ON a.animal_uuid = e.animal_uuid
            WHERE a.farm_tag = %s
              AND e.event_date::date = %s
              AND e.event_category = 'INSEM'
              AND COALESCE(e.source_system, '') = 'NOA_EVENTS'
              AND COALESCE(e.payload->>'source_app', '') = ''
              AND (
                  (
                      NULLIF(LTRIM(%s, '0'), '') IS NOT NULL
                      AND NULLIF(LTRIM(COALESCE(e.payload->'fields'->>'מספר פר', ''), '0'), '') = NULLIF(LTRIM(%s, '0'), '')
                  )
                  OR (
                      NULLIF(REPLACE(%s, ' ', ''), '') IS NOT NULL
                      AND NULLIF(REPLACE(COALESCE(e.payload->'fields'->>'שם פר', ''), ' ', ''), '') = NULLIF(REPLACE(%s, ' ', ''), '')
                  )
              )
            LIMIT 1;
        """, (
            ex["cow_number"], ex["work_date"],
            str(ex["bull_id"] or ""), str(ex["bull_id"] or ""),
            str(ex["bull_name"] or ""), str(ex["bull_name"] or ""),
        ))
        if cur.fetchone():
            continue
        noa_code, _ = resolve_inseminator_noa_code(cur, farm_id, ex.get("inseminator_name"), ex.get("inseminator_noa_code"))
        siba_clean, siba_code = resolve_submission_reason_code(cur, ex.get("siba"))
        cur.execute("""
            INSERT INTO noa_insem_outbox (
                farm_id, exec_id, cow_number, work_date, company, bull_id, bull_name,
                inseminator_name, inseminator_noa_code, submission_reason, submission_reason_code, status
            ) VALUES (%s, %s::uuid, %s, %s, %s, %s, %s, %s, NULLIF(%s,''), %s, %s, 'pending');
        """, (
            farm_id, ex["exec_id"], ex["cow_number"], ex["work_date"],
            ex["company"], ex["bull_id"], ex["bull_name"], ex["inseminator_name"],
            noa_code or "", siba_clean, siba_code,
        ))
        added["insem"] += 1

    return added


def _fetch_all_queues(cur, farm_id: str) -> dict[str, Any]:
    # 1. Treatments Outbox
    cur.execute("""
        SELECT o.outbox_id::text AS outbox_id, o.task_id::text AS task_id,
               o.cow_number, o.treatment_date,
               o.app_drug, o.noa_drug_code, o.noa_drug_name,
               o.noa_diag_code, o.noa_diag_name, o.noa_treat_code, o.verb,
               o.dose, o.times_per_day, o.repeat_days, o.notes, o.queue_line,
               o.status, o.error_message, o.created_at, o.updated_at,
               t.section, t.reason, t.reason_note, t.reason_leg, t.notes AS task_notes,
               t.treatment_type, t.done AS task_done, t.done_by
        FROM noa_treatment_outbox o
        LEFT JOIN treatment_tasks t ON t.id = o.task_id
        WHERE o.farm_id = %s
        ORDER BY
            CASE o.status WHEN 'pending' THEN 0 WHEN 'needs_review' THEN 1 ELSE 2 END,
            o.treatment_date DESC, o.created_at DESC
        LIMIT 300;
    """, (farm_id,))
    treatments = []
    for r in cur.fetchall():
        d = dict(r)
        d["treatment_date"] = _d10(d.get("treatment_date"))
        d["created_at"] = _iso(d.get("created_at"))
        d["updated_at"] = _iso(d.get("updated_at"))
        treatments.append(d)

    # 2. Vet Visit Outbox
    cur.execute("""
        SELECT o.outbox_id::text AS outbox_id, o.cow_number, o.visit_date, o.event_kind,
               o.diag_name, o.noa_diag_code, o.treat_name, o.noa_treat_code,
               o.drug_name, o.noa_drug_code, o.vet_bcs, o.notes,
               o.status, o.error_message, o.created_at, o.updated_at,
               vc.reason AS visit_reason, vc.examined_by
        FROM noa_vet_outbox o
        LEFT JOIN vet_visit_cows vc ON vc.id = o.cow_visit_id
        WHERE o.farm_id = %s
        ORDER BY
            CASE o.status WHEN 'pending' THEN 0 WHEN 'needs_review' THEN 1 ELSE 2 END,
            o.visit_date DESC, o.created_at DESC
        LIMIT 300;
    """, (farm_id,))
    vet = []
    for r in cur.fetchall():
        d = dict(r)
        d["visit_date"] = _d10(d.get("visit_date"))
        d["created_at"] = _iso(d.get("created_at"))
        d["updated_at"] = _iso(d.get("updated_at"))
        if d.get("vet_bcs") is not None:
            d["vet_bcs"] = float(d["vet_bcs"])
        vet.append(d)

    # 3. Inseminations Outbox
    cur.execute("""
        SELECT o.outbox_id::text AS outbox_id, o.cow_number, o.work_date, o.company,
               o.bull_id, o.bull_name, o.inseminator_name, o.inseminator_noa_code,
               COALESCE(NULLIF(o.submission_reason,''), c.submission_reason, c.source, 'פדומטר') AS submission_reason,
               o.submission_reason_code,
               o.status, o.error_message, o.created_at, o.updated_at,
               ex.is_beef, ex.is_sexed, ex.insem_time::text AS insem_time,
               ex.embryo_ecm_bv, ex.inbreeding_pct, ex.notes
        FROM noa_insem_outbox o
        LEFT JOIN insem_executions ex ON ex.exec_id = o.exec_id
        LEFT JOIN insem_candidates c ON c.candidate_id = ex.candidate_id
        WHERE o.farm_id = %s
        ORDER BY
            CASE o.status WHEN 'pending' THEN 0 WHEN 'needs_review' THEN 1 ELSE 2 END,
            o.work_date DESC, o.created_at DESC
        LIMIT 300;
    """, (farm_id,))
    insem = []
    for r in cur.fetchall():
        d = dict(r)
        d["work_date"] = _d10(d.get("work_date"))
        d["created_at"] = _iso(d.get("created_at"))
        d["updated_at"] = _iso(d.get("updated_at"))
        if not d.get("inseminator_noa_code") and d.get("inseminator_name"):
            nc, _ = resolve_inseminator_noa_code(cur, farm_id, d["inseminator_name"])
            if nc:
                d["inseminator_noa_code"] = nc
        if not d.get("submission_reason_code"):
            sc, scode = resolve_submission_reason_code(cur, d.get("submission_reason"))
            d["submission_reason"] = sc
            d["submission_reason_code"] = scode
        for k in ("embryo_ecm_bv", "inbreeding_pct"):
            if d.get(k) is not None:
                d[k] = float(d[k])
        insem.append(d)

    from backend.robot_bcs_api import ensure_bcs_outbox_schema

    ensure_bcs_outbox_schema(cur, farm_id)
    cur.execute("""
        SELECT outbox_id::text AS outbox_id, cow_number, eval_date, bcs_score,
               eval_mode, evaluator_name, source_kind, notes,
               status, error_message, created_at, updated_at
        FROM noa_bcs_outbox
        WHERE farm_id = %s
        ORDER BY
            CASE status WHEN 'pending' THEN 0 WHEN 'needs_review' THEN 1 ELSE 2 END,
            eval_date DESC, created_at DESC
        LIMIT 300;
    """, (farm_id,))
    bcs = []
    for r in cur.fetchall():
        d = dict(r)
        d["eval_date"] = _d10(d.get("eval_date"))
        d["created_at"] = _iso(d.get("created_at"))
        d["updated_at"] = _iso(d.get("updated_at"))
        if d.get("bcs_score") is not None:
            d["bcs_score"] = float(d["bcs_score"])
        bcs.append(d)

    counts = {
        "treatments_pending": sum(1 for x in treatments if x["status"] in ("pending", "needs_review")),
        "vet_pending": sum(1 for x in vet if x["status"] in ("pending", "needs_review")),
        "insem_pending": sum(1 for x in insem if x["status"] in ("pending", "needs_review")),
        "bcs_pending": sum(1 for x in bcs if x["status"] in ("pending", "needs_review")),
    }
    counts["total_pending"] = counts["treatments_pending"] + counts["vet_pending"] + counts["insem_pending"] + counts["bcs_pending"]

    return {"farm_id": farm_id, "counts": counts, "treatments": treatments, "vet": vet, "insem": insem, "bcs": bcs}


@router.get("/queues")
def get_all_outbox_queues(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    now_m = time.monotonic()
    should_reconcile = False
    with _RECONCILE_LOCK:
        last_t = _LAST_RECONCILE.get(farm_id, 0.0)
        if (now_m - last_t) > 90.0:
            _LAST_RECONCILE[farm_id] = now_m
            should_reconcile = True

    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        reconciled = {"treatments": 0, "vet": 0, "insem": 0}
        if should_reconcile:
            reconciled = _reconcile_recent_unreported(cur, farm_id, days=7)
            conn.commit()
            with _RECONCILE_LOCK:
                _LAST_VERIFY[farm_id] = time.monotonic()
        else:
            ensure_outboxes_verified(cur, farm_id, min_interval_sec=10.0)
        res = _fetch_all_queues(cur, farm_id)
        res["reconciled_last_7_days"] = reconciled
        return res
    finally:
        conn.close()


@router.post("/reconcile")
def reconcile_recent_queues(farm_id: str, request: Request, days: int = 7):
    require_farm_access(request, farm_id, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        reconciled = _reconcile_recent_unreported(cur, farm_id, days=max(1, min(days, 30)))
        conn.commit()
        res = _fetch_all_queues(cur, farm_id)
        res["reconciled_last_7_days"] = reconciled
        return res
    finally:
        conn.close()


class UpdateOutboxStatusBody(BaseModel):
    queue: str  # treatment | vet | insem
    outbox_id: str | None = None
    outbox_ids: list[str] = []
    status: str  # sent | verified | skipped | pending | failed
    note: str | None = None


@router.post("/status")
def update_outbox_status(farm_id: str, body: UpdateOutboxStatusBody, request: Request):
    sess = require_farm_access(request, farm_id, allow_worker=True)
    if body.status not in ALLOWED_STATUSES:
        raise HTTPException(status_code=400, detail="סטטוס לא תקין")

    table_map = {
        "treatment": "noa_treatment_outbox",
        "vet": "noa_vet_outbox",
        "insem": "noa_insem_outbox",
        "bcs": "noa_bcs_outbox",
    }
    tbl = table_map.get(body.queue)
    if not tbl:
        raise HTTPException(status_code=400, detail="queue חייב להיות treatment / vet / insem / bcs")

    ids = list(body.outbox_ids or [])
    if body.outbox_id:
        ids.append(body.outbox_id)
    if not ids:
        raise HTTPException(status_code=400, detail="לא נבחרו רשומות")

    actor = sess.get("label") or "הזנה ידנית"
    note_val = body.note
    if body.status in ("sent", "verified") and not note_val:
        note_val = f"הוזן ידנית ע\"י {actor}"

    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute(f"""
            UPDATE {tbl}
            SET status = %s,
                error_message = CASE WHEN %s = 'pending' THEN NULL ELSE COALESCE(%s, error_message) END,
                updated_at = NOW()
            WHERE farm_id = %s AND outbox_id::text = ANY(%s);
        """, (body.status, body.status, note_val, farm_id, ids))
        updated = cur.rowcount
        conn.commit()
        return {"ok": True, "updated": updated, "status": body.status}
    finally:
        conn.close()


class DeleteOutboxBody(BaseModel):
    queue: str  # treatment | vet | insem
    outbox_id: str
    delete_source: bool = True


@router.post("/delete")
def delete_outbox_item(farm_id: str, body: DeleteOutboxBody, request: Request):
    """Permanently delete an accidental or duplicate unverified event from NOA outbox and its app record."""
    sess = require_farm_access(request, farm_id, allow_worker=True)
    if body.queue == "treatment" and sess.get("role") == "farm_worker":
        raise HTTPException(status_code=403, detail="מחיקת טיפול מותרת למנהל רפת בלבד")

    if body.queue not in ("treatment", "vet", "insem"):
        raise HTTPException(status_code=400, detail="queue חייב להיות treatment / vet / insem")

    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        if body.queue == "insem":
            cur.execute("""
                SELECT outbox_id::text AS outbox_id, exec_id::text AS exec_id,
                       cow_number, work_date, bull_id, bull_name, status
                FROM noa_insem_outbox
                WHERE farm_id = %s AND outbox_id = %s::uuid
                LIMIT 1;
            """, (farm_id, body.outbox_id))
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="רשומה לא נמצאה")
            if row["status"] == "verified":
                raise HTTPException(status_code=400, detail="לא ניתן למחוק הזרעה שכבר אומתה בדוח נעה")

            cur.execute("DELETE FROM noa_insem_outbox WHERE farm_id=%s AND outbox_id=%s::uuid;", (farm_id, body.outbox_id))
            cow = str(row["cow_number"] or "").strip()
            wdate = row["work_date"]
            wdate_str = _d10(wdate)

            if body.delete_source and row.get("exec_id"):
                cur.execute("DELETE FROM insem_executions WHERE farm_id=%s AND exec_id=%s::uuid;", (farm_id, row["exec_id"]))
                if cow and wdate_str:
                    bid = str(row.get("bull_id") or "")
                    bname = str(row.get("bull_name") or "")
                    cur.execute("""
                        DELETE FROM events_ledger
                        WHERE source_system = 'APP_INSEM'
                          AND payload->'fields'->>'זיהוי בן בקר' = %s
                          AND payload->'fields'->>'תאריך הזרעה' = %s
                          AND (
                              COALESCE(payload->'fields'->>'מספר פר', '') = %s
                              OR COALESCE(payload->'fields'->>'שם פר', '') = %s
                          );
                    """, (cow, wdate_str, bid, bname))

                # Re-sync candidate status to whatever execution remains (or back to pending)
                cur.execute("""
                    SELECT bull_id, bull_name, is_beef, inseminator_name
                    FROM insem_executions
                    WHERE farm_id=%s AND work_date=%s AND cow_number=%s
                    ORDER BY created_at DESC LIMIT 1;
                """, (farm_id, wdate, cow))
                rem = cur.fetchone()
                if rem:
                    cur.execute("""
                        UPDATE insem_candidates
                        SET status = 'completed',
                            chosen_bull_id = %s,
                            chosen_bull_name = %s,
                            is_beef = %s,
                            recorded_by = %s,
                            updated_at = NOW()
                        WHERE farm_id=%s AND work_date=%s AND cow_number=%s;
                    """, (rem["bull_id"], rem["bull_name"], bool(rem["is_beef"]), rem["inseminator_name"], farm_id, wdate, cow))
                else:
                    cur.execute("""
                        UPDATE insem_candidates
                        SET status = 'pending',
                            chosen_bull_id = NULL,
                            chosen_bull_name = NULL,
                            not_insem_reason = NULL,
                            recorded_by = NULL,
                            recorded_at = NULL,
                            updated_at = NOW()
                        WHERE farm_id=%s AND work_date=%s AND cow_number=%s;
                    """, (farm_id, wdate, cow))

            try:
                from backend.insem_api import invalidate_insem_cache
                invalidate_insem_cache(farm_id)
            except Exception:
                pass
            cur.execute("""
                INSERT INTO app_state_versions (farm_id, app_key, version, updated_at)
                VALUES (%s, 'insem', 1, NOW())
                ON CONFLICT (farm_id, app_key) DO UPDATE SET
                    version = app_state_versions.version + 1, updated_at = NOW();
            """, (farm_id,))

        elif body.queue == "treatment":
            cur.execute("""
                SELECT outbox_id::text AS outbox_id, task_id::text AS task_id,
                       cow_number, treatment_date, app_drug, status
                FROM noa_treatment_outbox
                WHERE farm_id = %s AND outbox_id = %s::uuid
                LIMIT 1;
            """, (farm_id, body.outbox_id))
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="רשומה לא נמצאה")
            if row["status"] == "verified":
                raise HTTPException(status_code=400, detail="לא ניתן למחוק טיפול שכבר אומת בדוח נעה")

            cur.execute("DELETE FROM noa_treatment_outbox WHERE farm_id=%s AND outbox_id=%s::uuid;", (farm_id, body.outbox_id))
            if body.delete_source and row.get("task_id"):
                cur.execute("UPDATE treatment_tasks SET is_deleted=TRUE, updated_at=NOW() WHERE farm_id=%s AND id=%s::uuid;", (farm_id, row["task_id"]))
                cow = str(row.get("cow_number") or "").strip()
                td_str = _d10(row.get("treatment_date"))
                if cow and td_str:
                    cur.execute("""
                        DELETE FROM events_ledger
                        WHERE source_system = 'APP_TREATMENT'
                          AND event_date::date = %s::date
                          AND animal_uuid IN (SELECT animal_uuid FROM animals WHERE farm_tag = %s)
                          AND COALESCE(payload->'fields'->>'תרופה', '') = %s;
                    """, (td_str, cow, str(row.get("app_drug") or "")))
            cur.execute("""
                INSERT INTO app_state_versions (farm_id, app_key, version, updated_at)
                VALUES (%s, 'treatments', 1, NOW())
                ON CONFLICT (farm_id, app_key) DO UPDATE SET
                    version = app_state_versions.version + 1, updated_at = NOW();
            """, (farm_id,))

        else:  # vet
            cur.execute("""
                SELECT outbox_id::text AS outbox_id, cow_visit_id::text AS cow_visit_id, status
                FROM noa_vet_outbox
                WHERE farm_id = %s AND outbox_id = %s::uuid
                LIMIT 1;
            """, (farm_id, body.outbox_id))
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="רשומה לא נמצאה")
            if row["status"] == "verified":
                raise HTTPException(status_code=400, detail="לא ניתן למחוק אירוע וטרינר שכבר אומת בנעה")
            cur.execute("DELETE FROM noa_vet_outbox WHERE farm_id=%s AND outbox_id=%s::uuid;", (farm_id, body.outbox_id))
            if body.delete_source and row.get("cow_visit_id"):
                cur.execute("""
                    UPDATE vet_visit_cows
                    SET is_deleted = CASE WHEN added_in_app = TRUE THEN TRUE ELSE is_deleted END,
                        diagnoses_json = '[]'::jsonb,
                        treatments_json = '[]'::jsonb,
                        vet_bcs = NULL,
                        vet_notes = NULL,
                        status = 'pending',
                        updated_at = NOW()
                    WHERE farm_id = %s AND id = %s::uuid;
                """, (farm_id, row["cow_visit_id"]))
            cur.execute("""
                INSERT INTO app_state_versions (farm_id, app_key, version, updated_at)
                VALUES (%s, 'vet', 1, NOW())
                ON CONFLICT (farm_id, app_key) DO UPDATE SET
                    version = app_state_versions.version + 1, updated_at = NOW();
            """, (farm_id,))

        conn.commit()
        return {"ok": True, "deleted_outbox_id": body.outbox_id, "queue": body.queue}
    finally:
        conn.close()


@router.get("/export.csv")
def export_outbox_csv(farm_id: str, queue: str, request: Request, status_filter: str = "pending"):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        data = _fetch_all_queues(cur, farm_id)
        rows = data.get(queue if queue in ("treatments", "vet", "insem") else "treatments", [])
        if status_filter == "pending":
            rows = [r for r in rows if r.get("status") in ("pending", "needs_review")]

        buf = io.StringIO()
        buf.write("\ufeff")
        writer = csv.writer(buf)
        if queue == "vet":
            writer.writerow(["תאריך ביקור", "פרה", "סיבת זימון", "אבחנה", "קוד אבחנה נעה", "טיפול", "קוד טיפול נעה", "תרופה", "קוד תרופה נעה", "צ.ג.", "הערות", "סטטוס"])
            for r in rows:
                writer.writerow([r.get("visit_date"), r.get("cow_number"), r.get("visit_reason"), r.get("diag_name"), r.get("noa_diag_code"), r.get("treat_name"), r.get("noa_treat_code"), r.get("drug_name"), r.get("noa_drug_code"), r.get("vet_bcs"), r.get("notes"), r.get("status")])
        elif queue == "insem":
            writer.writerow(["תאריך הזרעה", "שעה", "פרה", "חברה", "קוד פר", "שם פר", "ממוינת", "מזריע", "קוד מזריע נעה", "סיבת הגשה", "קוד סיבה 808", "חמ\"מ עובר", "שארות %", "סטטוס"])
            for r in rows:
                writer.writerow([r.get("work_date"), r.get("insem_time"), r.get("cow_number"), r.get("company"), r.get("bull_id"), r.get("bull_name"), "כן" if r.get("is_sexed") else "לא", r.get("inseminator_name"), r.get("inseminator_noa_code"), r.get("submission_reason"), r.get("submission_reason_code"), r.get("embryo_ecm_bv"), r.get("inbreeding_pct"), r.get("status")])
        else:
            writer.writerow(["תאריך", "פרה", "תרופה באפליקציה", "קוד תרופה נעה", "שם תרופה נעה", "אבחנה", "קוד אבחנה", "קוד טיפול", "פועל", "מינון", "פעמים ביום", "ימים", "הערות", "סטטוס", "שורה להזנה"])
            for r in rows:
                note_out = r.get("notes") or r.get("reason_note") or r.get("task_notes") or ""
                writer.writerow([r.get("treatment_date"), r.get("cow_number"), r.get("app_drug"), r.get("noa_drug_code"), r.get("noa_drug_name"), r.get("noa_diag_name"), r.get("noa_diag_code"), r.get("noa_treat_code"), r.get("verb"), r.get("dose"), r.get("times_per_day"), r.get("repeat_days"), note_out, r.get("status"), r.get("queue_line")])

        return Response(
            content=buf.getvalue().encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename=\"noa_outbox_{queue}_{farm_id}.csv\""},
        )
    finally:
        conn.close()


def _find_active_robot_job(farm_id: str, script_names: str | list[str] | tuple[str, ...], action_name: str) -> dict[str, Any] | None:
    names = [script_names] if isinstance(script_names, str) else list(script_names)
    core = get_core_conn()
    try:
        with core.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT id, farm_id, script_name, status, created_at
                FROM robot_jobs
                WHERE farm_id = %s
                  AND script_name = ANY(%s)
                  AND status IN ('pending', 'running')
                  AND created_at > NOW() - INTERVAL '2 hours'
                ORDER BY id DESC
                LIMIT 1
                """,
                (farm_id, names),
            )
            active_row = cur.fetchone()
        if not active_row:
            return None
        return {
            "id": active_row["id"],
            "farm_id": active_row["farm_id"],
            "action": action_name,
            "script_name": active_row["script_name"],
            "status": active_row["status"],
            "created_at_il": _iso(active_row["created_at"]),
        }
    finally:
        core.close()


class RunInsemRobotBody(BaseModel):
    work_date: str | None = None
    outbox_ids: list[str] = []
    test_one: bool = False


@router.post("/run-insem-robot")
def run_insem_robot_endpoint(farm_id: str, body: RunInsemRobotBody, request: Request):
    require_farm_access(request, farm_id, allow_viewer=False, allow_worker=True)

    clean_wd = (body.work_date or "").strip()[:10] or None
    if clean_wd and not re.match(r"^\d{4}-\d{2}-\d{2}$", clean_wd):
        raise HTTPException(status_code=400, detail="תאריך לא תקין (נדרש YYYY-MM-DD)")

    selected_ids = {str(x).strip() for x in (body.outbox_ids or []) if str(x).strip()}
    for oid in selected_ids:
        if not re.match(r"^[0-9a-fA-F-]{16,40}$", oid):
            raise HTTPException(status_code=400, detail=f"מזהה שורה לא תקין: {oid}")

    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        insem_rows = _fetch_all_queues(cur, farm_id).get("insem", [])
    finally:
        conn.close()

    candidates = [r for r in insem_rows if r.get("status") == "pending"]
    if clean_wd:
        candidates = [r for r in candidates if str(r.get("work_date") or "")[:10] == clean_wd]
    if selected_ids:
        candidates = [r for r in candidates if str(r.get("outbox_id") or "") in selected_ids]

    ready_rows = [
        r for r in candidates
        if str(r.get("bull_id") or "").strip() and str(r.get("inseminator_noa_code") or "").strip()
    ]
    unmapped_rows = [r for r in candidates if r not in ready_rows]

    if not ready_rows:
        if unmapped_rows:
            raise HTTPException(
                status_code=400,
                detail="לרשומות הממתינות חסר קוד מזריע בנעה או קוד פר — יש להשלים מיפוי לפני הרצת הרובוט.",
            )
        raise HTTPException(status_code=400, detail="אין הזרעות ממתינות ומוכנות להזנה עבור הסינון שנבחר.")

    active_job = _find_active_robot_job(farm_id, "cloud_insem_entry.ps1", "insem_entry")
    if active_job:
        return {
            "ok": True,
            "already_running": True,
            "job": active_job,
            "ready_count": len(ready_rows),
            "skipped_unmapped": len(unmapped_rows),
            "cows": [r.get("cow_number") for r in ready_rows],
        }

    dispatch_res = dispatch_farm_remote_action(
        farm_id,
        "insem_entry",
        params={
            "work_date": clean_wd,
            "outbox_ids": [str(r["outbox_id"]) for r in ready_rows],
            "test_one": bool(body.test_one),
        },
    )
    return {
        "ok": True,
        "already_running": False,
        "job": dispatch_res["job"],
        "ready_count": len(ready_rows),
        "skipped_unmapped": len(unmapped_rows),
        "cows": [r.get("cow_number") for r in ready_rows],
    }


class RunTreatmentsRobotBody(BaseModel):
    treatment_date: str | None = None
    outbox_ids: list[str] = []
    test_one: bool = False
    dump_form: bool = False


@router.post("/run-treatments-robot")
def run_treatments_robot_endpoint(farm_id: str, body: RunTreatmentsRobotBody, request: Request):
    require_farm_access(request, farm_id, allow_viewer=False, allow_worker=True)

    clean_td = (body.treatment_date or "").strip()[:10] or None
    if clean_td and not re.match(r"^\d{4}-\d{2}-\d{2}$", clean_td):
        raise HTTPException(status_code=400, detail="תאריך לא תקין (נדרש YYYY-MM-DD)")

    selected_ids = {str(x).strip() for x in (body.outbox_ids or []) if str(x).strip()}
    for oid in selected_ids:
        if not re.match(r"^[0-9a-fA-F-]{16,40}$", oid):
            raise HTTPException(status_code=400, detail=f"מזהה שורה לא תקין: {oid}")

    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        tr_rows = _fetch_all_queues(cur, farm_id).get("treatments", [])
    finally:
        conn.close()

    candidates = [r for r in tr_rows if r.get("status") == "pending"]
    if clean_td:
        candidates = [r for r in candidates if str(r.get("treatment_date") or "")[:10] == clean_td]
    if selected_ids:
        candidates = [r for r in candidates if str(r.get("outbox_id") or "") in selected_ids]

    def _is_valid_noa_code(val: Any) -> bool:
        digs = re.sub(r"\D", "", str(val or ""))
        return bool(digs) and int(digs) > 0

    ready_rows = [
        r for r in candidates
        if _is_valid_noa_code(r.get("noa_drug_code"))
        and _is_valid_noa_code(r.get("noa_treat_code"))
        and _is_valid_noa_code(r.get("noa_diag_code"))
    ]
    unmapped_rows = [r for r in candidates if r not in ready_rows]

    if not ready_rows:
        if unmapped_rows:
            raise HTTPException(
                status_code=400,
                detail="לרשומות הממתינות חסר קוד תרופה (877), קוד טיפול (910) או קוד אבחנה (875) — יש להשלים לפני הפעלת הרובוט.",
            )
        raise HTTPException(status_code=400, detail="אין טיפולים ממתינים ומוכנים להזנה עבור הסינון שנבחר.")

    active_job = _find_active_robot_job(farm_id, ["cloud_treatment_entry.ps1", "cloud_vet_entry.ps1"], "treatment_entry")
    if active_job:
        return {
            "ok": True,
            "already_running": True,
            "job": active_job,
            "ready_count": len(ready_rows),
            "skipped_unmapped": len(unmapped_rows),
            "cows": [r.get("cow_number") for r in ready_rows],
        }

    dispatch_res = dispatch_farm_remote_action(
        farm_id,
        "treatment_entry",
        params={
            "treatment_date": clean_td,
            "outbox_ids": [str(r["outbox_id"]) for r in ready_rows],
            "test_one": bool(body.test_one),
            "dump_form": bool(body.dump_form),
        },
    )
    return {
        "ok": True,
        "already_running": False,
        "job": dispatch_res["job"],
        "ready_count": len(ready_rows),
        "skipped_unmapped": len(unmapped_rows),
        "cows": [r.get("cow_number") for r in ready_rows],
    }


def _sync_visit_noa_feed_to_outbox(cur, farm_id: str, vdate: dt.date) -> int:
    """Expand visit NOA feed rows (with 875/910/877 codes) into pending `noa_vet_outbox` rows."""
    from backend.vet_api import _build_visit_noa_feed

    feed = _build_visit_noa_feed(cur, farm_id, vdate)
    cur.execute(
        """
        SELECT cow_number, id::text AS id
        FROM vet_visit_cows
        WHERE farm_id = %s AND visit_date = %s AND COALESCE(is_deleted, FALSE) = FALSE;
        """,
        (farm_id, vdate),
    )
    vc_map = {str(r["cow_number"]).strip(): r["id"] for r in cur.fetchall()}

    by_cow_pending: dict[str, list[dict[str, Any]]] = {}
    for row in feed.get("rows") or []:
        if row.get("noa_status") in ("verified", "sent", "skipped"):
            continue
        cow = str(row.get("cow_number") or "").strip()
        if cow:
            by_cow_pending.setdefault(cow, []).append(row)

    inserted = 0
    for cow, expanded in by_cow_pending.items():
        cur.execute(
            """
            DELETE FROM noa_vet_outbox
            WHERE farm_id = %s AND visit_date = %s AND cow_number = %s
              AND status IN ('pending', 'needs_review');
            """,
            (farm_id, vdate, cow),
        )
        vc_id = vc_map.get(cow)
        for r in expanded:
            dc_raw = str(r.get("diag_code") or "").strip()
            tc_raw = str(r.get("treat_code") or "").strip()
            drc_raw = str(r.get("drug_code") or "").strip()
            if tc_raw == "999":
                tc_raw = ""
            if drc_raw == "999":
                drc_raw = ""
            note_val = str(r.get("noa_note") or "").strip()
            bcs_val = r.get("bcs")
            if not note_val and bcs_val is not None:
                btype = str(r.get("bcs_type") or "").strip()
                note_val = f"צ.ג. {bcs_val}" + (f" ({btype})" if btype else "")
            cur.execute(
                """
                INSERT INTO noa_vet_outbox (
                    farm_id, cow_visit_id, cow_number, visit_date, event_kind,
                    diag_name, noa_diag_code, treat_name, noa_treat_code,
                    drug_name, noa_drug_code, vet_bcs, notes, status
                ) VALUES (%s, %s::uuid, %s, %s, 'vet_exam', %s, %s, %s, %s, %s, %s, %s, %s, 'pending');
                """,
                (
                    farm_id,
                    vc_id,
                    cow,
                    vdate,
                    r.get("diag_name") or None,
                    int(dc_raw) if dc_raw.isdigit() else 999,
                    (r.get("treat_name") or None) if tc_raw else None,
                    int(tc_raw) if tc_raw.isdigit() else None,
                    (r.get("drug_name") or None) if drc_raw else None,
                    drc_raw or None,
                    bcs_val,
                    note_val or None,
                ),
            )
            inserted += 1
    return inserted


class RunVetRobotBody(BaseModel):
    visit_date: str | None = None
    outbox_ids: list[str] = []
    cow_numbers: list[str] = []
    test_one: bool = False
    dump_form: bool = False


@router.post("/run-vet-robot")
def run_vet_robot_endpoint(farm_id: str, body: RunVetRobotBody, request: Request):
    """Expand & queue vet visit findings for immediate NOA 10252 robot entry."""
    require_farm_access(request, farm_id, allow_viewer=False, allow_worker=True)

    clean_vd = (body.visit_date or "").strip()[:10] or None
    if clean_vd and not re.match(r"^\d{4}-\d{2}-\d{2}$", clean_vd):
        raise HTTPException(status_code=400, detail="תאריך ביקור לא תקין (נדרש YYYY-MM-DD)")

    selected_ids = {str(x).strip() for x in (body.outbox_ids or []) if str(x).strip()}
    for oid in selected_ids:
        if not re.match(r"^[0-9a-fA-F-]{16,40}$", oid):
            raise HTTPException(status_code=400, detail=f"מזהה שורה לא תקין: {oid}")
    selected_cows = {str(x).strip().lstrip("#") for x in (body.cow_numbers or []) if str(x).strip()}

    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_outbox_columns(cur, farm_id)
        if clean_vd:
            _sync_visit_noa_feed_to_outbox(cur, farm_id, dt.date.fromisoformat(clean_vd))
            conn.commit()
        vet_rows = _fetch_all_queues(cur, farm_id).get("vet", [])
    finally:
        conn.close()

    candidates = [r for r in vet_rows if r.get("status") == "pending"]
    if clean_vd:
        candidates = [r for r in candidates if str(r.get("visit_date") or "")[:10] == clean_vd]
    if selected_ids:
        candidates = [r for r in candidates if str(r.get("outbox_id") or "") in selected_ids]
    if selected_cows:
        candidates = [r for r in candidates if str(r.get("cow_number") or "").strip() in selected_cows]

    if not candidates:
        raise HTTPException(status_code=400, detail="אין שורות ביקור וטרינר ממתינות להזנה עבור הסינון שנבחר.")

    active_job = _find_active_robot_job(farm_id, ["cloud_vet_entry.ps1", "cloud_treatment_entry.ps1"], "vet_entry")
    if active_job:
        return {
            "ok": True,
            "already_running": True,
            "job": active_job,
            "ready_count": len(candidates),
            "cows": list(dict.fromkeys(r.get("cow_number") for r in candidates)),
        }

    dispatch_res = dispatch_farm_remote_action(
        farm_id,
        "vet_entry",
        params={
            "visit_date": clean_vd,
            "outbox_ids": [str(r["outbox_id"]) for r in candidates],
            "test_one": bool(body.test_one),
            "dump_form": bool(body.dump_form),
        },
    )
    return {
        "ok": True,
        "already_running": False,
        "job": dispatch_res["job"],
        "ready_count": len(candidates),
        "cows": list(dict.fromkeys(r.get("cow_number") for r in candidates)),
    }


class RunBcsRobotBody(BaseModel):
    eval_date: str | None = None
    source_kind: str | None = None  # vet | cattleeye
    outbox_ids: list[str] = []
    sync_first: bool = True
    test_one: bool = False
    dump_form: bool = False


@router.post("/run-bcs-robot")
def run_bcs_robot_endpoint(farm_id: str, body: RunBcsRobotBody, request: Request):
    """Sync BCS scores (vet or CattleEye) and dispatch NOA 10031 robot entry immediately."""
    require_farm_access(request, farm_id, allow_viewer=False, allow_worker=True)
    from backend.robot_bcs_api import ensure_bcs_outbox_schema, sync_cattleeye_bcs_to_outbox, sync_vet_visit_bcs_to_outbox

    clean_ed = (body.eval_date or "").strip()[:10] or None
    if clean_ed and not re.match(r"^\d{4}-\d{2}-\d{2}$", clean_ed):
        raise HTTPException(status_code=400, detail="תאריך לא תקין (נדרש YYYY-MM-DD)")
    sk = (body.source_kind or "").strip() or None
    if sk and sk not in ("vet", "cattleeye", "manual"):
        raise HTTPException(status_code=400, detail="source_kind לא תקין")

    conn = resolve_farm_db_conn(farm_id)
    sync_info: dict[str, Any] = {}
    try:
        cur = conn.cursor()
        ensure_bcs_outbox_schema(cur, farm_id)
        if body.sync_first:
            if sk == "cattleeye":
                sync_info = sync_cattleeye_bcs_to_outbox(
                    cur, farm_id, target_date=(dt.date.fromisoformat(clean_ed) if clean_ed else None)
                )
            elif clean_ed:
                sync_info = sync_vet_visit_bcs_to_outbox(cur, farm_id, dt.date.fromisoformat(clean_ed))
            conn.commit()
        where = ["farm_id = %s", "status = 'pending'"]
        params: list[Any] = [farm_id]
        if clean_ed:
            where.append("eval_date = %s")
            params.append(clean_ed)
        if sk:
            where.append("source_kind = %s")
            params.append(sk)
        if body.outbox_ids:
            where.append("outbox_id = ANY(%s::uuid[])")
            params.append(body.outbox_ids)
        cur.execute(f"SELECT outbox_id::text AS outbox_id, cow_number FROM noa_bcs_outbox WHERE {' AND '.join(where)} ORDER BY cow_number", tuple(params))
        candidates = [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

    if not candidates:
        raise HTTPException(status_code=400, detail="אין ציוני גוף ממתינים להזנה לנעה עבור הסינון שנבחר.")

    active_job = _find_active_robot_job(farm_id, ["cloud_bcs_entry.ps1"], "bcs_entry")
    if active_job:
        return {
            "ok": True,
            "already_running": True,
            "job": active_job,
            "ready_count": len(candidates),
            "sync_info": sync_info,
            "cows": list(dict.fromkeys(r.get("cow_number") for r in candidates)),
        }

    dispatch_res = dispatch_farm_remote_action(
        farm_id,
        "bcs_entry",
        params={
            "eval_date": clean_ed,
            "source_kind": sk,
            "outbox_ids": [str(r["outbox_id"]) for r in candidates],
            "test_one": bool(body.test_one),
            "dump_form": bool(body.dump_form),
        },
    )
    return {
        "ok": True,
        "already_running": False,
        "job": dispatch_res["job"],
        "ready_count": len(candidates),
        "sync_info": sync_info,
        "cows": list(dict.fromkeys(r.get("cow_number") for r in candidates)),
    }


@router.get("/robot-job/{job_id}")
def get_outbox_robot_job(farm_id: str, job_id: int, request: Request):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    core = get_core_conn()
    try:
        with core.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT id, farm_id, script_name, status,
                       RIGHT(COALESCE(log_output, ''), 4000) AS log_tail,
                       created_at, completed_at
                FROM robot_jobs
                WHERE id = %s AND farm_id = %s
                """,
                (job_id, farm_id),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="משימת רובוט לא נמצאה")

            cur.execute(
                """
                SELECT last_heartbeat_at,
                       EXTRACT(EPOCH FROM (NOW() - last_heartbeat_at))::int AS age_sec,
                       tasks_json
                FROM bakai_farm_heartbeats
                WHERE farm_id = %s
                LIMIT 1
                """,
                (farm_id,),
            )
            hb = cur.fetchone()
        tasks_list = (hb.get("tasks_json") if hb else None) or []
        runner_state = next(
            (str(t.get("State") or "") for t in tasks_list if isinstance(t, dict) and t.get("TaskName") == "BakAI2-JobRunner"),
            "",
        )
        hb_fresh = bool(hb and hb.get("age_sec") is not None and int(hb["age_sec"]) < 300)
        return {
            "ok": True,
            "job": {
                "id": row["id"],
                "farm_id": row["farm_id"],
                "script_name": row["script_name"],
                "status": row["status"],
                "log_tail": row["log_tail"] or "",
                "created_at_il": _iso(row["created_at"]),
                "completed_at_il": _iso(row["completed_at"]),
            },
            "runner_online": hb_fresh and (not runner_state or runner_state == "Running"),
            "runner_last_seen_il": _iso(hb["last_heartbeat_at"]) if hb else None,
            "runner_age_sec": hb.get("age_sec") if hb else None,
        }
    finally:
        core.close()


def _lookup_ref_item(cur, table_key: str, code: str | int | None) -> tuple[str | None, str | None]:
    c_str = str(code or "").strip()
    if not c_str:
        return None, None
    cur.execute(
        """
        SELECT item_code, item_name
        FROM farm_reference_rows
        WHERE table_key = %s AND item_code = %s
        LIMIT 1
        """,
        (table_key, c_str),
    )
    row = cur.fetchone()
    if row:
        return str(row["item_code"]).strip(), row.get("item_name")
    return c_str, None


@router.get("/treatment-catalogs")
def get_treatment_outbox_catalogs(farm_id: str, request: Request):
    """Return NOA diagnoses (875), medical treatments (910), medicines (877), and farm mappings."""
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    now_m = time.monotonic()
    with _RECONCILE_LOCK:
        cached = _TREAT_CAT_CACHE.get(farm_id)
        if cached and (now_m - cached[0]) < 300.0:
            return cached[1]
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_outbox_columns(cur, farm_id)

        cur.execute("""
            SELECT item_code, item_name, row_data
            FROM farm_reference_rows
            WHERE table_key = 'diagnoses' AND NULLIF(TRIM(item_code), '') IS NOT NULL
            ORDER BY CASE WHEN row_data->>'בשימוש' = '1' THEN 0 ELSE 1 END,
                     item_name ASC, item_code ASC;
        """)
        diagnoses = [
            {
                "item_code": str(r["item_code"]).strip(),
                "item_name": str(r.get("item_name") or "").strip(),
                "subject": str((r.get("row_data") or {}).get("נושא") or "").strip(),
                "in_use": str((r.get("row_data") or {}).get("בשימוש") or "") == "1",
            }
            for r in cur.fetchall()
        ]

        cur.execute("""
            SELECT item_code, item_name, row_data
            FROM farm_reference_rows
            WHERE table_key = 'medical_treatments' AND NULLIF(TRIM(item_code), '') IS NOT NULL
            ORDER BY CASE WHEN row_data->>'בשימוש' = '1' THEN 0 ELSE 1 END,
                     item_name ASC, item_code ASC;
        """)
        treatments = [
            {
                "item_code": str(r["item_code"]).strip(),
                "item_name": str(r.get("item_name") or "").strip(),
                "group_name": str((r.get("row_data") or {}).get("קבוצת טיפולים") or "").strip(),
                "in_use": str((r.get("row_data") or {}).get("בשימוש") or "") == "1",
            }
            for r in cur.fetchall()
        ]

        cur.execute("""
            SELECT item_code, item_name, is_active, row_data
            FROM farm_reference_rows
            WHERE table_key = 'medicines' AND NULLIF(TRIM(item_code), '') IS NOT NULL
            ORDER BY CASE WHEN COALESCE(is_active, FALSE) OR row_data->>'בשימוש רפתן' = '1' THEN 0 ELSE 1 END,
                     item_name ASC, item_code ASC;
        """)
        medicines = [
            {
                "item_code": str(r["item_code"]).strip(),
                "item_name": str(r.get("item_name") or "").strip(),
                "group_name": str((r.get("row_data") or {}).get("קבוצה") or "").strip(),
                "in_use": bool(r.get("is_active")) or str((r.get("row_data") or {}).get("בשימוש רפתן") or "") == "1",
                "wait_milk": (r.get("row_data") or {}).get("ימי המתנה חלב"),
                "wait_meat": (r.get("row_data") or {}).get("ימי המתנה בשר"),
            }
            for r in cur.fetchall()
        ]

        cur.execute(
            "SELECT name, noa_treatment_code, verb FROM method_catalog WHERE farm_id = %s ORDER BY name;",
            (farm_id,),
        )
        methods = [dict(r) for r in cur.fetchall()]

        cur.execute(
            "SELECT app_drug, noa_code, noa_name, confidence FROM drug_code_map WHERE farm_id = %s ORDER BY app_drug;",
            (farm_id,),
        )
        drug_aliases = [dict(r) for r in cur.fetchall()]

        res_payload = {
            "farm_id": farm_id,
            "diagnoses": diagnoses,
            "treatments": treatments,
            "medicines": medicines,
            "methods": methods,
            "drug_aliases": drug_aliases,
        }
        with _RECONCILE_LOCK:
            _TREAT_CAT_CACHE[farm_id] = (time.monotonic(), res_payload)
        return res_payload
    finally:
        conn.close()


class UpdateTreatmentOutboxBody(BaseModel):
    noa_diag_code: int | None = None
    noa_diag_name: str | None = None
    noa_treat_code: int | None = None
    verb: str | None = None
    noa_drug_code: str | None = None
    noa_drug_name: str | None = None
    dose: str | None = None
    times_per_day: str | None = None
    repeat_days: int | None = None
    notes: str | None = None
    save_drug_mapping: bool = False


@router.patch("/treatments/{outbox_id}")
@router.post("/treatments/{outbox_id}")
def update_treatment_outbox_row(
    farm_id: str,
    outbox_id: str,
    body: UpdateTreatmentOutboxBody,
    request: Request,
):
    """Allow farmer/operator to enrich or edit a treatment outbox row before NOA entry."""
    require_farm_access(request, farm_id, allow_worker=True)
    if not re.match(r"^[0-9a-fA-F-]{16,40}$", str(outbox_id or "").strip()):
        raise HTTPException(status_code=400, detail="מזהה שורה לא תקין")

    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_outbox_columns(cur, farm_id)
        cur.execute(
            """
            SELECT outbox_id::text AS outbox_id, task_id::text AS task_id,
                   cow_number, treatment_date, app_drug,
                   noa_drug_code, noa_drug_name,
                   noa_diag_code, noa_diag_name,
                   noa_treat_code, verb, dose, times_per_day, repeat_days, notes, status
            FROM noa_treatment_outbox
            WHERE farm_id = %s AND outbox_id = %s::uuid
            LIMIT 1;
            """,
            (farm_id, outbox_id),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="רשומת טיפול לא נמצאה בתור")
        if row["status"] == "verified":
            raise HTTPException(status_code=400, detail="לא ניתן לערוך טיפול שכבר אומת בדוח נעה")

        fields = body.model_fields_set

        diag_code = row.get("noa_diag_code")
        diag_name = row.get("noa_diag_name")
        if "noa_diag_code" in fields:
            if body.noa_diag_code is not None:
                diag_code = int(body.noa_diag_code)
                _, resolved_dname = _lookup_ref_item(cur, "diagnoses", diag_code)
                diag_name = (body.noa_diag_name or "").strip() or resolved_dname or diag_name or ("כללי" if diag_code == 999 else None)
            else:
                diag_code = None
                diag_name = (body.noa_diag_name or "").strip() or None
        elif "noa_diag_name" in fields:
            diag_name = (body.noa_diag_name or "").strip() or None

        treat_code = row.get("noa_treat_code")
        verb = row.get("verb")
        if "noa_treat_code" in fields:
            if body.noa_treat_code is not None:
                treat_code = int(body.noa_treat_code)
                _, resolved_tname = _lookup_ref_item(cur, "medical_treatments", treat_code)
                verb = (body.verb or "").strip() or resolved_tname or verb
            else:
                treat_code = None
                if "verb" in fields:
                    verb = (body.verb or "").strip() or None
        elif "verb" in fields:
            verb = (body.verb or "").strip() or None

        drug_code = row.get("noa_drug_code")
        drug_name = row.get("noa_drug_name")
        if "noa_drug_code" in fields:
            dc = str(body.noa_drug_code or "").strip()
            if dc:
                drug_code = dc
                _, resolved_mname = _lookup_ref_item(cur, "medicines", dc)
                drug_name = (body.noa_drug_name or "").strip() or resolved_mname or drug_name
            else:
                drug_code = None
                drug_name = (body.noa_drug_name or "").strip() or None
        elif "noa_drug_name" in fields:
            drug_name = (body.noa_drug_name or "").strip() or None

        dose = (body.dose or "").strip() or None if "dose" in fields else row.get("dose")
        times_per_day = (body.times_per_day or "").strip() or "1" if "times_per_day" in fields else (row.get("times_per_day") or "1")
        repeat_days = max(1, min(30, int(body.repeat_days or 1))) if "repeat_days" in fields else int(row.get("repeat_days") or 1)
        notes = " ".join(str(body.notes or "").split())[:240] or None if "notes" in fields else row.get("notes")

        review_issues: list[str] = []
        if not drug_code:
            review_issues.append("חסר קוד תרופה 877 (DrugCodeMap)")
        if not treat_code:
            review_issues.append("שיטת מתן ללא קוד 910")

        new_status = row["status"]
        if new_status in ("pending", "needs_review", "failed"):
            new_status = "needs_review" if review_issues else "pending"
        err_msg = "; ".join(review_issues) if review_issues else None

        queue_line = build_treatment_queue_line(
            cow_number=row["cow_number"],
            treatment_date=row["treatment_date"],
            diag_code=diag_code,
            noa_treat_code=treat_code,
            noa_drug_code=drug_code,
            verb=verb,
            dose=dose,
            repeat_days=repeat_days,
            notes=notes,
        )

        cur.execute(
            """
            UPDATE noa_treatment_outbox
            SET noa_diag_code = %s,
                noa_diag_name = %s,
                noa_treat_code = %s,
                verb = %s,
                noa_drug_code = %s,
                noa_drug_name = %s,
                dose = %s,
                times_per_day = %s,
                repeat_days = %s,
                notes = %s,
                queue_line = %s,
                status = %s,
                error_message = %s,
                updated_at = NOW()
            WHERE farm_id = %s AND outbox_id = %s::uuid;
            """,
            (
                diag_code,
                diag_name,
                treat_code,
                verb,
                drug_code,
                drug_name,
                dose,
                times_per_day,
                repeat_days,
                notes,
                queue_line,
                new_status,
                err_msg,
                farm_id,
                outbox_id,
            ),
        )

        if row.get("task_id"):
            cur.execute(
                """
                UPDATE treatment_tasks
                SET reason_noa_code = %s,
                    reason_noa_name = %s,
                    reason = COALESCE(NULLIF(%s, ''), reason),
                    dose = COALESCE(%s, dose),
                    times_per_day = COALESCE(%s, times_per_day),
                    reason_note = %s,
                    notes = %s,
                    updated_at = NOW()
                WHERE farm_id = %s AND id = %s::uuid;
                """,
                (
                    diag_code,
                    diag_name,
                    diag_name or "",
                    dose,
                    times_per_day,
                    notes,
                    notes,
                    farm_id,
                    row["task_id"],
                ),
            )

        propagated_count = 0
        if body.save_drug_mapping and drug_code and str(row.get("app_drug") or "").strip():
            app_drug_raw = str(row["app_drug"]).strip()
            cur.execute(
                """
                INSERT INTO drug_code_map (farm_id, app_drug, noa_code, noa_name, confidence, updated_at)
                VALUES (%s, %s, %s, %s, 'high', NOW())
                ON CONFLICT (farm_id, app_drug) DO UPDATE SET
                    noa_code = EXCLUDED.noa_code,
                    noa_name = COALESCE(EXCLUDED.noa_name, drug_code_map.noa_name),
                    confidence = 'high',
                    updated_at = NOW();
                """,
                (farm_id, app_drug_raw, drug_code, drug_name),
            )
            alpha_target = re.sub(r"[^A-Za-z]", "", app_drug_raw).upper()
            cur.execute(
                """
                SELECT outbox_id::text AS outbox_id, cow_number, treatment_date, app_drug,
                       noa_diag_code, noa_treat_code, verb, dose, repeat_days, notes, status
                FROM noa_treatment_outbox
                WHERE farm_id = %s
                  AND outbox_id <> %s::uuid
                  AND status IN ('pending', 'needs_review')
                  AND COALESCE(noa_drug_code, '') = '';
                """,
                (farm_id, outbox_id),
            )
            for sibling in cur.fetchall():
                s_alpha = re.sub(r"[^A-Za-z]", "", str(sibling.get("app_drug") or "")).upper()
                if str(sibling.get("app_drug") or "").strip().upper() == app_drug_raw.upper() or (alpha_target and s_alpha == alpha_target):
                    sib_missing_treat = not sibling.get("noa_treat_code")
                    sib_issues = ["שיטת מתן ללא קוד 910"] if sib_missing_treat else []
                    sib_status = "needs_review" if sib_issues else "pending"
                    sib_ql = build_treatment_queue_line(
                        cow_number=sibling["cow_number"],
                        treatment_date=sibling["treatment_date"],
                        diag_code=sibling.get("noa_diag_code"),
                        noa_treat_code=sibling.get("noa_treat_code"),
                        noa_drug_code=drug_code,
                        verb=sibling.get("verb"),
                        dose=sibling.get("dose"),
                        repeat_days=sibling.get("repeat_days"),
                        notes=sibling.get("notes"),
                    )
                    cur.execute(
                        """
                        UPDATE noa_treatment_outbox
                        SET noa_drug_code = %s,
                            noa_drug_name = %s,
                            queue_line = %s,
                            status = %s,
                            error_message = %s,
                            updated_at = NOW()
                        WHERE farm_id = %s AND outbox_id = %s::uuid;
                        """,
                        (
                            drug_code,
                            drug_name,
                            sib_ql,
                            sib_status,
                            "; ".join(sib_issues) if sib_issues else None,
                            farm_id,
                            sibling["outbox_id"],
                        ),
                    )
                    propagated_count += 1

        cur.execute(
            """
            INSERT INTO app_state_versions (farm_id, app_key, version, updated_at)
            VALUES (%s, 'treatments', 1, NOW())
            ON CONFLICT (farm_id, app_key) DO UPDATE SET
                version = app_state_versions.version + 1, updated_at = NOW();
            """,
            (farm_id,),
        )
        conn.commit()
        _invalidate_treat_cache(farm_id, include_catalogs=True)
        with _RECONCILE_LOCK:
            if body.save_drug_mapping:
                _TREAT_CAT_CACHE.pop(farm_id, None)
            _LAST_RECONCILE[farm_id] = time.monotonic()
        invalidate_outbox_verify_cache(farm_id)

        return {
            "ok": True,
            "outbox_id": outbox_id,
            "status": new_status,
            "error_message": err_msg,
            "noa_diag_code": diag_code,
            "noa_diag_name": diag_name,
            "noa_treat_code": treat_code,
            "verb": verb,
            "noa_drug_code": drug_code,
            "noa_drug_name": drug_name,
            "dose": dose,
            "times_per_day": times_per_day,
            "repeat_days": repeat_days,
            "notes": notes,
            "queue_line": queue_line,
            "propagated_count": propagated_count,
        }
    finally:
        conn.close()
