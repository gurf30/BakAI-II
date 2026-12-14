"""BakAI-II NOA Manual Entry & Robot Outbox API (/api/farms/{farm_id}/noa-outbox/*).

Provides clean structured tables for human operators to manually enter records
into NOA until automated NOA writeback robots are enabled, tracking status cleanly
across Treatments, Vet Visits, and Inseminations.
"""
from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

from backend.auth import require_farm_access, resolve_farm_db_conn

router = APIRouter(prefix="/api/farms/{farm_id}/noa-outbox", tags=["noa-outbox"])

ALLOWED_STATUSES = ("pending", "needs_review", "sent", "verified", "skipped", "failed")


def _d10(v: Any) -> str | None:
    if v is None:
        return None
    return v.isoformat()[:10] if hasattr(v, "isoformat") else str(v)[:10]


def _iso(v: Any) -> str | None:
    if v is None:
        return None
    return v.isoformat() if hasattr(v, "isoformat") else str(v)


def _fetch_all_queues(cur, farm_id: str) -> dict[str, Any]:
    # 1. Treatments Outbox
    cur.execute("""
        SELECT o.outbox_id::text AS outbox_id, o.cow_number, o.treatment_date,
               o.app_drug, o.noa_drug_code, o.noa_drug_name,
               o.noa_diag_code, o.noa_diag_name, o.noa_treat_code, o.verb,
               o.dose, o.times_per_day, o.repeat_days, o.queue_line,
               o.status, o.error_message, o.created_at, o.updated_at,
               t.section, t.reason, t.treatment_type, t.done AS task_done, t.done_by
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

    # 2. Vet Visit Outbox (enrich with exact NOA diagnosis/treatment/drug codes if missing)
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
               o.bull_id, o.bull_name, o.inseminator_name, o.status, o.error_message,
               o.created_at, o.updated_at,
               ex.is_beef, ex.is_sexed, ex.insem_time::text AS insem_time,
               ex.embryo_ecm_bv, ex.inbreeding_pct, ex.notes
        FROM noa_insem_outbox o
        LEFT JOIN insem_executions ex ON ex.exec_id = o.exec_id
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
        for k in ("embryo_ecm_bv", "inbreeding_pct"):
            if d.get(k) is not None:
                d[k] = float(d[k])
        insem.append(d)

    counts = {
        "treatments_pending": sum(1 for x in treatments if x["status"] in ("pending", "needs_review")),
        "vet_pending": sum(1 for x in vet if x["status"] in ("pending", "needs_review")),
        "insem_pending": sum(1 for x in insem if x["status"] in ("pending", "needs_review")),
    }
    counts["total_pending"] = counts["treatments_pending"] + counts["vet_pending"] + counts["insem_pending"]

    return {"farm_id": farm_id, "counts": counts, "treatments": treatments, "vet": vet, "insem": insem}


@router.get("/queues")
def get_all_outbox_queues(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        return _fetch_all_queues(cur, farm_id)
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
    }
    tbl = table_map.get(body.queue)
    if not tbl:
        raise HTTPException(status_code=400, detail="queue חייב להיות treatment / vet / insem")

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
        buf.write("\ufeff")  # UTF-8 BOM for Excel Hebrew compatibility
        writer = csv.writer(buf)
        if queue == "vet":
            writer.writerow(["תאריך ביקור", "פרה", "סיבת זימון", "אבחנה", "קוד אבחנה נעה", "טיפול", "קוד טיפול נעה", "תרופה", "קוד תרופה נעה", "צ.ג.", "הערות", "סטטוס"])
            for r in rows:
                writer.writerow([r.get("visit_date"), r.get("cow_number"), r.get("visit_reason"), r.get("diag_name"), r.get("noa_diag_code"), r.get("treat_name"), r.get("noa_treat_code"), r.get("drug_name"), r.get("noa_drug_code"), r.get("vet_bcs"), r.get("notes"), r.get("status")])
        elif queue == "insem":
            writer.writerow(["תאריך הזרעה", "שעה", "פרה", "חברה", "קוד פר", "שם פר", "ממוינת", "מזריע", "חמ\"מ עובר", "שארות %", "סטטוס"])
            for r in rows:
                writer.writerow([r.get("work_date"), r.get("insem_time"), r.get("cow_number"), r.get("company"), r.get("bull_id"), r.get("bull_name"), "כן" if r.get("is_sexed") else "לא", r.get("inseminator_name"), r.get("embryo_ecm_bv"), r.get("inbreeding_pct"), r.get("status")])
        else:
            writer.writerow(["תאריך", "פרה", "תרופה באפליקציה", "קוד תרופה נעה", "שם תרופה נעה", "אבחנה", "קוד אבחנה", "קוד טיפול", "פועל", "מינון", "פעמים ביום", "ימים", "סטטוס", "שורה להזנה"])
            for r in rows:
                writer.writerow([r.get("treatment_date"), r.get("cow_number"), r.get("app_drug"), r.get("noa_drug_code"), r.get("noa_drug_name"), r.get("noa_diag_name"), r.get("noa_diag_code"), r.get("noa_treat_code"), r.get("verb"), r.get("dose"), r.get("times_per_day"), r.get("repeat_days"), r.get("status"), r.get("queue_line")])

        return Response(
            content=buf.getvalue().encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename=\"noa_outbox_{queue}_{farm_id}.csv\""},
        )
    finally:
        conn.close()
