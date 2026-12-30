"""BakAI-II Operational Inseminator API (/api/farms/{farm_id}/insem/*).

Company-scoped ('שיאון' / 'פריון') visit & field execution app backed by Neon PostgreSQL:
- Home Candidates table + "הכנס לביקור מזריע" action
- Active & Historical Visits list (merged with events_ledger INSEM history)
- 4 Active Visit Stages:
  1. דף הודעה למזריע (draft/WhatsApp message)
  2. דף קשירה (multi-worker synced binding checkboxes + 'נתפסו ולא רלוונטיות')
  3. דף למזריע (atomic cow_work_claims + immediate INSEM write-through to events_ledger & NOA outbox)
  4. הדפסת המלצות (NOA-format A4 landscape recommendation sheet)
"""
from __future__ import annotations

import datetime as dt
import html as html_lib
import re
import threading
import time
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from psycopg2.extras import Json
from pydantic import BaseModel

from backend.auth import create_insem_share_token, get_core_conn, require_farm_access, resolve_farm_db_conn
from backend.version_info import BAKAI_VERSION_DISPLAY
from backend.mating_engine import PedigreeEngine, evaluate_pairing, load_farm_criteria
from ingestion.ingest_afimilk_alerts import sync_ready_insem_to_candidates

try:
    IL_TZ = ZoneInfo("Asia/Jerusalem")
except Exception:
    IL_TZ = dt.timezone(dt.timedelta(hours=2))

router = APIRouter(prefix="/api/farms/{farm_id}/insem", tags=["insem"])

COMPANIES = ("שיאון", "פריון")
CATCH_REASONS = [
    {"short": "פדומטר", "full": "פדומטר", "code": "24"},
    {"short": "אובסינק", "full": "אובסינק", "code": "46"},
    {"short": "דרישה שקטה", "full": "דרישה שקטה", "code": "16"},
    {"short": "עמדה", "full": "עמדה", "code": "12"},
    {"short": "קפצה", "full": "קפצה", "code": "13"},
    {"short": "ברחה", "full": "ברחה", "code": "14"},
    {"short": "ריר בלבד", "full": "ריר בלבד", "code": "15"},
    {"short": "דורשת מאתמול", "full": "דורשת מאתמול", "code": "11"},
    {"short": "לפי רופא", "full": "לפי רופא", "code": "17"},
    {"short": "לפי רפתן", "full": "לפי רפתן", "code": "23"},
    {"short": "פרוגסטרון", "full": "לפי בדיקת פרוגסטרון", "code": "7"},
    {"short": "הורדת ג.צהוב", "full": "אחרי הורדת ג.צהוב", "code": "8"},
    {"short": "השתלת עוברים", "full": "הזרעה להשתלת עוברים", "code": "90"},
    {"short": "שטיפת עובר", "full": "אחרי שטיפת עובר", "code": "93"},
    {"short": "אינה בהזרעה", "full": "אינה בהזרעה", "code": ""},
    {"short": "כבר הוזרעה", "full": "כבר הוזרעה", "code": ""},
    {"short": "לא נמצאה", "full": "לא נמצאה בשטח", "code": ""},
    {"short": "אחר", "full": "אחר", "code": ""},
]
SUBMISSION_REASONS = [
    "פדומטר", "אובסינק", "סינכרון", "דרישה שקטה", "לפי רופא",
    "לפי רפתן", "דורשת מאתמול", "השתלת עוברים", "שטיפת עובר", "אחר",
]
NOT_INSEM_REASONS = ["לא דורשת", "ריר דמי", "לא נמצאה", "ציסטה", "אינה בהזרעה", "אחר"]

_SCHEMA_READY_KEYS: set[str] = set()
_SCHEMA_LOCK = threading.Lock()
_HIST_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_HIST_LOCK = threading.Lock()
_INSEM_CACHE: dict[tuple[str, str], tuple[float, Any]] = {}
_INSEM_CACHE_LOCK = threading.Lock()
_SYNC_TS: dict[tuple[str, str], float] = {}


def _prune_cache(cache_dict: dict[Any, tuple[float, Any]], now_m: float, max_entries: int, ttl_sec: float) -> None:
    expired = [k for k, v in cache_dict.items() if (now_m - v[0]) >= ttl_sec]
    for k in expired:
        cache_dict.pop(k, None)
    while len(cache_dict) >= max_entries:
        oldest_k = min(cache_dict.items(), key=lambda kv: kv[1][0])[0]
        cache_dict.pop(oldest_k, None)


def _get_pedigree_engine(cur, farm_id: str) -> PedigreeEngine:
    from backend.mating_engine import get_pedigree_engine_cached

    return get_pedigree_engine_cached(cur, farm_id)


def _ensure_insem_schema(conn, farm_id: str | None = None) -> None:
    pool_obj = getattr(conn, "_pool", None)
    key = f"{farm_id or ''}:{id(pool_obj) if pool_obj is not None else id(conn)}"
    if key in _SCHEMA_READY_KEYS:
        return
    with _SCHEMA_LOCK:
        if key in _SCHEMA_READY_KEYS:
            return
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS insem_visits (
                    visit_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
                    visit_date DATE NOT NULL,
                    company VARCHAR(24) NOT NULL DEFAULT 'שיאון',
                    inseminator_name TEXT,
                    status VARCHAR(24) NOT NULL DEFAULT 'active'
                        CHECK (status IN ('active', 'completed')),
                    message_text TEXT,
                    message_sent_at TIMESTAMPTZ,
                    created_by TEXT,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    UNIQUE (farm_id, visit_date)
                );
                CREATE TABLE IF NOT EXISTS insem_catch_extras (
                    extra_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
                    work_date DATE NOT NULL,
                    cow_number VARCHAR(32) NOT NULL,
                    reason_short TEXT NOT NULL,
                    reason_full TEXT,
                    reason_code TEXT,
                    worker_name TEXT,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );
                ALTER TABLE insem_candidates ADD COLUMN IF NOT EXISTS visit_id UUID;
                ALTER TABLE insem_candidates ADD COLUMN IF NOT EXISTS in_visit BOOLEAN NOT NULL DEFAULT FALSE;
                ALTER TABLE insem_candidates ADD COLUMN IF NOT EXISTS caught BOOLEAN NOT NULL DEFAULT FALSE;
                ALTER TABLE insem_candidates ADD COLUMN IF NOT EXISTS caught_by TEXT;
                ALTER TABLE insem_candidates ADD COLUMN IF NOT EXISTS caught_at TIMESTAMPTZ;
                ALTER TABLE insem_candidates ADD COLUMN IF NOT EXISTS manual_bull_id TEXT;
                ALTER TABLE insem_candidates ADD COLUMN IF NOT EXISTS manual_bull_name TEXT;
                ALTER TABLE insem_candidates ADD COLUMN IF NOT EXISTS submission_reason TEXT;
                ALTER TABLE insem_candidates ADD COLUMN IF NOT EXISTS not_insem_reason TEXT;
                ALTER TABLE insem_candidates ADD COLUMN IF NOT EXISTS deferred BOOLEAN NOT NULL DEFAULT FALSE;
                ALTER TABLE insem_executions ADD COLUMN IF NOT EXISTS insem_code TEXT;
                ALTER TABLE insem_executions ADD COLUMN IF NOT EXISTS inseminator_noa_code TEXT;
                ALTER TABLE insem_executions ADD COLUMN IF NOT EXISTS noa_bull_id TEXT;
                ALTER TABLE insem_executions ADD COLUMN IF NOT EXISTS noa_bull_name TEXT;
                CREATE TABLE IF NOT EXISTS insem_code_aliases (
                    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
                    source_name TEXT NOT NULL,
                    noa_code VARCHAR(24) NOT NULL,
                    noa_name TEXT,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    PRIMARY KEY (farm_id, source_name)
                );
                ALTER TABLE noa_insem_outbox ADD COLUMN IF NOT EXISTS inseminator_noa_code TEXT;
                ALTER TABLE noa_insem_outbox ADD COLUMN IF NOT EXISTS submission_reason TEXT;
                ALTER TABLE noa_insem_outbox ADD COLUMN IF NOT EXISTS submission_reason_code TEXT;
            """)
        conn.commit()
        _SCHEMA_READY_KEYS.add(key)


def _today_il() -> dt.date:
    return dt.datetime.now(IL_TZ).date()


def _parse_date(s: str | None) -> dt.date:
    if not s:
        return _today_il()
    try:
        return dt.date.fromisoformat(str(s).strip()[:10])
    except ValueError:
        return _today_il()


def _clean(v: Any) -> str:
    return " ".join(str(v or "").split()).strip()


def invalidate_insem_cache(farm_id: str) -> None:
    with _HIST_LOCK:
        _HIST_CACHE.pop(farm_id, None)
    with _INSEM_CACHE_LOCK:
        for k in [k for k in _INSEM_CACHE if k[0] == farm_id]:
            _INSEM_CACHE.pop(k, None)
    try:
        from backend.mating_engine import invalidate_mating_catalog_cache
        invalidate_mating_catalog_cache(farm_id)
    except Exception:
        pass


def _bump(cur, farm_id: str) -> int:
    invalidate_insem_cache(farm_id)
    cur.execute("""
        INSERT INTO app_state_versions (farm_id, app_key, version, updated_at)
        VALUES (%s, 'insem', 1, NOW())
        ON CONFLICT (farm_id, app_key) DO UPDATE SET
            version = app_state_versions.version + 1,
            updated_at = NOW()
        RETURNING version;
    """, (farm_id,))
    return int(cur.fetchone()["version"])


def _infer_inseminator_company(name: str) -> str:
    s = name.strip()
    if s.endswith("- פ") or s.endswith("-פ") or "פריון" in s:
        return "פריון"
    return "שיאון"


REASONS_808_MAP: dict[str, str] = {
    "תקין": "0",
    "אחרי P.G עד 3 ימים": "1",
    "אחרי P.G עד 4 ימים": "2",
    "אחרי P.G עד 5 ימים": "3",
    "אחרי P.G": "3", "אחרי פ.ג": "3", "אחרי PG": "3", "אחרי ב.ה.": "3",
    "אחרי 2 זריקות P.G": "4",
    "שתל באוזן": "5",
    "פריד בנרתיק": "6", "פריד בנרתק": "6",
    "לפי בדיקת פרוגסטרון": "7", "פרוגסטרון": "7",
    "אחרי הורדת ג.צהוב": "8", "הורדת ג.צהוב": "8",
    "הקפאה כיוונית": "9",
    "ארגז הקפאה": "10",
    "דורשת מאתמול": "11",
    "עמדה": "12",
    "קפצה": "13",
    "ברחה": "14",
    "ריר בלבד": "15",
    "דרישה שקטה": "16",
    "לפי רופא": "17", "מרופא": "17",
    "זרמה פרטית": "18",
    "הזרעה בחצי מנה": "19", "חצי מנה": "19",
    "זירמה טריה": "21",
    "לפי רפתן": "23",
    "פדומטר": "24",
    "אובסינק": "46", "סינכרון": "46",
    "GRNH בהזרעה": "72", "GRNH": "72",
    "הזרעה להשתלת עוברים": "90", "השתלת עוברים": "90",
    "אחרי שטיפת עובר": "93", "שטיפת עובר": "93",
}


def _norm_insem_name(name: str | None) -> str:
    s = _clean(name)
    if not s:
        return ""
    s = re.sub(r"[-–]\s*(פ|פריון|שיאון)\s*$", "", s).strip()
    s = re.sub(r"\s+(פ|פריון|שיאון)\s*$", "", s).strip()
    return re.sub(r"[\s\-–'\"]+", "", s).lower()


def resolve_inseminator_noa_code(
    cur,
    farm_id: str,
    name: str | None,
    explicit_code: str | None = None,
) -> tuple[str | None, str | None]:
    """Resolve NOA table-inseminators numeric worker code from explicit code, farm alias, or farm_reference_rows."""
    exp = re.sub(r"\D", "", str(explicit_code or ""))
    if exp:
        cur.execute(
            """
            SELECT item_code, item_name FROM farm_reference_rows
            WHERE table_key = 'inseminators' AND TRIM(item_code) = %s
            ORDER BY COALESCE(is_active, TRUE) DESC LIMIT 1;
            """,
            (exp,),
        )
        r = cur.fetchone()
        return exp, (r["item_name"] if r else _clean(name) or None)

    nm = _clean(name)
    if not nm:
        return None, None
    if nm.isdigit():
        return nm, nm

    # 1. Explicit farm-level alias override
    cur.execute(
        """
        SELECT noa_code, noa_name FROM insem_code_aliases
        WHERE farm_id = %s AND LOWER(TRIM(source_name)) = LOWER(TRIM(%s))
        LIMIT 1;
        """,
        (farm_id, nm),
    )
    al = cur.fetchone()
    if al and _clean(al.get("noa_code")):
        return re.sub(r"\D", "", al["noa_code"]) or _clean(al["noa_code"]), al.get("noa_name") or nm

    # 2. Exact item_name match in NOA reference table (prefer active)
    cur.execute(
        """
        SELECT item_code, item_name FROM farm_reference_rows
        WHERE table_key = 'inseminators' AND TRIM(item_name) = %s
        ORDER BY CASE WHEN is_active IS TRUE THEN 0 WHEN is_active IS NULL THEN 1 ELSE 2 END, item_code
        LIMIT 1;
        """,
        (nm,),
    )
    ex = cur.fetchone()
    if ex and _clean(ex.get("item_code")):
        return re.sub(r"\D", "", ex["item_code"]) or _clean(ex["item_code"]), ex["item_name"]

    # 3. Unambiguous normalized match across active NOA inseminators
    target = _norm_insem_name(nm)
    if target:
        cur.execute(
            """
            SELECT item_code, item_name FROM farm_reference_rows
            WHERE table_key = 'inseminators' AND COALESCE(is_active, TRUE) = TRUE;
            """
        )
        matches = [
            r for r in cur.fetchall()
            if _clean(r.get("item_code")) and _norm_insem_name(r.get("item_name")) == target
        ]
        codes = {re.sub(r"\D", "", m["item_code"]) for m in matches if re.sub(r"\D", "", m["item_code"])}
        if len(codes) == 1:
            return next(iter(codes)), matches[0]["item_name"]

    return None, nm


def resolve_submission_reason_code(cur, reason: str | None) -> tuple[str, str]:
    """Resolve NOA table-808 submission reason code."""
    s = _clean(reason)
    if not s or s.lower() in ("manual", "manual_add"):
        return "תקין", "0"
    if s.lower() in ("afimilk_heat", "afimilk", "pedometer"):
        return "פדומטר", "24"
    if s.isdigit():
        return s, s
    if s in REASONS_808_MAP:
        return s, REASONS_808_MAP[s]
    cur.execute(
        """
        SELECT item_code, item_name FROM farm_reference_rows
        WHERE table_key = 'insem_reasons' AND TRIM(item_name) = %s
        LIMIT 1;
        """,
        (s,),
    )
    r = cur.fetchone()
    if r and _clean(r.get("item_code")):
        return s, _clean(r["item_code"])
    norm_s = " ".join(s.replace(".", "").split())
    for k, v in REASONS_808_MAP.items():
        if " ".join(k.replace(".", "").split()) == norm_s:
            return s, v
    return s, "0"
    return "שיאון"


def _normalize_company(raw: str | None) -> str | None:
    s = (raw or "").strip().lower()
    if s in ("שיאון", "sion"):
        return "שיאון"
    if s in ("פריון", "פרויון", "prion", "perion", "fertility"):
        return "פריון"
    return None


def _ensure_visit_row(
    cur, farm_id: str, vdate: dt.date, company: str = "שיאון", actor: str = "", insem_name: str | None = None
) -> dict[str, Any]:
    cur.execute("""
        INSERT INTO insem_visits (farm_id, visit_date, company, inseminator_name, status, created_by)
        VALUES (%s, %s, %s, NULLIF(%s,''), 'active', NULLIF(%s,''))
        ON CONFLICT (farm_id, visit_date) DO UPDATE SET
            updated_at = NOW()
        RETURNING visit_id::text AS visit_id, visit_date, company, inseminator_name, status,
                  message_text, message_sent_at;
    """, (farm_id, vdate, company, _clean(insem_name), _clean(actor)))
    r = dict(cur.fetchone())
    r["visit_date"] = r["visit_date"].isoformat()
    r["message_sent_at"] = r["message_sent_at"].isoformat() if r.get("message_sent_at") else None
    return r


def _get_last_company(cur, farm_id: str) -> str:
    cur.execute("""
        SELECT company
        FROM insem_visits
        WHERE farm_id = %s AND company IS NOT NULL AND company <> ''
        ORDER BY visit_date DESC, updated_at DESC
        LIMIT 1;
    """, (farm_id,))
    r = cur.fetchone()
    if r and r.get("company"):
        return _normalize_company(r["company"]) or "שיאון"
    return "שיאון"


def _company_beef_bull_stats(
    cur,
    farm_id: str,
    company: str,
    before_date: dt.date | None = None,
) -> dict[str, Any]:
    """Return the most-used concrete beef bull in the last 3 visits of `company` plus recent farm beef bulls."""
    comp = _normalize_company(company) or "שיאון"
    ref_dt = before_date or _today_il()
    cache_key = (farm_id, f"beef_stats:{comp}:{ref_dt.isoformat()}")
    now_m = time.monotonic()
    with _INSEM_CACHE_LOCK:
        hit = _INSEM_CACHE.get(cache_key)
        if hit and (now_m - hit[0]) < 60.0:
            return hit[1]

    cur.execute(
        """
        WITH beef_ref AS (
            SELECT DISTINCT ON (LTRIM(bull_id, '0'))
                   bull_id, bull_name, breed, LTRIM(bull_id, '0') AS nbid
            FROM (
                SELECT bull_id, bull_name,
                       COALESCE(NULLIF(raw_payload->>'breed', ''), '') AS breed,
                       0 AS prio
                FROM bull_catalog
                WHERE farm_id = %s AND (is_beef = TRUE OR company = 'בשר') AND bull_id <> '66667'
                UNION ALL
                SELECT COALESCE(NULLIF(item_code, ''), row_data->>'זיהוי פר') AS bull_id,
                       COALESCE(NULLIF(row_data->>'שם פר', ''), item_name) AS bull_name,
                       COALESCE(NULLIF(row_data->>'גזע הפר', ''), '') AS breed,
                       1 AS prio
                FROM farm_reference_rows
                WHERE table_key = 'bulls'
                  AND COALESCE(row_data->>'גזע הפר', '') ~* '(שרול|בלגי|אנגוס|לימוז|סימנטל|פלקווי|ווגיו|בשר)'
                  AND COALESCE(NULLIF(item_code, ''), row_data->>'זיהוי פר', '') <> '66667'
            ) sub
            WHERE NULLIF(bull_id, '') IS NOT NULL
            ORDER BY LTRIM(bull_id, '0'), prio
        ),
        visit_signals AS (
            SELECT dt, comp, COUNT(*) AS wt, MIN(src_prio) AS src_prio
            FROM (
                SELECT work_date AS dt, company AS comp, 1 AS src_prio
                FROM insem_executions
                WHERE farm_id = %s AND company IN ('שיאון', 'פריון') AND work_date < %s
                UNION ALL
                SELECT e.event_date::date AS dt,
                       CASE
                           WHEN COALESCE(e.payload->'fields'->>'חברה', '') ~ 'פריון'
                             OR COALESCE(e.payload->'fields'->>'שם מזריע', '') ~ '(-\\s*פ|פריון)' THEN 'פריון'
                           WHEN COALESCE(e.payload->'fields'->>'חברה', '') ~ 'שיאון' THEN 'שיאון'
                           ELSE bc.company
                       END AS comp,
                       2 AS src_prio
                FROM events_ledger e
                LEFT JOIN bull_catalog bc
                  ON bc.farm_id = %s
                 AND LTRIM(bc.bull_id, '0') = LTRIM(COALESCE(e.payload->'fields'->>'מספר פר', ''), '0')
                 AND bc.company IN ('שיאון', 'פריון')
                WHERE e.event_category IN ('INSEM', 'INSEMINATION')
                  AND e.event_date::date < %s
                UNION ALL
                SELECT visit_date AS dt, company AS comp, 3 AS src_prio
                FROM insem_visits
                WHERE farm_id = %s AND company IN ('שיאון', 'פריון') AND visit_date < %s
            ) raw_sig
            WHERE comp IN ('שיאון', 'פריון')
            GROUP BY dt, comp
        ),
        visit_comp AS (
            SELECT DISTINCT ON (dt) dt, comp
            FROM visit_signals
            ORDER BY dt DESC, src_prio ASC, wt DESC
        ),
        comp_visits AS (
            SELECT dt
            FROM visit_comp
            WHERE comp = %s
              AND EXISTS (
                  SELECT 1 FROM events_ledger e
                  WHERE e.event_category IN ('INSEM', 'INSEMINATION') AND e.event_date::date = visit_comp.dt
                  UNION ALL
                  SELECT 1 FROM insem_executions ex
                  WHERE ex.farm_id = %s AND ex.work_date = visit_comp.dt
              )
            ORDER BY dt DESC
            LIMIT 3
        ),
        all_beef_events AS (
            SELECT e.event_date::date AS dt,
                   COALESCE(a.farm_tag, e.animal_uuid::text) AS cow_key,
                   COALESCE(br.bull_id, NULLIF(TRIM(e.payload->'fields'->>'מספר פר'), '')) AS bid,
                   COALESCE(br.bull_name, NULLIF(TRIM(e.payload->'fields'->>'שם פר'), ''), br.bull_id) AS bname,
                   COALESCE(NULLIF(br.breed, ''), NULLIF(TRIM(e.payload->'fields'->>'גזע'), ''), '') AS breed,
                   (COALESCE(TRIM(e.payload->'fields'->>'מספר פר'), '') ~ '^[0-9]+$') AS has_num,
                   e.event_date AS ts
            FROM events_ledger e
            LEFT JOIN animals a ON a.animal_uuid = e.animal_uuid
            LEFT JOIN beef_ref br
              ON br.nbid = LTRIM(COALESCE(e.payload->'fields'->>'מספר פר', ''), '0')
              OR (COALESCE(TRIM(e.payload->'fields'->>'שם פר'), '') <> '' AND br.bull_name = TRIM(COALESCE(e.payload->'fields'->>'שם פר', '')))
              OR (COALESCE(TRIM(e.payload->'fields'->>'מספר פר'), '') <> '' AND br.bull_name = TRIM(COALESCE(e.payload->'fields'->>'מספר פר', '')))
            WHERE e.event_category IN ('INSEM', 'INSEMINATION')
              AND e.event_date::date < %s
              AND COALESCE(TRIM(e.payload->'fields'->>'מספר פר'), '') NOT IN ('', '66667')
              AND (
                  br.bull_id IS NOT NULL
                  OR (COALESCE(e.payload->'fields'->>'גזע', '') <> '' AND COALESCE(e.payload->'fields'->>'גזע', '') !~ 'הולשטיין')
              )
            UNION ALL
            SELECT ex.work_date AS dt,
                   ex.cow_number AS cow_key,
                   COALESCE(br.bull_id, ex.bull_id) AS bid,
                   COALESCE(br.bull_name, ex.bull_name, br.bull_id) AS bname,
                   COALESCE(br.breed, '') AS breed,
                   (COALESCE(ex.bull_id, '') ~ '^[0-9]+$') AS has_num,
                   ex.created_at AS ts
            FROM insem_executions ex
            LEFT JOIN beef_ref br
              ON br.nbid = LTRIM(COALESCE(ex.bull_id, ''), '0')
              OR (COALESCE(ex.bull_name, '') <> '' AND br.bull_name = TRIM(ex.bull_name))
            WHERE ex.farm_id = %s
              AND ex.work_date < %s
              AND ex.is_beef = TRUE
              AND COALESCE(TRIM(ex.bull_id), '') NOT IN ('', '66667')
        ),
        dedup_beef AS (
            SELECT DISTINCT ON (dt, cow_key) dt, cow_key, bid, bname, breed
            FROM all_beef_events
            WHERE bid IS NOT NULL AND bid <> '66667'
            ORDER BY dt, cow_key, has_num DESC, ts DESC
        )
        SELECT
            (SELECT ARRAY_AGG(dt::text ORDER BY dt DESC) FROM comp_visits) AS last_3_dates,
            d.bid AS bull_id,
            MAX(d.bname) AS bull_name,
            MAX(NULLIF(d.breed, '')) AS breed,
            COUNT(*) FILTER (WHERE d.dt IN (SELECT dt FROM comp_visits))::int AS uses_last3,
            COUNT(DISTINCT d.dt) FILTER (WHERE d.dt IN (SELECT dt FROM comp_visits))::int AS visits_last3,
            COUNT(*)::int AS total_uses,
            MAX(d.dt)::text AS last_used
        FROM dedup_beef d
        GROUP BY d.bid
        ORDER BY uses_last3 DESC, visits_last3 DESC, MAX(d.dt) DESC, total_uses DESC, d.bid
        LIMIT 12;
        """,
        (farm_id, farm_id, ref_dt, farm_id, ref_dt, farm_id, ref_dt, comp, farm_id, ref_dt, farm_id, ref_dt),
    )
    rows = [dict(r) for r in cur.fetchall()]
    last_3_dates = list((rows[0].get("last_3_dates") or []) if rows else [])
    recent_bulls: list[dict[str, Any]] = []
    for r in rows:
        recent_bulls.append({
            "bull_id": str(r["bull_id"]),
            "bull_name": str(r.get("bull_name") or r["bull_id"]),
            "breed": str(r.get("breed") or "בשר"),
            "uses_last3": int(r.get("uses_last3") or 0),
            "visits_last3": int(r.get("visits_last3") or 0),
            "total_uses": int(r.get("total_uses") or 0),
            "last_used": r.get("last_used"),
        })

    # If the company had 0 beef bulls in its last 3 visits, default to the most recently used farm beef bull
    default_bull = None
    if recent_bulls:
        if recent_bulls[0]["uses_last3"] > 0:
            default_bull = {**recent_bulls[0], "source": "last_3_visits"}
        else:
            fallback = max(recent_bulls, key=lambda x: (x.get("last_used") or "", x.get("total_uses") or 0))
            default_bull = {**fallback, "source": "recent_farm_beef"}

    res = {
        "company": comp,
        "last_3_dates": last_3_dates,
        "default_bull": default_bull,
        "recent_bulls": recent_bulls,
    }
    with _INSEM_CACHE_LOCK:
        now_s = time.monotonic()
        _prune_cache(_INSEM_CACHE, now_s, max_entries=24, ttl_sec=60.0)
        _INSEM_CACHE[cache_key] = (now_s, res)
    return res


def _build_share_url(request: Request, farm_id: str, visit_date: str, comp: str) -> tuple[str, int]:
    tok, exp = create_insem_share_token(farm_id, visit_date, comp, ttl_seconds=6 * 3600)
    base = str(request.base_url).rstrip("/")
    return f"{base}/app/insem/?farm={farm_id}&date={visit_date}&share={tok}", exp


def _evaluate_company_bulls(
    raw_list: list[dict[str, Any]] | None,
    cow_pi: float | None,
    cow_ecm: float | None,
    insem_cnt: int,
    comp: str,
    comp_bull_map: dict[str, dict[str, Any]],
    criteria: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[str]]:
    cheap_thresh = int(criteria.get("cheap_pool_insem_threshold") or 3)
    price_limit = float(criteria.get("cheap_pool_price_limit") or 50.0)
    needs_cheap = insem_cnt >= cheap_thresh

    valid: list[dict[str, Any]] = []
    rejected: list[str] = []
    for item in (raw_list or []):
        bid = str(item.get("bull_id") or "")
        live_b = comp_bull_map.get(bid)
        if not live_b:
            rejected.append(f"{item.get('bull_name', bid)}: ירד מלוח/מלאי {comp}")
            continue
        if needs_cheap:
            rp = live_b.get("raw_payload") or {}
            if comp == "פריון":
                price = rp.get("price")
                if price is None or float(price) >= price_limit:
                    rejected.append(f"{live_b['bull_name']}: מעל תקרת מחיר לפר זול ({price}₪)")
                    continue
            else:
                if rp.get("sion_pool") != "cheap" and "יבוא" in str(rp.get("noa_status") or ""):
                    rejected.append(f"{live_b['bull_name']}: אינו בפול ישראלי להזרעה {insem_cnt + 1}")
                    continue
        ev = evaluate_pairing(
            {"pi_score": cow_pi, "ecm_bv": cow_ecm},
            live_b,
            criteria,
            float(item.get("inbreeding_pct") or 0.0),
        )
        if ev["passed"]:
            valid.append(ev)
        else:
            rejected.append(f"{live_b['bull_name']}: {', '.join(ev['fail_reasons'])}")
    return valid[:3], rejected


def _enrich_candidates(
    cur,
    farm_id: str,
    wdate: dt.date,
    comp: str,
    criteria: dict[str, Any],
    default_beef_bull: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    cur.execute("""
        SELECT
            c.candidate_id::text AS id,
            c.visit_id::text AS visit_id,
            c.work_date,
            c.cow_number,
            c.group_num,
            c.lactation,
            COALESCE(c.insem_count, la.insem_count) AS insem_count,
            COALESCE(c.days_in_milk, la.days_in_milk) AS days_in_milk,
            COALESCE(NULLIF(c.gynec_status, ''), la.afi_gyn) AS gynec_status,
            NULLIF(hs.snap_days_pregnant, '')::int AS days_pregnant,
            c.source,
            c.heat_onset,
            c.insem_window,
            c.conception_chance,
            c.is_heifer,
            COALESCE(c.in_visit, FALSE) AS in_visit,
            COALESCE(c.deferred, FALSE) AS deferred,
            COALESCE(c.caught, FALSE) AS caught,
            c.caught_by,
            c.caught_at,
            c.status,
            c.insem_company,
            c.chosen_bull_id,
            c.chosen_bull_name,
            c.manual_bull_id,
            c.manual_bull_name,
            c.is_beef,
            c.submission_reason,
            c.not_insem_reason,
            c.recorded_by,
            c.recorded_at,
            c.notes,
            cl.claimed_by,
            cl.device_id AS claim_device_id,
            mr.sion_bulls,
            mr.fertility_bulls,
            mr.beef_recommended AS mating_beef_flag,
            mr.beef_reasons,
            mr.cow_pi,
            mr.cow_ecm_bv,
            a.animal_uuid::text AS animal_uuid,
            COALESCE(cms.marked_for_exit, FALSE) AS marked_for_exit,
            EXISTS (
                SELECT 1 FROM events_ledger ei
                WHERE ei.animal_uuid = a.animal_uuid
                  AND ei.event_category IN ('INSEM', 'INSEMINATION')
                  AND ei.event_date::date = %s
            ) AS already_insem_noa_today,
            la.days_after_insem AS days_from_insem,
            la.afi_gyn,
            le.last_diag
        FROM insem_candidates c
        LEFT JOIN cow_work_claims cl
          ON cl.farm_id = c.farm_id
         AND cl.app_key = 'insem'
         AND cl.work_date = c.work_date
         AND cl.cow_number = c.cow_number
         AND cl.expires_at > NOW()
        LEFT JOIN mating_recommendations mr
          ON mr.farm_id = c.farm_id
         AND mr.farm_tag = c.cow_number
        LEFT JOIN LATERAL (
            SELECT animal_uuid
            FROM animals
            WHERE farm_tag = c.cow_number
            ORDER BY updated_at DESC
            LIMIT 1
        ) a ON TRUE
        LEFT JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
        LEFT JOIN LATERAL (
            SELECT hs0.payload->>'days_pregnant' AS snap_days_pregnant
            FROM events_ledger hs0
            WHERE hs0.animal_uuid = a.animal_uuid
              AND hs0.event_category = 'HERD_SNAPSHOT'
            ORDER BY hs0.event_date DESC
            LIMIT 1
        ) hs ON TRUE
        LEFT JOIN LATERAL (
            SELECT m2.days_after_insem, m2.days_in_milk, m2.insem_count, m2.gynecological_status AS afi_gyn
            FROM afimilk_daily_metrics m2
            WHERE m2.farm_tag = c.cow_number
            ORDER BY m2.report_date DESC, m2.report_at DESC
            LIMIT 1
        ) la ON TRUE
        LEFT JOIN LATERAL (
            SELECT CONCAT_WS(' · ',
                NULLIF(COALESCE(e.payload->'fields'->>'אבחנה', e.payload->'fields'->>'תאור הארוע'), ''),
                TO_CHAR(e.event_date AT TIME ZONE 'Asia/Jerusalem', 'DD/MM')
            ) AS last_diag
            FROM events_ledger e
            WHERE e.animal_uuid = a.animal_uuid
              AND e.event_category IN ('DIAG_TREAT', 'VET_VISIT_DETAIL')
            ORDER BY e.event_date DESC
            LIMIT 1
        ) le ON TRUE
        WHERE c.farm_id = %s
          AND c.work_date = %s
          AND COALESCE(c.is_deleted, FALSE) = FALSE
        ORDER BY
            COALESCE(c.in_visit, FALSE) DESC,
            CASE c.status WHEN 'in_progress' THEN 0 WHEN 'pending' THEN 1 ELSE 2 END,
            CASE WHEN c.cow_number ~ '^[0-9]+$' THEN c.cow_number::bigint ELSE 999999 END,
            c.cow_number;
    """, (wdate, farm_id, wdate))
    rows = [dict(r) for r in cur.fetchall()]

    from backend.noa_outbox_api import ensure_outboxes_verified
    ensure_outboxes_verified(cur, farm_id)

    cur.execute("""
        SELECT ex.exec_id::text AS exec_id, ex.cow_number, ex.bull_id, ex.bull_name, ex.company,
               ex.is_beef, ex.is_sexed, ex.inseminator_name, ex.insem_code, ex.embryo_ecm_bv,
               ex.inbreeding_pct, ex.insem_time::text AS insem_time, ex.notes,
               o.outbox_id::text AS noa_outbox_id, o.status AS noa_status
        FROM insem_executions ex
        LEFT JOIN noa_insem_outbox o ON o.exec_id = ex.exec_id
        WHERE ex.farm_id = %s AND ex.work_date = %s
        ORDER BY ex.created_at ASC;
    """, (farm_id, wdate))
    execs_by_cow: dict[str, list[dict[str, Any]]] = {}
    for er in cur.fetchall():
        ed = dict(er)
        for k in ("embryo_ecm_bv", "inbreeding_pct"):
            if ed.get(k) is not None:
                ed[k] = float(ed[k])
        execs_by_cow.setdefault(er["cow_number"], []).append(ed)

    # Load active bulls for BOTH companies (+ in-stock beef bulls) so Home/Work pickers stay fast and light
    cur.execute("""
        SELECT * FROM bull_catalog
        WHERE farm_id=%s AND (is_active=TRUE OR ((is_beef=TRUE OR company='בשר') AND COALESCE(in_stock, FALSE)=TRUE AND bull_id <> '66667'))
        ORDER BY COALESCE(on_board, FALSE) DESC, COALESCE(in_stock, FALSE) DESC, pi_score DESC NULLS LAST, bull_name;
    """, (farm_id,))
    all_bulls = [dict(b) for b in cur.fetchall()]
    bulls_by_comp: dict[str, dict[str, dict[str, Any]]] = {"שיאון": {}, "פריון": {}}
    all_bulls_by_id: dict[str, dict[str, Any]] = {}
    company_bulls: list[dict[str, Any]] = []
    catalog_bulls: list[dict[str, Any]] = []
    for b in all_bulls:
        all_bulls_by_id[str(b["bull_id"])] = b
        c_name = b.get("company")
        if b.get("is_active") and c_name in bulls_by_comp and b.get("on_board") and b.get("in_stock"):
            bulls_by_comp[c_name][str(b["bull_id"])] = b
        if b.get("is_active") and c_name == comp and b.get("on_board") and b.get("in_stock"):
            company_bulls.append({
                "bull_id": b["bull_id"],
                "bull_name": b["bull_name"],
                "company": c_name,
                "pi_score": float(b["pi_score"]) if b.get("pi_score") is not None else None,
                "ecm_bv": float(b["ecm_bv"]) if b.get("ecm_bv") is not None else None,
                "is_sexed": bool(b.get("is_sexed")),
                "is_beef": bool(b.get("is_beef")),
            })
        if b.get("is_active") or b.get("is_beef") or c_name == "בשר":
            catalog_bulls.append({
                "bull_id": b["bull_id"],
                "bull_name": b["bull_name"],
                "company": c_name or "",
                "on_board": bool(b.get("on_board")),
                "in_stock": bool(b.get("in_stock")),
                "is_beef": bool(b.get("is_beef")) or c_name == "בשר",
                "is_sexed": bool(b.get("is_sexed")),
                "pi_score": float(b["pi_score"]) if b.get("pi_score") is not None else None,
                "ecm_bv": float(b["ecm_bv"]) if b.get("ecm_bv") is not None else None,
            })

    out = []
    for r in rows:
        cow_num = r["cow_number"]
        r["work_date"] = r["work_date"].isoformat()
        r["recorded_at"] = r["recorded_at"].isoformat() if r.get("recorded_at") else None
        r["caught_at"] = r["caught_at"].isoformat() if r.get("caught_at") else None
        r["cow_pi"] = float(r["cow_pi"]) if r.get("cow_pi") is not None else None
        r["cow_ecm_bv"] = float(r["cow_ecm_bv"]) if r.get("cow_ecm_bv") is not None else None

        insem_cnt = int(r.get("insem_count") or 0)
        sion_bulls, sion_rej = _evaluate_company_bulls(
            r.get("sion_bulls"), r["cow_pi"], r["cow_ecm_bv"], insem_cnt,
            "שיאון", bulls_by_comp["שיאון"], criteria,
        )
        prion_bulls, prion_rej = _evaluate_company_bulls(
            r.get("fertility_bulls"), r["cow_pi"], r["cow_ecm_bv"], insem_cnt,
            "פריון", bulls_by_comp["פריון"], criteria,
        )

        valid_bulls = sion_bulls if comp == "שיאון" else prion_bulls
        rejected_notes = sion_rej if comp == "שיאון" else prion_rej
        other_top = prion_bulls[0] if comp == "שיאון" and prion_bulls else (sion_bulls[0] if comp == "פריון" and sion_bulls else None)

        # If manual override was set for this visit, place it on top cleanly
        man_id = _clean(r.get("manual_bull_id"))
        man_name = _clean(r.get("manual_bull_name"))
        effective_primary = None
        if man_id or man_name:
            live_man = all_bulls_by_id.get(man_id) or next((b for b in valid_bulls if str(b.get("bull_id")) == man_id), None)
            effective_primary = {
                "bull_id": man_id,
                "bull_name": man_name,
                "manual": True,
                "is_beef": bool(live_man and live_man.get("is_beef")) or man_id == "66667",
                "is_sexed": False if (man_id == "66667" or (live_man and live_man.get("is_beef"))) else bool(live_man and live_man.get("is_sexed")),
            }
        elif valid_bulls:
            effective_primary = valid_bulls[0]
        elif default_beef_bull and default_beef_bull.get("bull_id") and str(default_beef_bull["bull_id"]) != "66667":
            effective_primary = {
                "bull_id": str(default_beef_bull["bull_id"]),
                "bull_name": str(default_beef_bull.get("bull_name") or default_beef_bull["bull_id"]),
                "breed": str(default_beef_bull.get("breed") or ""),
                "is_beef": True,
                "auto_beef_default": True,
                "needs_beef_choice": False,
                "is_sexed": False,
            }
        else:
            effective_primary = {"bull_id": "66667", "bull_name": "פר בשר", "is_beef": True, "needs_beef_choice": True, "is_sexed": False}

        execs = execs_by_cow.get(cow_num, [])
        offer_beef = len(valid_bulls) == 0 and not (man_id or man_name)
        r["company"] = comp
        r["recommended_bulls"] = valid_bulls
        r["sion_top"] = sion_bulls[0] if sion_bulls else None
        r["prion_top"] = prion_bulls[0] if prion_bulls else None
        r["other_company_top"] = other_top
        r["effective_primary"] = effective_primary
        r["offer_beef"] = offer_beef
        r["beef_notes"] = rejected_notes or (r.get("beef_reasons") if offer_beef else [])
        r["executions_today"] = execs
        r["insem_code"] = (execs[-1].get("insem_code") if execs else None) or "0"
        r["noa_status"] = execs[-1].get("noa_status") if execs else None
        dfi = r.get("days_from_insem")
        if dfi is not None and int(dfi) > 0 and insem_cnt > 0:
            r["last_insem_date"] = (wdate - dt.timedelta(days=int(dfi))).strftime("%d/%m/%y")
        else:
            r["last_insem_date"] = None
        gyn_txt = f"{r.get('gynec_status') or ''} {r.pop('afi_gyn', None) or ''}".strip()
        dp_val = int(r.get("days_pregnant") or 0)
        is_preg = (dp_val > 0) or (("הריון" in gyn_txt or "הרה" in gyn_txt) and "שלילי" not in gyn_txt)
        r["is_pregnant"] = bool(is_preg)
        if is_preg and r.get("source") != "manual" and r.get("status") != "completed":
            r["in_visit"] = False
        r.pop("sion_bulls", None)
        r.pop("fertility_bulls", None)
        out.append(r)

    return out, company_bulls, catalog_bulls


def _historical_insem_visits(cur, farm_id: str) -> list[dict[str, Any]]:
    now = time.monotonic()
    with _HIST_LOCK:
        hit = _HIST_CACHE.get(farm_id)
        if hit and (now - hit[0]) < 30.0:
            return hit[1]

    cur.execute("""
        SELECT e.event_date::date AS d, a.farm_tag, e.payload
        FROM events_ledger e
        JOIN animals a ON a.animal_uuid = e.animal_uuid
        WHERE e.event_category = 'INSEM'
          AND e.event_date >= NOW() - INTERVAL '120 days'
        ORDER BY e.event_date DESC, a.farm_tag;
    """)
    by_date: dict[str, dict[str, dict[str, Any]]] = {}
    for row in cur.fetchall():
        d_str = row["d"].isoformat()
        tag = _clean(row["farm_tag"])
        fields = (row.get("payload") or {}).get("fields") or {}
        bname = _clean(fields.get("שם פר"))
        insem_name = _clean(fields.get("שם מזריע"))
        rec = {
            "cow_number": tag,
            "bull_id": _clean(fields.get("מספר פר")),
            "bull_name": bname,
            "inseminator_name": insem_name,
            "desc": _clean(fields.get("תאור הארוע")),
        }
        day_cows = by_date.setdefault(d_str, {})
        prev = day_cows.get(tag)
        # Keep the richer row (with bull_name + inseminator_name) when deduplicating
        score_new = (2 if insem_name else 0) + (2 if bname else 0) + (1 if rec["bull_id"] else 0)
        score_old = ((2 if prev["inseminator_name"] else 0) + (2 if prev["bull_name"] else 0) + (1 if prev["bull_id"] else 0)) if prev else -1
        if score_new > score_old:
            day_cows[tag] = rec

    hist_list: list[dict[str, Any]] = []
    for d_str in sorted(by_date.keys(), reverse=True)[:25]:
        cows = list(by_date[d_str].values())
        names = [c["inseminator_name"] for c in cows if c["inseminator_name"]]
        main_ins = max(set(names), key=names.count) if names else ""
        comp = _infer_inseminator_company(main_ins) if main_ins else "שיאון"
        hist_list.append({
            "visit_date": d_str,
            "status": "completed",
            "company": comp,
            "inseminator_name": main_ins,
            "total_cows": len(cows),
            "done_cows": len(cows),
            "caught_cows": len(cows),
            "source": "events_ledger",
        })

    with _HIST_LOCK:
        _prune_cache(_HIST_CACHE, now, max_entries=8, ttl_sec=30.0)
        _HIST_CACHE[farm_id] = (now, hist_list)
    return hist_list


@router.get("/state-version")
def insem_state_version(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT version, updated_at FROM app_state_versions WHERE farm_id=%s AND app_key='insem';", (farm_id,))
            r = cur.fetchone()
            return {
                "farm_id": farm_id,
                "version": int(r["version"]) if r else 1,
                "updated_at": r["updated_at"].isoformat() if r and r.get("updated_at") else None,
            }
    finally:
        conn.close()


@router.get("/context")
def insem_context(farm_id: str, request: Request):
    """Return inseminators, NOA codes, beef bulls, work dates, catch & submission reasons."""
    sess = require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        locked_company = None
        if sess.get("code_id"):
            core_conn = None
            try:
                core_conn = get_core_conn()
                with core_conn.cursor() as ccur:
                    ccur.execute("SELECT metadata FROM access_codes WHERE code_id=%s::uuid;", (sess["code_id"],))
                    acr = ccur.fetchone()
                    if acr and isinstance(acr.get("metadata"), dict):
                        locked_company = _normalize_company(acr["metadata"].get("company"))
            except Exception:
                locked_company = None
            finally:
                if core_conn is not None:
                    try:
                        core_conn.close()
                    except Exception:
                        pass

        with _INSEM_CACHE_LOCK:
            hit = _INSEM_CACHE.get((farm_id, "ctx"))
            if hit and (time.monotonic() - hit[0]) < 60.0:
                base_ctx = dict(hit[1])
                base_ctx["locked_company"] = locked_company
                return base_ctx

        cur.execute("""
            SELECT DISTINCT payload->'fields'->>'שם מזריע' AS nm
            FROM events_ledger
            WHERE event_category='INSEM'
              AND payload->'fields'->>'שם מזריע' IS NOT NULL
              AND event_date >= NOW() - INTERVAL '180 days'
            ORDER BY nm;
        """)
        recent_names = [_clean(r["nm"]) for r in cur.fetchall() if _clean(r.get("nm"))]

        cur.execute("""
            SELECT item_code, item_name
            FROM farm_reference_rows
            WHERE table_key = 'inseminators' AND is_active = TRUE
            ORDER BY item_name
            LIMIT 120;
        """)
        ref_insem = [{"code": r["item_code"], "name": r["item_name"], "company": _infer_inseminator_company(r["item_name"])} for r in cur.fetchall() if r.get("item_name")]
        known_names = {x["name"] for x in ref_insem}
        for nm in recent_names:
            if nm not in known_names:
                ref_insem.insert(0, {"code": "", "name": nm, "company": _infer_inseminator_company(nm)})

        cur.execute("""
            SELECT item_code, item_name
            FROM farm_reference_rows
            WHERE table_key = 'insem_codes' AND COALESCE(is_active, TRUE) = TRUE
            ORDER BY CASE WHEN item_code ~ '^[0-9]+$' THEN item_code::int ELSE 9999 END, item_code;
        """)
        insem_codes = [{"code": r["item_code"], "name": r["item_name"]} for r in cur.fetchall() if r.get("item_name")]

        cur.execute("""
            SELECT bull_id, bull_name,
                   COALESCE(NULLIF(raw_payload->>'breed', ''), 'בשר') AS breed
            FROM bull_catalog
            WHERE farm_id = %s AND (is_beef = TRUE OR company = 'בשר') AND bull_id <> '66667'
            ORDER BY COALESCE(in_stock, FALSE) DESC, COALESCE(is_active, FALSE) DESC, bull_name
            LIMIT 60;
        """, (farm_id,))
        beef_bulls = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            SELECT DISTINCT work_date
            FROM insem_candidates
            WHERE farm_id=%s AND COALESCE(is_deleted, FALSE)=FALSE
            ORDER BY work_date DESC
            LIMIT 14;
        """, (farm_id,))
        dates = [r["work_date"].isoformat() for r in cur.fetchall()]
        today_str = _today_il().isoformat()
        if today_str not in dates:
            dates.insert(0, today_str)

        last_comp = _get_last_company(cur, farm_id)
        base_ctx = {
            "farm_id": farm_id,
            "companies": list(COMPANIES),
            "last_company": last_comp,
            "locked_company": None,
            "share_mode": sess.get("role") == "insem_share",
            "share_visit_date": sess.get("share_visit_date"),
            "inseminators": ref_insem,
            "insem_codes": insem_codes,
            "beef_bulls": beef_bulls,
            "dates": dates,
            "today": today_str,
            "catch_reasons": CATCH_REASONS,
            "submission_reasons": SUBMISSION_REASONS,
            "not_insem_reasons": NOT_INSEM_REASONS,
        }
        with _INSEM_CACHE_LOCK:
            now_s = time.monotonic()
            _prune_cache(_INSEM_CACHE, now_s, max_entries=24, ttl_sec=60.0)
            _INSEM_CACHE[(farm_id, "ctx")] = (now_s, base_ctx)
        res = dict(base_ctx)
        res["locked_company"] = locked_company
        res["share_mode"] = sess.get("role") == "insem_share"
        res["share_visit_date"] = sess.get("share_visit_date")
        return res
    finally:
        conn.close()


@router.get("/overview")
def insem_overview(
    farm_id: str,
    request: Request,
    work_date: str | None = None,
    company: str = "",
    fresh: bool = False,
):
    """Unified Home + Active Visit overview payload."""
    sess = require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    is_share = sess.get("role") == "insem_share"
    wdate = _parse_date(sess.get("share_visit_date") if is_share else work_date)
    req_comp = _normalize_company(company)
    ov_key = f"{'share' if is_share else 'ov'}:{wdate.isoformat()}:{req_comp or 'auto'}"
    if not fresh:
        with _INSEM_CACHE_LOCK:
            hit = _INSEM_CACHE.get((farm_id, ov_key))
            if hit and (time.monotonic() - hit[0]) < 15.0:
                return hit[1]

    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        last_comp = _get_last_company(cur, farm_id)

        cur.execute("""
            SELECT v.visit_id::text AS visit_id, v.visit_date, v.company, v.inseminator_name,
                   v.status, v.message_text, v.message_sent_at,
                   COUNT(c.candidate_id) FILTER (WHERE COALESCE(c.is_deleted, FALSE)=FALSE AND COALESCE(c.in_visit, FALSE)=TRUE) AS total_cows,
                   COUNT(c.candidate_id) FILTER (WHERE COALESCE(c.is_deleted, FALSE)=FALSE AND COALESCE(c.in_visit, FALSE)=TRUE AND c.status='completed') AS done_cows,
                   COUNT(c.candidate_id) FILTER (WHERE COALESCE(c.is_deleted, FALSE)=FALSE AND COALESCE(c.in_visit, FALSE)=TRUE AND COALESCE(c.caught, FALSE)=TRUE) AS caught_cows
            FROM insem_visits v
            LEFT JOIN insem_candidates c
              ON c.farm_id = v.farm_id AND c.work_date = v.visit_date
            WHERE v.farm_id = %s
            GROUP BY v.visit_id
            ORDER BY CASE WHEN v.status='active' THEN 0 ELSE 1 END, v.visit_date DESC
            LIMIT 25;
        """, (farm_id,))
        app_visits = []
        app_dates = set()
        for r in cur.fetchall():
            d = dict(r)
            d_str = d["visit_date"].isoformat()
            app_dates.add(d_str)
            d["visit_date"] = d_str
            d["message_sent_at"] = d["message_sent_at"].isoformat() if d.get("message_sent_at") else None
            d["source"] = "app_visit"
            app_visits.append(d)

        active_visit = next((v for v in app_visits if v["visit_date"] == wdate.isoformat()), None)
        if not active_visit:
            active_visit = next((v for v in app_visits if v["status"] == "active"), None)
        comp = req_comp or (active_visit.get("company") if active_visit else None) or last_comp or "שיאון"

        if not is_share:
            sync_key = (farm_id, wdate.isoformat())
            if fresh or (time.monotonic() - _SYNC_TS.get(sync_key, 0.0)) > 45.0:
                synced = sync_ready_insem_to_candidates(
                    cur, farm_id, wdate, include_live_feed=(wdate == _today_il())
                )
                _SYNC_TS[sync_key] = time.monotonic()
                if synced > 0:
                    conn.commit()
            if active_visit and active_visit.get("status") == "active" and active_visit.get("visit_date") == wdate.isoformat():
                # Auto-enter newly-arrived non-deferred ready cows (not already inseminated today in NOA)
                cur.execute("""
                    UPDATE insem_candidates ic
                    SET in_visit = TRUE, visit_id = %s::uuid, updated_at = NOW()
                    WHERE ic.farm_id = %s
                      AND ic.work_date = %s
                      AND ic.status = 'pending'
                      AND COALESCE(ic.is_deleted, FALSE) = FALSE
                      AND COALESCE(ic.in_visit, FALSE) = FALSE
                      AND COALESCE(ic.deferred, FALSE) = FALSE
                      AND NOT (
                          COALESCE(ic.gynec_status, '') ~ '(הריון|הרה)'
                          AND COALESCE(ic.gynec_status, '') !~ 'שלילי'
                      )
                      AND NOT EXISTS (
                          SELECT 1
                          FROM animals a
                          JOIN events_ledger hs ON hs.animal_uuid = a.animal_uuid
                          WHERE a.farm_tag = ic.cow_number
                            AND hs.event_category = 'HERD_SNAPSHOT'
                            AND COALESCE(NULLIF(hs.payload->>'days_pregnant', ''), '0')::int > 0
                            AND hs.event_date >= NOW() - INTERVAL '14 days'
                      )
                      AND NOT EXISTS (
                          SELECT 1
                          FROM animals a
                          JOIN events_ledger ei ON ei.animal_uuid = a.animal_uuid
                          WHERE a.farm_tag = ic.cow_number
                            AND ei.event_category IN ('INSEM', 'INSEMINATION')
                            AND ei.event_date::date = %s
                      );
                """, (active_visit["visit_id"], farm_id, wdate, wdate))
                if cur.rowcount > 0:
                    conn.commit()

        criteria, _, _ = load_farm_criteria(cur, farm_id)
        beef_defaults_by_company = {
            c_key: _company_beef_bull_stats(cur, farm_id, c_key, before_date=wdate)
            for c_key in COMPANIES
        }
        beef_defaults = beef_defaults_by_company.get(comp) or beef_defaults_by_company.get("שיאון")
        candidates, company_bulls, catalog_bulls = _enrich_candidates(
            cur,
            farm_id,
            wdate,
            comp,
            criteria,
            default_beef_bull=(beef_defaults or {}).get("default_bull"),
        )
        if is_share:
            candidates = [c for c in candidates if c.get("in_visit")]

        if active_visit and not is_share:
            surl, sexp = _build_share_url(request, farm_id, active_visit["visit_date"], comp)
            active_visit = dict(active_visit)
            active_visit["share_url"] = surl
            active_visit["share_expires_at"] = dt.datetime.fromtimestamp(sexp, IL_TZ).isoformat()
            # Keep cow counts aligned cleanly with live candidate table
            av_cows = [c for c in candidates if c.get("in_visit") and c.get("work_date") == active_visit["visit_date"]]
            if active_visit["visit_date"] == wdate.isoformat():
                active_visit["total_cows"] = len(av_cows)
                active_visit["done_cows"] = sum(1 for c in av_cows if c.get("status") == "completed")
                active_visit["caught_cows"] = sum(1 for c in av_cows if c.get("caught"))

        if is_share:
            visits = [active_visit] if active_visit else []
        else:
            hist_visits = [hv for hv in _historical_insem_visits(cur, farm_id) if hv["visit_date"] not in app_dates]
            visits = app_visits + hist_visits

        cur.execute("""
            SELECT extra_id::text AS extra_id, work_date, cow_number, reason_short, reason_full,
                   reason_code, worker_name, created_at
            FROM insem_catch_extras
            WHERE farm_id=%s AND work_date=%s
            ORDER BY created_at ASC;
        """, (farm_id, wdate))
        catch_extras = [
            {
                **dict(x),
                "work_date": x["work_date"].isoformat(),
                "created_at": x["created_at"].isoformat() if x.get("created_at") else None,
            }
            for x in cur.fetchall()
        ]

        res_obj = {
            "farm_id": farm_id,
            "work_date": wdate.isoformat(),
            "company": comp,
            "last_company": last_comp,
            "share_mode": is_share,
            "share_expires_at": dt.datetime.fromtimestamp(int(sess["share_exp"]), IL_TZ).isoformat() if is_share and sess.get("share_exp") else None,
            "active_visit": active_visit,
            "visits": visits,
            "candidates": candidates,
            "company_bulls": company_bulls,
            "catalog_bulls": catalog_bulls,
            "catch_extras": catch_extras,
            "beef_defaults": beef_defaults,
            "beef_defaults_by_company": beef_defaults_by_company,
        }
        with _INSEM_CACHE_LOCK:
            now_s = time.monotonic()
            _prune_cache(_INSEM_CACHE, now_s, max_entries=24, ttl_sec=60.0)
            _INSEM_CACHE[(farm_id, ov_key)] = (now_s, res_obj)
        return res_obj
    finally:
        conn.close()


@router.get("/candidates")
def list_insem_candidates(
    farm_id: str,
    request: Request,
    work_date: str | None = None,
    company: str = "שיאון",
    fresh: bool = False,
):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    comp = _normalize_company(company) or "שיאון"
    wdate = _parse_date(work_date)
    ov_key = f"ov:{wdate.isoformat()}:{comp}"
    if not fresh:
        with _INSEM_CACHE_LOCK:
            hit = _INSEM_CACHE.get((farm_id, ov_key))
            if hit and (time.monotonic() - hit[0]) < 15.0:
                return hit[1]

    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        sync_key = (farm_id, wdate.isoformat())
        if fresh or (time.monotonic() - _SYNC_TS.get(sync_key, 0.0)) > 45.0:
            synced = sync_ready_insem_to_candidates(
                cur, farm_id, wdate, include_live_feed=(wdate == _today_il())
            )
            _SYNC_TS[sync_key] = time.monotonic()
            if synced > 0:
                conn.commit()
        criteria, _, _ = load_farm_criteria(cur, farm_id)
        out, company_bulls, catalog_bulls = _enrich_candidates(cur, farm_id, wdate, comp, criteria)
        return {
            "farm_id": farm_id,
            "work_date": wdate.isoformat(),
            "company": comp,
            "candidates": out,
            "company_bulls": company_bulls,
            "catalog_bulls": catalog_bulls,
        }
    finally:
        conn.close()


class VisitCreateBody(BaseModel):
    visit_date: str | None = None
    company: str | None = None
    inseminator_name: str | None = None
    include_pending_candidates: bool = True


@router.post("/visits")
def create_or_activate_visit(farm_id: str, body: VisitCreateBody, request: Request):
    sess = require_farm_access(request, farm_id, allow_worker=True)
    vdate = _parse_date(body.visit_date)
    actor = sess.get("label") or "רפתן"
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        comp = _normalize_company(body.company) or _get_last_company(cur, farm_id) or "שיאון"
        cur.execute("""
            INSERT INTO insem_visits (farm_id, visit_date, company, inseminator_name, status, created_by)
            VALUES (%s, %s, %s, NULLIF(%s,''), 'active', %s)
            ON CONFLICT (farm_id, visit_date) DO UPDATE SET
                company = EXCLUDED.company,
                inseminator_name = COALESCE(NULLIF(EXCLUDED.inseminator_name,''), insem_visits.inseminator_name),
                status = 'active',
                updated_at = NOW()
            RETURNING visit_id::text AS visit_id, visit_date, company, inseminator_name, status,
                      message_text, message_sent_at;
        """, (farm_id, vdate, comp, _clean(body.inseminator_name), actor))
        v = dict(cur.fetchone())
        v["visit_date"] = v["visit_date"].isoformat()
        v["message_sent_at"] = v["message_sent_at"].isoformat() if v.get("message_sent_at") else None
        if body.include_pending_candidates:
            cur.execute("""
                UPDATE insem_candidates ic
                SET in_visit = TRUE, visit_id = %s::uuid, updated_at = NOW()
                WHERE ic.farm_id=%s AND ic.work_date=%s
                  AND COALESCE(ic.is_deleted, FALSE)=FALSE
                  AND COALESCE(ic.deferred, FALSE)=FALSE
                  AND ic.status='pending'
                  AND NOT (
                      COALESCE(ic.gynec_status, '') ~ '(הריון|הרה)'
                      AND COALESCE(ic.gynec_status, '') !~ 'שלילי'
                  )
                  AND NOT EXISTS (
                      SELECT 1
                      FROM animals a
                      JOIN events_ledger hs ON hs.animal_uuid = a.animal_uuid
                      WHERE a.farm_tag = ic.cow_number
                        AND hs.event_category = 'HERD_SNAPSHOT'
                        AND COALESCE(NULLIF(hs.payload->>'days_pregnant', ''), '0')::int > 0
                        AND hs.event_date >= NOW() - INTERVAL '14 days'
                  )
                  AND NOT EXISTS (
                      SELECT 1
                      FROM animals a
                      JOIN events_ledger ei ON ei.animal_uuid = a.animal_uuid
                      WHERE a.farm_tag = ic.cow_number
                        AND ei.event_category IN ('INSEM', 'INSEMINATION')
                        AND ei.event_date::date = %s
                  );
            """, (v["visit_id"], farm_id, vdate, vdate))
        ver = _bump(cur, farm_id)
        conn.commit()
        surl, sexp = _build_share_url(request, farm_id, v["visit_date"], comp)
        v["share_url"] = surl
        v["share_expires_at"] = dt.datetime.fromtimestamp(sexp, IL_TZ).isoformat()
        return {"visit": v, "version": ver}
    finally:
        conn.close()


class VisitCompleteBody(BaseModel):
    status: str = "completed"


@router.post("/visits/{visit_date}/status")
def set_visit_status(farm_id: str, visit_date: str, body: VisitCompleteBody, request: Request):
    require_farm_access(request, farm_id, allow_worker=True)
    vdate = _parse_date(visit_date)
    st = "active" if body.status == "active" else "completed"
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        cur.execute("""
            UPDATE insem_visits SET status=%s, updated_at=NOW()
            WHERE farm_id=%s AND visit_date=%s
            RETURNING visit_id::text AS visit_id, status;
        """, (st, farm_id, vdate))
        r = cur.fetchone()
        ver = _bump(cur, farm_id)
        conn.commit()
        return {"ok": bool(r), "status": st, "version": ver}
    finally:
        conn.close()


class VisitMessageBody(BaseModel):
    message_text: str
    mark_sent: bool = False
    company: str | None = None


@router.post("/visits/{visit_date}/message")
def save_visit_message(farm_id: str, visit_date: str, body: VisitMessageBody, request: Request):
    sess = require_farm_access(request, farm_id, allow_worker=True)
    vdate = _parse_date(visit_date)
    comp = _normalize_company(body.company) or "שיאון"
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        _ensure_visit_row(cur, farm_id, vdate, comp, sess.get("label") or "רפתן")
        if body.mark_sent:
            cur.execute("""
                UPDATE insem_visits
                SET message_text=%s, message_sent_at=NOW(), updated_at=NOW()
                WHERE farm_id=%s AND visit_date=%s
                RETURNING message_sent_at;
            """, (body.message_text, farm_id, vdate))
        else:
            cur.execute("""
                UPDATE insem_visits
                SET message_text=%s, updated_at=NOW()
                WHERE farm_id=%s AND visit_date=%s
                RETURNING message_sent_at;
            """, (body.message_text, farm_id, vdate))
        sr = cur.fetchone()
        ver = _bump(cur, farm_id)
        conn.commit()
        return {
            "ok": True,
            "message_sent_at": sr["message_sent_at"].isoformat() if sr and sr.get("message_sent_at") else None,
            "version": ver,
        }
    finally:
        conn.close()


@router.post("/visits/{visit_date}/share-link")
def generate_visit_share_link(farm_id: str, visit_date: str, request: Request, company: str = ""):
    """Generate a 6-hour external inseminator link restricted solely to this farm & visit."""
    require_farm_access(request, farm_id, allow_worker=True)
    vdate = _parse_date(visit_date)
    comp = _normalize_company(company)
    if not comp:
        conn = resolve_farm_db_conn(farm_id)
        try:
            _ensure_insem_schema(conn)
            cur = conn.cursor()
            cur.execute("SELECT company FROM insem_visits WHERE farm_id=%s AND visit_date=%s;", (farm_id, vdate))
            vr = cur.fetchone()
            comp = (vr and _normalize_company(vr.get("company"))) or _get_last_company(cur, farm_id) or "שיאון"
        finally:
            conn.close()
    surl, sexp = _build_share_url(request, farm_id, vdate.isoformat(), comp)
    return {
        "ok": True,
        "visit_date": vdate.isoformat(),
        "company": comp,
        "share_url": surl,
        "expires_at": dt.datetime.fromtimestamp(sexp, IL_TZ).isoformat(),
        "ttl_hours": 6,
    }


@router.get("/visits/{visit_date}/details")
def get_visit_details(farm_id: str, visit_date: str, request: Request):
    """Fetch execution rows + visit header & NOA outbox state for any past or active visit date."""
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    vdate = _parse_date(visit_date)
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        cur.execute("""
            SELECT visit_id::text AS visit_id, visit_date, company, inseminator_name, status,
                   message_text, message_sent_at
            FROM insem_visits
            WHERE farm_id=%s AND visit_date=%s;
        """, (farm_id, vdate))
        vr = cur.fetchone()
        visit_meta = None
        if vr:
            visit_meta = dict(vr)
            visit_meta["visit_date"] = visit_meta["visit_date"].isoformat()
            visit_meta["message_sent_at"] = visit_meta["message_sent_at"].isoformat() if visit_meta.get("message_sent_at") else None

        from backend.noa_outbox_api import ensure_outboxes_verified
        ensure_outboxes_verified(cur, farm_id)

        cur.execute("""
            SELECT ex.exec_id::text AS exec_id, ex.cow_number, ex.bull_id, ex.bull_name,
                   ex.noa_bull_id, ex.noa_bull_name, ex.company,
                   ex.is_beef, ex.is_sexed, ex.inseminator_name, ex.insem_code,
                   ex.insem_time::text AS insem_time, ex.embryo_ecm_bv, ex.inbreeding_pct,
                   o.outbox_id::text AS noa_outbox_id, o.status AS noa_status
            FROM insem_executions ex
            LEFT JOIN noa_insem_outbox o ON o.exec_id = ex.exec_id
            WHERE ex.farm_id=%s AND ex.work_date=%s
            ORDER BY CASE WHEN ex.cow_number ~ '^[0-9]+$' THEN ex.cow_number::bigint ELSE 999999 END, ex.cow_number;
        """, (farm_id, vdate))
        app_rows = []
        seen_cows = set()
        for r in cur.fetchall():
            d = dict(r)
            for k in ("embryo_ecm_bv", "inbreeding_pct"):
                if d.get(k) is not None:
                    d[k] = float(d[k])
            app_rows.append(d)
            seen_cows.add(d["cow_number"])

        noa_valid_ids = _noa_bull_id_set(
            cur,
            [str(r.get("bull_id") or "") for r in app_rows] + [str(r.get("noa_bull_id") or "") for r in app_rows],
        )
        for r in app_rows:
            bid_trim = _clean(r.get("bull_id")).lstrip("0") or _clean(r.get("bull_id"))
            in_noa = bool(bid_trim and bid_trim in noa_valid_ids)
            r["bull_in_noa"] = in_noa
            r["needs_noa_bull_map"] = (
                (not in_noa)
                and (not _clean(r.get("noa_bull_id")))
                and (r.get("noa_status") not in ("verified", "skipped"))
            )

        cur.execute("""
            SELECT a.farm_tag AS cow_number, e.payload
            FROM events_ledger e
            JOIN animals a ON a.animal_uuid = e.animal_uuid
            WHERE e.event_category = 'INSEM'
              AND e.event_date::date = %s
            ORDER BY CASE WHEN a.farm_tag ~ '^[0-9]+$' THEN a.farm_tag::bigint ELSE 999999 END, a.farm_tag;
        """, (vdate,))
        led_map: dict[str, dict[str, Any]] = {}
        for r in cur.fetchall():
            tag = _clean(r["cow_number"])
            if tag in seen_cows:
                continue
            f = (r.get("payload") or {}).get("fields") or {}
            bname = _clean(f.get("שם פר"))
            bid = _clean(f.get("מספר פר"))
            ins = _clean(f.get("שם מזריע"))
            score_new = (2 if ins else 0) + (2 if bname else 0) + (1 if bid else 0)
            prev = led_map.get(tag)
            if not prev or score_new > prev["_score"]:
                led_map[tag] = {
                    "_score": score_new,
                    "cow_number": tag,
                    "bull_id": bid,
                    "bull_name": bname or _clean(f.get("תאור הארוע")),
                    "company": _clean(f.get("חברה")) or (_infer_inseminator_company(ins) if ins else ""),
                    "inseminator_name": ins,
                    "insem_num": _clean(f.get("מס הזר")),
                    "group_num": _clean(f.get("שם קבוצה")),
                    "reason": _clean(f.get("סיבת הגשה")),
                    "inbreeding_pct": _clean(f.get("קרבה בשארות %")),
                    "is_sexed": f.get("זרמה ממוינת") == "כן",
                    "noa_status": "verified",
                }
        for v in led_map.values():
            v.pop("_score", None)
            v["bull_in_noa"] = True
            v["needs_noa_bull_map"] = False
            app_rows.append(v)

        return {"farm_id": farm_id, "visit_date": vdate.isoformat(), "visit": visit_meta, "rows": app_rows}
    finally:
        conn.close()


class AddCandidateBody(BaseModel):
    work_date: str | None = None
    cow_number: str
    notes: str | None = None
    in_visit: bool = False
    company: str | None = None
    submission_reason: str | None = None


def add_insem_candidate_core(
    farm_id: str,
    cow_number: str,
    work_date: str | None = None,
    company: str | None = None,
    in_visit: bool = True,
    submission_reason: str | None = None,
    notes: str | None = None,
    actor_label: str = "רפתן",
) -> dict[str, Any]:
    wdate = _parse_date(work_date)
    cow = _clean(cow_number)
    if not cow:
        raise ValueError("נא להזין מספר פרה")
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        comp = _normalize_company(company) or _get_last_company(cur, farm_id) or "שיאון"
        visit_id = None
        if in_visit:
            v = _ensure_visit_row(cur, farm_id, wdate, comp, actor_label or "רפתן")
            visit_id = v["visit_id"]

        cur.execute("""
            SELECT m.group_no, m.lactation, m.insem_count, m.days_in_milk, m.gynecological_status
            FROM afimilk_daily_metrics m
            WHERE m.farm_tag = %s
            ORDER BY m.report_date DESC, m.report_at DESC
            LIMIT 1;
        """, (cow,))
        m = cur.fetchone() or {}
        if not m:
            cur.execute("SELECT current_group FROM animals WHERE farm_tag=%s ORDER BY updated_at DESC LIMIT 1;", (cow,))
            ar = cur.fetchone()
            if ar:
                m = {"group_no": ar["current_group"]}
        grp = m.get("group_no") or ""
        is_h = (m.get("lactation") == 0) or ("עגל" in str(grp))
        cur.execute("""
            INSERT INTO insem_candidates (
                farm_id, visit_id, work_date, cow_number, group_num, lactation, insem_count,
                days_in_milk, gynec_status, source, is_heifer, in_visit, submission_reason, status, notes
            ) VALUES (%s, %s::uuid, %s, %s, NULLIF(%s,''), %s, %s, %s, %s, 'manual', %s, %s, NULLIF(%s,''), 'pending', NULLIF(%s,''))
            ON CONFLICT (farm_id, work_date, cow_number) DO UPDATE SET
                is_deleted = FALSE,
                in_visit = CASE WHEN EXCLUDED.in_visit THEN TRUE ELSE insem_candidates.in_visit END,
                visit_id = COALESCE(EXCLUDED.visit_id, insem_candidates.visit_id),
                submission_reason = COALESCE(EXCLUDED.submission_reason, insem_candidates.submission_reason),
                notes = COALESCE(EXCLUDED.notes, insem_candidates.notes),
                updated_at = NOW()
            RETURNING candidate_id::text AS id;
        """, (
            farm_id, visit_id, wdate, cow, grp, m.get("lactation"), m.get("insem_count"),
            m.get("days_in_milk"), m.get("gynecological_status"), is_h, bool(in_visit),
            _clean(submission_reason), _clean(notes),
        ))
        cid = cur.fetchone()["id"]
        ver = _bump(cur, farm_id)
        conn.commit()
        return {"ok": True, "id": cid, "cow_number": cow, "work_date": wdate.isoformat(), "company": comp, "in_visit": bool(in_visit), "version": ver}
    finally:
        conn.close()


def remove_insem_cow_core(
    farm_id: str,
    cow_number: str,
    work_date: str | None = None,
    delete_candidate: bool = False,
) -> dict[str, Any]:
    wdate = _parse_date(work_date)
    cow = _clean(cow_number)
    if not cow:
        raise ValueError("נא להזין מספר פרה")
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        if delete_candidate:
            cur.execute("""
                UPDATE insem_candidates
                SET is_deleted = TRUE, in_visit = FALSE, updated_at = NOW()
                WHERE farm_id=%s AND work_date=%s AND cow_number=%s
                RETURNING candidate_id::text AS id;
            """, (farm_id, wdate, cow))
        else:
            cur.execute("""
                UPDATE insem_candidates
                SET in_visit = FALSE, deferred = TRUE, updated_at = NOW()
                WHERE farm_id=%s AND work_date=%s AND cow_number=%s AND COALESCE(is_deleted, FALSE)=FALSE
                RETURNING candidate_id::text AS id;
            """, (farm_id, wdate, cow))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": f"פרה {cow} לא נמצאה בתאריך {wdate.isoformat()}"}
        ver = _bump(cur, farm_id)
        conn.commit()
        return {"ok": True, "cow_number": cow, "work_date": wdate.isoformat(), "deleted": bool(delete_candidate), "in_visit": False, "version": ver}
    finally:
        conn.close()


def override_insem_bull_core(
    farm_id: str,
    cow_number: str,
    bull_id: str,
    bull_name: str = "",
    work_date: str | None = None,
    confirm_high_inbreeding: bool = False,
) -> dict[str, Any]:
    wdate = _parse_date(work_date)
    cow = _clean(cow_number)
    bid = _clean(bull_id)
    if not cow or not bid:
        raise ValueError("חובה לציין מספר פרה ומספר/קוד פר")
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        bull, ref_name = _lookup_any_bull(cur, farm_id, bid)
        resolved_bid = str(bull["bull_id"]) if bull else bid
        resolved_name = (bull.get("bull_name") if bull else None) or ref_name or _clean(bull_name) or resolved_bid

        criteria, _, _ = load_farm_criteria(cur, farm_id)
        max_inb = float(criteria.get("max_inbreeding_pct") or 6.25)
        inb_pct = None
        eval_res: dict[str, Any] | None = None
        if bull and not bull.get("is_beef") and resolved_bid != "66667":
            ped = _get_pedigree_engine(cur, farm_id)
            inb_pct = ped.pair_pct(cow, resolved_bid, resolved_name)
            cur.execute("SELECT pi_score, ecm_bv FROM cow_pedigree_merits WHERE farm_id=%s AND farm_tag=%s LIMIT 1;", (farm_id, cow))
            cow_row = cur.fetchone() or {}
            eval_res = evaluate_pairing(
                {"pi_score": cow_row.get("pi_score"), "ecm_bv": cow_row.get("ecm_bv")},
                bull,
                criteria,
                float(inb_pct or 0.0),
            )
            if inb_pct is not None and float(inb_pct) > max_inb and not confirm_high_inbreeding:
                return {
                    "ok": False,
                    "blocked_by_inbreeding": True,
                    "cow_number": cow,
                    "bull_id": resolved_bid,
                    "bull_name": resolved_name,
                    "inbreeding_pct": round(float(inb_pct), 2),
                    "max_inbreeding_pct": max_inb,
                    "fail_reasons": eval_res.get("fail_reasons") if eval_res else [],
                    "message": f"אזהרת שארות: הזיווג בין פרה #{cow} לפר {resolved_name} ({resolved_bid}) צפוי להניב {float(inb_pct):.2f}% שארות (מעל סף העדר {max_inb:.2f}%). נדרש אישור מפורש מהמשתמש לפני החלפה.",
                }

        cur.execute("""
            UPDATE insem_candidates
            SET manual_bull_id = %s,
                manual_bull_name = %s,
                updated_at = NOW()
            WHERE farm_id=%s AND work_date=%s AND cow_number=%s AND COALESCE(is_deleted, FALSE)=FALSE
            RETURNING candidate_id::text AS id;
        """, (resolved_bid, resolved_name, farm_id, wdate, cow))
        if not cur.fetchone():
            return {"ok": False, "error": f"פרה {cow} אינה ברשימת ההזרעה לתאריך {wdate.isoformat()} — הוסף אותה קודם."}
        ver = _bump(cur, farm_id)
        conn.commit()
        return {
            "ok": True,
            "cow_number": cow,
            "work_date": wdate.isoformat(),
            "bull_id": resolved_bid,
            "bull_name": resolved_name,
            "inbreeding_pct": round(float(inb_pct), 2) if inb_pct is not None else None,
            "warnings": (eval_res.get("fail_reasons") if (eval_res and not eval_res.get("passed")) else []),
            "version": ver,
        }
    finally:
        conn.close()


@router.post("/candidates")
def add_insem_candidate(farm_id: str, body: AddCandidateBody, request: Request):
    sess = require_farm_access(request, farm_id, allow_worker=True)
    try:
        return add_insem_candidate_core(
            farm_id=farm_id,
            cow_number=body.cow_number,
            work_date=body.work_date,
            company=body.company,
            in_visit=body.in_visit,
            submission_reason=body.submission_reason,
            notes=body.notes,
            actor_label=str(sess.get("label") or "רפתן"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class EnterVisitBody(BaseModel):
    work_date: str | None = None
    in_visit: bool = True
    deferred: bool | None = None
    company: str = "שיאון"


@router.post("/candidates/{cow_number}/visit-membership")
def set_candidate_visit_membership(farm_id: str, cow_number: str, body: EnterVisitBody, request: Request):
    sess = require_farm_access(request, farm_id, allow_worker=True)
    wdate = _parse_date(body.work_date)
    cow = _clean(cow_number)
    comp = _normalize_company(body.company) or "שיאון"
    is_deferred = (not bool(body.in_visit)) if body.deferred is None else bool(body.deferred)
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        visit_id = None
        if body.in_visit:
            v = _ensure_visit_row(cur, farm_id, wdate, comp, sess.get("label") or "רפתן")
            visit_id = v["visit_id"]
        cur.execute("""
            UPDATE insem_candidates
            SET in_visit = %s,
                deferred = %s,
                visit_id = COALESCE(%s::uuid, visit_id),
                updated_at = NOW()
            WHERE farm_id=%s AND work_date=%s AND cow_number=%s
            RETURNING candidate_id::text AS id, in_visit, deferred;
        """, (bool(body.in_visit), is_deferred, visit_id, farm_id, wdate, cow))
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"פרה {cow} לא נמצאה ברשימת התאריך")
        ver = _bump(cur, farm_id)
        conn.commit()
        return {
            "ok": True,
            "cow_number": cow,
            "in_visit": bool(row["in_visit"]),
            "deferred": bool(row["deferred"]),
            "visit_id": visit_id,
            "version": ver,
        }
    finally:
        conn.close()


@router.delete("/candidates/{cow_number}")
def delete_insem_candidate(farm_id: str, cow_number: str, request: Request, work_date: str | None = None):
    require_farm_access(request, farm_id, allow_worker=True)
    wdate = _parse_date(work_date)
    cow = _clean(cow_number)
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        cur.execute("""
            UPDATE insem_candidates
            SET is_deleted = TRUE, in_visit = FALSE, updated_at = NOW()
            WHERE farm_id=%s AND work_date=%s AND cow_number=%s;
        """, (farm_id, wdate, cow))
        ver = _bump(cur, farm_id)
        conn.commit()
        return {"ok": True, "cow_number": cow, "version": ver}
    finally:
        conn.close()


@router.post("/candidates/enter-all")
def enter_all_candidates_to_visit(farm_id: str, body: VisitCreateBody, request: Request):
    sess = require_farm_access(request, farm_id, allow_worker=True)
    vdate = _parse_date(body.visit_date)
    comp = _normalize_company(body.company) or "שיאון"
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        v = _ensure_visit_row(cur, farm_id, vdate, comp, sess.get("label") or "רפתן", body.inseminator_name)
        cur.execute("""
            UPDATE insem_candidates
            SET in_visit = TRUE, visit_id = %s::uuid, updated_at = NOW()
            WHERE farm_id=%s AND work_date=%s AND COALESCE(is_deleted, FALSE)=FALSE;
        """, (v["visit_id"], farm_id, vdate))
        ver = _bump(cur, farm_id)
        conn.commit()
        return {"ok": True, "visit": v, "updated": cur.rowcount, "version": ver}
    finally:
        conn.close()


class ChangeBullBody(BaseModel):
    work_date: str | None = None
    bull_id: str | None = None
    bull_name: str | None = None


@router.post("/candidates/{cow_number}/change-bull")
def change_candidate_bull(farm_id: str, cow_number: str, body: ChangeBullBody, request: Request):
    require_farm_access(request, farm_id, allow_worker=True)
    wdate = _parse_date(body.work_date)
    cow = _clean(cow_number)
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        cur.execute("""
            UPDATE insem_candidates
            SET manual_bull_id = NULLIF(%s,''),
                manual_bull_name = NULLIF(%s,''),
                updated_at = NOW()
            WHERE farm_id=%s AND work_date=%s AND cow_number=%s
            RETURNING candidate_id::text AS id;
        """, (_clean(body.bull_id), _clean(body.bull_name), farm_id, wdate, cow))
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="מועמדת לא נמצאה")
        ver = _bump(cur, farm_id)
        conn.commit()
        return {"ok": True, "version": ver}
    finally:
        conn.close()


class CatchBody(BaseModel):
    work_date: str | None = None
    caught: bool = True
    worker_name: str | None = None


@router.post("/cows/{cow_number}/catch")
def toggle_cow_catch(farm_id: str, cow_number: str, body: CatchBody, request: Request):
    sess = require_farm_access(request, farm_id, allow_worker=True)
    wdate = _parse_date(body.work_date)
    cow = _clean(cow_number)
    worker = _clean(body.worker_name) or sess.get("label") or "עובד"
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        cur.execute("""
            UPDATE insem_candidates
            SET caught = %s,
                caught_by = CASE WHEN %s THEN %s ELSE NULL END,
                caught_at = CASE WHEN %s THEN NOW() ELSE NULL END,
                in_visit = CASE WHEN %s THEN TRUE ELSE in_visit END,
                updated_at = NOW()
            WHERE farm_id=%s AND work_date=%s AND cow_number=%s
            RETURNING caught, caught_by, caught_at;
        """, (bool(body.caught), bool(body.caught), worker, bool(body.caught), bool(body.caught), farm_id, wdate, cow))
        r = cur.fetchone()
        if not r:
            raise HTTPException(status_code=404, detail=f"פרה {cow} לא נמצאה")
        ver = _bump(cur, farm_id)
        conn.commit()
        return {
            "ok": True,
            "cow_number": cow,
            "caught": bool(r["caught"]),
            "caught_by": r.get("caught_by"),
            "caught_at": r["caught_at"].isoformat() if r.get("caught_at") else None,
            "version": ver,
        }
    finally:
        conn.close()


class CatchExtraBody(BaseModel):
    work_date: str | None = None
    cow_number: str
    reason_short: str
    reason_full: str | None = None
    reason_code: str | None = None
    worker_name: str | None = None


@router.post("/catch-extras")
def add_catch_extra(farm_id: str, body: CatchExtraBody, request: Request):
    sess = require_farm_access(request, farm_id, allow_worker=True)
    wdate = _parse_date(body.work_date)
    cow = _clean(body.cow_number)
    if not cow or not _clean(body.reason_short):
        raise HTTPException(status_code=400, detail="נא לבחור פרה וסיבה")
    worker = _clean(body.worker_name) or sess.get("label") or "עובד"
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO insem_catch_extras (farm_id, work_date, cow_number, reason_short, reason_full, reason_code, worker_name)
            VALUES (%s, %s, %s, %s, NULLIF(%s,''), NULLIF(%s,''), %s)
            RETURNING extra_id::text AS extra_id, created_at;
        """, (farm_id, wdate, cow, _clean(body.reason_short), _clean(body.reason_full), _clean(body.reason_code), worker))
        row = cur.fetchone()
        ver = _bump(cur, farm_id)
        conn.commit()
        return {"ok": True, "extra_id": row["extra_id"], "version": ver}
    finally:
        conn.close()


@router.delete("/catch-extras/{extra_id}")
def delete_catch_extra(farm_id: str, extra_id: str, request: Request):
    require_farm_access(request, farm_id, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        cur.execute("DELETE FROM insem_catch_extras WHERE farm_id=%s AND extra_id=%s::uuid;", (farm_id, extra_id))
        ver = _bump(cur, farm_id)
        conn.commit()
        return {"ok": True, "version": ver}
    finally:
        conn.close()


class ClaimBody(BaseModel):
    work_date: str | None = None
    device_id: str | None = None
    worker_name: str | None = None
    force: bool = False


@router.post("/cows/{cow_number}/claim")
def claim_insem_cow(farm_id: str, cow_number: str, body: ClaimBody, request: Request):
    sess = require_farm_access(request, farm_id, allow_worker=True)
    wdate = _parse_date(body.work_date)
    cow = _clean(cow_number)
    actor = _clean(body.worker_name) or sess.get("label") or "מזריע"
    dev = _clean(body.device_id) or actor
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        cur.execute("DELETE FROM cow_work_claims WHERE expires_at <= NOW();")
        cur.execute("""
            SELECT claimed_by, device_id
            FROM cow_work_claims
            WHERE farm_id=%s AND app_key='insem' AND work_date=%s AND cow_number=%s;
        """, (farm_id, wdate, cow))
        ex = cur.fetchone()
        if ex and ex["device_id"] != dev and not body.force:
            raise HTTPException(status_code=409, detail=f"פרה {cow} נתפסה כעת על ידי {ex['claimed_by']}")
        cur.execute("""
            INSERT INTO cow_work_claims (farm_id, app_key, work_date, cow_number, claimed_by, device_id, claimed_at, expires_at)
            VALUES (%s, 'insem', %s, %s, %s, %s, NOW(), NOW() + INTERVAL '30 minutes')
            ON CONFLICT (farm_id, app_key, work_date, cow_number) DO UPDATE SET
                claimed_by = EXCLUDED.claimed_by,
                device_id = EXCLUDED.device_id,
                claimed_at = NOW(),
                expires_at = NOW() + INTERVAL '30 minutes';
        """, (farm_id, wdate, cow, actor, dev))
        cur.execute("""
            UPDATE insem_candidates
            SET status = CASE WHEN status='pending' THEN 'in_progress' ELSE status END, updated_at=NOW()
            WHERE farm_id=%s AND work_date=%s AND cow_number=%s;
        """, (farm_id, wdate, cow))
        ver = _bump(cur, farm_id)
        conn.commit()
        return {"ok": True, "cow_number": cow, "claimed_by": actor, "version": ver}
    finally:
        conn.close()


@router.post("/cows/{cow_number}/release")
def release_insem_cow(farm_id: str, cow_number: str, body: ClaimBody, request: Request):
    require_farm_access(request, farm_id, allow_worker=True)
    wdate = _parse_date(body.work_date)
    cow = _clean(cow_number)
    dev = _clean(body.device_id)
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        if dev and not body.force:
            cur.execute("DELETE FROM cow_work_claims WHERE farm_id=%s AND app_key='insem' AND work_date=%s AND cow_number=%s AND device_id=%s;", (farm_id, wdate, cow, dev))
        else:
            cur.execute("DELETE FROM cow_work_claims WHERE farm_id=%s AND app_key='insem' AND work_date=%s AND cow_number=%s;", (farm_id, wdate, cow))
        cur.execute("UPDATE insem_candidates SET status=CASE WHEN status='in_progress' THEN 'pending' ELSE status END, updated_at=NOW() WHERE farm_id=%s AND work_date=%s AND cow_number=%s;", (farm_id, wdate, cow))
        ver = _bump(cur, farm_id)
        conn.commit()
        return {"ok": True, "version": ver}
    finally:
        conn.close()


class RecordInsemBody(BaseModel):
    work_date: str | None = None
    company: str = "שיאון"
    bull_id: str | None = None
    bull_name: str | None = None
    is_beef: bool = False
    is_sexed: bool = False
    inseminator_name: str | None = None
    insem_code: str | None = None
    submission_reason: str | None = None
    not_insem: bool = False
    not_insem_reason: str | None = None
    notes: str | None = None
    keep_open_for_second_bull: bool = False


def _noa_bull_id_set(cur, bull_ids: list[str]) -> set[str]:
    """Return set of trimmed bull IDs that genuinely exist in NOA table 806 (farm_reference_rows)."""
    cleaned = [(_clean(b).lstrip("0") or _clean(b)) for b in bull_ids if _clean(b)]
    if not cleaned:
        return set()
    cur.execute("""
        SELECT DISTINCT LTRIM(COALESCE(NULLIF(item_code, ''), row_data->>'זיהוי פר', ''), '0') AS tid
        FROM farm_reference_rows
        WHERE table_key IN ('bulls', 'all_bulls', 'sire_bulls')
          AND LTRIM(COALESCE(NULLIF(item_code, ''), row_data->>'זיהוי פר', ''), '0') = ANY(%s);
    """, (cleaned,))
    found = {
        str(r["tid"] if isinstance(r, dict) else r[0]).strip()
        for r in cur.fetchall()
        if (r["tid"] if isinstance(r, dict) else r[0])
    }
    missing = [b for b in cleaned if b not in found]
    if missing:
        cur.execute("""
            SELECT DISTINCT LTRIM(bull_id, '0') AS tid
            FROM bull_catalog
            WHERE farm_id = '0320013' AND source IN ('noa_806', 'noa_bulls_est')
              AND LTRIM(bull_id, '0') = ANY(%s);
        """, (missing,))
        for r in cur.fetchall():
            val = r["tid"] if isinstance(r, dict) else r[0]
            if val:
                found.add(str(val).strip())
    return found


def _lookup_any_bull(cur, farm_id: str, bull_id: str) -> tuple[dict | None, str | None]:
    """Find bull in bull_catalog (even off-board/inactive) or farm_reference_rows by exact or zero-trimmed ID."""
    bid = _clean(bull_id)
    if not bid:
        return None, None
    trim_id = bid.lstrip("0") or bid
    cur.execute("""
        SELECT *
        FROM bull_catalog
        WHERE farm_id = %s
          AND (bull_id = %s OR LTRIM(bull_id, '0') = %s)
        ORDER BY (bull_id = %s) DESC, is_active DESC, on_board DESC
        LIMIT 1;
    """, (farm_id, bid, trim_id, bid))
    bull = cur.fetchone()
    if bull:
        return dict(bull), bull.get("bull_name")
    cur.execute("""
        SELECT COALESCE(NULLIF(item_code, ''), row_data->>'זיהוי פר') AS code,
               COALESCE(NULLIF(row_data->>'שם פר', ''), item_name) AS name
        FROM farm_reference_rows
        WHERE table_key IN ('bulls', 'all_bulls', 'sire_bulls')
          AND LTRIM(COALESCE(NULLIF(item_code, ''), row_data->>'זיהוי פר', ''), '0') = %s
        LIMIT 1;
    """, (trim_id,))
    ref_row = cur.fetchone()
    if ref_row and ref_row.get("name"):
        return None, str(ref_row["name"]).strip()
    return None, None


class SetNoaBullBody(BaseModel):
    noa_bull_id: str
    noa_bull_name: str | None = None


@router.get("/bulls/noa-search")
def search_noa_bulls(
    farm_id: str,
    request: Request,
    q: str = "",
    breed: str = "",
    company: str = "",
    include_all_noa: bool = False,
    limit: int = 40,
):
    """Search official NOA table 806 bulls filtered to the relevant company (+ beef bulls), by name, number, and/or breed."""
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    lim = max(1, min(100, int(limit or 40)))
    tokens = [t.strip() for t in (q or "").split() if t.strip()]
    breed_q = _clean(breed)
    comp_norm = _normalize_company(company)

    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        clauses = ["r.table_key = 'bulls'"]
        params: list[Any] = [farm_id]

        id_expr = "COALESCE(NULLIF(r.item_code, ''), r.row_data->>'זיהוי פר', '')"
        name_expr = "COALESCE(NULLIF(r.row_data->>'שם פר', ''), NULLIF(r.item_name, ''), NULLIF(bc.bull_name, ''), '')"
        breed_expr = "COALESCE(NULLIF(r.row_data->>'גזע הפר', ''), NULLIF(bc.raw_payload->>'breed', ''), '')"

        if comp_norm in ("פריון", "שיאון"):
            rival = "שיאון" if comp_norm == "פריון" else "פריון"
            if include_all_noa:
                clauses.append("COALESCE(bc.company, 'נעה') <> %s")
                params.append(rival)
            else:
                clauses.append("COALESCE(bc.company, 'נעה') IN (%s, 'בשר')")
                params.append(comp_norm)
        elif comp_norm == "בשר":
            clauses.append("(COALESCE(bc.company, '') = 'בשר' OR COALESCE(bc.is_beef, FALSE) = TRUE)")

        for tok in tokens:
            like = f"%{tok}%"
            clauses.append(f"({id_expr} ILIKE %s OR {name_expr} ILIKE %s OR {breed_expr} ILIKE %s)")
            params.extend([like, like, like])
        if breed_q:
            clauses.append(f"{breed_expr} ILIKE %s")
            params.append(f"%{breed_q}%")

        exact_tok = tokens[0] if len(tokens) == 1 else ""
        sql = f"""
            SELECT {id_expr} AS bull_id,
                   {name_expr} AS bull_name,
                   {breed_expr} AS breed,
                   COALESCE(bc.company, '') AS company,
                   COALESCE(bc.is_beef, ({breed_expr} NOT IN ('', 'הולשטיין'))) AS is_beef,
                   COALESCE(bc.on_board, FALSE) AS on_board,
                   COALESCE(bc.is_active, FALSE) AS is_active
            FROM farm_reference_rows r
            LEFT JOIN bull_catalog bc
              ON bc.farm_id = %s
             AND LTRIM(bc.bull_id, '0') = LTRIM({id_expr}, '0')
            WHERE {' AND '.join(clauses)}
              AND {id_expr} <> ''
            ORDER BY
              ({id_expr} = %s) DESC,
              (COALESCE(bc.company, '') = %s) DESC,
              COALESCE(bc.on_board, FALSE) DESC,
              COALESCE(bc.is_active, FALSE) DESC,
              (COALESCE(bc.raw_payload->>'available_noa', '') = 'כן') DESC,
              CASE WHEN {name_expr} IN ('', 'לא ידוע') THEN 1 ELSE 0 END,
              {name_expr},
              {id_expr}
            LIMIT %s;
        """
        cur.execute(sql, [*params, exact_tok, comp_norm or "", lim])
        rows = [dict(r) for r in cur.fetchall()]
        return {
            "company": comp_norm or "",
            "include_all_noa": bool(include_all_noa),
            "rows": rows,
            "breeds": ["שרולה", "הולשטיין", "בלגי כחול", "סימנטל/פלקווי", "אנגוס שחור", "לימוזין", "מונטבלירד", "ג'רסי"],
        }
    finally:
        conn.close()


@router.post("/executions/{exec_id}/noa-bull")
def set_execution_noa_bull(farm_id: str, exec_id: str, body: SetNoaBullBody, request: Request):
    """Map an insemination execution whose bull is absent from NOA to an official NOA substitute bull."""
    require_farm_access(request, farm_id, allow_worker=True)
    nid = _clean(body.noa_bull_id)
    if not nid:
        raise HTTPException(status_code=400, detail="נא לבחור פר תקין מנעה")

    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        trim_nid = nid.lstrip("0") or nid
        cur.execute("""
            SELECT COALESCE(NULLIF(r.item_code, ''), r.row_data->>'זיהוי פר') AS bull_id,
                   COALESCE(NULLIF(r.row_data->>'שם פר', ''), NULLIF(r.item_name, ''), NULLIF(bc.bull_name, ''), %s) AS bull_name,
                   COALESCE(NULLIF(r.row_data->>'גזע הפר', ''), NULLIF(bc.raw_payload->>'breed', ''), '') AS breed
            FROM farm_reference_rows r
            LEFT JOIN bull_catalog bc
              ON bc.farm_id = %s AND LTRIM(bc.bull_id, '0') = LTRIM(COALESCE(NULLIF(r.item_code, ''), r.row_data->>'זיהוי פר', ''), '0')
            WHERE r.table_key IN ('bulls', 'all_bulls', 'sire_bulls')
              AND LTRIM(COALESCE(NULLIF(r.item_code, ''), r.row_data->>'זיהוי פר', ''), '0') = %s
            LIMIT 1;
        """, (_clean(body.noa_bull_name) or nid, farm_id, trim_nid))
        ref_bull = cur.fetchone()
        if not ref_bull:
            raise HTTPException(status_code=400, detail=f"פר {nid} אינו נמצא בטבלת הפרים הרשמית של נעה (806)")

        official_id = str(ref_bull["bull_id"]).strip()
        official_name = _clean(ref_bull.get("bull_name")) or _clean(body.noa_bull_name) or official_id

        cur.execute("""
            UPDATE insem_executions
            SET noa_bull_id = %s, noa_bull_name = %s
            WHERE farm_id = %s AND exec_id = %s::uuid
            RETURNING exec_id::text AS exec_id, cow_number, work_date;
        """, (official_id, official_name, farm_id, exec_id))
        updated = cur.fetchone()
        if not updated:
            raise HTTPException(status_code=404, detail="רשומת הזרעה לא נמצאה")

        cur.execute("""
            UPDATE noa_insem_outbox
            SET bull_id = %s,
                bull_name = %s,
                status = CASE WHEN status = 'needs_review' THEN 'pending' ELSE status END,
                error_message = NULL,
                updated_at = NOW()
            WHERE farm_id = %s AND exec_id = %s::uuid;
        """, (official_id, official_name, farm_id, exec_id))

        ver = _bump(cur, farm_id)
        conn.commit()
        return {
            "ok": True,
            "exec_id": exec_id,
            "noa_bull_id": official_id,
            "noa_bull_name": official_name,
            "breed": ref_bull.get("breed") or "",
            "version": ver,
        }
    finally:
        conn.close()


@router.get("/bulls/lookup")
def lookup_insem_bull(farm_id: str, bull_id: str, request: Request, cow: str | None = None, company: str | None = None):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    bid = _clean(bull_id)
    if not bid:
        return {"found": False, "bull_id": ""}
    comp_norm = _normalize_company(company)
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        bull, ref_name = _lookup_any_bull(cur, farm_id, bid)
        if bull and comp_norm in ("פריון", "שיאון") and bull.get("company") in ("פריון", "שיאון") and bull.get("company") != comp_norm:
            return {"found": False, "bull_id": bid, "bull_name": bid, "company": None, "in_noa": False}
        in_noa = bool(_noa_bull_id_set(cur, [bid]))
        inb_pct = None
        if bull and cow and not bull.get("is_beef"):
            ped = _get_pedigree_engine(cur, farm_id)
            inb_pct = ped.pair_pct(_clean(cow), str(bull["bull_id"]), bull.get("bull_name"))
        return {
            "found": bool(bull or ref_name),
            "in_noa": in_noa,
            "bull_id": str(bull["bull_id"]) if bull else bid,
            "bull_name": (bull.get("bull_name") if bull else None) or ref_name or bid,
            "company": bull.get("company") if bull else None,
            "is_beef": bool(bull and bull.get("is_beef")) or bid == "66667",
            "is_sexed": bool(bull and bull.get("is_sexed")) and not (bool(bull and bull.get("is_beef")) or bid == "66667"),
            "on_board": bool(bull.get("on_board")) if bull else False,
            "inbreeding_pct": inb_pct,
        }
    finally:
        conn.close()


@router.post("/cows/{cow_number}/record")
def record_insemination(farm_id: str, cow_number: str, body: RecordInsemBody, request: Request):
    sess = require_farm_access(request, farm_id, allow_worker=True)
    wdate = _parse_date(body.work_date)
    cow = _clean(cow_number)
    comp = _normalize_company(body.company) or ("בשר" if body.is_beef else "שיאון")
    actor = _clean(body.inseminator_name) or sess.get("label") or "מזריע"
    if not body.not_insem:
        early_bid = _clean(body.bull_id)
        early_name = _clean(body.bull_name)
        if not early_bid or early_bid == "66667" or (body.is_beef and early_name in ("פר בשר", "בשר")):
            raise HTTPException(
                status_code=400,
                detail="כאשר הפר הוא פר בשר, חובה לבחור פר בשר ספציפי לפני סימון 'הוזרעה'",
            )

    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        v = _ensure_visit_row(cur, farm_id, wdate, comp, actor, actor)

        if body.not_insem:
            reason = _clean(body.not_insem_reason) or "לא דורשת"
            cur.execute("""
                SELECT exec_id::text AS exec_id
                FROM insem_executions
                WHERE farm_id=%s AND work_date=%s AND cow_number=%s;
            """, (farm_id, wdate, cow))
            old_exec_ids = [r["exec_id"] for r in cur.fetchall()]
            if old_exec_ids:
                cur.execute(
                    "DELETE FROM noa_insem_outbox WHERE farm_id=%s AND exec_id = ANY(%s::uuid[]) AND status IN ('pending', 'skipped', 'error');",
                    (farm_id, old_exec_ids),
                )
                cur.execute("DELETE FROM insem_executions WHERE farm_id=%s AND work_date=%s AND cow_number=%s;", (farm_id, wdate, cow))
            cur.execute("""
                DELETE FROM events_ledger
                WHERE source_system = 'APP_INSEM'
                  AND payload->'fields'->>'זיהוי בן בקר' = %s
                  AND payload->'fields'->>'תאריך הזרעה' = %s;
            """, (cow, wdate.isoformat()))
            cur.execute("""
                UPDATE insem_candidates
                SET status = 'skipped',
                    in_visit = TRUE,
                    visit_id = %s::uuid,
                    chosen_bull_id = NULL,
                    chosen_bull_name = NULL,
                    not_insem_reason = %s,
                    notes = COALESCE(NULLIF(%s,''), notes),
                    recorded_by = %s,
                    recorded_at = NOW(),
                    updated_at = NOW()
                WHERE farm_id=%s AND work_date=%s AND cow_number=%s;
            """, (v["visit_id"], reason, _clean(body.notes), actor, farm_id, wdate, cow))
            cur.execute("DELETE FROM cow_work_claims WHERE farm_id=%s AND app_key='insem' AND work_date=%s AND cow_number=%s;", (farm_id, wdate, cow))
            ver = _bump(cur, farm_id)
            conn.commit()
            return {"ok": True, "cow_number": cow, "status": "skipped", "not_insem_reason": reason, "version": ver}

        bid = _clean(body.bull_id)
        if not bid or bid == "66667":
            raise HTTPException(
                status_code=400,
                detail="כאשר הפר הוא פר בשר, חובה לבחור פר בשר ספציפי לפני סימון 'הוזרעה'",
            )

        criteria, _, _ = load_farm_criteria(cur, farm_id)
        bull, ref_name = _lookup_any_bull(cur, farm_id, bid)
        if bull and bull.get("bull_id"):
            bid = str(bull["bull_id"])
        bname = _clean(body.bull_name) or (bull.get("bull_name") if bull else None) or ref_name or bid
        is_beef = body.is_beef or bool(bull and bull.get("is_beef")) or bid == "66667"
        if bid == "66667" or (is_beef and bname in ("פר בשר", "בשר", "")):
            raise HTTPException(
                status_code=400,
                detail="כאשר הפר הוא פר בשר, חובה לבחור פר בשר ספציפי לפני סימון 'הוזרעה'",
            )

        embryo_ecm = None
        inb_pct = None
        crit_passed = True
        crit_note = "" if bull else "פר מחוץ לרשימה"
        if bull and not is_beef:
            cur.execute("SELECT * FROM cow_pedigree_merits WHERE farm_id=%s AND farm_tag=%s;", (farm_id, cow))
            cow_m = cur.fetchone() or {"farm_tag": cow}
            if cow_m.get("ecm_bv") is not None and bull.get("ecm_bv") is not None:
                embryo_ecm = round((float(cow_m["ecm_bv"]) + float(bull["ecm_bv"])) / 2.0, 1)
            ped = _get_pedigree_engine(cur, farm_id)
            inb_pct = ped.pair_pct(cow, bid, bname)
            ev = evaluate_pairing(cow_m, bull, criteria, inb_pct)
            crit_passed = ev["passed"]
            crit_note = "; ".join(ev["fail_reasons"])

        cur.execute("SELECT candidate_id, insem_count, source, group_num, lactation, submission_reason FROM insem_candidates WHERE farm_id=%s AND work_date=%s AND cow_number=%s;", (farm_id, wdate, cow))
        cand = cur.fetchone()
        cand_id = cand["candidate_id"] if cand else None
        siba = _clean(body.submission_reason) or (cand.get("submission_reason") if cand else None) or (cand.get("source") if cand else "פדומטר")
        siba_clean, siba_code = resolve_submission_reason_code(cur, siba)
        insem_code_val = _clean(body.insem_code)
        noa_insem_code, _ = resolve_inseminator_noa_code(cur, farm_id, actor)
        now_time = dt.datetime.now(IL_TZ).time().replace(microsecond=0)

        cur.execute("""
            SELECT exec_id::text AS exec_id
            FROM insem_executions
            WHERE farm_id=%s AND work_date=%s AND cow_number=%s
            ORDER BY created_at DESC;
        """, (farm_id, wdate, cow))
        existing_execs = [r["exec_id"] for r in cur.fetchall()]
        updated_existing = False

        if existing_execs and not body.keep_open_for_second_bull:
            exec_id = existing_execs[0]
            extra_execs = existing_execs[1:]
            if extra_execs:
                cur.execute(
                    "DELETE FROM noa_insem_outbox WHERE farm_id=%s AND exec_id = ANY(%s::uuid[]) AND status IN ('pending', 'skipped', 'error');",
                    (farm_id, extra_execs),
                )
                cur.execute(
                    """
                    DELETE FROM insem_executions ex
                    WHERE ex.farm_id=%s AND ex.exec_id = ANY(%s::uuid[])
                      AND NOT EXISTS (
                          SELECT 1 FROM noa_insem_outbox o
                          WHERE o.exec_id = ex.exec_id AND o.status IN ('verified', 'sent')
                      );
                    """,
                    (farm_id, extra_execs),
                )
            cur.execute("""
                UPDATE insem_executions
                SET candidate_id = COALESCE(%s, candidate_id),
                    insem_time = %s,
                    company = %s,
                    bull_id = %s,
                    bull_name = %s,
                    is_beef = %s,
                    is_sexed = %s,
                    inseminator_name = %s,
                    insem_code = NULLIF(%s,''),
                    inseminator_noa_code = NULLIF(%s,''),
                    embryo_ecm_bv = %s,
                    inbreeding_pct = %s,
                    criteria_passed = %s,
                    criteria_note = NULLIF(%s,''),
                    notes = NULLIF(%s,''),
                    noa_bull_id = NULL,
                    noa_bull_name = NULL,
                    created_by = %s
                WHERE exec_id = %s::uuid;
            """, (
                cand_id, now_time, comp, bid, bname, is_beef, bool(body.is_sexed),
                actor, insem_code_val, noa_insem_code or "", embryo_ecm, inb_pct, crit_passed, crit_note,
                _clean(body.notes), actor, exec_id,
            ))
            updated_existing = True
        else:
            cur.execute("""
                INSERT INTO insem_executions (
                    farm_id, candidate_id, work_date, insem_time, cow_number, company,
                    bull_id, bull_name, is_beef, is_sexed, inseminator_name, insem_code,
                    inseminator_noa_code, embryo_ecm_bv, inbreeding_pct, criteria_passed, criteria_note, notes, created_by
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NULLIF(%s,''), NULLIF(%s,''), %s, %s, %s, NULLIF(%s,''), NULLIF(%s,''), %s)
                RETURNING exec_id::text AS exec_id;
            """, (
                farm_id, cand_id, wdate, now_time, cow, comp, bid, bname, is_beef,
                bool(body.is_sexed), actor, insem_code_val, noa_insem_code or "", embryo_ecm, inb_pct,
                crit_passed, crit_note, _clean(body.notes), actor,
            ))
            exec_id = cur.fetchone()["exec_id"]

        cur.execute("SELECT animal_uuid FROM animals WHERE farm_tag=%s ORDER BY updated_at DESC LIMIT 1;", (cow,))
        ar = cur.fetchone()
        if ar:
            next_insem_num = str((cand.get("insem_count") or 0) + 1) if cand and cand.get("insem_count") is not None else ""
            ev_payload = {
                "event_type": "הזרעות",
                "fields": {
                    "תאריך הזרעה": wdate.isoformat(),
                    "שעת הזרעה": now_time.strftime("%H:%M:%S"),
                    "זיהוי בן בקר": cow,
                    "מספר פר": bid,
                    "שם פר": bname,
                    "מס הזר": next_insem_num,
                    "שם מזריע": actor,
                    "חברה": comp,
                    "זרמה ממוינת": "כן" if body.is_sexed else "לא",
                    "סיבת הגשה": siba,
                    "קוד מזריע": insem_code_val,
                    "הערות": _clean(body.notes),
                },
                "source_app": "BakAI-II Inseminator",
            }
            if updated_existing:
                cur.execute("""
                    SELECT event_id::text AS event_id
                    FROM events_ledger
                    WHERE source_system = 'APP_INSEM'
                      AND payload->'fields'->>'זיהוי בן בקר' = %s
                      AND payload->'fields'->>'תאריך הזרעה' = %s
                    ORDER BY event_date DESC;
                """, (cow, wdate.isoformat()))
                ev_ids = [r["event_id"] for r in cur.fetchall()]
                if ev_ids:
                    cur.execute("""
                        UPDATE events_ledger
                        SET event_date = %s, payload = %s
                        WHERE event_id = %s::uuid;
                    """, (dt.datetime.now(dt.timezone.utc), Json(ev_payload), ev_ids[0]))
                    if len(ev_ids) > 1:
                        cur.execute("DELETE FROM events_ledger WHERE event_id = ANY(%s::uuid[]);", (ev_ids[1:],))
                else:
                    cur.execute("""
                        INSERT INTO events_ledger (animal_uuid, event_category, event_date, source_system, payload)
                        VALUES (%s, 'INSEM', %s, 'APP_INSEM', %s);
                    """, (ar["animal_uuid"], dt.datetime.now(dt.timezone.utc), Json(ev_payload)))
            else:
                cur.execute("""
                    INSERT INTO events_ledger (animal_uuid, event_category, event_date, source_system, payload)
                    VALUES (%s, 'INSEM', %s, 'APP_INSEM', %s);
                """, (ar["animal_uuid"], dt.datetime.now(dt.timezone.utc), Json(ev_payload)))

        bull_in_noa = bool(_noa_bull_id_set(cur, [bid]))
        if not bull_in_noa:
            ob_status = "needs_review"
            ob_err = f"פר {bid} אינו קיים בנעה — יש לבחור פר חלופי בסיכום"
        elif not noa_insem_code:
            ob_status = "needs_review"
            ob_err = f"חסר קוד מזריע בנעה עבור '{actor}' — יש לשייך קוד מזריע"
        else:
            ob_status = "pending"
            ob_err = None

        if updated_existing:
            cur.execute("SELECT outbox_id::text AS outbox_id, status FROM noa_insem_outbox WHERE farm_id=%s AND exec_id=%s::uuid LIMIT 1;", (farm_id, exec_id))
            ob = cur.fetchone()
            if ob:
                if ob["status"] in ("pending", "needs_review", "skipped", "error"):
                    cur.execute("""
                        UPDATE noa_insem_outbox
                        SET company = %s, bull_id = %s, bull_name = %s, inseminator_name = %s,
                            inseminator_noa_code = NULLIF(%s,''),
                            submission_reason = %s,
                            submission_reason_code = %s,
                            status = %s, error_message = %s, updated_at = NOW()
                        WHERE outbox_id = %s::uuid;
                    """, (comp, bid, bname, actor, noa_insem_code or "", siba_clean, siba_code, ob_status, ob_err, ob["outbox_id"]))
            else:
                cur.execute("""
                    INSERT INTO noa_insem_outbox (
                        farm_id, exec_id, cow_number, work_date, company, bull_id, bull_name,
                        inseminator_name, inseminator_noa_code, submission_reason, submission_reason_code,
                        status, error_message
                    ) VALUES (%s, %s::uuid, %s, %s, %s, %s, %s, %s, NULLIF(%s,''), %s, %s, %s, %s);
                """, (farm_id, exec_id, cow, wdate, comp, bid, bname, actor, noa_insem_code or "", siba_clean, siba_code, ob_status, ob_err))
        else:
            cur.execute("""
                INSERT INTO noa_insem_outbox (
                    farm_id, exec_id, cow_number, work_date, company, bull_id, bull_name,
                    inseminator_name, inseminator_noa_code, submission_reason, submission_reason_code,
                    status, error_message
                ) VALUES (%s, %s::uuid, %s, %s, %s, %s, %s, %s, NULLIF(%s,''), %s, %s, %s, %s);
            """, (farm_id, exec_id, cow, wdate, comp, bid, bname, actor, noa_insem_code or "", siba_clean, siba_code, ob_status, ob_err))

        if not body.keep_open_for_second_bull:
            cur.execute("""
                UPDATE insem_candidates
                SET status = 'completed',
                    in_visit = TRUE,
                    visit_id = %s::uuid,
                    caught = TRUE,
                    caught_by = COALESCE(caught_by, %s),
                    caught_at = COALESCE(caught_at, NOW()),
                    insem_company = %s,
                    chosen_bull_id = %s,
                    chosen_bull_name = %s,
                    is_beef = %s,
                    not_insem_reason = NULL,
                    submission_reason = %s,
                    recorded_by = %s,
                    recorded_at = NOW(),
                    updated_at = NOW()
                WHERE farm_id=%s AND work_date=%s AND cow_number=%s;
            """, (v["visit_id"], actor, comp, bid, bname, is_beef, siba, actor, farm_id, wdate, cow))
            cur.execute("DELETE FROM cow_work_claims WHERE farm_id=%s AND app_key='insem' AND work_date=%s AND cow_number=%s;", (farm_id, wdate, cow))

        ver = _bump(cur, farm_id)
        conn.commit()
        return {
            "ok": True,
            "exec_id": exec_id,
            "updated_existing": updated_existing,
            "cow_number": cow,
            "bull_id": bid,
            "bull_name": bname,
            "embryo_ecm_bv": embryo_ecm,
            "inbreeding_pct": inb_pct,
            "version": ver,
        }
    finally:
        conn.close()


class AssignInseminatorBody(BaseModel):
    inseminator_name: str
    company: str = "שיאון"
    overwrite_existing: bool = True


@router.post("/visits/{visit_date}/assign-inseminator")
def assign_visit_inseminator(farm_id: str, visit_date: str, body: AssignInseminatorBody, request: Request):
    """Set the active inseminator on the visit and optionally apply to today's pending executions."""
    sess = require_farm_access(request, farm_id, allow_worker=True)
    vdate = _parse_date(visit_date)
    comp = _normalize_company(body.company) or "שיאון"
    ins_name = _clean(body.inseminator_name)
    if not ins_name:
        raise HTTPException(status_code=400, detail="נא לבחור מזריע")
    actor = sess.get("label") or ins_name
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        _ensure_visit_row(cur, farm_id, vdate, comp, actor, ins_name)
        resolved_noa_code, _ = resolve_inseminator_noa_code(cur, farm_id, ins_name)
        cur.execute("""
            UPDATE insem_visits
            SET inseminator_name = %s, company = %s, updated_at = NOW()
            WHERE farm_id = %s AND visit_date = %s;
        """, (ins_name, comp, farm_id, vdate))
        updated_cnt = 0
        if body.overwrite_existing:
            cur.execute("""
                UPDATE insem_executions
                SET inseminator_name = %s,
                    inseminator_noa_code = NULLIF(%s, '')
                WHERE farm_id = %s AND work_date = %s AND company = %s;
            """, (ins_name, resolved_noa_code or "", farm_id, vdate, comp))
            updated_cnt = cur.rowcount
            cur.execute("""
                UPDATE noa_insem_outbox
                SET inseminator_name = %s,
                    inseminator_noa_code = NULLIF(%s, ''),
                    updated_at = NOW()
                WHERE farm_id = %s AND work_date = %s AND company = %s AND status IN ('pending', 'needs_review');
            """, (ins_name, resolved_noa_code or "", farm_id, vdate, comp))
            cur.execute("""
                UPDATE insem_candidates
                SET recorded_by = %s, updated_at = NOW()
                WHERE farm_id = %s AND work_date = %s AND status IN ('completed', 'skipped')
                  AND COALESCE(insem_company, %s) = %s;
            """, (ins_name, farm_id, vdate, comp, comp))
        ver = _bump(cur, farm_id)
        conn.commit()
        return {"ok": True, "inseminator_name": ins_name, "updated_executions": updated_cnt, "version": ver}
    finally:
        conn.close()


class UndoInsemBody(BaseModel):
    work_date: str | None = None


@router.post("/cows/{cow_number}/undo")
def undo_insemination(farm_id: str, cow_number: str, body: UndoInsemBody, request: Request):
    """Fast undo for quick 'בוצעה' checkbox toggle on the work sheet."""
    require_farm_access(request, farm_id, allow_worker=True)
    wdate = _parse_date(body.work_date)
    cow = _clean(cow_number)
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        cur.execute("""
            SELECT exec_id::text AS exec_id
            FROM insem_executions
            WHERE farm_id=%s AND work_date=%s AND cow_number=%s
            ORDER BY created_at DESC;
        """, (farm_id, wdate, cow))
        exec_ids = [r["exec_id"] for r in cur.fetchall()]
        if exec_ids:
            cur.execute(
                "DELETE FROM noa_insem_outbox WHERE farm_id=%s AND exec_id = ANY(%s::uuid[]) AND status IN ('pending', 'skipped', 'needs_review', 'error');",
                (farm_id, exec_ids),
            )
            cur.execute("DELETE FROM insem_executions WHERE farm_id=%s AND work_date=%s AND cow_number=%s;", (farm_id, wdate, cow))
        cur.execute("""
            DELETE FROM events_ledger
            WHERE source_system = 'APP_INSEM'
              AND payload->'fields'->>'זיהוי בן בקר' = %s
              AND payload->'fields'->>'תאריך הזרעה' = %s;
        """, (cow, wdate.isoformat()))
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
        ver = _bump(cur, farm_id)
        conn.commit()
        return {"ok": True, "cow_number": cow, "status": "pending", "version": ver}
    finally:
        conn.close()


@router.get("/visits/{visit_date}/print-sheet", response_class=HTMLResponse)
def print_recommendation_sheet(
    farm_id: str,
    visit_date: str,
    request: Request,
    company: str = "שיאון",
):
    """NOA-style A4 landscape recommendation sheet matching BakAI-1 make_insem_recommendation_sheet.py."""
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    comp = _normalize_company(company) or "שיאון"
    wdate = _parse_date(visit_date)
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        criteria, _, _ = load_farm_criteria(cur, farm_id)
        candidates, _, _ = _enrich_candidates(cur, farm_id, wdate, comp, criteria)
        visit_cows = [c for c in candidates if c.get("in_visit")]
        if not visit_cows:
            visit_cows = [c for c in candidates if c.get("status") != "skipped"]

        rows_html = []
        for c in visit_cows:
            rec_list = c.get("recommended_bulls") or []
            p1 = c.get("effective_primary") or {}
            p1_name = p1.get("bull_name") or ("פר בשר" if c.get("offer_beef") else "-")
            p1_id = p1.get("bull_id") or ""
            p2 = rec_list[1] if len(rec_list) > 1 else None
            p3 = rec_list[2] if len(rec_list) > 2 else None
            alt1 = f"{p2['bull_name']} ({p2['bull_id']})" if p2 else ""
            alt2 = f"{p3['bull_name']} ({p3['bull_id']})" if p3 else ""

            notes_parts = []
            next_ins = (int(c["insem_count"]) + 1) if c.get("insem_count") is not None else ""
            if isinstance(next_ins, int) and next_ins >= 5:
                notes_parts.append(f"הזרעה {next_ins}")
            if c.get("marked_for_exit"):
                notes_parts.append("מסומנת ליציאה")
            if c.get("offer_beef"):
                notes_parts.append("המלצת בשר (קריטריון)")
            if c.get("submission_reason"):
                notes_parts.append(str(c["submission_reason"]))
            elif c.get("insem_window"):
                notes_parts.append(f"חלון {c['insem_window']}")
            if c.get("notes"):
                notes_parts.append(str(c["notes"]))

            last_diag = str(c.get("last_diag") or "")
            diag_txt, diag_dt = (last_diag.split(" · ", 1) + [""])[:2] if last_diag else ("", "")

            rows_html.append(
                "<tr>"
                f"<td><strong>{html_lib.escape(str(c['cow_number']))}</strong></td>"
                f"<td class='flag'>{'X' if c.get('marked_for_exit') else ''}</td>"
                f"<td>{html_lib.escape(str(p1_name))}</td>"
                f"<td>{html_lib.escape(str(p1_id))}</td>"
                f"<td>{html_lib.escape(alt1)}</td>"
                f"<td>{html_lib.escape(alt2)}</td>"
                f"<td>{html_lib.escape(str(c.get('days_from_insem') if c.get('days_from_insem') is not None else ''))}</td>"
                f"<td>{html_lib.escape(str(c.get('days_in_milk') if c.get('days_in_milk') is not None else ''))}</td>"
                f"<td>{html_lib.escape(str(next_ins))}</td>"
                f"<td>{html_lib.escape(str(c.get('group_num') or ''))}</td>"
                f"<td>{html_lib.escape(diag_txt)}</td>"
                f"<td>{html_lib.escape(diag_dt)}</td>"
                f"<td class='note'>{html_lib.escape(' · '.join(notes_parts))}</td>"
                "<td class='note'></td>"
                "</tr>"
            )

        date_slash = wdate.strftime("%d/%m/%y")
        html_doc = f"""<!DOCTYPE html>
<html dir="rtl" lang="he">
<head>
<meta charset="utf-8" />
<title>דף המלצות למזריע — {html_lib.escape(comp)} — {wdate.isoformat()}</title>
<style>
  @page {{ size: A4 landscape; margin: 9mm; }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: Arial, Tahoma, sans-serif; color: #000; margin: 0; padding: 12px; background: #fff; }}
  .top {{ display: flex; justify-content: space-between; align-items: center; font-size: 12px; font-weight: bold; }}
  .brand {{ display: flex; align-items: center; gap: 8px; }}
  .brand img {{ width: 42px; height: 42px; border-radius: 10px; }}
  .title-wrap {{ text-align: center; margin: 4px 0 6px; }}
  .title-box {{ display: inline-block; border: 2px solid #1B365D; color: #1B365D; font-size: 19px; font-weight: bold; padding: 4px 36px; border-radius: 6px; }}
  .instr {{ color: #2B4C7E; text-align: center; font-size: 12px; line-height: 1.45; margin-bottom: 8px; font-weight: bold; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 10.5px; table-layout: fixed; }}
  th, td {{ border: 1px solid #000; padding: 4px 3px; text-align: center; overflow-wrap: break-word; }}
  th {{ font-weight: bold; font-size: 9.5px; background: #EFF4FA; color: #1B365D; }}
  td.note {{ text-align: right; }}
  .flag {{ color: #dc2626; font-weight: bold; }}
  .legend-wrap {{ display: flex; justify-content: space-between; margin-top: 10px; font-size: 10px; }}
  .footer {{ display: flex; justify-content: space-between; margin-top: 10px; font-size: 11px; font-weight: bold; align-items: center; border-top: 1px solid #ccc; padding-top: 4px; }}
  .print-btn-bar {{ text-align: left; margin-bottom: 8px; }}
  .print-btn {{ background: #1B365D; color: #fff; border: none; padding: 7px 14px; border-radius: 8px; font-weight: bold; cursor: pointer; font-size: 13px; }}
  @media print {{ .no-print {{ display: none !important; }} body {{ padding: 0; -webkit-print-color-adjust: exact; print-color-adjust: exact; }} }}
</style>
</head>
<body>
  <div class="print-btn-bar no-print">
    <button class="print-btn" onclick="window.print()">🖨️ הדפס דף המלצות</button>
  </div>
  <div class="top">
    <div class="brand">
      <img src="/logo.png?v=4" alt="BakAI-II" />
      <span>משק גורפינקל ({html_lib.escape(farm_id)}) · בקאי 2</span>
    </div>
    <div class="date">{date_slash} · {html_lib.escape(BAKAI_VERSION_DISPLAY)}</div>
  </div>
  <div class="title-wrap"><div class="title-box">דף המלצות למזריע — חברת {html_lib.escape(comp)}</div></div>
  <div class="instr">
    מזריע / רפתן — נא לבצע את ההזרעות לפי ההמלצה הראשית. יש להשתמש בחלופות רק במקרים חריגים.
  </div>
  <table>
    <thead>
      <tr>
        <th style="width:6%">זיהוי פרה</th>
        <th style="width:4%">סימון</th>
        <th style="width:10%">המלצה ראשית</th>
        <th style="width:6%">מס' פר</th>
        <th style="width:11%">חלופה 2 (ז"מ 1)</th>
        <th style="width:11%">חלופה 3</th>
        <th style="width:5%">ימים מהז'</th>
        <th style="width:5%">ימ"ח</th>
        <th style="width:5%">הזרעה #</th>
        <th style="width:7%">קבוצה</th>
        <th style="width:10%">אבחנה אחרונה</th>
        <th style="width:6%">תאריך</th>
        <th style="width:10%">הערה</th>
        <th style="width:9%">שיפוט רפתן</th>
      </tr>
    </thead>
    <tbody>
      {"".join(rows_html) if rows_html else "<tr><td colspan='14'>אין פרות בביקור הפעיל לתאריך זה</td></tr>"}
    </tbody>
  </table>
  <div class="legend-wrap">
    <div>
      510 - אובזינק | 514 - סינכרון | 518 - פרהסינק | 519 - דאבל אובזינק | 533 - Ov 2xPG | 534 - Pre-Ov 2xPG | 535 - Cosync
    </div>
    <div style="color:#dc2626;font-weight:bold;">X סימון יציאה / חריג</div>
  </div>
  <div class="footer">
    <span>BakAI-II ({html_lib.escape(BAKAI_VERSION_DISPLAY)}) · מערכת שידוכים ומזריע</span>
    <span>סה"כ פרות בדף: {len(visit_cows)}</span>
  </div>
</body>
</html>"""
        return HTMLResponse(content=html_doc)
    finally:
        conn.close()


class InsemAliasBody(BaseModel):
    source_name: str
    noa_code: str
    noa_name: str | None = None


@router.get("/noa-mapping")
def get_insem_noa_mapping(farm_id: str, request: Request):
    """Return NOA inseminators (table), farm aliases, Table-808 reasons, and any unmapped outbox names."""
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        cur.execute("""
            SELECT item_code, item_name, COALESCE(is_active, TRUE) AS is_active
            FROM farm_reference_rows
            WHERE table_key = 'inseminators'
            ORDER BY COALESCE(is_active, TRUE) DESC, item_name;
        """)
        noa_inseminators = [dict(r) for r in cur.fetchall() if _clean(r.get("item_code")) and _clean(r.get("item_name"))]

        cur.execute("""
            SELECT source_name, noa_code, noa_name, updated_at
            FROM insem_code_aliases
            WHERE farm_id = %s
            ORDER BY source_name;
        """, (farm_id,))
        aliases = [{**dict(r), "updated_at": r["updated_at"].isoformat() if r.get("updated_at") else None} for r in cur.fetchall()]

        cur.execute("""
            SELECT DISTINCT inseminator_name
            FROM noa_insem_outbox
            WHERE farm_id = %s
              AND status IN ('pending', 'needs_review')
              AND COALESCE(TRIM(inseminator_noa_code), '') = ''
            ORDER BY inseminator_name;
        """, (farm_id,))
        unmapped_names = [r["inseminator_name"] for r in cur.fetchall() if _clean(r.get("inseminator_name"))]

        cur.execute("""
            SELECT item_code, item_name FROM farm_reference_rows
            WHERE table_key = 'insem_reasons'
            ORDER BY item_code::int NULLS LAST, item_name;
        """)
        reasons_808 = [dict(r) for r in cur.fetchall()]

        return {
            "farm_id": farm_id,
            "inseminators": noa_inseminators,
            "aliases": aliases,
            "unmapped_names": unmapped_names,
            "reasons_808": reasons_808,
        }
    finally:
        conn.close()


@router.post("/noa-mapping")
def save_insem_noa_alias(farm_id: str, body: InsemAliasBody, request: Request):
    """Map an inseminator name to a NOA worker code and backfill open outbox/execution rows."""
    require_farm_access(request, farm_id, allow_worker=True)
    src = _clean(body.source_name)
    code = re.sub(r"\D", "", str(body.noa_code or ""))
    if not src or not code:
        raise HTTPException(status_code=400, detail="נדרשים שם מזריע וקוד נעה מספרי תקין")

    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_insem_schema(conn)
        cur = conn.cursor()
        noa_name = _clean(body.noa_name)
        if not noa_name:
            cur.execute(
                "SELECT item_name FROM farm_reference_rows WHERE table_key='inseminators' AND TRIM(item_code)=%s ORDER BY COALESCE(is_active, TRUE) DESC LIMIT 1;",
                (code,),
            )
            rr = cur.fetchone()
            noa_name = rr["item_name"] if rr else src

        cur.execute("""
            INSERT INTO insem_code_aliases (farm_id, source_name, noa_code, noa_name, updated_at)
            VALUES (%s, %s, %s, %s, NOW())
            ON CONFLICT (farm_id, source_name) DO UPDATE SET
                noa_code = EXCLUDED.noa_code,
                noa_name = EXCLUDED.noa_name,
                updated_at = NOW();
        """, (farm_id, src, code, noa_name))

        cur.execute("""
            UPDATE insem_executions
            SET inseminator_noa_code = %s
            WHERE farm_id = %s AND LOWER(TRIM(COALESCE(inseminator_name, ''))) = LOWER(TRIM(%s));
        """, (code, farm_id, src))

        cur.execute("""
            UPDATE noa_insem_outbox
            SET inseminator_noa_code = %s,
                status = CASE
                    WHEN status = 'needs_review' AND COALESCE(error_message, '') LIKE '%%קוד מזריע%%' THEN 'pending'
                    ELSE status
                END,
                error_message = CASE
                    WHEN COALESCE(error_message, '') LIKE '%%קוד מזריע%%' THEN NULL
                    ELSE error_message
                END,
                updated_at = NOW()
            WHERE farm_id = %s AND LOWER(TRIM(COALESCE(inseminator_name, ''))) = LOWER(TRIM(%s));
        """, (code, farm_id, src))
        updated_outbox = cur.rowcount
        ver = _bump(cur, farm_id)
        conn.commit()
        return {"ok": True, "source_name": src, "noa_code": code, "noa_name": noa_name, "updated_outbox": updated_outbox, "version": ver}
    finally:
        conn.close()
