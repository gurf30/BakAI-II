"""BakAI-II Farm Studio & Custom Dashboards/Forms/Reports API.

Allows each farm's admin and Farm AI Agent to create, update, version,
preview, and publish farm-scoped dashboards, unified multi-report pages,
live data tables, KPI cards, and custom worker entry forms without modifying
server code or affecting other farms.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from backend.auth import require_farm_access, resolve_farm_db_conn

try:
    IL_TZ = ZoneInfo("Asia/Jerusalem")
except Exception:
    IL_TZ = dt.timezone(dt.timedelta(hours=2))

router = APIRouter(tags=["farm-studio"])

_STUDIO_SCHEMA_READY: set[str] = set()
_STUDIO_LOCK = threading.Lock()

_NO_STORE_HDR = {"Cache-Control": "no-cache, no-store, must-revalidate"}
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,58}$")

_FORBIDDEN_SQL_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|GRANT|REVOKE|COPY|EXECUTE|CALL|VACUUM|COMMENT|SECURITY|MERGE|REPLACE|DO|SET\s+ROLE|RESET\s+ROLE|LISTEN|NOTIFY|PREPARE|DEALLOCATE|PG_SLEEP|DBLINK)\b",
    re.IGNORECASE,
)


def _slugify(raw: str, fallback: str = "custom-app") -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(raw or "").strip().lower()).strip("-_")
    if len(s) < 2 or not re.match(r"^[a-z0-9]", s):
        s = fallback
    return s[:58]


_VALID_AVIDAN_PATHS = {
    "/app/avidan",
    "/app/avidan/",
    "/app/avidan/calf-form",
    "/app/avidan/calf-view",
    "/app/avidan/calf-edit",
    "/app/avidan/calf-edit-form",
    "/app/avidan/calf-adg",
    "/app/avidan/colostrum-form",
    "/app/avidan/colostrum-report",
    "/app/avidan/move-forms",
    "/app/avidan/dry-move-form",
    "/app/avidan/admin",
    "/app/avidan/studio",
    "/app/avidan/studio/",
}
_VALID_APP_PREFIXES = (
    "/app/treatments",
    "/app/vet",
    "/app/insem",
    "/app/mating",
    "/app/hoof",
    "/app/cowcard",
    "/app/milk-tests",
    "/app/noa-outbox",
    "/app/worker",
    "/app/studio",
    "/app/custom",
    "/app/security",
)
_VALID_REPORT_PATH_RE = re.compile(
    r"^/api/farms/[^/]+/reports/(?:drilldown$|[0-9a-fA-F-]{36}/(?:view|download)$)"
)


def _safe_url(raw: str | None) -> str:
    u = str(raw or "").strip()
    if not u:
        return ""
    if u.startswith("/") and not u.startswith("//"):
        return u
    if u.startswith("https://bakai-ii-cloud.onrender.com/"):
        return u[len("https://bakai-ii-cloud.onrender.com"):] or "/"
    return ""


def _is_valid_bakai_route(raw_url: str | None) -> bool:
    u = _safe_url(raw_url)
    if not u:
        return False
    sp = urlsplit(u)
    path = sp.path or "/"
    if path == "/":
        return True
    if path.startswith("/app/avidan"):
        return path in _VALID_AVIDAN_PATHS
    if any(path == p or path == p + "/" or path.startswith(p + "/") or path.startswith(p + "?") for p in _VALID_APP_PREFIXES):
        return True
    if _VALID_REPORT_PATH_RE.match(path):
        return True
    return False


def _clean_studio_url(raw_url: str | None) -> str:
    u = _safe_url(raw_url)
    if not u:
        return ""
    sp = urlsplit(u)
    if sp.query:
        q = parse_qs(sp.query, keep_blank_values=False)
        q.pop("minimal", None)
        new_q = urlencode([(k, v) for k, vals in q.items() for v in vals])
        return urlunsplit(("", "", sp.path, new_q, sp.fragment))
    return urlunsplit(("", "", sp.path, "", sp.fragment))


def _infer_avidan_url_from_label(label: str, desc: str = "") -> str | None:
    txt = f"{label or ''} {desc or ''}".lower()
    if "תמ\"י" in txt or "תמ״י" in txt or "adg" in txt or "תוספת משקל" in txt or "การเพิ่มน้ำหนัก" in txt:
        return "/app/avidan/calf-adg"
    if "קולוסטרום" in txt or "בריקס" in txt or "คอลอสตรัม" in txt:
        if any(k in txt for k in ("טופס", "הזנ", "מילוי", "form", "แบบฟอร์ม")):
            return "/app/avidan/colostrum-form"
        if any(k in txt for k in ("דוח", "גרפ", "report", "รายงาน")):
            return "/app/avidan/colostrum-report"
        return "/app/avidan/colostrum-report"
    if "יבש" in txt and ("העבר" in txt or "move" in txt):
        return "/app/avidan/dry-move-form"
    if "העבר" in txt or "צ׳ק-ליסט" in txt or "move" in txt or "ย้าย" in txt:
        return "/app/avidan/move-forms?kind=calf"
    if any(k in txt for k in ("שקיל", "עגל", "צמיחה", "น้ำหนัก", "ลูกวัว")):
        if any(k in txt for k in ("טופס", "הזנ", "שטח", "form", "แบบฟอร์ม")):
            return "/app/avidan/calf-form"
        return "/app/avidan/calf-view"
    return None


def _sanitize_thai_garble(text: str) -> str:
    s = str(text or "")
    s = s.replace("วิเศษณ์งานลูกวัว", "ศูนย์งานลูกวัว")
    s = s.replace("ศูนย์งานลูกוัว", "ศูนย์งานลูกวัว")
    s = s.replace("ศูนย์งานลูกوัว", "ศูนย์งานลูกวัว")
    return s


def _ensure_studio_schema(conn, farm_id: str) -> None:
    fid = str(farm_id).strip()
    with _STUDIO_LOCK:
        if fid in _STUDIO_SCHEMA_READY:
            return
    with conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS farm_custom_apps (
                app_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                farm_id VARCHAR(20) NOT NULL,
                slug VARCHAR(64) NOT NULL,
                title TEXT NOT NULL,
                subtitle TEXT DEFAULT '',
                app_kind VARCHAR(24) NOT NULL DEFAULT 'dashboard',
                audience VARCHAR(24) NOT NULL DEFAULT 'all',
                icon_emoji TEXT DEFAULT '📊',
                spec_json JSONB NOT NULL DEFAULT '{}'::jsonb,
                version INT NOT NULL DEFAULT 1,
                published BOOLEAN NOT NULL DEFAULT TRUE,
                created_by TEXT DEFAULT '',
                updated_by TEXT DEFAULT '',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (farm_id, slug)
            );
            CREATE INDEX IF NOT EXISTS idx_fca_farm_pub ON farm_custom_apps (farm_id, published, updated_at DESC);

            CREATE TABLE IF NOT EXISTS farm_custom_app_revisions (
                rev_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                app_id UUID NOT NULL REFERENCES farm_custom_apps(app_id) ON DELETE CASCADE,
                farm_id VARCHAR(20) NOT NULL,
                version INT NOT NULL,
                spec_json JSONB NOT NULL DEFAULT '{}'::jsonb,
                change_note TEXT DEFAULT '',
                created_by TEXT DEFAULT '',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
            CREATE INDEX IF NOT EXISTS idx_fcar_app_ver ON farm_custom_app_revisions (app_id, version DESC);

            CREATE TABLE IF NOT EXISTS farm_custom_submissions (
                sub_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                farm_id VARCHAR(20) NOT NULL,
                app_slug VARCHAR(64) NOT NULL,
                cow_number VARCHAR(32) DEFAULT '',
                data_json JSONB NOT NULL DEFAULT '{}'::jsonb,
                submitted_by TEXT DEFAULT '',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
            CREATE INDEX IF NOT EXISTS idx_fcs_farm_slug ON farm_custom_submissions (farm_id, app_slug, created_at DESC);

            CREATE TABLE IF NOT EXISTS farm_app_settings (
                setting_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                farm_id VARCHAR(20) NOT NULL,
                app_key VARCHAR(64) NOT NULL,
                settings_json JSONB NOT NULL DEFAULT '{}'::jsonb,
                version INT NOT NULL DEFAULT 1,
                updated_by TEXT DEFAULT '',
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (farm_id, app_key)
            );
            CREATE INDEX IF NOT EXISTS idx_fas_farm_key ON farm_app_settings (farm_id, app_key);

            CREATE TABLE IF NOT EXISTS farm_app_settings_revisions (
                rev_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                setting_id UUID NOT NULL REFERENCES farm_app_settings(setting_id) ON DELETE CASCADE,
                farm_id VARCHAR(20) NOT NULL,
                app_key VARCHAR(64) NOT NULL,
                version INT NOT NULL,
                settings_json JSONB NOT NULL DEFAULT '{}'::jsonb,
                change_note TEXT DEFAULT '',
                created_by TEXT DEFAULT '',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
            CREATE INDEX IF NOT EXISTS idx_fasr_app_ver ON farm_app_settings_revisions (farm_id, app_key, version DESC);
        """)
    conn.commit()
    with _STUDIO_LOCK:
        _STUDIO_SCHEMA_READY.add(fid)


def _validate_read_sql(sql: str) -> str:
    s = str(sql or "").strip()
    if not s:
        raise ValueError("שאילתת SQL ריקה")
    cleaned = re.sub(r"--[^\n]*", " ", s)
    cleaned = re.sub(r"/\*[\s\S]*?\*/", " ", cleaned).strip().rstrip(";").strip()
    if ";" in cleaned:
        raise ValueError("מותר להריץ שאילתת קריאה אחת בלבד (ללא ';')")
    if not re.match(r"^(SELECT|WITH)\b", cleaned, re.IGNORECASE):
        raise ValueError("מותרות רק שאילתות קריאה מסוג SELECT / WITH")
    if _FORBIDDEN_SQL_RE.search(cleaned):
        raise ValueError("השאילתה מכילה פקודה אסורה (קריאה בלבד)")
    return cleaned


def run_farm_read_sql(farm_id: str, sql: str, limit: int = 80) -> dict[str, Any]:
    """Run a strict read-only SQL query strictly inside farm_id's database."""
    cleaned = _validate_read_sql(sql)
    lim = max(1, min(int(limit or 80), 250))
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout = '8000'")
            cur.execute(f"SELECT * FROM ({cleaned}) _q LIMIT {int(lim)}")
            rows = [dict(r) for r in cur.fetchall()]
        cols = list(rows[0].keys()) if rows else []
        return json.loads(json.dumps({
            "farm_id": farm_id,
            "columns": cols,
            "row_count": len(rows),
            "rows": rows,
        }, ensure_ascii=False, default=str))
    finally:
        conn.close()


def _sanitize_spec(spec: dict[str, Any] | None, farm_id: str) -> dict[str, Any]:
    raw = spec if isinstance(spec, dict) else {}
    blocks_in = raw.get("blocks") if isinstance(raw.get("blocks"), list) else []
    blocks_out: list[dict[str, Any]] = []
    for idx, b in enumerate(blocks_in[:24]):
        if not isinstance(b, dict):
            continue
        btype = str(b.get("type") or "").strip().lower()
        title = str(b.get("title") or "").strip()[:120]
        if btype in ("embed_tabs", "embed_panels"):
            items_out = []
            for it in (b.get("items") or [])[:12]:
                if not isinstance(it, dict):
                    continue
                u = _clean_studio_url(it.get("url"))
                lbl = _sanitize_thai_garble(str(it.get("label") or it.get("title") or "לשונית").strip()[:60])
                desc = str(it.get("desc") or "").strip()[:160]
                if not _is_valid_bakai_route(u):
                    raise ValueError(
                        f"קישור לא תקין בלשונית '{lbl}': '{it.get('url')}'. "
                        "חובה להשתמש אך ורק בכתובת מערכת אמיתית וקיימת "
                        "(באבידן למשל: /app/avidan/calf-form, /app/avidan/calf-view, /app/avidan/calf-adg, "
                        "/app/avidan/colostrum-form, /app/avidan/colostrum-report, /app/avidan/move-forms, /app/avidan/dry-move-form)."
                    )
                items_out.append({
                    "label": lbl,
                    "url": u,
                    "height": max(320, min(int(it.get("height") or 640), 1400)),
                    "desc": desc,
                })
            if items_out:
                blocks_out.append({"id": str(b.get("id") or f"b{idx}"), "type": btype, "title": title, "items": items_out})
        elif btype == "app_grid":
            tiles = []
            for it in (b.get("items") or [])[:20]:
                if not isinstance(it, dict):
                    continue
                u = _clean_studio_url(it.get("url"))
                ttl = _sanitize_thai_garble(str(it.get("title") or it.get("label") or "אפליקציה").strip()[:60])
                if not _is_valid_bakai_route(u):
                    raise ValueError(
                        f"קישור לא תקין באריח '{ttl}': '{it.get('url')}'. "
                        "חובה להשתמש רק בכתובת אמיתית וקיימת במערכת."
                    )
                tiles.append({
                    "title": ttl,
                    "desc": str(it.get("desc") or "").strip()[:120],
                    "emoji": str(it.get("emoji") or "📱")[:8],
                    "url": u,
                    "color": str(it.get("color") or "#1B365D")[:24],
                })
            if tiles:
                blocks_out.append({"id": str(b.get("id") or f"b{idx}"), "type": "app_grid", "title": title, "items": tiles})
        elif btype in ("kpi_row", "data_table"):
            dataset = str(b.get("dataset") or "").strip()[:64]
            sql = str(b.get("sql") or "").strip()
            if sql:
                sql = _validate_read_sql(sql)
            blocks_out.append({
                "id": str(b.get("id") or f"b{idx}"),
                "type": btype,
                "title": title,
                "dataset": dataset,
                "sql": sql,
                "limit": max(1, min(int(b.get("limit") or 60), 200)),
                "days": max(1, min(int(b.get("days") or 30), 365)),
                "highlight": b.get("highlight") if isinstance(b.get("highlight"), dict) else {},
            })
        elif btype == "custom_form":
            fields_out = []
            for fld in (b.get("fields") or [])[:25]:
                if not isinstance(fld, dict):
                    continue
                fn = re.sub(r"[^a-zA-Z0-9_]", "_", str(fld.get("name") or "").strip())[:40]
                if not fn:
                    continue
                ftype = str(fld.get("type") or "text").strip().lower()
                if ftype not in ("text", "number", "date", "cow", "select", "textarea", "checkbox"):
                    ftype = "text"
                opts = [str(o).strip()[:60] for o in (fld.get("options") or [])[:30] if str(o).strip()]
                fields_out.append({
                    "name": fn,
                    "label": str(fld.get("label") or fn).strip()[:80],
                    "type": ftype,
                    "required": bool(fld.get("required", False)),
                    "placeholder": str(fld.get("placeholder") or "").strip()[:80],
                    "default": fld.get("default") if fld.get("default") is not None else "",
                    "options": opts,
                })
            if fields_out:
                blocks_out.append({
                    "id": str(b.get("id") or f"b{idx}"),
                    "type": "custom_form",
                    "title": title,
                    "submit_label": str(b.get("submit_label") or "שמור רשומה").strip()[:40],
                    "show_submissions": bool(b.get("show_submissions", True)),
                    "fields": fields_out,
                })
        elif btype == "markdown_note":
            txt = str(b.get("text") or b.get("content") or "").strip()[:4000]
            tone = str(b.get("tone") or "info").strip().lower()
            if tone not in ("info", "warn", "ok"):
                tone = "info"
            if txt:
                blocks_out.append({"id": str(b.get("id") or f"b{idx}"), "type": "markdown_note", "title": title, "text": txt, "tone": tone})

    hide_portal = bool(raw.get("hide_portal") or raw.get("standalone"))
    return {
        "layout": str(raw.get("layout") or "stack"),
        "farm_id": farm_id,
        "hide_portal": hide_portal,
        "standalone": hide_portal,
        "blocks": blocks_out,
    }


def _d10(v: Any) -> str:
    return str(v or "")[:10]


def get_avidan_reports_summary(stage: str | None = None, days: int = 90) -> dict[str, Any]:
    """Read live calf weighings, ADG pairs, colostrum Brix KPIs, and group moves from Avidan DB (155100)."""
    conn = resolve_farm_db_conn("155100")
    _ensure_studio_schema(conn, "155100")
    try:
        from backend.avidan_apps_api import _ensure_avidan_schema
        _ensure_avidan_schema(conn)
    except Exception:
        pass
    try:
        out: dict[str, Any] = {"farm_id": "155100"}
        with conn.cursor() as cur:
            # 1. Calf weighings summary + recent rows
            cur.execute("""
                SELECT
                    COUNT(*) AS total_rows,
                    COUNT(*) FILTER (WHERE stage = 'birth') AS birth_rows,
                    COUNT(*) FILTER (WHERE stage = 'pen_move') AS pen_move_rows,
                    COUNT(*) FILTER (WHERE stage = 'weaning') AS weaning_rows,
                    MAX(weigh_date) AS latest_weigh_date,
                    ROUND(AVG(weight_kg) FILTER (WHERE stage = 'birth')::numeric, 1) AS avg_birth_kg,
                    ROUND(AVG(weight_kg) FILTER (WHERE stage = 'weaning')::numeric, 1) AS avg_weaning_kg,
                    ROUND(AVG(serum_brix) FILTER (WHERE serum_brix IS NOT NULL)::numeric, 1) AS avg_serum_brix
                FROM avidan_calf_weighings
                WHERE farm_id = '155100'
            """)
            cw_stats = dict(cur.fetchone() or {})

            stage_f = (stage or "").strip().lower()
            w_params: list[Any] = [int(max(1, min(days, 730)))]
            stage_sql = ""
            if stage_f in ("birth", "pen_move", "weaning"):
                stage_sql = " AND stage = %s"
                w_params.append(stage_f)

            cur.execute(f"""
                SELECT id::text, stage, weigh_date, weight_kg, calf_number, dam_number, sex, breed,
                       colostrum_liters, colostrum_brix, colostrum_quality, serum_brix, worker, note
                FROM avidan_calf_weighings
                WHERE farm_id = '155100'
                  AND weigh_date >= TO_CHAR(CURRENT_DATE - (%s || ' days')::interval, 'YYYY-MM-DD')
                  {stage_sql}
                ORDER BY weigh_date DESC, created_at DESC
                LIMIT 60
            """, tuple(w_params))
            recent_weighings = [dict(r) for r in cur.fetchall()]

            # 2. ADG calculation against earliest birth/reference weighing per calf
            cur.execute("""
                SELECT calf_number, stage, weigh_date, weight_kg, sex, dam_number
                FROM avidan_calf_weighings
                WHERE farm_id = '155100' AND COALESCE(calf_number, '') <> ''
                ORDER BY calf_number, weigh_date ASC
            """)
            by_calf: dict[str, list[dict[str, Any]]] = {}
            for r in cur.fetchall():
                by_calf.setdefault(str(r["calf_number"]).strip(), []).append(dict(r))

            adg_rows = []
            low_adg_rows = []
            for cnum, entries in by_calf.items():
                births = [e for e in entries if e["stage"] == "birth"]
                later = [e for e in entries if e["stage"] in ("pen_move", "weaning")]
                if not births or not later:
                    continue
                b0 = births[0]
                for w in later:
                    try:
                        d_days = (dt.date.fromisoformat(_d10(w["weigh_date"])) - dt.date.fromisoformat(_d10(b0["weigh_date"]))).days
                    except Exception:
                        d_days = 0
                    if d_days <= 0:
                        continue
                    gain_kg = float(w["weight_kg"]) - float(b0["weight_kg"])
                    adg_g = round((gain_kg * 1000.0) / d_days)
                    item = {
                        "calf_number": cnum,
                        "stage": w["stage"],
                        "birth_date": b0["weigh_date"],
                        "birth_kg": round(float(b0["weight_kg"]), 1),
                        "weigh_date": w["weigh_date"],
                        "weight_kg": round(float(w["weight_kg"]), 1),
                        "days": d_days,
                        "adg_g_day": adg_g,
                        "below_target_750": adg_g < 750,
                    }
                    adg_rows.append(item)
                    if adg_g < 750:
                        low_adg_rows.append(item)

            adg_rows.sort(key=lambda x: x["weigh_date"], reverse=True)
            avg_adg = round(sum(x["adg_g_day"] for x in adg_rows) / len(adg_rows)) if adg_rows else None

            # 3. Colostrum summary
            cur.execute("""
                SELECT
                    COUNT(*) AS total_logs,
                    MAX(log_date) AS latest_log_date,
                    ROUND(COALESCE(SUM(quantity_liters), 0)::numeric, 1) AS total_liters,
                    ROUND(AVG(quality_brix) FILTER (WHERE quality_brix IS NOT NULL)::numeric, 1) AS avg_brix,
                    COUNT(*) FILTER (WHERE quality_brix >= 23) AS good_brix_count,
                    COUNT(*) FILTER (WHERE quality_brix IS NOT NULL) AS brix_measured_count
                FROM avidan_colostrum_log
                WHERE farm_id = '155100'
            """)
            col_stats = dict(cur.fetchone() or {})
            b_meas = int(col_stats.get("brix_measured_count") or 0)
            b_good = int(col_stats.get("good_brix_count") or 0)
            col_stats["pct_good_brix"] = round((b_good * 100.0) / b_meas, 1) if b_meas else None

            cur.execute("""
                SELECT log_date, milking_session, cow_count, cow_number, quantity_liters, quality_brix, worker, notes
                FROM avidan_colostrum_log
                WHERE farm_id = '155100'
                ORDER BY log_date DESC, created_at DESC
                LIMIT 40
            """)
            recent_colostrum = [dict(r) for r in cur.fetchall()]

            # 4. Reference & Move tasks counts
            cur.execute("SELECT COUNT(*) AS cnt FROM avidan_calf_ref WHERE farm_id = '155100'")
            ref_cnt = int((cur.fetchone() or {}).get("cnt") or 0)
            cur.execute("SELECT COUNT(*) AS cnt FROM avidan_calf_dam_link WHERE farm_id = '155100'")
            link_cnt = int((cur.fetchone() or {}).get("cnt") or 0)
            cur.execute("SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE NOT done) AS pending FROM avidan_group_move_tasks WHERE farm_id = '155100'")
            gm = dict(cur.fetchone() or {})
            cur.execute("SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE NOT done) AS pending FROM avidan_dry_move_tasks WHERE farm_id = '155100'")
            dm = dict(cur.fetchone() or {})

        out.update({
            "calf_weighing_stats": cw_stats,
            "recent_weighings": recent_weighings[:30],
            "adg_stats": {
                "paired_count": len(adg_rows),
                "avg_adg_g_day": avg_adg,
                "below_750_count": len(low_adg_rows),
                "target_range_g_day": "750-1000",
            },
            "recent_adg_rows": adg_rows[:30],
            "low_adg_rows": low_adg_rows[:20],
            "colostrum_stats": col_stats,
            "recent_colostrum": recent_colostrum[:25],
            "reference_counts": {
                "avidan_calf_ref": ref_cnt,
                "avidan_calf_dam_link": link_cnt,
                "group_move_tasks": gm,
                "dry_move_tasks": dm,
            },
            "avidan_app_urls": {
                "hub": "/app/avidan/",
                "studio": "/app/avidan/studio/",
                "calf_form": "/app/avidan/calf-form",
                "calf_view": "/app/avidan/calf-view",
                "calf_adg": "/app/avidan/calf-adg",
                "colostrum_form": "/app/avidan/colostrum-form",
                "colostrum_report": "/app/avidan/colostrum-report",
                "move_forms": "/app/avidan/move-forms",
                "dry_move_form": "/app/avidan/dry-move-form",
                "admin_import": "/app/avidan/admin",
            },
        })
        return json.loads(json.dumps(out, ensure_ascii=False, default=str))
    finally:
        conn.close()


def _resolve_preset_dataset(conn, farm_id: str, dataset: str, days: int = 30, limit: int = 60, app_slug: str = "") -> dict[str, Any]:
    ds = (dataset or "").strip().lower()
    if ds == "herd_summary":
        with conn.cursor() as cur:
            cur.execute("""
                SELECT
                    COUNT(*) FILTER (WHERE herd_status = 'ACTIVE') AS active_cows,
                    COUNT(*) FILTER (WHERE herd_status = 'ACTIVE' AND last_daily_yield > 0) AS milking_cows,
                    ROUND(AVG(last_daily_yield) FILTER (WHERE herd_status = 'ACTIVE' AND last_daily_yield > 0)::numeric, 1) AS avg_milk,
                    ROUND(AVG(weekly_ecm) FILTER (WHERE herd_status = 'ACTIVE' AND weekly_ecm > 0)::numeric, 1) AS avg_ecm
                FROM cattle_master_state
            """)
            r = dict(cur.fetchone() or {})
        return {
            "kpis": [
                {"label": "פעילות בעדר", "value": str(r.get("active_cows") or 0)},
                {"label": "חולבות בפועל", "value": str(r.get("milking_cows") or 0)},
                {"label": "ממוצע חלב (ק״ג)", "value": str(r.get("avg_milk") or "—")},
                {"label": "ממוצע חמ״מ (ECM)", "value": str(r.get("avg_ecm") or "—")},
            ],
            "columns": ["פרה", "קבוצה", "חלב אחרון", "חמ״מ שבועי"],
            "rows": [],
        }

    if ds == "group_breakdown":
        with conn.cursor() as cur:
            cur.execute("""
                SELECT COALESCE(current_group, 'ללא קבוצה') AS grp,
                       COUNT(*) AS cnt,
                       ROUND(AVG(last_daily_yield) FILTER (WHERE last_daily_yield > 0)::numeric, 1) AS avg_milk
                FROM cattle_master_state WHERE herd_status = 'ACTIVE'
                GROUP BY 1 ORDER BY cnt DESC LIMIT %s
            """, (limit,))
            rows = [dict(x) for x in cur.fetchall()]
        return {"columns": ["קבוצה", "כמות", "ממוצע חלב"], "rows": [[r["grp"], r["cnt"], r["avg_milk"] or "—"] for r in rows]}

    if ds == "treatments_today":
        with conn.cursor() as cur:
            cur.execute("""
                SELECT cow_number, drug, treatment_type, dose, reason, done
                FROM treatment_tasks
                WHERE farm_id = %s AND is_deleted = FALSE AND injection_date = CURRENT_DATE
                ORDER BY done ASC, cow_number LIMIT %s
            """, (farm_id, limit))
            rows = [dict(x) for x in cur.fetchall()]
        done_cnt = sum(1 for r in rows if r["done"])
        return {
            "kpis": [
                {"label": "טיפולים להיום", "value": str(len(rows))},
                {"label": "בוצעו", "value": str(done_cnt)},
                {"label": "נותרו", "value": str(len(rows) - done_cnt)},
            ],
            "columns": ["פרה", "תרופה", "שיטה", "מינון", "סיבה", "בוצע"],
            "rows": [[f"#{r['cow_number']}", r["drug"], r["treatment_type"] or "—", r["dose"] or "—", r["reason"] or "—", "✓" if r["done"] else "⏳"] for r in rows],
        }

    if ds == "custom_submissions" and app_slug:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT created_at, cow_number, submitted_by, data_json
                FROM farm_custom_submissions
                WHERE farm_id = %s AND app_slug = %s
                ORDER BY created_at DESC LIMIT %s
            """, (farm_id, app_slug, limit))
            rows = [dict(x) for x in cur.fetchall()]
        return {
            "kpis": [{"label": "רשומות שהוזנו בטופס", "value": str(len(rows))}],
            "columns": ["תאריך", "פרה/עגלה", "מזין", "נתונים"],
            "rows": [[str(r["created_at"])[:16], f"#{r['cow_number']}" if r["cow_number"] else "—", r["submitted_by"] or "—", json.dumps(r["data_json"], ensure_ascii=False)] for r in rows],
        }

    if farm_id == "155100" and ds.startswith("avidan_"):
        av = get_avidan_reports_summary(days=days)
        cw = av["calf_weighing_stats"]
        col = av["colostrum_stats"]
        adg = av["adg_stats"]
        if ds in ("avidan_summary", "avidan_calves", "avidan_calf_weighings"):
            wrows = av["recent_weighings"][:limit]
            return {
                "kpis": [
                    {"label": "שקילות עגלות", "value": str(cw.get("total_rows") or 0)},
                    {"label": "תמ״י ממוצע (ג׳/יום)", "value": str(adg.get("avg_adg_g_day") or "—")},
                    {"label": "תמ״י נמוך (<750 ג׳)", "value": str(adg.get("below_750_count") or 0)},
                    {"label": "בריקס קולוסטרום ממוצע", "value": f"{col.get('avg_brix') or '—'}%"},
                ],
                "columns": ["תאריך", "עגלה", "שלב", "משקל (ק״ג)", "אם", "סרום בריקס", "הערה"],
                "rows": [[r["weigh_date"], f"#{r['calf_number']}" if r["calf_number"] else "—", r["stage"], r["weight_kg"], f"#{r['dam_number']}" if r["dam_number"] else "—", r["serum_brix"] if r["serum_brix"] is not None else "—", r["note"] or ""] for r in wrows],
            }
        if ds == "avidan_adg":
            arows = av["recent_adg_rows"][:limit]
            return {
                "kpis": [
                    {"label": "עגלות עם חישוב תמ״י", "value": str(adg.get("paired_count") or 0)},
                    {"label": "ממוצע תמ״י (ג׳/יום)", "value": str(adg.get("avg_adg_g_day") or "—")},
                    {"label": "מתחת ל־750 ג׳/יום", "value": str(adg.get("below_750_count") or 0)},
                ],
                "columns": ["עגלה", "שלב", "לידה", "משקל לידה", "שקילה", "משקל נוכחי", "ימים", "ג׳/יום (ADG)"],
                "rows": [[f"#{r['calf_number']}", r["stage"], r["birth_date"], r["birth_kg"], r["weigh_date"], r["weight_kg"], r["days"], r["adg_g_day"]] for r in arows],
            }
        if ds == "avidan_colostrum":
            crows = av["recent_colostrum"][:limit]
            return {
                "kpis": [
                    {"label": "איסופי קולוסטרום", "value": str(col.get("total_logs") or 0)},
                    {"label": "סה״כ ליטרים", "value": str(col.get("total_liters") or 0)},
                    {"label": "ממוצע בריקס", "value": f"{col.get('avg_brix') or '—'}%"},
                    {"label": "תקין (≥23%)", "value": f"{col.get('pct_good_brix') or '—'}%"},
                ],
                "columns": ["תאריך", "משמרת", "פרה", "ראשים", "ליטרים", "בריקס %", "מבצע"],
                "rows": [[r["log_date"], r["milking_session"], f"#{r['cow_number']}" if r["cow_number"] else "—", r["cow_count"], r["quantity_liters"], r["quality_brix"] if r["quality_brix"] is not None else "—", r["worker"] or "—"] for r in crows],
            }

    return {"kpis": [], "columns": [], "rows": []}


def _hydrate_app_live_data(conn, farm_id: str, app_row: dict[str, Any]) -> dict[str, Any]:
    spec = app_row.get("spec_json") or {}
    blocks = spec.get("blocks") or []
    hydrated_blocks = []
    for b in blocks:
        nb = dict(b)
        btype = nb.get("type")
        if btype in ("kpi_row", "data_table"):
            sql = str(nb.get("sql") or "").strip()
            dataset = str(nb.get("dataset") or "").strip()
            if sql:
                try:
                    res = run_farm_read_sql(farm_id, sql, limit=int(nb.get("limit") or 60))
                    nb["columns"] = res["columns"]
                    nb["rows"] = [[r.get(c) for c in res["columns"]] for r in res["rows"]]
                except Exception as exc:
                    nb["error"] = str(exc)
            elif dataset:
                ds_res = _resolve_preset_dataset(conn, farm_id, dataset, days=int(nb.get("days") or 30), limit=int(nb.get("limit") or 60), app_slug=app_row["slug"])
                nb.update(ds_res)
        elif btype == "custom_form" and nb.get("show_submissions"):
            ds_res = _resolve_preset_dataset(conn, farm_id, "custom_submissions", limit=25, app_slug=app_row["slug"])
            nb["recent_submissions"] = ds_res
        hydrated_blocks.append(nb)
    return {**app_row, "spec": {**spec, "blocks": hydrated_blocks}}


def studio_templates_for_farm(farm_id: str) -> list[dict[str, Any]]:
    fid = str(farm_id).strip()
    if fid == "155100":
        return [
            {
                "slug": "avidan-calves-colostrum-hub",
                "title": "דף פתיחה מאוחד — עגלות, שקילות, ADG וקולוסטרום",
                "subtitle": "ריכוז כל טפסי השקילה, דוחות השקילות, תוספת משקל יומית והקולוסטרום בדף עבודה אחד",
                "app_kind": "dashboard",
                "audience": "all",
                "icon_emoji": "🐮",
                "spec": {
                    "blocks": [
                        {"type": "kpi_row", "title": "מדדי יונקיה וקולוסטרום בזמן אמת", "dataset": "avidan_summary", "days": 90},
                        {
                            "type": "embed_tabs",
                            "title": "טפסים ודוחות רפת אבידן במסך אחד",
                            "items": [
                                {"label": "📝 טופס שקילת עגלות", "url": "/app/avidan/calf-form", "height": 680},
                                {"label": "📊 דוח שקילות ועריכה", "url": "/app/avidan/calf-view", "height": 680},
                                {"label": "📈 דוח תמ״י (ADG)", "url": "/app/avidan/calf-adg", "height": 680},
                                {"label": "🥛 טופס קולוסטרום", "url": "/app/avidan/colostrum-form", "height": 680},
                                {"label": "📉 דוח קולוסטרום גרפי", "url": "/app/avidan/colostrum-report", "height": 680},
                            ],
                        },
                    ],
                },
            },
            {
                "slug": "avidan-worker-dashboard",
                "title": "דשבורד עובדים — רפת אבידן 155100",
                "subtitle": "כניסה מהירה לכל אפליקציות העבודה והדוחות של רפת אבידן",
                "app_kind": "portal",
                "audience": "worker",
                "icon_emoji": "👷",
                "spec": {
                    "blocks": [
                        {"type": "kpi_row", "title": "תמונת מצב מהירה ברפת", "dataset": "herd_summary"},
                        {
                            "type": "app_grid",
                            "title": "עבודה יומית ברפת אבידן",
                            "items": [
                                {"title": "שקילת עגלות (טופס)", "desc": "לידה, מעבר, גמילה", "emoji": "⚖️", "url": "/app/avidan/calf-form", "color": "#12362c"},
                                {"title": "קולוסטרום (טופס)", "desc": "בוקר / ערב ובריקס", "emoji": "🥛", "url": "/app/avidan/colostrum-form", "color": "#12362c"},
                                {"title": "העברות עגלות ויבשות", "desc": "צ׳ק-ליסט העברות", "emoji": "🚚", "url": "/app/avidan/move-forms?kind=calf", "color": "#1B365D"},
                                {"title": "טיפולים והזרקות", "desc": "הזרקות יומיות", "emoji": "💉", "url": "/app/treatments/?farm=155100", "color": "#1B365D"},
                                {"title": "מזריע", "desc": "פרות בייחום והזרעות", "emoji": "🧬", "url": "/app/insem/?farm=155100", "color": "#1B365D"},
                                {"title": "ביקור וטרינר", "desc": "תור לבדיקה", "emoji": "🩺", "url": "/app/vet/?farm=155100", "color": "#1B365D"},
                            ],
                        },
                        {"type": "data_table", "title": "שקילות עגלות אחרונות", "dataset": "avidan_calves", "limit": 20},
                    ],
                },
            },
        ]
    return [
        {
            "slug": "worker-daily-dashboard",
            "title": "דשבורד עבודה יומי לעובדים",
            "subtitle": "אפליקציות הרפת, מדדי עדר ורשימת טיפולים להיום במסך אחד",
            "app_kind": "dashboard",
            "audience": "worker",
            "icon_emoji": "📋",
            "spec": {
                "blocks": [
                    {"type": "kpi_row", "title": "מצב העדר עכשיו", "dataset": "herd_summary"},
                    {
                        "type": "app_grid",
                        "title": "קישורים מהירים",
                        "items": [
                            {"title": "טיפולים והזרקות", "desc": "משימות הזרקה להיום", "emoji": "💉", "url": f"/app/treatments/?farm={fid}"},
                            {"title": "ביקור וטרינר", "desc": "רשימת בדיקות", "emoji": "🩺", "url": f"/app/vet/?farm={fid}"},
                            {"title": "מזריע", "desc": "הזרעות וייחום", "emoji": "🧬", "url": f"/app/insem/?farm={fid}"},
                            {"title": "טילוף ומעקב", "desc": "רגליים וצליעות", "emoji": "🐾", "url": f"/app/hoof/?farm={fid}"},
                        ],
                    },
                    {"type": "data_table", "title": "טיפולים מתוכננים להיום", "dataset": "treatments_today", "limit": 30},
                ],
            },
        }
    ]


def studio_list_apps(farm_id: str, published_only: bool = False, audience: str | None = None) -> list[dict[str, Any]]:
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_studio_schema(conn, farm_id)
        where = ["farm_id = %s"]
        params: list[Any] = [farm_id]
        if published_only:
            where.append("published = TRUE")
        if audience and audience in ("worker", "admin"):
            where.append("audience IN ('all', %s)")
            params.append(audience)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT app_id::text, farm_id, slug, title, subtitle, app_kind, audience,
                       icon_emoji, spec_json, version, published, created_by, updated_by, created_at, updated_at
                FROM farm_custom_apps
                WHERE {' AND '.join(where)}
                ORDER BY updated_at DESC
                """,
                tuple(params),
            )
            rows = [dict(r) for r in cur.fetchall()]
        for r in rows:
            r["url"] = f"/app/custom/{farm_id}/{r['slug']}"
        return json.loads(json.dumps(rows, ensure_ascii=False, default=str))
    finally:
        conn.close()


def _auto_heal_app_row(conn, farm_id: str, app_obj: dict[str, Any]) -> dict[str, Any]:
    """Repair legacy broken/unvalidated URLs, Thai typos, or missing standalone hide_portal flags in existing saved apps."""
    spec = dict(app_obj.get("spec_json") or {})
    blocks = list(spec.get("blocks") or [])
    changed = False

    clean_title = _sanitize_thai_garble(str(app_obj.get("title") or ""))
    if clean_title != app_obj.get("title"):
        app_obj["title"] = clean_title
        changed = True

    meta_blob = f"{app_obj.get('slug', '')} {app_obj.get('title', '')} {app_obj.get('subtitle', '')}".lower()
    wants_standalone = (
        app_obj.get("app_kind") == "report"
        or app_obj.get("slug") in ("calf-work-clean", "calf-unified-hub")
        or any(k in meta_blob for k in ("ללא פורטל", "ללא תפריט", "clean", "standalone"))
    )
    if wants_standalone and not spec.get("hide_portal"):
        spec["hide_portal"] = True
        spec["standalone"] = True
        changed = True

    if farm_id == "155100":
        new_blocks = []
        for b in blocks:
            nb = dict(b)
            if nb.get("type") in ("embed_tabs", "embed_panels", "app_grid") and isinstance(nb.get("items"), list):
                new_items = []
                for it in nb["items"]:
                    nit = dict(it)
                    for tf in ("label", "title"):
                        if tf in nit and isinstance(nit[tf], str):
                            san = _sanitize_thai_garble(nit[tf])
                            if san != nit[tf]:
                                nit[tf] = san
                                changed = True
                    cur_u = _clean_studio_url(nit.get("url"))
                    if cur_u != str(nit.get("url") or "").strip():
                        nit["url"] = cur_u
                        changed = True
                    if not _is_valid_bakai_route(cur_u):
                        repaired = _infer_avidan_url_from_label(
                            str(nit.get("label") or nit.get("title") or ""),
                            str(nit.get("desc") or ""),
                        )
                        if repaired:
                            nit["url"] = repaired
                            changed = True
                    new_items.append(nit)
                nb["items"] = new_items
            new_blocks.append(nb)
        spec["blocks"] = new_blocks

    if changed:
        app_obj["spec_json"] = spec
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE farm_custom_apps SET title = %s, spec_json = %s::jsonb WHERE app_id = %s::uuid AND farm_id = %s",
                    (app_obj["title"], json.dumps(spec, ensure_ascii=False), app_obj["app_id"], farm_id),
                )
            conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
    return app_obj


def studio_get_app(farm_id: str, slug: str, include_live: bool = True) -> dict[str, Any] | None:
    s = _slugify(slug, "")
    if not s:
        return None
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_studio_schema(conn, farm_id)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT app_id::text, farm_id, slug, title, subtitle, app_kind, audience,
                       icon_emoji, spec_json, version, published, created_by, updated_by, created_at, updated_at
                FROM farm_custom_apps
                WHERE farm_id = %s AND slug = %s
                """,
                (farm_id, s),
            )
            row = cur.fetchone()
            if not row:
                return None
            app_obj = _auto_heal_app_row(conn, farm_id, dict(row))
            app_obj["url"] = f"/app/custom/{farm_id}/{app_obj['slug']}"
            cur.execute(
                """
                SELECT version, change_note, created_by, created_at
                FROM farm_custom_app_revisions
                WHERE app_id = %s::uuid AND farm_id = %s
                ORDER BY version DESC LIMIT 15
                """,
                (app_obj["app_id"], farm_id),
            )
            app_obj["revisions"] = [dict(r) for r in cur.fetchall()]
        if include_live:
            app_obj = _hydrate_app_live_data(conn, farm_id, app_obj)
        return json.loads(json.dumps(app_obj, ensure_ascii=False, default=str))
    finally:
        conn.close()


def studio_save_app(
    farm_id: str,
    slug: str,
    title: str,
    subtitle: str = "",
    app_kind: str = "dashboard",
    audience: str = "all",
    icon_emoji: str = "📊",
    spec: dict[str, Any] | None = None,
    published: bool = True,
    hide_portal: bool = False,
    actor_label: str = "",
    change_note: str = "",
) -> dict[str, Any]:
    clean_slug = _slugify(slug or title, "custom-dashboard")
    clean_title = _sanitize_thai_garble(str(title or "").strip()[:120] or "דף מותאם אישית")
    kind = (app_kind or "dashboard").strip().lower()
    if kind not in ("dashboard", "portal", "report", "form"):
        kind = "dashboard"
    aud = (audience or "all").strip().lower()
    if aud not in ("all", "worker", "admin"):
        aud = "all"
    clean_spec = _sanitize_spec(spec, farm_id)
    if not clean_spec.get("blocks"):
        raise ValueError("חובה לכלול לפחות בלוק אחד תקין בהגדרת הדשבורד/טופס (spec.blocks)")
    if hide_portal or kind in ("report", "form"):
        clean_spec["hide_portal"] = True
        clean_spec["standalone"] = True

    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_studio_schema(conn, farm_id)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO farm_custom_apps (
                    farm_id, slug, title, subtitle, app_kind, audience, icon_emoji,
                    spec_json, version, published, created_by, updated_by
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, 1, %s, %s, %s)
                ON CONFLICT (farm_id, slug) DO UPDATE SET
                    title = EXCLUDED.title,
                    subtitle = EXCLUDED.subtitle,
                    app_kind = EXCLUDED.app_kind,
                    audience = EXCLUDED.audience,
                    icon_emoji = EXCLUDED.icon_emoji,
                    spec_json = EXCLUDED.spec_json,
                    published = EXCLUDED.published,
                    version = farm_custom_apps.version + 1,
                    updated_by = EXCLUDED.updated_by,
                    updated_at = NOW()
                RETURNING app_id::text, version
                """,
                (
                    farm_id, clean_slug, clean_title, str(subtitle or "").strip()[:240],
                    kind, aud, str(icon_emoji or "📊")[:8],
                    json.dumps(clean_spec, ensure_ascii=False), bool(published), actor_label, actor_label,
                ),
            )
            saved = cur.fetchone()
            cur.execute(
                """
                INSERT INTO farm_custom_app_revisions (app_id, farm_id, version, spec_json, change_note, created_by)
                VALUES (%s::uuid, %s, %s, %s::jsonb, %s, %s)
                """,
                (
                    saved["app_id"], farm_id, saved["version"],
                    json.dumps(clean_spec, ensure_ascii=False),
                    str(change_note or "עדכון בסטודיו").strip()[:160],
                    actor_label,
                ),
            )
        conn.commit()
        tab_urls = [
            it["url"]
            for b in (clean_spec.get("blocks") or [])
            for it in (b.get("items") or [])
            if isinstance(it, dict) and it.get("url")
        ]
        return {
            "ok": True,
            "farm_id": farm_id,
            "slug": clean_slug,
            "title": clean_title,
            "app_kind": kind,
            "hide_portal": bool(clean_spec.get("hide_portal")),
            "version": int(saved["version"]),
            "published": bool(published),
            "url": f"/app/custom/{farm_id}/{clean_slug}",
            "verified_url": f"/app/custom/{farm_id}/{clean_slug}",
            "verified_tab_urls": tab_urls,
        }
    finally:
        conn.close()


def studio_rollback_app(farm_id: str, slug: str, version: int, actor_label: str = "") -> dict[str, Any]:
    s = _slugify(slug, "")
    if not s:
        raise ValueError("slug חסר")
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_studio_schema(conn, farm_id)
        with conn.cursor() as cur:
            cur.execute("SELECT app_id::text, title, subtitle, app_kind, audience, icon_emoji, published FROM farm_custom_apps WHERE farm_id = %s AND slug = %s", (farm_id, s))
            app_row = cur.fetchone()
            if not app_row:
                raise ValueError("אפליקציה לא נמצאה")
            cur.execute(
                "SELECT spec_json FROM farm_custom_app_revisions WHERE app_id = %s::uuid AND farm_id = %s AND version = %s LIMIT 1",
                (app_row["app_id"], farm_id, int(version)),
            )
            rev = cur.fetchone()
            if not rev:
                raise ValueError(f"גרסה {version} לא נמצאה")
            res = studio_save_app(
                farm_id=farm_id,
                slug=s,
                title=app_row["title"],
                subtitle=app_row["subtitle"] or "",
                app_kind=app_row["app_kind"],
                audience=app_row["audience"],
                icon_emoji=app_row["icon_emoji"] or "📊",
                spec=rev["spec_json"],
                published=app_row["published"],
                actor_label=actor_label,
                change_note=f"שחזור לגרסה {version}",
            )
            return res
    finally:
        conn.close()


def studio_delete_app(farm_id: str, slug: str) -> dict[str, Any]:
    s = _slugify(slug, "")
    if not s:
        return {"ok": False, "deleted": 0}
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_studio_schema(conn, farm_id)
        with conn.cursor() as cur:
            cur.execute("DELETE FROM farm_custom_apps WHERE farm_id = %s AND slug = %s", (farm_id, s))
            cnt = cur.rowcount
        conn.commit()
        return {"ok": True, "deleted": cnt}
    finally:
        conn.close()


def _normalize_app_key(app_key: str | None) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(app_key or "").strip().lower()).strip("_")
    return s[:64]


def _deep_merge_settings(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = dict(base or {})
    for k, v in (patch or {}).items():
        if v is None:
            out.pop(k, None)
        elif isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge_settings(out[k], v)
        else:
            out[k] = v
    return out


def studio_get_app_settings(farm_id: str, app_key: str | None = None) -> dict[str, Any]:
    """Read dynamic per-farm app/report configuration (columns, thresholds, group caps, titles) with revisions."""
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_studio_schema(conn, farm_id)
        key = _normalize_app_key(app_key)
        with conn.cursor() as cur:
            if key:
                cur.execute(
                    """
                    SELECT setting_id::text, farm_id, app_key, settings_json, version, updated_by, updated_at
                    FROM farm_app_settings
                    WHERE farm_id = %s AND app_key = %s
                    """,
                    (farm_id, key),
                )
                row = cur.fetchone()
                if not row:
                    return {
                        "farm_id": farm_id,
                        "app_key": key,
                        "exists": False,
                        "settings": {},
                        "version": 0,
                        "revisions": [],
                    }
                item = dict(row)
                cur.execute(
                    """
                    SELECT version, change_note, created_by, created_at
                    FROM farm_app_settings_revisions
                    WHERE farm_id = %s AND app_key = %s
                    ORDER BY version DESC
                    LIMIT 15
                    """,
                    (farm_id, key),
                )
                revs = [dict(r) for r in cur.fetchall()]
                return json.loads(json.dumps({
                    "farm_id": farm_id,
                    "app_key": key,
                    "exists": True,
                    "settings": item.get("settings_json") or {},
                    "version": int(item.get("version") or 1),
                    "updated_by": item.get("updated_by") or "",
                    "updated_at": item.get("updated_at"),
                    "revisions": revs,
                }, ensure_ascii=False, default=str))

            cur.execute(
                """
                SELECT app_key, settings_json, version, updated_by, updated_at
                FROM farm_app_settings
                WHERE farm_id = %s
                ORDER BY app_key ASC
                """,
                (farm_id,),
            )
            all_rows = [dict(r) for r in cur.fetchall()]
            by_key = {
                r["app_key"]: {
                    "settings": r.get("settings_json") or {},
                    "version": int(r.get("version") or 1),
                    "updated_by": r.get("updated_by") or "",
                    "updated_at": r.get("updated_at"),
                }
                for r in all_rows
            }
            return json.loads(json.dumps({
                "farm_id": farm_id,
                "settings_by_app": by_key,
            }, ensure_ascii=False, default=str))
    finally:
        conn.close()


def studio_update_app_settings(
    farm_id: str,
    app_key: str,
    settings: dict[str, Any],
    merge: bool = True,
    actor_label: str = "סוכן הרפת",
    change_note: str = "",
) -> dict[str, Any]:
    """Update per-farm app/report dynamic configuration with automatic revision history."""
    key = _normalize_app_key(app_key)
    if not key:
        raise ValueError("מזהה אפליקציה (app_key) לא תקין")
    if not isinstance(settings, dict):
        raise ValueError("הגדרות חייבות להיות אובייקט JSON תקין")

    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_studio_schema(conn, farm_id)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT setting_id::text, settings_json, version FROM farm_app_settings WHERE farm_id = %s AND app_key = %s",
                (farm_id, key),
            )
            existing = cur.fetchone()
            base_settings = (existing.get("settings_json") or {}) if (existing and merge) else {}
            final_settings = _deep_merge_settings(base_settings, settings)
            payload_str = json.dumps(final_settings, ensure_ascii=False)
            cur.execute(
                """
                INSERT INTO farm_app_settings (farm_id, app_key, settings_json, version, updated_by, updated_at)
                VALUES (%s, %s, %s::jsonb, 1, %s, NOW())
                ON CONFLICT (farm_id, app_key) DO UPDATE SET
                    settings_json = EXCLUDED.settings_json,
                    version = farm_app_settings.version + 1,
                    updated_by = EXCLUDED.updated_by,
                    updated_at = NOW()
                RETURNING setting_id::text, version
                """,
                (farm_id, key, payload_str, str(actor_label or "סוכן הרפת")[:80]),
            )
            up_row = cur.fetchone()
            ver = int(up_row["version"])
            cur.execute(
                """
                INSERT INTO farm_app_settings_revisions (setting_id, farm_id, app_key, version, settings_json, change_note, created_by)
                VALUES (%s::uuid, %s, %s, %s, %s::jsonb, %s, %s)
                """,
                (
                    up_row["setting_id"],
                    farm_id,
                    key,
                    ver,
                    payload_str,
                    str(change_note or f"עדכון {key} v{ver}")[:240],
                    str(actor_label or "סוכן הרפת")[:80],
                ),
            )
        conn.commit()
        return json.loads(json.dumps({
            "ok": True,
            "farm_id": farm_id,
            "app_key": key,
            "version": ver,
            "settings": final_settings,
        }, ensure_ascii=False, default=str))
    finally:
        conn.close()


def studio_rollback_app_settings(
    farm_id: str,
    app_key: str,
    version: int,
    actor_label: str = "סוכן הרפת",
) -> dict[str, Any]:
    """Restore per-farm app/report dynamic configuration to a previous version."""
    key = _normalize_app_key(app_key)
    if not key:
        raise ValueError("מזהה אפליקציה (app_key) לא תקין")
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_studio_schema(conn, farm_id)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT settings_json FROM farm_app_settings_revisions WHERE farm_id = %s AND app_key = %s AND version = %s LIMIT 1",
                (farm_id, key, int(version)),
            )
            rev = cur.fetchone()
            if not rev:
                raise ValueError(f"גרסה {version} לא נמצאה עבור '{key}'")
            target_settings = rev.get("settings_json") or {}
        return studio_update_app_settings(
            farm_id=farm_id,
            app_key=key,
            settings=target_settings,
            merge=False,
            actor_label=actor_label,
            change_note=f"שחזור אוטומטי לגרסה {int(version)}",
        )
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# FastAPI Routes
# ---------------------------------------------------------------------------

class UpdateAppSettingsReq(BaseModel):
    settings: dict[str, Any]
    merge: bool = True
    change_note: str = ""

class SaveCustomAppReq(BaseModel):
    slug: str | None = None
    title: str
    subtitle: str = ""
    app_kind: str = "dashboard"
    audience: str = "all"
    icon_emoji: str = "📊"
    spec: dict[str, Any]
    published: bool = True
    hide_portal: bool = False
    change_note: str = ""


class RollbackReq(BaseModel):
    version: int


class FormSubmitReq(BaseModel):
    cow_number: str = ""
    data: dict[str, Any] = {}


@router.get("/app/studio")
@router.get("/app/studio/")
def serve_farm_studio():
    p = Path("frontend/farm_studio.html")
    if not p.exists():
        raise HTTPException(status_code=404, detail="Studio UI not found")
    return FileResponse(p, headers=_NO_STORE_HDR)


@router.get("/app/avidan/studio")
@router.get("/app/avidan/studio/")
def serve_avidan_studio():
    p = Path("frontend/farm_studio.html")
    if not p.exists():
        raise HTTPException(status_code=404, detail="Studio UI not found")
    return FileResponse(p, headers=_NO_STORE_HDR)


@router.get("/app/custom/{farm_id}/{slug}/manifest.json")
def serve_custom_app_manifest(farm_id: str, slug: str):
    app_obj = None
    try:
        app_obj = studio_get_app(farm_id, slug, include_live=False)
    except Exception:
        app_obj = None
    clean_slug = (app_obj or {}).get("slug") or _slugify(slug, "custom-app")
    title = str((app_obj or {}).get("title") or clean_slug).strip()
    short_title = title.split(" (")[0].strip()[:24] or "BakAI App"
    start_url = f"/app/custom/{farm_id}/{clean_slug}"
    return JSONResponse({
        "id": start_url,
        "name": f"BakAI-II | {title}",
        "short_name": short_title,
        "start_url": start_url,
        "scope": start_url,
        "display": "standalone",
        "background_color": "#F4F7FC",
        "theme_color": "#1B365D",
        "dir": "rtl",
        "lang": "he",
        "icons": [
            {"src": "/logo-192.png?v=4", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/logo-512.png?v=4", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        ],
    }, headers={"Cache-Control": "no-cache"})


@router.get("/app/custom/{farm_id}/{slug}/sw.js")
def serve_custom_app_sw(farm_id: str, slug: str):
    from backend.main import _sw_response

    clean_slug = _slugify(slug, "custom-app")
    return _sw_response(f"/app/custom/{farm_id}/{clean_slug}")


@router.get("/app/custom/{farm_id}/{slug}")
def serve_custom_app_page(farm_id: str, slug: str):
    p = Path("frontend/custom_app.html")
    if not p.exists():
        raise HTTPException(status_code=404, detail="Custom App renderer not found")
    return FileResponse(p, headers=_NO_STORE_HDR)


@router.get("/api/farms/{farm_id}/custom-apps/templates")
def api_list_custom_templates(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    return {"farm_id": farm_id, "templates": studio_templates_for_farm(farm_id)}


@router.get("/api/farms/{farm_id}/custom-apps")
def api_list_custom_apps(farm_id: str, request: Request, published: bool = False, audience: str | None = None):
    require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    return {
        "farm_id": farm_id,
        "apps": studio_list_apps(farm_id, published_only=published, audience=audience),
    }


@router.get("/api/farms/{farm_id}/custom-apps/{slug}")
def api_get_custom_app(farm_id: str, slug: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    app_obj = studio_get_app(farm_id, slug, include_live=True)
    if not app_obj:
        raise HTTPException(status_code=404, detail="האפליקציה/דוח לא נמצאו")
    return {"ok": True, "app": app_obj}


@router.post("/api/farms/{farm_id}/custom-apps")
def api_save_custom_app(farm_id: str, body: SaveCustomAppReq, request: Request):
    user = require_farm_access(request, farm_id, allow_viewer=False, allow_worker=False)
    try:
        res = studio_save_app(
            farm_id=farm_id,
            slug=body.slug or body.title,
            title=body.title,
            subtitle=body.subtitle,
            app_kind=body.app_kind,
            audience=body.audience,
            icon_emoji=body.icon_emoji,
            spec=body.spec,
            published=body.published,
            hide_portal=body.hide_portal,
            actor_label=str(user.get("label") or user.get("role") or "מנהל רפת"),
            change_note=body.change_note,
        )
        return res
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/farms/{farm_id}/custom-apps/{slug}/rollback")
def api_rollback_custom_app(farm_id: str, slug: str, body: RollbackReq, request: Request):
    user = require_farm_access(request, farm_id, allow_viewer=False, allow_worker=False)
    try:
        return studio_rollback_app(farm_id, slug, body.version, actor_label=str(user.get("label") or "מנהל רפת"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/api/farms/{farm_id}/custom-apps/{slug}")
def api_delete_custom_app(farm_id: str, slug: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=False, allow_worker=False)
    return studio_delete_app(farm_id, slug)


@router.get("/api/farms/{farm_id}/app-settings")
def api_list_farm_app_settings(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    return studio_get_app_settings(farm_id, app_key=None)


@router.get("/api/farms/{farm_id}/app-settings/{app_key}")
def api_get_farm_app_settings(farm_id: str, app_key: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    return studio_get_app_settings(farm_id, app_key=app_key)


@router.post("/api/farms/{farm_id}/app-settings/{app_key}")
def api_update_farm_app_settings(farm_id: str, app_key: str, body: UpdateAppSettingsReq, request: Request):
    user = require_farm_access(request, farm_id, allow_viewer=False, allow_worker=False)
    try:
        return studio_update_app_settings(
            farm_id=farm_id,
            app_key=app_key,
            settings=body.settings,
            merge=body.merge,
            actor_label=str(user.get("label") or user.get("role") or "מנהל רפת"),
            change_note=body.change_note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/farms/{farm_id}/app-settings/{app_key}/rollback")
def api_rollback_farm_app_settings(farm_id: str, app_key: str, body: RollbackReq, request: Request):
    user = require_farm_access(request, farm_id, allow_viewer=False, allow_worker=False)
    try:
        return studio_rollback_app_settings(
            farm_id=farm_id,
            app_key=app_key,
            version=body.version,
            actor_label=str(user.get("label") or user.get("role") or "מנהל רפת"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/farms/{farm_id}/custom-apps/{slug}/submit")
def api_submit_custom_form(farm_id: str, slug: str, body: FormSubmitReq, request: Request):
    user = require_farm_access(request, farm_id, allow_viewer=False, allow_worker=True)
    clean_slug = _slugify(slug, "")
    if not clean_slug:
        raise HTTPException(status_code=400, detail="מזהה טופס לא תקין")
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_studio_schema(conn, farm_id)
        with conn.cursor() as cur:
            cur.execute("SELECT app_id FROM farm_custom_apps WHERE farm_id = %s AND slug = %s", (farm_id, clean_slug))
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="הטופס לא נמצא")
            cur.execute(
                """
                INSERT INTO farm_custom_submissions (farm_id, app_slug, cow_number, data_json, submitted_by)
                VALUES (%s, %s, %s, %s::jsonb, %s)
                RETURNING sub_id::text, created_at
                """,
                (
                    farm_id,
                    clean_slug,
                    str(body.cow_number or body.data.get("cow_number") or "").strip()[:32],
                    json.dumps(body.data or {}, ensure_ascii=False),
                    str(user.get("label") or user.get("role") or "עובד"),
                ),
            )
            row = cur.fetchone()
        conn.commit()
        return {"ok": True, "sub_id": row["sub_id"], "created_at": str(row["created_at"])}
    finally:
        conn.close()
