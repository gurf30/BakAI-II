"""BakAI-II Farm Scheduled Reports & Proactive SQL Alerts Engine.

Provides zero-RAM-overhead scheduled execution of farm-scoped live SQL reports and
anomaly alerts (daily / weekly / monthly in Asia/Jerusalem time).
Delivers formatted reports/alerts directly to the farm's chat history (and saved
reports catalog) and optionally to connected WhatsApp farm contacts.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import threading
import time
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from psycopg2.extras import RealDictCursor

from backend.auth import get_core_conn, require_farm_access
from backend.farm_studio_api import run_farm_read_sql

logger = logging.getLogger("bakai.farm_schedules")

try:
    IL_TZ = ZoneInfo("Asia/Jerusalem")
except Exception:
    IL_TZ = dt.timezone(dt.timedelta(hours=2))

router = APIRouter(tags=["farm-schedules"])

_SCHED_SCHEMA_LOCK = threading.Lock()
_SCHED_SCHEMA_READY = False
_DAEMON_STARTED = False
_DAEMON_LOCK = threading.Lock()

# Day mapping: Israel convention 0 = Sunday (יום א') .. 6 = Saturday (שבת)
_DOW_ALIASES: dict[str, int] = {
    "0": 0, "sun": 0, "sunday": 0, "א": 0, "א'": 0, "ראשון": 0, "יום א": 0,
    "1": 1, "mon": 1, "monday": 1, "ב": 1, "ב'": 1, "שני": 1, "יום ב": 1,
    "2": 2, "tue": 2, "tuesday": 2, "ג": 2, "ג'": 2, "שלישי": 2, "יום ג": 2,
    "3": 3, "wed": 3, "wednesday": 3, "ד": 3, "ד'": 3, "רביעי": 3, "יום ד": 3,
    "4": 4, "thu": 4, "thursday": 4, "ה": 4, "ה'": 4, "חמישי": 4, "יום ה": 4,
    "5": 5, "fri": 5, "friday": 5, "ו": 5, "ו'": 5, "שישי": 5, "יום ו": 5,
    "6": 6, "sat": 6, "saturday": 6, "ש": 6, "שבת": 6,
}
_DOW_HE_NAMES = {0: "א׳", 1: "ב׳", 2: "ג׳", 3: "ד׳", 4: "ה׳", 5: "ו׳", 6: "שבת"}


def ensure_farm_schedules_schema(conn=None) -> None:
    global _SCHED_SCHEMA_READY
    if _SCHED_SCHEMA_READY:
        return
    with _SCHED_SCHEMA_LOCK:
        if _SCHED_SCHEMA_READY:
            return
        own = conn is None
        if own:
            conn = get_core_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS farm_scheduled_jobs (
                        job_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        farm_id VARCHAR(20) NOT NULL,
                        title TEXT NOT NULL,
                        job_kind VARCHAR(24) NOT NULL DEFAULT 'report',
                        schedule_type VARCHAR(24) NOT NULL DEFAULT 'daily',
                        days_of_week VARCHAR(32) NOT NULL DEFAULT '',
                        day_of_month INT NOT NULL DEFAULT 1,
                        time_il VARCHAR(8) NOT NULL DEFAULT '07:30',
                        sql_query TEXT NOT NULL,
                        alert_sql_query TEXT NOT NULL DEFAULT '',
                        alert_title TEXT NOT NULL DEFAULT '',
                        only_when_rows BOOLEAN NOT NULL DEFAULT FALSE,
                        custom_app_slug VARCHAR(64) NOT NULL DEFAULT '',
                        notify_chat BOOLEAN NOT NULL DEFAULT TRUE,
                        notify_whatsapp BOOLEAN NOT NULL DEFAULT FALSE,
                        whatsapp_phone VARCHAR(32) NOT NULL DEFAULT '',
                        target_session_id UUID,
                        enabled BOOLEAN NOT NULL DEFAULT TRUE,
                        last_run_at TIMESTAMPTZ,
                        next_run_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        last_status TEXT NOT NULL DEFAULT '',
                        run_count INT NOT NULL DEFAULT 0,
                        created_by TEXT NOT NULL DEFAULT '',
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    );
                    CREATE INDEX IF NOT EXISTS idx_farm_sched_due
                        ON farm_scheduled_jobs (enabled, next_run_at ASC);
                    CREATE INDEX IF NOT EXISTS idx_farm_sched_farm
                        ON farm_scheduled_jobs (farm_id, updated_at DESC);
                    """
                )
            conn.commit()
            _SCHED_SCHEMA_READY = True
        finally:
            if own:
                conn.close()


def _parse_time_il(raw: str | None) -> tuple[int, int, str]:
    s = str(raw or "07:30").strip()
    m = re.match(r"^(\d{1,2}):(\d{2})$", s)
    if not m:
        raise ValueError("פורמט שעה לא תקין — יש להזין HH:MM (לדוגמה '07:30' או '08:00').")
    hh, mm = int(m.group(1)), int(m.group(2))
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise ValueError("שעה מחוץ לטווח 00:00–23:59.")
    return hh, mm, f"{hh:02d}:{mm:02d}"


def _parse_days_of_week(raw: str | None) -> list[int]:
    s = str(raw or "").strip().lower()
    if not s:
        return [0]
    parts = [p.strip() for p in re.split(r"[,;/\s]+", s) if p.strip()]
    out: list[int] = []
    for p in parts:
        clean = p.replace('"', "").replace("״", "'")
        if clean in _DOW_ALIASES:
            d = _DOW_ALIASES[clean]
            if d not in out:
                out.append(d)
    return sorted(out) if out else [0]


def _py_weekday_to_il_dow(py_wd: int) -> int:
    # Python Monday=0..Sunday=6 -> Israel Sunday=0..Saturday=6
    return (py_wd + 1) % 7


def compute_next_run_at(
    schedule_type: str,
    time_il: str,
    days_of_week: str = "",
    day_of_month: int = 1,
    now_utc: dt.datetime | None = None,
) -> dt.datetime:
    hh, mm, _ = _parse_time_il(time_il)
    base_utc = now_utc or dt.datetime.now(dt.timezone.utc)
    now_il = base_utc.astimezone(IL_TZ)
    stype = (schedule_type or "daily").strip().lower()

    if stype == "daily":
        cand = now_il.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if cand <= now_il + dt.timedelta(seconds=20):
            cand += dt.timedelta(days=1)
        return cand.astimezone(dt.timezone.utc)

    if stype == "weekly":
        dows = set(_parse_days_of_week(days_of_week))
        for add_days in range(0, 8):
            d_cand = (now_il + dt.timedelta(days=add_days)).replace(hour=hh, minute=mm, second=0, microsecond=0)
            if _py_weekday_to_il_dow(d_cand.weekday()) in dows and d_cand > now_il + dt.timedelta(seconds=20):
                return d_cand.astimezone(dt.timezone.utc)
        return (now_il + dt.timedelta(days=7)).replace(hour=hh, minute=mm, second=0, microsecond=0).astimezone(dt.timezone.utc)

    if stype == "monthly":
        dom = max(1, min(int(day_of_month or 1), 28))
        cand = now_il.replace(day=dom, hour=hh, minute=mm, second=0, microsecond=0)
        if cand <= now_il + dt.timedelta(seconds=20):
            ny = cand.year + (1 if cand.month == 12 else 0)
            nm = 1 if cand.month == 12 else (cand.month + 1)
            cand = cand.replace(year=ny, month=nm, day=dom)
        return cand.astimezone(dt.timezone.utc)

    raise ValueError("סוג תזמון לא נתמך — השתמש ב-'daily', 'weekly' או 'monthly'.")


def format_schedule_hebrew(schedule_type: str, time_il: str, days_of_week: str = "", day_of_month: int = 1) -> str:
    stype = (schedule_type or "daily").strip().lower()
    if stype == "daily":
        return f"יומי בשעה {time_il}"
    if stype == "weekly":
        dows = _parse_days_of_week(days_of_week)
        names = ", ".join(_DOW_HE_NAMES.get(d, str(d)) for d in dows)
        return f"שבועי (ימים {names}) בשעה {time_il}"
    if stype == "monthly":
        dom = max(1, min(int(day_of_month or 1), 28))
        return f"חודשי ב־{dom} לכל חודש בשעה {time_il}"
    return f"{stype} בשעה {time_il}"


def _check_farm_whatsapp_status(conn, farm_id: str) -> dict[str, Any]:
    """Check whether the farm has an active WhatsApp channel and admin contacts configured."""
    try:
        from backend.whatsapp_api import _resolve_channel_token, ensure_whatsapp_schema

        ensure_whatsapp_schema(conn)
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT phone_number_id, display_phone, access_token
                FROM whatsapp_farm_channels
                WHERE farm_id IN (%s, 'SHARED') AND is_active = TRUE
                ORDER BY CASE WHEN farm_id = %s THEN 0 ELSE 1 END, updated_at DESC
                LIMIT 1
                """,
                (farm_id, farm_id),
            )
            ch = cur.fetchone()
            cur.execute(
                """
                SELECT wa_phone, contact_name, role
                FROM whatsapp_contacts
                WHERE (farm_id = %s OR active_farm_id = %s) AND is_active = TRUE
                ORDER BY CASE WHEN role IN ('farm_admin', 'super_admin') THEN 0 ELSE 1 END, updated_at DESC
                """,
                (farm_id, farm_id),
            )
            contacts = [dict(r) for r in cur.fetchall()]
        tok = _resolve_channel_token(dict(ch) if ch else None)
        connected = bool(ch and tok and contacts)
        return {
            "whatsapp_connected": connected,
            "channel_phone_id": ch["phone_number_id"] if ch else None,
            "contacts_count": len(contacts),
            "default_recipient": contacts[0]["wa_phone"] if contacts else None,
        }
    except Exception:
        return {"whatsapp_connected": False, "channel_phone_id": None, "contacts_count": 0, "default_recipient": None}


def _rows_to_markdown_table(columns: list[str], rows: list[dict[str, Any]], max_rows: int = 40) -> str:
    if not columns or not rows:
        return "_אין רשומות להצגה._"
    hdr = "| " + " | ".join(str(c) for c in columns) + " |"
    sep = "| " + " | ".join("---" for _ in columns) + " |"
    body: list[str] = []
    for r in rows[:max_rows]:
        cells = [str(r.get(c) if r.get(c) is not None else "—").replace("|", "/").replace("\n", " ") for c in columns]
        body.append("| " + " | ".join(cells) + " |")
    extra = f"\n\n_(מוצגות {max_rows} מתוך {len(rows)} שורות)_" if len(rows) > max_rows else ""
    return "\n".join([hdr, sep] + body) + extra


def execute_scheduled_job(job_id: str, manual: bool = False) -> dict[str, Any]:
    """Run a single scheduled farm report/alert deterministically and deliver output."""
    from backend.ai_agent import PUBLIC_BASE_URL, ensure_chat_schema
    from backend.reports import save_report

    conn = get_core_conn()
    try:
        ensure_farm_schedules_schema(conn)
        ensure_chat_schema(conn)
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM farm_scheduled_jobs WHERE job_id = %s::uuid", (str(job_id).strip(),))
            job = cur.fetchone()
        if not job:
            return {"ok": False, "error": "התזמון המבוקש לא נמצא."}

        farm_id = str(job["farm_id"]).strip()
        main_res = run_farm_read_sql(farm_id=farm_id, sql=str(job["sql_query"]), limit=80)
        main_rows = main_res.get("rows") or []
        main_cols = main_res.get("columns") or []

        alert_rows: list[dict[str, Any]] = []
        alert_cols: list[str] = []
        alert_sql = str(job.get("alert_sql_query") or "").strip()
        if alert_sql:
            a_res = run_farm_read_sql(farm_id=farm_id, sql=alert_sql, limit=50)
            alert_rows = a_res.get("rows") or []
            alert_cols = a_res.get("columns") or []

        total_findings = len(alert_rows) if alert_sql else len(main_rows)
        now_il_str = dt.datetime.now(IL_TZ).strftime("%d/%m/%Y %H:%M")
        skipped_quiet = bool(job.get("only_when_rows")) and not manual and total_findings == 0

        report_url = ""
        delivered_chat = False
        delivered_wa = False

        if not skipped_quiet:
            lines: list[str] = [
                f"⏰ **{job['title']}** _(הרצה {'ידנית' if manual else 'מתוזמנת'} · {now_il_str})_",
            ]
            if main_rows:
                lines.append(f"\nנמצאו **{len(main_rows)}** רשומות:")
                lines.append(_rows_to_markdown_table(main_cols, main_rows))
            else:
                lines.append("\nלא נמצאו רשומות בטבלה הראשית בטווח הנבדק.")

            if alert_sql:
                a_hdr = str(job.get("alert_title") or "התראות חריגה לבדיקה").strip()
                if alert_rows:
                    lines.append(f"\n⚠️ **{a_hdr} ({len(alert_rows)}):**")
                    lines.append(_rows_to_markdown_table(alert_cols, alert_rows))
                else:
                    lines.append(f"\n✓ **{a_hdr}:** אין חריגות פתוחות.")

            slug = str(job.get("custom_app_slug") or "").strip()
            if slug:
                lines.append(f"\n📌 [פתיחת הדוח החי הקבוע בבקאי]({PUBLIC_BASE_URL}/app/custom/{farm_id}/{slug})")

            msg_markdown = "\n".join(lines).strip()

            try:
                rep = save_report(
                    farm_id=farm_id,
                    title=f"{job['title']} ({now_il_str})",
                    summary=f"הרצה אוטומטית ({len(main_rows)} רשומות{f', {len(alert_rows)} התראות' if alert_sql else ''})",
                    sections=[{"heading": job["title"], "text": msg_markdown}],
                    report_kind="scheduled_report",
                )
                if rep and rep.get("report_id"):
                    tok = rep.get("share_token") or ""
                    q_tok = f"?t={tok}" if tok else ""
                    report_url = f"{PUBLIC_BASE_URL}/api/farms/{farm_id}/reports/{rep['report_id']}/view{q_tok}"
            except Exception as exc:
                logger.warning("Failed saving generated_report for schedule %s: %s", job_id, exc)

            if job.get("notify_chat", True):
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    sid = job.get("target_session_id")
                    if sid:
                        cur.execute("SELECT session_id FROM chat_sessions WHERE session_id = %s::uuid AND farm_id = %s", (str(sid), farm_id))
                        if not cur.fetchone():
                            sid = None
                    if not sid:
                        cur.execute(
                            "SELECT session_id FROM chat_sessions WHERE farm_id = %s ORDER BY updated_at DESC LIMIT 1",
                            (farm_id,),
                        )
                        srow = cur.fetchone()
                        sid = srow["session_id"] if srow else None
                    if not sid:
                        cur.execute(
                            "INSERT INTO chat_sessions (farm_id, title) VALUES (%s, %s) RETURNING session_id",
                            (farm_id, f"עדכונים מתוזמנים — {job['title'][:40]}"),
                        )
                        sid = cur.fetchone()["session_id"]
                    cur.execute(
                        "INSERT INTO chat_messages (session_id, role, content) VALUES (%s::uuid, 'assistant', %s)",
                        (str(sid), msg_markdown),
                    )
                    cur.execute("UPDATE chat_sessions SET updated_at = NOW() WHERE session_id = %s::uuid", (str(sid),))
                conn.commit()
                delivered_chat = True

            if job.get("notify_whatsapp"):
                wa_st = _check_farm_whatsapp_status(conn, farm_id)
                to_phone = str(job.get("whatsapp_phone") or wa_st.get("default_recipient") or "").strip()
                if wa_st.get("whatsapp_connected") and wa_st.get("channel_phone_id") and to_phone:
                    try:
                        from backend.whatsapp_api import _resolve_channel_token, send_whatsapp_text

                        with conn.cursor(cursor_factory=RealDictCursor) as cur:
                            cur.execute(
                                "SELECT * FROM whatsapp_farm_channels WHERE phone_number_id = %s",
                                (wa_st["channel_phone_id"],),
                            )
                            ch_row = cur.fetchone()
                        tok = _resolve_channel_token(dict(ch_row) if ch_row else None)
                        wa_res = send_whatsapp_text(wa_st["channel_phone_id"], tok, to_phone, msg_markdown)
                        delivered_wa = bool(wa_res.get("ok"))
                    except Exception as exc:
                        logger.warning("Scheduled WhatsApp delivery failed for %s: %s", job_id, exc)

        next_dt = compute_next_run_at(
            schedule_type=job["schedule_type"],
            time_il=job["time_il"],
            days_of_week=job["days_of_week"],
            day_of_month=job["day_of_month"],
        )
        status_note = (
            f"quiet_no_findings ({now_il_str})"
            if skipped_quiet
            else f"ok:{len(main_rows)}_rows{f',{len(alert_rows)}_alerts' if alert_sql else ''} ({now_il_str})"
        )
        with conn.cursor() as cur:
            if manual:
                cur.execute(
                    """
                    UPDATE farm_scheduled_jobs
                    SET last_run_at = NOW(), last_status = %s, run_count = run_count + 1, updated_at = NOW()
                    WHERE job_id = %s::uuid
                    """,
                    (status_note, str(job_id)),
                )
            else:
                cur.execute(
                    """
                    UPDATE farm_scheduled_jobs
                    SET last_run_at = NOW(), next_run_at = %s, last_status = %s, run_count = run_count + 1, updated_at = NOW()
                    WHERE job_id = %s::uuid
                    """,
                    (next_dt, status_note, str(job_id)),
                )
        conn.commit()
        return {
            "ok": True,
            "job_id": str(job["job_id"]),
            "title": job["title"],
            "rows_count": len(main_rows),
            "alert_rows_count": len(alert_rows),
            "skipped_quiet": skipped_quiet,
            "delivered_chat": delivered_chat,
            "delivered_whatsapp": delivered_wa,
            "report_url": report_url or None,
            "next_run_il": next_dt.astimezone(IL_TZ).strftime("%d/%m/%Y %H:%M"),
        }
    except Exception as exc:
        logger.warning("execute_scheduled_job(%s) error: %s", job_id, exc)
        try:
            next_fallback = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE farm_scheduled_jobs SET last_status = %s, next_run_at = GREATEST(next_run_at, %s) WHERE job_id = %s::uuid",
                    (f"error:{str(exc)[:160]}", next_fallback, str(job_id)),
                )
            conn.commit()
        except Exception:
            pass
        return {"ok": False, "error": str(exc)}
    finally:
        conn.close()


def list_farm_schedules_core(farm_id: str = "0320013") -> dict[str, Any]:
    fid = str(farm_id or "0320013").strip()
    conn = get_core_conn()
    try:
        ensure_farm_schedules_schema(conn)
        wa_st = _check_farm_whatsapp_status(conn, fid)
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT job_id::text, farm_id, title, job_kind, schedule_type, days_of_week, day_of_month,
                       time_il, only_when_rows, custom_app_slug, notify_chat, notify_whatsapp, enabled,
                       last_run_at, next_run_at, last_status, run_count
                FROM farm_scheduled_jobs
                WHERE farm_id = %s
                ORDER BY enabled DESC, updated_at DESC
                """,
                (fid,),
            )
            rows = [dict(r) for r in cur.fetchall()]
        for r in rows:
            r["schedule_hebrew"] = format_schedule_hebrew(
                r["schedule_type"], r["time_il"], r["days_of_week"], r["day_of_month"]
            )
            if isinstance(r.get("next_run_at"), dt.datetime):
                r["next_run_il"] = r["next_run_at"].astimezone(IL_TZ).strftime("%d/%m/%Y %H:%M")
            if isinstance(r.get("last_run_at"), dt.datetime):
                r["last_run_il"] = r["last_run_at"].astimezone(IL_TZ).strftime("%d/%m/%Y %H:%M")
        return {
            "ok": True,
            "farm_id": fid,
            "schedules": json.loads(json.dumps(rows, ensure_ascii=False, default=str)),
            "whatsapp_status": wa_st,
        }
    finally:
        conn.close()


def save_farm_schedule_core(
    title: str,
    sql_query: str,
    schedule_type: str = "weekly",
    time_il: str = "07:30",
    days_of_week: str = "0",
    day_of_month: int = 1,
    job_kind: str = "report",
    alert_sql_query: str = "",
    alert_title: str = "",
    only_when_rows: bool = False,
    custom_app_slug: str = "",
    notify_chat: bool = True,
    notify_whatsapp: bool = False,
    job_id: str = "",
    target_session_id: str = "",
    enabled: bool = True,
    farm_id: str = "0320013",
    _actor_label: str = "סוכן הרפת",
) -> dict[str, Any]:
    fid = str(farm_id or "0320013").strip()
    clean_title = str(title or "").strip()
    if not clean_title:
        return {"ok": False, "error": "חובה לציין כותרת לתזמון הדוח/ההתראה."}
    clean_sql = str(sql_query or "").strip()
    if not clean_sql:
        return {"ok": False, "error": "חובה לספק שאילתת SQL לקריאה (sql_query) עבור הדוח או ההתראה."}

    _, _, norm_time = _parse_time_il(time_il)
    stype = str(schedule_type or "weekly").strip().lower()
    if stype not in ("daily", "weekly", "monthly"):
        return {"ok": False, "error": "schedule_type חייב להיות 'daily', 'weekly' או 'monthly'."}
    norm_dows = ",".join(str(d) for d in _parse_days_of_week(days_of_week)) if stype == "weekly" else ""
    dom = max(1, min(int(day_of_month or 1), 28))

    # Live validation of SQL against farm DB before saving so broken schedules can never be stored
    preview_main = run_farm_read_sql(farm_id=fid, sql=clean_sql, limit=25)
    clean_alert_sql = str(alert_sql_query or "").strip()
    preview_alert_cnt = 0
    if clean_alert_sql:
        preview_alert = run_farm_read_sql(farm_id=fid, sql=clean_alert_sql, limit=25)
        preview_alert_cnt = len(preview_alert.get("rows") or [])

    next_dt = compute_next_run_at(stype, norm_time, norm_dows, dom)
    sched_he = format_schedule_hebrew(stype, norm_time, norm_dows, dom)

    conn = get_core_conn()
    try:
        ensure_farm_schedules_schema(conn)
        wa_st = _check_farm_whatsapp_status(conn, fid)
        eff_wa = bool(notify_whatsapp and wa_st.get("whatsapp_connected"))
        sid_val = str(target_session_id or "").strip() or None
        if sid_val and not re.match(r"^[0-9a-fA-F-]{36}$", sid_val):
            sid_val = None

        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            if job_id and re.match(r"^[0-9a-fA-F-]{36}$", str(job_id).strip()):
                cur.execute(
                    """
                    UPDATE farm_scheduled_jobs
                    SET title = %s, job_kind = %s, schedule_type = %s, days_of_week = %s, day_of_month = %s,
                        time_il = %s, sql_query = %s, alert_sql_query = %s, alert_title = %s,
                        only_when_rows = %s, custom_app_slug = %s, notify_chat = %s, notify_whatsapp = %s,
                        target_session_id = COALESCE(%s::uuid, target_session_id), enabled = %s,
                        next_run_at = %s, updated_at = NOW()
                    WHERE job_id = %s::uuid AND farm_id = %s
                    RETURNING job_id::text
                    """,
                    (
                        clean_title, job_kind, stype, norm_dows, dom, norm_time, clean_sql,
                        clean_alert_sql, str(alert_title or "").strip(), bool(only_when_rows),
                        str(custom_app_slug or "").strip(), bool(notify_chat), eff_wa,
                        sid_val, bool(enabled), next_dt, str(job_id).strip(), fid,
                    ),
                )
                row = cur.fetchone()
                if not row:
                    return {"ok": False, "error": "מזהה התזמון לא נמצא ברפת זו."}
                out_id = row["job_id"]
            else:
                cur.execute(
                    """
                    INSERT INTO farm_scheduled_jobs (
                        farm_id, title, job_kind, schedule_type, days_of_week, day_of_month, time_il,
                        sql_query, alert_sql_query, alert_title, only_when_rows, custom_app_slug,
                        notify_chat, notify_whatsapp, target_session_id, enabled, next_run_at, created_by
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::uuid, %s, %s, %s)
                    RETURNING job_id::text
                    """,
                    (
                        fid, clean_title, job_kind, stype, norm_dows, dom, norm_time,
                        clean_sql, clean_alert_sql, str(alert_title or "").strip(), bool(only_when_rows),
                        str(custom_app_slug or "").strip(), bool(notify_chat), eff_wa,
                        sid_val, bool(enabled), next_dt, _actor_label,
                    ),
                )
                out_id = cur.fetchone()["job_id"]
        conn.commit()
        return {
            "ok": True,
            "job_id": out_id,
            "farm_id": fid,
            "title": clean_title,
            "schedule_hebrew": sched_he,
            "next_run_il": next_dt.astimezone(IL_TZ).strftime("%d/%m/%Y %H:%M"),
            "only_when_rows": bool(only_when_rows),
            "notify_chat": bool(notify_chat),
            "notify_whatsapp": eff_wa,
            "whatsapp_connected_for_farm": bool(wa_st.get("whatsapp_connected")),
            "preview_rows_now": len(preview_main.get("rows") or []),
            "preview_alerts_now": preview_alert_cnt,
        }
    finally:
        conn.close()


def delete_farm_schedule_core(job_id: str, farm_id: str = "0320013") -> dict[str, Any]:
    fid = str(farm_id or "0320013").strip()
    jid = str(job_id or "").strip()
    if not re.match(r"^[0-9a-fA-F-]{36}$", jid):
        return {"ok": False, "error": "מזהה תזמון (job_id) לא תקין."}
    conn = get_core_conn()
    try:
        ensure_farm_schedules_schema(conn)
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "DELETE FROM farm_scheduled_jobs WHERE job_id = %s::uuid AND farm_id = %s RETURNING title",
                (jid, fid),
            )
            row = cur.fetchone()
        conn.commit()
        if not row:
            return {"ok": False, "error": "התזמון לא נמצא ברפת זו."}
        return {"ok": True, "deleted_job_id": jid, "title": row["title"]}
    finally:
        conn.close()


def _poll_due_schedules_once() -> int:
    conn = get_core_conn()
    due_ids: list[str] = []
    try:
        ensure_farm_schedules_schema(conn)
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT job_id::text
                FROM farm_scheduled_jobs
                WHERE enabled = TRUE AND next_run_at <= NOW()
                ORDER BY next_run_at ASC
                LIMIT 5
                """
            )
            due_ids = [r["job_id"] for r in cur.fetchall()]
    finally:
        conn.close()

    for jid in due_ids:
        execute_scheduled_job(jid, manual=False)
    return len(due_ids)


def start_farm_scheduler_daemon() -> None:
    """Start lightweight background thread polling due farm schedules once per 60 seconds."""
    global _DAEMON_STARTED
    if os.getenv("BAKAI_DISABLE_SCHEDULER") == "1":
        return
    with _DAEMON_LOCK:
        if _DAEMON_STARTED:
            return
        _DAEMON_STARTED = True

    def _loop() -> None:
        time.sleep(8.0)
        while True:
            try:
                _poll_due_schedules_once()
            except Exception as exc:
                logger.debug("Scheduler poll tick skipped: %s", exc)
            time.sleep(60.0)

    threading.Thread(target=_loop, name="bakai-farm-scheduler", daemon=True).start()


@router.get("/api/farms/{farm_id}/schedules")
def api_list_farm_schedules(farm_id: str, request: Request):
    require_farm_access(request, farm_id)
    return list_farm_schedules_core(farm_id)


@router.post("/api/farms/{farm_id}/schedules/{job_id}/run")
def api_run_farm_schedule_now(farm_id: str, job_id: str, request: Request):
    user = require_farm_access(request, farm_id)
    if user.get("role") not in ("farm_admin", "super_admin"):
        raise HTTPException(status_code=403, detail="הרצת תזמון מותרת למנהל הרפת בלבד")
    res = list_farm_schedules_core(farm_id)
    if not any(s.get("job_id") == job_id for s in res.get("schedules", [])):
        raise HTTPException(status_code=404, detail="התזמון לא נמצא ברפת זו")
    return execute_scheduled_job(job_id, manual=True)


@router.delete("/api/farms/{farm_id}/schedules/{job_id}")
def api_delete_farm_schedule(farm_id: str, job_id: str, request: Request):
    user = require_farm_access(request, farm_id)
    if user.get("role") not in ("farm_admin", "super_admin"):
        raise HTTPException(status_code=403, detail="מחיקת תזמון מותרת למנהל הרפת בלבד")
    out = delete_farm_schedule_core(job_id, farm_id=farm_id)
    if not out.get("ok"):
        raise HTTPException(status_code=404, detail=out.get("error") or "התזמון לא נמצא")
    return out
