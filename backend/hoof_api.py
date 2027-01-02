"""BakAI-II Native Hoof Care & Lameness API (/api/farms/{farm_id}/hoof/*).

Migrated faithfully from BakAI-1 (Base44) onto BakAI-II's Neon PostgreSQL,
using BakAI-II's existing CattleEye observations, NOA reference tables (875),
animal card endpoints, and optional NOA Outbox write-through.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import threading
import uuid
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from psycopg2.extras import Json
from pydantic import BaseModel

from backend.auth import (
    create_hoof_share_token,
    require_farm_access,
    resolve_farm_db_conn,
)
from ingestion.import_base44_trim import HOOF_SCHEMA_SQL

try:
    IL_TZ = ZoneInfo("Asia/Jerusalem")
except Exception:
    IL_TZ = dt.timezone(dt.timedelta(hours=2))

router = APIRouter(prefix="/api/farms/{farm_id}/hoof", tags=["hoof"])

LEGS = ("קדמית שמאל", "קדמית ימין", "אחורית שמאל", "אחורית ימין")
LEG_TO_NOA = {
    "קדמית ימין": "FR",
    "קדמית שמאל": "FL",
    "אחורית ימין": "HR",
    "אחורית שמאל": "HL",
}
TREATMENT_OPTIONS = ("חבישה", "ספריי", "טילוף", "סנדל")
DEFAULT_TREATMENT = "טילוף"
QUICK_FINDINGS = ("DD", "כיב", "אבסס", "טלף כפולה", "פנריציום", "אחר")

TRIMMING_FINDING_TO_NOA: dict[str, dict[str, str]] = {
    "פנריציום": {"code": "171", "text": "פנריציום"},
    "DD": {"code": "394", "text": "דלקת עור הטלף DD"},
    "כיב": {"code": "397", "text": "כיב סוליה"},
    "אבסס": {"code": "396", "text": "אבצס סוליה"},
    "טלף כפולה": {"code": "399", "text": "טלף כפולה"},
    "גוף זר": {"code": "386", "text": "גוף זר בטלף"},
}
NOA_OTHER_DIAGNOSIS = {"code": "999", "text": "אחר"}

DEFAULT_RULES: dict[str, Any] = {
    "recent_trim_days": 10,
    "urgent_score": 70.0,
    "urgent_rise": 25.0,
    "rise_days": 4,
    "medium_min_score": 60.0,
    "medium_min_rise": 5.0,
    "queue_min": 10,
    "urgent_top_severe": 10,
    "urgent_top_trend": 5,
    "trend_min_rise": 10.0,
}

_HOOF_SCHEMA_READY: set[str] = set()
_HOOF_SCHEMA_LOCK = threading.Lock()


def _today_il() -> dt.date:
    return dt.datetime.now(IL_TZ).date()


def _d10(v: Any) -> str | None:
    if v is None:
        return None
    return v.isoformat()[:10] if hasattr(v, "isoformat") else str(v)[:10]


def _ensure_hoof_schema(cur, farm_id: str) -> None:
    with _HOOF_SCHEMA_LOCK:
        if farm_id in _HOOF_SCHEMA_READY:
            return
    cur.execute(HOOF_SCHEMA_SQL)
    cur.connection.commit()
    with _HOOF_SCHEMA_LOCK:
        _HOOF_SCHEMA_READY.add(farm_id)


def _invalidate_shared_caches(farm_id: str) -> None:
    try:
        import backend.main as _m
        with _m._LAMENESS_TRAFFIC_CACHE_LOCK:
            _m._LAMENESS_TRAFFIC_CACHE.pop(farm_id, None)
        with _m._ANIMAL_CARD_LOCK:
            for k in [k for k in _m._ANIMAL_CARD_CACHE if k[0] == farm_id]:
                _m._ANIMAL_CARD_CACHE.pop(k, None)
    except Exception:
        pass


def _load_rules(cur, farm_id: str) -> dict[str, Any]:
    cur.execute("SELECT * FROM trim_rules WHERE farm_id = %s LIMIT 1", (farm_id,))
    row = cur.fetchone()
    if not row:
        return {"farm_id": farm_id, **DEFAULT_RULES}
    out = dict(DEFAULT_RULES)
    for k in DEFAULT_RULES:
        if row.get(k) is not None:
            out[k] = int(row[k]) if isinstance(DEFAULT_RULES[k], int) else float(row[k])
    return {
        "farm_id": farm_id,
        **out,
        "updated_by": row.get("updated_by"),
        "updated_note": row.get("updated_note"),
        "updated_at": row["updated_at"].isoformat() if row.get("updated_at") else None,
    }


def _compute_ce(cur, rules: dict[str, Any]) -> dict[str, Any]:
    from backend.main import _compute_cattleeye_analytics
    return _compute_cattleeye_analytics(
        cur,
        recent_trim_days=int(rules.get("recent_trim_days", 10)),
        rise_days=int(rules.get("rise_days", 4)),
        urgent_score=float(rules.get("urgent_score", 70)),
        medium_min_score=float(rules.get("medium_min_score", 60)),
        urgent_top_severe=int(rules.get("urgent_top_severe", 10)),
        urgent_top_trend=int(rules.get("urgent_top_trend", 5)),
        trend_min_rise=float(rules.get("trend_min_rise", 10)),
        medium_min_rise=float(rules.get("medium_min_rise", 5)),
        queue_min=int(rules.get("queue_min", 10)),
    )


def _fetch_results_map(cur, farm_id: str, *, task_ids: list[str] | None = None, cows: list[str] | None = None) -> tuple[dict[str, list[dict]], dict[str, list[dict]]]:
    by_task: dict[str, list[dict]] = {}
    by_cow: dict[str, list[dict]] = {}
    where = ["farm_id = %s"]
    params: list[Any] = [farm_id]
    if task_ids is not None and cows is not None:
        if not task_ids and not cows:
            return by_task, by_cow
        parts = []
        if task_ids:
            parts.append("task_id = ANY(%s)")
            params.append(task_ids)
        if cows:
            parts.append("cow_number = ANY(%s)")
            params.append(cows)
        where.append("(" + " OR ".join(parts) + ")")
    elif task_ids is not None:
        if not task_ids:
            return by_task, by_cow
        where.append("task_id = ANY(%s)")
        params.append(task_ids)
    elif cows is not None:
        if not cows:
            return by_task, by_cow
        where.append("cow_number = ANY(%s)")
        params.append(cows)

    cur.execute(
        f"""
        SELECT result_id, task_id, cow_number, trim_date, leg, leg_status,
               findings, diagnoses, finding_other, treatment, created_at
        FROM trim_results
        WHERE {' AND '.join(where)}
        ORDER BY trim_date DESC NULLS LAST, created_at DESC
        """,
        tuple(params),
    )
    for r in cur.fetchall():
        d = {
            "id": r["result_id"],
            "task_id": r["task_id"],
            "cow_number": r["cow_number"],
            "trim_date": _d10(r["trim_date"]),
            "leg": r["leg"],
            "leg_status": r["leg_status"],
            "findings": list(r.get("findings") or []),
            "diagnoses": list(r.get("diagnoses") or []),
            "finding_other": r.get("finding_other"),
            "treatment": r.get("treatment"),
        }
        if r.get("task_id"):
            by_task.setdefault(r["task_id"], []).append(d)
        by_cow.setdefault(r["cow_number"], []).append(d)
    return by_task, by_cow


def _serialize_task(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": r["task_id"],
        "farm_id": r["farm_id"],
        "cow_number": r["cow_number"],
        "group": r.get("group_name") or "",
        "source": r.get("source") or "דרישה ידנית",
        "request_reason": r.get("request_reason") or "",
        "urgency": r.get("urgency") or "רגיל",
        "mobility_score": float(r["mobility_score"]) if r.get("mobility_score") is not None else None,
        "request_date": _d10(r.get("request_date")),
        "status": r.get("status") or "ממתין",
        "needs_followup": bool(r.get("needs_followup")),
        "antibiotic_recommended": bool(r.get("antibiotic_recommended")),
        "followup_due_date": _d10(r.get("followup_due_date")),
        "trim_date": _d10(r.get("trim_date")),
        "notes": r.get("notes") or "",
        "mobility_days": r.get("mobility_days"),
        "mobility_trend": r.get("mobility_trend"),
        "noa_outbox_sent": bool(r.get("noa_outbox_sent")),
        "created_date": r["created_at"].isoformat() if r.get("created_at") else None,
    }


def _parse_diag_entry(val: str) -> tuple[str | None, str]:
    s = str(val or "").strip()
    if "|" in s:
        code, rest = s.split("|", 1)
        return (code.strip() or None), (rest.strip() or code.strip())
    return None, s


def _build_noa_rows_for_task(task: dict[str, Any], results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    leg_ord = {l: i for i, l in enumerate(("קדמית ימין", "קדמית שמאל", "אחורית ימין", "אחורית שמאל"))}
    ordered = sorted(results, key=lambda r: leg_ord.get(r.get("leg"), 99))
    problems = [r for r in ordered if r.get("leg_status") == "בעיה"]
    cow = str(task.get("cow_number") or "").strip()
    if not problems:
        return [{
            "cow_number": cow,
            "diag_name": "טלוף",
            "noa_diag_code": 499,
            "treat_name": DEFAULT_TREATMENT,
            "noa_treat_code": 702,
            "notes": "תקין",
            "ketosis": "0.0",
            "source": "טילוף",
        }]

    rows: list[dict[str, Any]] = []
    for r in problems:
        diags = [_parse_diag_entry(d) for d in (r.get("diagnoses") or [])]
        diags = [(c, txt) for c, txt in diags if txt]
        findings = [str(f).strip() for f in (r.get("findings") or []) if str(f).strip()]
        if r.get("finding_other"):
            findings.append(str(r["finding_other"]).strip())
        leg = str(r.get("leg") or "").strip()
        leg_code = LEG_TO_NOA.get(leg, leg)
        note = " · ".join([p for p in [f"{leg} ({leg_code})" if leg_code != leg else leg, *findings] if p])
        tr = str(r.get("treatment") or "").strip() or DEFAULT_TREATMENT

        if diags:
            for i, (code_str, txt) in enumerate(diags):
                noa_c = int(code_str) if code_str and code_str.isdigit() else None
                rows.append({
                    "cow_number": cow,
                    "diag_name": f"{txt} ({code_str})" if code_str else txt,
                    "noa_diag_code": noa_c,
                    "treat_name": tr,
                    "noa_treat_code": 702,
                    "notes": note if i == 0 else leg_code,
                    "ketosis": "0.0",
                    "source": "טילוף",
                })
        else:
            mapped = []
            for f_item in (r.get("findings") or []):
                hit = TRIMMING_FINDING_TO_NOA.get(str(f_item).strip())
                if hit and hit not in mapped:
                    mapped.append(hit)
            if not mapped:
                mapped = [NOA_OTHER_DIAGNOSIS]
            for i, m in enumerate(mapped):
                rows.append({
                    "cow_number": cow,
                    "diag_name": f"{m['text']} ({m['code']})",
                    "noa_diag_code": int(m["code"]) if str(m["code"]).isdigit() else None,
                    "treat_name": tr,
                    "noa_treat_code": 702,
                    "notes": note if i == 0 else leg_code,
                    "ketosis": "0.0",
                    "source": "טילוף",
                })
    return rows


def _queue_task_to_noa_outbox(cur, farm_id: str, task: dict[str, Any], results: list[dict[str, Any]]) -> int:
    tdate = _d10(task.get("trim_date")) or _today_il().isoformat()
    cow = str(task.get("cow_number") or "").strip()
    noa_rows = _build_noa_rows_for_task(task, results)
    # Remove old pending/needs_review hoof_trim rows for same cow+date to keep idempotent
    cur.execute(
        """
        DELETE FROM noa_vet_outbox
        WHERE farm_id = %s AND cow_number = %s AND visit_date = %s
          AND event_kind = 'hoof_trim' AND status IN ('pending', 'needs_review')
        """,
        (farm_id, cow, tdate),
    )
    inserted = 0
    for nr in noa_rows:
        cur.execute(
            """
            INSERT INTO noa_vet_outbox (
                farm_id, cow_visit_id, cow_number, visit_date, event_kind,
                diag_name, noa_diag_code, treat_name, noa_treat_code, notes, status
            ) VALUES (%s, NULL, %s, %s, 'hoof_trim', %s, %s, %s, %s, %s, 'pending')
            """,
            (
                farm_id,
                cow,
                tdate,
                nr["diag_name"],
                nr["noa_diag_code"],
                nr["treat_name"],
                nr["noa_treat_code"],
                nr["notes"],
            ),
        )
        inserted += 1
    cur.execute(
        "UPDATE trim_tasks SET noa_outbox_sent = TRUE, updated_at = NOW() WHERE farm_id = %s AND task_id = %s",
        (farm_id, task["id"]),
    )
    try:
        from backend.noa_outbox_api import invalidate_outbox_verify_cache
        invalidate_outbox_verify_cache(farm_id)
    except Exception:
        pass
    return inserted


# === Schemas ===

class BatchRequestBody(BaseModel):
    cows: list[str]
    reason: str = ""
    urgency: str = "רגיל"
    source: str = "דרישה ידנית"
    allow_exited: bool = False


class TaskPatchBody(BaseModel):
    status: str | None = None
    urgency: str | None = None
    request_reason: str | None = None
    notes: str | None = None
    needs_followup: bool | None = None
    antibiotic_recommended: bool | None = None
    followup_due_date: str | None = None


class LegRowInput(BaseModel):
    leg: str
    leg_status: str = "תקין"
    findings: list[str] = []
    diagnoses: list[str] = []
    finding_other: str | None = None
    treatment: str | None = None


class CompleteTaskBody(BaseModel):
    trim_date: str | None = None
    needs_followup: bool = False
    antibiotic_recommended: bool = False
    followup_due_date: str | None = None
    notes: str | None = None
    send_to_noa_outbox: bool = False
    rows: list[LegRowInput]


class RulesUpdateBody(BaseModel):
    recent_trim_days: int = 10
    urgent_score: float = 70
    urgent_rise: float = 25
    rise_days: int = 4
    medium_min_score: float = 60
    medium_min_rise: float = 5
    queue_min: int = 10
    urgent_top_severe: int = 10
    urgent_top_trend: int = 5
    trend_min_rise: float = 10
    updated_note: str | None = None


class CreateRoundBody(BaseModel):
    round_id: str | None = None
    label: str | None = None
    groups: list[str] = []
    note: str | None = None


class MarkRoundCowBody(BaseModel):
    cow_number: str
    trim_date: str | None = None
    notes: str | None = None
    needs_followup: bool = False
    antibiotic_recommended: bool = False
    send_to_noa_outbox: bool = False
    rows: list[LegRowInput] | None = None


class ShareLinkBody(BaseModel):
    round_id: str = ""
    ttl_days: int = 7


# === Endpoints ===

@router.get("/diagnoses")
def get_hoof_diagnoses(farm_id: str, request: Request):
    """Load NOA diagnosis catalog (table 875) with 'גפיים' topic sorted first."""
    require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_hoof_schema(cur, farm_id)
        cur.execute(
            """
            SELECT row_data
            FROM farm_reference_rows
            WHERE table_key = 'diagnoses'
            """
        )
        items = []
        for r in cur.fetchall():
            rd = r.get("row_data") or {}
            txt = str(rd.get("תאור אבחנה") or "").strip()
            used = str(rd.get("בשימוש") if rd.get("בשימוש") is not None else "1").strip().lower()
            if not txt or used in ("0", "false"):
                continue
            code = str(rd.get("קוד אבחנה") or "").strip()
            topic = str(rd.get("נושא") or "").strip() or "כללי"
            items.append({
                "code": code,
                "text": txt,
                "topic": topic,
                "value": f"{code}|{txt}" if code else txt,
            })

        if not items:
            items = [
                {"code": v["code"], "text": v["text"], "topic": "גפיים", "value": f"{v['code']}|{v['text']}"}
                for v in list(TRIMMING_FINDING_TO_NOA.values()) + [NOA_OTHER_DIAGNOSIS]
            ]

        topics = sorted(
            {i["topic"] for i in items},
            key=lambda x: (0 if x == "גפיים" else 1, x),
        )
        groups = [
            {
                "topic": tp,
                "items": sorted([i for i in items if i["topic"] == tp], key=lambda a: a["text"]),
            }
            for tp in topics
        ]
        return {
            "farm_id": farm_id,
            "quick_findings": list(QUICK_FINDINGS),
            "treatment_options": list(TREATMENT_OPTIONS),
            "default_treatment": DEFAULT_TREATMENT,
            "items": items,
            "groups": groups,
        }
    finally:
        conn.close()


@router.get("/rules")
def get_hoof_rules(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_hoof_schema(cur, farm_id)
        return _load_rules(cur, farm_id)
    finally:
        conn.close()


@router.put("/rules")
def update_hoof_rules(farm_id: str, body: RulesUpdateBody, request: Request):
    user = require_farm_access(request, farm_id, allow_viewer=False, allow_worker=False)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_hoof_schema(cur, farm_id)
        cur.execute(
            """
            INSERT INTO trim_rules (
                farm_id, recent_trim_days, urgent_score, urgent_rise, rise_days,
                medium_min_score, medium_min_rise, queue_min, urgent_top_severe,
                urgent_top_trend, trend_min_rise, updated_by, updated_note, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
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
                updated_by = EXCLUDED.updated_by,
                updated_note = EXCLUDED.updated_note,
                updated_at = NOW();
            """,
            (
                farm_id,
                max(1, min(60, body.recent_trim_days)),
                max(0, min(100, body.urgent_score)),
                max(0, min(100, body.urgent_rise)),
                max(1, min(30, body.rise_days)),
                max(0, min(100, body.medium_min_score)),
                max(0, min(100, body.medium_min_rise)),
                max(0, min(100, body.queue_min)),
                max(0, min(100, body.urgent_top_severe)),
                max(0, min(100, body.urgent_top_trend)),
                max(0, min(100, body.trend_min_rise)),
                user.get("label") or "admin",
                body.updated_note,
            ),
        )
        conn.commit()
        return _load_rules(cur, farm_id)
    finally:
        conn.close()


def _extract_event_desc_field(desc: str, label: str) -> str:
    """Extract a labeled value from a NOA event description string (e.g. 'תרופה: X, טיפול: Y')."""
    if not desc:
        return ""
    m = re.search(rf"{re.escape(label)}\s*:\s*([^,\n]+)", desc)
    return m.group(1).strip() if m else ""


def _is_generic_val(val: str) -> bool:
    v = (val or "").strip()
    return (not v) or v in ("כללי", "ללא", "אין", "-", "—")


def _fetch_queue_history_maps(cur, farm_id: str, cows: list[str], ce_by_tag: dict[str, dict[str, Any]], results_by_cow: dict[str, list[dict]]) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Build per-cow previous-trim info (date + days_ago) and latest lameness treatment (drug + reason + date)."""
    trim_meta: dict[str, dict[str, Any]] = {}
    lameness_treat: dict[str, dict[str, Any]] = {}
    if not cows:
        return trim_meta, lameness_treat

    today = _today_il()

    # 1. Previous trim date strictly from actual hoof trims (trim_results + completed trim_tasks + NOA trim events)
    for cow in cows:
        best_dt: dt.date | None = None
        for r in (results_by_cow.get(cow) or []):
            td = _d10(r.get("trim_date"))
            if td:
                try:
                    d_obj = dt.date.fromisoformat(td)
                    if best_dt is None or d_obj > best_dt:
                        best_dt = d_obj
                except Exception:
                    pass
        if best_dt is not None:
            trim_meta[cow] = {
                "last_trim_date": best_dt.isoformat(),
                "days_since_trim": max(0, (today - best_dt).days),
            }

    try:
        cur.execute(
            """
            SELECT cow_number, MAX(trim_date)::date AS max_td
            FROM trim_tasks
            WHERE farm_id = %s
              AND cow_number = ANY(%s)
              AND COALESCE(is_deleted, FALSE) = FALSE
              AND status IN ('הושלם', 'למעקב')
              AND trim_date IS NOT NULL
              AND trim_date <= %s::date
            GROUP BY cow_number
            """,
            (farm_id, cows, today.isoformat()),
        )
        for r in cur.fetchall():
            cow = str(r.get("cow_number") or "").strip()
            ed = r.get("max_td")
            if not cow or not ed:
                continue
            cur_meta = trim_meta.get(cow)
            if not cur_meta or ed.isoformat() > cur_meta["last_trim_date"]:
                trim_meta[cow] = {
                    "last_trim_date": ed.isoformat(),
                    "days_since_trim": max(0, (today - ed).days),
                }
    except Exception:
        pass

    # 2. Fallback/latest trim from events_ledger/v_canonical_events if newer (actual trims, not bare lameness injections)
    try:
        cur.execute(
            """
            SELECT DISTINCT ON (a.farm_tag)
                a.farm_tag, e.event_date::date AS edate
            FROM v_canonical_events e
            JOIN animals a ON a.animal_uuid = e.animal_uuid
            WHERE a.farm_tag = ANY(%s)
              AND e.event_category IN ('DIAG_TREAT', 'VET_VISIT_DETAIL', 'NOA_EVENT')
              AND e.event_date::date <= %s::date
              AND e.payload::text ~ '(טילוף|טלוף|טלף|כיב|סנדל|דרמט)'
            ORDER BY a.farm_tag, e.event_date DESC
            """,
            (cows, today.isoformat()),
        )
        for r in cur.fetchall():
            cow = str(r.get("farm_tag") or "").strip()
            ed = r.get("edate")
            if not cow or not ed:
                continue
            cur_meta = trim_meta.get(cow)
            if not cur_meta or ed.isoformat() > cur_meta["last_trim_date"]:
                trim_meta[cow] = {
                    "last_trim_date": ed.isoformat(),
                    "days_since_trim": max(0, (today - ed).days),
                }
    except Exception:
        pass

    # 3. Latest lameness / hoof treatment from treatment_tasks (require explicit lameness/hoof reason, not metritis/mastitis)
    try:
        cur.execute(
            """
            SELECT cow_number, drug, treatment_type, dose, reason, reason_noa_name, reason_leg, reason_note,
                   done, done_at, injection_date, start_date
            FROM treatment_tasks
            WHERE farm_id = %s
              AND cow_number = ANY(%s)
              AND COALESCE(is_deleted, FALSE) = FALSE
              AND (done = TRUE OR COALESCE(injection_date, start_date) <= %s::date OR start_date <= %s::date)
              AND (COALESCE(reason,'') || ' ' || COALESCE(reason_noa_name,'') || ' ' || COALESCE(reason_note,'') || ' ' || COALESCE(notes,''))
                  ~* '(צליע|גפיים|גפי|רגל|טילוף|טלף|אבסס|כיב|DD|פנריציום|סנדל)'
            ORDER BY COALESCE(CASE WHEN done THEN done_at::date END, CASE WHEN injection_date <= %s::date THEN injection_date END, start_date) DESC NULLS LAST,
                     done DESC, updated_at DESC
            """,
            (farm_id, cows, today.isoformat(), today.isoformat(), today.isoformat()),
        )
        for r in cur.fetchall():
            cow = str(r.get("cow_number") or "").strip()
            if not cow or cow in lameness_treat:
                continue
            ev_dt = None
            if r.get("done") and r.get("done_at"):
                ev_dt = r["done_at"].date() if hasattr(r["done_at"], "date") else dt.date.fromisoformat(str(r["done_at"])[:10])
            elif r.get("injection_date") and r["injection_date"] <= today:
                ev_dt = r["injection_date"]
            elif r.get("start_date") and r["start_date"] <= today:
                ev_dt = r["start_date"]
            if ev_dt is None:
                continue
            lameness_treat[cow] = {
                "date": ev_dt.isoformat(),
                "days_ago": max(0, (today - ev_dt).days),
                "drug": str(r.get("drug") or "").strip(),
                "treatment": str(r.get("treatment_type") or "").strip(),
                "reason": str(r.get("reason") or r.get("reason_noa_name") or "").strip(),
                "leg": str(r.get("reason_leg") or "").strip(),
                "note": str(r.get("reason_note") or "").strip(),
                "done": bool(r.get("done")),
                "source": "טיפולים",
            }
    except Exception:
        pass

    # 4. Latest lameness / hoof treatment from events_ledger / v_canonical_events
    fallback_diag_only: dict[str, dict[str, Any]] = {}
    try:
        cur.execute(
            """
            SELECT a.farm_tag, e.event_date::date AS edate, e.payload
            FROM v_canonical_events e
            JOIN animals a ON a.animal_uuid = e.animal_uuid
            WHERE a.farm_tag = ANY(%s)
              AND e.event_category IN ('DIAG_TREAT', 'VET_VISIT_DETAIL', 'NOA_EVENT')
              AND e.event_date::date <= %s::date
              AND e.payload::text ~* '(צליע|גפיים|גפי|פנריציום|כיב סוליה|כיב בחרטום|סנדל|אבסס סוליה)'
            ORDER BY e.event_date DESC
            """,
            (cows, today.isoformat()),
        )
        for r in cur.fetchall():
            cow = str(r.get("farm_tag") or "").strip()
            ed = r.get("edate")
            if not cow or not ed:
                continue
            fields = (r.get("payload") or {}).get("fields") or {}
            desc = str(fields.get("תאור הארוע") or fields.get("תיאור הארוע") or "").strip()
            drug = str(fields.get("תרופה") or fields.get("drug") or _extract_event_desc_field(desc, "תרופה") or "").strip()
            reason = str(fields.get("אבחנה") or fields.get("סיבת זימון") or _extract_event_desc_field(desc, "אבחנה") or "").strip()
            treat = str(fields.get("טיפול") or _extract_event_desc_field(desc, "טיפול") or "").strip()
            note = str(fields.get("הערות") or _extract_event_desc_field(desc, "הערות") or "").strip()
            # Exclude metritis/mastitis rows that happen to match unrelated word
            if re.search(r"(רחם|עטין|שליה|קטוזיס)", reason) and not re.search(r"(צליע|גפ|רגל|טלף|כיב|סנדל|פנריציום)", reason):
                continue
            has_real_treat = (not _is_generic_val(drug)) or ("הזרקה" in treat) or ("סנדל" in treat)
            entry = {
                "date": ed.isoformat(),
                "days_ago": max(0, (today - ed).days),
                "drug": "" if _is_generic_val(drug) else drug,
                "treatment": "" if _is_generic_val(treat) else treat,
                "reason": reason,
                "leg": "",
                "note": note,
                "done": True,
                "source": "אירועים",
            }
            if has_real_treat:
                prev = lameness_treat.get(cow)
                if prev is None or entry["date"] > prev["date"]:
                    lameness_treat[cow] = entry
            elif reason:
                prev_fb = fallback_diag_only.get(cow)
                if prev_fb is None or entry["date"] > prev_fb["date"]:
                    fallback_diag_only[cow] = entry
    except Exception:
        pass

    for cow, fb in fallback_diag_only.items():
        if cow not in lameness_treat:
            lameness_treat[cow] = fb

    return trim_meta, lameness_treat


@router.get("/queue")
def get_hoof_queue(farm_id: str, request: Request):
    """Return open TrimTasks + live BakAI-II CattleEye queue suggestions (no side-effect sync)."""
    require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_hoof_schema(cur, farm_id)
        rules = _load_rules(cur, farm_id)
        ce = _compute_ce(cur, rules)
        ce_by_tag = {str(r["farm_tag"]): r for r in (ce.get("all_latest") or [])}

        cur.execute(
            """
            SELECT * FROM trim_tasks
            WHERE farm_id = %s AND COALESCE(is_deleted, FALSE) = FALSE
              AND status IN ('ממתין', 'בטיפול')
            ORDER BY (urgency = 'דחוף') DESC, mobility_score DESC NULLS LAST, created_at DESC
            """,
            (farm_id,),
        )
        raw_tasks = [dict(r) for r in cur.fetchall()]
        tasks = [_serialize_task(r) for r in raw_tasks]
        task_cows = {t["cow_number"] for t in tasks}

        # Live CattleEye candidates from BakAI-II's own analytics (read-only view, or 1-click materialize)
        candidates = []
        for idx_urg, c in enumerate(ce.get("urgent_queue") or []):
            tag = str(c["farm_tag"])
            if tag in task_cows:
                continue
            candidates.append({
                "cow_number": tag,
                "group": c.get("current_group") or "—",
                "urgency": "דחוף",
                "source": "CattleEye",
                "request_reason": c.get("priority_reason") or "ציון צליעה גבוה",
                "mobility_score": c.get("mobility_score"),
                "rise_4d": c.get("rise_4d"),
                "trend_3d": c.get("trend_3d"),
                "bcs": c.get("bcs"),
                "observed_date": c.get("observed_date"),
                "last_trim_date": c.get("last_trim_date"),
                "days_since_trim": c.get("days_since_trim"),
                "history": (c.get("history") or [])[-14:],
                "priority_rank": idx_urg,
            })
        for idx_med, c in enumerate(ce.get("medium_queue") or []):
            tag = str(c["farm_tag"])
            if tag in task_cows:
                continue
            candidates.append({
                "cow_number": tag,
                "group": c.get("current_group") or "—",
                "urgency": "רגיל",
                "source": "CattleEye",
                "request_reason": c.get("priority_reason") or "מעקב ניידות",
                "mobility_score": c.get("mobility_score"),
                "rise_4d": c.get("rise_4d"),
                "trend_3d": c.get("trend_3d"),
                "bcs": c.get("bcs"),
                "observed_date": c.get("observed_date"),
                "last_trim_date": c.get("last_trim_date"),
                "days_since_trim": c.get("days_since_trim"),
                "history": (c.get("history") or [])[-14:],
                "priority_rank": 100 + idx_med,
            })

        all_cows = sorted(task_cows | {c["cow_number"] for c in candidates})
        _, results_by_cow = _fetch_results_map(cur, farm_id, cows=all_cows)
        trim_meta_by_cow, lameness_by_cow = _fetch_queue_history_maps(cur, farm_id, all_cows, ce_by_tag, results_by_cow)
        for t in tasks:
            ce_info = ce_by_tag.get(t["cow_number"])
            if ce_info:
                if t.get("mobility_score") is None:
                    t["mobility_score"] = ce_info.get("mobility_score")
                t["rise_4d"] = ce_info.get("rise_4d")
                t["trend_3d"] = ce_info.get("trend_3d")
                t["bcs"] = ce_info.get("bcs")
                t["observed_date"] = ce_info.get("observed_date")
                t["history"] = (ce_info.get("history") or [])[-14:]
                if not t.get("group"):
                    t["group"] = ce_info.get("current_group") or ""
            else:
                t["history"] = []
            t["last_results"] = (results_by_cow.get(t["cow_number"]) or [])[:8]
            tm = trim_meta_by_cow.get(t["cow_number"])
            t["last_trim_date"] = tm["last_trim_date"] if tm else None
            t["days_since_trim"] = tm["days_since_trim"] if tm else None
            t["last_lameness_treatment"] = lameness_by_cow.get(t["cow_number"])

        for cand in candidates:
            cand["last_results"] = (results_by_cow.get(cand["cow_number"]) or [])[:8]
            tm = trim_meta_by_cow.get(cand["cow_number"])
            cand["last_trim_date"] = tm["last_trim_date"] if tm else None
            cand["days_since_trim"] = tm["days_since_trim"] if tm else None
            cand["last_lameness_treatment"] = lameness_by_cow.get(cand["cow_number"])

        cur.execute(
            """
            SELECT COUNT(*) FILTER (WHERE status = 'למעקב' AND COALESCE(is_deleted, FALSE) = FALSE) AS followups_cnt,
                   COUNT(*) FILTER (WHERE status = 'הושלם' AND COALESCE(is_deleted, FALSE) = FALSE) AS done_cnt
            FROM trim_tasks WHERE farm_id = %s
            """,
            (farm_id,),
        )
        from backend.cattleeye_client import farm_has_cattleeye

        cnts = cur.fetchone() or {}
        has_ce = bool(ce.get("as_of_date")) or farm_has_cattleeye(farm_id, cur)
        return {
            "farm_id": farm_id,
            "has_cattleeye": has_ce,
            "as_of_date": ce.get("as_of_date"),
            "rules": rules,
            "tasks": tasks,
            "cattleeye_candidates": candidates,
            "vet_watch": ce.get("vet_watch") or [],
            "stats": {
                **(ce.get("stats") or {}),
                "open_tasks_count": len(tasks),
                "candidates_count": len(candidates),
                "followups_count": int(cnts.get("followups_cnt") or 0),
                "done_count": int(cnts.get("done_cnt") or 0),
            },
        }
    finally:
        conn.close()


@router.post("/queue/materialize-cattleeye")
def materialize_cattleeye_cow_or_all(farm_id: str, request: Request, cow_number: str | None = None):
    """Explicit user action: create/open a TrimTask from BakAI-II's live CattleEye queue."""
    require_farm_access(request, farm_id, allow_viewer=False, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_hoof_schema(cur, farm_id)
        rules = _load_rules(cur, farm_id)
        ce = _compute_ce(cur, rules)
        pool = [
            *[{**c, "_urg": "דחוף"} for c in (ce.get("urgent_queue") or [])],
            *[{**c, "_urg": "רגיל"} for c in (ce.get("medium_queue") or [])],
        ]
        if cow_number:
            tag = str(cow_number).strip()
            cur.execute(
                """
                SELECT * FROM trim_tasks
                WHERE farm_id = %s AND cow_number = %s AND COALESCE(is_deleted, FALSE) = FALSE
                  AND status IN ('ממתין', 'בטיפול')
                ORDER BY created_at DESC LIMIT 1
                """,
                (farm_id, tag),
            )
            existing = cur.fetchone()
            if existing:
                return {"task": _serialize_task(dict(existing)), "created": False}

            match = next((c for c in pool if str(c["farm_tag"]) == tag), None)
            if not match:
                match = next((c for c in (ce.get("all_latest") or []) if str(c["farm_tag"]) == tag), None)
            cur.execute(
                "SELECT cms.current_group FROM cattle_master_state cms JOIN animals a ON a.animal_uuid = cms.animal_uuid WHERE a.farm_tag = %s LIMIT 1",
                (tag,),
            )
            gr = cur.fetchone()
            grp = (match or {}).get("current_group") or (gr["current_group"] if gr else "") or ""
            tid = str(uuid.uuid4())
            today = _today_il().isoformat()
            cur.execute(
                """
                INSERT INTO trim_tasks (
                    task_id, farm_id, cow_number, group_name, source, request_reason,
                    urgency, mobility_score, request_date, status
                ) VALUES (%s, %s, %s, %s, 'CattleEye', %s, %s, %s, %s, 'ממתין')
                RETURNING *
                """,
                (
                    tid, farm_id, tag, grp,
                    (match or {}).get("priority_reason") or "זיהוי CattleEye",
                    (match or {}).get("_urg") or ("דחוף" if ((match or {}).get("mobility_score") or 0) >= float(rules["urgent_score"]) else "רגיל"),
                    (match or {}).get("mobility_score"),
                    today,
                ),
            )
            created_row = dict(cur.fetchone())
            conn.commit()
            return {"task": _serialize_task(created_row), "created": True}

        # Sync all CattleEye queue candidates into open TrimTasks (explicit user tap only)
        cur.execute(
            "SELECT cow_number FROM trim_tasks WHERE farm_id = %s AND COALESCE(is_deleted, FALSE) = FALSE AND status IN ('ממתין', 'בטיפול')",
            (farm_id,),
        )
        open_cows = {r["cow_number"] for r in cur.fetchall()}
        added = 0
        today = _today_il().isoformat()
        for c in pool:
            tag = str(c["farm_tag"])
            if tag in open_cows:
                continue
            cur.execute(
                """
                INSERT INTO trim_tasks (
                    task_id, farm_id, cow_number, group_name, source, request_reason,
                    urgency, mobility_score, request_date, status
                ) VALUES (%s, %s, %s, %s, 'CattleEye', %s, %s, %s, %s, 'ממתין')
                """,
                (
                    str(uuid.uuid4()), farm_id, tag, c.get("current_group") or "",
                    c.get("priority_reason") or "זיהוי CattleEye", c.get("_urg") or "רגיל",
                    c.get("mobility_score"), today,
                ),
            )
            open_cows.add(tag)
            added += 1
        conn.commit()
        return {"farm_id": farm_id, "added": added}
    finally:
        conn.close()


@router.get("/herd-picker")
def get_hoof_herd_picker(farm_id: str, request: Request, include_exited: bool = False):
    require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_hoof_schema(cur, farm_id)
        where_st = "" if include_exited else "AND cms.herd_status = 'ACTIVE'"
        cur.execute(
            f"""
            SELECT a.farm_tag, cms.current_group, cms.herd_status,
                   (SELECT MAX(observed_date_il) FROM cattleeye_observations co WHERE co.animal_uuid = a.animal_uuid) AS ce_dt
            FROM animals a
            JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
            WHERE 1=1 {where_st}
            ORDER BY (cms.herd_status = 'ACTIVE') DESC,
                     CASE WHEN a.farm_tag ~ '^[0-9]+$' THEN a.farm_tag::bigint ELSE 9999999 END ASC,
                     a.farm_tag ASC
            """
        )
        animals = [
            {
                "cow_number": r["farm_tag"],
                "group": r.get("current_group") or "",
                "exited": str(r.get("herd_status") or "").upper() != "ACTIVE",
            }
            for r in cur.fetchall()
        ]
        cur.execute(
            "SELECT cow_number FROM trim_tasks WHERE farm_id = %s AND COALESCE(is_deleted, FALSE) = FALSE AND status IN ('ממתין', 'בטיפול')",
            (farm_id,),
        )
        in_queue = [r["cow_number"] for r in cur.fetchall()]
        return {"farm_id": farm_id, "animals": animals, "in_queue": in_queue}
    finally:
        conn.close()


@router.post("/tasks/batch")
def add_trim_requests(farm_id: str, body: BatchRequestBody, request: Request):
    """Add manual trim requests cleanly (replaces Base44 addTrimRequests with open-queue dedup)."""
    require_farm_access(request, farm_id, allow_viewer=False, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_hoof_schema(cur, farm_id)
        tags = []
        seen = set()
        for raw in body.cows:
            t = str(raw or "").strip()
            if t and t not in seen:
                seen.add(t)
                tags.append(t)
        if not tags:
            raise HTTPException(status_code=400, detail="נא לבחור לפחות פרה אחת")

        cur.execute(
            "SELECT cow_number FROM trim_tasks WHERE farm_id = %s AND COALESCE(is_deleted, FALSE) = FALSE AND status IN ('ממתין', 'בטיפול')",
            (farm_id,),
        )
        already_open = {r["cow_number"] for r in cur.fetchall()}

        cur.execute(
            """
            SELECT a.farm_tag, cms.current_group, cms.herd_status,
                   (SELECT mobility_score FROM cattleeye_observations co WHERE co.animal_uuid = a.animal_uuid AND mobility_score IS NOT NULL ORDER BY observed_at_utc DESC LIMIT 1) AS latest_mob
            FROM animals a
            LEFT JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
            WHERE a.farm_tag = ANY(%s)
            """,
            (tags,),
        )
        cow_meta = {str(r["farm_tag"]): dict(r) for r in cur.fetchall()}

        today = _today_il().isoformat()
        added = []
        failed = []
        for tag in tags:
            if tag in already_open:
                failed.append({"number": tag, "reason": "כבר ממתינה בתור הטילוף"})
                continue
            meta = cow_meta.get(tag)
            if not meta:
                failed.append({"number": tag, "reason": "פרה לא נמצאה בעדר"})
                continue
            if not body.allow_exited and str(meta.get("herd_status") or "ACTIVE").upper() != "ACTIVE":
                failed.append({"number": tag, "reason": "פרה אינה פעילה בעדר"})
                continue
            tid = str(uuid.uuid4())
            cur.execute(
                """
                INSERT INTO trim_tasks (
                    task_id, farm_id, cow_number, group_name, source, request_reason,
                    urgency, mobility_score, request_date, status
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'ממתין')
                RETURNING *
                """,
                (
                    tid, farm_id, tag, meta.get("current_group") or "",
                    body.source or "דרישה ידנית",
                    (body.reason or "").strip() or None,
                    "דחוף" if body.urgency == "דחוף" else "רגיל",
                    float(meta["latest_mob"]) if meta.get("latest_mob") is not None else None,
                    today,
                ),
            )
            added.append(_serialize_task(dict(cur.fetchone())))
        conn.commit()
        return {"farm_id": farm_id, "added": added, "failed": failed}
    finally:
        conn.close()


@router.get("/tasks/{task_id}")
def get_trim_task_detail(farm_id: str, task_id: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_hoof_schema(cur, farm_id)
        cur.execute(
            "SELECT * FROM trim_tasks WHERE farm_id = %s AND task_id = %s AND COALESCE(is_deleted, FALSE) = FALSE LIMIT 1",
            (farm_id, task_id),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="משימת טילוף לא נמצאה")
        task = _serialize_task(dict(row))
        by_task, by_cow = _fetch_results_map(cur, farm_id, task_ids=[task_id], cows=[task["cow_number"]])
        task_results = by_task.get(task_id, [])
        prev_results = [r for r in by_cow.get(task["cow_number"], []) if r.get("task_id") != task_id][:12]

        # Pull 30d mobility points cleanly from CattleEye
        cur.execute(
            """
            SELECT observed_date_il,
                   ROUND((ARRAY_AGG(mobility_score ORDER BY observed_at_utc DESC) FILTER (WHERE mobility_score IS NOT NULL))[1], 1) AS mobility,
                   ROUND((ARRAY_AGG(bcs ORDER BY observed_at_utc DESC) FILTER (WHERE bcs IS NOT NULL))[1], 2) AS bcs
            FROM cattleeye_observations c
            JOIN animals a ON a.animal_uuid = c.animal_uuid
            WHERE a.farm_tag = %s
              AND c.observed_date_il >= (CURRENT_DATE - INTERVAL '35 days')
            GROUP BY observed_date_il
            ORDER BY observed_date_il ASC
            """,
            (task["cow_number"],),
        )
        ce_hist = [
            {"date": _d10(r["observed_date_il"]), "mobility": float(r["mobility"]) if r.get("mobility") is not None else None, "bcs": float(r["bcs"]) if r.get("bcs") is not None else None}
            for r in cur.fetchall()
        ]
        if task.get("mobility_score") is None and ce_hist:
            pts = [p["mobility"] for p in ce_hist if p["mobility"] is not None]
            if pts:
                task["mobility_score"] = pts[-1]
        return {
            "task": task,
            "results": task_results,
            "previous_results": prev_results,
            "mobility_history": ce_hist,
            "noa_preview": _build_noa_rows_for_task(task, task_results) if task_results else [],
        }
    finally:
        conn.close()


@router.patch("/tasks/{task_id}")
def patch_trim_task(farm_id: str, task_id: str, body: TaskPatchBody, request: Request):
    require_farm_access(request, farm_id, allow_viewer=False, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_hoof_schema(cur, farm_id)
        sets = []
        vals: list[Any] = []
        data = body.model_dump(exclude_none=True)
        for col, val in data.items():
            sets.append(f"{col} = %s")
            vals.append(val)
        if not sets:
            raise HTTPException(status_code=400, detail="אין שדות לעדכון")
        sets.append("updated_at = NOW()")
        vals.extend([farm_id, task_id])
        cur.execute(
            f"UPDATE trim_tasks SET {', '.join(sets)} WHERE farm_id = %s AND task_id = %s AND COALESCE(is_deleted, FALSE) = FALSE RETURNING *",
            tuple(vals),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="משימה לא נמצאה")
        conn.commit()
        return {"task": _serialize_task(dict(row))}
    finally:
        conn.close()


@router.delete("/tasks/{task_id}")
def delete_trim_task(farm_id: str, task_id: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=False, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_hoof_schema(cur, farm_id)
        cur.execute(
            "UPDATE trim_tasks SET is_deleted = TRUE, status = 'בוטל', updated_at = NOW() WHERE farm_id = %s AND task_id = %s RETURNING task_id",
            (farm_id, task_id),
        )
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="משימה לא נמצאה")
        conn.commit()
        return {"deleted": True, "task_id": task_id}
    finally:
        conn.close()


def _upsert_four_leg_results(cur, farm_id: str, task_id: str | None, cow_number: str, trim_date: str, rows: list[LegRowInput]) -> list[dict[str, Any]]:
    saved: list[dict[str, Any]] = []
    for row in rows:
        leg = str(row.leg or "").strip()
        if leg not in LEGS:
            continue
        is_prob = row.leg_status == "בעיה"
        findings = list(row.findings or []) if is_prob else []
        diagnoses = list(row.diagnoses or []) if is_prob else []
        f_other = (row.finding_other or "").strip() or None if is_prob else None
        treatment = (row.treatment or "").strip() or None
        existing = None
        if task_id:
            cur.execute(
                "SELECT result_id FROM trim_results WHERE farm_id = %s AND task_id = %s AND leg = %s ORDER BY created_at DESC LIMIT 1",
                (farm_id, task_id, leg),
            )
            existing = cur.fetchone()
        if existing:
            cur.execute(
                """
                UPDATE trim_results SET
                    trim_date = %s,
                    leg_status = %s,
                    findings = %s,
                    diagnoses = %s,
                    finding_other = %s,
                    treatment = %s,
                    updated_at = NOW()
                WHERE result_id = %s
                RETURNING *
                """,
                (trim_date, "בעיה" if is_prob else "תקין", Json(findings), Json(diagnoses), f_other, treatment, existing["result_id"]),
            )
        else:
            cur.execute(
                """
                INSERT INTO trim_results (
                    result_id, farm_id, task_id, cow_number, trim_date, leg,
                    leg_status, findings, diagnoses, finding_other, treatment
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING *
                """,
                (str(uuid.uuid4()), farm_id, task_id, cow_number, trim_date, leg, "בעיה" if is_prob else "תקין", Json(findings), Json(diagnoses), f_other, treatment),
            )
        r = cur.fetchone()
        saved.append({
            "id": r["result_id"],
            "task_id": r["task_id"],
            "cow_number": r["cow_number"],
            "trim_date": _d10(r["trim_date"]),
            "leg": r["leg"],
            "leg_status": r["leg_status"],
            "findings": list(r.get("findings") or []),
            "diagnoses": list(r.get("diagnoses") or []),
            "finding_other": r.get("finding_other"),
            "treatment": r.get("treatment"),
        })
    return saved


@router.post("/tasks/{task_id}/complete")
def complete_trim_task(farm_id: str, task_id: str, body: CompleteTaskBody, request: Request):
    """Save 4-leg findings & complete task locally; queue to NOA Outbox ONLY if explicitly requested."""
    require_farm_access(request, farm_id, allow_viewer=False, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_hoof_schema(cur, farm_id)
        cur.execute(
            "SELECT * FROM trim_tasks WHERE farm_id = %s AND task_id = %s AND COALESCE(is_deleted, FALSE) = FALSE LIMIT 1",
            (farm_id, task_id),
        )
        trow = cur.fetchone()
        if not trow:
            raise HTTPException(status_code=404, detail="משימה לא נמצאה")
        tdict = dict(trow)
        tdate = _d10(body.trim_date) or _today_il().isoformat()
        due_dt = _d10(body.followup_due_date)
        if body.needs_followup and not due_dt:
            due_dt = (dt.date.fromisoformat(tdate) + dt.timedelta(days=7)).isoformat()
        new_status = "למעקב" if body.needs_followup else "הושלם"

        saved_results = _upsert_four_leg_results(cur, farm_id, task_id, tdict["cow_number"], tdate, body.rows)
        cur.execute(
            """
            UPDATE trim_tasks SET
                status = %s,
                trim_date = %s,
                needs_followup = %s,
                antibiotic_recommended = %s,
                followup_due_date = %s,
                notes = COALESCE(%s, notes),
                updated_at = NOW()
            WHERE farm_id = %s AND task_id = %s
            RETURNING *
            """,
            (new_status, tdate, bool(body.needs_followup), bool(body.antibiotic_recommended), due_dt, body.notes, farm_id, task_id),
        )
        updated_task = _serialize_task(dict(cur.fetchone()))

        outbox_count = 0
        if body.send_to_noa_outbox:
            outbox_count = _queue_task_to_noa_outbox(cur, farm_id, updated_task, saved_results)
            updated_task["noa_outbox_sent"] = True

        conn.commit()
        _invalidate_shared_caches(farm_id)
        return {"task": updated_task, "results": saved_results, "outbox_queued": outbox_count}
    finally:
        conn.close()


@router.post("/tasks/{task_id}/send-outbox")
def send_trim_task_to_outbox(farm_id: str, task_id: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=False, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_hoof_schema(cur, farm_id)
        cur.execute("SELECT * FROM trim_tasks WHERE farm_id = %s AND task_id = %s AND COALESCE(is_deleted, FALSE) = FALSE", (farm_id, task_id))
        trow = cur.fetchone()
        if not trow:
            raise HTTPException(status_code=404, detail="משימה לא נמצאה")
        task = _serialize_task(dict(trow))
        by_task, _ = _fetch_results_map(cur, farm_id, task_ids=[task_id])
        cnt = _queue_task_to_noa_outbox(cur, farm_id, task, by_task.get(task_id, []))
        conn.commit()
        return {"task_id": task_id, "outbox_queued": cnt}
    finally:
        conn.close()


@router.get("/followups")
def get_hoof_followups(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_hoof_schema(cur, farm_id)
        cur.execute(
            """
            SELECT * FROM trim_tasks
            WHERE farm_id = %s AND COALESCE(is_deleted, FALSE) = FALSE AND status = 'למעקב'
            ORDER BY followup_due_date ASC NULLS LAST, trim_date DESC NULLS LAST
            """,
            (farm_id,),
        )
        tasks = [_serialize_task(dict(r)) for r in cur.fetchall()]
        by_task, _ = _fetch_results_map(cur, farm_id, task_ids=[t["id"] for t in tasks])
        for t in tasks:
            t["results"] = by_task.get(t["id"], [])
        return {"farm_id": farm_id, "followups": tasks}
    finally:
        conn.close()


@router.post("/followups/{task_id}/reopen")
def reopen_followup_to_queue(farm_id: str, task_id: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=False, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_hoof_schema(cur, farm_id)
        cur.execute("SELECT * FROM trim_tasks WHERE farm_id = %s AND task_id = %s", (farm_id, task_id))
        old = cur.fetchone()
        if not old:
            raise HTTPException(status_code=404, detail="משימת מעקב לא נמצאה")
        today = _today_il().isoformat()
        new_id = str(uuid.uuid4())
        cur.execute(
            """
            INSERT INTO trim_tasks (
                task_id, farm_id, cow_number, group_name, source, request_reason,
                urgency, mobility_score, request_date, status
            ) VALUES (%s, %s, %s, %s, %s, 'מעקב חוזר', %s, %s, %s, 'ממתין')
            RETURNING *
            """,
            (new_id, farm_id, old["cow_number"], old.get("group_name") or "", old.get("source") or "דרישה ידנית", old.get("urgency") or "רגיל", old.get("mobility_score"), today),
        )
        created = _serialize_task(dict(cur.fetchone()))
        cur.execute("UPDATE trim_tasks SET status = 'הושלם', needs_followup = FALSE, updated_at = NOW() WHERE task_id = %s", (task_id,))
        conn.commit()
        return {"task": created}
    finally:
        conn.close()


@router.get("/done")
def get_hoof_history(farm_id: str, request: Request, days: int = 180):
    """Completed trim history grouped by date + NOA summary rows (matching Base44 Done + NoaDayTable)."""
    require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_hoof_schema(cur, farm_id)
        cur.execute(
            """
            SELECT * FROM trim_tasks
            WHERE farm_id = %s AND COALESCE(is_deleted, FALSE) = FALSE
              AND status IN ('הושלם', 'למעקב')
              AND COALESCE(trim_date, request_date, created_at::date) >= (CURRENT_DATE - (%s || ' days')::interval)::date
            ORDER BY COALESCE(trim_date, request_date) DESC, cow_number ASC
            LIMIT 600
            """,
            (farm_id, max(7, min(730, int(days)))),
        )
        tasks = [_serialize_task(dict(r)) for r in cur.fetchall()]
        tids = [t["id"] for t in tasks]
        by_task, _ = _fetch_results_map(cur, farm_id, task_ids=tids)

        groups_map: dict[str, list[dict]] = {}
        for t in tasks:
            dk = t.get("trim_date") or t.get("request_date") or (t.get("created_date") or "")[:10] or "ללא תאריך"
            t["results"] = by_task.get(t["id"], [])
            t["noa_rows"] = _build_noa_rows_for_task(t, t["results"])
            groups_map.setdefault(dk, []).append(t)

        # Surface orphan TrimResults (historical records imported without parent task_id) under their trim_date
        cur.execute(
            """
            SELECT tr.* FROM trim_results tr
            WHERE tr.farm_id = %s
              AND (tr.task_id IS NULL OR NOT EXISTS (SELECT 1 FROM trim_tasks tt WHERE tt.task_id = tr.task_id AND tt.farm_id = tr.farm_id))
            ORDER BY tr.trim_date DESC NULLS LAST, tr.cow_number ASC
            """,
            (farm_id,),
        )
        orphan_groups: dict[tuple[str, str], list[dict]] = {}
        for r in cur.fetchall():
            dk = _d10(r["trim_date"]) or "ללא תאריך"
            cow = str(r["cow_number"])
            orphan_groups.setdefault((dk, cow), []).append({
                "id": r["result_id"],
                "task_id": r.get("task_id"),
                "cow_number": cow,
                "trim_date": dk,
                "leg": r["leg"],
                "leg_status": r["leg_status"],
                "findings": list(r.get("findings") or []),
                "diagnoses": list(r.get("diagnoses") or []),
                "finding_other": r.get("finding_other"),
                "treatment": r.get("treatment"),
            })
        for (dk, cow), res_list in orphan_groups.items():
            pseudo = {
                "id": f"orphan:{dk}:{cow}",
                "farm_id": farm_id,
                "cow_number": cow,
                "group": "",
                "source": "היסטוריה",
                "request_reason": "ייבוא BakAI-1",
                "urgency": "רגיל",
                "status": "הושלם",
                "trim_date": dk,
                "noa_outbox_sent": False,
                "results": res_list,
                "is_orphan": True,
            }
            pseudo["noa_rows"] = _build_noa_rows_for_task(pseudo, res_list)
            groups_map.setdefault(dk, []).append(pseudo)

        day_groups = []
        for dk in sorted(groups_map.keys(), reverse=True):
            day_tasks = groups_map[dk]
            noa_day_rows = []
            for dt_item in day_tasks:
                noa_day_rows.extend(dt_item.get("noa_rows") or [])
            day_groups.append({
                "date": dk,
                "tasks": day_tasks,
                "total_cows": len(day_tasks),
                "problem_cows": sum(1 for dt_item in day_tasks if any(x.get("leg_status") == "בעיה" for x in (dt_item.get("results") or []))),
                "noa_rows": noa_day_rows,
            })

        return {"farm_id": farm_id, "groups": day_groups}
    finally:
        conn.close()


@router.post("/done/{date_str}/send-outbox")
def send_done_day_to_outbox(farm_id: str, date_str: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=False, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_hoof_schema(cur, farm_id)
        cur.execute(
            """
            SELECT * FROM trim_tasks
            WHERE farm_id = %s AND COALESCE(is_deleted, FALSE) = FALSE
              AND status IN ('הושלם', 'למעקב') AND trim_date = %s
            """,
            (farm_id, date_str),
        )
        tasks = [_serialize_task(dict(r)) for r in cur.fetchall()]
        if not tasks:
            raise HTTPException(status_code=404, detail="לא נמצאו טילופים לתאריך זה")
        by_task, _ = _fetch_results_map(cur, farm_id, task_ids=[t["id"] for t in tasks])
        total_q = 0
        for t in tasks:
            total_q += _queue_task_to_noa_outbox(cur, farm_id, t, by_task.get(t["id"], []))
        conn.commit()
        return {"date": date_str, "tasks_count": len(tasks), "outbox_queued": total_q}
    finally:
        conn.close()


# === Rounds & External Trimmer Workspace ===

@router.get("/rounds")
def list_trim_rounds(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_hoof_schema(cur, farm_id)
        cur.execute(
            """
            SELECT r.*,
                   COUNT(rc.id) AS actual_cows,
                   COUNT(rc.id) FILTER (WHERE rc.status = 'טולפה') AS actual_trimmed
            FROM trim_rounds r
            LEFT JOIN trim_round_cows rc ON rc.farm_id = r.farm_id AND rc.round_id = r.round_id
            WHERE r.farm_id = %s
            GROUP BY r.id
            ORDER BY COALESCE(r.started_at, r.created_at) DESC
            """,
            (farm_id,),
        )
        rounds = [
            {
                "id": r["id"],
                "round_id": r["round_id"],
                "label": r.get("label") or r["round_id"],
                "status": r["status"],
                "planned_cows": int(r["actual_cows"] or r.get("planned_cows") or 0),
                "trimmed_count": int(r["actual_trimmed"] or r.get("trimmed_count") or 0),
                "started_at": r["started_at"].isoformat() if r.get("started_at") else None,
                "closed_at": r["closed_at"].isoformat() if r.get("closed_at") else None,
                "closed_by": r.get("closed_by"),
                "note": r.get("note"),
            }
            for r in cur.fetchall()
        ]
        return {"farm_id": farm_id, "rounds": rounds}
    finally:
        conn.close()


@router.post("/rounds")
def create_trim_round(farm_id: str, body: CreateRoundBody, request: Request):
    """Create a new full or group-scoped trim round populated directly from BakAI-II Neon cattle_master_state."""
    require_farm_access(request, farm_id, allow_viewer=False, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_hoof_schema(cur, farm_id)
        today = _today_il()
        rid = (body.round_id or "").strip() or today.strftime("%Y-%m-%d")
        cur.execute("SELECT 1 FROM trim_rounds WHERE farm_id = %s AND round_id = %s", (farm_id, rid))
        if cur.fetchone():
            rid = f"{rid}-{str(uuid.uuid4())[:4]}"
        lbl = (body.label or "").strip() or f"סבב טילוף {today.strftime('%d/%m/%Y')}"

        where_grp = ""
        params: list[Any] = []
        if body.groups:
            where_grp = "AND cms.current_group = ANY(%s)"
            params.append(body.groups)

        cur.execute(
            f"""
            WITH latest_snap AS (
                SELECT DISTINCT ON (animal_uuid)
                    animal_uuid,
                    NULLIF(payload->>'lactation', '')::int AS lactation,
                    NULLIF(payload->>'days_in_milk', '')::int AS dim,
                    NULLIF(payload->>'days_pregnant', '')::int AS pregnancy_days
                FROM events_ledger
                WHERE event_category = 'HERD_SNAPSHOT'
                ORDER BY animal_uuid, event_date DESC
            ),
            last_trims AS (
                SELECT DISTINCT ON (e.animal_uuid)
                    e.animal_uuid,
                    e.event_date::date AS last_trim_date
                FROM v_canonical_events e
                WHERE e.event_category IN ('DIAG_TREAT', 'VET_VISIT_DETAIL', 'NOA_EVENT')
                  AND e.payload::text ~ '(טילוף|טלוף|טלף|כיב|דרמט)'
                ORDER BY e.animal_uuid, e.event_date DESC
            ),
            latest_ce AS (
                SELECT DISTINCT ON (animal_uuid)
                    animal_uuid,
                    mobility_score
                FROM cattleeye_observations
                WHERE mobility_score IS NOT NULL
                ORDER BY animal_uuid, observed_at_utc DESC
            )
            SELECT a.farm_tag, COALESCE(cms.current_group, 'ללא קבוצה') AS group_name,
                   ls.lactation, ls.dim, ls.pregnancy_days, lt.last_trim_date, lce.mobility_score
            FROM animals a
            JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
            LEFT JOIN latest_snap ls ON ls.animal_uuid = a.animal_uuid
            LEFT JOIN last_trims lt ON lt.animal_uuid = a.animal_uuid
            LEFT JOIN latest_ce lce ON lce.animal_uuid = a.animal_uuid
            WHERE cms.herd_status = 'ACTIVE' {where_grp}
            ORDER BY group_name ASC, lce.mobility_score DESC NULLS LAST,
                     CASE WHEN a.farm_tag ~ '^[0-9]+$' THEN a.farm_tag::bigint ELSE 9999999 END ASC
            """,
            tuple(params),
        )
        cows = [dict(r) for r in cur.fetchall()]
        cur.execute(
            """
            INSERT INTO trim_rounds (id, farm_id, round_id, label, status, planned_cows, trimmed_count, started_at, note)
            VALUES (%s, %s, %s, %s, 'בביצוע', %s, 0, NOW(), %s)
            """,
            (str(uuid.uuid4()), farm_id, rid, lbl, len(cows), body.note),
        )
        for idx, c in enumerate(cows, start=1):
            ltd = c.get("last_trim_date")
            dslt = (today - ltd).days if ltd else None
            cur.execute(
                """
                INSERT INTO trim_round_cows (
                    id, farm_id, round_id, cow_number, group_name, sort_order, status,
                    last_trim_date, days_since_last_trim, mobility_score, dim, lactation, pregnancy_days
                ) VALUES (%s, %s, %s, %s, %s, %s, 'ממתין', %s, %s, %s, %s, %s, %s)
                ON CONFLICT (farm_id, round_id, cow_number) DO NOTHING
                """,
                (
                    str(uuid.uuid4()), farm_id, rid, str(c["farm_tag"]), c.get("group_name"),
                    idx, ltd, dslt,
                    float(c["mobility_score"]) if c.get("mobility_score") is not None else None,
                    c.get("dim"), c.get("lactation"), c.get("pregnancy_days"),
                ),
            )
        conn.commit()
        return {"farm_id": farm_id, "round_id": rid, "label": lbl, "planned_cows": len(cows)}
    finally:
        conn.close()


@router.get("/rounds/{round_id}")
def get_trim_round_detail(farm_id: str, round_id: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_hoof_schema(cur, farm_id)
        cur.execute("SELECT * FROM trim_rounds WHERE farm_id = %s AND round_id = %s LIMIT 1", (farm_id, round_id))
        rnd = cur.fetchone()
        if not rnd:
            raise HTTPException(status_code=404, detail="סבב טילוף לא נמצא")
        cur.execute(
            """
            SELECT * FROM trim_round_cows
            WHERE farm_id = %s AND round_id = %s
            ORDER BY COALESCE(sort_order, 999999), cow_number
            """,
            (farm_id, round_id),
        )
        cows = []
        for r in cur.fetchall():
            cows.append({
                "id": r["id"],
                "cow_number": r["cow_number"],
                "group_name": r.get("group_name") or "ללא קבוצה",
                "sort_order": r.get("sort_order"),
                "status": r.get("status") or "ממתין",
                "trim_date": _d10(r.get("trim_date")),
                "last_trim_date": _d10(r.get("last_trim_date")),
                "days_since_last_trim": r.get("days_since_last_trim"),
                "mobility_score": float(r["mobility_score"]) if r.get("mobility_score") is not None else None,
                "dim": r.get("dim"),
                "lactation": r.get("lactation"),
                "pregnancy_days": r.get("pregnancy_days"),
                "notes": r.get("notes") or "",
                "marked_at": r["marked_at"].isoformat() if r.get("marked_at") else None,
                "marked_by": r.get("marked_by"),
            })
        trimmed_cnt = sum(1 for c in cows if c["status"] == "טולפה")
        return {
            "farm_id": farm_id,
            "round": {
                "id": rnd["id"],
                "round_id": rnd["round_id"],
                "label": rnd.get("label") or rnd["round_id"],
                "status": rnd["status"],
                "planned_cows": len(cows),
                "trimmed_count": trimmed_cnt,
                "started_at": rnd["started_at"].isoformat() if rnd.get("started_at") else None,
                "closed_at": rnd["closed_at"].isoformat() if rnd.get("closed_at") else None,
                "note": rnd.get("note"),
            },
            "cows": cows,
        }
    finally:
        conn.close()


@router.post("/rounds/{round_id}/mark")
def mark_round_cow(farm_id: str, round_id: str, body: MarkRoundCowBody, request: Request):
    user = require_farm_access(request, farm_id, allow_viewer=False, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_hoof_schema(cur, farm_id)
        tdate = _d10(body.trim_date) or _today_il().isoformat()
        cow = str(body.cow_number or "").strip()
        by_lbl = user.get("label") or "מטלף"
        cur.execute(
            """
            UPDATE trim_round_cows SET
                status = 'טולפה',
                trim_date = %s,
                notes = COALESCE(%s, notes),
                marked_at = NOW(),
                marked_by = %s,
                updated_at = NOW()
            WHERE farm_id = %s AND round_id = %s AND cow_number = %s
            RETURNING *
            """,
            (tdate, body.notes, by_lbl, farm_id, round_id, cow),
        )
        rc = cur.fetchone()
        if not rc:
            raise HTTPException(status_code=404, detail="פרה לא נמצאה בסבב")

        created_task = None
        if body.rows:
            cur.execute(
                """
                SELECT * FROM trim_tasks
                WHERE farm_id = %s AND cow_number = %s AND COALESCE(is_deleted, FALSE) = FALSE
                  AND status IN ('ממתין', 'בטיפול')
                ORDER BY created_at DESC LIMIT 1
                """,
                (farm_id, cow),
            )
            trow = cur.fetchone()
            if trow:
                tid = trow["task_id"]
                cur.execute(
                    """
                    UPDATE trim_tasks SET
                        status = %s, trim_date = %s, needs_followup = %s, antibiotic_recommended = %s,
                        followup_due_date = %s, notes = COALESCE(%s, notes), updated_at = NOW()
                    WHERE task_id = %s RETURNING *
                    """,
                    (
                        "למעקב" if body.needs_followup else "הושלם", tdate,
                        bool(body.needs_followup), bool(body.antibiotic_recommended),
                        (dt.date.fromisoformat(tdate) + dt.timedelta(days=7)).isoformat() if body.needs_followup else None,
                        body.notes, tid,
                    ),
                )
                created_task = _serialize_task(dict(cur.fetchone()))
            else:
                tid = str(uuid.uuid4())
                cur.execute(
                    """
                    INSERT INTO trim_tasks (
                        task_id, farm_id, cow_number, group_name, source, request_reason,
                        urgency, mobility_score, request_date, status, needs_followup,
                        antibiotic_recommended, followup_due_date, trim_date, notes
                    ) VALUES (%s, %s, %s, %s, 'דרישה ידנית', 'סבב טילוף', 'רגיל', %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING *
                    """,
                    (
                        tid, farm_id, cow, rc.get("group_name") or "", rc.get("mobility_score"),
                        tdate, "למעקב" if body.needs_followup else "הושלם",
                        bool(body.needs_followup), bool(body.antibiotic_recommended),
                        (dt.date.fromisoformat(tdate) + dt.timedelta(days=7)).isoformat() if body.needs_followup else None,
                        tdate, body.notes,
                    ),
                )
                created_task = _serialize_task(dict(cur.fetchone()))
            saved_results = _upsert_four_leg_results(cur, farm_id, tid, cow, tdate, body.rows)
            if body.send_to_noa_outbox:
                _queue_task_to_noa_outbox(cur, farm_id, created_task, saved_results)

        cur.execute(
            """
            UPDATE trim_rounds SET
                trimmed_count = (SELECT COUNT(*) FROM trim_round_cows WHERE farm_id = %s AND round_id = %s AND status = 'טולפה'),
                updated_at = NOW()
            WHERE farm_id = %s AND round_id = %s
            """,
            (farm_id, round_id, farm_id, round_id),
        )
        conn.commit()
        _invalidate_shared_caches(farm_id)
        return {"marked": True, "cow_number": cow, "task": created_task}
    finally:
        conn.close()


@router.post("/rounds/{round_id}/unmark")
def unmark_round_cow(farm_id: str, round_id: str, cow_number: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=False, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_hoof_schema(cur, farm_id)
        cur.execute(
            """
            UPDATE trim_round_cows SET
                status = 'ממתין', trim_date = NULL, marked_at = NULL, marked_by = NULL, updated_at = NOW()
            WHERE farm_id = %s AND round_id = %s AND cow_number = %s
            RETURNING id
            """,
            (farm_id, round_id, str(cow_number).strip()),
        )
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="פרה לא נמצאה בסבב")
        cur.execute(
            """
            UPDATE trim_rounds SET
                trimmed_count = (SELECT COUNT(*) FROM trim_round_cows WHERE farm_id = %s AND round_id = %s AND status = 'טולפה'),
                updated_at = NOW()
            WHERE farm_id = %s AND round_id = %s
            """,
            (farm_id, round_id, farm_id, round_id),
        )
        conn.commit()
        return {"unmarked": True, "cow_number": cow_number}
    finally:
        conn.close()


@router.post("/rounds/{round_id}/status")
def set_trim_round_status(farm_id: str, round_id: str, status: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=False, allow_worker=True)
    if status not in ("בביצוע", "הושלם", "נסגר"):
        raise HTTPException(status_code=400, detail="סטטוס סבב לא תקין")
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _ensure_hoof_schema(cur, farm_id)
        cur.execute(
            """
            UPDATE trim_rounds SET
                status = %s,
                closed_at = CASE WHEN %s = 'נסגר' THEN NOW() ELSE NULL END,
                updated_at = NOW()
            WHERE farm_id = %s AND round_id = %s RETURNING *
            """,
            (status, status, farm_id, round_id),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="סבב לא נמצא")
        conn.commit()
        return {"round_id": round_id, "status": row["status"]}
    finally:
        conn.close()


@router.post("/share-link")
def create_hoof_trimmer_share_link(farm_id: str, body: ShareLinkBody, request: Request):
    """Create a 7-day external trimmer access link (?share=...) for /app/hoof/."""
    require_farm_access(request, farm_id, allow_viewer=False, allow_worker=False)
    ttl = max(1, min(30, int(body.ttl_days or 7))) * 24 * 3600
    tok, exp = create_hoof_share_token(farm_id, round_id=body.round_id or "", ttl_seconds=ttl)
    rel_url = f"/app/hoof/?farm={farm_id}&share={tok}" + (f"&round={body.round_id}&tab=round" if body.round_id else "")
    return {"farm_id": farm_id, "share_token": tok, "expires_at": exp, "url": rel_url}
