"""
BakAI-II Chat Engine v2 — Clean multi-provider OpenAI-compatible engine.

Supports:
  - xAI Grok      (`XAI_API_KEY`,  https://api.x.ai/v1/chat/completions)
  - Meta Muse     (`META_API_KEY`, https://api.meta.ai/v1/chat/completions)
  - Google Gemini (`GEMINI_API_KEY`, https://generativelanguage.googleapis.com/v1beta/openai/chat/completions)

Designed from scratch to avoid slow loops, history bloat, and blind SQL guessing:
  - Exact DB schema cheatsheet + `get_farm_schema` tool + automatic column hints on SQL errors
  - Direct `get_herd_yield_and_pregnancy` tool (days pregnant, 24h milk, ECM, ECM/milk ratio)
  - Compact rolling memory (last 14 messages + concise summary)
  - Full parallel OpenAI tool-calling loop with SSE status + chunk streaming
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime
from typing import Any

import httpx
from psycopg2.extras import Json

logger = logging.getLogger("bakai.chat_v2")

V2_MAX_HISTORY_MESSAGES = 14
V2_TOTAL_DEADLINE_SEC = 85.0
V2_MAX_TOOL_ROUNDS = 8

_EXHAUSTED_UNTIL: dict[tuple[str, str], float] = {}

_PROVIDER_SPECS: dict[str, dict[str, Any]] = {
    "grok": {
        "label": "xAI Grok",
        "env_key": "XAI_API_KEY",
        "model_env": "XAI_CHAT_MODEL",
        "url": "https://api.x.ai/v1/chat/completions",
        "default_models": ["grok-4.6", "grok-4.3", "grok-4.20-0309-reasoning"],
    },
    "muse": {
        "label": "Meta Muse Spark",
        "env_key": "META_API_KEY",
        "model_env": "META_CHAT_MODEL",
        "url": "https://api.meta.ai/v1/chat/completions",
        "default_models": ["muse-spark-1.3", "muse-spark-1.2"],
    },
    "gemini": {
        "label": "Google Gemini",
        "env_key": "GEMINI_API_KEY",
        "model_env": "GEMINI_CHAT_MODEL",
        "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "default_models": ["gemini-3-flash-preview", "gemini-flash-latest", "gemini-3.1-pro-preview-customtools"],
    },
}

_AUTO_PROVIDER_ORDER = ("grok", "muse", "gemini")

_FRIENDLY_ERROR_MSG = "מצטער, העיבוד נקטע זמנית לפני שהושלם. נא לשלוח את השאלה שוב ואשמח להשיב מיד."

_FAILED_HISTORY_PREFIXES = (
    "מצטער, העיבוד נקטע",
    "מצטער, החיבור או עיבוד התשובה נקטעו",
    "מצטער, לא התקבלה תשובה",
    "לא בוצעה פעולה או שליחת משימת רובוט בפועל בתור זה",
)

_SCHEMA_CHEATSHEET = """=== מבנה מסד הנתונים של הרפת (PostgreSQL — עמודות מדויקות, אל תנחש!) ===
1. `cattle_master_state` (cms): `animal_uuid`, `farm_tag`, `herd_status` ('ACTIVE'/'EXITED'), `current_group`, `last_milk_date`, `last_daily_yield` (**חלב 24 שעות אחרון בנעה/אפיפארם**), `weekly_ecm` (**חמ"מ יומי ממוצע בשבוע האחרון**), `marked_for_exit` (bool), `needs_review` (bool).
2. `animals` (a): `animal_uuid`, `farm_tag`, `gov_id`, `dam_gov_id`, `birth_date`, `sex` ('נ'/'ז'), `breed`, `herd_status`, `current_group`.
3. `events_ledger` (e): `animal_uuid`, `event_category` ('HERD_SNAPSHOT', 'DIAG_TREAT', 'CALVING', 'INSEM', 'PREG_CHECK', 'ABORTION', 'DRY_OFF', 'EXIT', 'VET_VISIT_DETAIL', 'AFIMILK_DISTRESS'), `event_date`, `payload` (jsonb).
   • **ימי הריון, תחלובה וימ"ח** נשמרים בתוך `HERD_SNAPSHOT`: `NULLIF(e.payload->>'days_pregnant','')::int`, `NULLIF(e.payload->>'lactation','')::int`, `NULLIF(e.payload->>'days_in_milk','')::int`.
   • **סיבת יציאה / אבחנה / תרופה**: ב־`EXIT` -> `e.payload->'fields'->>'סיבת יציאה'` או `e.payload->>'exit_reason'`; ב־`DIAG_TREAT` -> `e.payload->'fields'->>'אבחנה'`, `e.payload->'fields'->>'טיפול'`, `e.payload->'fields'->>'תרופה'`.
4. `afimilk_daily_metrics`: `animal_uuid`, `farm_tag`, `report_date`, `report_slot`, `report_at`, `lactation`, `days_in_milk`, `insem_count`, `days_after_insem`, `gynecological_status`, `daily_yield` (**חליבה בודדת לפי סלוט, לא סכום יומי! לחלב יומי מלא השתמש ב-`cattle_master_state.last_daily_yield` או סכם לפי `report_date`**), `ecm_today` (**חמ"מ יומי מלא בק"ג**), `rumination_minutes`, `eating_minutes`.
5. `afimilk_lactation_daily`: `animal_uuid`, `farm_tag`, `report_date`, `days_in_milk`, `milk_kg`, `ecm_kg`, `fat_pct`, `protein_pct`, `lactose_pct`, `conductivity`, `activity_index`, `fpr`, `rumination_minutes`, `eating_minutes`, `bcs`.
6. `noa_milk_reviews` & `noa_daily_milk`: `animal_uuid`, `review_date`/`milk_date`, `milk_kg`, `scc`, `fat_pct`, `protein_pct`, `lactose_pct`.
7. `cattleeye_observations`: `animal_uuid`, `raw_cow_id`, `observed_date_il`, `mobility_score` (0-100), `bcs_score`.
8. `farm_reference_rows` (`table_key`, `code`, `label`, `raw_row`), `vet_visits`, `vet_visit_cows`, `insem_visits`, `farm_custom_apps`."""

_V2_FARM_PROMPT = """אתה בקאי (BakAI), יועץ רפת חלב בכיר של {farm_label}.
ענה בעברית ברורה, ישירה ועניינית — בלי הקדמות מיותרות, בלי סיפורים, ובלי לחזור על היסטוריה ישנה.

=== כללי יסוד (קצרים וחד-משמעיים) ===
1. **תשובה ישירה ולעניין:**
   - בשאלת כן/לא/יכולת: פתח ב**"כן."**, **"לא."**, או **"כן, אבל [מגבלה]"** + 1–3 משפטים ענייניים או שאלות הבהרה קצרות אם חסר פרט.
   - כאשר מבקשים **רשימה או טבלה** (מועמדות ליבוש, פרות מתות, קבוצות, חריגות וכו'): הצג מיד טבלת Markdown נקייה ומדויקת עם הפרטים המבוקשים. אם אין אף פרה שעומדת בקריטריונים — כתוב מפורשות שאין, וציין אילו פרות קרובות.
2. **עבודה עם מסד הנתונים והכלים (אפס המצאות):**
   - אל תמציא שמות עמודות ב־SQL — היעזר במפת הסכמה שכאן או הפעל `get_farm_schema`.
   - לרשימות עדר עם **ימי הריון / חלב 24 שעות / חמ"מ יומי / יחס חמ"מ לחלב** — הפעל קודם את **`get_herd_yield_and_pregnancy`** (שאילתה אחת מהירה שמחזירה הכל).
   - לעולם אל תמציא מספר פרה, כמות, תאריך או שם שלא הופיעו בפלט של כלי בתור הנוכחי. כתוב מספרי אוזן כ־`#1234` בטקסט רגיל בלבד — **אסור בהחלט** לעטוף אותם בקישור Markdown כמו `[#1234](https://...)` (הצ'אט הופך `#1234` לקישור פנימי אוטומטית), ו**אסור** להמציא דומיינים חיצוניים.
   - כאשר שואלים על *"פרות"* (למשל תמותת פרות מול יונקים/עגלות), הבחן לפי תחלובה/גיל (`lactation >= 1` או `birth_date` מעל ~18 חודש) מיונקים/עגלות.
   - לחמ"מ מול חלב: **לעולם** אל תחלק `ecm_today` ב־`afimilk_daily_metrics.daily_yield` (שהיא חליבה בודדת); השתמש ביחס חמ"מ לחלב מתוך `get_herd_yield_and_pregnancy` (חמ"מ יומי מול חלב 24 שעות מלא `last_daily_yield` / סכום חליבות יומי).
   - בסינון מרובה-תנאים (למשל רשימת יבוש עם תנאי תנובה ללא הגבלת ימי הריון), השאר את `min_days_pregnant` ריק עם `milking_only=True` כדי לשלוף את כל הפרות החולבות בשאילתה אחת.
3. **גבולות כנים:**
   - אין לך גישה לעריכת קוד דפדפן (HTML/JS/React) או להרצה ישירה של רובוט נעה מקומי מתוך הצ'אט. אם שואלים מדוע קרתה תקלה בקוד — אמור ביושר שאינך רואה את קוד האפליקציה ואינך מתקן קוד מכאן, ודווח רק עובדות שנמצאו ב־DB.
   - לעולם אל תדפיס תגיות HTML גולמיות (`<div>`, `<table>`), אל תכתוב תחביר LaTeX עם `$`, ואל תדפיס שמות פונקציות באנגלית למשתמש."""


def get_configured_providers() -> list[dict[str, Any]]:
    """Return status of supported AI chat providers (without exposing API keys)."""
    active_pref = (os.getenv("BAKAI_CHAT_PROVIDER") or "auto").strip().lower()
    out: list[dict[str, Any]] = []
    for pid in _AUTO_PROVIDER_ORDER:
        spec = _PROVIDER_SPECS[pid]
        has_key = bool((os.getenv(spec["env_key"]) or "").strip())
        model_override = (os.getenv(spec["model_env"]) or "").strip()
        out.append({
            "id": pid,
            "label": spec["label"],
            "configured": has_key,
            "default_model": model_override or spec["default_models"][0],
            "selected_by_env": active_pref == pid,
        })
    return out


def _resolve_provider_models(requested_provider: str | None = None) -> list[tuple[str, str, str, str]]:
    """Return ordered list of (provider_id, url, api_key, model_id) tuples to attempt."""
    pref = (requested_provider or os.getenv("BAKAI_CHAT_PROVIDER") or "auto").strip().lower()
    if pref in ("xai",):
        pref = "grok"
    elif pref in ("meta",):
        pref = "muse"
    elif pref in ("google",):
        pref = "gemini"

    if pref in _PROVIDER_SPECS:
        order = [pref] + [p for p in _AUTO_PROVIDER_ORDER if p != pref]
    else:
        order = list(_AUTO_PROVIDER_ORDER)

    now = time.time()
    candidates: list[tuple[str, str, str, str]] = []
    for pid in order:
        spec = _PROVIDER_SPECS[pid]
        key = (os.getenv(spec["env_key"]) or "").strip()
        if not key:
            continue
        custom_model = (os.getenv(spec["model_env"]) or "").strip()
        models = ([custom_model] if custom_model else []) + [m for m in spec["default_models"] if m != custom_model]
        for mod in models:
            if _EXHAUSTED_UNTIL.get((pid, mod), 0) <= now:
                candidates.append((pid, spec["url"], key, mod))
    if not candidates:
        # Clear cooldowns and retry any configured provider
        _EXHAUSTED_UNTIL.clear()
        for pid in order:
            spec = _PROVIDER_SPECS[pid]
            key = (os.getenv(spec["env_key"]) or "").strip()
            if key:
                custom_model = (os.getenv(spec["model_env"]) or "").strip()
                models = ([custom_model] if custom_model else []) + [m for m in spec["default_models"] if m != custom_model]
                for mod in models:
                    candidates.append((pid, spec["url"], key, mod))
    return candidates


def _normalize_json_schema(schema: Any) -> Any:
    """Convert Gemini uppercase JSON Schema types (OBJECT/STRING/INTEGER) into standard lowercase OpenAI schema."""
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {}
    for k, v in schema.items():
        if k == "type" and isinstance(v, str):
            out[k] = v.lower()
        elif k == "properties" and isinstance(v, dict):
            out[k] = {pk: _normalize_json_schema(pv) for pk, pv in v.items()}
        elif k == "items":
            out[k] = _normalize_json_schema(v)
        else:
            out[k] = v
    return out


def _convert_tools_to_openai(gemini_decls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = []
    for decl in gemini_decls:
        params = _normalize_json_schema(decl.get("parameters") or {"type": "object", "properties": {}})
        tools.append({
            "type": "function",
            "function": {
                "name": decl["name"],
                "description": decl.get("description", ""),
                "parameters": params,
            },
        })
    return tools


def get_farm_schema(table_name: str = "", farm_id: str = "0320013") -> dict[str, Any]:
    """Return exact column names & data types for farm DB tables so SQL queries never guess."""
    from backend.ai_agent import _get_conn

    conn = _get_conn(farm_id)
    try:
        with conn.cursor() as cur:
            tname = (table_name or "").strip().lower()
            if tname:
                cur.execute(
                    """
                    SELECT column_name, data_type
                    FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = %s
                    ORDER BY ordinal_position
                    """,
                    (tname,),
                )
                cols = [{"column": r["column_name"], "type": r["data_type"]} for r in cur.fetchall()]
                if not cols:
                    cur.execute(
                        "SELECT table_name FROM information_schema.tables WHERE table_schema='public' ORDER BY table_name"
                    )
                    return {
                        "error": f"Table '{tname}' not found",
                        "available_tables": [r["table_name"] for r in cur.fetchall()],
                    }
                return {"farm_id": farm_id, "table": tname, "columns": cols}

            cur.execute(
                """
                SELECT table_name, array_agg(column_name ORDER BY ordinal_position) AS cols
                FROM information_schema.columns
                WHERE table_schema = 'public'
                GROUP BY table_name
                ORDER BY table_name
                """
            )
            return {
                "farm_id": farm_id,
                "tables": {r["table_name"]: list(r["cols"] or []) for r in cur.fetchall()},
            }
    finally:
        conn.close()


def get_herd_yield_and_pregnancy(
    min_days_pregnant: int | None = None,
    max_days_pregnant: int | None = None,
    milking_only: bool = True,
    group: str | None = None,
    limit: int = 250,
    farm_id: str = "0320013",
) -> dict[str, Any]:
    """
    Fast one-shot herd view joining active cows with gestation days, full 24h daily milk,
    weekly average daily ECM, latest AfiFarm daily ECM, and accurate ECM/milk ratio.
    """
    from backend.ai_agent import _get_conn

    conn = _get_conn(farm_id)
    try:
        where = ["cms.herd_status = 'ACTIVE'"]
        params: list[Any] = []
        if milking_only:
            where.append(
                "(cms.current_group LIKE 'חולבות%%' OR COALESCE(cms.last_daily_yield, 0) > 0 OR COALESCE(cms.weekly_ecm, 0) > 0)"
            )
        if group and group.strip():
            where.append("cms.current_group = %s")
            params.append(group.strip())
        if min_days_pregnant is not None:
            where.append("COALESCE(ls.days_pregnant, -1) >= %s")
            params.append(int(min_days_pregnant))
        if max_days_pregnant is not None:
            where.append("COALESCE(ls.days_pregnant, 9999) <= %s")
            params.append(int(max_days_pregnant))

        lim = max(1, min(int(limit or 250), 400))
        where_sql = "WHERE " + " AND ".join(where)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                WITH latest_snap AS (
                    SELECT DISTINCT ON (animal_uuid)
                        animal_uuid,
                        NULLIF(payload->>'lactation', '')::int AS lactation,
                        NULLIF(payload->>'days_in_milk', '')::int AS days_in_milk,
                        NULLIF(payload->>'days_pregnant', '')::int AS days_pregnant,
                        NULLIF(payload->>'last_scc', '')::numeric AS last_scc
                    FROM events_ledger
                    WHERE event_category = 'HERD_SNAPSHOT'
                    ORDER BY animal_uuid, event_date DESC
                ),
                latest_afi AS (
                    SELECT DISTINCT ON (animal_uuid)
                        animal_uuid,
                        report_date AS afi_date,
                        ecm_today,
                        gynecological_status
                    FROM afimilk_daily_metrics
                    ORDER BY animal_uuid, report_date DESC, report_at DESC
                ),
                latest_afi_full_day AS (
                    SELECT DISTINCT ON (d.animal_uuid)
                        d.animal_uuid,
                        d.report_date AS full_day_date,
                        d.sum_yield
                    FROM (
                        SELECT animal_uuid, report_date, SUM(daily_yield) AS sum_yield
                        FROM afimilk_daily_metrics
                        WHERE daily_yield IS NOT NULL
                        GROUP BY animal_uuid, report_date
                        HAVING COUNT(*) >= 2
                    ) d
                    ORDER BY d.animal_uuid, d.report_date DESC
                )
                SELECT
                    a.farm_tag,
                    cms.current_group,
                    ls.lactation,
                    ls.days_in_milk,
                    ls.days_pregnant,
                    ROUND(COALESCE(cms.last_daily_yield, lfd.sum_yield)::numeric, 2) AS daily_milk_kg,
                    ROUND(cms.weekly_ecm::numeric, 2) AS weekly_ecm_kg,
                    ROUND(la.ecm_today::numeric, 2) AS latest_ecm_kg,
                    ROUND((COALESCE(cms.weekly_ecm, la.ecm_today) / NULLIF(COALESCE(cms.last_daily_yield, lfd.sum_yield), 0))::numeric, 3) AS ecm_to_milk_ratio,
                    ls.last_scc,
                    la.gynecological_status,
                    cms.marked_for_exit,
                    cms.last_milk_date
                FROM animals a
                JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
                LEFT JOIN latest_snap ls ON ls.animal_uuid = a.animal_uuid
                LEFT JOIN latest_afi la ON la.animal_uuid = a.animal_uuid
                LEFT JOIN latest_afi_full_day lfd ON lfd.animal_uuid = a.animal_uuid
                {where_sql}
                ORDER BY ls.days_pregnant DESC NULLS LAST, a.farm_tag ASC
                LIMIT %s
                """,
                params + [lim],
            )
            rows = [dict(r) for r in cur.fetchall()]
        return json.loads(
            json.dumps(
                {
                    "farm_id": farm_id,
                    "returned": len(rows),
                    "note": "daily_milk_kg is full 24h yield; weekly_ecm_kg is 7d daily avg ECM; latest_ecm_kg is AfiFarm ecm_today.",
                    "cows": rows,
                },
                ensure_ascii=False,
                default=str,
            )
        )
    finally:
        conn.close()


_V2_EXTRA_TOOL_DECLS: list[dict[str, Any]] = [
    {
        "name": "get_farm_schema",
        "description": "מחזיר שמות עמודות וסוגים מדויקים של טבלה במסד הנתונים (או רשימת כל הטבלאות ועמודותיהן) כדי לא לנחש SQL.",
        "parameters": {
            "type": "object",
            "properties": {
                "table_name": {"type": "string", "description": "שם הטבלה (אופציונלי; ריק מחזיר את כל הטבלאות)."},
                "farm_id": {"type": "string"},
            },
        },
    },
    {
        "name": "get_herd_yield_and_pregnancy",
        "description": (
            "שולף במכה אחת פרות פעילות עם קבוצה, תחלובה, ימ\"ח, ימי הריון, חלב יומי מלא (24 שעות), "
            "חמ\"מ שבועי ממוצע, חמ\"מ יומי אחרון מאפימילק, ויחס חמ\"מ/חלב מחושב. אידיאלי למועמדות לייבוש וסינוני תנובה."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "min_days_pregnant": {"type": "integer"},
                "max_days_pregnant": {"type": "integer"},
                "milking_only": {"type": "boolean"},
                "group": {"type": "string"},
                "limit": {"type": "integer"},
                "farm_id": {"type": "string"},
            },
        },
    },
]


def _run_sql_with_column_hints(sql: str, limit: int = 80, farm_id: str = "0320013") -> dict[str, Any]:
    """Run read SQL; if it fails (e.g. unknown column), append actual table columns to avoid repeated guessing."""
    from backend.ai_agent import run_farm_read_sql

    try:
        return run_farm_read_sql(sql=sql, limit=limit, farm_id=farm_id)
    except Exception as exc:
        err_msg = str(exc)
        hints: dict[str, list[str]] = {}
        try:
            schema = get_farm_schema("", farm_id=farm_id)
            all_tbls = schema.get("tables") or {}
            low_sql = (sql or "").lower()
            for tname, cols in all_tbls.items():
                if tname in low_sql:
                    hints[tname] = cols
        except Exception:
            pass
        return {
            "error": err_msg,
            "table_columns_hint": hints or "Call get_farm_schema to inspect exact table columns.",
        }


def _call_openai_compat(
    candidates: list[tuple[str, str, str, str]],
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    deadline: float,
    temperature: float = 0.1,
) -> tuple[dict[str, Any] | None, str | None, str | None, str | None]:
    """Call OpenAI-compatible Chat Completions across Grok / Muse / Gemini fallback chain."""
    last_err = ""
    for pid, url, key, model_id in candidates:
        rem = deadline - time.monotonic()
        if rem <= 3.0:
            last_err = "DEADLINE_EXCEEDED"
            break
        req_timeout = min(30.0 if "pro" in model_id or "reasoning" in model_id else 22.0, max(5.0, rem - 1.0))
        payload: dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "temperature": temperature,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }
        for attempt in range(2):
            try:
                resp = httpx.post(url, headers=headers, json=payload, timeout=req_timeout)
            except (httpx.TimeoutException, httpx.RequestError) as exc:
                last_err = f"{pid}:{model_id} network error: {exc}"
                break

            if resp.status_code == 200:
                try:
                    data = resp.json()
                    choices = data.get("choices") or []
                    if choices and isinstance(choices[0].get("message"), dict):
                        return choices[0]["message"], pid, model_id, None
                    last_err = f"{pid}:{model_id} empty choices"
                    break
                except Exception as exc:
                    last_err = f"{pid}:{model_id} invalid json: {exc}"
                    break

            body_txt = (resp.text or "")[:300]
            last_err = f"{pid}:{model_id} HTTP {resp.status_code}: {body_txt}"
            if resp.status_code in (401, 402, 403):
                _EXHAUSTED_UNTIL[(pid, model_id)] = time.time() + 1800
                break
            if resp.status_code == 429:
                if any(m in body_txt for m in ("PerDay", "free_tier", "limit: 0")):
                    _EXHAUSTED_UNTIL[(pid, model_id)] = time.time() + 900
                    break
                if attempt == 0 and (deadline - time.monotonic()) > 10.0:
                    time.sleep(0.7)
                    continue
                break
            if resp.status_code == 400 and "temperature" in body_txt.lower() and "temperature" in payload:
                payload.pop("temperature", None)
                continue
            break

    logger.warning("chat_engine_v2 exhausted candidates: %s", last_err)
    return None, None, None, last_err or _FRIENDLY_ERROR_MSG


def _build_openai_history(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    msgs: list[dict[str, Any]] = []
    for r in rows:
        role = "user" if r.get("role") == "user" else "assistant"
        text = str(r.get("content") or "").strip()
        if not text:
            continue
        if role == "assistant" and any(text.startswith(p) for p in _FAILED_HISTORY_PREFIXES):
            continue
        if msgs and msgs[-1]["role"] == role:
            if role == "user" and msgs[-1]["content"] == text:
                continue
            msgs[-1]["content"] += "\n\n" + text
        else:
            msgs.append({"role": role, "content": text})
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    return msgs


def _refresh_summary_v2(
    candidates: list[tuple[str, str, str, str]],
    older_msgs: list[dict[str, Any]],
    prev_summary: str | None,
) -> str | None:
    if not older_msgs or not candidates:
        return prev_summary
    transcript = "\n".join(
        f"{'רפתן' if m['role'] == 'user' else 'בקאי'}: {str(m.get('content') or '')[:350]}"
        for m in older_msgs[-20:]
    )
    prompt = (
        "סכם בעברית קצרה (עד 6 נקודות) רק עובדות חשובות, מספרי פרות והחלטות מהשיחה המוקדמת:\n"
        + (f"סיכום קודם:\n{prev_summary}\n\n" if prev_summary else "")
        + f"הודעות קודמות:\n{transcript}"
    )
    msg, _, _, _ = _call_openai_compat(
        candidates,
        [{"role": "user", "content": prompt}],
        tools=None,
        deadline=time.monotonic() + 12.0,
        temperature=0.1,
    )
    txt = str((msg or {}).get("content") or "").strip()
    return txt or prev_summary


def _postprocess_answer(answer: str, farm_id: str, question: str, tools_used: list[str]) -> str:
    from backend.ai_agent import (
        PUBLIC_BASE_URL,
        _build_report_urls,
        _strip_leaked_tool_names,
        _verify_url_live,
    )
    from backend.reports import get_report, parse_markdown_to_sections, save_report

    text = _strip_leaked_tool_names(answer or "")
    if "$" in text:
        text = re.sub(r"\$([A-Za-z]+)_\{([^}]+)\}\$", r"\1(\2)", text)
        text = re.sub(r"\$([A-Za-z]+)_([^\s$]+)\$", r"\1\2", text)

    text = re.sub(
        r"\[#?(\d+)\]\(https?://(?!bakai-ii-cloud\.onrender\.com)[^\s)]+\)",
        r"#\1",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"https?://[^\s)\"'>]+?(/api/farms/)", rf"{PUBLIC_BASE_URL}\1", text, flags=re.IGNORECASE)
    text = re.sub(r"https?://(?:www\.)?bakai\.app\b", PUBLIC_BASE_URL, text, flags=re.IGNORECASE)

    rid_pattern = re.compile(
        r"(https?://[^\s)\"'>]+)?(/api/farms/[^/\s]+/reports/([0-9a-fA-F-]{36})(?:/view|/download)?(?:\?[^\s)\"'>]*)?)"
    )
    matches = list(rid_pattern.finditer(text))
    if matches:
        rep_cache: dict[str, dict] = {}
        for m in matches:
            rid = m.group(3)
            if rid in rep_cache:
                continue
            rep = get_report(farm_id, rid)
            if not rep:
                summary_txt, parsed_sections = parse_markdown_to_sections(text)
                if not parsed_sections:
                    parsed_sections = [{"heading": "סיכום ממצאים", "text": text}]
                rep = save_report(
                    farm_id=farm_id,
                    title=(question.strip()[:70] or "דוח בקאי"),
                    summary=summary_txt[:400],
                    sections=parsed_sections,
                    report_kind="chat_export",
                )
            if rep:
                rep_cache[rid] = rep

        def _rewrite_rep_url(m: re.Match) -> str:
            path_part = m.group(2)
            rid = m.group(3)
            rep = rep_cache.get(rid)
            if not rep:
                return f"{PUBLIC_BASE_URL}{path_part}"
            urls = _build_report_urls(farm_id, rep["report_id"], rep.get("share_token") or "")
            if "/download" in path_part:
                if "format=docx" in path_part:
                    return urls["docx_url"]
                if "format=csv" in path_part:
                    return urls["csv_url"]
                if "format=html" in path_part:
                    return urls["html_url"]
            return urls["view_url"]

        text = rid_pattern.sub(_rewrite_rep_url, text)
        if rep_cache and "create_report_document" not in tools_used:
            tools_used.append("create_report_document")

        outgoing_urls = sorted(set(re.findall(r"https?://[^\s)\"'>]+/api/farms/[^\s)\"'>]+", text)))
        for bad_u in outgoing_urls[:4]:
            ok, err = _verify_url_live(bad_u)
            if not ok:
                text = text.replace(bad_u, f"[הקישור הוסר — {err}]")

    return text.strip()


def ask_bakai_chat_v2(
    question: str,
    farm_id: str = "0320013",
    session_id: str | None = None,
    channel: str = "web",
    attachments: list[dict] | None = None,
    user_role: str | None = None,
    studio_mode: bool = False,
    on_event: Any = None,
    provider: str | None = None,
) -> dict[str, Any]:
    """Modular, multi-provider (Grok / Muse / Gemini) BakAI-II chat orchestrator."""
    from backend.ai_agent import (
        BAKAI_MAIN_GLOBAL_INSTRUCTION,
        TOOL_DECLARATIONS,
        TOOLS_MAP,
        _FARM_BUILDER_ADMIN_TOOLS,
        _SUPER_ADMIN_ONLY_TOOLS,
        _SUPER_ADMIN_TOOL_DECLS,
        _TOOL_STATUS_LABELS,
        _get_conn,
        _json_safe,
        _sanitize_attachments,
        ensure_chat_schema,
    )

    def _emit(ev: dict[str, Any]) -> None:
        if on_event:
            try:
                on_event(ev)
            except Exception:
                pass

    candidates = _resolve_provider_models(provider)
    if not candidates:
        raise RuntimeError("No AI chat provider key configured (set XAI_API_KEY, META_API_KEY, or GEMINI_API_KEY)")

    clean_atts = _sanitize_attachments(attachments)
    q_text = (question or "").strip()
    if not q_text and clean_atts:
        q_text = "נתח את התמונה / לכידת המסך המצורפת."

    farm_id = str(farm_id or "0320013").strip()
    is_main_global = farm_id.upper() == "MAIN"
    if is_main_global and user_role != "super_admin":
        raise PermissionError("MAIN global chat context is restricted to super_admin")
    if is_main_global:
        farm_id = "MAIN"

    farm_label = "כל המערכת והרפתות (מצב תפעולי — MAIN)" if is_main_global else f"משק {farm_id}"
    conn = _get_conn()
    try:
        ensure_chat_schema(conn)
        with conn.cursor() as cur:
            if not is_main_global:
                try:
                    cur.execute("SELECT farm_name FROM farms WHERE farm_id = %s", (farm_id,))
                    frow = cur.fetchone()
                    if frow and frow.get("farm_name"):
                        farm_label = f"{frow['farm_name']} (משק {farm_id})"
                except Exception:
                    pass
            if session_id:
                cur.execute(
                    "SELECT session_id::text AS session_id, title, summary, summarized_count FROM chat_sessions WHERE session_id = %s::uuid AND farm_id = %s",
                    (session_id, farm_id),
                )
                sess = cur.fetchone()
                if not sess:
                    session_id = None
            if not session_id:
                cur.execute(
                    "INSERT INTO chat_sessions (farm_id, title) VALUES (%s, %s) RETURNING session_id::text AS session_id, title, summary, summarized_count",
                    (farm_id, (q_text[:60] or "שיחה חדשה")),
                )
                sess = cur.fetchone()
                session_id = sess["session_id"]
                conn.commit()

            cur.execute(
                "SELECT role, content, created_at FROM chat_messages WHERE session_id = %s::uuid ORDER BY seq ASC, created_at ASC",
                (session_id,),
            )
            all_msgs = [dict(r) for r in cur.fetchall()]

            summary = sess["summary"]
            summarized_count = sess["summarized_count"] or 0
            if len(all_msgs) > (V2_MAX_HISTORY_MESSAGES + 6) and (len(all_msgs) - V2_MAX_HISTORY_MESSAGES) >= (summarized_count + 8):
                older = all_msgs[:-V2_MAX_HISTORY_MESSAGES]
                new_summary = _refresh_summary_v2(candidates, older[summarized_count:], summary)
                if new_summary:
                    summary = new_summary
                    summarized_count = len(older)
                    cur.execute(
                        "UPDATE chat_sessions SET summary = %s, summarized_count = %s WHERE session_id = %s::uuid",
                        (summary, summarized_count, session_id),
                    )
                    conn.commit()

            cur.execute(
                "INSERT INTO chat_messages (session_id, role, content, attachments) VALUES (%s::uuid, 'user', %s, %s) RETURNING seq, created_at",
                (session_id, q_text, Json(clean_atts) if clean_atts else None),
            )
            _u_row = cur.fetchone()
            user_seq = int(_u_row["seq"])
            user_created_at = _u_row["created_at"].isoformat() if isinstance(_u_row.get("created_at"), datetime) else None
            cur.execute(
                "UPDATE chat_sessions SET title = COALESCE(NULLIF(title, ''), %s), updated_at = NOW() WHERE session_id = %s::uuid",
                (q_text[:60], session_id),
            )
            conn.commit()
            recent_msgs = all_msgs[-V2_MAX_HISTORY_MESSAGES:]
    finally:
        conn.close()

    _emit({
        "type": "session",
        "session_id": session_id,
        "user_seq": user_seq,
        "user_created_at": user_created_at,
    })

    # Build clean system prompt + exact schema
    if is_main_global:
        sys_parts = [BAKAI_MAIN_GLOBAL_INSTRUCTION, _SCHEMA_CHEATSHEET]
    else:
        sys_parts = [_V2_FARM_PROMPT.replace("{farm_label}", farm_label), _SCHEMA_CHEATSHEET]
    sys_parts.append(f"הזמן הנוכחי: {datetime.now().strftime('%Y-%m-%d %H:%M')}.")
    if str(farm_id) == "155100":
        sys_parts.append(
            "רפת אבידן (155100): דוחות שקילות, ADG, קולוסטרום והעברות קיימים במסד (טבלאות `avidan_*`). השתמש בכלי נתוני אבידן או SQL לפני תשובה."
        )
    if studio_mode:
        sys_parts.append(
            "מצב סטודיו פעיל: בעת בניית/עדכון דף מותאם, בדוק `list_farm_custom_apps` ושמור דרך `save_farm_custom_app` והחזר `/app/custom/{farm_id}/{slug}`."
        )
    if (channel or "").strip().lower() == "whatsapp":
        sys_parts.append("ערוץ WhatsApp: ענה בבולטים קצרים (*כותרת:* ערך) בלי טבלאות רחבות.")
    if user_role == "super_admin":
        sys_parts.append("הרשאת super_admin: ניתן לתשאל כל רפת (`farm_id` / `target_farm`), לשגר משימות מרחוק ולקרוא קוד בקאי-II.")
    if summary:
        sys_parts.append(f"רקע קצר מהשיחה המוקדמת:\n{summary}")

    system_prompt = "\n\n".join(sys_parts)

    # Tool list & local handlers
    raw_decls = list(TOOL_DECLARATIONS[0]["functionDeclarations"]) + _V2_EXTRA_TOOL_DECLS
    if user_role == "super_admin":
        raw_decls = raw_decls + list(_SUPER_ADMIN_TOOL_DECLS)
    openai_tools = _convert_tools_to_openai(raw_decls)

    local_tools = dict(TOOLS_MAP)
    local_tools["get_farm_schema"] = get_farm_schema
    local_tools["get_herd_yield_and_pregnancy"] = get_herd_yield_and_pregnancy
    local_tools["run_farm_read_sql"] = _run_sql_with_column_hints

    messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    messages.extend(_build_openai_history(recent_msgs))

    if clean_atts:
        user_content: list[dict[str, Any]] = [{"type": "text", "text": q_text}]
        for att in clean_atts:
            user_content.append({
                "type": "image_url",
                "image_url": {"url": f"data:{att['mime_type']};base64,{att['data_base64']}"},
            })
        messages.append({"role": "user", "content": user_content})
    else:
        messages.append({"role": "user", "content": q_text})

    deadline = time.monotonic() + V2_TOTAL_DEADLINE_SEC
    tools_used: list[str] = []
    seen_calls: set[tuple[str, str]] = set()
    answer_text = ""
    recoverable = False
    provider_used = None
    model_used = None

    def _synthesize_current_question() -> str:
        if not tools_used:
            return ""
        synth_msgs = list(messages) + [{
            "role": "user",
            "content": (
                f"ענה כעת אך ורק לשאלה האחרונה של המשתמש: \"{q_text}\"\n"
                "הסתמך על תוצאות הכלים שנשלפו בתור זה בלבד. אם נתון מסוים עדיין חסר — אמור בבירור מה נמצא ומה חסר בלי לחזור על נושאים ישנים."
            ),
        }]
        s_msg, _, _, _ = _call_openai_compat(
            candidates,
            synth_msgs,
            tools=None,
            deadline=time.monotonic() + 18.0,
            temperature=0.1,
        )
        return str((s_msg or {}).get("content") or "").strip()

    try:
        for _step in range(V2_MAX_TOOL_ROUNDS):
            if time.monotonic() >= deadline - 4.0:
                answer_text = _synthesize_current_question()
                if not answer_text:
                    answer_text = _FRIENDLY_ERROR_MSG
                    recoverable = True
                break

            _emit({"type": "status", "text": "מנסח תשובה מהנתונים..." if tools_used else "קורא את הבקשה ומנתח..."})
            msg, used_pid, used_mod, err = _call_openai_compat(
                candidates,
                messages,
                tools=openai_tools,
                deadline=deadline,
                temperature=0.1,
            )
            if used_pid:
                provider_used = used_pid
                model_used = used_mod
            if err or not msg:
                answer_text = _synthesize_current_question()
                if not answer_text:
                    answer_text = _FRIENDLY_ERROR_MSG
                    recoverable = True
                break

            # Preserve assistant message verbatim (keeps Gemini 3 thought_signature on tool_calls)
            messages.append(msg)
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                txt = str(msg.get("content") or "").strip()
                if txt:
                    answer_text = txt
                else:
                    answer_text = _FRIENDLY_ERROR_MSG
                    recoverable = True
                break

            for tc in tool_calls:
                tc_id = str(tc.get("id") or f"call_{len(tools_used)}")
                fn_obj = tc.get("function") or {}
                fn_name = str(fn_obj.get("name") or "")
                raw_args = fn_obj.get("arguments") or "{}"
                try:
                    fn_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except Exception:
                    fn_args = {}
                if not isinstance(fn_args, dict):
                    fn_args = {}

                _missing_main_farm = False
                if user_role == "super_admin":
                    req_farm = fn_args.get("farm_id") or fn_args.get("target_farm")
                    if fn_name not in _SUPER_ADMIN_ONLY_TOOLS:
                        if req_farm and str(req_farm).upper() != "MAIN":
                            try:
                                from backend.cloud_ops import resolve_target_farm

                                fn_args["farm_id"] = resolve_target_farm(
                                    str(req_farm),
                                    default_farm_id=("0320013" if is_main_global else farm_id),
                                )
                            except Exception:
                                if is_main_global:
                                    _missing_main_farm = True
                                else:
                                    fn_args["farm_id"] = farm_id
                        elif is_main_global:
                            _missing_main_farm = True
                        else:
                            fn_args["farm_id"] = farm_id
                    elif not is_main_global and not fn_args.get("farm_id"):
                        fn_args["farm_id"] = farm_id
                else:
                    fn_args["farm_id"] = farm_id

                if fn_name in _SUPER_ADMIN_ONLY_TOOLS and user_role != "super_admin":
                    result = {"error": "Tool restricted to super_admin"}
                elif fn_name in _FARM_BUILDER_ADMIN_TOOLS and user_role not in ("farm_admin", "super_admin"):
                    result = {"error": "פעולה זו מותרת למנהל הרפת בלבד."}
                elif _missing_main_farm:
                    result = {"error": "במצב MAIN יש לציין farm_id (למשל '0320013' או '155100')."}
                else:
                    sig = (fn_name, json.dumps(fn_args, sort_keys=True, ensure_ascii=False, default=str))
                    if sig in seen_calls:
                        result = {"notice": "כלי זה כבר רץ עם אותם פרמטרים. השתמש בנתונים שכבר חזרו וענה כעת."}
                    else:
                        seen_calls.add(sig)
                        tools_used.append(fn_name)
                        label = _TOOL_STATUS_LABELS.get(
                            fn_name,
                            "שולף ימי הריון ותנובות מהעדר..." if fn_name == "get_herd_yield_and_pregnancy" else "בודק נתונים במערכת...",
                        )
                        _emit({"type": "status", "text": label})
                        fn = local_tools.get(fn_name)
                        if fn is None:
                            result = {"error": f"Unknown tool: {fn_name}"}
                        else:
                            try:
                                if fn_name in ("save_farm_custom_app", "rollback_farm_custom_app"):
                                    fn_args.setdefault("_actor_label", "סוכן הרפת")
                                result = fn(**fn_args)
                            except Exception as exc:
                                logger.warning("V2 tool %s failed on farm %s: %s", fn_name, farm_id, exc)
                                result = {"error": str(exc)}

                safe_res = _json_safe(result)
                res_json = json.dumps(safe_res, ensure_ascii=False, default=str)
                if len(res_json) > 36000:
                    res_json = res_json[:36000] + ' ...[truncated]"}'
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "content": res_json,
                })
        else:
            answer_text = _synthesize_current_question()
            if not answer_text:
                answer_text = _FRIENDLY_ERROR_MSG
                recoverable = True
    except Exception as exc:
        logger.exception("ask_bakai_chat_v2 failed cleanly on farm %s: %s", farm_id, exc)
        answer_text = _FRIENDLY_ERROR_MSG
        recoverable = True

    if not recoverable and answer_text:
        answer_text = _postprocess_answer(answer_text, farm_id, q_text, tools_used)

    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO chat_messages (session_id, role, content, tool_calls) VALUES (%s::uuid, 'assistant', %s, %s) RETURNING seq, created_at",
                (session_id, answer_text, Json(tools_used) if tools_used else None),
            )
            _b_row = cur.fetchone()
            bot_seq = int(_b_row["seq"])
            bot_created_at = _b_row["created_at"].isoformat() if isinstance(_b_row.get("created_at"), datetime) else None
            cur.execute(
                "UPDATE chat_sessions SET title = COALESCE(NULLIF(title, ''), %s), updated_at = NOW() WHERE session_id = %s::uuid",
                (q_text[:60], session_id),
            )
            cur.execute("SELECT COUNT(*) AS cnt FROM chat_messages WHERE session_id = %s::uuid", (session_id,))
            msg_count = cur.fetchone()["cnt"]
            cur.execute("SELECT title FROM chat_sessions WHERE session_id = %s::uuid", (session_id,))
            title_row = cur.fetchone()
        conn.commit()
    finally:
        conn.close()

    out_payload = {
        "session_id": session_id,
        "title": title_row["title"] if title_row else q_text[:60],
        "answer": answer_text,
        "tools_used": tools_used,
        "message_count": msg_count,
        "user_seq": user_seq,
        "user_created_at": user_created_at,
        "seq": bot_seq,
        "created_at": bot_created_at,
        "recoverable": recoverable,
        "retry_question": q_text if recoverable else None,
        "engine": "v2",
        "provider": provider_used,
        "model": model_used,
    }
    if on_event and answer_text and not recoverable:
        step = 120
        for i in range(0, len(answer_text), step):
            _emit({"type": "chunk", "text": answer_text[i:i + step]})
    _emit({"type": "done", "payload": {"farm_id": farm_id, "question": question, **out_payload}})
    return out_payload
