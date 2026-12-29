"""BakAI-II Milk Pregnancy Tests API (/api/farms/{farm_id}/milk-tests/*).

Neon PostgreSQL Single Source of Truth + Milk Board (Moetzet HaHalav) Proxy:
- Live eligibility recommendations computed directly from Neon cattle_master_state + events_ledger.
- PostgreSQL-enforced uniqueness per (farm_id, test_date, test_kind, cow_number).
- Barcode scanning, duplicate-barcode conflict guard, single-dispatch protection.
- Central Milk Board session storage in Neon (works across all phones & browsers) with SMS OTP.
- Existing lab results never overwritten by sync; pending samples only updated.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from psycopg2.extras import Json
from pydantic import BaseModel

from backend.auth import require_farm_access, resolve_farm_db_conn

try:
    IL_TZ = ZoneInfo("Asia/Jerusalem")
except Exception:
    IL_TZ = dt.timezone(dt.timedelta(hours=2))

MILK_BOARD_URL = "https://milk.irgu.net/php/milk/privateAPI.php"
FIRST_TEST_MIN_DAYS = 28
DEFAULT_SECOND_MIN_DAYS = 55
DEFAULT_DRY_MIN_DAYS = 190
FIRST_CATEGORY = "הזרעה 28+ ימים"
SECOND_CATEGORY = "בדיקה חוזרת"
DRY_CATEGORY = "לפני יבוש"
RESULT_LOOKBACK_DAYS = 7
PENDING_RETRY_DAYS = 7

router = APIRouter(prefix="/api/farms/{farm_id}/milk-tests", tags=["milk-tests"])

_SCHEMA_READY = False
_SCHEMA_LOCK = threading.Lock()
_CACHE_LOCK = threading.Lock()
_CACHE: dict[tuple[str, str], tuple[float, Any]] = {}
_SMS_THROTTLE_LOCK = threading.Lock()
_SMS_SENT_AT: dict[str, list[float]] = {}
_COW_SORT_ORDER = "CASE WHEN cow_number ~ '^[0-9]+$' THEN cow_number::bigint ELSE 999999 END, cow_number"


def _today_il() -> dt.date:
    return dt.datetime.now(IL_TZ).date()


def _clean(v: Any) -> str:
    return " ".join(str(v or "").split()).strip()


def _d10(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, dt.datetime):
        return v.date().isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    s = str(v).strip()
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", s)
    if m:
        return m.group(1)
    m2 = re.match(r"^(\d{1,2})[-/](\d{1,2})[-/](\d{4})$", s)
    if m2:
        return f"{m2.group(3)}-{m2.group(2).zfill(2)}-{m2.group(1).zfill(2)}"
    return None


def _iso(v: Any) -> str | None:
    if isinstance(v, dt.datetime):
        return v.isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    return str(v) if v is not None else None


def _norm_id(v: Any) -> str:
    s = str(v or "").strip()
    if s.isdigit():
        return s.lstrip("0") or "0"
    return s


def _invalidate_cache(farm_id: str) -> None:
    with _CACHE_LOCK:
        for k in [k for k in _CACHE if k[0] == farm_id]:
            _CACHE.pop(k, None)


def _bump_version(cur, farm_id: str) -> int:
    _invalidate_cache(farm_id)
    cur.execute(
        """
        INSERT INTO app_state_versions (farm_id, app_key, version, updated_at)
        VALUES (%s, 'milk_tests', 1, NOW())
        ON CONFLICT (farm_id, app_key) DO UPDATE SET
            version = app_state_versions.version + 1,
            updated_at = NOW()
        RETURNING version;
        """,
        (farm_id,),
    )
    return int(cur.fetchone()["version"])


def _ensure_milk_schema(conn) -> None:
    global _SCHEMA_READY
    if _SCHEMA_READY:
        return
    with _SCHEMA_LOCK:
        if _SCHEMA_READY:
            return
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS milk_board_sessions (
                    farm_id VARCHAR(20) PRIMARY KEY,
                    session_token TEXT,
                    cellphone TEXT,
                    board_farm_id TEXT,
                    user_farm_id TEXT,
                    board_farm_name TEXT,
                    link_note TEXT,
                    active BOOLEAN NOT NULL DEFAULT TRUE,
                    connected_at TIMESTAMPTZ,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS milk_summon_criteria (
                    farm_id VARCHAR(20) PRIMARY KEY,
                    first_enabled BOOLEAN NOT NULL DEFAULT TRUE,
                    second_enabled BOOLEAN NOT NULL DEFAULT FALSE,
                    dry_enabled BOOLEAN NOT NULL DEFAULT TRUE,
                    second_min_days INT NOT NULL DEFAULT 55,
                    dry_min_days INT NOT NULL DEFAULT 190,
                    updated_by TEXT,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS milk_sampling_batches (
                    batch_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
                    batch_date DATE NOT NULL,
                    status VARCHAR(32) NOT NULL DEFAULT 'פתוחה',
                    sent_at TIMESTAMPTZ,
                    created_by TEXT,
                    legacy_base44_id TEXT UNIQUE,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    UNIQUE (farm_id, batch_date)
                );

                CREATE TABLE IF NOT EXISTS milk_sample_candidates (
                    candidate_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
                    batch_id UUID REFERENCES milk_sampling_batches(batch_id) ON DELETE CASCADE,
                    test_date DATE NOT NULL,
                    board_test_date DATE,
                    cow_number VARCHAR(32) NOT NULL,
                    test_kind VARCHAR(32) NOT NULL DEFAULT 'pregnancyTest',
                    category TEXT,
                    insemination_date DATE,
                    days_pregnant INT,
                    cow_details TEXT,
                    status VARCHAR(32) NOT NULL DEFAULT 'ממתינה לסריקה',
                    tube_barcode TEXT,
                    scan_time TIMESTAMPTZ,
                    result TEXT,
                    result_date DATE,
                    tester TEXT,
                    barcode_conflict BOOLEAN NOT NULL DEFAULT FALSE,
                    legacy_base44_id TEXT UNIQUE,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    UNIQUE (farm_id, test_date, test_kind, cow_number)
                );

                CREATE TABLE IF NOT EXISTS milk_send_logs (
                    log_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
                    batch_id UUID REFERENCES milk_sampling_batches(batch_id) ON DELETE SET NULL,
                    sent_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    payload_summary TEXT,
                    response_status TEXT,
                    legacy_base44_id TEXT UNIQUE,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS milk_board_test_results (
                    result_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
                    cow_number VARCHAR(32) NOT NULL,
                    test_date DATE NOT NULL,
                    test_kind VARCHAR(32) NOT NULL DEFAULT 'pregnancyTest',
                    result TEXT,
                    result_date DATE,
                    batch_id TEXT,
                    source TEXT DEFAULT 'results',
                    legacy_base44_id TEXT UNIQUE,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    UNIQUE (farm_id, test_date, test_kind, cow_number)
                );

                CREATE INDEX IF NOT EXISTS idx_milk_cand_date ON milk_sample_candidates (farm_id, test_date);
                CREATE INDEX IF NOT EXISTS idx_milk_cand_cow ON milk_sample_candidates (farm_id, cow_number);
                CREATE INDEX IF NOT EXISTS idx_milk_res_cow ON milk_board_test_results (farm_id, cow_number);
                """
            )
        conn.commit()
        _SCHEMA_READY = True


def _milk_board_post(payload: dict[str, Any], timeout: int = 25) -> dict[str, Any]:
    raw_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        MILK_BOARD_URL,
        data=raw_body,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36",
            "Origin": "https://milk.irgu.net",
            "Referer": "https://milk.irgu.net/",
            "Accept-Language": "he-IL,he;q=0.9,en;q=0.8",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            txt = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        err_txt = ""
        try:
            err_txt = e.read().decode("utf-8", errors="replace")[:240]
        except Exception:
            pass
        return {"response": "error", "errorCode": f"http_{e.code}", "errorMsg": f"שגיאת שרת מועצת החלב ({e.code}): {err_txt or e.reason}"}
    except urllib.error.URLError as e:
        return {"response": "error", "errorCode": "network", "errorMsg": f"שגיאת תקשורת מול שרת מועצת החלב: {e.reason}"}
    except Exception as e:
        return {"response": "error", "errorCode": "network", "errorMsg": f"שגיאת תקשורת מול מועצת החלב: {e}"}
    try:
        return json.loads(txt)
    except Exception:
        return {"response": "error", "errorCode": "badResponse", "errorMsg": txt[:300] or "תשובה לא תקינה ממועצת החלב"}


def _get_criteria(cur, farm_id: str) -> dict[str, Any]:
    cur.execute("SELECT * FROM milk_summon_criteria WHERE farm_id = %s;", (farm_id,))
    r = cur.fetchone()
    if not r:
        return {
            "first": True,
            "second": False,
            "dry": True,
            "secondMinDays": DEFAULT_SECOND_MIN_DAYS,
            "dryMinDays": DEFAULT_DRY_MIN_DAYS,
        }
    return {
        "first": bool(r["first_enabled"]),
        "second": bool(r["second_enabled"]),
        "dry": bool(r["dry_enabled"]),
        "secondMinDays": int(r["second_min_days"] or DEFAULT_SECOND_MIN_DAYS),
        "dryMinDays": int(r["dry_min_days"] or DEFAULT_DRY_MIN_DAYS),
    }


def _get_board_status(cur, farm_id: str) -> dict[str, Any]:
    cur.execute(
        """
        SELECT farm_id, (NULLIF(TRIM(COALESCE(session_token,'')), '') IS NOT NULL) AS has_session,
               cellphone, board_farm_id, user_farm_id, board_farm_name, link_note, active, connected_at, updated_at
        FROM milk_board_sessions
        WHERE farm_id = %s;
        """,
        (farm_id,),
    )
    r = cur.fetchone()
    if not r:
        return {
            "connected": False,
            "has_session": False,
            "cellphone": None,
            "board_farm_id": "333" if farm_id == "0320013" else None,
            "user_farm_id": None,
            "board_farm_name": "גורפינקל שגיא-נ" if farm_id == "0320013" else None,
        }
    return {
        "connected": bool(r["has_session"] and r["board_farm_id"]),
        "has_session": bool(r["has_session"]),
        "cellphone": r["cellphone"],
        "board_farm_id": r["board_farm_id"],
        "user_farm_id": r["user_farm_id"],
        "board_farm_name": r["board_farm_name"],
        "link_note": r["link_note"],
        "connected_at": _iso(r["connected_at"]),
    }


def _recalc_batch_status(cur, farm_id: str, batch_id: str) -> None:
    cur.execute(
        """
        SELECT status,
               COUNT(*) AS total,
               COUNT(*) FILTER (WHERE result IS NOT NULL AND TRIM(result) <> '') AS with_result,
               COUNT(*) FILTER (WHERE status = 'נשלחה') AS sent_cnt
        FROM milk_sample_candidates
        WHERE farm_id = %s AND batch_id = %s::uuid
        GROUP BY status;
        """,
        (farm_id, batch_id),
    )
    # Check existing batch status
    cur.execute("SELECT status, sent_at FROM milk_sampling_batches WHERE farm_id = %s AND batch_id = %s::uuid;", (farm_id, batch_id))
    b = cur.fetchone()
    if not b:
        return
    cur.execute(
        """
        SELECT COUNT(*) AS total,
               COUNT(*) FILTER (WHERE result IS NOT NULL AND TRIM(result) <> '') AS res_cnt,
               COUNT(*) FILTER (WHERE status = 'נשלחה') AS sent_cnt
        FROM milk_sample_candidates
        WHERE farm_id = %s AND batch_id = %s::uuid;
        """,
        (farm_id, batch_id),
    )
    agg = cur.fetchone() or {"total": 0, "res_cnt": 0, "sent_cnt": 0}
    total = int(agg["total"] or 0)
    res_cnt = int(agg["res_cnt"] or 0)
    sent_cnt = int(agg["sent_cnt"] or 0)
    if total > 0 and res_cnt >= total:
        new_status = "התקבלו תוצאות"
    elif res_cnt > 0 or sent_cnt > 0 or b.get("sent_at") is not None:
        new_status = "נשלחה למועצה"
    else:
        new_status = "פתוחה"
    if new_status != b["status"]:
        cur.execute(
            "UPDATE milk_sampling_batches SET status = %s, updated_at = NOW() WHERE batch_id = %s::uuid;",
            (new_status, batch_id),
        )


def _enrich_candidates_insem_preg(
    cur, candidates: list[dict[str, Any]], test_date: str
) -> None:
    """Attach live days_since_insem / days_pregnant (up to test_date) from INSEM events and HERD_SNAPSHOT."""
    if not candidates:
        return
    try:
        td = dt.date.fromisoformat(test_date)
    except Exception:
        return
    cows = sorted({str(c.get("cow_number") or "").strip() for c in candidates if str(c.get("cow_number") or "").strip()})
    if not cows:
        return

    latest_insem: dict[str, dt.date] = {}
    latest_snap: dict[str, dict[str, Any]] = {}
    try:
        cur.execute(
            """
            SELECT DISTINCT ON (a.farm_tag)
                a.farm_tag, e.event_date::date AS edate
            FROM events_ledger e
            JOIN animals a ON a.animal_uuid = e.animal_uuid
            WHERE a.farm_tag = ANY(%s)
              AND e.event_category = 'INSEM'
              AND e.event_date::date <= %s::date
              AND e.event_date >= (%s::date - INTERVAL '420 days')
            ORDER BY a.farm_tag, e.event_date DESC;
            """,
            (cows, test_date, test_date),
        )
        for r in cur.fetchall():
            tag = _clean(r.get("farm_tag"))
            if tag and r.get("edate"):
                latest_insem[tag] = r["edate"]
    except Exception:
        pass

    try:
        cur.execute(
            """
            SELECT DISTINCT ON (a.farm_tag)
                a.farm_tag,
                e.event_date::date AS snap_date,
                e.payload->>'group_name' AS group_name,
                NULLIF(e.payload->>'lactation', '')::int AS lactation,
                NULLIF(e.payload->>'days_in_milk', '')::int AS days_in_milk,
                NULLIF(e.payload->>'days_pregnant', '')::int AS days_pregnant,
                NULLIF(e.payload->>'days_since_insemination', '')::int AS days_since_insem
            FROM events_ledger e
            JOIN animals a ON a.animal_uuid = e.animal_uuid
            WHERE a.farm_tag = ANY(%s)
              AND e.event_category = 'HERD_SNAPSHOT'
              AND e.event_date::date <= %s::date
            ORDER BY a.farm_tag, e.event_date DESC;
            """,
            (cows, test_date),
        )
        for r in cur.fetchall():
            tag = _clean(r.get("farm_tag"))
            if tag:
                latest_snap[tag] = dict(r)
    except Exception:
        pass

    for c in candidates:
        cow = str(c.get("cow_number") or "").strip()
        snap = latest_snap.get(cow) or {}
        if not c.get("cow_details") and snap:
            parts = []
            if snap.get("group_name"):
                parts.append(str(snap["group_name"]))
            if snap.get("lactation"):
                parts.append(f"תחלובה {snap['lactation']}")
            if snap.get("days_in_milk") is not None:
                parts.append(f"{snap['days_in_milk']} ימ\"ח")
            if parts:
                c["cow_details"] = " · ".join(parts)

        ai_date: dt.date | None = None
        if c.get("insemination_date"):
            try:
                ai_date = dt.date.fromisoformat(str(c["insemination_date"])[:10])
            except Exception:
                ai_date = None
        if ai_date is None and cow in latest_insem:
            ai_date = latest_insem[cow]
            c["insemination_date"] = ai_date.isoformat()

        days_since_insem: int | None = None
        if ai_date is not None:
            diff = (td - ai_date).days
            if diff >= 0:
                days_since_insem = diff
        elif snap.get("days_since_insem") is not None and snap.get("snap_date"):
            diff = int(snap["days_since_insem"]) + (td - snap["snap_date"]).days
            if diff >= 0:
                days_since_insem = diff
        c["days_since_insem"] = days_since_insem

        if c.get("days_pregnant") is None and snap.get("days_pregnant") and int(snap["days_pregnant"]) > 0 and snap.get("snap_date"):
            sd = snap["snap_date"]
            if ai_date is None or sd >= ai_date:
                dp = int(snap["days_pregnant"]) + (td - sd).days
                if dp > 0:
                    c["days_pregnant"] = dp


def _serialize_candidate(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(r["candidate_id"]),
        "batch_id": str(r["batch_id"]) if r.get("batch_id") else None,
        "test_date": _d10(r.get("test_date")),
        "board_test_date": _d10(r.get("board_test_date")),
        "cow_number": str(r.get("cow_number") or ""),
        "test_kind": r.get("test_kind") or "pregnancyTest",
        "category": r.get("category") or "",
        "insemination_date": _d10(r.get("insemination_date")),
        "days_pregnant": int(r["days_pregnant"]) if r.get("days_pregnant") is not None else None,
        "cow_details": r.get("cow_details") or "",
        "status": r.get("status") or "ממתינה לסריקה",
        "tube_barcode": r.get("tube_barcode") or "",
        "scan_time": _iso(r.get("scan_time")),
        "result": r.get("result") or "",
        "result_date": _d10(r.get("result_date")),
        "tester": r.get("tester") or "",
        "barcode_conflict": bool(r.get("barcode_conflict", False)),
    }


def _extract_preg_check_result(fields: dict[str, Any]) -> str:
    for k in ("אבחנה", "תוצאה", "ממצא", "תאור הארוע"):
        v = _clean(fields.get(k))
        if not v:
            continue
        is_preg_term = ("הריון" in v or "היריון" in v or "ב.ה." in v or "ב.ה " in v)
        if is_preg_term and "חיוב" in v:
            return "חיובי"
        if is_preg_term and "שליל" in v:
            return "שלילי"
        if "הריון תאומים" in v:
            return "חיובי"
    return ""


def _compute_recommendations(
    cur, farm_id: str, test_day: str, criteria: dict[str, Any]
) -> dict[str, Any]:
    """Compute live pregnancy test eligibility from Neon cattle_master_state + events_ledger."""
    td = dt.date.fromisoformat(test_day)

    # 1. Active cows + latest HERD_SNAPSHOT
    cur.execute(
        """
        WITH latest_snap AS (
            SELECT DISTINCT ON (animal_uuid)
                animal_uuid,
                payload->>'group_name' AS group_name,
                NULLIF(payload->>'lactation', '')::int AS lactation,
                NULLIF(payload->>'days_in_milk', '')::int AS days_in_milk,
                NULLIF(payload->>'days_pregnant', '')::int AS days_pregnant,
                NULLIF(payload->>'days_since_insemination', '')::int AS days_since_insem,
                COALESCE((payload->>'breeding_stopped')::boolean, FALSE) AS breeding_stopped,
                event_date::date AS snap_date
            FROM events_ledger
            WHERE event_category = 'HERD_SNAPSHOT'
            ORDER BY animal_uuid, event_date DESC
        )
        SELECT c.animal_uuid, c.farm_tag,
               COALESCE(ls.group_name, c.current_group, '') AS group_name,
               ls.lactation, ls.days_in_milk, ls.days_pregnant, ls.days_since_insem,
               ls.snap_date, COALESCE(ls.breeding_stopped, FALSE) AS breeding_stopped
        FROM cattle_master_state c
        LEFT JOIN latest_snap ls ON ls.animal_uuid = c.animal_uuid
        WHERE c.herd_status = 'ACTIVE'
          AND NULLIF(TRIM(c.farm_tag), '') IS NOT NULL;
        """
    )
    herd_rows = [dict(r) for r in cur.fetchall()]
    if not herd_rows:
        return {"ok": True, "matches": [], "empty_herd": True, "source_count": 0}

    # 2. Verified INSEM, CALVING, ABORTION, PREG_CHECK, DIAG_TREAT from events_ledger up to test_day
    cur.execute(
        """
        SELECT a.farm_tag, e.event_category, e.event_date::date AS edate, e.payload
        FROM events_ledger e
        JOIN animals a ON a.animal_uuid = e.animal_uuid
        WHERE e.event_date::date <= %s::date
          AND e.event_category IN ('INSEM', 'CALVING', 'ABORTION', 'PREG_CHECK', 'VET_VISIT_DETAIL', 'DIAG_TREAT')
          AND e.event_date >= (%s::date - INTERVAL '420 days')
        ORDER BY e.event_date DESC;
        """,
        (test_day, test_day),
    )
    latest_insem: dict[str, dt.date] = {}
    latest_insem_preg: dict[str, tuple[dt.date, str]] = {}
    latest_calving: dict[str, dt.date] = {}
    latest_abortion: dict[str, dt.date] = {}
    latest_vet_preg: dict[str, tuple[dt.date, str]] = {}

    for ev in cur.fetchall():
        cow = _clean(ev.get("farm_tag"))
        ed = ev["edate"]
        cat = ev["event_category"]
        if not cow or not ed:
            continue
        fields = (ev.get("payload") or {}).get("fields") or {}
        if cat == "INSEM":
            if cow not in latest_insem or ed > latest_insem[cow]:
                latest_insem[cow] = ed
            pf = _clean(fields.get("בד הריון"))
            if pf in ("+", "-"):
                if cow not in latest_insem_preg or ed >= latest_insem_preg[cow][0]:
                    latest_insem_preg[cow] = (ed, pf)
        elif cat == "CALVING":
            if cow not in latest_calving or ed > latest_calving[cow]:
                latest_calving[cow] = ed
        elif cat == "ABORTION":
            if cow not in latest_abortion or ed > latest_abortion[cow]:
                latest_abortion[cow] = ed
        elif cat in ("PREG_CHECK", "VET_VISIT_DETAIL", "DIAG_TREAT"):
            res_txt = _extract_preg_check_result(fields)
            if res_txt and (cow not in latest_vet_preg or ed > latest_vet_preg[cow][0]):
                latest_vet_preg[cow] = (ed, res_txt)

    # 3. Prior milk tests & results from Neon tables
    cur.execute(
        """
        SELECT cow_number, test_date, category, result, result_date, status
        FROM milk_sample_candidates
        WHERE farm_id = %s AND test_kind = 'pregnancyTest';
        """,
        (farm_id,),
    )
    cand_rows = [dict(r) for r in cur.fetchall()]

    cur.execute(
        """
        SELECT cow_number, test_date, result, result_date
        FROM milk_board_test_results
        WHERE farm_id = %s AND test_kind = 'pregnancyTest';
        """,
        (farm_id,),
    )
    board_res_rows = [dict(r) for r in cur.fetchall()]

    existing_today: set[str] = set()
    prior_by_cow: dict[str, dict[str, dt.date]] = {}
    positive_milk_by_cow: dict[str, dt.date] = {}
    last_milk_by_cow: dict[str, tuple[dt.date, str]] = {}

    for r in cand_rows:
        cow = _clean(r.get("cow_number"))
        tdate = r.get("test_date")
        if not cow or not tdate:
            continue
        if tdate.isoformat() == test_day:
            existing_today.add(cow)
            continue
        if tdate > td:
            continue
        res_str = str(r.get("result") or "")
        # Suppress re-adding a cow already scheduled in an earlier recent batch (< PENDING_RETRY_DAYS)
        # while still waiting; once >= PENDING_RETRY_DAYS pass with no result, let her be eligible again.
        if not res_str.strip() and (td - tdate).days >= PENDING_RETRY_DAYS:
            continue
        p = prior_by_cow.setdefault(cow, {})
        cat = r.get("category") or ""
        if cat == FIRST_CATEGORY and ("first" not in p or tdate > p["first"]):
            p["first"] = tdate
        if cat == SECOND_CATEGORY and ("second" not in p or tdate > p["second"]):
            p["second"] = tdate
        if cat == DRY_CATEGORY and ("dry" not in p or tdate > p["dry"]):
            p["dry"] = tdate
        if cow not in last_milk_by_cow or tdate > last_milk_by_cow[cow][0]:
            last_milk_by_cow[cow] = (tdate, res_str)
        if "חיוב" in res_str and "שליל" not in res_str:
            rd = r.get("result_date") or tdate
            if cow not in positive_milk_by_cow or rd > positive_milk_by_cow[cow]:
                positive_milk_by_cow[cow] = rd

    for br in board_res_rows:
        cow = _clean(br.get("cow_number"))
        tdate = br.get("test_date")
        res_str = str(br.get("result") or "")
        if not cow or not tdate or tdate > td:
            continue
        if cow not in last_milk_by_cow or tdate > last_milk_by_cow[cow][0]:
            last_milk_by_cow[cow] = (tdate, res_str)
        if "חיוב" in res_str and "שליל" not in res_str:
            rd = br.get("result_date") or tdate
            if cow not in positive_milk_by_cow or rd > positive_milk_by_cow[cow]:
                positive_milk_by_cow[cow] = rd

    first_on = criteria.get("first", True) is not False
    second_on = criteria.get("second", False) is True
    dry_on = criteria.get("dry", True) is not False
    second_min = int(criteria.get("secondMinDays") or DEFAULT_SECOND_MIN_DAYS)
    dry_min = int(criteria.get("dryMinDays") or DEFAULT_DRY_MIN_DAYS)

    matches: list[dict[str, Any]] = []
    for h in herd_rows:
        cow = _clean(h.get("farm_tag"))
        grp = _clean(h.get("group_name"))
        if not cow or cow in existing_today:
            continue
        # Only milking pens ("חולבות ...") are sampled for milk tests
        if not grp.startswith("חולבות"):
            continue

        calving = latest_calving.get(cow)
        abortion = latest_abortion.get(cow)
        ai = latest_insem.get(cow)
        if calving and ai and ai <= calving:
            ai = None
        if abortion and ai and ai < abortion:
            ai = None

        cow_info = f"{grp}" + (f" · תחלובה {h['lactation']}" if h.get("lactation") else "") + (f" · {h['days_in_milk']} ימ\"ח" if h.get("days_in_milk") is not None else "")

        vet_dt, vet_res = latest_vet_preg.get(cow, (None, ""))
        milk_dt, milk_res = last_milk_by_cow.get(cow, (None, ""))
        pos_milk_dt = positive_milk_by_cow.get(cow)

        # Positive pregnancy status check after AI / calving / abortion
        is_current = lambda d: bool(d and d <= td and (not calving or d > calving) and (not abortion or d >= abortion))
        pos_dates = []
        if is_current(pos_milk_dt) and (not ai or pos_milk_dt > ai):
            pos_dates.append(pos_milk_dt)
        if is_current(vet_dt) and "חיוב" in vet_res and (not ai or vet_dt > ai):
            pos_dates.append(vet_dt)

        days_preg_snap = h.get("days_pregnant")
        snap_dt = h.get("snap_date")
        preg_start_est = None
        if days_preg_snap and int(days_preg_snap) > 0 and snap_dt:
            est = snap_dt - dt.timedelta(days=int(days_preg_snap))
            if is_current(est):
                preg_start_est = est

        insem_pf = ""
        if ai and cow in latest_insem_preg and latest_insem_preg[cow][0] == ai:
            insem_pf = latest_insem_preg[cow][1]

        known_pregnant = bool(pos_dates) or bool(preg_start_est) or (insem_pf == "+")

        prior = prior_by_cow.get(cow, {})
        # 1) First & Second pregnancy check rules
        matched_entry = None
        if ai:
            days_ai = (td - ai).days
            if days_ai >= 0:
                tested_since_ai = bool(
                    (milk_dt and milk_dt > ai)
                    or (vet_dt and vet_dt > ai and "שליל" in vet_res)
                    or (insem_pf == "-")
                )
                done_first = bool(prior.get("first") and prior["first"] > ai)
                done_second = bool(prior.get("second") and prior["second"] > ai)
                reasons = []
                cat = ""
                if first_on and not known_pregnant and not tested_since_ai and days_ai >= FIRST_TEST_MIN_DAYS and not done_first:
                    reasons.append(f"בדיקה ראשונה — הזרעה לפני {days_ai} ימים")
                    cat = FIRST_CATEGORY
                if second_on and not known_pregnant and not tested_since_ai and days_ai >= second_min and not done_second:
                    reasons.append(f"בדיקה שנייה — הזרעה לפני {days_ai} ימים")
                    cat = cat or SECOND_CATEGORY
                if reasons:
                    matched_entry = {
                        "cow_number": cow,
                        "category": cat,
                        "insemination_date": ai.isoformat(),
                        "days": days_ai,
                        "cow_details": cow_info,
                        "reasons": reasons,
                    }

        # 2) Pre-dry check rule (>= dryMinDays pregnant, not yet pre-dry tested since calving)
        if not matched_entry and dry_on and known_pregnant:
            basis = preg_start_est or (max(pos_dates) if pos_dates else None)
            if basis:
                days_preg = (td - basis).days
                done_dry_noa = bool(
                    preg_start_est
                    and any(d < td and (d - preg_start_est).days >= dry_min for d in pos_dates)
                )
                done_dry = done_dry_noa or bool(
                    prior.get("dry") and prior["dry"] < td and (not calving or prior["dry"] > calving)
                )
                if days_preg >= dry_min and not done_dry:
                    matched_entry = {
                        "cow_number": cow,
                        "category": DRY_CATEGORY,
                        "insemination_date": ai.isoformat() if ai else "",
                        "days": days_preg,
                        "cow_details": cow_info,
                        "reasons": [f"לפני יבוש: {days_preg} ימי הריון"],
                    }

        if matched_entry:
            matches.append(matched_entry)

    matches.sort(key=lambda m: (int(m["cow_number"]) if m["cow_number"].isdigit() else 999999, m["cow_number"]))
    return {"ok": True, "matches": matches, "empty_herd": False, "source_count": len(latest_insem)}


def _normalize_board_samples(data: Any) -> list[dict[str, Any]]:
    for src in [data, data.get("data") if isinstance(data, dict) else None]:
        if isinstance(src, list):
            return [x for x in src if isinstance(x, dict)]
        if isinstance(src, dict):
            for k in ("samples", "farmSamples", "resultSamples"):
                if isinstance(src.get(k), list):
                    return [x for x in src[k] if isinstance(x, dict)]
    return []


def _pick_field(sample: dict[str, Any], *names: str) -> str:
    norm_targets = [n.replace("_", "").lower() for n in names]
    for tgt in norm_targets:
        for fk, fv in sample.items():
            if fk.replace("_", "").lower() == tgt and fv is not None and str(fv).strip() != "":
                return str(fv).strip()
    return ""


def _sync_results_from_board(cur, farm_id: str, from_iso: str, to_iso: str) -> dict[str, Any]:
    """Fetch results from Milk Board API & match ONLY pending samples (never overwrite received results)."""
    cur.execute(
        "SELECT session_token, board_farm_id, user_farm_id FROM milk_board_sessions WHERE farm_id = %s;",
        (farm_id,),
    )
    sess_row = cur.fetchone()
    if not sess_row or not _clean(sess_row.get("session_token")) or not _clean(sess_row.get("board_farm_id")):
        return {"synced": False, "reason": "not_connected", "updated": 0}

    f_dt = dt.date.fromisoformat(from_iso)
    t_dt = dt.date.fromisoformat(to_iso)
    res_data = _milk_board_post(
        {
            "action": "getFarmSamples",
            "session": sess_row["session_token"],
            "farmId": sess_row["board_farm_id"],
            "userFarmId": sess_row["user_farm_id"] or sess_row["board_farm_id"],
            "fromDate": f_dt.strftime("%d-%m-%Y"),
            "toDate": t_dt.strftime("%d-%m-%Y"),
        }
    )
    if res_data.get("response") != "success":
        err = res_data.get("errorMsg") or "שגיאה במשיכת תוצאות ממועצת החלב"
        if res_data.get("errorCode") not in ("network", "badResponse") and any(
            k in str(err) for k in ("חיבור", "התחבר", "session", "סשן", "אסימון", "פג")
        ):
            cur.execute("UPDATE milk_board_sessions SET session_token = '', updated_at = NOW() WHERE farm_id = %s;", (farm_id,))
            _invalidate_cache(farm_id)
        return {"synced": False, "reason": err, "updated": 0, "board_response": res_data}

    samples = _normalize_board_samples(res_data)
    parsed = []
    for s in samples:
        barcode = _norm_id(_pick_field(s, "barcodeNumber", "barcode", "tubeBarcode", "barcodeNum", "tubeNumber"))
        cow = _norm_id(_pick_field(s, "cowNumber", "cowNo"))
        s_day = _d10(_pick_field(s, "testDate", "date")) or _d10(_pick_field(s, "resultDate", "resultDateIso"))
        res_txt = _pick_field(s, "statusText", "resultText", "result")
        tester = _pick_field(s, "testerName", "testerFullName", "tester")
        r_date = _d10(_pick_field(s, "resultDate", "resultDateIso")) or s_day
        tk = _pick_field(s, "testKind") or "pregnancyTest"
        parsed.append({
            "barcode": barcode,
            "cow": cow,
            "sample_day": s_day,
            "result": res_txt,
            "tester": tester,
            "result_date": r_date,
            "test_kind": tk,
        })
        if cow and r_date and res_txt:
            cur.execute(
                """
                INSERT INTO milk_board_test_results (
                    farm_id, cow_number, test_date, test_kind, result, result_date, source
                ) VALUES (%s, %s, %s::date, %s, %s, %s::date, 'results')
                ON CONFLICT (farm_id, test_date, test_kind, cow_number) DO UPDATE SET
                    result = COALESCE(NULLIF(milk_board_test_results.result, ''), EXCLUDED.result),
                    result_date = COALESCE(milk_board_test_results.result_date, EXCLUDED.result_date),
                    updated_at = NOW();
                """,
                (farm_id, cow, s_day or r_date, tk, res_txt, r_date),
            )

    by_barcode = {}
    by_cow = {}
    for p in sorted(parsed, key=lambda x: x["result_date"] or x["sample_day"] or "", reverse=True):
        if p["barcode"] and p["barcode"] not in by_barcode:
            by_barcode[p["barcode"]] = p
        if p["cow"] and p["cow"] not in by_cow:
            by_cow[p["cow"]] = p

    # Update ONLY candidates missing a result right now (never overwrite existing results!)
    cur.execute(
        """
        SELECT candidate_id::text AS id, batch_id::text AS batch_id, cow_number, test_date, tube_barcode, result, board_test_date
        FROM milk_sample_candidates
        WHERE farm_id = %s
          AND test_date BETWEEN %s::date AND %s::date
          AND COALESCE(TRIM(result), '') = '';
        """,
        (farm_id, from_iso, to_iso),
    )
    updated = 0
    touched_batches = set()
    for c in cur.fetchall():
        bc = _norm_id(c.get("tube_barcode"))
        cw = _norm_id(c.get("cow_number"))
        td_iso = _d10(c.get("test_date"))
        hit = by_barcode.get(bc) if bc else None
        if not hit and cw in by_cow:
            cand_hit = by_cow[cw]
            hday = cand_hit.get("result_date") or cand_hit.get("sample_day")
            if td_iso and hday:
                earliest = (dt.date.fromisoformat(td_iso) - dt.timedelta(days=RESULT_LOOKBACK_DAYS)).isoformat()
                if hday >= earliest:
                    hit = cand_hit
            else:
                hit = cand_hit
        if not hit:
            continue

        new_res = hit["result"]
        new_bdate = hit["sample_day"] if (bc and hit["barcode"] == bc) else None
        if new_res:
            cur.execute(
                """
                UPDATE milk_sample_candidates
                SET result = %s,
                    result_date = %s::date,
                    tester = NULLIF(%s, ''),
                    board_test_date = COALESCE(%s::date, board_test_date),
                    status = 'התקבלו תוצאות',
                    updated_at = NOW()
                WHERE candidate_id = %s::uuid
                  AND COALESCE(TRIM(result), '') = '';
                """,
                (new_res, hit["result_date"] or td_iso, hit["tester"], new_bdate, c["id"]),
            )
            if cur.rowcount:
                updated += 1
                if c.get("batch_id"):
                    touched_batches.add(c["batch_id"])
                # Record Milk Board result in events_ledger for unified cow card visibility
                cur.execute("SELECT animal_uuid FROM animals WHERE farm_tag = %s ORDER BY updated_at DESC LIMIT 1;", (cw,))
                ar = cur.fetchone()
                if ar:
                    ev_payload = {
                        "event_type": "בדיקת הריון בחלב",
                        "fields": {
                            "תאריך בדיקה": td_iso,
                            "אבחנה": new_res,
                            "סוג בדיקה": "היריון בחלב",
                            "ברקוד": bc,
                            "בודק": hit["tester"],
                        },
                        "source_app": "BakAI-II Milk Tests",
                    }
                    cur.execute(
                        """
                        INSERT INTO events_ledger (animal_uuid, event_category, event_date, source_system, payload)
                        SELECT %s, 'PREG_CHECK', %s::timestamptz, 'MILK_BOARD', %s
                        WHERE NOT EXISTS (
                            SELECT 1 FROM events_ledger
                            WHERE animal_uuid = %s AND source_system = 'MILK_BOARD'
                              AND payload->'fields'->>'תאריך בדיקה' = %s
                        );
                        """,
                        (ar["animal_uuid"], f"{hit['result_date'] or td_iso}T12:00:00Z", Json(ev_payload), ar["animal_uuid"], td_iso),
                    )
        elif new_bdate and not c.get("board_test_date"):
            cur.execute(
                "UPDATE milk_sample_candidates SET board_test_date = %s::date, updated_at = NOW() WHERE candidate_id = %s::uuid;",
                (new_bdate, c["id"]),
            )

    for bid in touched_batches:
        _recalc_batch_status(cur, farm_id, bid)

    if updated > 0:
        _bump_version(cur, farm_id)
    return {"synced": True, "samples_count": len(samples), "updated": updated}


# =========================================================================
# Read / Bootstrap Endpoints
# =========================================================================

@router.get("/state-version")
def milk_state_version(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_milk_schema(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT version, updated_at FROM app_state_versions WHERE farm_id=%s AND app_key='milk_tests';", (farm_id,))
            r = cur.fetchone()
            return {
                "farm_id": farm_id,
                "version": int(r["version"]) if r else 1,
                "updated_at": _iso(r["updated_at"]) if r else None,
            }
    finally:
        conn.close()


@router.get("/home-overview")
def milk_home_overview(farm_id: str, request: Request, fresh: bool = False):
    """Fast unified Home bootstrap: batches + summary counts + criteria + board connection + recent results."""
    sess = require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    if not fresh:
        with _CACHE_LOCK:
            hit = _CACHE.get((farm_id, "home"))
            if hit and (time.monotonic() - hit[0]) < 15.0:
                res = dict(hit[1])
                res["user_role"] = sess.get("role")
                return res

    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_milk_schema(conn)
        cur = conn.cursor()
        cur.execute("SELECT version FROM app_state_versions WHERE farm_id=%s AND app_key='milk_tests';", (farm_id,))
        vr = cur.fetchone()
        ver = int(vr["version"]) if vr else 1

        cur.execute(
            """
            SELECT b.batch_id::text AS id, b.batch_date, b.status, b.sent_at, b.created_at,
                   COUNT(c.candidate_id) AS total_cows,
                   COUNT(c.candidate_id) FILTER (WHERE NULLIF(TRIM(COALESCE(c.tube_barcode,'')), '') IS NOT NULL) AS scanned_cows,
                   COUNT(c.candidate_id) FILTER (WHERE c.status = 'נשלחה') AS sent_cows,
                   COUNT(c.candidate_id) FILTER (WHERE NULLIF(TRIM(COALESCE(c.result,'')), '') IS NOT NULL) AS result_cows,
                   COUNT(c.candidate_id) FILTER (WHERE c.result LIKE '%%חיוב%%' AND c.result NOT LIKE '%%שליל%%') AS positive_cows,
                   COUNT(c.candidate_id) FILTER (WHERE c.result LIKE '%%שליל%%') AS negative_cows
            FROM milk_sampling_batches b
            LEFT JOIN milk_sample_candidates c ON c.batch_id = b.batch_id
            WHERE b.farm_id = %s
            GROUP BY b.batch_id
            ORDER BY b.batch_date DESC
            LIMIT 40;
            """,
            (farm_id,),
        )
        batches = []
        for r in cur.fetchall():
            d = dict(r)
            d["batch_date"] = _d10(d.get("batch_date"))
            d["sent_at"] = _iso(d.get("sent_at"))
            d["created_at"] = _iso(d.get("created_at"))
            batches.append(d)

        # Unbatched / orphan results summary (from milk_board_test_results without candidate on same date)
        cur.execute(
            """
            SELECT r.cow_number, r.test_date, r.result, r.result_date
            FROM milk_board_test_results r
            WHERE r.farm_id = %s
              AND r.test_kind = 'pregnancyTest'
              AND NOT EXISTS (
                  SELECT 1 FROM milk_sample_candidates c
                  WHERE c.farm_id = r.farm_id AND c.test_date = r.test_date AND c.cow_number = r.cow_number
              )
            ORDER BY r.test_date DESC, r.cow_number
            LIMIT 80;
            """,
            (farm_id,),
        )
        orphans = [
            {
                "cow_number": x["cow_number"],
                "test_date": _d10(x["test_date"]),
                "result": x["result"],
                "result_date": _d10(x["result_date"]),
            }
            for x in cur.fetchall()
        ]

        # Recent test results per cow for quick lookup / search
        cur.execute(
            """
            SELECT cow_number, test_date, result, status, category, tube_barcode
            FROM milk_sample_candidates
            WHERE farm_id = %s AND test_kind = 'pregnancyTest'
            ORDER BY test_date DESC, cow_number
            LIMIT 250;
            """,
            (farm_id,),
        )
        recent_samples = [
            {
                "cow_number": x["cow_number"],
                "test_date": _d10(x["test_date"]),
                "result": x["result"] or "",
                "status": x["status"] or "",
                "category": x["category"] or "",
                "tube_barcode": x["tube_barcode"] or "",
            }
            for x in cur.fetchall()
        ]

        criteria = _get_criteria(cur, farm_id)
        board = _get_board_status(cur, farm_id)
        res_obj = {
            "farm_id": farm_id,
            "today": _today_il().isoformat(),
            "version": ver,
            "batches": batches,
            "orphans": orphans,
            "recent_samples": recent_samples,
            "criteria": criteria,
            "board": board,
            "user_role": sess.get("role"),
        }
        with _CACHE_LOCK:
            _CACHE[(farm_id, "home")] = (time.monotonic(), res_obj)
        return res_obj
    finally:
        conn.close()


@router.get("/day/{test_date}")
def milk_day_detail(farm_id: str, test_date: str, request: Request, sync_board: bool = False):
    """Get batch + candidates + barcode conflicts + send logs for one test day."""
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    tdate = _d10(test_date)
    if not tdate:
        raise HTTPException(status_code=400, detail="תאריך בדיקה לא תקין")

    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_milk_schema(conn)
        cur = conn.cursor()

        sync_info = None
        if sync_board:
            cur.execute(
                """
                SELECT 1
                FROM milk_sample_candidates c
                LEFT JOIN milk_sampling_batches b ON b.batch_id = c.batch_id
                WHERE c.farm_id = %s AND c.test_date = %s::date
                  AND c.test_date < %s::date
                  AND COALESCE(TRIM(c.result), '') = ''
                  AND (c.status = 'נשלחה' OR b.sent_at IS NOT NULL OR b.status = 'נשלחה למועצה');
                """,
                (farm_id, tdate, _today_il()),
            )
            if cur.fetchone():
                from_dt = (dt.date.fromisoformat(tdate) - dt.timedelta(days=5)).isoformat()
                to_dt = (dt.date.fromisoformat(tdate) + dt.timedelta(days=5)).isoformat()
                sync_info = _sync_results_from_board(cur, farm_id, from_dt, to_dt)
                if sync_info.get("updated"):
                    conn.commit()

        cur.execute(
            """
            SELECT batch_id::text AS id, batch_date, status, sent_at, created_at
            FROM milk_sampling_batches
            WHERE farm_id = %s AND batch_date = %s::date
            LIMIT 1;
            """,
            (farm_id, tdate),
        )
        brow = cur.fetchone()
        batch = None
        if brow:
            batch = {
                "id": brow["id"],
                "batch_date": _d10(brow["batch_date"]),
                "status": brow["status"],
                "sent_at": _iso(brow["sent_at"]),
                "created_at": _iso(brow["created_at"]),
            }

        cur.execute(
            f"""
            SELECT * FROM milk_sample_candidates
            WHERE farm_id = %s AND test_date = %s::date AND test_kind = 'pregnancyTest'
            ORDER BY {_COW_SORT_ORDER};
            """,
            (farm_id, tdate),
        )
        candidates = [_serialize_candidate(dict(r)) for r in cur.fetchall()]
        _enrich_candidates_insem_preg(cur, candidates, tdate)

        # Detect duplicate barcode conflicts across non-empty barcodes
        bc_map: dict[str, list[str]] = {}
        for c in candidates:
            bc = _norm_id(c.get("tube_barcode"))
            if bc:
                bc_map.setdefault(bc, []).append(c["cow_number"])
        duplicate_barcodes = {bc: cows for bc, cows in bc_map.items() if len(cows) > 1}

        send_logs = []
        if batch:
            cur.execute(
                """
                SELECT log_id::text AS id, sent_at, payload_summary, response_status
                FROM milk_send_logs
                WHERE farm_id = %s AND batch_id = %s::uuid
                ORDER BY sent_at DESC;
                """,
                (farm_id, batch["id"]),
            )
            send_logs = [
                {
                    "id": x["id"],
                    "sent_at": _iso(x["sent_at"]),
                    "payload_summary": x["payload_summary"],
                    "response_status": x["response_status"],
                }
                for x in cur.fetchall()
            ]

        return {
            "farm_id": farm_id,
            "test_date": tdate,
            "batch": batch,
            "candidates": candidates,
            "duplicate_barcodes": duplicate_barcodes,
            "send_logs": send_logs,
            "board": _get_board_status(cur, farm_id),
            "sync_info": sync_info,
        }
    finally:
        conn.close()


@router.get("/recommendations")
def preview_recommendations(farm_id: str, test_date: str, request: Request):
    """Compute eligible cows live from Neon cattle_master_state + events_ledger."""
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    tdate = _d10(test_date)
    if not tdate:
        raise HTTPException(status_code=400, detail="תאריך בדיקה לא תקין")
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_milk_schema(conn)
        cur = conn.cursor()
        criteria = _get_criteria(cur, farm_id)
        return {
            "farm_id": farm_id,
            "test_date": tdate,
            "criteria": criteria,
            **_compute_recommendations(cur, farm_id, tdate, criteria),
        }
    finally:
        conn.close()


# =========================================================================
# Batch, Candidate & Scanning Mutations
# =========================================================================

class BatchBody(BaseModel):
    batch_date: str | None = None


@router.post("/batches")
def ensure_batch(farm_id: str, body: BatchBody, request: Request):
    sess = require_farm_access(request, farm_id, allow_worker=True, allow_viewer=False)
    bdate = _d10(body.batch_date) or _today_il().isoformat()
    actor = sess.get("label") or "רפתן"
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_milk_schema(conn)
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO milk_sampling_batches (farm_id, batch_date, status, created_by)
            VALUES (%s, %s::date, 'פתוחה', %s)
            ON CONFLICT (farm_id, batch_date) DO UPDATE SET updated_at = NOW()
            RETURNING batch_id::text AS id, batch_date, status, sent_at;
            """,
            (farm_id, bdate, actor),
        )
        r = cur.fetchone()
        ver = _bump_version(cur, farm_id)
        conn.commit()
        return {
            "ok": True,
            "batch": {
                "id": r["id"],
                "batch_date": _d10(r["batch_date"]),
                "status": r["status"],
                "sent_at": _iso(r["sent_at"]),
            },
            "version": ver,
        }
    finally:
        conn.close()


@router.delete("/batches/{test_date}")
def delete_batch(farm_id: str, test_date: str, request: Request):
    require_farm_access(request, farm_id, allow_worker=False, allow_viewer=False)
    tdate = _d10(test_date)
    if not tdate:
        raise HTTPException(status_code=400, detail="תאריך לא תקין")
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_milk_schema(conn)
        cur = conn.cursor()
        cur.execute("SELECT batch_id::text AS id, status FROM milk_sampling_batches WHERE farm_id=%s AND batch_date=%s::date;", (farm_id, tdate))
        b = cur.fetchone()
        if not b:
            raise HTTPException(status_code=404, detail="אצווה לא נמצאה")
        if b["status"] in ("נשלחה למועצה", "התקבלו תוצאות"):
            raise HTTPException(status_code=400, detail="לא ניתן למחוק יום שכבר נשלח למועצת החלב")
        cur.execute("DELETE FROM milk_sampling_batches WHERE batch_id = %s::uuid;", (b["id"],))
        ver = _bump_version(cur, farm_id)
        conn.commit()
        return {"ok": True, "version": ver}
    finally:
        conn.close()


class AddCandidatesItem(BaseModel):
    cow_number: str
    category: str | None = "ידני"
    insemination_date: str | None = None
    days_pregnant: int | None = None
    cow_details: str | None = None


class AddCandidatesBody(BaseModel):
    test_date: str
    items: list[AddCandidatesItem]


@router.post("/candidates")
def add_candidates(farm_id: str, body: AddCandidatesBody, request: Request):
    sess = require_farm_access(request, farm_id, allow_worker=True, allow_viewer=False)
    tdate = _d10(body.test_date)
    if not tdate:
        raise HTTPException(status_code=400, detail="תאריך בדיקה לא תקין")
    actor = sess.get("label") or "רפתן"
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_milk_schema(conn)
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO milk_sampling_batches (farm_id, batch_date, status, created_by)
            VALUES (%s, %s::date, 'פתוחה', %s)
            ON CONFLICT (farm_id, batch_date) DO UPDATE SET updated_at = NOW()
            RETURNING batch_id::text AS id, status, sent_at;
            """,
            (farm_id, tdate, actor),
        )
        brow = cur.fetchone()
        if brow["status"] == "נשלחה למועצה" or brow.get("sent_at") is not None:
            raise HTTPException(status_code=400, detail="היום כבר נשלח למועצת החלב — לא ניתן להוסיף פרות")

        added = 0
        for item in body.items:
            cow = _clean(item.cow_number)
            if not cow:
                continue
            ins_dt = _d10(item.insemination_date)
            details = _clean(item.cow_details)
            if not details or not ins_dt:
                cur.execute(
                    """
                    SELECT c.current_group, e.event_date::date AS ai_date
                    FROM cattle_master_state c
                    LEFT JOIN LATERAL (
                        SELECT event_date FROM events_ledger
                        WHERE animal_uuid = c.animal_uuid AND event_category = 'INSEM'
                        ORDER BY event_date DESC LIMIT 1
                    ) e ON TRUE
                    WHERE c.farm_tag = %s LIMIT 1;
                    """,
                    (cow,),
                )
                cr = cur.fetchone()
                if cr:
                    if not details and cr.get("current_group"):
                        details = str(cr["current_group"])
                    if not ins_dt and cr.get("ai_date"):
                        ins_dt = _d10(cr["ai_date"])

            cur.execute(
                """
                INSERT INTO milk_sample_candidates (
                    farm_id, batch_id, test_date, cow_number, test_kind,
                    category, insemination_date, days_pregnant, cow_details, status
                ) VALUES (%s, %s::uuid, %s::date, %s, 'pregnancyTest', %s, %s::date, %s, NULLIF(%s,''), 'ממתינה לסריקה')
                ON CONFLICT (farm_id, test_date, test_kind, cow_number) DO NOTHING;
                """,
                (farm_id, brow["id"], tdate, cow, _clean(item.category) or "ידני", ins_dt, item.days_pregnant, details),
            )
            added += cur.rowcount

        ver = _bump_version(cur, farm_id)
        conn.commit()
        return {"ok": True, "added": added, "version": ver}
    finally:
        conn.close()


class ScanBody(BaseModel):
    tube_barcode: str
    force: bool = False
    confirm_replace: bool = False


@router.post("/candidates/{candidate_id}/scan")
def assign_barcode(farm_id: str, candidate_id: str, body: ScanBody, request: Request):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=False)
    bc = _clean(body.tube_barcode)
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_milk_schema(conn)
        cur = conn.cursor()
        cur.execute(
            "SELECT candidate_id::text AS id, test_date, cow_number, tube_barcode, status, result FROM milk_sample_candidates WHERE farm_id=%s AND candidate_id=%s::uuid;",
            (farm_id, candidate_id),
        )
        cand = cur.fetchone()
        if not cand:
            raise HTTPException(status_code=404, detail="מועמדת לא נמצאה")
        if (cand.get("result") or cand.get("status") in ("נשלחה", "התקבלו תוצאות")) and not body.force:
            raise HTTPException(status_code=409, detail="פרה זו כבר נשלחה או התקבלה תוצאה. נדרש אישור מפורש.")

        if not bc:
            # Clear tube assignment (and clear conflict flag if a single remaining cow held the old barcode)
            cur.execute(
                """
                UPDATE milk_sample_candidates
                SET tube_barcode = NULL, scan_time = NULL, barcode_conflict = FALSE,
                    status = CASE WHEN status IN ('נשלחה', 'התקבלו תוצאות') THEN status ELSE 'ממתינה לסריקה' END,
                    updated_at = NOW()
                WHERE candidate_id = %s::uuid
                RETURNING tube_barcode;
                """,
                (candidate_id,),
            )
            cur.execute(
                """
                UPDATE milk_sample_candidates m
                SET barcode_conflict = FALSE, updated_at = NOW()
                WHERE m.farm_id = %s AND m.test_date = %s AND m.barcode_conflict = TRUE
                  AND (
                      SELECT COUNT(*) FROM milk_sample_candidates m2
                      WHERE m2.farm_id = m.farm_id AND m2.test_date = m.test_date
                        AND LTRIM(COALESCE(m2.tube_barcode,''), '0') = LTRIM(COALESCE(m.tube_barcode,''), '0')
                  ) <= 1;
                """,
                (farm_id, cand["test_date"]),
            )
            ver = _bump_version(cur, farm_id)
            conn.commit()
            return {"ok": True, "conflict": False, "tube_barcode": "", "version": ver}

        # Enforce strict single-cow ownership: keep barcode ONLY on the first cow it was assigned to
        cur.execute(
            """
            SELECT candidate_id::text AS id, cow_number FROM milk_sample_candidates
            WHERE farm_id = %s AND test_date = %s AND candidate_id <> %s::uuid
              AND LTRIM(COALESCE(tube_barcode,''), '0') = LTRIM(%s, '0')
            ORDER BY scan_time ASC NULLS LAST, updated_at ASC, created_at ASC;
            """,
            (farm_id, cand["test_date"], candidate_id, bc),
        )
        others = cur.fetchall()
        if others:
            first_cow = others[0]
            cleaned_extras = False
            if len(others) > 1:
                extra_ids = [o["id"] for o in others[1:]]
                cur.execute(
                    """
                    UPDATE milk_sample_candidates
                    SET tube_barcode = NULL, scan_time = NULL, barcode_conflict = FALSE,
                        status = CASE WHEN status IN ('נשלחה', 'התקבלו תוצאות') THEN status ELSE 'ממתינה לסריקה' END,
                        updated_at = NOW()
                    WHERE candidate_id::text = ANY(%s);
                    """,
                    (extra_ids,),
                )
                cleaned_extras = True
            cur.execute(
                "UPDATE milk_sample_candidates SET barcode_conflict = FALSE, updated_at = NOW() WHERE candidate_id = %s::uuid AND barcode_conflict = TRUE;",
                (first_cow["id"],),
            )
            if cleaned_extras or cur.rowcount:
                _bump_version(cur, farm_id)
                conn.commit()
            return {
                "ok": False,
                "conflict": True,
                "conflict_cow": first_cow["cow_number"],
                "tube_barcode": "",
                "detail": f"ברקוד {bc} כבר משויך לפרה {first_cow['cow_number']} — השיוך נשאר לפרה הראשונה בלבד!",
            }

        existing_bc = _clean(cand.get("tube_barcode"))
        if existing_bc and _norm_id(existing_bc) != _norm_id(bc) and not body.confirm_replace and not body.force:
            return {
                "ok": False,
                "conflict": False,
                "already_assigned": True,
                "existing_barcode": existing_bc,
                "cow_number": cand["cow_number"],
                "tube_barcode": existing_bc,
                "detail": f"לפרה {cand['cow_number']} כבר שויכה מבחנה {existing_bc}. יש לאשר החלפת ברקוד או לעבור לפרה אחרת.",
            }

        cur.execute(
            """
            UPDATE milk_sample_candidates
            SET tube_barcode = %s,
                scan_time = NOW(),
                barcode_conflict = FALSE,
                status = CASE WHEN status IN ('נשלחה', 'התקבלו תוצאות') THEN status ELSE 'שויכה מבחנה' END,
                updated_at = NOW()
            WHERE candidate_id = %s::uuid;
            """,
            (bc, candidate_id),
        )
        ver = _bump_version(cur, farm_id)
        conn.commit()
        return {"ok": True, "conflict": False, "tube_barcode": bc, "version": ver}
    finally:
        conn.close()


@router.post("/batches/{test_date}/clear-scans")
def clear_batch_scans(farm_id: str, test_date: str, request: Request):
    """Clear all unscanned/unsent barcode assignments on a test day so operator can restart cleanly."""
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=False)
    tdate = _d10(test_date)
    if not tdate:
        raise HTTPException(status_code=400, detail="תאריך לא תקין")
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_milk_schema(conn)
        cur = conn.cursor()
        cur.execute(
            "SELECT status, sent_at FROM milk_sampling_batches WHERE farm_id=%s AND batch_date=%s::date LIMIT 1;",
            (farm_id, tdate),
        )
        brow = cur.fetchone()
        if brow and (brow.get("sent_at") is not None or brow.get("status") in ("נשלחה למועצה", "התקבלו תוצאות")):
            raise HTTPException(status_code=409, detail="לא ניתן לאפס שיוכים אחרי שהאצווה נשלחה למועצה")
        cur.execute(
            """
            UPDATE milk_sample_candidates
            SET tube_barcode = NULL,
                scan_time = NULL,
                barcode_conflict = FALSE,
                status = 'ממתינה לסריקה',
                updated_at = NOW()
            WHERE farm_id = %s
              AND test_date = %s::date
              AND test_kind = 'pregnancyTest'
              AND status NOT IN ('נשלחה', 'התקבלו תוצאות')
              AND COALESCE(TRIM(result), '') = '';
            """,
            (farm_id, tdate),
        )
        cleared = cur.rowcount
        ver = _bump_version(cur, farm_id)
        conn.commit()
        return {"ok": True, "cleared": cleared, "version": ver}
    finally:
        conn.close()


class DeleteCandidatesBody(BaseModel):
    candidate_ids: list[str]


@router.post("/candidates/delete")
def delete_candidates(farm_id: str, body: DeleteCandidatesBody, request: Request):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=False)
    if not body.candidate_ids:
        return {"ok": True, "deleted": 0}
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_milk_schema(conn)
        cur = conn.cursor()
        cur.execute(
            """
            DELETE FROM milk_sample_candidates
            WHERE farm_id = %s AND candidate_id::text = ANY(%s)
              AND status NOT IN ('נשלחה', 'התקבלו תוצאות')
              AND COALESCE(TRIM(result), '') = '';
            """,
            (farm_id, body.candidate_ids),
        )
        deleted = cur.rowcount
        ver = _bump_version(cur, farm_id)
        conn.commit()
        return {"ok": True, "deleted": deleted, "version": ver}
    finally:
        conn.close()


# =========================================================================
# Criteria, Dispatch & Milk Board SMS Authentication
# =========================================================================

class CriteriaBody(BaseModel):
    first: bool = True
    second: bool = False
    dry: bool = True
    secondMinDays: int = DEFAULT_SECOND_MIN_DAYS
    dryMinDays: int = DEFAULT_DRY_MIN_DAYS


@router.post("/criteria")
def save_criteria(farm_id: str, body: CriteriaBody, request: Request):
    sess = require_farm_access(request, farm_id, allow_worker=True, allow_viewer=False)
    actor = sess.get("label") or "רפתן"
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_milk_schema(conn)
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO milk_summon_criteria (
                farm_id, first_enabled, second_enabled, dry_enabled, second_min_days, dry_min_days, updated_by, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, NOW())
            ON CONFLICT (farm_id) DO UPDATE SET
                first_enabled = EXCLUDED.first_enabled,
                second_enabled = EXCLUDED.second_enabled,
                dry_enabled = EXCLUDED.dry_enabled,
                second_min_days = EXCLUDED.second_min_days,
                dry_min_days = EXCLUDED.dry_min_days,
                updated_by = EXCLUDED.updated_by,
                updated_at = NOW();
            """,
            (farm_id, body.first, body.second, body.dry, max(35, min(body.secondMinDays, 180)), max(120, min(body.dryMinDays, 260)), actor),
        )
        ver = _bump_version(cur, farm_id)
        conn.commit()
        return {"ok": True, "criteria": _get_criteria(cur, farm_id), "version": ver}
    finally:
        conn.close()


class Login1Body(BaseModel):
    cellphone: str


@router.post("/board/login1")
def board_login_stage1(farm_id: str, body: Login1Body, request: Request):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=False)
    phone = re.sub(r"\D", "", body.cellphone or "")
    if not re.match(r"^05\d{8}$", phone):
        raise HTTPException(status_code=400, detail="מספר טלפון לא תקין (צריך 05XXXXXXXX)")
    now = time.monotonic()
    with _SMS_THROTTLE_LOCK:
        hist = [t for t in _SMS_SENT_AT.get(phone, []) if now - t < 300.0]
        if hist and (now - hist[-1]) < 15.0:
            raise HTTPException(status_code=429, detail="נא להמתין 15 שניות לפני שליחת קוד SMS נוסף")
        hist.append(now)
        _SMS_SENT_AT[phone] = hist
    return _milk_board_post({"action": "loginStage1", "cellphone": phone})


class Login2Body(BaseModel):
    cellphone: str
    code: str


@router.post("/board/login2")
def board_login_stage2(farm_id: str, body: Login2Body, request: Request):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=False)
    phone = re.sub(r"\D", "", body.cellphone or "")
    otp = _clean(body.code)
    if not re.match(r"^05\d{8}$", phone) or not otp:
        raise HTTPException(status_code=400, detail="חסרים מספר טלפון תקין או קוד SMS")
    res = _milk_board_post(
        {
            "action": "loginStage2",
            "code": otp,
            "cellphone": phone,
            "deviceType": "android",
            "firebaseToken": "dummy_token",
        }
    )
    if res.get("response") != "success" or not res.get("session"):
        return res

    session_tok = str(res["session"])
    farms_res = _milk_board_post({"action": "getFarms", "session": session_tok})
    board_farms = farms_res.get("farms") or []

    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_milk_schema(conn)
        cur = conn.cursor()
        cur.execute("SELECT board_farm_id, user_farm_id, board_farm_name FROM milk_board_sessions WHERE farm_id=%s;", (farm_id,))
        existing = cur.fetchone() or {}
        bf_id = existing.get("board_farm_id") or ("333" if farm_id == "0320013" else None)
        uf_id = existing.get("user_farm_id")
        bf_name = existing.get("board_farm_name")
        if board_farms:
            matched = next((f for f in board_farms if str(f.get("farmId")) == str(bf_id)), None) or board_farms[0]
            bf_id = str(matched.get("farmId") or bf_id or "")
            uf_id = str(matched.get("userFarmId") or uf_id or bf_id or "")
            bf_name = str(matched.get("farmName") or bf_name or "")

        cur.execute(
            """
            INSERT INTO milk_board_sessions (
                farm_id, session_token, cellphone, board_farm_id, user_farm_id, board_farm_name, connected_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, NOW(), NOW())
            ON CONFLICT (farm_id) DO UPDATE SET
                session_token = EXCLUDED.session_token,
                cellphone = EXCLUDED.cellphone,
                board_farm_id = COALESCE(EXCLUDED.board_farm_id, milk_board_sessions.board_farm_id),
                user_farm_id = COALESCE(EXCLUDED.user_farm_id, milk_board_sessions.user_farm_id),
                board_farm_name = COALESCE(EXCLUDED.board_farm_name, milk_board_sessions.board_farm_name),
                connected_at = NOW(),
                updated_at = NOW();
            """,
            (farm_id, session_tok, phone, bf_id, uf_id, bf_name),
        )
        ver = _bump_version(cur, farm_id)
        try:
            today_il = _today_il()
            sync_res = _sync_results_from_board(
                cur,
                farm_id,
                (today_il - dt.timedelta(days=30)).isoformat(),
                (today_il + dt.timedelta(days=3)).isoformat(),
            )
            if sync_res.get("updated"):
                ver = _bump_version(cur, farm_id)
        except Exception:
            sync_res = None
        conn.commit()
        return {"response": "success", "farms": board_farms, "board": _get_board_status(cur, farm_id), "version": ver, "sync": sync_res}
    finally:
        conn.close()


@router.get("/board/farms")
def board_list_farms(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=False)
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_milk_schema(conn)
        cur = conn.cursor()
        cur.execute("SELECT session_token FROM milk_board_sessions WHERE farm_id=%s;", (farm_id,))
        r = cur.fetchone()
        if not r or not r.get("session_token"):
            raise HTTPException(status_code=400, detail="אין חיבור פעיל למועצת החלב")
        return _milk_board_post({"action": "getFarms", "session": r["session_token"]})
    finally:
        conn.close()


class SelectFarmBody(BaseModel):
    board_farm_id: str
    user_farm_id: str | None = None
    board_farm_name: str | None = None


@router.post("/board/select-farm")
def board_select_farm(farm_id: str, body: SelectFarmBody, request: Request):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=False)
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_milk_schema(conn)
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE milk_board_sessions
            SET board_farm_id = %s,
                user_farm_id = COALESCE(NULLIF(%s,''), %s),
                board_farm_name = NULLIF(%s,''),
                updated_at = NOW()
            WHERE farm_id = %s;
            """,
            (body.board_farm_id, body.user_farm_id, body.board_farm_id, body.board_farm_name, farm_id),
        )
        ver = _bump_version(cur, farm_id)
        conn.commit()
        return {"ok": True, "board": _get_board_status(cur, farm_id), "version": ver}
    finally:
        conn.close()


@router.post("/board/check")
def board_check_connection(farm_id: str, request: Request):
    """Test stored Milk Board session live against milk.irgu.net; clear expired token if rejected."""
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=False)
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_milk_schema(conn)
        cur = conn.cursor()
        cur.execute("SELECT session_token, board_farm_id FROM milk_board_sessions WHERE farm_id=%s;", (farm_id,))
        r = cur.fetchone()
        tok = _clean((r or {}).get("session_token"))
        if not tok:
            return {"ok": False, "connected": False, "reason": "אין סשן שמור — נדרשת התחברות ב-SMS", "board": _get_board_status(cur, farm_id)}
        live = _milk_board_post({"action": "getFarms", "session": tok})
        if live.get("response") == "success":
            return {"ok": True, "connected": True, "farms": live.get("farms") or [], "board": _get_board_status(cur, farm_id)}
        err_code = str(live.get("errorCode") or "")
        err_msg = str(live.get("errorMsg") or "החיבור למועצה פג תוקף")
        if err_code not in ("network",):
            cur.execute("UPDATE milk_board_sessions SET session_token = '', updated_at = NOW() WHERE farm_id = %s;", (farm_id,))
            _bump_version(cur, farm_id)
            conn.commit()
            return {"ok": False, "connected": False, "reason": err_msg, "board": _get_board_status(cur, farm_id)}
        return {"ok": False, "connected": bool((r or {}).get("board_farm_id")), "network_error": True, "reason": err_msg, "board": _get_board_status(cur, farm_id)}
    finally:
        conn.close()


@router.post("/board/disconnect")
def board_disconnect(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=False)
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_milk_schema(conn)
        cur = conn.cursor()
        cur.execute("UPDATE milk_board_sessions SET session_token = '', updated_at = NOW() WHERE farm_id = %s;", (farm_id,))
        ver = _bump_version(cur, farm_id)
        conn.commit()
        return {"ok": True, "board": _get_board_status(cur, farm_id), "version": ver}
    finally:
        conn.close()


@router.post("/batches/{test_date}/dispatch")
def dispatch_batch(farm_id: str, test_date: str, request: Request):
    """Send all barcoded samples of a batch to Moetzet HaHalav once."""
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=False)
    tdate = _d10(test_date)
    if not tdate:
        raise HTTPException(status_code=400, detail="תאריך בדיקה לא תקין")

    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_milk_schema(conn)
        cur = conn.cursor()
        cur.execute("SELECT batch_id::text AS id, status, sent_at FROM milk_sampling_batches WHERE farm_id=%s AND batch_date=%s::date;", (farm_id, tdate))
        batch = cur.fetchone()
        if not batch:
            raise HTTPException(status_code=404, detail="אצווה לא נמצאה לתאריך זה")
        if batch["status"] in ("נשלחה למועצה", "התקבלו תוצאות") or batch.get("sent_at") is not None:
            raise HTTPException(status_code=409, detail="אצווה זו כבר נשלחה למועצת החלב")

        cur.execute(
            "SELECT session_token, board_farm_id, user_farm_id, board_farm_name FROM milk_board_sessions WHERE farm_id=%s;",
            (farm_id,),
        )
        sess_row = cur.fetchone()
        if not sess_row or not _clean(sess_row.get("session_token")) or not _clean(sess_row.get("board_farm_id")):
            raise HTTPException(status_code=400, detail="יש להתחבר תחילה למועצת החלב במסך ההגדרות (קוד SMS)")

        cur.execute(
            f"""
            SELECT candidate_id::text AS id, cow_number, tube_barcode, test_kind, barcode_conflict
            FROM milk_sample_candidates
            WHERE farm_id = %s AND test_date = %s::date AND COALESCE(TRIM(result),'') = ''
            ORDER BY {_COW_SORT_ORDER};
            """,
            (farm_id, tdate),
        )
        rows = [dict(r) for r in cur.fetchall()]
        if not rows:
            raise HTTPException(status_code=400, detail="אין דגימות ממתינות באצווה")

        missing = [r["cow_number"] for r in rows if not _clean(r.get("tube_barcode"))]
        if missing:
            raise HTTPException(status_code=400, detail=f"חסר ברקוד מבחנה עבור פרות: {', '.join(missing)}")

        conflicts = [r["cow_number"] for r in rows if r.get("barcode_conflict")]
        if conflicts:
            raise HTTPException(status_code=409, detail=f"קיימת התנגשות ברקודים כפולים בפרות: {', '.join(conflicts)}")

        dt_obj = dt.date.fromisoformat(tdate)
        board_date_str = dt_obj.strftime("%d-%m-%Y")
        samples = [
            {
                "testKind": "pregnancyTest",
                "testDate": board_date_str,
                "cowNumber": str(r["cow_number"]),
                "comment": "",
                "barcodeNumber": str(r["tube_barcode"]),
                "extraNumber": "",
            }
            for r in rows
        ]

        res = _milk_board_post(
            {
                "action": "sendSamples",
                "session": sess_row["session_token"],
                "farmId": sess_row["board_farm_id"],
                "userFarmId": sess_row["user_farm_id"] or sess_row["board_farm_id"],
                "samples": samples,
            }
        )
        if res.get("response") != "success":
            return {"response": "error", "errorCode": res.get("errorCode") or "sendFailed", "errorMsg": res.get("errorMsg") or "השליחה למועצה נכשלה"}

        cur.execute("UPDATE milk_sampling_batches SET status='נשלחה למועצה', sent_at=NOW(), updated_at=NOW() WHERE batch_id=%s::uuid;", (batch["id"],))
        ids = [r["id"] for r in rows]
        cur.execute("UPDATE milk_sample_candidates SET status='נשלחה', updated_at=NOW() WHERE candidate_id::text = ANY(%s);", (ids,))
        summary = f"תאריך: {tdate} | מספר דגימות: {len(samples)} | פרה:ברקוד: {', '.join(s['cowNumber'] + ':' + s['barcodeNumber'] for s in samples)}"
        if sess_row.get("board_farm_name"):
            summary += f" | {sess_row['board_farm_name']}"
        cur.execute(
            """
            INSERT INTO milk_send_logs (farm_id, batch_id, sent_at, payload_summary, response_status)
            VALUES (%s, %s::uuid, NOW(), %s, 'נשלח בהצלחה למעבדה');
            """,
            (farm_id, batch["id"], summary),
        )
        ver = _bump_version(cur, farm_id)
        conn.commit()
        return {"response": "success", "message": f"{len(samples)} דגימות נשלחו בהצלחה למועצת החלב", "version": ver}
    finally:
        conn.close()


class SyncResultsBody(BaseModel):
    from_date: str | None = None
    to_date: str | None = None


@router.post("/results/sync")
def sync_board_results(farm_id: str, body: SyncResultsBody, request: Request):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=False)
    today = _today_il()
    to_iso = _d10(body.to_date) or (today + dt.timedelta(days=2)).isoformat()
    from_iso = _d10(body.from_date) or (today - dt.timedelta(days=30)).isoformat()
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_milk_schema(conn)
        cur = conn.cursor()
        res = _sync_results_from_board(cur, farm_id, from_iso, to_iso)
        conn.commit()
        return res
    finally:
        conn.close()


# =========================================================================
# One-Time Historical Import from Base44 Export JSON
# =========================================================================

def import_farm_320013_json(json_path: str) -> dict[str, int]:
    """Import exported Base44 Milk Tests data for farm 0320013 idempotently into Neon."""
    with open(json_path, "r", encoding="utf-8") as f:
        doc = json.load(f)

    recs = doc.get("records") or {}
    app_recs = recs.get("milk_testing_app") or {}
    db_recs = recs.get("official_farm_db") or {}

    conn = resolve_farm_db_conn("0320013")
    counts = {"links": 0, "criteria": 0, "batches": 0, "candidates": 0, "logs": 0, "results": 0}
    try:
        _ensure_milk_schema(conn)
        cur = conn.cursor()

        # 1. Farm Link
        for l in app_recs.get("MilkBoardFarmLink") or []:
            cur.execute(
                """
                INSERT INTO milk_board_sessions (farm_id, board_farm_id, user_farm_id, board_farm_name, link_note, active)
                VALUES ('0320013', %s, %s, %s, %s, %s)
                ON CONFLICT (farm_id) DO UPDATE SET
                    board_farm_id = COALESCE(milk_board_sessions.board_farm_id, EXCLUDED.board_farm_id),
                    board_farm_name = COALESCE(milk_board_sessions.board_farm_name, EXCLUDED.board_farm_name),
                    link_note = COALESCE(milk_board_sessions.link_note, EXCLUDED.link_note);
                """,
                (str(l.get("board_farm_id") or "333"), str(l.get("board_farm_id") or "333"), l.get("board_farm_name"), l.get("note"), bool(l.get("active", True))),
            )
            counts["links"] += 1

        # 2. Summon Criteria
        crit_list = (app_recs.get("SummonCriteria") or []) or (db_recs.get("SummonCriteria") or [])
        if crit_list:
            cr = crit_list[0]
            cur.execute(
                """
                INSERT INTO milk_summon_criteria (farm_id, first_enabled, second_enabled, dry_enabled, second_min_days, dry_min_days, updated_by)
                VALUES ('0320013', %s, %s, %s, %s, %s, 'import')
                ON CONFLICT (farm_id) DO NOTHING;
                """,
                (bool(cr.get("first", True)), bool(cr.get("second", False)), bool(cr.get("dry", True)), int(cr.get("secondMinDays") or 55), int(cr.get("dryMinDays") or 190)),
            )
            counts["criteria"] += cur.rowcount

        # 3. SamplingBatches
        batch_id_map: dict[str, str] = {}
        for b in db_recs.get("SamplingBatch") or []:
            bdate = _d10(b.get("batch_date"))
            if not bdate:
                continue
            cur.execute(
                """
                INSERT INTO milk_sampling_batches (farm_id, batch_date, status, sent_at, created_by, legacy_base44_id)
                VALUES ('0320013', %s::date, %s, %s, 'import', %s)
                ON CONFLICT (farm_id, batch_date) DO UPDATE SET
                    legacy_base44_id = COALESCE(milk_sampling_batches.legacy_base44_id, EXCLUDED.legacy_base44_id)
                RETURNING batch_id::text AS id;
                """,
                (bdate, b.get("status") or "פתוחה", b.get("sent_at"), str(b.get("id") or "") or None),
            )
            new_id = cur.fetchone()["id"]
            if b.get("id"):
                batch_id_map[str(b["id"])] = new_id
            counts["batches"] += 1

        # 4. SampleCandidates
        for c in db_recs.get("SampleCandidate") or []:
            cow = _clean(c.get("cow_number"))
            tdate = _d10(c.get("test_date"))
            if not cow or not tdate:
                continue
            tk = c.get("test_kind") or "pregnancyTest"
            bid = batch_id_map.get(str(c.get("batch_id") or ""))
            if not bid:
                cur.execute("SELECT batch_id::text AS id FROM milk_sampling_batches WHERE farm_id='0320013' AND batch_date=%s::date;", (tdate,))
                br = cur.fetchone()
                bid = br["id"] if br else None
            dp = int(round(float(c["days_pregnant"]))) if c.get("days_pregnant") is not None else None
            cur.execute(
                """
                INSERT INTO milk_sample_candidates (
                    farm_id, batch_id, test_date, board_test_date, cow_number, test_kind,
                    category, insemination_date, days_pregnant, cow_details, status,
                    tube_barcode, scan_time, result, result_date, tester, legacy_base44_id
                ) VALUES (
                    '0320013', %s::uuid, %s::date, %s::date, %s, %s,
                    %s, %s::date, %s, %s, %s,
                    NULLIF(%s,''), %s, NULLIF(%s,''), %s::date, NULLIF(%s,''), %s
                )
                ON CONFLICT (farm_id, test_date, test_kind, cow_number) DO UPDATE SET
                    result = COALESCE(NULLIF(milk_sample_candidates.result, ''), EXCLUDED.result),
                    tube_barcode = COALESCE(NULLIF(milk_sample_candidates.tube_barcode, ''), EXCLUDED.tube_barcode);
                """,
                (
                    bid, tdate, _d10(c.get("board_test_date")), cow, tk,
                    c.get("category"), _d10(c.get("insemination_date")), dp, c.get("cow_details"),
                    c.get("status") or "ממתינה לסריקה", c.get("tube_barcode") or "",
                    c.get("scan_time"), c.get("result") or "", _d10(c.get("result_date")),
                    c.get("tester") or "", str(c.get("id") or "") or None,
                ),
            )
            counts["candidates"] += 1

        # 5. SendLogs
        for sl in db_recs.get("SendLog") or []:
            bid = batch_id_map.get(str(sl.get("batch_id") or ""))
            cur.execute(
                """
                INSERT INTO milk_send_logs (farm_id, batch_id, sent_at, payload_summary, response_status, legacy_base44_id)
                VALUES ('0320013', %s::uuid, %s, %s, %s, %s)
                ON CONFLICT (legacy_base44_id) DO NOTHING;
                """,
                (bid, sl.get("sent_at") or dt.datetime.now(dt.timezone.utc), sl.get("payload_summary"), sl.get("response_status"), str(sl.get("id") or "") or None),
            )
            counts["logs"] += cur.rowcount

        # 6. MilkBoardTestResults (132 historical results)
        for tr in app_recs.get("MilkBoardTestResult") or []:
            cow = _clean(tr.get("cow_number"))
            tdate = _d10(tr.get("test_date"))
            if not cow or not tdate:
                continue
            cur.execute(
                """
                INSERT INTO milk_board_test_results (
                    farm_id, cow_number, test_date, test_kind, result, result_date, batch_id, source, legacy_base44_id
                ) VALUES ('0320013', %s, %s::date, %s, %s, %s::date, %s, %s, %s)
                ON CONFLICT (farm_id, test_date, test_kind, cow_number) DO UPDATE SET
                    result = COALESCE(NULLIF(milk_board_test_results.result, ''), EXCLUDED.result);
                """,
                (cow, tdate, tr.get("test_kind") or "pregnancyTest", tr.get("result"), _d10(tr.get("result_date")), tr.get("batch_id") or "", tr.get("source") or "results", str(tr.get("id") or "") or None),
            )
            counts["results"] += 1

        _bump_version(cur, "0320013")
        conn.commit()
        return counts
    finally:
        conn.close()
