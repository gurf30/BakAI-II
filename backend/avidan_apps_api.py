"""Dedicated operational apps for Avidan Dairy Farm (farm_id = 155100).

Ported natively from Yuval's BakAI-1 (Base44) handover package into BakAI-II:
  - /app/avidan/                 Hub for Avidan field apps (Hebrew + Thai)
  - /app/avidan/calf-form        Calf weighing entry form (birth / pen_move / weaning)
  - /app/avidan/calf-view        Calf weighing report with NOA/CalfRef enrichment
  - /app/avidan/calf-edit        Calf weighing list & editor
  - /app/avidan/calf-edit-form   Direct single-record editor
  - /app/avidan/calf-adg         Calf Average Daily Gain (ADG) report
  - /app/avidan/colostrum-form   Colostrum milking entry form (Hebrew + Thai)
  - /app/avidan/colostrum-report Graphical colostrum KPI & quality report
  - /app/avidan/move-forms       Unified calf & dry-cow group move checklist
  - /app/avidan/dry-move-form    Dedicated dry-cow move checklist
  - /app/avidan/admin            Admin console (workers/tokens, PendingSerum, batches, JSON import, outbox)

All tables live strictly inside Avidan's isolated farm DB (bakai_farm_155100 via resolve_farm_db_conn('155100')).
"""
from __future__ import annotations

import csv
import html
import io
import json
import os
import re
import secrets
import string
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote, unquote
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import HTMLResponse as _BaseHTMLResponse, JSONResponse, RedirectResponse, Response


_AVIDAN_EMBED_GUARD_HTML = (
    '<style id="avidanEmbedGuardCss">'
    'html.bakai-embed .back, html.bakai-embed a[href="/app/avidan/"], html.bakai-embed a[href^="/?"], '
    'html.bakai-embed .bakai-fab, html.bakai-embed .bakai-ver-pill { display:none !important; }'
    '</style>'
    '<script id="avidanEmbedGuardJs">(function(){'
    'var isEmb=false;try{var q=new URLSearchParams(location.search);'
    'isEmb=(q.get("embed")==="1"||q.get("standalone")==="1"||window.self!==window.top);}catch(_e){}'
    'if(!isEmb)return;'
    'document.documentElement.classList.add("bakai-embed");'
    'function patch(){try{'
    'var curQ=new URLSearchParams(location.search);var k=curQ.get("k")||"";'
    'document.querySelectorAll("a[href]").forEach(function(a){'
    'var h=a.getAttribute("href")||"";'
    'if(h==="/app/avidan/"||h==="/app/avidan"||h.indexOf("/?")===0||h==="/"){a.style.display="none";return;}'
    'if(h.indexOf("/app/avidan/")===0){try{var u=new URL(h,location.origin);u.searchParams.set("embed","1");u.searchParams.set("standalone","1");if(k&&!u.searchParams.has("k"))u.searchParams.set("k",k);a.setAttribute("href",u.pathname+u.search);}catch(_){}}'
    '});'
    'document.querySelectorAll("form[action]").forEach(function(f){'
    'var act=f.getAttribute("action")||"";'
    'if(act.indexOf("/app/avidan/")===0){try{var u=new URL(act,location.origin);u.searchParams.set("embed","1");u.searchParams.set("standalone","1");if(k&&!u.searchParams.has("k"))u.searchParams.set("k",k);f.setAttribute("action",u.pathname+u.search);}catch(_){}}'
    '});'
    '}catch(_){}}'
    'if(document.readyState==="loading")document.addEventListener("DOMContentLoaded",patch);else patch();'
    '})();</script>'
)


_AVIDAN_APP_CHAT_HTML = (
    '<script src="/static/bakai_app_chat.js?v=6"></script>'
    '<script id="avidanAppChatInitJs">(function(){'
    'function _boot(){'
    'try{'
    'if(!window.initBakaiAppChat)return;'
    'var q=new URLSearchParams(location.search);'
    'if(q.get("embed")==="1"||q.get("standalone")==="1"||q.get("k")||window.self!==window.top)return;'
    'var p=location.pathname||"";'
    'if(p.indexOf("/calf-form")!==-1||p.indexOf("/colostrum-form")!==-1)return;'
    'var isMove=(p.indexOf("move-form")!==-1);'
    'window.initBakaiAppChat({'
    'app:"avidan_reports",'
    'title:"בקאי · דוחות אבידן",'
    'welcomeText:"שלום! אני בקאי בקונטקסט של דוחות אבידן — אפשר לשאול על שקילות, תמ״י (ADG), קולוסטרום וסרום, להפיק אצוות העברה חדשות (תקרת 25), או לבקש שינוי עמודות וספי התראה בדוח.",'
    'getFarmId:function(){return "155100";},'
    'getAppContext:function(){var qs=new URLSearchParams(location.search);return {app:"avidan_reports",page_path:location.pathname+location.search,page_title:document.title||"",batch_id:qs.get("b")||qs.get("batch")||""};},'
    'getContextLabel:function(){return "קונטקסט חי: "+(document.title||"דוחות אבידן")+" · רפת 155100";},'
    'getQuickPrompts:function(){return isMove'
    '?["הכן אצוות העברת יבשות עדכנית להיום (תקרת 25)","הכן תצוגה מקדימה להעברות עגלות מאוחדת להיום","מה מצב הקבוצות היבשות 5ב, 5 ו-6 היום?"]'
    ':["סכם מדדי קולוסטרום, בריקס וסרום נוגדנים מהחודש האחרון","אילו עגלות עם תמ״י (ADG) מתחת ל-750 גרם/יום?","הכן אצוות העברת יבשות עדכנית להיום"];}'
    '});'
    '}catch(_e){}}'
    'if(document.readyState==="loading")document.addEventListener("DOMContentLoaded",_boot);else _boot();'
    '})();</script>'
)


def HTMLResponse(content: str = "", *args, **kwargs) -> _BaseHTMLResponse:
    html = str(content or "")
    if "</head>" in html:
        inj = ""
        if "bakai_app_fabs.js" not in html:
            inj += '<script src="/static/bakai_app_fabs.js?v=4"></script>'
        if "avidanEmbedGuardJs" not in html:
            inj += _AVIDAN_EMBED_GUARD_HTML
        if "avidanAppChatInitJs" not in html:
            inj += _AVIDAN_APP_CHAT_HTML
        if inj:
            html = html.replace("</head>", inj + "</head>", 1)
    return _BaseHTMLResponse(html, *args, **kwargs)

from backend.auth import (
    get_current_user,
    is_trusted_local_or_agent_request,
    require_farm_access,
    resolve_farm_db_conn,
)
from backend.farm_studio_api import studio_get_app_settings

AVIDAN_FARM_ID = "155100"
AVIDAN_FARM_LABEL = "רפת אבידן 155100"
YUVAL_WA_PHONE = os.getenv("AVIDAN_YUVAL_WA_PHONE", "972507769730").strip()
try:
    IL_TZ = ZoneInfo("Asia/Jerusalem")
except Exception:
    IL_TZ = timezone(timedelta(hours=2))
GOOD_BRIX = 23.0
TARGET_ADG_LO = 750
TARGET_ADG_HI = 1000

router = APIRouter(tags=["avidan_apps"])

_SCHEMA_READY = False
_SCHEMA_LOCK = threading.Lock()

STAGE_LABELS = {
    "birth": "לידה · แรกเกิด",
    "pen_move": "מעבר לקבוצה · ย้ายคอก",
    "weaning": "גמילה · หย่านม",
}

STAGE_SHORT = {
    "birth": "לידה",
    "pen_move": "מעבר",
    "weaning": "גמילה",
}

COLOSTRUM_NOTES: list[tuple[str, str]] = [
    ("תקין", "ปกติ"),
    ("דמי", "มีเลือด"),
    ("דלקתי", "อักเสบ"),
    ("דמי ודלקתי", "มีเลือด+อักเสบ"),
]

MOVE_CONFIGS: dict[str, dict[str, Any]] = {
    "dry": {
        "table": "avidan_dry_move_tasks",
        "prefix": "dry-",
        "title": "העברות יבשות",
        "title_th": "ย้ายแม่โคแห้งนม",
        "sub": "סמן ✓ אחרי שכל פרה עברה בפועל",
        "sub_th": "กด ✓ หลังย้ายแม่โคจริงแล้ว",
        "kind": "dry_move",
        "label": "העברות יבשות",
        "sections": [
            {"from": "6", "to": "5", "he": "מ-6 ל-5 · תיקון", "th": "จาก 6 ไป 5", "color": "#8a4b1f"},
            {"from": "5", "to": "6", "he": "מ-5 ל-6 · הכנה להמלטה", "th": "จาก 5 ไป 6", "color": "#004d40"},
            {"from": "5ב", "to": "5", "he": "מ-5ב ל-5", "th": "จาก 5B ไป 5", "color": "#1f5f8a"},
            {"from": "7", "to": "6", "he": "מ-7 ל-6 · הריון מתקדם", "th": "จาก 7 ไป 6", "color": "#5a2d82"},
            {"from": "יבוש", "to": "5ב", "he": "מיבוש ל-5ב · יבוש", "th": "จากรีดนมไป 5B", "color": "#8a4b1f"},
        ],
    },
    "calf": {
        "table": "avidan_group_move_tasks",
        "prefix": "calf-",
        "title": "העברות עגלות ויבשות",
        "title_th": "ย้ายลูกวัวและแม่โคแห้ง",
        "sub": "סמן ✓ אחרי כל בעל חיים שעבר בפועל",
        "sub_th": "กด ✓ หลังย้ายจริงทีละตัว",
        "kind": "calf_move",
        "label": "העברות עגלות ויבשות",
        "sections": [
            {"from": "5", "to": "6", "he": "מ-5 ל-6 · הכנה להמלטה", "th": "จาก 5 ไป 6", "color": "#004d40"},
            {"from": "5ב", "to": "5", "he": "מ-5ב ל-5", "th": "จาก 5B ไป 5", "color": "#1f5f8a"},
            {"from": "7", "to": "6", "he": "מ-7 ל-6 · הריון מתקדם", "th": "จาก 7 ไป 6", "color": "#5a2d82"},
            {"from": "7", "to": "5", "he": "מ-7 ל-5 · הריון מתקדם", "th": "จาก 7 ไป 5", "color": "#6a3d9a"},
            {"from": "8", "to": "7", "he": "מ-8 ל-7 · עגלות הרות", "th": "จาก 8 ไป 7", "color": "#8a1f4b"},
            {"from": "9", "to": "8", "he": "מ-9 ל-8 · גיל 11.5 חודשים", "th": "จาก 9 ไป 8", "color": "#7a4b1f"},
            {"from": "10", "to": "9", "he": "מ-10 ל-9 · גיל 8 חודשים", "th": "จาก 10 ไป 9", "color": "#2b6b4f"},
            {"from": "12", "to": "10", "he": "מ-12 ל-10 · גיל 4–4.5 חודשים", "th": "จาก 12 ไป 10", "color": "#3d5a80"},
            {"from": "14", "to": "12", "he": "מ-14 ל-12 · גמילה (65–70 יום)", "th": "จาก 14 ไป 12", "color": "#6b4c9a"},
            {"from": "15", "to": "14", "he": "מ-15 ל-14 · מ-14 יום", "th": "จาก 15 ไป 14", "color": "#9a5b13"},
        ],
    },
}

# Avidan (155100) group code + label mapping (per RULES_HE.md)
AVIDAN_GROUP_MAP_CODE = {
    "1001": "1", "1": "1",
    "1002": "2", "2": "2",
    "1003": "3", "3": "3",
    "1004": "4", "4": "4",
    "1020": "חולות", "20": "חולות",
    "2005": "5", "5": "5",
    "2019": "5ב", "19": "5ב",
    "2006": "6", "3006": "6", "6": "6",
    "2022": "פיטום", "22": "פיטום",
    "3007": "7", "7": "7",
    "3008": "8", "8": "8",
    "3009": "9", "9": "9",
    "3010": "10", "10": "10",
    "3012": "12", "12": "12",
    "3014": "14", "14": "14",
    "3015": "15", "15": "15",
}
DRY_GROUP_CAP = 25


def _map_avidan_group(raw_group: Any) -> str:
    """Normalize Avidan group name/code using both label keywords and numeric codes."""
    s = str(raw_group or "").strip()
    if not s:
        return ""
    if "5 ב" in s or "5ב" in s or "2019" in s:
        return "5ב"
    if "הכנה" in s or "3006" in s or "2006" in s:
        return "6"
    if "יבשות 5" in s or "2005" in s:
        return "5"
    if "פיטום" in s or "2022" in s:
        return "פיטום"
    if "חולות" in s or "1020" in s:
        return "חולות"
    if "יונק" in s or "3015" in s:
        return "15"
    if "עגלות חלב" in s or "3014" in s:
        return "14"
    if "גמולות" in s or "3012" in s:
        return "12"
    if "צעירות" in s or "3010" in s:
        return "10"
    if "להזרעה" in s or "3008" in s:
        return "8"
    if "הרות" in s or "3007" in s:
        return "7"
    if "עגלות 9" in s or "3009" in s:
        return "9"
    nums = re.findall(r"\d+", s)
    for num in nums:
        if num in AVIDAN_GROUP_MAP_CODE:
            return AVIDAN_GROUP_MAP_CODE[num]
    return s

DRY_DIRECT_DIRS = [
    {"from": "6", "to": "5", "title": "מ-6 ל-5 · תיקון", "thai": "จาก 6 ไป 5", "color": "#8a4b1f"},
    {"from": "5", "to": "6", "title": "מ-5 ל-6 · 250 יום ומעלה", "thai": "จาก 5 ไป 6", "color": "#004d40"},
    {"from": "5ב", "to": "5", "title": "מ-5ב ל-5", "thai": "จาก 5B ไป 5", "color": "#1f5f8a"},
    {"from": "7", "to": "6", "title": "מ-7 ל-6 · הריון מתקדם", "thai": "จาก 7 ไป 6", "color": "#5a2d82"},
    {"from": "יבוש", "to": "5ב", "title": "מיבוש ל-5ב · יבוש", "thai": "จากรีดนมไป 5B", "color": "#8a4b1f"},
]

NO_CACHE_HDR = {"Cache-Control": "no-store, no-cache, must-revalidate"}


def _avidan_conn():
    """Return a connection exclusively to Avidan's isolated farm DB (155100)."""
    conn = resolve_farm_db_conn(AVIDAN_FARM_ID)
    _ensure_avidan_schema(conn)
    return conn


def _get_avidan_app_settings(app_key: str) -> dict[str, Any]:
    """Read live per-farm runtime settings for an Avidan app/report (instant AI customization)."""
    try:
        res = studio_get_app_settings(AVIDAN_FARM_ID, app_key)
        s = res.get("settings") if isinstance(res, dict) else None
        return s if isinstance(s, dict) else {}
    except Exception:
        return {}


def _setting_float(cfg: dict[str, Any], key: str, default: float, *, subkey: str = "thresholds") -> float:
    th = cfg.get(subkey) if isinstance(cfg.get(subkey), dict) else {}
    val = th.get(key) if key in th else cfg.get(key)
    num = _num_or_none(val)
    return default if num is None else float(num)


def _setting_int(cfg: dict[str, Any], key: str, default: int, *, subkey: str = "thresholds") -> int:
    th = cfg.get(subkey) if isinstance(cfg.get(subkey), dict) else {}
    val = th.get(key) if key in th else cfg.get(key)
    num = _int_or_none(val)
    return default if num is None else int(num)


def _ensure_avidan_schema(conn) -> None:
    global _SCHEMA_READY
    if _SCHEMA_READY:
        return
    with _SCHEMA_LOCK:
        if _SCHEMA_READY:
            return
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS avidan_calf_weighings (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    farm_id VARCHAR(20) NOT NULL DEFAULT '155100',
                    stage VARCHAR(20) NOT NULL,
                    weigh_date VARCHAR(10) NOT NULL,
                    weigh_time VARCHAR(10) DEFAULT '',
                    weight_kg DOUBLE PRECISION NOT NULL,
                    worker VARCHAR(80) DEFAULT '',
                    calf_number VARCHAR(32) DEFAULT '',
                    dam_number VARCHAR(32) DEFAULT '',
                    sex VARCHAR(8) DEFAULT '',
                    breed VARCHAR(16) DEFAULT '',
                    note TEXT DEFAULT '',
                    source VARCHAR(40) DEFAULT 'phone_form',
                    colostrum_dam VARCHAR(32) DEFAULT '',
                    colostrum_date VARCHAR(10) DEFAULT '',
                    colostrum_time VARCHAR(10) DEFAULT '',
                    colostrum_liters DOUBLE PRECISION,
                    colostrum_brix DOUBLE PRECISION,
                    colostrum_quality VARCHAR(40) DEFAULT '',
                    colostrum2_dam VARCHAR(32) DEFAULT '',
                    colostrum2_date VARCHAR(10) DEFAULT '',
                    colostrum2_time VARCHAR(10) DEFAULT '',
                    colostrum2_liters DOUBLE PRECISION,
                    colostrum2_brix DOUBLE PRECISION,
                    serum_brix DOUBLE PRECISION,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_av_cw_date ON avidan_calf_weighings (weigh_date DESC);
                CREATE INDEX IF NOT EXISTS idx_av_cw_calf ON avidan_calf_weighings (calf_number);

                CREATE TABLE IF NOT EXISTS avidan_calf_ref (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    farm_id VARCHAR(20) NOT NULL DEFAULT '155100',
                    calf_number VARCHAR(32) DEFAULT '',
                    dam_number VARCHAR(32) DEFAULT '',
                    gov_last3 VARCHAR(16) DEFAULT '',
                    calving_date VARCHAR(10) DEFAULT '',
                    calving_time VARCHAR(10) DEFAULT '',
                    dam_pregnancy_days INTEGER,
                    source_date VARCHAR(16) DEFAULT '',
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_av_cref_calf ON avidan_calf_ref (calf_number);
                CREATE INDEX IF NOT EXISTS idx_av_cref_dam ON avidan_calf_ref (dam_number);

                CREATE TABLE IF NOT EXISTS avidan_calf_dam_link (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    farm_id VARCHAR(20) NOT NULL DEFAULT '155100',
                    dam_number VARCHAR(32) DEFAULT '',
                    calving_date VARCHAR(10) DEFAULT '',
                    calf_number VARCHAR(32) DEFAULT '',
                    calf_sex VARCHAR(16) DEFAULT '',
                    calf2_number VARCHAR(32) DEFAULT '',
                    calf2_sex VARCHAR(16) DEFAULT '',
                    source_file TEXT DEFAULT '',
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_av_cdl_dam ON avidan_calf_dam_link (dam_number);

                CREATE TABLE IF NOT EXISTS avidan_colostrum_log (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    farm_id VARCHAR(20) NOT NULL DEFAULT '155100',
                    log_date VARCHAR(10) NOT NULL,
                    milking_session VARCHAR(16) NOT NULL DEFAULT 'morning',
                    cow_count INTEGER NOT NULL DEFAULT 1,
                    cow_number TEXT NOT NULL DEFAULT '',
                    quantity_liters DOUBLE PRECISION NOT NULL,
                    quality_brix DOUBLE PRECISION,
                    worker VARCHAR(80) DEFAULT '',
                    notes TEXT DEFAULT '',
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_av_col_date ON avidan_colostrum_log (log_date DESC);

                CREATE TABLE IF NOT EXISTS avidan_group_move_tasks (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    farm_id VARCHAR(20) NOT NULL DEFAULT '155100',
                    batch_id VARCHAR(64) NOT NULL,
                    cow_number VARCHAR(32) NOT NULL,
                    from_group VARCHAR(32) NOT NULL,
                    to_group VARCHAR(32) NOT NULL,
                    detail TEXT DEFAULT '',
                    detail2 TEXT DEFAULT '',
                    rule TEXT DEFAULT '',
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    done BOOLEAN NOT NULL DEFAULT FALSE,
                    done_at VARCHAR(40) DEFAULT '',
                    section_closed BOOLEAN NOT NULL DEFAULT FALSE,
                    worker VARCHAR(80) DEFAULT '',
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_av_gmt_batch ON avidan_group_move_tasks (batch_id, sort_order);

                CREATE TABLE IF NOT EXISTS avidan_dry_move_tasks (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    farm_id VARCHAR(20) NOT NULL DEFAULT '155100',
                    batch_id VARCHAR(64) NOT NULL,
                    cow_number VARCHAR(32) NOT NULL,
                    from_group VARCHAR(32) NOT NULL,
                    to_group VARCHAR(32) NOT NULL,
                    from_afi VARCHAR(32) DEFAULT '',
                    to_afi VARCHAR(32) DEFAULT '',
                    days_pregnant INTEGER,
                    lactation INTEGER,
                    due_date VARCHAR(20) DEFAULT '',
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    done BOOLEAN NOT NULL DEFAULT FALSE,
                    done_at VARCHAR(40) DEFAULT '',
                    section_closed BOOLEAN NOT NULL DEFAULT FALSE,
                    worker VARCHAR(80) DEFAULT '',
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_av_dmt_batch ON avidan_dry_move_tasks (batch_id, sort_order);

                CREATE TABLE IF NOT EXISTS avidan_entry_access (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    farm_id VARCHAR(20) NOT NULL DEFAULT '155100',
                    kind VARCHAR(20) NOT NULL DEFAULT 'worker',
                    name VARCHAR(80) NOT NULL DEFAULT '',
                    token VARCHAR(40) NOT NULL DEFAULT '',
                    active BOOLEAN NOT NULL DEFAULT TRUE,
                    note TEXT DEFAULT '',
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_av_ea_tok ON avidan_entry_access (token);

                CREATE TABLE IF NOT EXISTS avidan_pending_serum (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    farm_id VARCHAR(20) NOT NULL DEFAULT '155100',
                    calf_number VARCHAR(32) NOT NULL,
                    serum_brix DOUBLE PRECISION NOT NULL,
                    sample_date VARCHAR(16) DEFAULT '',
                    birth_date VARCHAR(16) DEFAULT '',
                    sex VARCHAR(16) DEFAULT '',
                    applied BOOLEAN NOT NULL DEFAULT FALSE,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_av_ps_calf ON avidan_pending_serum (calf_number, applied);

                CREATE TABLE IF NOT EXISTS avidan_farm_outbox (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    text TEXT NOT NULL,
                    kind VARCHAR(40) DEFAULT '',
                    status VARCHAR(20) NOT NULL DEFAULT 'pending',
                    created_by_label VARCHAR(80) DEFAULT '',
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS avidan_collar_tasks (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    farm_id VARCHAR(20) NOT NULL DEFAULT '155100',
                    source_id VARCHAR(80) DEFAULT '',
                    batch_id VARCHAR(64) DEFAULT '',
                    cow_number VARCHAR(32) DEFAULT '',
                    kind VARCHAR(40) DEFAULT '',
                    age_months DOUBLE PRECISION,
                    current_tag VARCHAR(40) DEFAULT '',
                    gov_last3 VARCHAR(16) DEFAULT '',
                    tag_full VARCHAR(40) DEFAULT '',
                    tag_suffix VARCHAR(16) DEFAULT '',
                    detail TEXT DEFAULT '',
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    done BOOLEAN NOT NULL DEFAULT FALSE,
                    done_at VARCHAR(40) DEFAULT '',
                    worker VARCHAR(80) DEFAULT '',
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_av_ct_batch ON avidan_collar_tasks (batch_id, sort_order);
                CREATE INDEX IF NOT EXISTS idx_av_ct_src ON avidan_collar_tasks (source_id);

                CREATE TABLE IF NOT EXISTS avidan_worker_tasks (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    farm_id VARCHAR(20) NOT NULL DEFAULT '155100',
                    source_id VARCHAR(80) DEFAULT '',
                    title_he TEXT DEFAULT '',
                    title_th TEXT DEFAULT '',
                    detail_he TEXT DEFAULT '',
                    detail_th TEXT DEFAULT '',
                    notes TEXT DEFAULT '',
                    notes_th TEXT DEFAULT '',
                    assigned_to VARCHAR(80) DEFAULT '',
                    created_by_label VARCHAR(80) DEFAULT '',
                    due_date VARCHAR(20) DEFAULT '',
                    source VARCHAR(40) DEFAULT '',
                    status VARCHAR(32) DEFAULT '',
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    done BOOLEAN NOT NULL DEFAULT FALSE,
                    done_at VARCHAR(40) DEFAULT '',
                    done_by VARCHAR(80) DEFAULT '',
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_av_wt_src ON avidan_worker_tasks (source_id);
                """
            )
        conn.commit()
        _SCHEMA_READY = True


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _esc(val: Any) -> str:
    return html.escape("" if val is None else str(val), quote=True)


def _cow_link(tag: Any) -> str:
    t = str(tag or "").strip()
    if not t or t == "—":
        return "—"
    return f'<a href="/app/cowcard/?farm={AVIDAN_FARM_ID}&tag={quote(t)}" target="_blank" style="color:inherit;text-decoration:underline;text-underline-offset:2px">{_esc(t)}</a>'


def _il_today() -> str:
    return datetime.now(IL_TZ).strftime("%Y-%m-%d")


def _il_now_short() -> str:
    return datetime.now(IL_TZ).strftime("%d/%m %H:%M")


def _num_or_none(val: Any, decimals: int = 1) -> float | None:
    if val is None or str(val).strip() == "":
        return None
    try:
        n = float(str(val).strip().replace(",", "."))
        return round(n, decimals)
    except Exception:
        return None


def _int_or_none(val: Any) -> int | None:
    if val is None or str(val).strip() == "":
        return None
    try:
        return int(float(str(val).strip()))
    except Exception:
        return None


def _clean_str(val: Any, max_len: int) -> str:
    if val is None:
        return ""
    return str(val).strip()[:max_len]


def _dm_full(d: Any) -> str:
    s = str(d or "")[:10]
    if len(s) < 10 or "-" not in s:
        return ""
    parts = s.split("-")
    if len(parts) != 3:
        return ""
    y, m, dd = parts
    cur_y = _il_today()[:4]
    return f"{dd}/{m}" if y == cur_y else f"{dd}/{m}/{y[2:]}"


def _dm_short(d: Any) -> str:
    s = str(d or "")[:10]
    if len(s) < 10 or "-" not in s:
        return ""
    parts = s.split("-")
    return f"{parts[2]}/{parts[1]}" if len(parts) == 3 else ""


def _days_between(a: Any, b: Any) -> int | None:
    sa = str(a or "")[:10]
    sb = str(b or "")[:10]
    if len(sa) < 10 or len(sb) < 10:
        return None
    try:
        d1 = date.fromisoformat(sa)
        d2 = date.fromisoformat(sb)
        return (d2 - d1).days
    except Exception:
        return None


def _delay_text(calving_time: Any, feed_time: Any) -> str:
    ct = str(calving_time or "").strip()
    ft = str(feed_time or "").strip()
    if not ct or not ft or ":" not in ct or ":" not in ft:
        return ""
    try:
        h1, m1 = [int(x) for x in ct.split(":")[:2]]
        h2, m2 = [int(x) for x in ft.split(":")[:2]]
        diff = (h2 * 60 + m2) - (h1 * 60 + m1)
        if diff < 0:
            diff += 1440
        return f"{diff // 60}:{diff % 60:02d}"
    except Exception:
        return ""


def _parse_cows(raw: str) -> list[str]:
    parts = re.findall(r"\d+", raw or "")
    out: list[str] = []
    for p in parts:
        n = re.sub(r"^0+(?=\d)", "", p)
        if len(n) >= 2 and n not in out:
            out.append(n)
    return out[:12]


def _per_cow(qty: float, count: int) -> float:
    if not count or count < 1:
        return round(qty, 1)
    return round(qty / count, 1)


def _r1(val: float) -> str:
    v = round(val, 1)
    return str(int(v)) if v == int(v) else str(v)


def _batch_date_str(batch: str) -> str:
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", batch or "")
    return f"{m.group(3)}/{m.group(2)}/{m.group(1)}" if m else ""


def _cookie_val(request: Request, name: str) -> str:
    raw = request.cookies.get(name) or ""
    try:
        return unquote(raw).strip()
    except Exception:
        return raw.strip()


def _get_token(request: Request) -> str:
    return (request.query_params.get("k") or _cookie_val(request, "bkK") or "").strip()


def _access_state(conn, request: Request) -> dict[str, Any]:
    """Evaluate worker token / lock status from avidan_entry_access + BakAI-II session."""
    tok = _get_token(request)
    rows: list[dict[str, Any]] = []
    with conn.cursor() as cur:
        cur.execute("SELECT id, kind, name, token, active, note FROM avidan_entry_access ORDER BY created_at DESC LIMIT 200")
        rows = [dict(r) for r in cur.fetchall()]
    locked = any(r.get("kind") == "lock" and r.get("active") for r in rows)
    worker_name = ""
    if tok:
        for r in rows:
            if r.get("kind") in ("worker", "admin") and r.get("active") and str(r.get("token") or "") == tok:
                worker_name = str(r.get("name") or "").strip()
                break

    try:
        session_user = get_current_user(request)
    except Exception:
        session_user = None
    has_bakai_access = bool(
        session_user
        and (
            session_user.get("role") == "super_admin"
            or (session_user.get("farm_id") == AVIDAN_FARM_ID and session_user.get("role") in ("farm_admin", "farm_worker"))
        )
    )
    if not worker_name and session_user and has_bakai_access:
        worker_name = str(session_user.get("label") or "").strip()

    blocked = locked and (not worker_name) and (not has_bakai_access)
    return {
        "token": tok,
        "worker": worker_name,
        "locked": locked,
        "blocked": blocked,
        "has_bakai_access": has_bakai_access,
        "rows": rows,
    }


def _set_token_cookie(resp: Response, tok: str) -> Response:
    if tok:
        resp.set_cookie("bkK", quote(tok), path="/", max_age=31536000, samesite="lax")
    return resp


def _deny_page(edit_mode: bool = False) -> HTMLResponse:
    title = "אין הרשאה לשינוי נתונים · ไม่มีสิทธิ์แก้ไข" if edit_mode else "אין הרשאה להזנת נתונים · ไม่มีสิทธิ์บันทึก"
    body = (
        f'<!DOCTYPE html><html lang="he" dir="rtl"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{_esc(title)}</title></head>'
        f'<body style="margin:0;font-family:-apple-system,Arial,sans-serif;background:#f2f5f3;padding:28px 16px;text-align:center">'
        f'<div style="max-width:480px;margin:0 auto;background:#fff;border:1px solid #f0c9c6;border-radius:16px;padding:26px 18px">'
        f'<h1 style="font-size:21px;color:#b3261e;margin:0 0 8px">{_esc(title)}</h1>'
        f'<p style="font-size:16px;line-height:1.6">הדף הזה פתוח רק למי שקיבל קישור אישי מיובל או התחבר לפורטל בקאי-2.<br>'
        f'หน้านี้เปิดให้เฉพาะผู้ที่ได้รับลิงก์ส่วนตัว</p></div></body></html>'
    )
    return HTMLResponse(body, status_code=403, headers=NO_CACHE_HDR)


def _load_refs_and_links(conn) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Load CalfRef and CalfDamLink rows, automatically enriched from Avidan's native NOA animals table."""
    refs: list[dict[str, Any]] = []
    links: list[dict[str, Any]] = []
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM avidan_calf_ref ORDER BY calving_date DESC, calf_number DESC LIMIT 2000")
        refs = [dict(r) for r in cur.fetchall()]
        cur.execute("SELECT * FROM avidan_calf_dam_link ORDER BY calving_date DESC LIMIT 1000")
        links = [dict(r) for r in cur.fetchall()]

        # Native BakAI-II enrichment from NOA animals (adds gov_last3 + birth_date for calves not yet in avidan_calf_ref)
        known_calves = {str(r.get("calf_number") or "").strip() for r in refs if r.get("calf_number")}
        try:
            cur.execute(
                """
                SELECT farm_tag, gov_id, birth_date, dam_gov_id
                FROM animals
                WHERE birth_date IS NOT NULL
                ORDER BY birth_date DESC
                LIMIT 1500
                """
            )
            for a in cur.fetchall():
                ctag = str(a.get("farm_tag") or "").strip()
                if not ctag or ctag in known_calves:
                    continue
                gov = str(a.get("gov_id") or "").strip()
                bdt = str(a.get("birth_date") or "")[:10]
                refs.append(
                    {
                        "calf_number": ctag,
                        "dam_number": "",
                        "gov_last3": gov[-3:] if len(gov) >= 3 else gov,
                        "calving_date": bdt,
                        "calving_time": "",
                        "dam_pregnancy_days": None,
                        "source_date": "noa_animals",
                    }
                )
        except Exception:
            conn.rollback()
    return refs, links


def _require_avidan_admin(request: Request, x_api_key: str | None = None) -> None:
    if is_trusted_local_or_agent_request(request, x_api_key, AVIDAN_FARM_ID):
        return
    user = require_farm_access(request, AVIDAN_FARM_ID, allow_viewer=False, allow_worker=False)
    if user.get("role") not in ("super_admin", "farm_admin"):
        raise HTTPException(status_code=403, detail="Admin access required for farm 155100")


# ---------------------------------------------------------------------------
# 0. Avidan Apps Hub (/app/avidan/)
# ---------------------------------------------------------------------------

@router.get("/app/avidan", response_class=HTMLResponse)
@router.get("/app/avidan/", response_class=HTMLResponse)
def avidan_hub(request: Request):
    tok = _get_token(request)
    tok_q = f"?k={quote(tok)}" if tok else ""
    tok_amp = f"&k={quote(tok)}" if tok else ""
    custom_cards = ""
    try:
        from backend.farm_studio_api import studio_list_apps
        capps = studio_list_apps(AVIDAN_FARM_ID, published_only=True)
        if capps:
            cards_html = "".join(
                f'<a class="card" href="{_esc(a["url"])}{_esc(tok_q)}"><div><div class="t">{_esc(a.get("icon_emoji") or "📊")} {_esc(a["title"])}</div><div class="d">{_esc(a.get("subtitle") or "דף מותאם שנבנה בסטודיו אבידן")}</div></div><span class="arr">←</span></a>'
                for a in capps
            )
            custom_cards = f'<div class="sec">דשבורדים ודפים מותאמים (נבנו בסטודיו) · แดชบอร์ดส่วนตัว</div><div class="grid">{cards_html}</div>'
    except Exception:
        custom_cards = ""
    body = f"""<!DOCTYPE html>
<html lang="he" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<meta name="theme-color" content="#12362c">
<title>BakAI-II | אפליקציות רפת אבידן 155100</title>
<style>
*{{box-sizing:border-box}}
body{{margin:0;font-family:-apple-system,"Segoe UI",Rubik,Arial,sans-serif;background:#f2f5f3;color:#12211c}}
.wrap{{max-width:600px;margin:0 auto;padding:18px 14px 48px}}
h1{{font-size:24px;margin:0 0 4px;color:#12362c}}
.sub{{font-size:14px;color:#4a6b5c;margin-bottom:16px}}
.sec{{font-size:14px;font-weight:800;color:#2f6f57;margin:18px 2px 8px}}
.grid{{display:grid;gap:10px}}
a.card{{display:flex;justify-content:space-between;align-items:center;gap:12px;text-decoration:none;background:#fff;border:2px solid #dfe8e3;border-radius:14px;padding:15px 16px;color:#12211c}}
a.card:hover{{border-color:#1d5c47;background:#f8fcf9}}
a.studio-card{{background:linear-gradient(135deg,#eff6ff,#ecfdf5);border-color:#93c5fd}}
.t{{font-size:18px;font-weight:800}}.th{{font-size:14px;color:#2f6f57;font-weight:700;margin-top:2px}}
.d{{font-size:12.5px;color:#5c6b78;margin-top:3px}}
.arr{{font-size:22px;font-weight:900;color:#1d5c47}}
.top-links{{display:flex;gap:8px;margin-top:18px}}
.top-links a{{flex:1;text-align:center;text-decoration:none;padding:13px;border-radius:12px;font-size:15px;font-weight:800}}
.portal{{background:#12362c;color:#fff}}
.admin{{background:#eef3f0;color:#12362c;border:1px solid #cfdcd5}}
</style></head><body><div class="wrap">
<h1>אפליקציות שטח · רפת אבידן</h1>
<div class="sub">BakAI-II · {AVIDAN_FARM_LABEL} · ฟาร์ม 155100</div>

<div class="grid" style="margin-bottom:6px">
  <a class="card studio-card" href="/app/avidan/studio/"><div><div class="t">🎨 סטודיו בונה טפסים, דוחות ודשבורדים (צ׳אט יובל)</div><div class="d">איחוד דוחות וטפסים לדף פתיחה אחד, בניית דשבורד עובדים ויצירת טפסים בשיחה</div></div><span class="arr">←</span></a>
</div>

{custom_cards}

<div class="sec">שקילת עגלות ותמ״י · ชั่งน้ำหนักลูกวัว</div>
<div class="grid">
  <a class="card" href="/app/avidan/calf-form{tok_q}"><div><div class="t">שקילת עגלות — טופס שטח</div><div class="th">ฟอร์มชั่งน้ำหนักลูกวัว (แรกเกิด / ย้ายคอก / หย่านม)</div><div class="d">לידה, מעבר מכלוב, גמילה, קולוסטרום 1+2 וסרום</div></div><span class="arr">←</span></a>
  <a class="card" href="/app/avidan/calf-view{tok_q}"><div><div class="t">שקילת עגלות — דוח ועריכה</div><div class="th">รายงานการชั่งน้ำหนัก · แก้ไข</div><div class="d">גיל בימים, מס׳ ממשלתי, ימי הריון אם, סרום ומשך מהמלטה</div></div><span class="arr">←</span></a>
  <a class="card" href="/app/avidan/calf-adg{tok_q}"><div><div class="t">דוח תמ״י עגלות (ADG)</div><div class="th">รายงานอัตราการเจริญเติบโตต่อวัน</div><div class="d">תוספת משקל יומית מול לידה עם דגל אדום מתחת ל-750 ג׳</div></div><span class="arr">←</span></a>
</div>

<div class="sec">קולוסטרום מאמהות · นมน้ำเหลือง</div>
<div class="grid">
  <a class="card" href="/app/avidan/colostrum-form{tok_q}"><div><div class="t">קולוסטרום — טופס רישום</div><div class="th">บันทึกนมน้ำเหลืองจากแม่</div><div class="d">בוקר/ערב, פרה בודדת או תערובת, ליטרים ובריקס (≥23%)</div></div><span class="arr">←</span></a>
  <a class="card" href="/app/avidan/colostrum-report{tok_q}"><div><div class="t">קולוסטרום — דוח גרפי</div><div class="th">รายงานสรุปนมน้ำเหลือง</div><div class="d">4 מדדי KPI, גרפי כמות ובריקס, בוקר מול ערב ומסקנות</div></div><span class="arr">←</span></a>
</div>

<div class="sec">העברות קבוצות · ย้ายคอก</div>
<div class="grid">
  <a class="card" href="/app/avidan/move-forms?kind=calf{tok_amp}"><div><div class="t">העברות קבוצות — טופס מאוחד (עגלות ויבשות)</div><div class="th">ย้ายลูกวัวและแม่โคแห้ง</div><div class="d">סימון ביצוע לפי סעיף, סגירת קבוצה ודיווח ליובל</div></div><span class="arr">←</span></a>
  <a class="card" href="/app/avidan/dry-move-form{tok_q}"><div><div class="t">העברות יבשות</div><div class="th">ย้ายแม่โคแห้งนม</div><div class="d">העברות בין קבוצות יבשות (5, 5ב, 6, 7) ודיווח סיום</div></div><span class="arr">←</span></a>
</div>

<div class="top-links">
  <a class="portal" href="/?farm=155100">חזרה לפורטל אבידן</a>
  <a class="admin" href="/app/avidan/admin">ניהול, טוקנים וייבוא</a>
</div>
</div></body></html>"""
    return _set_token_cookie(HTMLResponse(body, headers=NO_CACHE_HDR), tok)


# ---------------------------------------------------------------------------
# 1. Calf Weighing Form (/app/avidan/calf-form)
# ---------------------------------------------------------------------------

CALF_FORM_HTML = """<!DOCTYPE html>
<html lang="he" dir="rtl"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="theme-color" content="#12362c">
<title>שקילת עגלות · ชั่งน้ำหนักลูกวัว</title>
<style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;font-family:-apple-system,"Segoe UI",Rubik,Arial,sans-serif;background:#f2f5f3;color:#12211c}
.wrap{max-width:520px;margin:0 auto;padding:16px 14px 120px}
h1{font-size:25px;margin:0 0 3px}
.sub{font-size:16px;color:#5c6b78;margin-bottom:14px}
.who{display:flex;justify-content:space-between;align-items:center;gap:8px;background:#fff;border:1px solid #dfe8e3;border-radius:12px;padding:12px 14px;margin-bottom:14px;font-size:16px}
.who button{border:none;background:#eef3f0;color:#12362c;border-radius:8px;padding:8px 12px;font-weight:700;font-family:inherit;font-size:15px}
.pick{display:grid;gap:12px}
.pick a{display:block;text-decoration:none;background:#fff;border:2px solid #dfe8e3;border-radius:16px;padding:18px 16px;color:#12211c}
.pick a .n{font-size:20px;font-weight:800;display:flex;justify-content:space-between;align-items:baseline;gap:8px}
.pick a .th{font-size:20px;font-weight:700;color:#3f4f5a}
.card{background:#fff;border:1px solid #dfe8e3;border-radius:14px;padding:14px;margin-bottom:12px}
.lbl{font-size:16px;font-weight:700;color:#12362c;margin-bottom:7px;display:flex;justify-content:space-between;gap:8px}
.lbl .th{font-size:16px;font-weight:700;color:#3f4f5a}
input[type=text],input[type=number],input[type=date],input[type=time]{width:100%;font-size:21px;padding:14px 12px;border:2px solid #cfdcd5;border-radius:11px;background:#fff;font-family:inherit}
input[type=time]{font-size:26px;font-weight:800;padding:18px 14px;min-height:62px;text-align:center;letter-spacing:1px}
input:focus{outline:none;border-color:#1d5c47}
.sex{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.sex label{display:block;cursor:pointer;position:relative}
.sex input{position:absolute;opacity:0;width:0;height:0}
.sex span{display:block;text-align:center;padding:16px;font-size:20px;font-weight:700;border:2px solid #cfdcd5;border-radius:12px;background:#fff;color:#12362c}
.sex input:checked+span{background:#1d5c47;border-color:#1d5c47;color:#fff}
.go{margin-top:14px}
.go button{width:100%;padding:19px;font-size:22px;font-weight:800;border:none;border-radius:14px;background:#1d5c47;color:#fff;font-family:inherit}
.req{color:#b3261e;font-weight:800}
.hint{font-size:15px;color:#6b7a86;margin-top:6px;line-height:1.5}
.back{display:inline-block;margin-bottom:12px;font-size:16px;color:#1d5c47;text-decoration:none;font-weight:700}
.today{margin-top:18px}
.today h2{font-size:16px;margin:0 0 8px}
.today table{width:100%;border-collapse:collapse;background:#fff;border:1px solid #dfe8e3;border-radius:12px;overflow:hidden;font-size:14px}
.today th{background:#eef3f0;font-size:12.5px;padding:7px 5px;text-align:right}
.today td{padding:7px 5px;border-top:1px solid #eef3f0;text-align:center}
.today td.s{text-align:right;font-size:13px;color:#5c6b78}
.today button.del{border:none;background:#fdeceb;color:#b3261e;font-weight:800;border-radius:8px;padding:7px 10px;font-size:15px;font-family:inherit}
.ver{text-align:center;font-size:12px;color:#9aa8a2;margin-top:20px}
section{display:none}
body:not([data-route]) #landing{display:block}
body[data-route] #landing{display:none}
body[data-route="birth"] #f-birth,body[data-route="pen_move"] #f-move,body[data-route="weaning"] #f-wean{display:block}
</style></head><body>
<div class="wrap">

<section id="landing">
  <a class="back" href="/app/avidan/">→ כל אפליקציות אבידן · เมนูหลัก</a>
  <h1>שקילת עגלות · ชั่งน้ำหนักลูกวัว</h1>
  <div class="sub">רפת אבידן 155100 · ฟาร์ม 155100</div>
  <form method="post" action="/app/avidan/calf-form?setname=1" class="who">
    <input type="text" name="worker_name" value="__WORKER__" placeholder="שם העובד · ชื่อพนักงาน" style="flex:1;min-width:0;font-size:18px;padding:11px 10px;border:2px solid #cfdcd5;border-radius:10px;font-family:inherit">
    <button type="submit">שמור שם · บันทึก</button>
  </form>
  <div class="pick">
    <a href="?f=birth"><div class="n"><span>1 · עגלה חדשה</span><span class="th">ลูกวัวแรกเกิด</span></div></a>
    <a href="?f=move"><div class="n"><span>2 · מעבר לקבוצה</span><span class="th">ย้ายคอก</span></div></a>
    <a href="?f=wean"><div class="n"><span>3 · גמילה</span><span class="th">หย่านม</span></div></a>
  </div>
  <div class="today" id="today"></div>
  <a href="/app/avidan/calf-view" style="display:block;text-align:center;text-decoration:none;padding:15px;border-radius:12px;background:#12362c;color:#fff;font-size:18px;font-weight:800;margin-top:14px">דוח השקילות · ดูรายงานการชั่ง</a>
  <a href="/app/avidan/calf-edit" style="display:block;text-align:center;text-decoration:none;padding:15px;border-radius:12px;background:#12362c;color:#fff;font-size:18px;font-weight:800;margin-top:10px">עריכה ותיקון שקילה · แก้ไขข้อมูล</a>
  <a href="/app/avidan/calf-adg" style="display:block;text-align:center;text-decoration:none;padding:14px;border-radius:12px;background:#eef3f0;color:#12362c;font-size:16px;font-weight:800;margin-top:10px">דוח תמ״י עגלות · รายงาน ADG</a>
  <div class="ver">BakAI-II · רפת אבידן 155100</div>
</section>

<section id="f-birth"><form method="post" action="/app/avidan/calf-form"><input type="hidden" name="stage" value="birth">
  <a class="back" href="/app/avidan/calf-form">→ חזרה · กลับ</a>
  <h1>עגלה חדשה</h1><div class="sub">ลูกวัวแรกเกิด · רפת אבידן 155100</div>
  <div class="card"><div class="lbl"><span>שם העובד</span><span class="th">ชื่อพนักงาน</span></div><input type="text" name="worker" value="__WORKER__" placeholder="שם · ชื่อ"></div>
  <div class="card"><div class="lbl"><span>תאריך הלידה <span class="req">*</span></span><span class="th">วันที่</span></div><input type="date" name="weigh_date" value="__TODAY__" required></div>
  <div class="card"><div class="lbl"><span>שעת שקילה</span><span class="th">เวลาชั่ง</span></div><input type="time" name="weigh_time" value=""></div>
  <div class="card"><div class="lbl"><span>מספר האם <span class="req">*</span></span><span class="th">หมายเลขแม่</span></div><input type="text" name="dam_number" inputmode="numeric" placeholder="—" required><div class="hint">לעגלה חדשה אין עדיין מספר, מזהים לפי האם · แรกเกิด ใช้หมายเลขแม่</div></div>
  <div class="card"><div class="lbl"><span>מספר עגלה (אם כבר הוצמד תג)</span><span class="th">หมายเลขลูกวัว</span></div><input type="text" name="calf_number" inputmode="numeric" placeholder="—"></div>
  <div class="card"><div class="lbl"><span>מין העגלה</span><span class="th">เพศ</span></div><div class="sex"><label><input type="radio" name="sex" value="F"><span>♀ נקבה · เมีย</span></label><label><input type="radio" name="sex" value="M"><span>♂ זכר · ผู้</span></label></div></div>
  <div class="card"><div class="lbl"><span>גזע</span><span class="th">สายพันธุ์</span></div><div class="sex"><label><input type="radio" name="breed" value="dairy"><span>חלב · นม</span></label><label><input type="radio" name="breed" value="beef"><span>בשר · เนื้อ</span></label></div><div class="hint">גזע חלב = הולשטיין · สายพันธุ์นม = โฮลสไตน์</div></div>
  <div class="card"><div class="lbl"><span>משקל בק"ג <span class="req">*</span></span><span class="th">น้ำหนัก กก.</span></div><input type="number" name="weight_kg" inputmode="decimal" step="0.1" placeholder="0.0" required></div>
  <div class="card">
    <div class="lbl"><span>קולוסטרום מנה 1</span><span class="th">นมน้ำเหลือง มื้อที่ 1</span></div>
    <input type="text" name="colostrum_dam" inputmode="numeric" placeholder="מספר פרה תורמת · หมายเลขแม่ผู้ให้">
    <div class="lbl" style="margin-top:12px"><span>בריקס החלב %</span><span class="th">บริกซ์นม %</span></div>
    <input type="number" name="colostrum_brix" inputmode="decimal" step="0.1" placeholder="%">
    <div class="lbl" style="margin-top:12px"><span>תאריך אריזת הקולוסטרום · מנה 1</span><span class="th">วันที่บรรจุนมน้ำเหลือง · มื้อที่ 1</span></div>
    <input type="date" name="colostrum_date" value="__TODAY__">
    <div class="lbl" style="margin-top:12px"><span>שעת האכלה · מנה 1</span><span class="th">เวลากินนม · มื้อที่ 1</span></div>
    <input type="time" name="colostrum_time" value="">
    <div class="lbl" style="margin-top:12px"><span>כמות</span><span class="th">ปริมาณ</span></div>
    <div class="sex">
      <label><input type="radio" name="colostrum_liters" value="2"><span>2 ליטר · 2 ลิตร</span></label>
      <label><input type="radio" name="colostrum_liters" value="3"><span>3 ליטר · 3 ลิตร</span></label>
    </div>
  </div>
  <div class="card">
    <div class="lbl"><span>קולוסטרום מנה 2</span><span class="th">นมน้ำเหลือง มื้อที่ 2</span></div>
    <input type="text" name="colostrum2_dam" inputmode="numeric" placeholder="מספר פרה תורמת · หมายเลขแม่ผู้ให้">
    <div class="lbl" style="margin-top:12px"><span>בריקס החלב %</span><span class="th">บริกซ์นม %</span></div>
    <input type="number" name="colostrum2_brix" inputmode="decimal" step="0.1" placeholder="%">
    <div class="lbl" style="margin-top:12px"><span>כמות</span><span class="th">ปริมาณ</span></div>
    <div class="sex">
      <label><input type="radio" name="colostrum2_liters" value="2"><span>2 ליטר · 2 ลิตร</span></label>
      <label><input type="radio" name="colostrum2_liters" value="3"><span>3 ליטר · 3 ลิตร</span></label>
    </div>
    <div class="hint">23% ומעלה = תקין · 23% ขึ้นไป = ดี</div>
    <div class="lbl" style="margin-top:12px"><span>תאריך אריזת הקולוסטרום · מנה 2</span><span class="th">วันที่บรรจุนมน้ำเหลือง · มื้อที่ 2</span></div>
    <input type="date" name="colostrum2_date" value="">
    <div class="lbl" style="margin-top:12px"><span>שעת האכלה · מנה 2</span><span class="th">เวลากินนม · มื้อที่ 2</span></div>
    <input type="time" name="colostrum2_time" value="">
  </div>
  <div class="card">
    <div class="lbl"><span>סרום נוגדנים בדם העגלה · בריקס %</span><span class="th">ภูมิคุ้มกันในเลือด · บริกซ์ %</span></div>
    <input type="number" name="serum_brix" inputmode="decimal" step="0.1" placeholder="%">
    <div class="hint">5.7% ומעלה = ספיגה טובה של הקולוסטרום · 5.7% ขึ้นไป = ดูดซึมดี</div>
  </div>
  <div class="card"><div class="lbl"><span>הערות</span><span class="th">หมายเหตุ</span></div><input type="text" name="note" placeholder="—"></div>
  <div class="go"><button type="submit">שמור · บันทึก</button></div>
</form></section>

<section id="f-move"><form method="post" action="/app/avidan/calf-form"><input type="hidden" name="stage" value="pen_move">
  <a class="back" href="/app/avidan/calf-form">→ חזרה · กลับ</a>
  <h1>מעבר לקבוצה</h1><div class="sub">ย้ายคอก · רפת אבידן 155100</div>
  <div class="card"><div class="lbl"><span>שם העובד</span><span class="th">ชื่อพนักงาน</span></div><input type="text" name="worker" value="__WORKER__" placeholder="שם · ชื่อ"></div>
  <div class="card"><div class="lbl"><span>תאריך <span class="req">*</span></span><span class="th">วันที่</span></div><input type="date" name="weigh_date" value="__TODAY__" required></div>
  <div class="card"><div class="lbl"><span>שעת שקילה</span><span class="th">เวลาชั่ง</span></div><input type="time" name="weigh_time" value=""></div>
  <div class="card"><div class="lbl"><span>מספר העגלה <span class="req">*</span></span><span class="th">หมายเลขลูกวัว</span></div><input type="text" name="calf_number" inputmode="numeric" placeholder="—" required></div>
  <div class="card"><div class="lbl"><span>משקל בק"ג <span class="req">*</span></span><span class="th">น้ำหนัก กก.</span></div><input type="number" name="weight_kg" inputmode="decimal" step="0.1" placeholder="0.0" required></div>
  <div class="card"><div class="lbl"><span>הערות</span><span class="th">หมายเหตุ</span></div><input type="text" name="note" placeholder="—"></div>
  <div class="go"><button type="submit">שמור · บันทึก</button></div>
</form></section>

<section id="f-wean"><form method="post" action="/app/avidan/calf-form"><input type="hidden" name="stage" value="weaning">
  <a class="back" href="/app/avidan/calf-form">→ חזרה · กลับ</a>
  <h1>גמילה</h1><div class="sub">หย่านม · רפת אבידן 155100</div>
  <div class="card"><div class="lbl"><span>שם העובד</span><span class="th">ชื่อพนักงาน</span></div><input type="text" name="worker" value="__WORKER__" placeholder="שם · ชื่อ"></div>
  <div class="card"><div class="lbl"><span>תאריך <span class="req">*</span></span><span class="th">วันที่</span></div><input type="date" name="weigh_date" value="__TODAY__" required></div>
  <div class="card"><div class="lbl"><span>שעת שקילה</span><span class="th">เวลาชั่ง</span></div><input type="time" name="weigh_time" value=""></div>
  <div class="card"><div class="lbl"><span>מספר העגלה <span class="req">*</span></span><span class="th">หมายเลขลูกวัว</span></div><input type="text" name="calf_number" inputmode="numeric" placeholder="—" required></div>
  <div class="card"><div class="lbl"><span>משקל בק"ג <span class="req">*</span></span><span class="th">น้ำหนัก กก.</span></div><input type="number" name="weight_kg" inputmode="decimal" step="0.1" placeholder="0.0" required></div>
  <div class="card"><div class="lbl"><span>הערות</span><span class="th">หมายเหตุ</span></div><input type="text" name="note" placeholder="—"></div>
  <div class="go"><button type="submit">שמור · บันทึก</button></div>
</form></section>

</div>
<script>
(function(){
try{
var API=location.pathname;
function $(i){return document.getElementById(i)}
function esc(x){return String(x==null?'':x).replace(/[&<>"]/g,function(c){return({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'})[c]})}
var HN={birth:'עגלה חדשה',pen_move:'מעבר לקבוצה',weaning:'גמילה'};
var el=$('today'); if(!el) return;
fetch(API+'?list=1').then(function(r){return r.json()}).then(function(j){
  if(!j||!j.ok) return;
  var t='__TODAY__';
  var rows=(j.items||[]).filter(function(x){return x.weigh_date===t});
  if(!rows.length) return;
  var h='<h2>היום כבר נרשמו ('+rows.length+')</h2><table><thead><tr><th>סוג</th><th>עגלה</th><th>אם</th><th>ק״ג</th><th>עובד</th><th></th></tr></thead><tbody>';
  rows.forEach(function(x){
    h+='<tr><td class="s">'+(HN[x.stage]||'')+'</td><td>'+esc(x.calf_number||'—')+'</td><td>'+esc(x.dam_number||'—')+'</td><td><b>'+esc(x.weight_kg)+'</b></td><td>'+esc(x.worker||'')+'</td><td><button class="del" data-id="'+esc(x.id)+'">✕</button></td></tr>';
  });
  el.innerHTML=h+'</tbody></table>';
  var bs=document.querySelectorAll('button.del');
  for(var i=0;i<bs.length;i++){
    bs[i].onclick=function(){
      if(!confirm('למחוק את השקילה? · ลบ?')) return;
      var tr=this.parentNode.parentNode, id=this.getAttribute('data-id');
      fetch(API+'?id='+encodeURIComponent(id),{method:'DELETE'}).then(function(r){if(r.ok && tr && tr.parentNode) tr.parentNode.removeChild(tr);});
    };
  }
}).catch(function(){});

var _tok=localStorage.getItem('bakai_session_token')||'';
var _devId=localStorage.getItem('bakai_device_id')||'';
var _devWorker=(localStorage.getItem('bakai_worker_name')||'').trim();
if(_devWorker){
  var wInps=document.querySelectorAll('input[name="worker"],input[name="worker_name"]');
  for(var wi=0;wi<wInps.length;wi++){ if(!wInps[wi].value) wInps[wi].value=_devWorker; }
}
var _sp=new URLSearchParams(location.search);
var _kParam=_sp.get('k')||'';
var _qsKeep=[];
if(_kParam) _qsKeep.push('k='+encodeURIComponent(_kParam));
if(_sp.get('embed')==='1') _qsKeep.push('embed=1');
var _qsSuffix=_qsKeep.length?('&'+_qsKeep.join('&')):'';

// Protect phone weighings against mobile network drops / deploy restarts with draft recovery + auto-retry
var forms=document.querySelectorAll('section form');
for(var fi=0;fi<forms.length;fi++){
  (function(frm){
    var stgEl=frm.querySelector('input[name="stage"]');
    if(!stgEl) return;
    var stg=stgEl.value;
    var draftKey='bakai_avidan_calf_draft_'+stg;
    var saveErr=document.createElement('div');
    saveErr.style.cssText='display:none;background:#fdeceb;color:#b3261e;border:1px solid #f0c9c6;border-radius:11px;padding:10px 12px;margin-top:10px;font-size:15px;font-weight:700;text-align:center';
    frm.appendChild(saveErr);
    try{
      var saved=JSON.parse(localStorage.getItem(draftKey)||'null');
      if(saved && typeof saved==='object'){
        Object.keys(saved).forEach(function(k){
          var el=frm.querySelector('[name="'+k+'"]');
          if(!el) return;
          if(el.type==='radio'){
            var rd=frm.querySelector('input[name="'+k+'"][value="'+saved[k]+'"]');
            if(rd) rd.checked=true;
          }else if(saved[k]!==undefined && saved[k]!==''){
            el.value=saved[k];
          }
        });
      }
    }catch(_){}
    var _saveDraft=function(){
      try{
        var obj={};
        var fd=new FormData(frm);
        fd.forEach(function(v,k){ if(k!=='stage') obj[k]=v; });
        localStorage.setItem(draftKey, JSON.stringify(obj));
      }catch(_){}
    };
    frm.addEventListener('input', _saveDraft);
    frm.addEventListener('change', _saveDraft);

    frm.addEventListener('submit', function(ev){
      ev.preventDefault();
      saveErr.style.display='none';
      _saveDraft();
      var btn=frm.querySelector('button[type="submit"]');
      if(btn && btn.disabled) return;
      var origTxt=btn?btn.textContent:'שמור';
      if(btn){ btn.disabled=true; btn.textContent='שומר... · กำลังบันทึก...'; }
      var payload={};
      new FormData(frm).forEach(function(v,k){ payload[k]=v; });
      var hdrs={'Content-Type':'application/json'};
      if(_tok) hdrs['Authorization']='Bearer '+_tok;
      if(_devId) hdrs['X-Bakai-Device-Id']=_devId;
      var attemptPost=function(tryNo){
        fetch(API+( _kParam ? ('?k='+encodeURIComponent(_kParam)) : '' ), {
          method:'POST', credentials:'same-origin', headers:hdrs, body:JSON.stringify(payload)
        }).then(function(r){
          return r.json().catch(function(){return {ok:false,error:'http_'+r.status};}).then(function(d){ return {status:r.status,data:d}; });
        }).then(function(res){
          if(res.status>=500 && tryNo<2){
            setTimeout(function(){ attemptPost(tryNo+1); }, 900*(tryNo+1));
            return;
          }
          if(res.data && res.data.ok){
            try{ localStorage.removeItem(draftKey); }catch(_){}
            var fmap={birth:'birth',pen_move:'move',weaning:'wean'};
            var fKey=fmap[stg]||'birth';
            var wrap=document.querySelector('.wrap');
            if(wrap){
              wrap.innerHTML='<div style="background:#fff;border:1px solid #dfe8e3;border-radius:16px;padding:26px 18px;text-align:center;margin-top:16px">'
                +'<h1 style="font-size:23px;color:#17663c;margin:0 0 6px">נשמר · บันทึกแล้ว</h1>'
                +'<div style="font-size:19px;color:#17663c;font-weight:700;margin:0 0 18px">השקילה נרשמה · บันทึกน้ำหนักแล้ว</div>'
                +'<div style="font-size:38px;font-weight:800;margin:10px 0 22px">'+esc(res.data.weight)+' ק"ג</div>'
                +'<a href="/app/avidan/calf-form?f='+fKey+_qsSuffix+'" style="display:block;text-decoration:none;padding:17px;border-radius:14px;font-size:19px;font-weight:800;margin-bottom:10px;background:#1d5c47;color:#fff">שקילה נוספת · ชั่งอีกครั้ง</a>'
                +'<a href="/app/avidan/calf-edit-form?id='+encodeURIComponent(res.data.id)+_qsSuffix+'" style="display:block;text-decoration:none;padding:17px;border-radius:14px;font-size:19px;font-weight:800;margin-bottom:10px;background:#eef3f0;color:#12362c">תיקון או הוספת מנה 2 · แก้ไข / เพิ่มมื้อที่ 2</a>'
                +'<a href="/app/avidan/calf-form'+(_qsSuffix?'?'+_qsSuffix.slice(1):'')+'" style="display:block;text-decoration:none;padding:17px;border-radius:14px;font-size:19px;font-weight:800;background:#eef3f0;color:#12362c">לדף הבית · กลับหน้าแรก</a>'
                +'</div>';
            }
            return;
          }
          var errMap={weight:'חסר משקל תקין · น้ำหนักไม่ถูกต้อง',date:'חסר תאריך · ไม่มีวันที่',calf_or_dam:'חסר מספר עגלה או מספר אם · ไม่มีหมายเลข',forbidden:'אין הרשאת שמירה — הטיוטה נשמרה בטלפון. התחבר בקוד עובד ונסה שוב'};
          var code=(res.data&&res.data.error)||'';
          saveErr.textContent=errMap[code]||'לא נשמר ('+(code||res.status)+') — הטיוטה נשמרה, לחץ שמור שוב';
          saveErr.style.display='block';
          if(btn){ btn.disabled=false; btn.textContent=origTxt; }
        }).catch(function(){
          if(tryNo<2){
            setTimeout(function(){ attemptPost(tryNo+1); }, 1000*(tryNo+1));
            return;
          }
          saveErr.textContent='אין קליטה או שהשרת עמוס — הטיוטה נשמרה בטלפון, אל תצא ולחץ שמור שוב כשיש קליטה';
          saveErr.style.display='block';
          if(btn){ btn.disabled=false; btn.textContent=origTxt; }
        });
      };
      attemptPost(0);
    });
  })(forms[fi]);
}
}catch(e){}
})();
</script>
</body></html>"""


def _calf_ok_page(stage: str, weight: float, rec_id: str) -> str:
    fmap = {"birth": "birth", "pen_move": "move", "weaning": "wean"}
    f = fmap.get(stage, "birth")
    return (
        '<!DOCTYPE html><html lang="he" dir="rtl"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"><title>נשמר · บันทึกแล้ว</title>'
        '<style>body{margin:0;font-family:-apple-system,"Segoe UI",Rubik,Arial,sans-serif;background:#f2f5f3;color:#12211c;padding:26px 16px;text-align:center}'
        '.b{max-width:480px;margin:0 auto;background:#fff;border:1px solid #dfe8e3;border-radius:16px;padding:26px 18px}'
        'h1{font-size:23px;color:#17663c;margin:0 0 6px}.t{font-size:19px;color:#17663c;font-weight:700;margin:0 0 18px}'
        '.w{font-size:38px;font-weight:800;margin:10px 0 22px}'
        'a{display:block;text-decoration:none;padding:17px;border-radius:14px;font-size:19px;font-weight:800;margin-bottom:10px}'
        '.a1{background:#1d5c47;color:#fff}.a2{background:#eef3f0;color:#12362c}</style></head><body>'
        f'<div class="b"><h1>נשמר · บันทึกแล้ว</h1><div class="t">השקילה נרשמה · บันทึกน้ำหนักแล้ว</div>'
        f'<div class="w">{_esc(weight)} ק"ג</div>'
        f'<a class="a1" href="/app/avidan/calf-form?f={f}">שקילה נוספת · ชั่งอีกครั้ง</a>'
        f'<a class="a2" href="/app/avidan/calf-edit-form?id={quote(rec_id)}">תיקון או הוספת מנה 2 · แก้ไข / เพิ่มมื้อที่ 2</a>'
        f'<a class="a2" href="/app/avidan/calf-form">לדף הבית · กลับหน้าแรก</a></div></body></html>'
    )


def _calf_err_page(msg: str, stage: str) -> str:
    fmap = {"birth": "birth", "pen_move": "move", "weaning": "wean"}
    f = fmap.get(stage, "birth")
    return (
        '<!DOCTYPE html><html lang="he" dir="rtl"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"><title>לא נשמר</title>'
        '<style>body{margin:0;font-family:-apple-system,Arial,sans-serif;background:#f2f5f3;padding:26px 16px;text-align:center}'
        '.b{max-width:480px;margin:0 auto;background:#fff;border:1px solid #f0c9c6;border-radius:16px;padding:24px 18px}'
        'h1{font-size:21px;color:#b3261e;margin:0 0 8px}p{font-size:16px}'
        'a{display:block;text-decoration:none;padding:17px;border-radius:14px;font-size:19px;font-weight:800;background:#1d5c47;color:#fff;margin-top:16px}</style></head><body>'
        f'<div class="b"><h1>לא נשמר · ไม่ได้บันทึก</h1><p>{_esc(msg)}</p>'
        f'<a href="/app/avidan/calf-form?f={f}">חזרה לטופס · กลับไปที่ฟอร์ม</a></div></body></html>'
    )


def _save_calf_weighing(conn, b: dict[str, Any]) -> dict[str, Any]:
    stage = str(b.get("stage") or "").strip()
    if stage not in ("birth", "pen_move", "weaning"):
        return {"ok": False, "error": "stage"}
    w = _num_or_none(b.get("weight_kg"))
    if w is None or w <= 0 or w > 400:
        return {"ok": False, "error": "weight"}
    wdate = str(b.get("weigh_date") or "")[:10]
    if not wdate:
        return {"ok": False, "error": "date"}
    calf = _clean_str(b.get("calf_number"), 20)
    dam = _clean_str(b.get("dam_number"), 20)
    if not calf and not dam:
        return {"ok": False, "error": "calf_or_dam"}

    serum = _num_or_none(b.get("serum_brix"))
    pending_id = None
    if calf and serum is None:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, serum_brix FROM avidan_pending_serum WHERE calf_number = %s AND applied = FALSE ORDER BY created_at DESC LIMIT 1",
                (calf,),
            )
            prow = cur.fetchone()
            if prow:
                serum = _num_or_none(prow["serum_brix"])
                pending_id = str(prow["id"])

    sex = str(b.get("sex") or "") if str(b.get("sex") or "") in ("F", "M") else ""
    breed = str(b.get("breed") or "") if str(b.get("breed") or "") in ("dairy", "beef") else ""
    is_birth = stage == "birth"

    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO avidan_calf_weighings (
                farm_id, stage, weigh_date, weigh_time, weight_kg, worker,
                calf_number, dam_number, sex, breed, note, source,
                colostrum_dam, colostrum_date, colostrum_time, colostrum_liters, colostrum_brix, colostrum_quality,
                colostrum2_dam, colostrum2_date, colostrum2_time, colostrum2_liters, colostrum2_brix,
                serum_brix
            ) VALUES (
                %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s,
                %s
            ) RETURNING id
            """,
            (
                AVIDAN_FARM_ID,
                stage,
                wdate,
                _clean_str(b.get("weigh_time"), 5),
                w,
                _clean_str(b.get("worker") or b.get("worker_name"), 60),
                calf,
                dam,
                sex if is_birth else "",
                breed if is_birth else "",
                _clean_str(b.get("note"), 200),
                _clean_str(b.get("source") or "phone_form", 40),
                _clean_str(b.get("colostrum_dam"), 20) if is_birth else "",
                str(b.get("colostrum_date") or wdate)[:10] if is_birth else "",
                _clean_str(b.get("colostrum_time"), 5) if is_birth else "",
                _num_or_none(b.get("colostrum_liters")) if is_birth else None,
                _num_or_none(b.get("colostrum_brix")) if is_birth else None,
                _clean_str(b.get("colostrum_quality"), 40) if is_birth else "",
                _clean_str(b.get("colostrum2_dam"), 20) if is_birth else "",
                str(b.get("colostrum2_date") or "")[:10] if is_birth else "",
                _clean_str(b.get("colostrum2_time"), 5) if is_birth else "",
                _num_or_none(b.get("colostrum2_liters")) if is_birth else None,
                _num_or_none(b.get("colostrum2_brix")) if is_birth else None,
                serum,
            ),
        )
        new_id = str(cur.fetchone()["id"])
        if pending_id:
            cur.execute("UPDATE avidan_pending_serum SET applied = TRUE WHERE id = %s", (pending_id,))
    conn.commit()
    return {"ok": True, "id": new_id, "weight": w}


@router.api_route("/app/avidan/calf-form", methods=["GET", "POST", "DELETE"])
async def avidan_calf_form(request: Request):
    conn = _avidan_conn()
    try:
        acc = _access_state(conn, request)
        if request.method == "GET":
            if request.query_params.get("list"):
                with conn.cursor() as cur:
                    cur.execute("SELECT * FROM avidan_calf_weighings ORDER BY weigh_date DESC, created_at DESC LIMIT 60")
                    items = [dict(r) for r in cur.fetchall()]
                for it in items:
                    it["id"] = str(it["id"])
                    if it.get("created_at"):
                        it["created_at"] = str(it["created_at"])
                return JSONResponse({"ok": True, "count": len(items), "items": items})

            if acc["blocked"]:
                return _set_token_cookie(_deny_page(), acc["token"])

            route_map = {"birth": "birth", "move": "pen_move", "wean": "weaning"}
            route = route_map.get(request.query_params.get("f") or "", "")
            worker = acc["worker"] or _cookie_val(request, "bkW")
            out = CALF_FORM_HTML.replace("__TODAY__", _il_today()).replace("__WORKER__", _esc(worker))
            if route:
                out = out.replace("<body>", f'<body data-route="{route}">', 1)
            return _set_token_cookie(HTMLResponse(out, headers=NO_CACHE_HDR), acc["token"])

        if request.method == "DELETE":
            if acc["blocked"]:
                return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
            rec_id = (request.query_params.get("id") or "").strip()
            if not rec_id:
                return JSONResponse({"ok": False, "error": "id"}, status_code=400)
            with conn.cursor() as cur:
                cur.execute("DELETE FROM avidan_calf_weighings WHERE id = %s", (rec_id,))
            conn.commit()
            return JSONResponse({"ok": True})

        # POST
        if request.query_params.get("setname"):
            fd = await request.form()
            nm = _clean_str(fd.get("worker_name"), 60)
            resp = RedirectResponse(url="/app/avidan/calf-form", status_code=303, headers=NO_CACHE_HDR)
            resp.set_cookie("bkW", quote(nm), path="/", max_age=31536000, samesite="lax")
            return resp

        ct = (request.headers.get("content-type") or "").lower()
        is_json = "application/json" in ct
        if is_json:
            body = await request.json()
        else:
            fd = await request.form()
            body = {k: (v if isinstance(v, str) else "") for k, v in fd.items()}

        if acc["blocked"]:
            if is_json:
                return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
            return _deny_page()
        if acc["worker"]:
            body["worker"] = acc["worker"]

        res = _save_calf_weighing(conn, body)
        if is_json:
            return JSONResponse(res, status_code=200 if res["ok"] else 400)
        if not res["ok"]:
            err_map = {
                "weight": "חסר משקל תקין · น้ำหนักไม่ถูกต้อง",
                "date": "חסר תאריך · ไม่มีวันที่",
                "calf_or_dam": "חסר מספר עגלה או מספר אם · ไม่มีหมายเลข",
            }
            return HTMLResponse(
                _calf_err_page(err_map.get(res.get("error", ""), "שגיאה בשמירה · เกิดข้อผิดพลาด"), str(body.get("stage") or "")),
                status_code=400,
                headers=NO_CACHE_HDR,
            )
        return HTMLResponse(_calf_ok_page(str(body.get("stage") or ""), float(res["weight"]), str(res["id"])), headers=NO_CACHE_HDR)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 2. Calf Weighing Report (/app/avidan/calf-view)
# ---------------------------------------------------------------------------

def _sex_breed_html(r: dict[str, Any]) -> str:
    s = "♀ נקבה" if r.get("sex") == "F" else ("♂ זכר" if r.get("sex") == "M" else "")
    b = "חלב · นม" if r.get("breed") == "dairy" else ("בשר · เนื้อ" if r.get("breed") == "beef" else "")
    parts = [p for p in (s, b) if p]
    return "<br>".join(parts) if parts else "—"


def _dose_html(n: int, dam: Any, brix: Any, liters: Any, pdate: Any, ptime: Any) -> str:
    parts: list[str] = []
    if dam:
        parts.append(_esc(dam))
    if brix is not None and str(brix) != "":
        parts.append(f"{_esc(brix)}%")
    if liters is not None and str(liters) != "":
        parts.append(f"{_esc(liters)}L")
    if pdate:
        parts.append("נארז " + _esc(_dm_full(pdate)))
    body = " · ".join(parts) if parts else "—"
    t = f'<div class="ft">🕐 {_esc(ptime)}</div>' if ptime else ""
    return f'<div class="dz"><span class="dn">{n}</span> {body}{t}</div>'


@router.get("/app/avidan/calf-view", response_class=HTMLResponse)
def avidan_calf_view(request: Request):
    cfg = _get_avidan_app_settings("avidan_calf_view")
    col_cfg = _get_avidan_app_settings("avidan_colostrum")
    serum_min = _setting_float(cfg, "serum_brix_min", _setting_float(col_cfg, "serum_brix_min", 5.7))
    delay_max_min = _setting_int(cfg, "colostrum_delay_max_min", 120)
    page_title = str(cfg.get("title") or "").strip() or "שקילות עגלות"
    page_subtitle = str(cfg.get("subtitle") or "").strip() or f"ชั่งน้ำหนักลูกวัว · {AVIDAN_FARM_LABEL}"

    default_cols = [
        "stage", "calf_number", "age_days", "dam_number", "gov_last3",
        "dam_pregnancy_days", "serum_brix", "weight_kg", "weigh_time",
        "worker", "colostrum", "colostrum_delay", "edit",
    ]
    col_aliases = {
        "calf": "calf_number", "dam": "dam_number", "age": "age_days",
        "gov": "gov_last3", "pregnancy_days": "dam_pregnancy_days", "preg_days": "dam_pregnancy_days",
        "serum": "serum_brix", "weight": "weight_kg", "time": "weigh_time",
        "delay": "colostrum_delay", "notes": "note",
    }
    default_headers = {
        "stage": "שלב",
        "calf_number": "עגלה",
        "age_days": "גיל<br>ימים",
        "dam_number": "אם",
        "gov_last3": "מס׳ ממשלתי<br>(3 אחרונות)",
        "dam_pregnancy_days": "ימי הריון<br>של האם",
        "serum_brix": "סרום<br>נוגדנים",
        "weight_kg": "ק״ג",
        "weigh_time": "שעה",
        "worker": "עובד",
        "colostrum": "קולוסטרום · นมน้ำเหลือง",
        "colostrum_delay": "שעות מהמלטה<br>להאכלה",
        "edit": "עריכה<br>แก้ไข",
        "note": "הערה",
        "colostrum_quality": "איכות קולוסטרום",
        "source": "מקור",
        "sex": "מין",
        "breed": "גזע",
        "weigh_date": "תאריך",
    }

    def _norm_col(k: Any) -> str:
        s = str(k or "").strip().lower()
        return col_aliases.get(s, s)

    vis_in = cfg.get("visible_columns")
    if isinstance(vis_in, list) and vis_in:
        active_cols = [_norm_col(c) for c in vis_in if _norm_col(c)]
        if "edit" not in active_cols:
            active_cols.append("edit")
    else:
        active_cols = list(default_cols)
    extra_in = cfg.get("extra_columns")
    if isinstance(extra_in, list):
        ins_at = active_cols.index("edit") if "edit" in active_cols else len(active_cols)
        for ec in extra_in:
            nk = _norm_col(ec)
            if nk and nk not in active_cols:
                active_cols.insert(ins_at, nk)
                ins_at += 1
    hid_in = cfg.get("hidden_columns")
    if isinstance(hid_in, list) and hid_in:
        hid_set = {_norm_col(c) for c in hid_in}
        active_cols = [c for c in active_cols if c not in hid_set]
    if not active_cols:
        active_cols = list(default_cols)

    custom_labels = cfg.get("column_labels") if isinstance(cfg.get("column_labels"), dict) else {}
    thead_html = "".join(
        f"<th>{_esc(custom_labels[c]) if c in custom_labels else default_headers.get(c, _esc(c))}</th>"
        for c in active_cols
    )
    col_span = len(active_cols)

    conn = _avidan_conn()
    try:
        tok = _get_token(request)
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM avidan_calf_weighings ORDER BY weigh_date DESC, created_at DESC LIMIT 500")
            items = [dict(r) for r in cur.fetchall()]
            cur.execute("SELECT * FROM avidan_pending_serum WHERE applied = FALSE ORDER BY created_at DESC LIMIT 200")
            pend = [dict(r) for r in cur.fetchall()]
            cur.execute("SELECT calf_number, serum_brix FROM avidan_pending_serum WHERE serum_brix IS NOT NULL ORDER BY created_at DESC LIMIT 500")
            all_serum_rows = cur.fetchall()
        serum_by_calf: dict[str, Any] = {}
        for sr in all_serum_rows:
            ck_s = str(sr.get("calf_number") or "").strip()
            if ck_s and ck_s not in serum_by_calf:
                serum_by_calf[ck_s] = sr.get("serum_brix")
        refs, links = _load_refs_and_links(conn)

        ref_map: dict[str, dict[str, Any]] = {}
        dam_ref: dict[str, dict[str, Any]] = {}
        dam_list: dict[str, list[str]] = {}
        dam_list_date: dict[str, str] = {}
        for c in refs:
            ck = str(c.get("calf_number") or "").strip()
            dn = str(c.get("dam_number") or "").strip()
            cdt = str(c.get("calving_date") or "")
            if ck and ck not in ref_map:
                ref_map[ck] = c
            if dn and (dn not in dam_ref or cdt > str(dam_ref[dn].get("calving_date") or "")):
                dam_ref[dn] = c
            if dn and ck:
                if dn not in dam_list or cdt > dam_list_date.get(dn, ""):
                    dam_list[dn] = [ck]
                    dam_list_date[dn] = cdt
                elif cdt == dam_list_date.get(dn, "") and ck not in dam_list[dn]:
                    dam_list[dn].append(ck)
                    dam_list[dn].sort()

        link_map: dict[str, str] = {}
        link_date: dict[str, str] = {}
        for l in links:
            dn = str(l.get("dam_number") or "").strip()
            ldt = str(l.get("calving_date") or "")
            if dn and (dn not in link_map or ldt > link_date.get(dn, "")):
                link_map[dn] = str(l.get("calf_number") or "").strip()
                link_date[dn] = ldt

        tok_q = f"&k={quote(tok)}" if tok else ""
        used: dict[str, int] = {}
        auto_count = 0
        body_rows: list[str] = []
        last_date = ""

        for r in items:
            dam_no = str(r.get("dam_number") or "").strip()
            linked = link_map.get(dam_no) or str((dam_ref.get(dam_no) or {}).get("calf_number") or "")
            twins = dam_list.get(dam_no)
            if twins and len(twins) > 1 and r.get("stage") == "birth" and not str(r.get("calf_number") or "").strip():
                key = f"{dam_no}|{r.get('weigh_date')}"
                idx = used.get(key, 0)
                linked = twins[min(idx, len(twins) - 1)]
                used[key] = idx + 1
            calf_no = str(r.get("calf_number") or (linked if r.get("stage") == "birth" else "") or "").strip()
            from_map = (not r.get("calf_number")) and bool(calf_no)
            sx = _sex_breed_html(r)
            sx_line = "" if sx == "—" else f'<span class="sx">עגל {sx}</span>'
            if from_map:
                calf_cell = f'{_cow_link(calf_no)}<span class="auto">מנועה</span>{sx_line}'
                auto_count += 1
            else:
                calf_cell = f'{_cow_link(r.get("calf_number"))}{sx_line}'

            ref = ref_map.get(calf_no) or (dam_ref.get(dam_no) if r.get("stage") == "birth" else None) or {}
            age_n = _days_between(ref.get("calving_date"), r.get("weigh_date"))
            age_cell = f"<b>{age_n}</b>" if (age_n is not None and age_n > 0) else '<span class="no">—</span>'
            gov_cell = _esc(ref.get("gov_last3")) if ref.get("gov_last3") else '<span class="no">—</span>'
            pd_cell = _esc(ref.get("dam_pregnancy_days")) if ref.get("dam_pregnancy_days") else '<span class="no">—</span>'

            sv = r.get("serum_brix")
            if (sv is None or str(sv) == "") and calf_no and calf_no in serum_by_calf:
                sv = serum_by_calf[calf_no]
            if sv is None or str(sv) == "":
                sr_cell = '<span class="no">—</span>'
            else:
                sr_cls = "ok" if float(sv) >= serum_min else "low"
                sr_cell = f'<b class="{sr_cls}">{_esc(sv)}</b>'

            wdate = str(r.get("weigh_date") or "")
            if wdate != last_date:
                last_date = wdate
                d_fmt = "/".join(reversed(wdate.split("-"))) if "-" in wdate else wdate
                body_rows.append(f'<tr class="d"><td colspan="{col_span}">{_esc(d_fmt)}</td></tr>')

            t_cell = f'<b>{_esc(r.get("weigh_time"))}</b>' if r.get("weigh_time") else '<span class="no">—</span>'
            dl = _delay_text(ref.get("calving_time"), r.get("colostrum_time")) if r.get("stage") == "birth" else ""
            if dl:
                dh, dm_v = [int(x) for x in dl.split(":")]
                dl_cls = "ok" if (dh * 60 + dm_v) <= delay_max_min else "low"
                dl_cell = f'<b class="{dl_cls}">{_esc(dl)}</b>'
            else:
                dl_cell = '<span class="no">—</span>'

            col_cell = '<span class="no">—</span>'
            if r.get("stage") == "birth":
                d1 = (
                    _dose_html(1, r.get("colostrum_dam"), r.get("colostrum_brix"), r.get("colostrum_liters"), r.get("colostrum_date"), r.get("colostrum_time"))
                    if (r.get("colostrum_dam") or r.get("colostrum_liters") or r.get("colostrum_date"))
                    else ""
                )
                d2 = (
                    _dose_html(2, r.get("colostrum2_dam"), r.get("colostrum2_brix"), r.get("colostrum2_liters"), r.get("colostrum2_date"), r.get("colostrum2_time"))
                    if (r.get("colostrum2_dam") or r.get("colostrum2_liters") or r.get("colostrum2_date"))
                    else ""
                )
                tot_l = (float(r.get("colostrum_liters") or 0)) + (float(r.get("colostrum2_liters") or 0))
                if d1 or d2:
                    tot_html = f'<div class="tot">סה״כ {_r1(tot_l)} ליטר</div>' if tot_l else ""
                    col_cell = f"{d1}{d2}{tot_html}"
                else:
                    col_cell = '<span class="no">לא הוזן</span>'

            rid = str(r["id"])
            cells_map = {
                "stage": f'<td class="s">{STAGE_LABELS.get(r.get("stage", ""), _esc(r.get("stage")))}</td>',
                "calf_number": f'<td class="n">{calf_cell}</td>',
                "age_days": f'<td class="ag">{age_cell}</td>',
                "dam_number": f'<td class="n2">{_cow_link(r.get("dam_number"))}</td>',
                "gov_last3": f'<td class="g3">{gov_cell}</td>',
                "dam_pregnancy_days": f'<td class="pd">{pd_cell}</td>',
                "serum_brix": f'<td class="sr">{sr_cell}</td>',
                "weight_kg": f'<td class="w">{_esc(r.get("weight_kg"))}</td>',
                "weigh_time": f'<td class="h">{t_cell}</td>',
                "worker": f'<td class="e">{_esc(r.get("worker") or "")}</td>',
                "colostrum": f'<td class="c">{col_cell}</td>',
                "colostrum_delay": f'<td class="dl">{dl_cell}</td>',
                "edit": f'<td class="ed"><a class="pen" href="/app/avidan/calf-edit-form?id={quote(rid)}{tok_q}" title="עריכה · แก้ไข">✎</a></td>',
            }
            row_cells = []
            for ck in active_cols:
                if ck in cells_map:
                    row_cells.append(cells_map[ck])
                else:
                    raw_v = r.get(ck) if ck in r else ref.get(ck)
                    val_html = _esc(raw_v) if (raw_v is not None and str(raw_v).strip() != "") else '<span class="no">—</span>'
                    row_cells.append(f'<td class="e">{val_html}</td>')
            body_rows.append("<tr>" + "".join(row_cells) + "</tr>")

        if not body_rows:
            body_rows.append(f'<tr><td colspan="{col_span}" class="empty">אין שקילות עדיין · ยังไม่มีข้อมูล</td></tr>')

        pend_html = ""
        if pend:
            p_items = " &nbsp;|&nbsp; ".join(
                f'{_esc(x.get("calf_number"))} ({_esc(x.get("sex") or "")}) · '
                f'<b class="{"ok" if float(x.get("serum_brix") or 0) >= serum_min else "low"}">{_esc(x.get("serum_brix"))}</b>'
                for x in pend
            )
            pend_html = (
                f'<div class="sum" style="border-color:#e2d3a8;background:#fffdf3">'
                f'<b>ציוני סרום שממתינים לשקילה · รอชั่งน้ำหนัก</b><br>{p_items}'
                f'<br><span style="font-size:12px;color:#6b5a2b">ייכנסו אוטומטית לשקילה כשהעגלה תישקל</span></div>'
            )

        today_il = "/".join(reversed(_il_today().split("-")))
        page_html = f"""<!DOCTYPE html><html lang="he" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>שקילות עגלות · ชั่งน้ำหนักลูกวัว</title>
<style>body{{margin:0;font-family:-apple-system,"Segoe UI",Rubik,Arial,sans-serif;background:#f2f5f3;color:#12211c}}
.wrap{{max-width:860px;margin:0 auto;padding:16px 10px 40px}}h1{{font-size:24px;margin:0 0 4px}}.sub{{font-size:15px;color:#5c6b78;margin-bottom:14px}}
.hint{{background:#e8f5ec;border:1px solid #b7e0c4;color:#0f5132;border-radius:12px;padding:11px 13px;font-size:15px;font-weight:800;line-height:1.6;margin-bottom:12px}}
.sum{{background:#fff;border:1px solid #dfe8e3;border-radius:12px;padding:12px 14px;font-size:16px;margin-bottom:14px;line-height:1.7}}
.sum b{{color:#12362c}}
.tbl-wrap{{overflow-x:auto}}
table{{width:100%;border-collapse:collapse;background:#fff;border:1px solid #dfe8e3;border-radius:12px;overflow:hidden}}
th{{background:#eef3f0;font-size:12px;padding:9px 4px}}td{{padding:10px 4px;border-top:1px solid #eef3f0;text-align:center;font-size:15px;vertical-align:top}}
td.s{{font-size:12px;color:#3f4f5a;text-align:right}}td.n{{font-weight:800;font-size:18px}}td.w{{font-weight:800;font-size:18px}}
td.ag{{font-size:14px;font-weight:800;color:#1d5c47}}td.g3{{font-size:13px;color:#3f4f5a;font-weight:700}}td.pd{{font-size:14px;font-weight:800;color:#1d5c47}}
.ok{{color:#0a7d55}}.low{{color:#b3261e}}td.e{{font-size:13px;color:#3f4f5a}}.sx{{display:block;font-size:11px;color:#5c6b78;font-weight:600;line-height:1.25}}
td.c{{text-align:right;font-size:13px}}td.dl{{text-align:center;font-size:14px;white-space:nowrap}}td.ed{{text-align:center;padding:2px 4px}}
.pen{{display:inline-block;font-size:24px;line-height:1;color:#fff;text-decoration:none;padding:9px 10px;border-radius:12px;background:#1d5c47;min-width:38px;text-align:center}}
.auto{{display:block;font-size:10px;color:#2f6f57;font-weight:700}}.no{{color:#9aa8a2}}
tr.d td{{background:#12362c;color:#fff;font-weight:800;font-size:15px;text-align:right;padding:8px 10px}}
.dz{{margin-bottom:3px}}.dn{{display:inline-block;background:#eef3f0;border-radius:6px;padding:0 5px;font-weight:800;font-size:12px;margin-inline-end:4px}}
.ft{{font-size:12px;color:#2f6f57;font-weight:700}}.tot{{font-size:12px;color:#12362c;font-weight:800;margin-top:3px}}
.empty{{padding:24px;color:#6b7a86}}
.btns{{display:flex;gap:10px;margin-top:16px;flex-wrap:wrap}}
a.btn,button.btn-print{{flex:1;display:block;text-align:center;text-decoration:none;padding:15px;border-radius:12px;background:#1d5c47;color:#fff;font-size:17px;font-weight:800;border:0;font-family:inherit;cursor:pointer}}
a.btn2,button.btn-print{{background:#eef3f0;color:#12362c}}
@media print{{.hint,.btns,.ed,.no-print{{display:none!important}}body{{background:#fff}}.wrap{{max-width:none;padding:0}}table{{border-radius:0}}th:last-child,td:last-child{{display:none!important}}@page{{size:A4 landscape;margin:10mm}}}}
.ver{{text-align:center;font-size:11px;color:#9aa8a2;margin-top:14px}}</style></head><body>
<div class="wrap">
<h1>{_esc(page_title)}</h1><div class="sub">{_esc(page_subtitle)}</div>
<div class="hint">✎ לעריכת שקילה: לוחצים על העפרון הירוק בסוף השורה<br>แก้ไข: แตะไอคอนดินสอสีเขียวท้ายแถว</div>
<div class="sum">סה״כ שקילות: <b>{len(items)}</b><br>מספרי עגלה שהושלמו מדוח ההמלטות / נעה: <b>{auto_count}</b><br>עודכן: <b>{today_il}</b></div>
{pend_html}
<div class="tbl-wrap"><table><thead><tr>{thead_html}</tr></thead><tbody>{"".join(body_rows)}</tbody></table></div>
<div class="btns">
  <a class="btn" href="/app/avidan/calf-form">לטופס השקילה · ไปที่ฟอร์ม</a>
  <a class="btn btn2" href="/app/avidan/calf-adg">דוח תמ״י עגלות · ADG</a>
  <button type="button" class="btn-print" onclick="window.print()">🖨️ הדפס דוח</button>
</div>
<div class="ver">BakAI-II · {AVIDAN_FARM_LABEL}</div></div></body></html>"""
        return _set_token_cookie(HTMLResponse(page_html, headers=NO_CACHE_HDR), tok)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 3. Calf Edit List & Single Edit Form (/app/avidan/calf-edit, /calf-edit-form)
# ---------------------------------------------------------------------------

CALF_EDIT_CSS = (
    'body{margin:0;font-family:-apple-system,"Segoe UI",Rubik,Arial,sans-serif;background:#f2f5f3;color:#12211c;padding:12px 10px 36px}'
    '.wrap{max-width:560px;margin:0 auto}h1{font-size:21px;margin:4px 0 12px}'
    '.card{background:#fff;border:1px solid #dfe8e3;border-radius:14px;padding:13px;margin-bottom:10px}'
    '.lbl{font-size:16px;font-weight:700;margin-bottom:7px;display:flex;justify-content:space-between;gap:8px}'
    '.th{font-size:16px;color:#2f6f57;font-weight:600}'
    'input,select{width:100%;font-size:19px;padding:12px 10px;border:2px solid #cfdcd5;border-radius:11px;background:#fff;font-family:inherit;box-sizing:border-box}'
    'input[type=time]{font-size:24px;font-weight:800;padding:14px 10px;min-height:56px;text-align:center}'
    '.sex{display:flex;gap:9px}.sex label{flex:1;display:flex;align-items:center;gap:7px;font-size:17px;padding:11px;border:2px solid #cfdcd5;border-radius:11px}'
    '.sex input{width:22px;height:22px}'
    'button{width:100%;font-size:19px;font-weight:800;padding:16px;border:0;border-radius:13px;background:#1d5c47;color:#fff;font-family:inherit}'
    'a.back{display:block;text-align:center;text-decoration:none;padding:14px;border-radius:12px;background:#eef3f0;color:#12362c;font-size:17px;font-weight:800;margin-top:10px}'
    '.ok{background:#e8f5ec;border:1px solid #b7e0c4;color:#17663c;border-radius:11px;padding:11px;font-size:15px;margin-bottom:10px;font-weight:700}'
    '.list{padding:0;overflow:hidden}.legend{font-size:13px;color:#5b7a6b;line-height:1.6;margin:0 4px 9px}'
    '.item{display:grid;grid-template-columns:74px 1fr 76px;align-items:center;gap:10px;padding:13px 14px;border-bottom:1px solid #e8f0eb;text-decoration:none;color:inherit}'
    '.item:last-child{border-bottom:0}.cn{font-size:24px;font-weight:900;color:#0f5132}.line1{display:flex;gap:8px;align-items:center}'
    '.pill{background:#e7f2ec;color:#0f5132;border-radius:999px;padding:2px 8px;font-size:12px;font-weight:800}.dt{font-size:13px;color:#6b8a7b}'
    '.line2{display:block;font-size:14px;color:#33544a;margin-top:3px}.wt{font-size:18px;font-weight:800;text-align:left}'
    '.ver{text-align:center;font-size:11px;color:#9aa8a2;margin-top:12px}'
)


def _col_edit_card(n: int, r: dict[str, Any]) -> str:
    p = "colostrum" if n == 1 else "colostrum2"
    cur_l = r.get(f"{p}_liters")
    r2 = "checked" if cur_l is not None and float(cur_l) == 2.0 else ""
    r3 = "checked" if cur_l is not None and float(cur_l) == 3.0 else ""
    return (
        f'<div class="card"><div class="lbl"><span>קולוסטרום מנה {n} · תורמת</span><span class="th">นมน้ำเหลือง มื้อ {n}</span></div>'
        f'<input type="text" name="{p}_dam" value="{_esc(r.get(p + "_dam"))}" inputmode="numeric">'
        f'<div class="lbl" style="margin-top:12px"><span>בריקס החלב %</span><span class="th">บริกซ์นม %</span></div>'
        f'<input type="number" name="{p}_brix" value="{_esc(r.get(p + "_brix"))}" step="0.1" inputmode="decimal">'
        f'<div class="lbl" style="margin-top:12px"><span>תאריך אריזה</span><span class="th">วันที่บรรจุ</span></div>'
        f'<input type="date" name="{p}_date" value="{_esc(r.get(p + "_date"))}">'
        f'<div class="lbl" style="margin-top:12px"><span>שעת האכלה</span><span class="th">เวลากินนม</span></div>'
        f'<input type="time" name="{p}_time" value="{_esc(r.get(p + "_time"))}">'
        f'<div class="lbl" style="margin-top:12px"><span>כמות</span><span class="th">ปริมาณ</span></div>'
        f'<div class="sex"><label><input type="radio" name="{p}_liters" value="2" {r2}><span>2 ליטר</span></label>'
        f'<label><input type="radio" name="{p}_liters" value="3" {r3}><span>3 ליטר</span></label></div></div>'
    )


def _render_calf_edit_form(r: dict[str, Any], msg: str) -> str:
    sex = str(r.get("sex") or "")
    breed = str(r.get("breed") or "")
    fields = [
        ("weigh_date", "תאריך שקילה", "วันที่ชั่ง", "date"),
        ("weigh_time", "שעת שקילה", "เวลาชั่ง", "time"),
        ("calf_number", "מספר עגלה", "หมายเลขลูกโค", "num"),
        ("dam_number", "מספר האם", "หมายเลขแม่", "num"),
        ("serum_brix", "סרום נוגדנים בדם · בריקס %", "ภูมิคุ้มกันในเลือด · บริกซ์ %", "dec"),
        ("weight_kg", "משקל", "น้ำหนัก", "dec"),
        ("worker", "עובד", "พนักงาน", "text"),
        ("note", "הערה", "หมายเหตุ", "text"),
    ]

    def fcard(name: str, he: str, th: str, kind: str) -> str:
        itype = "number" if kind in ("num", "dec") else kind
        extra = ' inputmode="numeric"' if kind == "num" else (' step="0.1" inputmode="decimal"' if kind == "dec" else "")
        return (
            f'<div class="card"><div class="lbl"><span>{he}</span><span class="th">{th}</span></div>'
            f'<input type="{itype}" name="{name}" value="{_esc(r.get(name))}"{extra}></div>'
        )

    f1 = "".join(fcard(*f) for f in fields[:2])
    f2 = "".join(fcard(*f) for f in fields[2:])
    rid = str(r["id"])
    return (
        f'<!DOCTYPE html><html lang="he" dir="rtl"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>עריכת שקילה · แก้ไข</title>'
        f'<style>{CALF_EDIT_CSS}</style></head><body><div class="wrap">'
        f'<h1>עריכת שקילה · แก้ไข</h1>'
        f'{f"<div class=ok>{_esc(msg)}</div>" if msg else ""}'
        f'<form method="post" action="/app/avidan/calf-edit-form?id={quote(rid)}">'
        f'<input type="hidden" name="stage" value="{_esc(r.get("stage"))}">'
        f'<div class="card"><div class="lbl"><span>שלב</span><span class="th">ขั้นตอน</span></div>'
        f'<div style="font-size:19px;font-weight:700">{STAGE_LABELS.get(r.get("stage", ""), _esc(r.get("stage")))}</div></div>'
        f'{f1}'
        f'<div class="card"><div class="lbl"><span>מין</span><span class="th">เพศ</span></div><div class="sex">'
        f'<label><input type="radio" name="sex" value="F" {"checked" if sex == "F" else ""}><span>נקבה · เมีย</span></label>'
        f'<label><input type="radio" name="sex" value="M" {"checked" if sex == "M" else ""}><span>זכר · ผู้</span></label></div></div>'
        f'<div class="card"><div class="lbl"><span>גזע</span><span class="th">สายพันธุ์</span></div><div class="sex">'
        f'<label><input type="radio" name="breed" value="dairy" {"checked" if breed == "dairy" else ""}><span>חלב · นม</span></label>'
        f'<label><input type="radio" name="breed" value="beef" {"checked" if breed == "beef" else ""}><span>בשר · เนื้อ</span></label></div></div>'
        f'{f2}{_col_edit_card(1, r)}{_col_edit_card(2, r)}'
        f'<button type="submit">שמור שינויים · บันทึก</button></form>'
        f'<a class="back" href="/app/avidan/calf-edit">חזרה לרשימה · กลับรายการ</a>'
        f'<a class="back" href="/app/avidan/calf-view">לדוח השקילות · รายงาน</a>'
        f'<a class="back" href="/app/avidan/calf-form">לדף הבית · กลับหน้าแรก</a>'
        f'<div class="ver">BakAI-II · {AVIDAN_FARM_LABEL}</div></div></body></html>'
    )


@router.api_route("/app/avidan/calf-edit", methods=["GET", "POST"])
@router.api_route("/app/avidan/calf-edit-form", methods=["GET", "POST"])
async def avidan_calf_edit(request: Request):
    conn = _avidan_conn()
    try:
        acc = _access_state(conn, request)
        rec_id = (request.query_params.get("id") or "").strip()

        if request.method == "GET":
            if not rec_id:
                with conn.cursor() as cur:
                    cur.execute("SELECT * FROM avidan_calf_weighings ORDER BY weigh_date DESC, created_at DESC LIMIT 200")
                    items = [dict(r) for r in cur.fetchall()]
                refs, _ = _load_refs_and_links(conn)
                gov_map = {str(c.get("calf_number") or "").strip(): str(c.get("gov_last3") or "").strip() for c in refs if c.get("calf_number")}
                dam_map: dict[str, str] = {}
                for c in refs:
                    dn = str(c.get("dam_number") or "").strip()
                    ck = str(c.get("calf_number") or "").strip()
                    if dn and ck and dn not in dam_map:
                        dam_map[dn] = ck
                rows_html = []
                for r in items:
                    d = _dm_short(r.get("weigh_date"))
                    dam = str(r.get("dam_number") or "").strip()
                    calf = str(r.get("calf_number") or "").strip() or (dam_map.get(dam, "") if r.get("stage") == "birth" else "")
                    gov = gov_map.get(calf, "") if calf else ""
                    meta = " · ".join(p for p in (f"ממשלתי {gov}" if gov else "", f"אם {dam}" if dam else "") if p)
                    rows_html.append(
                        f'<a class="item" href="/app/avidan/calf-edit-form?id={quote(str(r["id"]))}">'
                        f'<span class="cn">{_esc(calf or "—")}</span>'
                        f'<span class="mid"><span class="line1"><span class="pill">{_esc(STAGE_SHORT.get(r.get("stage", ""), r.get("stage")))}</span>'
                        f'<span class="dt">{_esc(d)}</span></span><span class="line2">{_esc(meta or "—")}</span></span>'
                        f'<span class="wt">{_esc(r.get("weight_kg"))} <i>ק״ג</i></span></a>'
                    )
                if not rows_html:
                    rows_html.append('<div class="item">אין שקילות · ไม่มีข้อมูล</div>')
                html_out = (
                    f'<!DOCTYPE html><html lang="he" dir="rtl"><head><meta charset="utf-8">'
                    f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>עריכת שקילות · แก้ไข</title>'
                    f'<style>{CALF_EDIT_CSS}</style></head><body><div class="wrap">'
                    f'<h1>עריכת שקילות · แก้ไขข้อมูล</h1>'
                    f'<div class="legend">מספר עגלה · ลูกโค &nbsp;·&nbsp; ממשלתי · ทะเบียน &nbsp;·&nbsp; אם · แม่ &nbsp;·&nbsp; משקל · น้ำหนัก<br>'
                    f'לחיצה על שורה פותחת לעריכה · แตะที่แถวเพื่อแก้ไข</div>'
                    f'<div class="card list">{"".join(rows_html)}</div>'
                    f'<a class="back" href="/app/avidan/calf-form">לדף הבית · กลับหน้าแรก</a></div></body></html>'
                )
                return _set_token_cookie(HTMLResponse(html_out, headers=NO_CACHE_HDR), acc["token"])

            with conn.cursor() as cur:
                cur.execute("SELECT * FROM avidan_calf_weighings WHERE id = %s", (rec_id,))
                row = cur.fetchone()
            if not row:
                return HTMLResponse('<html dir="rtl"><body style="font-family:Arial;padding:24px;text-align:center"><h2>הרשומה לא נמצאה</h2></body></html>', status_code=404)
            r = dict(row)
            if not str(r.get("calf_number") or "").strip() and r.get("stage") == "birth" and r.get("dam_number"):
                refs, _ = _load_refs_and_links(conn)
                dam = str(r["dam_number"]).strip()
                for c in refs:
                    if str(c.get("dam_number") or "").strip() == dam and str(c.get("calf_number") or "").strip():
                        r["calf_number"] = str(c["calf_number"]).strip()
                        break
            msg = "השינויים נשמרו · บันทึกแล้ว" if request.query_params.get("ok") else ""
            return _set_token_cookie(HTMLResponse(_render_calf_edit_form(r, msg), headers=NO_CACHE_HDR), acc["token"])

        # POST
        if acc["blocked"]:
            return _deny_page(edit_mode=True)
        if not rec_id:
            return RedirectResponse("/app/avidan/calf-edit", status_code=303)
        fd = await request.form()
        b = {k: (v if isinstance(v, str) else "") for k, v in fd.items()}
        with conn.cursor() as cur:
            cur.execute("SELECT worker, weight_kg FROM avidan_calf_weighings WHERE id = %s", (rec_id,))
            orig = cur.fetchone()
            if not orig:
                raise HTTPException(status_code=404, detail="Record not found")
            w = _num_or_none(b.get("weight_kg"))
            eff_w = w if (w is not None and 0 < w < 400) else float(orig["weight_kg"])
            eff_worker = _clean_str(b.get("worker"), 60) or _clean_str(orig.get("worker"), 60) or acc["worker"]
            cur.execute(
                """
                UPDATE avidan_calf_weighings SET
                    weigh_date=%s, weigh_time=%s, calf_number=%s, dam_number=%s,
                    worker=%s, note=%s, sex=%s, breed=%s, weight_kg=%s,
                    colostrum_dam=%s, colostrum_date=%s, colostrum_time=%s, colostrum_brix=%s, colostrum_liters=%s,
                    colostrum2_dam=%s, colostrum2_date=%s, colostrum2_time=%s, colostrum2_brix=%s, colostrum2_liters=%s,
                    serum_brix=%s
                WHERE id = %s
                """,
                (
                    str(b.get("weigh_date") or "")[:10],
                    _clean_str(b.get("weigh_time"), 5),
                    _clean_str(b.get("calf_number"), 20),
                    _clean_str(b.get("dam_number"), 20),
                    eff_worker,
                    _clean_str(b.get("note"), 200),
                    str(b.get("sex") or "") if str(b.get("sex") or "") in ("F", "M") else "",
                    str(b.get("breed") or "") if str(b.get("breed") or "") in ("dairy", "beef") else "",
                    eff_w,
                    _clean_str(b.get("colostrum_dam"), 20),
                    str(b.get("colostrum_date") or "")[:10],
                    _clean_str(b.get("colostrum_time"), 5),
                    _num_or_none(b.get("colostrum_brix")),
                    _num_or_none(b.get("colostrum_liters")),
                    _clean_str(b.get("colostrum2_dam"), 20),
                    str(b.get("colostrum2_date") or "")[:10],
                    _clean_str(b.get("colostrum2_time"), 5),
                    _num_or_none(b.get("colostrum2_brix")),
                    _num_or_none(b.get("colostrum2_liters")),
                    _num_or_none(b.get("serum_brix")),
                    rec_id,
                ),
            )
        conn.commit()
        tok_q = f"&k={quote(acc['token'])}" if acc["token"] else ""
        return RedirectResponse(f"/app/avidan/calf-edit-form?id={quote(rec_id)}&ok=1{tok_q}", status_code=303, headers=NO_CACHE_HDR)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 4. Calf ADG Report (/app/avidan/calf-adg)
# ---------------------------------------------------------------------------

@router.get("/app/avidan/calf-adg", response_class=HTMLResponse)
def avidan_calf_adg(request: Request):
    cfg = _get_avidan_app_settings("avidan_adg")
    adg_lo = _setting_int(cfg, "target_adg_lo", TARGET_ADG_LO)
    adg_hi = max(adg_lo + 50, _setting_int(cfg, "target_adg_hi", TARGET_ADG_HI))
    heavy_birth_kg = _setting_float(cfg, "heavy_birth_kg", 42.0)
    adg_title = str(cfg.get("title") or "").strip() or "תוספת משקל יומית · עגלות"
    conn = _avidan_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM avidan_calf_weighings ORDER BY weigh_date ASC, created_at ASC LIMIT 2000")
            rows = [dict(r) for r in cur.fetchall()]

        by_calf: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            c = str(r.get("calf_number") or "").strip()
            if c:
                by_calf.setdefault(c, []).append(r)

        dates = sorted({str(r.get("weigh_date") or "")[:10] for r in rows if r.get("weigh_date")})
        latest_date = dates[-1] if dates else ""
        # Support both latest-date view (default, identical to BakAI-1) and ?all=1 (all calves with 2+ weighings)
        show_all = request.query_params.get("all") == "1"

        pairs: list[dict[str, Any]] = []
        missing: list[dict[str, Any]] = []
        for c, lst in by_calf.items():
            lst_sorted = sorted(lst, key=lambda x: str(x.get("weigh_date") or ""))
            last = lst_sorted[-1]
            last_d = str(last.get("weigh_date") or "")[:10]
            if (not show_all) and latest_date and last_d != latest_date:
                continue
            first = lst_sorted[0]
            if len(lst_sorted) < 2 or str(first.get("stage") or "") != "birth":
                if not show_all or len(lst_sorted) >= 1:
                    missing.append({"calf": c, "w": float(last.get("weight_kg") or 0), "n": len(lst_sorted)})
                continue
            d = _days_between(first.get("weigh_date"), last.get("weigh_date")) or 0
            w0 = float(first.get("weight_kg") or 0)
            w1 = float(last.get("weight_kg") or 0)
            adg = round(((w1 - w0) / d) * 1000) if d > 0 else 0
            pairs.append({"calf": c, "d": d, "w0": w0, "w1": w1, "adg": adg, "d0": str(first.get("weigh_date") or "")[:10], "d1": last_d})

        pairs.sort(key=lambda x: x["adg"], reverse=True)
        avg = round(sum(p["adg"] for p in pairs) / len(pairs)) if pairs else 0
        below = sum(1 for p in pairs if p["adg"] < adg_lo)
        neg = [p for p in pairs if p["adg"] < 0]
        heavy = [p for p in pairs if p["w0"] > heavy_birth_kg]

        max_adg = max([adg_hi] + [max(0, p["adg"]) for p in pairs])
        lo_pct = round((adg_lo / max_adg) * 100)
        hi_pct = round((adg_hi / max_adg) * 100)

        bars_html = ""
        for p in pairs:
            w_pct = round((max(0, p["adg"]) / max_adg) * 100)
            cls = " bad" if p["adg"] < 0 else (" warn" if p["adg"] < adg_lo else "")
            vcls = " bad" if p["adg"] < 0 else ""
            bars_html += (
                f'<div class="row"><div class="lb">{_esc(p["calf"])}</div>'
                f'<div class="trk"><div class="band" style="right:{lo_pct}%;width:{max(1, hi_pct - lo_pct)}%"></div>'
                f'<div class="fill{cls}" style="width:{w_pct}%"></div></div>'
                f'<div class="vl{vcls}">{"+" if p["adg"] > 0 else ""}{p["adg"]} ג׳</div></div>'
            )

        table_rows = "".join(
            f'<tr><td class="c">{_cow_link(p["calf"])}</td><td class="n">{_dm_short(p["d0"])} · {p["w0"]}</td>'
            f'<td class="n">{p["w1"]}</td><td class="n">{p["d"]}</td>'
            f'<td class="g {"neg" if p["adg"] < 0 else "pos"}">{"+" if p["adg"] > 0 else ""}{p["adg"]}</td></tr>'
            for p in pairs
        )

        flags: list[str] = []
        for p in neg:
            flags.append(f'עגלה {p["calf"]}: {p["w0"]} ק״ג ← {p["w1"]} ק״ג ב-{p["d"]} יום, ירידה של {abs(p["w1"] - p["w0"]):.1f} ק״ג. כמעט בוודאות מספר עגלה שגוי באחת השקילות או תקלת שקילה.')
        for p in heavy:
            flags.append(f'עגלה {p["calf"]} נרשמה בלידה {p["w0"]} ק״ג, גבוה מאוד לעגלה (30 עד 40 ק״ג). ייתכן שהוקלד בטעות.')

        toggle_url = "/app/avidan/calf-adg" if show_all else "/app/avidan/calf-adg?all=1"
        toggle_txt = "הצג רק את יום השקילה האחרון" if show_all else "הצג את כל העגלות עם 2 שקילות (כל התאריכים)"
        flags_html = (
            '<h2>לבדיקה</h2><div class="card"><ul>' + "".join(f"<li>{_esc(x)}</li>" for x in flags) + "</ul></div>"
            if flags
            else ""
        )
        missing_html = (
            '<h2>בלי שקילת לידה</h2><div class="card"><ul>'
            + "".join(f'<li>עגלה {_esc(m["calf"])} נשקלה {m["w"]} ק״ג ואין לה שקילת לידה במערכת.</li>' for m in missing)
            + "</ul></div>"
            if missing
            else ""
        )

        html_out = f"""<!DOCTYPE html><html lang="he" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>תמ״י עגלות · {_esc(_dm_short(latest_date))}</title>
<style>body{{margin:0;font-family:-apple-system,"Segoe UI",Rubik,Arial,sans-serif;background:#f1f5f2;color:#12211c;padding:12px 10px 36px}}
.wrap{{max-width:660px;margin:0 auto}}a.back{{display:block;text-align:center;text-decoration:none;padding:11px;border-radius:12px;background:#eef3f0;color:#12362c;font-size:15px;font-weight:800;margin-bottom:10px}}
h1{{font-size:21px;margin:2px 0 3px}}.sub{{font-size:13px;color:#4a6b5c;margin-bottom:12px}}
.kpi{{display:grid;grid-template-columns:1fr 1fr;gap:9px;margin-bottom:14px}}
.k{{background:#fff;border:1px solid #dfe8e3;border-radius:14px;padding:12px}}.k .v{{font-size:25px;font-weight:900;color:#0f5132;line-height:1.1}}
.k .l{{font-size:12px;color:#4a6b5c;font-weight:700;margin-top:3px}}.k.bad .v{{color:#b3261e}}
h2{{font-size:16px;margin:18px 0 8px;color:#0f5132}}.card{{background:#fff;border:1px solid #dfe8e3;border-radius:14px;padding:12px}}
.row{{display:flex;align-items:center;gap:8px;margin-bottom:9px}}.row .lb{{width:64px;font-size:13px;font-weight:900;color:#12362c;flex:0 0 auto}}
.trk{{flex:1;height:20px;background:#eef3f0;border-radius:10px;position:relative;overflow:hidden}}
.band{{position:absolute;top:0;bottom:0;background:#d8ecdf}}.fill{{position:absolute;top:0;bottom:0;right:0;background:#2f8f6b;border-radius:10px}}
.fill.bad{{background:#b3261e}}.fill.warn{{background:#c98a12}}.row .vl{{width:74px;text-align:left;font-size:12.5px;font-weight:900;color:#0f5132;flex:0 0 auto}}.row .vl.bad{{color:#b3261e}}
table{{width:100%;border-collapse:collapse;font-size:12.5px}}th{{background:#eef3f0;font-size:11px;color:#12362c;padding:6px;text-align:right;border-bottom:1.5px solid #cfe0d7}}
td{{padding:6px;border-bottom:1px solid #eef2f0}}td.c{{font-weight:900;color:#0f5132;font-size:14px}}td.n{{text-align:center}}td.g{{font-weight:800;text-align:center}}
.neg{{color:#b3261e}}.pos{{color:#0f5132}}ul{{margin:6px 0 0;padding:0 18px 0 0}}li{{font-size:13.5px;line-height:1.6;margin-bottom:5px}}
.note{{font-size:12px;color:#5b7a6b;margin-top:7px;text-align:center}}.legend{{display:flex;gap:12px;justify-content:center;font-size:11.5px;color:#5b7a6b;margin-top:8px}}
.dot{{display:inline-block;width:9px;height:9px;border-radius:3px;margin-left:4px}}.ver{{text-align:center;font-size:11px;color:#9aa8a2;margin-top:14px}}.print-btn{{display:inline-block;padding:8px 14px;border-radius:10px;border:1px solid #cfe0d7;background:#fff;color:#12362c;font-size:13px;font-weight:800;font-family:inherit;cursor:pointer;margin-bottom:8px}}@media print{{.back,.no-print{{display:none!important}}body{{background:#fff}}.wrap{{max-width:none;padding:0}}@page{{size:A4 portrait;margin:10mm}}}}</style></head><body><div class="wrap">
<div class="no-print" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:4px;">
<a class="back" href="/app/avidan/calf-view">→ חזרה לדוח השקילות</a>
<a class="back" style="background:#fff;border:1px solid #cfe0d7;font-size:13px" href="{toggle_url}">{toggle_txt}</a>
<button type="button" class="print-btn" onclick="window.print()">🖨️ הדפס דוח</button>
</div>
<h1>{_esc(adg_title)}</h1>
<div class="sub">שקילת לידה מול שקילת אמצע · {"כל התאריכים" if show_all else _esc(_dm_short(latest_date))} · {AVIDAN_FARM_LABEL}</div>
<div class="kpi">
<div class="k"><div class="v">{len(pairs)}</div><div class="l">עגלות עם שתי שקילות</div></div>
<div class="k"><div class="v">{avg}</div><div class="l">תמ״י ממוצע, ג׳ ליום</div></div>
<div class="k{" bad" if below else ""}"><div class="v">{below}</div><div class="l">מתחת ל-{adg_lo} ג׳</div></div>
<div class="k"><div class="v">{len(missing)}</div><div class="l">בלי שקילת לידה</div></div>
</div>
<h2>תמ״י לכל עגלה</h2>
<div class="card">{bars_html or '<div class="note">אין עדיין זוגות שקילות</div>'}
<div class="legend"><span><span class="dot" style="background:#d8ecdf"></span>יעד {adg_lo} עד {adg_hi} ג׳ ליום</span></div></div>
<h2>הנתונים</h2>
<div class="card"><table><thead><tr><th>עגלה</th><th style="text-align:center">לידה</th><th style="text-align:center">אחרונה</th><th style="text-align:center">ימים</th><th style="text-align:center">תמ״י</th></tr></thead>
<tbody>{table_rows or '<tr><td colspan="5" style="text-align:center;color:#6b7a86;padding:14px">אין נתונים</td></tr>'}</tbody></table>
<div class="note">משקל בק״ג · תמ״י בגרם ליום</div></div>
{flags_html}
{missing_html}
<div class="ver">BakAI-II · מתעדכן בכל טעינה</div>
</div></body></html>"""
        return HTMLResponse(html_out, headers=NO_CACHE_HDR)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 5. Colostrum Form & Report (/app/avidan/colostrum-form, /colostrum-report)
# ---------------------------------------------------------------------------

COLOSTRUM_CSS = (
    'body{margin:0;font-family:-apple-system,"Segoe UI",Rubik,Arial,sans-serif;background:#f1f5f2;color:#12211c;padding:12px 10px 40px}'
    '.wrap{max-width:640px;margin:0 auto}h1{font-size:22px;margin:2px 0 3px}.sub{font-size:14px;color:#4a6b5c;margin-bottom:12px}'
    'a.back{display:block;text-align:center;text-decoration:none;padding:12px;border-radius:12px;background:#eef3f0;color:#12362c;font-size:16px;font-weight:800;margin-bottom:10px}'
    '.card{background:#fff;border:1px solid #dfe8e3;border-radius:14px;padding:13px;margin-bottom:10px}'
    '.lbl{font-size:16px;font-weight:700;margin-bottom:7px;display:flex;justify-content:space-between;gap:8px}.th{font-size:15px;color:#2f6f57;font-weight:600}'
    'input{width:100%;font-size:20px;padding:12px 10px;border:2px solid #cfdcd5;border-radius:11px;background:#fff;font-family:inherit;box-sizing:border-box}'
    '.seg{display:flex;gap:9px}.seg label{flex:1;display:flex;align-items:center;justify-content:center;gap:7px;font-size:16px;font-weight:700;padding:12px;border:2px solid #cfdcd5;border-radius:11px;background:#fff;line-height:1.3}'
    '.seg input{width:20px;height:20px}.seg label span small{display:block;font-size:13px;color:#2f6f57;font-weight:700}'
    'button.go{width:100%;font-size:19px;font-weight:800;padding:16px;border:0;border-radius:13px;background:#0f5132;color:#fff;font-family:inherit;margin-top:4px}'
    '.msg{margin:10px 0;font-size:15px;font-weight:800;padding:11px;border-radius:11px;display:none}'
    '.msg.ok{display:block;background:#e8f5ec;border:1px solid #b7e0c4;color:#17663c}.msg.bad{display:block;background:#fdecea;border:1px solid #f0c9c6;color:#b3261e}'
    '.rule{background:#fff8e6;border:1px solid #f0dca8;border-radius:12px;padding:11px 13px;font-size:13.5px;line-height:1.6;margin-bottom:10px}'
    '.rule b{color:#8a5a00}.rule .th{display:block;margin-top:4px;color:#2f6f57}h2{font-size:17px;margin:18px 0 8px;color:#0f5132}'
    'table{width:100%;border-collapse:collapse;background:#fff;border:1px solid #dfe8e3;border-radius:12px;overflow:hidden;font-size:14px}'
    'th{background:#eef3f0;font-size:11.5px;padding:8px 4px;color:#0f5132;line-height:1.35}th small{display:block;font-size:11px;color:#2f6f57;font-weight:700}'
    'td{padding:8px 4px;border-top:1px solid #eef3f0;text-align:center;vertical-align:top}td.cow{font-weight:900;font-size:16px;color:#0f5132;line-height:1.25}'
    'td.cow small{display:block;font-size:11px;color:#2f6f57;font-weight:700}td.nt{text-align:right;font-size:12.5px;color:#3f4f5a;line-height:1.35}'
    'td.nt small{display:block;font-size:11.5px;color:#2f6f57}.b-ok{color:#0a7d55;font-weight:800}.b-low{color:#b3261e;font-weight:800}'
    'tr.d td{background:#12362c;color:#fff;font-weight:800;text-align:right;padding:7px 10px;font-size:13.5px}'
    'tr.d td span{font-weight:700;color:#cfe6da;font-size:12.5px}.empty{padding:22px;color:#6b7a86;text-align:center}'
    '.ver{text-align:center;font-size:11px;color:#9aa8a2;margin-top:14px}.mini{background:transparent;border:0;padding:0 2px;margin-bottom:12px}'
    '.mini .lbl{font-size:13.5px;font-weight:700;color:#5b7a6b;margin-bottom:5px}.chips{display:flex;flex-wrap:wrap;gap:6px}'
    '.chips label{display:inline-flex;align-items:center;gap:5px;font-size:13px;font-weight:700;padding:7px 11px;border:1.5px solid #d5e2db;border-radius:20px;background:#fff;color:#3f4f5a;line-height:1.2}'
    '.chips input{width:14px;height:14px;margin:0;flex:0 0 auto}.chips label small{display:inline;font-size:11.5px;color:#2f6f57;font-weight:700}'
)


def _note_th(he: str) -> str:
    for h, t in COLOSTRUM_NOTES:
        if h == he:
            return t
    return ""


def _render_colostrum_form(rows: list[dict[str, Any]], msg: str, worker: str, bad: bool) -> str:
    today = _il_today()
    by_date: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_date.setdefault(str(r.get("log_date") or ""), []).append(r)

    body_parts: list[str] = []
    for d in sorted(by_date.keys(), reverse=True):
        lst = sorted(by_date[d], key=lambda x: str(x.get("milking_session") or ""))
        tot = round(sum(float(x.get("quantity_liters") or 0) for x in lst), 1)
        body_parts.append(f'<tr class="d"><td colspan="6">{_esc(_dm_short(d))} · סה״כ {tot} ליטר <span>· รวม {tot} ลิตร</span></td></tr>')
        for r in lst:
            q = r.get("quality_brix")
            qc = '<span style="color:#9aa8a2">—</span>' if q is None else (
                f'<span class="b-ok">{_esc(q)}%</span>' if float(q) >= GOOD_BRIX else f'<span class="b-low">{_esc(q)}%</span>'
            )
            nt = str(r.get("notes") or "")
            nth = _note_th(nt)
            ncls = ' class="b-low"' if ("דמי" in nt or "דלקתי" in nt) else ""
            cows_txt = [x.strip() for x in str(r.get("cow_number") or "").split(",") if x.strip()]
            ncows = int(r.get("cow_count") or len(cows_txt) or 1)
            share = _per_cow(float(r.get("quantity_liters") or 0), ncows)
            cow_cell = " + ".join(_cow_link(c) for c in cows_txt) if cows_txt else _cow_link(r.get("cow_number"))
            if ncows > 1:
                cow_cell += f"<small>{ncows} פרות · {share} ליטר לפרה</small>"
            sess_cell = "ערב<br><small>เย็น</small>" if r.get("milking_session") == "evening" else "בוקר<br><small>เช้า</small>"
            body_parts.append(
                f'<tr><td class="cow">{cow_cell}</td><td>{_esc(r.get("quantity_liters"))}</td><td>{qc}</td>'
                f'<td>{sess_cell}</td><td class="nt"><span{ncls}>{_esc(nt or "—")}</span>'
                f'{f"<small>{_esc(nth)}</small>" if nth else ""}</td><td>{_esc(r.get("worker") or "")}</td></tr>'
            )
    if not body_parts:
        body_parts.append('<tr><td colspan="6" class="empty">אין רשומות עדיין · ยังไม่มีข้อมูล</td></tr>')

    today_tot = round(sum(float(r.get("quantity_liters") or 0) for r in rows if str(r.get("log_date") or "") == today), 1)
    notes_opts = "".join(
        f'<label><input type="radio" name="notes" value="{_esc(he)}"{" checked" if i == 0 else ""}><span>{_esc(he)}<small>{_esc(th)}</small></span></label>'
        for i, (he, th) in enumerate(COLOSTRUM_NOTES)
    )
    msg_cls = ("bad" if bad else "ok") if msg else ""
    return f"""<!DOCTYPE html><html lang="he" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>קולוסטרום מאמהות · นมน้ำเหลือง</title>
<style>{COLOSTRUM_CSS}</style></head><body><div class="wrap">
<a class="back" href="/app/avidan/">→ חזרה לתפריט אבידן · กลับหน้าแรก</a>
<h1>קולוסטרום מאמהות ממליטות</h1>
<div class="sub">นมน้ำเหลืองจากแม่ที่เพิ่งคลอด · {AVIDAN_FARM_LABEL} · {_esc(worker)}</div>
<div class="msg {msg_cls}">{_esc(msg)}</div>
<div class="rule"><b>קולוסטרום ראשון נחשב תקין מ-{int(GOOD_BRIX)}% ומעלה.</b> מתחת ל-{int(GOOD_BRIX)}% אין לתת אותו כקולוסטרום ראשון, ומעבירים אותו לתקן חלב שני (2).
<span class="th">น้ำนมเหลืองแรกถือว่าดีที่ {int(GOOD_BRIX)}% ขึ้นไป · ต่ำกว่า {int(GOOD_BRIX)}% ห้ามใช้เป็นน้ำนมเหลืองแรก</span></div>
<form method="post" action="/app/avidan/colostrum-form">
<div class="card"><div class="lbl"><span>מספר פרה / מספר פרות <span style="color:#b3261e">*</span></span><span class="th">หมายเลขแม่ (หลายแม่ได้)</span></div>
<input type="text" name="cow_number" inputmode="numeric" placeholder="1234 או 1234, 5678" required>
<div class="lbl" style="margin-top:6px;font-size:12px;color:#5b7a6b"><span>בתערובת: הזן את כל הפרות שנתנו, הכמות תתחלק שווה בין כולן</span><span class="th">ผสม: ใส่ทุกแม่ ปริมาณหารเท่ากัน</span></div></div>
<div class="card"><div class="lbl"><span>תאריך</span><span class="th">วันที่</span></div>
<input type="date" name="log_date" value="{today}"></div>
<div class="card"><div class="lbl"><span>חליבה <span style="color:#b3261e">*</span></span><span class="th">รอบรีดนม</span></div>
<div class="seg two"><label><input type="radio" name="milking_session" value="morning" checked><span>בוקר<small>เช้า</small></span></label>
<label><input type="radio" name="milking_session" value="evening"><span>ערב<small>เย็น</small></span></label></div></div>
<div class="card"><div class="lbl"><span>כמות קולוסטרום בליטרים <span style="color:#b3261e">*</span></span><span class="th">ปริมาณ ลิตร</span></div>
<input type="number" name="quantity_liters" inputmode="decimal" step="0.1" placeholder="0.0" required></div>
<div class="card"><div class="lbl"><span>איכות קולוסטרום · בריקס %</span><span class="th">คุณภาพ · บริกซ์ %</span></div>
<input type="number" name="quality_brix" inputmode="decimal" step="0.1" placeholder="%">
<div class="lbl" style="margin-top:6px;font-size:12px;color:#5b7a6b"><span>{int(GOOD_BRIX)}% ומעלה = קולוסטרום ראשון תקין</span><span class="th">{int(GOOD_BRIX)}% ขึ้นไป = ดี</span></div></div>
<div class="mini"><div class="lbl"><span>הערות</span><span class="th">หมายเหตุ</span></div>
<div class="chips">{notes_opts}</div></div>
<button class="go" type="submit">שמור · บันทึก</button>
</form>
<a class="back" style="margin-top:12px;background:#12362c;color:#fff" href="/app/avidan/colostrum-report">דוח קולוסטרום גרפי · รายงานสรุป</a>
<h2>סה״כ היום: {today_tot} ליטר · รวมวันนี้</h2>
<table><thead><tr>
<th style="width:54px">פרה<small>แม่</small></th><th style="width:50px">ליטר<small>ลิตร</small></th>
<th style="width:50px">בריקס<small>บริกซ์</small></th><th style="width:52px">חליבה<small>รอบรีด</small></th>
<th>הערות<small>หมายเหตุ</small></th><th style="width:62px">עובד<small>พนักงาน</small></th>
</tr></thead><tbody>{"".join(body_parts)}</tbody></table>
<div class="ver">BakAI-II · {AVIDAN_FARM_LABEL}</div></div></body></html>"""


@router.api_route("/app/avidan/colostrum-form", methods=["GET", "POST"])
async def avidan_colostrum_form(request: Request):
    conn = _avidan_conn()
    try:
        acc = _access_state(conn, request)
        if acc["blocked"]:
            return _set_token_cookie(_deny_page(), acc["token"])

        msg = ""
        bad = False
        if request.method == "POST":
            fd = await request.form()
            cows = _parse_cows(str(fd.get("cow_number") or ""))
            qty = _num_or_none(fd.get("quantity_liters"))
            brix = _num_or_none(fd.get("quality_brix"))
            session = "evening" if str(fd.get("milking_session") or "morning") == "evening" else "morning"
            ldate = str(fd.get("log_date") or "")[:10] or _il_today()
            note_in = str(fd.get("notes") or "")
            note = note_in if any(h == note_in for h, _ in COLOSTRUM_NOTES) else ""
            if not cows:
                msg = "חסר מספר פרה · ไม่มีหมายเลขแม่"
                bad = True
            elif qty is None or qty <= 0:
                msg = "חסרה כמות · ไม่มีปริมาณ"
                bad = True
            else:
                worker = acc["worker"] or _cookie_val(request, "bkW")
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO avidan_colostrum_log
                            (farm_id, log_date, milking_session, cow_count, cow_number, quantity_liters, quality_brix, worker, notes)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (AVIDAN_FARM_ID, ldate, session, len(cows), ", ".join(cows), qty, brix, worker, note),
                    )
                conn.commit()
                if len(cows) > 1:
                    msg = f"נשמרו {len(cows)} פרות · {qty} ליטר · {_per_cow(qty, len(cows))} ליטר לפרה"
                else:
                    msg = f"נשמר {cows[0]} · {qty} ליטר · บันทึกแล้ว"
                if brix is not None and brix < GOOD_BRIX:
                    msg += f" · {brix}% מתחת ל-{int(GOOD_BRIX)}% — להעביר לתקן חלב שני (2)"

        with conn.cursor() as cur:
            cur.execute("SELECT * FROM avidan_colostrum_log ORDER BY log_date DESC, created_at DESC LIMIT 200")
            rows = [dict(r) for r in cur.fetchall()]
        return _set_token_cookie(
            HTMLResponse(_render_colostrum_form(rows, msg, acc["worker"], bad), headers=NO_CACHE_HDR),
            acc["token"],
        )
    finally:
        conn.close()


@router.get("/app/avidan/colostrum-report", response_class=HTMLResponse)
def avidan_colostrum_report(request: Request):
    cfg = _get_avidan_app_settings("avidan_colostrum")
    good_brix = _setting_float(cfg, "good_brix", GOOD_BRIX)
    col_title = str(cfg.get("title") or "").strip() or "דוח קולוסטרום מאמהות · סיכום ביניים"
    conn = _avidan_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM avidan_colostrum_log ORDER BY log_date DESC, created_at DESC LIMIT 500")
            rows = [dict(r) for r in cur.fetchall()]

        recs = []
        for r in rows:
            cows = [x.strip() for x in str(r.get("cow_number") or "").split(",") if x.strip()]
            n = int(r.get("cow_count") or len(cows) or 1)
            qty = float(r.get("quantity_liters") or 0)
            brix = None if r.get("quality_brix") is None else float(r["quality_brix"])
            recs.append({
                "cows": cows, "n": n, "qty": qty, "share": qty / n, "brix": brix,
                "date": str(r.get("log_date") or ""), "session": str(r.get("milking_session") or "morning"),
            })

        n_rec = len(recs)
        total_l = sum(r["qty"] for r in recs)
        cow_sessions = sum(r["n"] for r in recs)
        avg_share = (total_l / cow_sessions) if cow_sessions else 0.0
        with_brix = [r for r in recs if r["brix"] is not None]
        avg_brix = (sum(r["brix"] for r in with_brix) / len(with_brix)) if with_brix else 0.0
        brix_qty = sum(r["qty"] for r in with_brix)
        w_brix = (sum(r["brix"] * r["qty"] for r in with_brix) / brix_qty) if brix_qty else 0.0
        good = sum(1 for r in with_brix if r["brix"] >= good_brix)
        good_pct = round((good / len(with_brix)) * 100) if with_brix else 0
        min_b = min((r["brix"] for r in with_brix), default=0.0)
        max_b = max((r["brix"] for r in with_brix), default=0.0)

        per_cow_cnt: dict[str, int] = {}
        for r in recs:
            for c in r["cows"]:
                per_cow_cnt[c] = per_cow_cnt.get(c, 0) + 1
        multi = sum(1 for v in per_cow_cnt.values() if v > 1)
        hist: dict[int, int] = {}
        for v in per_cow_cnt.values():
            hist[v] = hist.get(v, 0) + 1

        by_s = {"morning": {"l": 0.0, "n": 0}, "evening": {"l": 0.0, "n": 0}}
        for r in recs:
            k = "evening" if r["session"] == "evening" else "morning"
            by_s[k]["l"] += r["qty"]
            by_s[k]["n"] += r["n"]
        mix_cnt = sum(1 for r in recs if r["n"] > 1)

        def render_bars(items: list[dict[str, Any]], max_v: float, threshold: float | None = None) -> str:
            m = max_v if max_v > 0 else 1.0
            out = []
            for it in items:
                w = max(3, round((it["value"] / m) * 100))
                mk = f'<div class="mark" style="right:{round((threshold / m) * 100)}%"></div>' if threshold else ""
                low_cls = " low" if it.get("low") else ""
                sub_html = f'<small>{_esc(it["sub"])}</small>' if it.get("sub") else ""
                out.append(
                    f'<div class="row"><div class="lb">{_esc(it["label"])}{sub_html}</div>'
                    f'<div class="trk">{mk}<div class="fill{low_cls}" style="width:{w}%"></div></div>'
                    f'<div class="vl">{_esc(it["txt"])}</div></div>'
                )
            return "".join(out)

        liters_items = [
            {"label": " + ".join(r["cows"]), "sub": _dm_short(r["date"]) + (f' · {r["n"]} פרות' if r["n"] > 1 else ""), "value": r["qty"], "txt": f'{_r1(r["qty"])} ל'}
            for r in reversed(recs)
        ]
        brix_items = [
            {"label": " + ".join(r["cows"]), "sub": _dm_short(r["date"]), "value": r["brix"], "txt": f'{_r1(r["brix"])}%', "low": r["brix"] < good_brix}
            for r in reversed(with_brix)
        ]
        m_avg = (by_s["morning"]["l"] / by_s["morning"]["n"]) if by_s["morning"]["n"] else 0.0
        e_avg = (by_s["evening"]["l"] / by_s["evening"]["n"]) if by_s["evening"]["n"] else 0.0
        sess_items = [
            {"label": "בוקר", "sub": f'{by_s["morning"]["n"]} חליבות', "value": m_avg, "txt": f"{_r1(m_avg)} ל"},
            {"label": "ערב", "sub": f'{by_s["evening"]["n"]} חליבות', "value": e_avg, "txt": f"{_r1(e_avg)} ל"},
        ]
        hist_items = [
            {"label": f'{k} חליב{"ות" if k > 1 else "ה"}', "sub": "", "value": hist[k], "txt": f"{hist[k]} פרות"}
            for k in sorted(hist.keys())
        ]

        conclusions: list[str] = []
        if n_rec:
            conclusions.append(f"נאספו {n_rec} רשומות על {len(per_cow_cnt)} פרות, {cow_sessions} חליבות בסך הכול.")
            conclusions.append(f'כמות: {_r1(total_l)} ליטר בסך הכול, בממוצע {_r1(avg_share)} ליטר לפרה בחליבה (טווח {_r1(min(r["share"] for r in recs))} עד {_r1(max(r["share"] for r in recs))} ליטר).')
            if with_brix:
                conclusions.append(f"איכות: ממוצע {_r1(avg_brix)}% (משוקלל {_r1(w_brix)}%), טווח {_r1(min_b)}%–{_r1(max_b)}%. {good_pct}% מעל {_r1(good_brix)}%.")
            conclusions.append(f"חליבות לפרה: {multi} פרות נרשמו ביותר מחליבה אחת; תערובות: {mix_cnt} מתוך {n_rec} רשומות.")
            if by_s["morning"]["n"] and by_s["evening"]["n"]:
                conclusions.append(f"בוקר מול ערב: {_r1(m_avg)} ליטר בבוקר מול {_r1(e_avg)} בערב.")
        else:
            conclusions.append("אין עדיין נתוני קולוסטרום במערכת.")

        html_out = f"""<!DOCTYPE html><html lang="he" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>דוח קולוסטרום · סיכום</title>
<style>body{{margin:0;font-family:-apple-system,"Segoe UI",Rubik,Arial,sans-serif;background:#f1f5f2;color:#12211c;padding:12px 10px 40px}}
.wrap{{max-width:700px;margin:0 auto}}a.back{{display:block;text-align:center;text-decoration:none;padding:11px;border-radius:12px;background:#eef3f0;color:#12362c;font-size:15px;font-weight:800;margin-bottom:12px}}
h1{{font-size:22px;margin:2px 0 3px}}.sub{{font-size:13.5px;color:#4a6b5c;margin-bottom:12px}}
.kpi{{display:grid;grid-template-columns:1fr 1fr;gap:9px;margin-bottom:14px}}.k{{background:#fff;border:1px solid #dfe8e3;border-radius:14px;padding:12px}}
.k .v{{font-size:26px;font-weight:900;color:#0f5132;line-height:1.1}}.k .l{{font-size:12.5px;color:#4a6b5c;font-weight:700;margin-top:3px}}.k .th{{font-size:11.5px;color:#2f6f57}}
h2{{font-size:17px;margin:20px 0 8px;color:#0f5132}}h2 span{{font-size:12.5px;color:#2f6f57;font-weight:700}}
.card{{background:#fff;border:1px solid #dfe8e3;border-radius:14px;padding:12px}}.row{{display:flex;align-items:center;gap:8px;margin-bottom:8px}}
.row .lb{{width:104px;font-size:12.5px;font-weight:800;color:#12362c;line-height:1.2;flex:0 0 auto}}.row .lb small{{display:block;font-size:10.5px;color:#5b7a6b;font-weight:700}}
.trk{{flex:1;height:18px;background:#eef3f0;border-radius:9px;position:relative;overflow:hidden}}.fill{{height:100%;border-radius:9px;background:#2f8f6b}}.fill.low{{background:#b3261e}}
.mark{{position:absolute;top:-3px;bottom:-3px;width:2px;background:#b3261e;opacity:.75}}.row .vl{{width:62px;text-align:left;font-size:13px;font-weight:900;color:#0f5132;flex:0 0 auto}}
.legend{{font-size:11.5px;color:#5b7a6b;margin-top:6px;text-align:center}}ul{{margin:6px 0 0;padding:0 18px 0 0}}li{{font-size:14px;line-height:1.65;margin-bottom:5px}}
.empty{{padding:20px;text-align:center;color:#6b7a86}}.ver{{text-align:center;font-size:11px;color:#9aa8a2;margin-top:14px}}</style></head><body><div class="wrap">
<a class="back" href="/app/avidan/colostrum-form">→ חזרה להזנת קולוסטרום · กลับ</a>
<h1>{_esc(col_title)}</h1>
<div class="sub">{AVIDAN_FARM_LABEL} · {n_rec} רשומות · {len(per_cow_cnt)} פרות · {cow_sessions} חליבות</div>
<div class="kpi">
<div class="k"><div class="v">{_r1(total_l)}</div><div class="l">ליטר בסך הכול</div><div class="th">ลิตรรวม</div></div>
<div class="k"><div class="v">{_r1(avg_share)}</div><div class="l">ליטר לפרה בחליבה</div><div class="th">ลิตร/แม่/รอบ</div></div>
<div class="k"><div class="v">{_r1(avg_brix)}%</div><div class="l">בריקס ממוצע</div><div class="th">บริกซ์เฉลี่ย</div></div>
<div class="k"><div class="v">{good_pct}%</div><div class="l">מעל {_r1(good_brix)}% · תקין</div><div class="th">มากกว่า {_r1(good_brix)}%</div></div>
</div>
<h2>כמות לכל רשומה <span>· ปริมาณแต่ละครั้ง</span></h2>
<div class="card">{render_bars(liters_items, max([1.0] + [r["qty"] for r in recs])) if n_rec else '<div class="empty">אין נתונים</div>'}</div>
<h2>איכות · בריקס % <span>· คุณภาพ</span></h2>
<div class="card">{render_bars(brix_items, max(35.0, max_b), good_brix) if with_brix else '<div class="empty">אין מדידות בריקס</div>'}
<div class="legend">הקו האדום = {_r1(good_brix)}% · เส้นแดง = {_r1(good_brix)}%</div></div>
<h2>בוקר מול ערב <span>· เช้า เทียบ เย็น</span></h2>
<div class="card">{render_bars(sess_items, max(1.0, m_avg, e_avg))}</div>
<h2>חליבות לפרה <span>· จำนวนรอบต่อแม่</span></h2>
<div class="card">{render_bars(hist_items, max([1.0] + [it["value"] for it in hist_items])) if hist_items else '<div class="empty">אין נתונים</div>'}</div>
<h2>מסקנות ביניים</h2>
<div class="card"><ul>{"".join(f"<li>{_esc(c)}</li>" for c in conclusions)}</ul></div>
<div class="ver">BakAI-II · מתעדכן בכל טעינה</div>
</div></body></html>"""
        return HTMLResponse(html_out, headers=NO_CACHE_HDR)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 6. Unified Group Moves (/app/avidan/move-forms) & Dry Moves (/app/avidan/dry-move-form)
# ---------------------------------------------------------------------------

MOVE_CSS = (
    'body{margin:0;font-family:-apple-system,"Segoe UI",Rubik,Arial,sans-serif;background:#eef3f0;color:#12211c;padding:10px 9px 34px}'
    '.wrap{max-width:640px;margin:0 auto}h1{font-size:21px;margin:0 0 2px}.hth{font-size:17px;color:#2f6f57;font-weight:700;margin-bottom:6px}'
    '.sub{font-size:15px;color:#41604f;margin-bottom:12px}.sec{border-radius:14px;overflow:hidden;margin-bottom:14px;background:#fff;border:2px solid #dbe6df}'
    '.hd{padding:11px 13px;color:#fff;font-size:17px;font-weight:800;display:flex;justify-content:space-between;gap:8px;align-items:baseline}'
    '.hd small{font-size:15px;font-weight:700;opacity:.95}.row{display:block;margin:0;border-bottom:1px solid #eef2f0}.row:last-of-type{border-bottom:0}'
    '.hit{display:flex;width:100%;gap:10px;align-items:center;background:#fff;border:0;padding:13px 12px;font-family:inherit;text-align:right;color:#12211c;cursor:pointer}'
    '.row.done .hit{background:#eaf7ef}.cow{font-size:26px;font-weight:900;min-width:78px}.meta{flex:1;font-size:14px;color:#4a6b5c;line-height:1.35}'
    '.meta b{font-size:15px;color:#12211c}.box{width:38px;height:38px;border:3px solid #9dbbb0;border-radius:9px;display:flex;align-items:center;justify-content:center;font-size:24px;color:#0f5132;font-weight:900;background:#fff}'
    '.row.done .box{background:#0f5132;color:#fff;border-color:#0f5132}.bar{height:9px;background:#dfe9e4;border-radius:6px;overflow:hidden;margin:10px 12px}'
    '.bar i{display:block;height:100%;background:#0f5132}.close{display:block;width:calc(100% - 24px);margin:10px 12px 12px;padding:13px;border:0;border-radius:11px;background:#0f5132;color:#fff;font-size:17px;font-weight:800;font-family:inherit;cursor:pointer}'
    '.top{background:#fff;border:2px solid #dbe6df;border-radius:14px;padding:12px;margin-bottom:12px}.tot{font-size:18px;font-weight:800}.who{font-size:14px;color:#4a6b5c}'
    '.wa{display:block;text-align:center;text-decoration:none;background:#25d366;color:#fff;font-weight:800;padding:13px;border-radius:12px;margin-top:10px;font-size:16px}'
    '.closed{padding:12px;text-align:center;color:#0f5132;font-weight:800;font-size:16px}.ver{text-align:center;font-size:11px;color:#9aa8a2;margin-top:14px}'
    'a.back{display:block;text-align:center;text-decoration:none;padding:10px;border-radius:11px;background:#eef3f0;color:#12362c;font-size:14px;font-weight:800;margin-bottom:10px}'
)


def _resolve_latest_batch(conn, table: str, prefix: str, requested: str | None) -> str:
    if requested:
        return requested.strip()
    with conn.cursor() as cur:
        cur.execute(f"SELECT DISTINCT batch_id FROM {table} WHERE batch_id LIKE %s ORDER BY batch_id DESC LIMIT 1", (prefix + "%",))
        row = cur.fetchone()
        if row and row.get("batch_id"):
            return str(row["batch_id"])
        cur.execute(f"SELECT DISTINCT batch_id FROM {table} ORDER BY batch_id DESC LIMIT 1")
        row2 = cur.fetchone()
        if row2 and row2.get("batch_id"):
            return str(row2["batch_id"])
    return f"{prefix}{_il_today()}"


def _sec_dirs(cfg_sections: list[dict[str, Any]], items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen = {f'{i.get("from_group")}>{i.get("to_group")}' for i in items}
    out = [d for d in cfg_sections if f'{d["from"]}>{d["to"]}' in seen]
    for i in items:
        f = str(i.get("from_group") or "")
        t = str(i.get("to_group") or "")
        if f and t and not any(d["from"] == f and d["to"] == t for d in out):
            out.append({"from": f, "to": t, "he": f"מ-{f} ל-{t}", "th": f"จาก {f} ไป {t}", "color": "#41546b"})
    return out


@router.api_route("/app/avidan/move-forms", methods=["GET", "POST"])
@router.api_route("/app/avidan/dry-move-form", methods=["GET", "POST"])
async def avidan_move_forms(request: Request):
    conn = _avidan_conn()
    try:
        is_dry_route = request.url.path.endswith("/dry-move-form")
        kind_q = "dry" if is_dry_route else ("calf" if request.query_params.get("kind") == "calf" else "dry")
        cfg = MOVE_CONFIGS[kind_q]
        table = cfg["table"]
        acc = _access_state(conn, request)
        who = acc["worker"] or _cookie_val(request, "bkW")
        batch_param = request.query_params.get("b") or request.query_params.get("batch")
        batch = _resolve_latest_batch(conn, table, cfg["prefix"], batch_param)
        self_url = "/app/avidan/dry-move-form" if is_dry_route else f"/app/avidan/move-forms?kind={kind_q}"
        b_amp = f"&b={quote(batch)}" if batch_param else ""
        if is_dry_route and batch_param:
            self_url = f"/app/avidan/dry-move-form?b={quote(batch)}"
        elif not is_dry_route:
            self_url = f"/app/avidan/move-forms?kind={kind_q}{b_amp}"

        if request.method == "POST":
            if acc["blocked"]:
                return _deny_page()
            fd = await request.form()
            act = str(fd.get("act") or "")
            tid = str(fd.get("id") or "")
            if act == "close":
                dir_parts = str(fd.get("dir") or "").split("|")
                if len(dir_parts) == 2:
                    fr, to = dir_parts
                    with conn.cursor() as cur:
                        cur.execute(
                            f"SELECT id, cow_number, done FROM {table} WHERE batch_id=%s AND from_group=%s AND to_group=%s ORDER BY sort_order ASC",
                            (batch, fr, to),
                        )
                        sec = [dict(r) for r in cur.fetchall()]
                        if sec and all(bool(i["done"]) for i in sec):
                            cur.execute(
                                f"UPDATE {table} SET section_closed=TRUE WHERE batch_id=%s AND from_group=%s AND to_group=%s",
                                (batch, fr, to),
                            )
                            cows = ", ".join(str(i["cow_number"]) for i in sec)
                            out_text = (
                                f'{cfg["label"]} · סיום קבוצה\n'
                                f'מ-{fr} ל-{to} הושלם · {len(sec)} בעלי חיים\n{cows}\n'
                                f'נסגר {_il_now_short()}{f" · מבצע {who}" if who else ""}'
                            )
                            cur.execute(
                                "INSERT INTO avidan_farm_outbox (text, kind, status, created_by_label) VALUES (%s, %s, 'wa_direct', %s)",
                                (out_text, cfg["kind"], "dryMoveForm" if is_dry_route else "moveForms"),
                            )
                            conn.commit()
                            wa_direct = f"https://wa.me/{YUVAL_WA_PHONE}?text={quote(out_text)}"
                            return RedirectResponse(wa_direct, status_code=303, headers=NO_CACHE_HDR)
                    conn.commit()
                return RedirectResponse(self_url, status_code=303, headers=NO_CACHE_HDR)
            if tid:
                with conn.cursor() as cur:
                    if act == "done":
                        cur.execute(
                            f"UPDATE {table} SET done=TRUE, done_at=%s, worker=%s WHERE id=%s",
                            (datetime.now(IL_TZ).isoformat(), who, tid),
                        )
                    else:
                        cur.execute(f"UPDATE {table} SET done=FALSE, done_at='' WHERE id=%s", (tid,))
                conn.commit()
            return RedirectResponse(self_url, status_code=303, headers=NO_CACHE_HDR)

        with conn.cursor() as cur:
            cur.execute(f"SELECT DISTINCT batch_id FROM {table} ORDER BY batch_id DESC LIMIT 20")
            all_batches = [str(r["batch_id"]) for r in cur.fetchall() if r.get("batch_id")]
            cur.execute(f"SELECT * FROM {table} WHERE batch_id=%s ORDER BY sort_order ASC, cow_number ASC LIMIT 400", (batch,))
            items = [dict(r) for r in cur.fetchall()]

        dirs = _sec_dirs(cfg["sections"], items)
        if request.query_params.get("json"):
            sec_out = []
            for d in dirs:
                s = [i for i in items if str(i.get("from_group")) == d["from"] and str(i.get("to_group")) == d["to"]]
                sec_out.append({
                    "dir": f'{d["from"]}->{d["to"]}',
                    "total": len(s),
                    "done": sum(1 for i in s if i.get("done")),
                    "closed": bool(s) and all(bool(i.get("section_closed")) for i in s),
                })
            return JSONResponse({
                "batch": batch,
                "total": len(items),
                "done": sum(1 for i in items if i.get("done")),
                "sections": sec_out,
            })

        total = len(items)
        done = sum(1 for i in items if i.get("done"))
        pct = round((done / total) * 100) if total else 0
        sections_html = []
        for d in dirs:
            s_items = [i for i in items if str(i.get("from_group")) == d["from"] and str(i.get("to_group")) == d["to"]]
            if not s_items:
                continue
            s_done = sum(1 for i in s_items if i.get("done"))
            all_done = s_done == len(s_items)
            closed = all(bool(i.get("section_closed")) for i in s_items)
            s_pct = round((s_done / len(s_items)) * 100)
            rows_h = []
            for it in s_items:
                is_d = bool(it.get("done"))
                if table == "avidan_dry_move_tasks":
                    dp = _esc(it.get("days_pregnant") if it.get("days_pregnant") is not None else "—")
                    meta = f'<b>{dp}</b> ימי הריון · ตั้งท้อง {dp} วัน<br>המלטה צפויה {_esc(it.get("due_date") or "")}'
                else:
                    meta = f'<b>{_esc(it.get("detail") or "")}</b><br>{_esc(it.get("detail2") or "")}'
                rows_h.append(
                    f'<form method="post" action="{_esc(self_url)}" class="row{" done" if is_d else ""}">'
                    f'<input type="hidden" name="id" value="{_esc(it["id"])}">'
                    f'<input type="hidden" name="act" value="{"undo" if is_d else "done"}">'
                    f'<button type="submit" class="hit"><span class="cow">{_esc(it.get("cow_number"))}</span>'
                    f'<span class="meta">{meta}</span><span class="box">{"✓" if is_d else ""}</span></button></form>'
                )
            if closed:
                sec_cows = ", ".join(str(i["cow_number"]) for i in s_items)
                sec_msg = f'{cfg["label"]} · סיום קבוצה\nמ-{d["from"]} ל-{d["to"]} הושלם · {len(s_items)} בעלי חיים\n{sec_cows}{f"\nמבצע: {who}" if who else ""}'
                sec_wa = f"https://wa.me/{YUVAL_WA_PHONE}?text={quote(sec_msg)}"
                close_btn = f'<div class="closed">נסגר · ปิดกลุ่มแล้ว ✓ &nbsp;<a href="{sec_wa}" style="color:#0f5132;text-decoration:underline">שלח שוב בוואטסאפ</a></div>'
            elif all_done:
                close_btn = (
                    f'<form method="post" action="{_esc(self_url)}"><input type="hidden" name="act" value="close">'
                    f'<input type="hidden" name="dir" value="{_esc(d["from"])}|{_esc(d["to"])}">'
                    f'<button class="close" type="submit">סיום קבוצה ושליחה בוואטסאפ · ปิดกลุ่มและส่ง WhatsApp ✓</button></form>'
                )
            else:
                close_btn = ""
            sections_html.append(
                f'<div class="sec"><div class="hd" style="background:{d["color"]}"><span>{_esc(d["he"])}</span>'
                f'<small>{_esc(d["th"])}</small></div><div class="bar"><i style="width:{s_pct}%"></i></div>'
                f'{"".join(rows_h)}{close_btn}</div>'
            )

        left = ", ".join(str(i["cow_number"]) for i in items if not i.get("done"))
        bdate = _batch_date_str(batch)
        wa_msg = f'{cfg["label"]} · {bdate}\nהושלמו {done} מתוך {total}\n{("נשארו: " + left) if left else "הכל הושלם ✓"}{f"\nמבצע: {who}" if who else ""}'
        wa_url = f"https://wa.me/{YUVAL_WA_PHONE}?text={quote(wa_msg)}"

        base_switch = "/app/avidan/dry-move-form?b=" if is_dry_route else f"/app/avidan/move-forms?kind={kind_q}&b="
        batch_picker = ""
        if len(all_batches) > 1:
            opts = "".join(
                f'<option value="{_esc(base_switch + quote(b))}"{" selected" if b == batch else ""}>{_esc(b)}</option>'
                for b in all_batches
            )
            batch_picker = f'<div style="margin:8px 0"><select onchange="location.href=this.value" style="width:100%;padding:9px;border-radius:10px;border:1.5px solid #cfdcd5;font-size:14px;font-weight:700">{opts}</select></div>'

        html_out = f"""<!DOCTYPE html><html lang="he" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{_esc(cfg["title"])}</title>
<style>{MOVE_CSS}</style></head><body><div class="wrap">
<div class="top-nav" style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:8px;flex-wrap:wrap">
<a class="back" style="margin:0" href="/app/avidan/">→ חזרה לתפריט אבידן · กลับหน้าแรก</a>
<a class="back" style="margin:0;color:#12362c;background:#e6f0ec;padding:5px 11px;border-radius:8px;font-size:13px;font-weight:800" href="/?farm=155100">🏠 חזרה לפורטל בקאי-2</a>
</div>
<div class="top">
<h1>{_esc(cfg["title"])}{f" · {bdate}" if bdate else ""}</h1>
<div class="hth">{_esc(cfg["title_th"])}</div>
<div class="sub">{_esc(cfg["sub"])}<br>{_esc(cfg["sub_th"])}</div>
{batch_picker}
<div class="tot">{done} / {total} הושלמו · เสร็จแล้ว</div>
<div class="bar" style="margin:8px 0 4px"><i style="width:{pct}%"></i></div>
<div class="who">{f"מבצע · ผู้ทำ: <b>{_esc(who)}</b>" if who else "לא זוהה עובד · ไม่ทราบชื่อ"}</div>
<a class="wa" href="{wa_url}">שלח ליובל סיכום · ส่งสรุปให้ Yuval</a>
</div>
{"".join(sections_html) or '<div class="top">אין רשומות להעברה באצווה זו · ไม่มีรายการ<br><small style="color:#5c6b78">ניתן לטעון/ליצור אצווה במסך הניהול (/app/avidan/admin)</small></div>'}
<div class="ver">{_esc(batch)} · BakAI-II {AVIDAN_FARM_LABEL}</div></div></body></html>"""
        return _set_token_cookie(HTMLResponse(html_out, headers=NO_CACHE_HDR), acc["token"])
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 7. Admin Console & Bulk Import / Management API (/app/avidan/admin, /api/farms/155100/avidan-apps/*)
# ---------------------------------------------------------------------------

def _gen_worker_token(length: int = 10) -> str:
    alpha = "23456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz"
    return "".join(secrets.choice(alpha) for _ in range(length))


@router.get("/api/farms/155100/avidan-apps/summary")
def avidan_apps_summary(request: Request, x_api_key: str | None = Header(default=None)):
    _require_avidan_admin(request, x_api_key)
    conn = _avidan_conn()
    try:
        counts: dict[str, int] = {}
        with conn.cursor() as cur:
            for tbl in (
                "avidan_calf_weighings",
                "avidan_calf_ref",
                "avidan_calf_dam_link",
                "avidan_colostrum_log",
                "avidan_group_move_tasks",
                "avidan_dry_move_tasks",
                "avidan_entry_access",
                "avidan_pending_serum",
                "avidan_farm_outbox",
                "avidan_collar_tasks",
                "avidan_worker_tasks",
            ):
                cur.execute(f"SELECT COUNT(*) AS cnt FROM {tbl}")
                counts[tbl] = int((cur.fetchone() or {}).get("cnt") or 0)
            cur.execute("SELECT id, kind, name, token, active, note FROM avidan_entry_access ORDER BY created_at DESC LIMIT 100")
            access_rows = [dict(r) for r in cur.fetchall()]
            for r in access_rows:
                r["id"] = str(r["id"])
            cur.execute("SELECT id, text, kind, status, created_by_label, created_at FROM avidan_farm_outbox ORDER BY created_at DESC LIMIT 30")
            outbox_rows = [dict(r) for r in cur.fetchall()]
            for r in outbox_rows:
                r["id"] = str(r["id"])
                r["created_at"] = str(r["created_at"])
        return {"farm_id": AVIDAN_FARM_ID, "counts": counts, "access": access_rows, "outbox": outbox_rows}
    finally:
        conn.close()


@router.post("/api/farms/155100/avidan-apps/access")
async def avidan_create_access(request: Request, x_api_key: str | None = Header(default=None)):
    _require_avidan_admin(request, x_api_key)
    body = await request.json()
    kind = str(body.get("kind") or "worker").strip()
    if kind not in ("worker", "admin", "lock"):
        raise HTTPException(status_code=400, detail="kind must be worker, admin, or lock")
    name = _clean_str(body.get("name"), 80)
    note = _clean_str(body.get("note"), 120)
    tok = _clean_str(body.get("token"), 40) or (_gen_worker_token(10) if kind != "lock" else "lock")
    active = bool(body.get("active", True))
    conn = _avidan_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO avidan_entry_access (farm_id, kind, name, token, active, note) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                (AVIDAN_FARM_ID, kind, name, tok, active, note),
            )
            rid = str(cur.fetchone()["id"])
        conn.commit()
        return {"ok": True, "id": rid, "kind": kind, "name": name, "token": tok, "active": active, "note": note}
    finally:
        conn.close()


@router.post("/api/farms/155100/avidan-apps/pending-serum")
async def avidan_add_pending_serum(request: Request, x_api_key: str | None = Header(default=None)):
    _require_avidan_admin(request, x_api_key)
    body = await request.json()
    calf = _clean_str(body.get("calf_number"), 32)
    brix = _num_or_none(body.get("serum_brix"))
    if not calf or brix is None:
        raise HTTPException(status_code=400, detail="calf_number and serum_brix are required")
    conn = _avidan_conn()
    try:
        applied_now = False
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id FROM avidan_calf_weighings
                WHERE farm_id = %s AND calf_number = %s AND serum_brix IS NULL
                ORDER BY CASE WHEN stage = 'birth' THEN 0 ELSE 1 END, weigh_date DESC
                LIMIT 1
                """,
                (AVIDAN_FARM_ID, calf),
            )
            cw = cur.fetchone()
            if cw:
                cur.execute("UPDATE avidan_calf_weighings SET serum_brix = %s WHERE id = %s", (brix, cw["id"]))
                applied_now = True
            cur.execute(
                """
                INSERT INTO avidan_pending_serum (farm_id, calf_number, serum_brix, sample_date, birth_date, sex, applied)
                VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id
                """,
                (
                    AVIDAN_FARM_ID,
                    calf,
                    brix,
                    _clean_str(body.get("sample_date") or _il_today(), 16),
                    _clean_str(body.get("birth_date"), 16),
                    _clean_str(body.get("sex"), 16),
                    applied_now,
                ),
            )
            rid = str(cur.fetchone()["id"])
        conn.commit()
        return {"ok": True, "id": rid, "applied": applied_now}
    finally:
        conn.close()


@router.post("/api/farms/155100/avidan-apps/import/{entity_name}")
async def avidan_bulk_import(entity_name: str, request: Request, x_api_key: str | None = Header(default=None)):
    """Import exported BakAI-1 JSON or CSV records into Avidan's isolated tables."""
    _require_avidan_admin(request, x_api_key)
    ct = (request.headers.get("content-type") or "").lower()
    raw_bytes = await request.body()
    raw_text = raw_bytes.decode("utf-8-sig", errors="replace").strip()
    if not raw_text:
        raise HTTPException(status_code=400, detail="Empty payload")

    rows: list[dict[str, Any]] = []
    if "csv" in ct or (not raw_text.startswith("[") and not raw_text.startswith("{")):
        reader = csv.DictReader(io.StringIO(raw_text))
        rows = [dict(r) for r in reader]
    else:
        payload = json.loads(raw_text)
        if isinstance(payload, dict) and isinstance(payload.get("csv"), str):
            reader = csv.DictReader(io.StringIO(payload["csv"].lstrip("\ufeff")))
            rows = [dict(r) for r in reader]
        else:
            rows = payload if isinstance(payload, list) else (payload.get("rows") or payload.get("items") or [])
    if not isinstance(rows, list):
        raise HTTPException(status_code=400, detail="Expected a JSON list or CSV table of records")

    entity_map = {
        "CalfWeighing": ("avidan_calf_weighings", ["stage", "weigh_date", "weigh_time", "weight_kg", "worker", "calf_number", "dam_number", "sex", "breed", "note", "source", "colostrum_dam", "colostrum_date", "colostrum_time", "colostrum_liters", "colostrum_brix", "colostrum_quality", "colostrum2_dam", "colostrum2_date", "colostrum2_time", "colostrum2_liters", "colostrum2_brix", "serum_brix"]),
        "CalfRef": ("avidan_calf_ref", ["calf_number", "dam_number", "gov_last3", "calving_date", "calving_time", "dam_pregnancy_days", "source_date"]),
        "CalfDamLink": ("avidan_calf_dam_link", ["dam_number", "calving_date", "calf_number", "calf_sex", "calf2_number", "calf2_sex", "source_file"]),
        "ColostrumLog": ("avidan_colostrum_log", ["log_date", "milking_session", "cow_count", "cow_number", "quantity_liters", "quality_brix", "worker", "notes"]),
        "GroupMoveTask": ("avidan_group_move_tasks", ["batch_id", "cow_number", "from_group", "to_group", "detail", "detail2", "rule", "sort_order", "done", "done_at", "section_closed", "worker"]),
        "DryMoveTask": ("avidan_dry_move_tasks", ["batch_id", "cow_number", "from_group", "to_group", "from_afi", "to_afi", "days_pregnant", "lactation", "due_date", "sort_order", "done", "done_at", "section_closed", "worker"]),
        "EntryAccess": ("avidan_entry_access", ["kind", "name", "token", "active", "note"]),
        "PendingSerum": ("avidan_pending_serum", ["calf_number", "serum_brix", "sample_date", "birth_date", "sex", "applied"]),
        "FarmOutbox": ("avidan_farm_outbox", ["text", "kind", "status", "created_by_label"]),
        "CollarTask": ("avidan_collar_tasks", ["source_id", "batch_id", "cow_number", "kind", "age_months", "current_tag", "gov_last3", "tag_full", "tag_suffix", "detail", "sort_order", "done", "done_at", "worker"]),
        "WorkerTask": ("avidan_worker_tasks", ["source_id", "title_he", "title_th", "detail_he", "detail_th", "notes", "notes_th", "assigned_to", "created_by_label", "due_date", "source", "status", "sort_order", "done", "done_at", "done_by"]),
    }
    if entity_name not in entity_map:
        raise HTTPException(status_code=400, detail=f"Unsupported entity: {entity_name}")

    table, cols = entity_map[entity_name]
    has_farm_id = entity_name != "FarmOutbox"
    replace_existing = request.query_params.get("replace") == "1"
    merge_existing = (request.query_params.get("merge") == "1") and not replace_existing
    float_cols = {"weight_kg", "colostrum_liters", "colostrum_brix", "colostrum2_liters", "colostrum2_brix", "serum_brix", "quantity_liters", "quality_brix", "age_months"}
    int_cols = {"dam_pregnancy_days", "cow_count", "sort_order", "days_pregnant", "lactation"}
    bool_cols = {"done", "section_closed", "active", "applied"}

    def _clean_item(item: dict[str, Any]) -> dict[str, Any]:
        cleaned: dict[str, Any] = {}
        for c in cols:
            v = item.get("id") if (c == "source_id" and not item.get("source_id")) else item.get(c)
            if c in float_cols:
                cleaned[c] = _num_or_none(v)
            elif c in int_cols:
                iv = _int_or_none(v)
                cleaned[c] = iv if iv is not None else (1 if c == "cow_count" else (0 if c == "sort_order" else None))
            elif c in bool_cols:
                if isinstance(v, str):
                    cleaned[c] = v.strip().lower() in ("true", "1", "yes", "t")
                else:
                    cleaned[c] = bool(v)
            else:
                cleaned[c] = "" if v is None else str(v).strip()
        return cleaned

    def _find_match_id(cur, rec: dict[str, Any]) -> Any:
        if entity_name == "CalfWeighing":
            if rec["calf_number"]:
                cur.execute(
                    "SELECT id FROM avidan_calf_weighings WHERE farm_id=%s AND stage=%s AND weigh_date=%s AND calf_number=%s ORDER BY created_at DESC LIMIT 1",
                    (AVIDAN_FARM_ID, rec["stage"], rec["weigh_date"], rec["calf_number"]),
                )
                r = cur.fetchone()
                if r:
                    return r["id"]
            if rec["dam_number"] and rec["weight_kg"] is not None:
                cur.execute(
                    "SELECT id FROM avidan_calf_weighings WHERE farm_id=%s AND stage=%s AND weigh_date=%s AND dam_number=%s AND ABS(weight_kg - %s) < 0.05 ORDER BY created_at DESC LIMIT 1",
                    (AVIDAN_FARM_ID, rec["stage"], rec["weigh_date"], rec["dam_number"], rec["weight_kg"]),
                )
                r = cur.fetchone()
                if r:
                    return r["id"]
            if rec["weigh_time"] and rec["weight_kg"] is not None:
                cur.execute(
                    "SELECT id FROM avidan_calf_weighings WHERE farm_id=%s AND stage=%s AND weigh_date=%s AND weigh_time=%s AND ABS(weight_kg - %s) < 0.05 ORDER BY created_at DESC LIMIT 1",
                    (AVIDAN_FARM_ID, rec["stage"], rec["weigh_date"], rec["weigh_time"], rec["weight_kg"]),
                )
                r = cur.fetchone()
                if r:
                    return r["id"]
            return None
        if entity_name == "ColostrumLog":
            cur.execute(
                """
                SELECT id FROM avidan_colostrum_log
                WHERE farm_id=%s AND log_date=%s AND milking_session=%s
                  AND COALESCE(cow_number,'')=%s
                  AND ((quantity_liters IS NULL AND %s IS NULL) OR ABS(COALESCE(quantity_liters,-1) - COALESCE(%s,-1)) < 0.05)
                ORDER BY created_at DESC LIMIT 1
                """,
                (AVIDAN_FARM_ID, rec["log_date"], rec["milking_session"], rec["cow_number"], rec["quantity_liters"], rec["quantity_liters"]),
            )
            r = cur.fetchone()
            return r["id"] if r else None
        if entity_name == "PendingSerum":
            cur.execute(
                "SELECT id FROM avidan_pending_serum WHERE farm_id=%s AND calf_number=%s ORDER BY created_at DESC LIMIT 1",
                (AVIDAN_FARM_ID, rec["calf_number"]),
            )
            r = cur.fetchone()
            return r["id"] if r else None
        if entity_name in ("GroupMoveTask", "DryMoveTask"):
            cur.execute(
                f"SELECT id FROM {table} WHERE farm_id=%s AND batch_id=%s AND cow_number=%s AND from_group=%s AND to_group=%s ORDER BY created_at DESC LIMIT 1",
                (AVIDAN_FARM_ID, rec["batch_id"], rec["cow_number"], rec["from_group"], rec["to_group"]),
            )
            r = cur.fetchone()
            return r["id"] if r else None
        if entity_name == "CalfRef":
            if rec["calf_number"]:
                cur.execute(
                    "SELECT id FROM avidan_calf_ref WHERE farm_id=%s AND calf_number=%s ORDER BY created_at DESC LIMIT 1",
                    (AVIDAN_FARM_ID, rec["calf_number"]),
                )
                r = cur.fetchone()
                if r:
                    return r["id"]
            if rec["dam_number"] and rec["calving_date"]:
                cur.execute(
                    "SELECT id FROM avidan_calf_ref WHERE farm_id=%s AND dam_number=%s AND calving_date=%s ORDER BY created_at DESC LIMIT 1",
                    (AVIDAN_FARM_ID, rec["dam_number"], rec["calving_date"]),
                )
                r = cur.fetchone()
                if r:
                    return r["id"]
            return None
        if entity_name == "CalfDamLink":
            cur.execute(
                "SELECT id FROM avidan_calf_dam_link WHERE farm_id=%s AND dam_number=%s AND calving_date=%s AND COALESCE(calf_number,'')=%s ORDER BY created_at DESC LIMIT 1",
                (AVIDAN_FARM_ID, rec["dam_number"], rec["calving_date"], rec["calf_number"]),
            )
            r = cur.fetchone()
            return r["id"] if r else None
        if entity_name == "FarmOutbox":
            cur.execute(
                "SELECT id FROM avidan_farm_outbox WHERE kind=%s AND text=%s LIMIT 1",
                (rec["kind"], rec["text"]),
            )
            r = cur.fetchone()
            return r["id"] if r else None
        if entity_name == "EntryAccess":
            cur.execute(
                "SELECT id FROM avidan_entry_access WHERE farm_id=%s AND name=%s LIMIT 1",
                (AVIDAN_FARM_ID, rec["name"]),
            )
            r = cur.fetchone()
            return r["id"] if r else None
        if entity_name == "CollarTask":
            if rec["source_id"]:
                cur.execute(
                    "SELECT id FROM avidan_collar_tasks WHERE farm_id=%s AND source_id=%s LIMIT 1",
                    (AVIDAN_FARM_ID, rec["source_id"]),
                )
                r = cur.fetchone()
                if r:
                    return r["id"]
            cur.execute(
                "SELECT id FROM avidan_collar_tasks WHERE farm_id=%s AND batch_id=%s AND cow_number=%s LIMIT 1",
                (AVIDAN_FARM_ID, rec["batch_id"], rec["cow_number"]),
            )
            r = cur.fetchone()
            return r["id"] if r else None
        if entity_name == "WorkerTask":
            if rec["source_id"]:
                cur.execute(
                    "SELECT id FROM avidan_worker_tasks WHERE farm_id=%s AND source_id=%s LIMIT 1",
                    (AVIDAN_FARM_ID, rec["source_id"]),
                )
                r = cur.fetchone()
                if r:
                    return r["id"]
            cur.execute(
                "SELECT id FROM avidan_worker_tasks WHERE farm_id=%s AND title_he=%s AND due_date=%s LIMIT 1",
                (AVIDAN_FARM_ID, rec["title_he"], rec["due_date"]),
            )
            r = cur.fetchone()
            return r["id"] if r else None
        return None

    conn = _avidan_conn()
    inserted = 0
    updated = 0
    skipped = 0
    try:
        col_list = (["farm_id"] + cols) if has_farm_id else list(cols)
        col_sql = ", ".join(col_list)
        ph_sql = ", ".join(["%s"] * len(col_list))
        with conn.cursor() as cur:
            if replace_existing:
                cur.execute(f"DELETE FROM {table}")
            for item in rows:
                if not isinstance(item, dict):
                    continue
                rec = _clean_item(item)
                if merge_existing:
                    match_id = _find_match_id(cur, rec)
                    if match_id is not None:
                        if entity_name == "FarmOutbox":
                            skipped += 1
                            continue
                        set_clauses: list[str] = []
                        set_vals: list[Any] = []
                        for c in cols:
                            v = rec[c]
                            if entity_name == "EntryAccess" and c == "token":
                                continue
                            if c in bool_cols:
                                if c in ("done", "section_closed", "applied"):
                                    set_clauses.append(f"{c} = ({c} OR %s)")
                                    set_vals.append(bool(v))
                                else:
                                    set_clauses.append(f"{c} = %s")
                                    set_vals.append(bool(v))
                            elif c in float_cols or c in int_cols:
                                if v is not None:
                                    set_clauses.append(f"{c} = %s")
                                    set_vals.append(v)
                            else:
                                if v != "":
                                    set_clauses.append(f"{c} = %s")
                                    set_vals.append(v)
                        if set_clauses:
                            set_vals.append(match_id)
                            cur.execute(f"UPDATE {table} SET {', '.join(set_clauses)} WHERE id = %s", set_vals)
                            updated += 1
                        else:
                            skipped += 1
                        continue
                vals = ([AVIDAN_FARM_ID] if has_farm_id else []) + [rec[c] for c in cols]
                cur.execute(f"INSERT INTO {table} ({col_sql}) VALUES ({ph_sql})", vals)
                inserted += 1

            # Auto-apply any unapplied pending serum values to matching weighings lacking serum_brix
            if entity_name in ("CalfWeighing", "PendingSerum"):
                cur.execute(
                    """
                    UPDATE avidan_calf_weighings cw
                    SET serum_brix = ps.serum_brix
                    FROM avidan_pending_serum ps
                    WHERE cw.farm_id = %s
                      AND ps.farm_id = %s
                      AND cw.calf_number <> ''
                      AND cw.calf_number = ps.calf_number
                      AND cw.serum_brix IS NULL
                      AND ps.serum_brix IS NOT NULL
                    """,
                    (AVIDAN_FARM_ID, AVIDAN_FARM_ID),
                )
                cur.execute(
                    """
                    UPDATE avidan_pending_serum ps
                    SET applied = TRUE
                    WHERE ps.farm_id = %s
                      AND ps.applied = FALSE
                      AND EXISTS (
                          SELECT 1 FROM avidan_calf_weighings cw
                          WHERE cw.farm_id = ps.farm_id
                            AND cw.calf_number = ps.calf_number
                            AND cw.serum_brix IS NOT NULL
                      )
                    """,
                    (AVIDAN_FARM_ID,),
                )
        conn.commit()
        return {
            "ok": True,
            "entity": entity_name,
            "inserted": inserted,
            "updated": updated,
            "skipped": skipped,
            "replaced": replace_existing,
            "merged": merge_existing,
        }
    finally:
        conn.close()


def _normalize_section_pair(raw: str) -> tuple[str, str] | None:
    s = str(raw or "").strip()
    if not s:
        return None
    s = s.replace("→", "->").replace("=>", "->").replace("ל-", "->").replace("ל", "->")
    m = re.match(r"^(?:מ-?)?([0-9א-ת]+)\s*(?:->|-)\s*([0-9א-ת]+)$", s)
    if not m:
        return None
    fr = _map_avidan_group(m.group(1)) or m.group(1).strip()
    to = _map_avidan_group(m.group(2)) or m.group(2).strip()
    return (fr, to)


def run_avidan_generate_move_batch(
    kind: str = "dry",
    *,
    dry_run: bool = True,
    batch_id: str | None = None,
    replace_existing: bool = True,
    sections: list[str] | None = None,
    exclude_cows: list[str] | None = None,
    group_adjustments: dict[str, int] | None = None,
    respect_dry_cap: bool = True,
) -> dict[str, Any]:
    """Deterministic rule engine for Avidan (155100) dry-cow & calf group move batches (per RULES_HE.md)."""
    kind_norm = "dry" if str(kind or "dry").strip().lower() in ("dry", "dry_move", "יבשות") else "calf"
    today_dt = datetime.now(IL_TZ).date()
    bid = _clean_str(batch_id, 64) or f"{'dry' if kind_norm == 'dry' else 'calf'}-{today_dt.isoformat()}"

    dry_cfg = _get_avidan_app_settings("avidan_dry_move")
    dry_cap = _setting_int(dry_cfg, "dry_group_cap", DRY_GROUP_CAP)
    r_cfg = dry_cfg.get("rules") if isinstance(dry_cfg.get("rules"), dict) else {}

    def _ri(k: str, d: int) -> int:
        v = _int_or_none(r_cfg.get(k) if k in r_cfg else dry_cfg.get(k))
        return d if v is None else int(v)

    def _rf(k: str, d: float) -> float:
        v = _num_or_none(r_cfg.get(k) if k in r_cfg else dry_cfg.get(k))
        return d if v is None else float(v)

    g5_6_lo, g5_6_hi = _ri("g5_to_6_min", 250), _ri("g5_to_6_max", 262)
    g5b_5_lo, g5b_5_hi = _ri("g5b_to_5_min", 220), _ri("g5b_to_5_max", 241)
    g7_6_lo, g7_6_hi = _ri("g7_to_6_min", 253), _ri("g7_to_6_max", 262)
    g7_5_lo, g7_5_hi, g7_5_max = _ri("g7_to_5_min", 249), _ri("g7_to_5_max", 255), _ri("g7_to_5_max_batch", 4)
    g9_8_m, g10_9_m, g12_10_m = _rf("g9_to_8_months", 11.5), _rf("g10_to_9_months", 8.0), _rf("g12_to_10_months", 4.0)
    g14_12_d, g15_14_d = _ri("g14_to_12_days", 65), _ri("g15_to_14_days", 14)

    allowed_sections: set[tuple[str, str]] | None = None
    if sections:
        parsed_secs = {_normalize_section_pair(s) for s in sections}
        parsed_secs.discard(None)
        if parsed_secs:
            allowed_sections = parsed_secs  # type: ignore[assignment]

    excluded_set = {str(c).strip().lstrip("#") for c in (exclude_cows or []) if str(c).strip()}
    adj_map: dict[str, int] = {}
    for gk, delta in (group_adjustments or {}).items():
        mg = _map_avidan_group(gk) or str(gk).strip()
        dv = _int_or_none(delta)
        if mg and dv is not None:
            adj_map[mg] = adj_map.get(mg, 0) + dv

    conn = _avidan_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                WITH latest_snap AS (
                    SELECT DISTINCT ON (animal_uuid)
                        animal_uuid,
                        event_date::date AS snap_date,
                        NULLIF(payload->>'lactation', '')::int AS lactation,
                        NULLIF(payload->>'days_pregnant', '')::int AS days_pregnant,
                        NULLIF(payload->>'days_since_insemination', '')::int AS days_since_insemination
                    FROM events_ledger
                    WHERE event_category = 'HERD_SNAPSHOT'
                    ORDER BY animal_uuid, event_date DESC
                ),
                last_insem AS (
                    SELECT DISTINCT ON (animal_uuid)
                        animal_uuid,
                        event_date::date AS last_insem_date
                    FROM events_ledger
                    WHERE event_category = 'INSEM'
                      AND (source_system = 'NOA_EVENTS' AND COALESCE(payload->>'event_type','') = 'INSEM')
                    ORDER BY animal_uuid, event_date DESC
                )
                SELECT
                    a.farm_tag,
                    a.birth_date,
                    a.sex,
                    cms.current_group,
                    ls.snap_date,
                    ls.lactation,
                    ls.days_pregnant,
                    ls.days_since_insemination,
                    li.last_insem_date
                FROM animals a
                JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
                LEFT JOIN latest_snap ls ON ls.animal_uuid = a.animal_uuid
                LEFT JOIN last_insem li ON li.animal_uuid = a.animal_uuid
                WHERE cms.herd_status = 'ACTIVE'
                ORDER BY a.farm_tag ASC
                """
            )
            herd = [dict(r) for r in cur.fetchall()]

        latest_snap_date = max((r.get("snap_date") for r in herd if isinstance(r.get("snap_date"), date)), default=None)
        group_counts: dict[str, int] = {}
        excluded_found: list[dict[str, Any]] = []
        for r in herd:
            tag = str(r.get("farm_tag") or "").strip()
            g = _map_avidan_group(r.get("current_group"))
            if g:
                group_counts[g] = group_counts.get(g, 0) + 1
            if tag in excluded_set and g:
                excluded_found.append({"cow_number": tag, "noa_group": g})

        raw_candidates: list[dict[str, Any]] = []
        for r in herd:
            tag = str(r.get("farm_tag") or "").strip()
            if not tag or tag in excluded_set:
                continue
            grp = _map_avidan_group(r.get("current_group"))
            if not grp:
                continue
            bdt = r.get("birth_date")
            age_d = (today_dt - bdt).days if isinstance(bdt, date) else None
            age_m = round(age_d / 30.4375, 1) if age_d is not None else None

            snap_dp = _int_or_none(r.get("days_pregnant"))
            insem_dt = r.get("last_insem_date")
            is_preg = bool(snap_dp is not None and snap_dp > 0)
            days_preg: int | None = None
            if is_preg and isinstance(insem_dt, date):
                dp = (today_dt - insem_dt).days
                days_preg = dp if 20 <= dp <= 310 else snap_dp
            elif is_preg:
                days_preg = snap_dp
            due_str = ""
            if is_preg and isinstance(insem_dt, date):
                due_str = (insem_dt + timedelta(days=280)).strftime("%d/%m/%Y")
            elif days_preg is not None:
                due_str = (today_dt + timedelta(days=max(0, 280 - days_preg))).strftime("%d/%m/%Y")
            lac = _int_or_none(r.get("lactation")) or 0

            def add_cand(fr: str, to: str, rule: str, d1: str, d2: str = "") -> None:
                if allowed_sections is not None and (fr, to) not in allowed_sections:
                    return
                raw_candidates.append({
                    "cow_number": tag, "from_group": fr, "to_group": to, "rule": rule,
                    "detail": d1, "detail2": d2, "days_pregnant": days_preg,
                    "age_days": age_d, "lactation": lac, "due_date": due_str,
                })

            # Allow overdue pregnant cows (>= min up to 295d) so urgent pre-calving cows are never skipped
            if grp == "5" and days_preg is not None and g5_6_lo <= days_preg <= 295:
                add_cand("5", "6", f"5->6 (>={g5_6_lo}d)", f"{days_preg} ימי הריון", f"המלטה צפויה {due_str}" if due_str else "")
            elif grp == "5ב" and days_preg is not None and g5b_5_lo <= days_preg <= 295:
                add_cand("5ב", "5", f"5ב->5 ({g5b_5_lo}-{g5b_5_hi}d+)", f"{days_preg} ימי הריון", f"המלטה צפויה {due_str}" if due_str else "")
            elif grp == "7" and days_preg is not None and g7_6_lo <= days_preg <= 295:
                add_cand("7", "6", f"7->6 (>={g7_6_lo}d)", f"{days_preg} ימי הריון", f"המלטה צפויה {due_str}" if due_str else "")
            elif kind_norm == "calf":
                if grp == "7" and days_preg is not None and g7_5_lo <= days_preg <= g7_5_hi:
                    add_cand("7", "5", f"7->5 ({g7_5_lo}-{g7_5_hi}d, max {g7_5_max})", f"{days_preg} ימי הריון", f"המלטה צפויה {due_str}" if due_str else "")
                elif grp == "8" and is_preg:
                    dp_txt = f"הרה {days_preg} יום" if days_preg is not None else "עגלה הרה"
                    add_cand("8", "7", "8->7 (pregnant)", dp_txt, f"המלטה צפויה {due_str}" if due_str else "")
                elif grp == "9" and age_m is not None and age_m >= g9_8_m:
                    add_cand("9", "8", f"9->8 (>={g9_8_m}m)", f"{age_m} חודשים", f"נולדה {bdt.strftime('%d/%m/%Y')}" if bdt else "")
                elif grp == "10" and age_m is not None and age_m >= g10_9_m:
                    add_cand("10", "9", f"10->9 (>={g10_9_m}m)", f"{age_m} חודשים", f"נולדה {bdt.strftime('%d/%m/%Y')}" if bdt else "")
                elif grp == "12" and age_m is not None and age_m >= g12_10_m:
                    add_cand("12", "10", f"12->10 (>={g12_10_m}m)", f"{age_m} חודשים", f"נולדה {bdt.strftime('%d/%m/%Y')}" if bdt else "")
                elif grp == "14" and age_d is not None and age_d >= g14_12_d:
                    add_cand("14", "12", f"14->12 (>={g14_12_d}d)", f"{age_d} ימים", f"נולדה {bdt.strftime('%d/%m/%Y')}" if bdt else "")
                elif grp == "15" and age_d is not None and age_d >= g15_14_d:
                    add_cand("15", "14", f"15->14 (>={g15_14_d}d)", f"{age_d} ימים", f"נולדה {bdt.strftime('%d/%m/%Y')}" if bdt else "")

        # Compute effective starting counts (NOA counts + user ad-hoc adjustments - excluded cows removed from their group)
        eff_before: dict[str, int] = dict(group_counts)
        for ex_info in excluded_found:
            eg = ex_info["noa_group"]
            eff_before[eg] = max(0, eff_before.get(eg, 0) - 1)
        for mg, delta in adj_map.items():
            eff_before[mg] = max(0, eff_before.get(mg, 0) + delta)

        # Prioritize most advanced pregnancies / oldest calves within each target group and enforce dry cap (25)
        to_6 = sorted(
            [c for c in raw_candidates if c["to_group"] == "6"],
            key=lambda x: (-(x.get("days_pregnant") or 0), 0 if x["from_group"] == "5" else 1, x["cow_number"]),
        )
        to_5_from_5b = sorted(
            [c for c in raw_candidates if c["from_group"] == "5ב" and c["to_group"] == "5"],
            key=lambda x: (-(x.get("days_pregnant") or 0), x["cow_number"]),
        )
        to_5_from_7 = sorted(
            [c for c in raw_candidates if c["from_group"] == "7" and c["to_group"] == "5"],
            key=lambda x: (-(x.get("days_pregnant") or 0), x["cow_number"]),
        )[:g7_5_max]
        other_cands = sorted(
            [c for c in raw_candidates if c["to_group"] not in ("6", "5")],
            key=lambda x: (x["from_group"], -(x.get("days_pregnant") or 0), -(x.get("age_days") or 0), x["cow_number"]),
        )

        selected: list[dict[str, Any]] = []
        deferred: list[dict[str, Any]] = []

        if respect_dry_cap:
            slots_6 = max(0, dry_cap - eff_before.get("6", 0))
            sel_6 = to_6[:slots_6]
            def_6 = to_6[slots_6:]
            for c in def_6:
                deferred.append({**c, "deferred_reason": f"תקרת {dry_cap} בקבוצה 6"})

            leaving_5 = sum(1 for c in sel_6 if c["from_group"] == "5")
            eff_5_after_out = max(0, eff_before.get("5", 0) - leaving_5)
            slots_5 = max(0, dry_cap - eff_5_after_out)
            to_5_all = to_5_from_5b + to_5_from_7
            sel_5 = to_5_all[:slots_5]
            def_5 = to_5_all[slots_5:]
            for c in def_5:
                deferred.append({**c, "deferred_reason": f"תקרת {dry_cap} בקבוצה 5"})
            selected = sel_6 + sel_5 + other_cands
        else:
            selected = to_6 + to_5_from_5b + to_5_from_7 + other_cands

        # Projected counts after selected moves
        entering: dict[str, int] = {}
        leaving: dict[str, int] = {}
        proj = dict(eff_before)
        for c in selected:
            fr, to = c["from_group"], c["to_group"]
            leaving[fr] = leaving.get(fr, 0) + 1
            entering[to] = entering.get(to, 0) + 1
            proj[fr] = max(0, proj.get(fr, 0) - 1)
            proj[to] = proj.get(to, 0) + 1

        dry_caps = {
            g: {
                "noa_current": group_counts.get(g, 0),
                "adjustment": adj_map.get(g, 0) - sum(1 for e in excluded_found if e["noa_group"] == g),
                "effective_before": eff_before.get(g, 0),
                "leaving": leaving.get(g, 0),
                "entering": entering.get(g, 0),
                "projected": proj.get(g, 0),
                "cap": dry_cap,
                "over_cap": proj.get(g, 0) > dry_cap,
            }
            for g in ("5ב", "5", "6")
        }

        created = 0
        replaced_rows = 0
        if not dry_run and selected:
            tbl = "avidan_dry_move_tasks" if kind_norm == "dry" else "avidan_group_move_tasks"
            with conn.cursor() as cur:
                if replace_existing:
                    cur.execute(f"DELETE FROM {tbl} WHERE batch_id = %s AND done = FALSE", (bid,))
                    replaced_rows = cur.rowcount or 0
                    cur.execute(f"SELECT cow_number FROM {tbl} WHERE batch_id = %s", (bid,))
                    already_done_cows = {str(r["cow_number"]) for r in cur.fetchall()}
                else:
                    already_done_cows = set()

                for idx, c in enumerate(selected, 1):
                    if c["cow_number"] in already_done_cows:
                        continue
                    if kind_norm == "dry":
                        cur.execute(
                            """
                            INSERT INTO avidan_dry_move_tasks
                                (farm_id, batch_id, cow_number, from_group, to_group, days_pregnant, lactation, due_date, sort_order, done, section_closed)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, FALSE, FALSE)
                            """,
                            (AVIDAN_FARM_ID, bid, c["cow_number"], c["from_group"], c["to_group"], c["days_pregnant"], c["lactation"], c["due_date"], idx),
                        )
                    else:
                        cur.execute(
                            """
                            INSERT INTO avidan_group_move_tasks
                                (farm_id, batch_id, cow_number, from_group, to_group, detail, detail2, rule, sort_order, done, section_closed)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, FALSE, FALSE)
                            """,
                            (AVIDAN_FARM_ID, bid, c["cow_number"], c["from_group"], c["to_group"], c["detail"], c["detail2"], c["rule"], idx),
                        )
                    created += 1
            conn.commit()

        base_url = "https://bakai-ii-cloud.onrender.com"
        worker_url = (
            f"{base_url}/app/avidan/dry-move-form?b={quote(bid)}"
            if kind_norm == "dry"
            else f"{base_url}/app/avidan/move-forms?kind=calf&b={quote(bid)}"
        )

        return {
            "ok": True,
            "kind": kind_norm,
            "batch_id": bid,
            "dry_run": dry_run,
            "published": (not dry_run) and (created > 0),
            "worker_url": worker_url if not dry_run else None,
            "noa_snapshot_date": latest_snap_date.isoformat() if latest_snap_date else None,
            "candidates_count": len(selected),
            "deferred_count": len(deferred),
            "created": created,
            "replaced_open_rows": replaced_rows,
            "excluded_cows": excluded_found,
            "dry_group_caps": dry_caps,
            "group_counts_current": group_counts,
            "applied_rules": {
                "dry_group_cap": dry_cap,
                "5->6_min_days": g5_6_lo,
                "5ב->5_min_days": g5b_5_lo,
                "7->6_min_days": g7_6_lo,
                "7->5_days": f"{g7_5_lo}-{g7_5_hi} (max {g7_5_max})",
                "8->7": "עגלות הרות",
                "9->8_months": g9_8_m,
                "10->9_months": g10_9_m,
                "12->10_months": g12_10_m,
                "14->12_days": g14_12_d,
                "15->14_days": g15_14_d,
            },
            "candidates": selected,
            "deferred_due_to_cap": deferred,
            "noa_write_note": (
                "הטופס מאפשר לפועלים לסמן ✓ לכל בעל חיים ולשלוח סיכום בוואטסאפ ליובל. "
                "אין כיום ערוץ כתיבה אוטומטי להעברות קבוצות לתוכנת נעה — העדכון בנעה מתבצע ידנית לאחר אישור."
            ),
        }
    finally:
        conn.close()


@router.post("/api/farms/155100/avidan-apps/generate-moves")
async def avidan_generate_move_batch(request: Request, x_api_key: str | None = Header(default=None)):
    """Rule engine endpoint for Avidan (155100) group & dry-cow move batches (per RULES_HE.md)."""
    _require_avidan_admin(request, x_api_key)
    try:
        body = await request.json()
    except Exception:
        body = {}
    return run_avidan_generate_move_batch(
        kind=str(body.get("kind") or "calf"),
        dry_run=bool(body.get("dry_run", True)),
        batch_id=body.get("batch_id"),
        replace_existing=bool(body.get("replace_existing", True)),
        sections=body.get("sections") if isinstance(body.get("sections"), list) else None,
        exclude_cows=body.get("exclude_cows") if isinstance(body.get("exclude_cows"), list) else None,
        group_adjustments=body.get("group_adjustments") if isinstance(body.get("group_adjustments"), dict) else None,
        respect_dry_cap=bool(body.get("respect_dry_cap", True)),
    )


@router.get("/app/avidan/admin", response_class=HTMLResponse)
def avidan_admin_page(request: Request):
    _require_avidan_admin(request)
    body = """<!DOCTYPE html><html lang="he" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ניהול אפליקציות רפת אבידן 155100</title>
<style>
body{margin:0;font-family:-apple-system,"Segoe UI",Rubik,Arial,sans-serif;background:#f2f5f3;color:#12211c;padding:16px 12px 48px}
.wrap{max-width:860px;margin:0 auto}h1{font-size:23px;margin:0 0 4px;color:#12362c}
.sub{font-size:14px;color:#4a6b5c;margin-bottom:16px}
.card{background:#fff;border:1px solid #dfe8e3;border-radius:14px;padding:14px;margin-bottom:14px}
h2{font-size:17px;margin:0 0 10px;color:#0f5132}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:8px}
.kpi{background:#f7faf8;border:1px solid #dfe8e3;border-radius:10px;padding:10px;text-align:center}
.kpi b{display:block;font-size:22px;color:#12362c}.kpi span{font-size:12px;color:#5c6b78}
input,select,textarea{width:100%;font-size:15px;padding:10px;border:1.5px solid #cfdcd5;border-radius:10px;font-family:inherit;box-sizing:border-box;margin-bottom:8px}
button{padding:11px 16px;border:0;border-radius:10px;background:#1d5c47;color:#fff;font-size:15px;font-weight:800;cursor:pointer;font-family:inherit}
table{width:100%;border-collapse:collapse;font-size:13.5px}th,td{padding:8px 6px;border-bottom:1px solid #eef3f0;text-align:right}
th{background:#eef3f0;color:#12362c}code{background:#eef3f0;padding:2px 6px;border-radius:6px;font-size:12px}
.ok{color:#0a7d55;font-weight:700}.err{color:#b3261e;font-weight:700}
a.back{display:inline-block;margin-bottom:10px;color:#1d5c47;text-decoration:none;font-weight:800}
</style></head><body><div class="wrap">
<a class="back" href="/app/avidan/">→ חזרה לתפריט אבידן</a>
<h1>ניהול אפליקציות שטח — רפת אבידן (155100)</h1>
<div class="sub">ניהול הרשאות עובדים (EntryAccess), ציוני סרום ממתינים, ייבוא היסטוריה מבקאי-1 והתראות Outbox</div>

<div class="card"><h2>מצב טבלאות (bakai_farm_155100)</h2><div id="counts" class="grid">טוען...</div></div>

<div class="card">
<h2>הוספת עובד / טוקן קישור אישי (EntryAccess)</h2>
<div style="display:grid;grid-template-columns:1fr 1fr 1fr auto;gap:8px;align-items:start">
  <select id="eaKind"><option value="worker">עובד (worker)</option><option value="admin">מנהל (admin)</option><option value="lock">נעילת הזנה לטוקנים בלבד (lock)</option></select>
  <input id="eaName" placeholder="שם עובד / תווית">
  <input id="eaNote" placeholder="הערה (למשל: מנהל)">
  <button onclick="addAccess()">הוסף</button>
</div>
<div id="eaMsg"></div>
<table style="margin-top:10px"><thead><tr><th>סוג</th><th>שם</th><th>טוקן</th><th>קישור אישי לשקילה</th><th>הערה</th></tr></thead><tbody id="eaRows"></tbody></table>
</div>

<div class="card">
<h2>מנוע חוקי העברות קבוצות (אבידן 155100)</h2>
<div style="font-size:13px;color:#4a6b5c;margin-bottom:8px">מחשב מועמדות להעברה ישירות מנתוני העדר החיים (תאריך לידה, הזרעה אחרונה, המלטה צפויה ותקרת 25 לקבוצות יבשות 5/5ב/6)</div>
<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:8px">
  <select id="mvKind" style="flex:1;min-width:180px;margin:0"><option value="calf">העברות עגלות ויבשות (מאוחד)</option><option value="dry">העברות יבשות בלבד</option></select>
  <button onclick="genMoves(true)" style="background:#3d5a80">תצוגה מקדימה (ללא שמירה)</button>
  <button onclick="genMoves(false)">צור אצווה חדשה עכשיו</button>
</div>
<div id="mvOut" style="font-size:13px;white-space:pre-wrap;background:#f7faf8;padding:10px;border-radius:10px;border:1px solid #dfe8e3;display:none"></div>
</div>

<div class="card">
<h2>ייבוא נתונים קיימים מבקאי-1 (JSON או CSV)</h2>
<select id="impEntity">
  <option value="CalfWeighing">CalfWeighing — שקילות עגלות</option>
  <option value="ColostrumLog">ColostrumLog — קולוסטרום</option>
  <option value="GroupMoveTask">GroupMoveTask — העברות עגלות</option>
  <option value="DryMoveTask">DryMoveTask — העברות יבשות</option>
  <option value="CalfRef">CalfRef — עגלות מהמלטות</option>
  <option value="CalfDamLink">CalfDamLink — קישור אם לעגל</option>
  <option value="PendingSerum">PendingSerum — סרום ממתין</option>
  <option value="EntryAccess">EntryAccess — עובדים וטוקנים</option>
  <option value="FarmOutbox">FarmOutbox — תיעוד הודעות</option>
</select>
<textarea id="impJson" rows="6" placeholder='הדבק כאן JSON ([{...}]) או CSV מיוצא מבקאי-1'></textarea>
<button onclick="runImport()">ייבא למסד של אבידן (155100)</button>
<div id="impMsg" style="margin-top:8px"></div>
</div>

<div class="card"><h2>התראות Outbox אחרונות</h2><div id="outbox">טוען...</div></div>
</div>
<script>
async function load(){
  const r=await fetch('/api/farms/155100/avidan-apps/summary');
  const d=await r.json();
  const labels={
    avidan_calf_weighings:'שקילות עגלות',avidan_colostrum_log:'קולוסטרום',
    avidan_group_move_tasks:'העברות עגלות',avidan_dry_move_tasks:'העברות יבשות',
    avidan_entry_access:'הרשאות/טוקנים',avidan_pending_serum:'סרום ממתין',
    avidan_calf_ref:'CalfRef',avidan_calf_dam_link:'CalfDamLink',avidan_farm_outbox:'הודעות Outbox'
  };
  document.getElementById('counts').innerHTML=Object.entries(d.counts||{}).map(([k,v])=>`<div class="kpi"><b>${v}</b><span>${labels[k]||k}</span></div>`).join('');
  document.getElementById('eaRows').innerHTML=(d.access||[]).map(x=>{
    const link=x.kind==='lock'?'—':`${location.origin}/app/avidan/calf-form?k=${encodeURIComponent(x.token)}`;
    return `<tr><td>${x.kind}</td><td><b>${x.name||''}</b></td><td><code>${x.token||''}</code></td><td>${x.kind==='lock'?'—':`<a href="${link}" target="_blank">קישור</a>`}</td><td>${x.note||''}</td></tr>`;
  }).join('')||'<tr><td colspan="5">אין רשומות עדיין</td></tr>';
  document.getElementById('outbox').innerHTML=(d.outbox||[]).map(o=>`<div style="padding:8px;border-bottom:1px solid #eef3f0;white-space:pre-wrap"><b>${o.kind||''}</b> · <small>${o.created_at||''}</small><br>${o.text||''}</div>`).join('')||'אין התראות עדיין';
}
async function addAccess(){
  const body={kind:eaKind.value,name:eaName.value,note:eaNote.value,active:true};
  const r=await fetch('/api/farms/155100/avidan-apps/access',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const d=await r.json();
  eaMsg.innerHTML=d.ok?`<span class="ok">נוצר! טוקן: <code>${d.token}</code></span>`:`<span class="err">${d.detail||'שגיאה'}</span>`;
  async function genMoves(dryRun){
  const el=document.getElementById('mvOut'); el.style.display='block'; el.textContent='מחשב...';
  const r=await fetch('/api/farms/155100/avidan-apps/generate-moves',{
    method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({kind:mvKind.value,dry_run:dryRun})
  });
  const d=await r.json();
  if(!d.ok){el.textContent='שגיאה: '+(d.detail||'unknown');return;}
  const caps=Object.entries(d.dry_group_caps||{}).map(([g,c])=>`קבוצה ${g}: ${c.current}→${c.projected}/${c.cap}${c.over_cap?' ⚠️ חריגה מתקרת 25':''}`).join(' | ');
  const lines=(d.candidates||[]).map(c=>`• ${c.cow_number}: מ-${c.from_group} ל-${c.to_group} (${c.detail})`).join('\n');
  el.textContent=`אצווה ${d.batch_id} (${dryRun?'תצוגה מקדימה':'נשמרה!'}) — ${d.candidates_count} מועמדות\n${caps}\n\n${lines||'אין מועמדות כרגע'}`;
  if(!dryRun) load();
}
load();
}
async function runImport(){
  try{
    const txt=(impJson.value||'').trim();
    const isJson=txt.startsWith('[')||txt.startsWith('{');
    const r=await fetch('/api/farms/155100/avidan-apps/import/'+encodeURIComponent(impEntity.value),{
      method:'POST',
      headers:{'Content-Type':isJson?'application/json':'text/csv; charset=utf-8'},
      body:isJson?JSON.stringify(JSON.parse(txt)):txt
    });
    const d=await r.json();
    impMsg.innerHTML=d.ok?`<span class="ok">יובאו ${d.inserted} רשומות אל ${d.entity}</span>`:`<span class="err">${d.detail||'שגיאה'}</span>`;
    async function genMoves(dryRun){
  const el=document.getElementById('mvOut'); el.style.display='block'; el.textContent='מחשב...';
  const r=await fetch('/api/farms/155100/avidan-apps/generate-moves',{
    method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({kind:mvKind.value,dry_run:dryRun})
  });
  const d=await r.json();
  if(!d.ok){el.textContent='שגיאה: '+(d.detail||'unknown');return;}
  const caps=Object.entries(d.dry_group_caps||{}).map(([g,c])=>`קבוצה ${g}: ${c.current}→${c.projected}/${c.cap}${c.over_cap?' ⚠️ חריגה מתקרת 25':''}`).join(' | ');
  const lines=(d.candidates||[]).map(c=>`• ${c.cow_number}: מ-${c.from_group} ל-${c.to_group} (${c.detail})`).join('\n');
  el.textContent=`אצווה ${d.batch_id} (${dryRun?'תצוגה מקדימה':'נשמרה!'}) — ${d.candidates_count} מועמדות\n${caps}\n\n${lines||'אין מועמדות כרגע'}`;
  if(!dryRun) load();
}
load();
  }catch(e){impMsg.innerHTML=`<span class="err">שגיאת קלט: ${e.message}</span>`;}
}
async function genMoves(dryRun){
  const el=document.getElementById('mvOut'); el.style.display='block'; el.textContent='מחשב...';
  const r=await fetch('/api/farms/155100/avidan-apps/generate-moves',{
    method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({kind:mvKind.value,dry_run:dryRun})
  });
  const d=await r.json();
  if(!d.ok){el.textContent='שגיאה: '+(d.detail||'unknown');return;}
  const caps=Object.entries(d.dry_group_caps||{}).map(([g,c])=>`קבוצה ${g}: ${c.current}→${c.projected}/${c.cap}${c.over_cap?' ⚠️ חריגה מתקרת 25':''}`).join(' | ');
  const lines=(d.candidates||[]).map(c=>`• ${c.cow_number}: מ-${c.from_group} ל-${c.to_group} (${c.detail})`).join('\n');
  el.textContent=`אצווה ${d.batch_id} (${dryRun?'תצוגה מקדימה':'נשמרה!'}) — ${d.candidates_count} מועמדות\n${caps}\n\n${lines||'אין מועמדות כרגע'}`;
  if(!dryRun) load();
}
load();
</script></body></html>"""
    return HTMLResponse(body, headers=NO_CACHE_HDR)
