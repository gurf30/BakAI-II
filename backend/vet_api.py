"""BakAI-II Vet Visit API (Neon PostgreSQL Single Source of Truth).

Implements all mobile + desktop Vet Visit endpoints:
- Live visits & cow queues merged with events_ledger + cow_work_claims locking
- Smart Vet Brief builder (lactation, DIM, days post-insem/preg, relevant diagnoses)
- Expected clinical findings & diagnosis suggestions by visit reason
- Single vet notes field with raw audio backup in PostgreSQL BYTEA + Gemini clinical parsing
- Direct write-through to events_ledger, treatment_tasks (Treatments app), and noa_vet_outbox
"""
from __future__ import annotations

import base64
import csv
import datetime as dt
import io
import json
import logging
import os
import re
import threading
import time
import uuid
from typing import Any
from urllib.parse import urlunparse
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from psycopg2.extras import Json, RealDictCursor
from pydantic import BaseModel

from backend.auth import _get_farm_meta, create_vet_share_token, require_farm_access, resolve_farm_db_conn
from ingestion.sync_vet_history_and_followups import ensure_vet_schema, sync_vet_history

logger = logging.getLogger(__name__)

try:
    IL_TZ = ZoneInfo("Asia/Jerusalem")
except Exception:
    IL_TZ = dt.timezone(dt.timedelta(hours=2))

router = APIRouter(prefix="/api/farms/{farm_id}/vet", tags=["vet"])

NOA_SYNC_TREATMENTS: list[dict[str, Any]] = [
    {"code": "510", "name": "סינכרון אובסינק", "alias": "Ovsync", "recommended": True},
    {"code": "514", "name": "סינכרון", "alias": "כללי", "recommended": False},
    {"code": "518", "name": "סינכרון פרהסינק", "alias": "Presynch", "recommended": False},
    {"code": "519", "name": "סינכרון דאבל אובסינק", "alias": "Double Ovsync", "recommended": False},
    {"code": "533", "name": "סינכרון Ov 2xPG", "alias": "Ov 2xPG", "recommended": False},
    {"code": "534", "name": "סינכרון Pre-Ov 2xPG", "alias": "Pre-Ov 2xPG", "recommended": False},
    {"code": "535", "name": "סינכרון Cosync", "alias": "Cosync", "recommended": False},
]
DEFAULT_SYNC_TREAT_NAME = "סינכרון אובסינק"
_NOA_SYNC_TREAT_BY_CODE = {x["code"]: x["name"] for x in NOA_SYNC_TREATMENTS}
_NOA_SYNC_TREAT_NAMES = {x["name"] for x in NOA_SYNC_TREATMENTS}

_SYNC_INTENT_NEG_RE = re.compile(
    r"(?:לא\s+מתאימ\S*\s+ל?ס[יי]?נכ|ללא\s+ס[יי]?נכ|אין\s+ס[יי]?נכ|אל\s+תסנכר)"
)
_SYNC_INTENT_POS_RE = re.compile(
    r"(?:מתאימ\S*\s+ל?ס[יי]?נכ|מועמד\S*\s+ל?ס[יי]?נכ|מיועד\S*\s+ל?ס[יי]?נכ"
    r"|(?<![\u0590-\u05ffA-Za-z])(?:לס[יי]?נכ(?:רון|רן|['\"״׳])?|לסנכרן|ס[יי]?נכ(?:רון|['\"״׳])|אוב[סז]ינק|פרה\s*ס[יי]?נכ|דאבל\s+אוב[סז]ינק)(?![\u0590-\u05ffA-Za-z])"
    r"|ov[\s_-]*synch?|presynch?|cosynch?)",
    re.IGNORECASE,
)


def _ensure_vet_sync_cols(cur, farm_id: str) -> None:
    ensure_vet_schema(cur, farm_id)


def _has_sync_intent(text: str | None) -> bool:
    s = _clean_text(text or "")
    if not s or _SYNC_INTENT_NEG_RE.search(s):
        return False
    return bool(_SYNC_INTENT_POS_RE.search(s))


def _is_sync_treat_label(text: str | None) -> bool:
    s = _clean_text(text or "")
    if not s:
        return False
    return (s in _NOA_SYNC_TREAT_NAMES) or _has_sync_intent(s)


def _normalize_sync_treat_name(raw: str | None) -> str:
    s = _clean_text(raw or "")
    if not s:
        return DEFAULT_SYNC_TREAT_NAME
    if s in _NOA_SYNC_TREAT_BY_CODE:
        return _NOA_SYNC_TREAT_BY_CODE[s]
    if s in _NOA_SYNC_TREAT_NAMES:
        return s
    low = s.lower()
    if "דאבל" in s or "double" in low:
        return "סינכרון דאבל אובסינק"
    if "pre-ov" in low or "pre ov" in low:
        return "סינכרון Pre-Ov 2xPG"
    if "2xpg" in low:
        return "סינכרון Ov 2xPG"
    if "cosync" in low:
        return "סינכרון Cosync"
    if "פרה" in s or "presync" in low:
        return "סינכרון פרהסינק"
    if s == "סינכרון":
        return "סינכרון"
    return DEFAULT_SYNC_TREAT_NAME


def _apply_sync_treatment_gate(
    treats: list[dict[str, Any]],
    sync_approved: bool | None,
    sync_treat_name: str | None,
) -> list[dict[str, Any]]:
    """Never emit a sync treatment to NOA unless explicitly approved; when approved, include chosen NOA sync protocol."""
    base = [dict(t) for t in (treats or []) if isinstance(t, dict) and not _is_sync_treat_label(t.get("treatment"))]
    if sync_approved is True:
        chosen = _normalize_sync_treat_name(sync_treat_name)
        base.append({
            "treatment": chosen,
            "drug": "",
            "dose": "",
            "days": 1,
            "times_per_day": "1",
        })
    return base

REASON_EXPECTED_DIAGNOSES: list[tuple[tuple[str, ...], list[str]]] = [
    (("אחרי המלט", "לאחר המלט", "חלב טרי", "מליטה"), [
        "קטוזיס", "דלקת רחם", "מצב אברי מין", "שלייה עצורה", "קדחת חלב", "תקינה לאחר המלטה",
    ]),
    (("בדיקת הריון", "הריון"), [
        "הריון חיובי", "ריקה / לא הרה", "ספק הריון", "ציסטה בשחלה", "ספיגה / הפלה",
    ]),
    (("אי דרישה", "לא דורש", "חוסר דרישה", "אנאסטרוס"), [
        "גופיף צהוב", "זקיק / מוכנה לדרישה", "ציסטה בשחלה", "שחלות לא פעילות", "דלקת רחם",
    ]),
    (("צליעה", "טלף", "רגל"), [
        "דרמטיטיס דיגיטלי (DD)", "כיב סוליה", "הפרדת קו לבן", "רקבון טלף", "דלקת מפרק",
    ]),
    (("עטין", "סומט", "ד.עטין"), [
        "דלקת עטין קלינית", "תת-קלינית / סומטיים", "בדיקת תרבית", "יבוש רבע",
    ]),
    (('צ.ג', 'צ"ג', "ציון גופני", "שיא חלב"), [
        "צ.ג. תקין", "צ.ג. נמוך / רזה", "צ.ג. עודף / שמן",
    ]),
    (("יבוש", "יובש", "לפני יובש"), [
        "אישור יובש", "בדיקת עטין ליובש", "הריון מאושר ליובש",
    ]),
]


_VET_CACHE: dict[tuple[str, str], tuple[float, Any]] = {}
_VET_CACHE_LOCK = threading.Lock()


def _cache_get(farm_id: str, key: str, ttl_sec: float = 25.0) -> Any | None:
    now = time.monotonic()
    with _VET_CACHE_LOCK:
        hit = _VET_CACHE.get((farm_id, key))
        if hit and (now - hit[0]) < ttl_sec:
            return hit[1]
    return None


def _cache_set(farm_id: str, key: str, val: Any) -> None:
    now_m = time.monotonic()
    with _VET_CACHE_LOCK:
        expired = [k for k, v in _VET_CACHE.items() if (now_m - v[0]) >= 300.0]
        for k in expired:
            _VET_CACHE.pop(k, None)
        while len(_VET_CACHE) >= 32:
            oldest_k = min(_VET_CACHE.items(), key=lambda kv: kv[1][0])[0]
            _VET_CACHE.pop(oldest_k, None)
        _VET_CACHE[(farm_id, key)] = (now_m, val)


def _invalidate_vet_cache(farm_id: str) -> None:
    with _VET_CACHE_LOCK:
        for k in [k for k in _VET_CACHE if k[0] == farm_id]:
            _VET_CACHE.pop(k, None)


def _today_il() -> dt.date:
    return dt.datetime.now(IL_TZ).date()


def _parse_date(s: str | None) -> dt.date:
    if not s:
        return _today_il()
    try:
        return dt.date.fromisoformat(str(s).strip()[:10])
    except ValueError:
        return _today_il()


def _bump_version(cur, farm_id: str, app_key: str = "vet") -> int:
    if app_key == "vet":
        _invalidate_vet_cache(farm_id)
    cur.execute(
        """
        INSERT INTO app_state_versions (farm_id, app_key, version, updated_at)
        VALUES (%s, %s, 1, NOW())
        ON CONFLICT (farm_id, app_key) DO UPDATE SET
            version = app_state_versions.version + 1,
            updated_at = NOW()
        RETURNING version
        """,
        (farm_id, app_key),
    )
    row = cur.fetchone()
    return int(row["version"]) if row else 1


def _is_bcs_reason(reason: str | None) -> bool:
    r = (reason or "").replace('"', "").replace("״", "").replace("׳", "").strip()
    return any(tok in r for tok in ("צ.ג", "צג", "ציון גופני", "שיא חלב", "לאחר המלטה", "אחרי המלטה", "לפני יבוש", "לפני יובש"))


def _parse_bcs_token(raw: str | None) -> float | None:
    s = _clean_text(raw or "")
    if not s:
        return None
    m_dec = re.match(r"^([1-5](?:[.,:]\d{1,2})?)\s*\.?$", s)
    if m_dec:
        val = float(m_dec.group(1).replace(",", ".").replace(":", "."))
        return round(val * 4) / 4 if 1.0 <= val <= 5.0 else None
    clean = re.sub(r"\s+", " ", re.sub(r"[.,!?]", " ", s)).strip()
    base_map = {
        "אחת": 1.0, "אחד": 1.0,
        "שתים": 2.0, "שתיים": 2.0, "שניים": 2.0, "שתי": 2.0,
        "שלוש": 3.0, "שלושה": 3.0,
        "ארבע": 4.0, "ארבעה": 4.0,
        "חמש": 5.0, "חמישה": 5.0,
    }
    frac_map = {
        "ורבע": 0.25, "רבע": 0.25, "25": 0.25,
        "וחצי": 0.5, "חצי": 0.5, "50": 0.5, "5": 0.5,
        "ושלושה רבעים": 0.75, "ושלושת רבעי": 0.75, "שלושה רבעים": 0.75, "75": 0.75,
    }
    if clean in base_map:
        return base_map[clean]
    parts = clean.split(" ")
    if len(parts) >= 2:
        bval = base_map.get(parts[0])
        if bval is None and parts[0] in ("1", "2", "3", "4", "5"):
            bval = float(parts[0])
        if bval is not None:
            rest = " ".join(parts[1:])
            if rest in frac_map:
                tot = bval + frac_map[rest]
                return tot if 1.0 <= tot <= 5.0 else None
    return None


def _extract_vet_bcs(notes_text: str | None, reason: str | None) -> float | None:
    s = _clean_text(notes_text or "")
    if not s:
        return None
    m_exp = re.search(r"(?:צ\.?\s*ג\.?|ציון\s*גופני|ציון\s*גוף|bcs)\s*(?::|=|-|של)?\s*([^\n,;]+?)(?=$|[,;\n])", s, re.I)
    if m_exp:
        words = m_exp.group(1).strip().split()
        for k in (3, 2, 1):
            if len(words) >= k:
                v = _parse_bcs_token(" ".join(words[:k]))
                if v is not None:
                    return v
    if _is_bcs_reason(reason):
        return _parse_bcs_token(s)
    return None


def _expected_for_reason(reason: str | None) -> list[str]:
    r = (reason or "").strip()
    out: list[str] = []
    for keys, items in REASON_EXPECTED_DIAGNOSES:
        if any(k in r for k in keys):
            for it in items:
                if it not in out:
                    out.append(it)
    return out


def _clean_text(v: Any) -> str:
    return " ".join(str(v or "").split()).strip()


def _build_cow_clinical_context(cur, cow_tags: list[str]) -> dict[str, dict[str, Any]]:
    """Build Smart Vet Brief (lactation, DIM, days insem/pregnant, relevant diagnoses) for multiple cows cleanly."""
    if not cow_tags:
        return {}
    clean_tags = list({str(t).strip() for t in cow_tags if str(t).strip()})
    cur = conn_or_cur = cur  # keep signature clean
    ctx: dict[str, dict[str, Any]] = {
        t: {
            "lactation": None, "dim": None, "days_insem": None, "days_preg": None,
            "gyn": None, "group": None, "recent_events": [], "recent_events_list": [],
            "daily_yield": None, "milk_trend": None,
        }
        for t in clean_tags
    }

    # Latest Afimilk metrics or HERD_SNAPSHOT for repro/lactation/DIM
    cur.execute("""
        SELECT DISTINCT ON (m.farm_tag)
            m.farm_tag, m.group_no, m.lactation, m.days_in_milk, m.days_after_insem,
            m.gynecological_status, m.insem_count, m.daily_yield
        FROM afimilk_daily_metrics m
        WHERE m.farm_tag = ANY(%s)
        ORDER BY m.farm_tag, m.report_date DESC, m.report_at DESC;
    """, (clean_tags,))
    for r in cur.fetchall():
        c = ctx[r["farm_tag"]]
        c["group"] = r.get("group_no")
        c["lactation"] = r.get("lactation")
        c["dim"] = r.get("days_in_milk")
        c["days_insem"] = r.get("days_after_insem")
        c["gyn"] = r.get("gynecological_status")
        c["insem_count"] = r.get("insem_count")
        c["daily_yield"] = float(r["daily_yield"]) if r.get("daily_yield") is not None else None

    cur.execute("""
        SELECT DISTINCT ON (a.farm_tag)
            a.farm_tag,
            a.current_group,
            NULLIF(e.payload->>'lactation', '')::int AS lact,
            NULLIF(e.payload->>'days_in_milk', '')::int AS dim,
            NULLIF(e.payload->>'days_pregnant', '')::int AS dpreg,
            NULLIF(e.payload->>'days_after_insem', '')::int AS dinsem,
            e.payload->>'gynecological_status' AS gyn
        FROM animals a
        LEFT JOIN events_ledger e
          ON e.animal_uuid = a.animal_uuid
         AND e.event_category = 'HERD_SNAPSHOT'
         AND e.event_date >= NOW() - INTERVAL '14 days'
        WHERE a.farm_tag = ANY(%s)
        ORDER BY a.farm_tag, e.event_date DESC NULLS LAST;
    """, (clean_tags,))
    for r in cur.fetchall():
        c = ctx[r["farm_tag"]]
        if not c.get("group"):
            c["group"] = r.get("current_group")
        if c.get("lactation") is None:
            c["lactation"] = r.get("lact")
        if c.get("dim") is None:
            c["dim"] = r.get("dim")
        if c.get("days_insem") is None:
            c["days_insem"] = r.get("dinsem")
        if r.get("dpreg") is not None:
            c["days_preg"] = r.get("dpreg")
        if not c.get("gyn"):
            c["gyn"] = r.get("gyn")

    # Recent relevant clinical / reproductive events (last 120 days, excluding operational HERD_SNAPSHOT noise)
    _EV_CAT_HE = {
        "DIAG_TREAT": "אבחנה/טיפול",
        "INSEM": "הזרעה",
        "INSEMINATION": "הזרעה",
        "CALVING": "המלטה",
        "ABORTION": "הפלה",
        "PREG_CHECK": "בדיקת הריון",
        "AFIMILK_DISTRESS": "מצוקה",
        "DRY_OFF": "ייבוש",
        "NOA_EVENT": "אירוע נעה",
    }
    _EMPTY_TX = {"כללי", "ללא", "ללא טיפול", "ללא תרופה", "אין", "none", "null", "-", "—"}
    cur.execute("""
        SELECT a.farm_tag, e.event_category, (e.event_date AT TIME ZONE 'Asia/Jerusalem')::date AS ev_date, e.payload
        FROM events_ledger e
        JOIN animals a ON a.animal_uuid = e.animal_uuid
        WHERE a.farm_tag = ANY(%s)
          AND e.event_category IN ('DIAG_TREAT', 'CALVING', 'ABORTION', 'PREG_CHECK', 'AFIMILK_DISTRESS', 'DRY_OFF', 'INSEM', 'INSEMINATION')
          AND e.event_date >= NOW() - INTERVAL '120 days'
        ORDER BY e.event_date DESC
        LIMIT 1200;
    """, (clean_tags,))
    for r in cur.fetchall():
        tag = r["farm_tag"]
        c_row = ctx[tag]
        evs = c_row["recent_events"]
        ev_items = c_row["recent_events_list"]
        if len(ev_items) >= 4:
            continue
        cat = str(r.get("event_category") or "")
        p = r.get("payload") or {}
        f = p.get("fields") if isinstance(p.get("fields"), dict) else p
        ev_d = r["ev_date"].strftime("%d/%m") if r.get("ev_date") else ""

        if cat in ("INSEM", "INSEMINATION"):
            bull = _clean_text(f.get("שם פר") or f.get("bull_name") or "")
            insem_no = _clean_text(f.get("מספר הזרעה") or "")
            txt = f"הזרעה{f' #{insem_no}' if insem_no else ''}{f' · {bull}' if bull else ''}"
            short_txt = "הזרעה"
        elif cat == "CALVING":
            txt = "המלטה"
            short_txt = "המלטה"
        elif cat == "ABORTION":
            txt = "הפלה"
            short_txt = "הפלה"
        elif cat == "DRY_OFF":
            txt = "ייבוש"
            short_txt = "ייבוש"
        elif cat == "PREG_CHECK":
            res_p = _clean_text(f.get("תוצאה") or f.get("אבחנה") or f.get("תאור הארוע") or "ב.הריון")
            txt = f"ב.הריון: {res_p}" if res_p and res_p != "ב.הריון" else "בדיקת הריון"
            short_txt = txt
        elif cat == "AFIMILK_DISTRESS":
            ac = _clean_text(f.get("alert_code") or f.get("תאור הארוע") or "התראת מצוקה")
            txt = f"מצוקה: {ac}"
            short_txt = ac
        else:
            diag = _clean_text(f.get("אבחנה") or f.get("diagnosis") or f.get("תאור הארוע") or "")
            if not diag or diag in ("כללי", "נבדקה", "אין"):
                continue
            if "קטוז" in diag and ("שלילי" in diag or "ללא" in diag):
                continue
            treat = _clean_text(f.get("טיפול") or f.get("treatment") or "")
            med = _clean_text(f.get("תרופה") or f.get("medication") or "")
            extra = []
            if treat and treat not in _EMPTY_TX:
                extra.append(treat)
            if med and med not in _EMPTY_TX:
                extra.append(med)
            txt = diag + (f" ({', '.join(extra)})" if extra else "")
            short_txt = " ".join(diag.split()[:3])

        dedup_key = f"{ev_d}:{txt}"
        if any(x.get("_k") == dedup_key for x in ev_items):
            continue
        ev_items.append({
            "_k": dedup_key,
            "date": r["ev_date"].isoformat() if r.get("ev_date") else "",
            "date_il": ev_d,
            "category": cat,
            "label": _EV_CAT_HE.get(cat, cat),
            "text": txt,
        })
        if len(evs) < 2 and cat in ("DIAG_TREAT", "AFIMILK_DISTRESS", "ABORTION", "CALVING"):
            entry = f"{short_txt} ({ev_d})" if ev_d else short_txt
            if entry not in evs:
                evs.append(entry)

    # Remove helper dedup key and fetch last 12 days milk to compute 7-day milk trend
    for c_row in ctx.values():
        for it in c_row["recent_events_list"]:
            it.pop("_k", None)

    cur.execute("""
        SELECT a.farm_tag, n.milk_date, n.milk_kg, COALESCE(n.milkings_count, 0) AS mcnt
        FROM noa_daily_milk n
        JOIN animals a ON a.animal_uuid = n.animal_uuid
        WHERE a.farm_tag = ANY(%s)
          AND n.milk_date >= CURRENT_DATE - 14
          AND n.milk_kg IS NOT NULL
        ORDER BY a.farm_tag, n.milk_date DESC;
    """, (clean_tags,))
    milk_by_tag: dict[str, list[dict[str, Any]]] = {}
    for mr in cur.fetchall():
        milk_by_tag.setdefault(mr["farm_tag"], []).append(dict(mr))

    for tag, mrows in milk_by_tag.items():
        if len(mrows) < 4:
            continue
        # Detect typical full-day milkings count; skip latest single partial milking row if incomplete day
        mcnts = sorted(int(r.get("mcnt") or 0) for r in mrows[:10] if int(r.get("mcnt") or 0) > 0)
        typical_mcnt = mcnts[len(mcnts) // 2] if mcnts else 0
        filtered = list(mrows)
        if typical_mcnt >= 2 and len(filtered) >= 5:
            newest_mcnt = int(filtered[0].get("mcnt") or 0)
            second_mcnt = int(filtered[1].get("mcnt") or 0)
            if 0 < newest_mcnt < typical_mcnt and second_mcnt >= typical_mcnt:
                filtered = filtered[1:]
        if len(filtered) < 4:
            continue
        recent_slice = filtered[:3]
        prev_slice = filtered[3:7]
        if not prev_slice:
            continue
        avg_rec = sum(float(r["milk_kg"]) for r in recent_slice) / len(recent_slice)
        avg_prev = sum(float(r["milk_kg"]) for r in prev_slice) / len(prev_slice)
        if ctx[tag].get("daily_yield") is None:
            ctx[tag]["daily_yield"] = float(filtered[0]["milk_kg"])
        if avg_prev <= 0.5 and avg_rec <= 0.5:
            continue
        delta_l = avg_rec - avg_prev
        delta_pct = (delta_l / avg_prev * 100.0) if avg_prev > 0.5 else 0.0
        if delta_pct >= 6.0 and delta_l >= 1.5:
            direction, lbl = "up", "עולה"
            summary = f"חלב עולה בשבוע האחרון (+{delta_l:.1f} ל׳, +{delta_pct:.0f}% · ממוצע {avg_rec:.1f} ל׳)"
        elif delta_pct <= -6.0 and delta_l <= -1.5:
            direction, lbl = "down", "יורד"
            summary = f"חלב יורד בשבוע האחרון ({delta_l:.1f} ל׳, {delta_pct:.0f}% · ממוצע {avg_rec:.1f} ל׳)"
        else:
            direction, lbl = "stable", "יציב"
            summary = f"חלב יציב בשבוע האחרון (ממוצע {avg_rec:.1f} ל׳)"
        ctx[tag]["milk_trend"] = {
            "direction": direction,
            "label": lbl,
            "summary": summary,
            "recent_avg": round(avg_rec, 1),
            "prev_avg": round(avg_prev, 1),
            "delta_l": round(delta_l, 1),
            "delta_pct": round(delta_pct, 0),
        }

    # Format concise Smart Brief for Vet (strictly <= 15 words)
    for tag, c in ctx.items():
        parts = []
        parts.append(f"תחלובה {c['lactation']}" if c.get("lactation") is not None else "תחלובה —")
        if c.get("dim") is not None:
            parts.append(f"{c['dim']} מהמלטה")
        if c.get("days_preg") and int(c["days_preg"]) > 0:
            parts.append(f"{c['days_preg']} בהריון")
        elif c.get("days_insem") and int(c["days_insem"]) > 0:
            parts.append(f"{c['days_insem']} מהזרעה")
        elif c.get("gyn"):
            parts.append(str(c["gyn"]).strip())
        if c.get("daily_yield") is not None:
            parts.append(f"חלב {c['daily_yield']:.0f}")

        tail = f"עבר: {c['recent_events'][0]}" if c["recent_events"] else "ללא אבחנות חריגות"
        brief = f"{', '.join(parts)}. {tail}"
        words = brief.split()
        if len(words) > 15:
            brief = " ".join(words[:15])
        c["smart_brief"] = brief

    return ctx


@router.get("/state-version")
def vet_state_version(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT version, updated_at FROM app_state_versions WHERE farm_id=%s AND app_key='vet';", (farm_id,))
            row = cur.fetchone()
            return {
                "farm_id": farm_id,
                "version": int(row["version"]) if row else 1,
                "updated_at": row["updated_at"].isoformat() if row and row.get("updated_at") else None,
            }
    finally:
        conn.close()


@router.get("/catalogs")
def vet_catalogs(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    cached = _cache_get(farm_id, "catalogs", ttl_sec=300.0)
    if cached is not None:
        return cached
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            _ensure_vet_sync_cols(cur, farm_id)
            cur.execute("""
                SELECT item_code, item_name, row_data
                FROM farm_reference_rows
                WHERE table_key = 'diagnoses' AND COALESCE(is_active, TRUE) = TRUE
                ORDER BY item_name;
            """)
            diagnoses = [
                {"code": r["item_code"], "name": r["item_name"], "topic": (r["row_data"] or {}).get("נושא")}
                for r in cur.fetchall() if r.get("item_name")
            ]
            cur.execute("""
                SELECT item_code, item_name, row_data
                FROM farm_reference_rows
                WHERE table_key = 'medical_treatments' AND COALESCE(is_active, TRUE) = TRUE
                ORDER BY item_name;
            """)
            treatments = [{"code": r["item_code"], "name": r["item_name"]} for r in cur.fetchall() if r.get("item_name")]

            cur.execute("""
                SELECT name,
                       dose AS default_dose,
                       per_day AS times_per_day,
                       default_injections AS default_days,
                       method,
                       allowed_pregnant,
                       noa_code AS noa_drug_code,
                       noa_name AS noa_drug_name
                FROM drug_catalog
                WHERE farm_id = %s AND COALESCE(is_active, TRUE) = TRUE
                ORDER BY (dose IS NOT NULL) DESC, name;
            """, (farm_id,))
            drugs = [dict(r) for r in cur.fetchall()]

            cur.execute("""
                SELECT item_code, item_name
                FROM farm_reference_rows
                WHERE table_key = 'vet_call_reasons' AND COALESCE(is_active, TRUE) = TRUE
                ORDER BY item_name;
            """)
            reasons = [{"code": r["item_code"], "name": r["item_name"]} for r in cur.fetchall() if r.get("item_name")]

            res_obj = {
                "diagnoses": diagnoses,
                "treatments": treatments,
                "drugs": drugs,
                "reasons": reasons,
                "drug_aliases": _DRUG_HEB_ALIASES,
                "sync_treatments": NOA_SYNC_TREATMENTS,
                "voice_dict": {
                    "phrases": _VET_VOICE_PHRASES,
                    "words": _VET_VOICE_WORDS,
                },
            }
            _cache_set(farm_id, "catalogs", res_obj)
            return res_obj
    finally:
        conn.close()


def _trigger_bg_vet_sync(farm_id: str) -> None:
    """Run NOA vet visit sync in a background daemon thread so /overview never blocks."""
    if _cache_get(farm_id, "auto_sync_noa_vet", ttl_sec=180.0) is not None:
        return
    _cache_set(farm_id, "auto_sync_noa_vet", True)

    def _run():
        try:
            c = resolve_farm_db_conn(farm_id)
            try:
                with c.cursor() as cur_cnt:
                    cur_cnt.execute("SELECT COUNT(*) AS cnt FROM vet_visits WHERE farm_id = %s;", (farm_id,))
                    r_cnt = cur_cnt.fetchone()
                    existing_cnt = int((r_cnt["cnt"] if isinstance(r_cnt, dict) else r_cnt[0]) or 0)
                sync_limit = 12 if existing_cnt < 10 else 5
                res = sync_vet_history(farm_id, conn=c, limit_dates=sync_limit, ensure_schema=True)
                if res.get("past_visits_synced") or res.get("past_visit_cows"):
                    _invalidate_vet_cache(farm_id)
                    _cache_set(farm_id, "auto_sync_noa_vet", True)
            finally:
                c.close()
        except Exception:
            logger.exception("[VET_SYNC] Background NOA vet sync failed farm_id=%s", farm_id)

    threading.Thread(target=_run, daemon=True).start()


_HE_WEEKDAYS = {
    0: "שני",
    1: "שלישי",
    2: "רביעי",
    3: "חמישי",
    4: "שישי",
    5: "שבת",
    6: "ראשון",
}


def _short_grp(g: Any) -> str:
    s = _clean_text(g or "")
    if not s:
        return "ללא קב׳"
    mm = re.match(r"^חולבות\s*(\d+)$", s)
    if mm:
        return f"ח{mm.group(1)}"
    return {
        "חולבות": "חול׳", "יבשות": "יב׳", "עגלות הרות": "עג.הר",
        "לול ישן": "לול", "פיטום": "פיט׳", "יונקים": "יונק׳", "יונקים - ישן": "יונק.י",
    }.get(s, s)


def _reason_bucket(raw: Any) -> tuple[str, str]:
    r = _clean_text(raw or "")
    if not r:
        return ("other", "אחר")
    if "הריון" in r or "היריון" in r or "ב.ה" in r:
        return ("preg", "ב.הריון")
    if "אחר המלט" in r or "אחרי המלט" in r or "המלטה" in r:
        return ("postpartum", "אחר המלטה")
    if "יבוש" in r or "ייבוש" in r:
        return ("dry", "לפני ייבוש")
    if "צ.ג" in r or 'צ"ג' in r or "גופני" in r:
        return ("bcs", "צ.ג.")
    if "חוזר" in r or "ספק" in r or "שוב" in r:
        return ("recheck", "ב.חוזרת")
    if any(k in r for k in ("צליע", "טילוף", "רגל", "עטין", "מחלה")):
        return ("clinical", "קליני/צליעה")
    return ("other", "פרטניות/אחר")


def _format_vet_display_name(raw_name: str | None, *, from_noa: bool = False) -> str:
    s = _clean_text(raw_name or "")
    if not s:
        return ""
    s = re.sub(r'^(?:ד["״׳]?ר|דר["״׳]?)\s*', "", s).strip()
    if from_noa and s and not any(bad in s for bad in ("לשכה", "חקלאית", "כללי")):
        parts = [p for p in s.split() if p]
        if len(parts) == 2:
            # NOA stores "LastName FirstName" (e.g. "לוי שלומי") -> "שלומי לוי"
            s = f"{parts[1]} {parts[0]}"
    return s


def _resolve_share_vet_name(cur, farm_id: str, explicit_name: str | None, visit_vet_name: str | None) -> tuple[str, str]:
    raw_explicit = _clean_text(explicit_name or "")
    if raw_explicit:
        disp = _format_vet_display_name(raw_explicit, from_noa=False)
        return (disp, f"שלום ד״ר {disp}" if disp else "שלום ד״ר")

    raw_visit = _clean_text(visit_vet_name or "")
    if raw_visit:
        disp = _format_vet_display_name(raw_visit, from_noa=False)
        return (disp, f"שלום ד״ר {disp}" if disp else "שלום ד״ר")

    cur.execute("""
        SELECT vet_name
        FROM vet_visits
        WHERE farm_id = %s
          AND NULLIF(TRIM(vet_name), '') IS NOT NULL
        ORDER BY visit_date DESC
        LIMIT 1;
    """, (farm_id,))
    row = cur.fetchone()
    if row and _clean_text(row.get("vet_name")):
        disp = _format_vet_display_name(row["vet_name"], from_noa=False)
        return (disp, f"שלום ד״ר {disp}" if disp else "שלום ד״ר")

    cur.execute("""
        SELECT payload->'fields'->>'רופא' AS doc
        FROM events_ledger
        WHERE source_system = 'NOA_EVENTS'
          AND NULLIF(TRIM(payload->'fields'->>'רופא'), '') IS NOT NULL
          AND TRIM(payload->'fields'->>'רופא') NOT LIKE '%%לשכה%%'
          AND TRIM(payload->'fields'->>'רופא') NOT LIKE '%%חקלאית%%'
        ORDER BY event_date DESC
        LIMIT 1;
    """)
    nrow = cur.fetchone()
    if nrow and _clean_text(nrow.get("doc")):
        disp = _format_vet_display_name(nrow["doc"], from_noa=True)
        return (disp, f"שלום ד״ר {disp}" if disp else "שלום ד״ר")

    return ("", "שלום ד״ר")


def _fmt_cow_list_for_wa(items: list[str], limit: int = 8) -> str:
    if not items:
        return ""
    if len(items) <= limit:
        return ", ".join(items)
    return ", ".join(items[:limit]) + f" ועוד {len(items) - limit}"


def _build_vet_share_message(
    cur,
    farm_id: str,
    vdate: dt.date,
    share_url: str,
    exp_dt: dt.datetime,
    explicit_vet_name: str | None = None,
) -> tuple[str, str, str, dict[str, Any]]:
    meta = _get_farm_meta(farm_id) or {}
    farm_name_raw = _clean_text(meta.get("farm_name") or "") or f"משק {farm_id}"
    farm_loc = f"ב{farm_name_raw}" if farm_name_raw.startswith(("רפת", "משק")) else f"ברפת {farm_name_raw}"

    cur.execute("SELECT status, vet_name FROM vet_visits WHERE farm_id=%s AND visit_date=%s;", (farm_id, vdate))
    vmeta = cur.fetchone() or {}
    vet_disp, vet_greeting = _resolve_share_vet_name(cur, farm_id, explicit_vet_name, vmeta.get("vet_name"))

    cur.execute("""
        SELECT vc.cow_number,
               COALESCE(NULLIF(TRIM(vc.group_num), ''), NULLIF(TRIM(c.current_group), ''), '') AS grp,
               vc.reason,
               vc.visit_type,
               vc.status,
               COALESCE(vc.caught, FALSE) AS caught,
               COALESCE(vc.needs_followup, FALSE) AS needs_followup,
               COALESCE(vc.send_to_trim, FALSE) AS send_to_trim,
               COALESCE(vc.sync_candidate, FALSE) AS sync_candidate,
               vc.sync_approved
        FROM vet_visit_cows vc
        LEFT JOIN LATERAL (
            SELECT cms.current_group
            FROM animals a
            JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
            WHERE a.farm_tag = vc.cow_number
            ORDER BY (cms.herd_status = 'ACTIVE') DESC
            LIMIT 1
        ) c ON TRUE
        WHERE vc.farm_id = %s
          AND vc.visit_date = %s
          AND COALESCE(vc.is_deleted, FALSE) = FALSE
        ORDER BY vc.group_num NULLS LAST, vc.cow_number;
    """, (farm_id, vdate))
    crows = [dict(r) for r in cur.fetchall()]

    cur.execute("SELECT cow_number FROM vet_followup_summons WHERE farm_id = %s AND status = 'pending';", (farm_id,))
    pending_fu_tags = {str(r["cow_number"]) for r in cur.fetchall()}

    cur.execute("SELECT active_cows FROM afimilk_live_feed_status WHERE feed_key IN ('DISTRESS', 'HEALTH_ANOMALIES');")
    distress_tags: set[str] = set()
    for fr in cur.fetchall():
        for item in (fr.get("active_cows") or []):
            t = str(item.get("farm_tag") or item.get("cow_number") or "").strip()
            if t:
                distress_tags.add(t)

    total_cows = len(crows)
    completed_cows = sum(1 for r in crows if r.get("status") == "completed")
    caught_cows = sum(1 for r in crows if r.get("caught"))
    pending_cows = total_cows - completed_cows

    grp_counts: dict[str, int] = {}
    rsn_counts: dict[str, int] = {}
    distress_list: list[str] = []
    followup_list: list[str] = []
    manual_list: list[str] = []
    sync_list: list[str] = []
    trim_list: list[str] = []

    for cr in crows:
        cn = str(cr["cow_number"] or "").strip()
        sh_g = _short_grp(cr.get("grp"))
        grp_counts[sh_g] = grp_counts.get(sh_g, 0) + 1

        raw_r = _clean_text(cr.get("reason") or "")
        rk, rlbl = _reason_bucket(raw_r)
        # Keep descriptive unbucketed clinical reason text if clear (e.g. "בעיות עיכול")
        if rk == "other" and raw_r and raw_r not in ("אחר", "בדיקה כללית", "פרטניות/אחר"):
            rsn_label = raw_r
        else:
            rsn_label = rlbl
        rsn_counts[rsn_label] = rsn_counts.get(rsn_label, 0) + 1

        is_dist = cn in distress_tags
        is_fu = bool(cr.get("needs_followup") or cn in pending_fu_tags or cr.get("visit_type") == "חוזר")
        is_manual = bool(cr.get("visit_type") == "ידני")

        if is_dist:
            distress_list.append(f"#{cn}")
        if is_fu:
            note = f" ({raw_r})" if raw_r and raw_r != "בדיקת הריון" else (" (ב.הריון)" if raw_r == "בדיקת הריון" else "")
            followup_list.append(f"#{cn}{note}")
        elif is_manual and not is_dist:
            note = f" ({raw_r})" if raw_r else ""
            manual_list.append(f"#{cn}{note}")
        if cr.get("sync_candidate") and cr.get("sync_approved") is not False:
            sync_list.append(f"#{cn}")
        if cr.get("send_to_trim"):
            trim_list.append(f"#{cn}")

    today_il = _today_il()
    wd = _HE_WEEKDAYS.get(vdate.weekday(), "")
    d_disp = vdate.strftime("%d/%m/%Y")
    if vdate == today_il + dt.timedelta(days=1):
        when_phrase = f"מחר (יום {wd}, {d_disp})"
    elif vdate == today_il:
        when_phrase = f"היום (יום {wd}, {d_disp})"
    else:
        when_phrase = f"בתאריך {d_disp} (יום {wd})"

    lines = [
        f"{vet_greeting},",
        f"להלן פירוט ביקור הווטרינר {when_phrase} {farm_loc}:",
        "",
    ]

    if total_cows > 0:
        lines.append(f"📋 *תקציר הביקור — בביקור נבדוק {total_cows} פרות:*")
        if completed_cows > 0 or caught_cows > 0:
            st_parts = []
            if caught_cows > 0:
                st_parts.append(f"{caught_cows} נתפסו")
            if completed_cows > 0:
                st_parts.append(f"{completed_cows} טופלו")
            if pending_cows > 0 and completed_cows > 0:
                st_parts.append(f"{pending_cows} ממתינות")
            if st_parts:
                lines.append("• *מצב נוכחי:* " + " · ".join(st_parts))
        if grp_counts:
            grp_str = ", ".join(f"{g} ({c})" for g, c in sorted(grp_counts.items(), key=lambda kv: (-kv[1], kv[0])))
            lines.append(f"• *חלוקה לקבוצות:* {grp_str}")
        if rsn_counts:
            top_rsns = sorted(rsn_counts.items(), key=lambda kv: (-kv[1], kv[0]))
            rsn_str = ", ".join(f"{c} {lbl}" for lbl, c in top_rsns[:6])
            if len(top_rsns) > 6:
                rest = sum(c for _, c in top_rsns[6:])
                rsn_str += f", ועוד {rest}"
            lines.append(f"• *סיבות עיקריות:* {rsn_str}")

        highlights: list[str] = []
        if distress_list:
            highlights.append(f"• 🔴 *מצוקה / חריגה ({len(distress_list)}):* {_fmt_cow_list_for_wa(distress_list)}")
        if followup_list:
            highlights.append(f"• 🔁 *זימון חוזר ({len(followup_list)}):* {_fmt_cow_list_for_wa(followup_list)}")
        if manual_list:
            highlights.append(f"• 🩺 *פרטניות / תוספות ידניות ({len(manual_list)}):* {_fmt_cow_list_for_wa(manual_list)}")
        if sync_list:
            highlights.append(f"• 🔄 *מועמדות לסינכרון ({len(sync_list)}):* {_fmt_cow_list_for_wa(sync_list)}")
        if trim_list:
            highlights.append(f"• ✂️ *הפניה לטילוף ({len(trim_list)}):* {_fmt_cow_list_for_wa(trim_list)}")
        if highlights:
            lines.append("")
            lines.append("⚠️ *דגשים לביקור:*")
            lines.extend(highlights)
    else:
        lines.append("📋 הביקור נפתח וכרגע טרם שובצו אליו פרות.")

    exp_disp = exp_dt.strftime("%d/%m %H:%M")
    lines.extend([
        "",
        f"🔗 *קישור לביקור ולכרטיסי הפרות* (תקף ל־72 שעות, עד {exp_disp}):",
        share_url,
        "💻 בקישור ניתן לצפות ברשימה המלאה ובכרטיסי הפרות (גרפי ייצור, צליעה והיסטוריה) ולתעד בדיקות ישירות מהנייד.",
    ])

    summary_payload = {
        "total_cows": total_cows,
        "caught_cows": caught_cows,
        "completed_cows": completed_cows,
        "groups": [{"short": g, "count": c} for g, c in sorted(grp_counts.items(), key=lambda kv: (-kv[1], kv[0]))],
        "reasons": [{"label": lbl, "count": c} for lbl, c in sorted(rsn_counts.items(), key=lambda kv: (-kv[1], kv[0]))],
        "distress_count": len(distress_list),
        "followup_count": len(followup_list),
        "manual_count": len(manual_list),
        "sync_count": len(sync_list),
        "trim_count": len(trim_list),
    }
    return ("\n".join(lines), vet_disp, farm_name_raw, summary_payload)


@router.get("/overview")
def vet_home_overview(farm_id: str, request: Request):
    """Home overview: separates active/new visits from pending repeat-followup summons and 10+ historical completed visits."""
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    _trigger_bg_vet_sync(farm_id)
    cached = _cache_get(farm_id, "overview", ttl_sec=45.0)
    if cached is not None:
        return cached
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            _ensure_vet_sync_cols(cur, farm_id)
            cur.execute("""
                SELECT
                    v.visit_id::text AS visit_id,
                    v.visit_date,
                    v.vet_name,
                    v.status,
                    v.created_by,
                    COUNT(c.id) FILTER (WHERE COALESCE(c.is_deleted, FALSE) = FALSE) AS total_cows,
                    COUNT(c.id) FILTER (WHERE COALESCE(c.is_deleted, FALSE) = FALSE AND c.status = 'completed') AS completed_cows,
                    COUNT(c.id) FILTER (WHERE COALESCE(c.is_deleted, FALSE) = FALSE AND c.status IN ('pending', 'in_progress')) AS pending_cows,
                    COUNT(c.id) FILTER (WHERE COALESCE(c.is_deleted, FALSE) = FALSE AND COALESCE(c.caught, FALSE) = TRUE) AS caught_cows,
                    COUNT(c.id) FILTER (WHERE COALESCE(c.is_deleted, FALSE) = FALSE AND jsonb_array_length(c.diagnoses_json) > 0) AS documented_cows
                FROM vet_visits v
                LEFT JOIN vet_visit_cows c ON c.visit_id = v.visit_id
                WHERE v.farm_id = %s
                GROUP BY v.visit_id
                ORDER BY v.visit_date DESC
                LIMIT 30;
            """, (farm_id,))
            visits = []
            for r in cur.fetchall():
                d = dict(r)
                d["visit_date"] = d["visit_date"].isoformat() if d.get("visit_date") else None
                visits.append(d)

            active_visits = [v for v in visits if v["status"] == "active"]
            active_visit = active_visits[0] if active_visits else None
            past_visits = [v for v in visits if v["status"] != "active"]

            # Batch compute live NOA reporting status for every listed visit
            from backend.noa_outbox_api import ensure_outboxes_verified
            ensure_outboxes_verified(cur, farm_id)
            visit_dates = [dt.date.fromisoformat(v["visit_date"]) for v in visits if v.get("visit_date")]
            noa_stats_map: dict[str, dict[str, int]] = {}
            if visit_dates:
                cur.execute("""
                    WITH doc_cows AS (
                        SELECT vc.visit_date, vc.cow_number,
                               (jsonb_array_length(vc.diagnoses_json) = 1
                                AND UPPER(COALESCE(vc.diagnoses_json->>0,'')) IN ('נבדקה', 'בסדר')
                                AND jsonb_array_length(vc.treatments_json) = 0
                                AND vc.vet_bcs IS NOT NULL) AS is_pure_bcs
                        FROM vet_visit_cows vc
                        WHERE vc.farm_id = %s
                          AND vc.visit_date = ANY(%s)
                          AND COALESCE(vc.is_deleted, FALSE) = FALSE
                          AND (jsonb_array_length(vc.diagnoses_json) > 0
                               OR jsonb_array_length(vc.treatments_json) > 0
                               OR vc.vet_bcs IS NOT NULL
                               OR vc.needs_followup OR vc.send_to_trim OR vc.sync_candidate)
                    ),
                    noa_ev AS (
                        SELECT e.event_date::date AS vdate, a.farm_tag AS cow_number,
                               BOOL_OR(e.event_category = 'DIAG_TREAT') AS has_dt,
                               BOOL_OR(
                                   e.event_category = 'BCS'
                                   OR (e.event_category = 'NOA_EVENT'
                                       AND COALESCE(e.payload->>'event_type', e.payload->'fields'->>'סוג ארוע', '') = 'מצב גופני')
                               ) AS has_bcs
                        FROM events_ledger e
                        JOIN animals a ON a.animal_uuid = e.animal_uuid
                        WHERE e.event_date::date = ANY(%s)
                          AND COALESCE(e.source_system, '') = 'NOA_EVENTS'
                          AND COALESCE(e.payload->>'source_app', '') <> 'BakAI-II Vet'
                          AND (e.event_category IN ('DIAG_TREAT', 'BCS')
                               OR (e.event_category = 'NOA_EVENT'
                                   AND COALESCE(e.payload->>'event_type', e.payload->'fields'->>'סוג ארוע', '') = 'מצב גופני'))
                        GROUP BY 1, 2
                    ),
                    ob AS (
                        SELECT DISTINCT visit_date, cow_number
                        FROM noa_vet_outbox
                        WHERE farm_id = %s AND visit_date = ANY(%s) AND status IN ('sent', 'verified')
                    )
                    SELECT d.visit_date::text AS vd,
                           COUNT(*) AS doc_cows,
                           COUNT(*) FILTER (
                               WHERE COALESCE(ne.has_dt, FALSE)
                                  OR (d.is_pure_bcs AND COALESCE(ne.has_bcs, FALSE))
                                  OR ob.cow_number IS NOT NULL
                           ) AS done_cows
                    FROM doc_cows d
                    LEFT JOIN noa_ev ne ON ne.vdate = d.visit_date AND ne.cow_number = d.cow_number
                    LEFT JOIN ob ON ob.visit_date = d.visit_date AND ob.cow_number = d.cow_number
                    GROUP BY d.visit_date;
                """, (farm_id, visit_dates, visit_dates, farm_id, visit_dates))
                for sr in cur.fetchall():
                    noa_stats_map[sr["vd"]] = {
                        "doc": int(sr["doc_cows"] or 0),
                        "done": int(sr["done_cows"] or 0),
                    }
            for v in visits:
                st = noa_stats_map.get(v.get("visit_date") or "", {"doc": 0, "done": 0})
                v["noa_doc_cows"] = st["doc"]
                v["noa_done_cows"] = st["done"]
                v["noa_pending_cows"] = max(0, st["doc"] - st["done"])

            cur.execute("""
                SELECT summon_id::text AS summon_id, cow_number, target_date, source_diag_date,
                       reason, summon_kind, status, added_visit_date
                FROM vet_followup_summons
                WHERE farm_id = %s
                ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'added' THEN 1 ELSE 2 END,
                         target_date DESC, cow_number
                LIMIT 100;
            """, (farm_id,))
            followups_raw = [dict(r) for r in cur.fetchall()]
            f_ctx = _build_cow_clinical_context(cur, [f["cow_number"] for f in followups_raw])
            followups = []
            for f in followups_raw:
                f["target_date"] = f["target_date"].isoformat() if f.get("target_date") else None
                f["source_diag_date"] = f["source_diag_date"].isoformat() if f.get("source_diag_date") else None
                f["added_visit_date"] = f["added_visit_date"].isoformat() if f.get("added_visit_date") else None
                cctx = f_ctx.get(f["cow_number"], {})
                f["group_num"] = cctx.get("group")
                f["smart_brief"] = cctx.get("smart_brief") or ""
                f["lactation"] = cctx.get("lactation")
                f["dim"] = cctx.get("dim")
                followups.append(f)

            # Active distress / anomalies from Afimilk
            cur.execute("""
                SELECT feed_key, last_report_at, active_count, active_cows
                FROM afimilk_live_feed_status
                WHERE feed_key IN ('DISTRESS', 'HEALTH_ANOMALIES');
            """)
            distress = []
            seen_d = set()
            for r in cur.fetchall():
                fk = r["feed_key"]
                for item in (r.get("active_cows") or []):
                    tag = str(item.get("farm_tag") or item.get("cow_number") or "").strip()
                    if not tag or tag in seen_d:
                        continue
                    seen_d.add(tag)
                    distress.append({
                        "cow_number": tag,
                        "group_num": item.get("group_no") or item.get("group"),
                        "alert": item.get("alert_code") or ("מצוקה חיה" if fk == "DISTRESS" else "חריגת בריאות"),
                        "source": fk,
                    })

            distress_tags = {str(d["cow_number"]) for d in distress}
            pending_fu_tags = {str(f["cow_number"]) for f in followups if f.get("status") == "pending"}

            if active_visits:
                active_ids = [av["visit_id"] for av in active_visits]
                cur.execute("""
                    SELECT vc.visit_id::text AS visit_id,
                           vc.cow_number,
                           COALESCE(NULLIF(TRIM(vc.group_num), ''), NULLIF(TRIM(c.current_group), ''), '') AS grp,
                           vc.reason,
                           vc.status,
                           COALESCE(vc.needs_followup, FALSE) AS needs_followup,
                           COALESCE(vc.send_to_trim, FALSE) AS send_to_trim,
                           COALESCE(vc.sync_candidate, FALSE) AS sync_candidate,
                           vc.sync_approved
                    FROM vet_visit_cows vc
                    LEFT JOIN LATERAL (
                        SELECT cms.current_group
                        FROM animals a
                        JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
                        WHERE a.farm_tag = vc.cow_number
                        ORDER BY (cms.herd_status = 'ACTIVE') DESC
                        LIMIT 1
                    ) c ON TRUE
                    WHERE vc.visit_id::text = ANY(%s)
                      AND COALESCE(vc.is_deleted, FALSE) = FALSE;
                """, (active_ids,))
                by_vid: dict[str, list[dict[str, Any]]] = {}
                for cr in cur.fetchall():
                    by_vid.setdefault(cr["visit_id"], []).append(dict(cr))
                for av in active_visits:
                    crows = by_vid.get(av["visit_id"], [])
                    grp_counts: dict[str, tuple[str, int]] = {}
                    rsn_counts: dict[str, tuple[str, int]] = {}
                    d_cnt = fu_cnt = trim_cnt = sync_cnt = 0
                    for cr in crows:
                        cn = str(cr["cow_number"] or "")
                        raw_g = cr.get("grp") or ""
                        sh_g = _short_grp(raw_g)
                        prev_g = grp_counts.get(sh_g)
                        grp_counts[sh_g] = (raw_g or sh_g, (prev_g[1] if prev_g else 0) + 1)

                        rk, rlbl = _reason_bucket(cr.get("reason"))
                        prev_r = rsn_counts.get(rk)
                        rsn_counts[rk] = (rlbl, (prev_r[1] if prev_r else 0) + 1)

                        if cn in distress_tags:
                            d_cnt += 1
                        if cr.get("needs_followup") or cn in pending_fu_tags:
                            fu_cnt += 1
                        if cr.get("send_to_trim"):
                            trim_cnt += 1
                        if cr.get("sync_candidate") and cr.get("sync_approved") is not False:
                            sync_cnt += 1

                    av["executive_summary"] = {
                        "groups": [
                            {"short": sg, "group": rg, "count": cnt}
                            for sg, (rg, cnt) in sorted(grp_counts.items(), key=lambda kv: (-kv[1][1], kv[0]))
                        ],
                        "reasons": [
                            {"key": rk, "label": rlbl, "count": cnt}
                            for rk, (rlbl, cnt) in sorted(rsn_counts.items(), key=lambda kv: -kv[1][1])
                        ],
                        "distress_count": d_cnt,
                        "followup_count": fu_cnt,
                        "trim_count": trim_cnt,
                        "sync_count": sync_cnt,
                        "noa_pending": int(av.get("noa_pending_cows") or 0),
                    }

            res_ov = {
                "farm_id": farm_id,
                "today": _today_il().isoformat(),
                "active_visit": active_visit,
                "active_visits": active_visits,
                "past_visits": past_visits,
                "followups": followups,
                "distress": distress,
            }
            _cache_set(farm_id, "overview", res_ov)
            return res_ov
    finally:
        conn.close()


@router.get("/visits")
def list_vet_visits(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            _ensure_vet_sync_cols(cur, farm_id)
            cur.execute("""
                SELECT
                    v.visit_id::text AS visit_id,
                    v.visit_date,
                    v.vet_name,
                    v.status,
                    COUNT(c.id) FILTER (WHERE COALESCE(c.is_deleted, FALSE) = FALSE) AS total_cows,
                    COUNT(c.id) FILTER (WHERE COALESCE(c.is_deleted, FALSE) = FALSE AND c.status = 'completed') AS completed_cows,
                    COUNT(c.id) FILTER (WHERE COALESCE(c.is_deleted, FALSE) = FALSE AND c.status IN ('pending', 'in_progress')) AS pending_cows
                FROM vet_visits v
                LEFT JOIN vet_visit_cows c ON c.visit_id = v.visit_id
                WHERE v.farm_id = %s
                GROUP BY v.visit_id
                ORDER BY v.visit_date DESC
                LIMIT 30;
            """, (farm_id,))
            visits = []
            for r in cur.fetchall():
                d = dict(r)
                d["visit_date"] = d["visit_date"].isoformat() if d.get("visit_date") else None
                visits.append(d)
            return {"farm_id": farm_id, "visits": visits, "today": _today_il().isoformat()}
    finally:
        conn.close()


class CreateVisitBody(BaseModel):
    visit_date: str | None = None
    vet_name: str | None = None


@router.post("/visits")
def create_or_open_visit(farm_id: str, body: CreateVisitBody, request: Request):
    sess = require_farm_access(request, farm_id, allow_worker=True)
    vdate = _parse_date(body.visit_date)
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            _ensure_vet_sync_cols(cur, farm_id)
            cur.execute("""
                INSERT INTO vet_visits (farm_id, visit_date, vet_name, status, created_by)
                VALUES (%s, %s, NULLIF(%s,''), 'active', %s)
                ON CONFLICT (farm_id, visit_date) DO UPDATE SET
                    vet_name = COALESCE(NULLIF(EXCLUDED.vet_name,''), vet_visits.vet_name),
                    updated_at = NOW()
                RETURNING visit_id::text AS visit_id, visit_date, vet_name, status;
            """, (farm_id, vdate, _clean_text(body.vet_name), sess.get("label") or "vet_app"))
            v = dict(cur.fetchone())
            v["visit_date"] = v["visit_date"].isoformat()
            _bump_version(cur, farm_id, "vet")
        conn.commit()
        return v
    finally:
        conn.close()


class ShareLinkBody(BaseModel):
    vet_name: str | None = None


@router.post("/visits/{visit_date}/share-link")
def generate_vet_share_link(farm_id: str, visit_date: str, request: Request, body: ShareLinkBody | None = None):
    """Generate a 72-hour external Vet link with full access to this visit & a rich WhatsApp summary draft."""
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=False)
    vdate = _parse_date(visit_date)
    tok, exp = create_vet_share_token(farm_id, vdate.isoformat(), ttl_seconds=72 * 3600)
    xf_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    base = str(request.base_url).rstrip("/")
    if xf_proto == "https" and base.startswith("http://"):
        base = "https://" + base[len("http://"):]
    share_url = f"{base}/app/vet/?farm={farm_id}&date={vdate.isoformat()}&share={tok}"
    exp_dt = dt.datetime.fromtimestamp(exp, IL_TZ)

    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            _ensure_vet_sync_cols(cur, farm_id)
            wa_msg, vet_disp, farm_name_raw, summary_payload = _build_vet_share_message(
                cur, farm_id, vdate, share_url, exp_dt, explicit_vet_name=(body.vet_name if body else None)
            )
    finally:
        conn.close()

    return {
        "ok": True,
        "visit_date": vdate.isoformat(),
        "share_url": share_url,
        "expires_at": exp_dt.isoformat(),
        "ttl_hours": 72,
        "farm_name": farm_name_raw,
        "vet_name": vet_disp,
        "whatsapp_message": wa_msg,
        "summary": summary_payload,
    }


@router.get("/visits/{visit_date}/cows")
def list_visit_cows(farm_id: str, visit_date: str, request: Request):
    sess = require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    is_share = sess.get("role") == "vet_share"
    vdate = _parse_date(visit_date)
    cache_key = f"visit_cows:{vdate.isoformat()}"
    cached = _cache_get(farm_id, cache_key, ttl_sec=20.0)
    if cached is not None:
        return {**cached, "share_mode": is_share} if is_share else cached
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            _ensure_vet_sync_cols(cur, farm_id)
            cur.execute("""
                SELECT
                    vc.id::text AS id,
                    vc.visit_id::text AS visit_id,
                    vc.visit_date,
                    vc.cow_number,
                    vc.group_num,
                    vc.reason,
                    vc.visit_type,
                    vc.diagnoses_json,
                    vc.treatments_json,
                    vc.expected_codes_json,
                    vc.vet_bcs,
                    vc.vet_notes,
                    vc.raw_transcript,
                    vc.smart_brief,
                    vc.primary_recording_id::text AS primary_recording_id,
                    COALESCE(vc.caught, FALSE) AS caught,
                    vc.caught_by,
                    vc.caught_at,
                    COALESCE(vc.catch_irrelevant, FALSE) AS catch_irrelevant,
                    vc.catch_irrelevant_reason,
                    COALESCE(vc.added_in_app, FALSE) AS added_in_app,
                    COALESCE(vc.needs_followup, FALSE) AS needs_followup,
                    COALESCE(vc.send_to_trim, FALSE) AS send_to_trim,
                    COALESCE(vc.sync_candidate, FALSE) AS sync_candidate,
                    vc.sync_approved,
                    vc.sync_treat_name,
                    vc.status,
                    vc.examined_by,
                    vc.examined_at,
                    cl.claimed_by,
                    cl.device_id AS claim_device_id,
                    cl.expires_at AS claim_expires_at
                FROM vet_visit_cows vc
                LEFT JOIN cow_work_claims cl
                  ON cl.farm_id = vc.farm_id
                 AND cl.app_key = 'vet'
                 AND cl.work_date = vc.visit_date
                 AND cl.cow_number = vc.cow_number
                 AND cl.expires_at > NOW()
                WHERE vc.farm_id = %s
                  AND vc.visit_date = %s
                  AND COALESCE(vc.is_deleted, FALSE) = FALSE
                ORDER BY
                    CASE vc.status WHEN 'in_progress' THEN 0 WHEN 'pending' THEN 1 ELSE 2 END,
                    CASE WHEN vc.cow_number ~ '^[0-9]+$' THEN vc.cow_number::bigint ELSE 999999 END,
                    vc.cow_number;
            """, (farm_id, vdate))
            rows = [dict(r) for r in cur.fetchall()]
            ctx_map = _build_cow_clinical_context(cur, [r["cow_number"] for r in rows])

            # Live distress & pending repeat-followup indicators per cow (so visit table & exam badge them directly)
            distress_map: dict[str, str] = {}
            cur.execute("""
                SELECT feed_key, active_cows
                FROM afimilk_live_feed_status
                WHERE feed_key IN ('DISTRESS', 'HEALTH_ANOMALIES');
            """)
            for dr in cur.fetchall():
                fk = dr["feed_key"]
                for item in (dr.get("active_cows") or []):
                    tag = str(item.get("farm_tag") or item.get("cow_number") or "").strip()
                    if tag and tag not in distress_map:
                        distress_map[tag] = str(item.get("alert_code") or ("מצוקה חיה" if fk == "DISTRESS" else "חריגת בריאות")).strip()

            followup_map: dict[str, str] = {}
            cur.execute("""
                SELECT DISTINCT ON (cow_number) cow_number, reason
                FROM vet_followup_summons
                WHERE farm_id = %s AND status = 'pending'
                ORDER BY cow_number, target_date DESC;
            """, (farm_id,))
            for fr in cur.fetchall():
                cn = str(fr["cow_number"] or "").strip()
                if cn:
                    followup_map[cn] = _clean_text(fr.get("reason") or "") or "זימון חוזר ממתין"

            out = []
            for r in rows:
                cctx = ctx_map.get(r["cow_number"], {})
                cn = str(r["cow_number"])
                r["visit_date"] = r["visit_date"].isoformat()
                r["vet_bcs"] = float(r["vet_bcs"]) if r.get("vet_bcs") is not None else None
                r["examined_at"] = r["examined_at"].isoformat() if r.get("examined_at") else None
                r["caught_at"] = r["caught_at"].isoformat() if r.get("caught_at") else None
                r["claim_expires_at"] = r["claim_expires_at"].isoformat() if r.get("claim_expires_at") else None
                r["group_num"] = r.get("group_num") or cctx.get("group")
                r["lactation"] = cctx.get("lactation")
                r["dim"] = cctx.get("dim")
                r["days_insem"] = cctx.get("days_insem")
                r["days_preg"] = cctx.get("days_preg")
                r["insem_count"] = cctx.get("insem_count")
                r["smart_brief"] = cctx.get("smart_brief") or r.get("smart_brief") or ""
                r["daily_yield"] = cctx.get("daily_yield")
                r["milk_trend"] = cctx.get("milk_trend")
                r["recent_events_list"] = cctx.get("recent_events_list") or []
                r["in_distress"] = cn in distress_map
                r["distress_alert"] = distress_map.get(cn) or ""
                r["has_followup_summon"] = bool((cn in followup_map) or r.get("needs_followup"))
                r["followup_reason"] = followup_map.get(cn) or ("לזמן שוב" if r.get("needs_followup") else "")
                r["is_bcs_reason"] = _is_bcs_reason(r.get("reason"))
                r["expected_diagnoses"] = _expected_for_reason(r.get("reason"))
                r["recording_url"] = f"/api/farms/{farm_id}/vet/recordings/{r['primary_recording_id']}" if r.get("primary_recording_id") else None
                out.append(r)

            cur.execute("SELECT status, vet_name FROM vet_visits WHERE farm_id=%s AND visit_date=%s;", (farm_id, vdate))
            vmeta = cur.fetchone() or {}
            cur.execute("SELECT version FROM app_state_versions WHERE farm_id=%s AND app_key='vet';", (farm_id,))
            ver_row = cur.fetchone()
            res_vc = {
                "farm_id": farm_id,
                "visit_date": vdate.isoformat(),
                "visit_status": vmeta.get("status") or "active",
                "vet_name": vmeta.get("vet_name"),
                "version": int(ver_row["version"]) if ver_row else 1,
                "cows": out,
            }
            _cache_set(farm_id, f"visit_cows:{vdate.isoformat()}", res_vc)
            return res_vc
    finally:
        conn.close()


class AddVetCowBody(BaseModel):
    visit_date: str | None = None
    cow_number: str
    reason: str = "בדיקה כללית"
    vet_notes: str | None = None
    caught: bool = False
    preserve_existing_reason: bool = False


class FollowupActionBody(BaseModel):
    visit_date: str | None = None


@router.post("/followups/{summon_id}/add-to-visit")
def add_followup_to_active_visit(farm_id: str, summon_id: str, body: FollowupActionBody, request: Request):
    """Add a repeat-followup cow into an existing active visit (fails cleanly if no active visit exists)."""
    sess = require_farm_access(request, farm_id, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        if body.visit_date:
            vdate = _parse_date(body.visit_date)
            cur.execute("SELECT visit_id::text, visit_date, status FROM vet_visits WHERE farm_id=%s AND visit_date=%s;", (farm_id, vdate))
        else:
            cur.execute("SELECT visit_id::text, visit_date, status FROM vet_visits WHERE farm_id=%s AND status='active' ORDER BY visit_date DESC LIMIT 1;", (farm_id,))
        vrow = cur.fetchone()
        if not vrow or vrow["status"] != "active":
            raise HTTPException(status_code=400, detail="אין כרגע ביקור חדש/פעיל. יש לפתוח ביקור חדש או לייבא ביקור מנעה לפני הוספת פרות לזימון חוזר.")

        cur.execute("SELECT * FROM vet_followup_summons WHERE summon_id=%s::uuid AND farm_id=%s;", (summon_id, farm_id))
        f = cur.fetchone()
        if not f:
            raise HTTPException(status_code=404, detail="זימון חוזר לא נמצא")

        cur.execute("SELECT current_group FROM animals WHERE farm_tag=%s ORDER BY updated_at DESC LIMIT 1;", (f["cow_number"],))
        ar = cur.fetchone()
        grp = ar["current_group"] if ar else None

        cur.execute("""
            INSERT INTO vet_visit_cows (
                visit_id, farm_id, visit_date, cow_number, group_num, reason, visit_type, added_in_app, status
            ) VALUES (%s::uuid, %s, %s, %s, %s, %s, %s, TRUE, 'pending')
            ON CONFLICT (farm_id, visit_date, cow_number) DO UPDATE SET
                reason = EXCLUDED.reason,
                added_in_app = TRUE,
                is_deleted = FALSE,
                updated_at = NOW();
        """, (vrow["visit_id"], farm_id, vrow["visit_date"], f["cow_number"], grp, f.get("reason") or "זימון חוזר", f.get("summon_kind") or "חוזר"))

        cur.execute("""
            UPDATE vet_followup_summons
            SET status = 'added', added_visit_date = %s, updated_at = NOW()
            WHERE summon_id = %s::uuid;
        """, (vrow["visit_date"], summon_id))
        ver = _bump_version(cur, farm_id, "vet")
        conn.commit()
        return {"ok": True, "cow_number": f["cow_number"], "visit_date": vrow["visit_date"].isoformat(), "version": ver}
    finally:
        conn.close()


@router.post("/followups/{summon_id}/dismiss")
def dismiss_followup(farm_id: str, summon_id: str, request: Request):
    require_farm_access(request, farm_id, allow_worker=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute("UPDATE vet_followup_summons SET status='dismissed', updated_at=NOW() WHERE summon_id=%s::uuid AND farm_id=%s;", (summon_id, farm_id))
        ver = _bump_version(cur, farm_id, "vet")
        conn.commit()
        return {"ok": True, "version": ver}
    finally:
        conn.close()


@router.post("/visits/{visit_date}/finish")
def finish_vet_visit(farm_id: str, visit_date: str, request: Request):
    require_farm_access(request, farm_id, allow_worker=True)
    vdate = _parse_date(visit_date)
    conn = resolve_farm_db_conn(farm_id)
    bcs_sync: dict[str, Any] = {}
    bcs_pending_count = 0
    try:
        cur = conn.cursor()
        cur.execute("UPDATE vet_visits SET status='completed', updated_at=NOW() WHERE farm_id=%s AND visit_date=%s;", (farm_id, vdate))
        ver = _bump_version(cur, farm_id, "vet")
        try:
            from backend.robot_bcs_api import sync_vet_visit_bcs_to_outbox

            bcs_sync = sync_vet_visit_bcs_to_outbox(cur, farm_id, vdate)
            cur.execute(
                "SELECT COUNT(*) AS cnt FROM noa_bcs_outbox WHERE farm_id=%s AND eval_date=%s AND source_kind='vet' AND status='pending';",
                (farm_id, vdate),
            )
            r_cnt = cur.fetchone()
            bcs_pending_count = int((r_cnt or {}).get("cnt") or 0)
        except Exception as exc:
            logger.warning("finish_vet_visit BCS sync failed for %s %s: %s", farm_id, vdate, exc)
        conn.commit()
    finally:
        conn.close()

    bcs_job = None
    bcs_auto_dispatched = False
    if bcs_pending_count > 0:
        try:
            from backend.cloud_ops import dispatch_farm_remote_action
            from backend.noa_outbox_api import _find_active_robot_job

            active = _find_active_robot_job(farm_id, ["cloud_bcs_entry.ps1"], "bcs_entry")
            if active:
                bcs_job = active
            else:
                dres = dispatch_farm_remote_action(
                    farm_id,
                    "bcs_entry",
                    params={"eval_date": vdate.isoformat(), "source_kind": "vet"},
                )
                bcs_job = dres.get("job")
                bcs_auto_dispatched = True
        except Exception as exc:
            logger.warning("finish_vet_visit BCS robot dispatch skipped for %s %s: %s", farm_id, vdate, exc)

    return {
        "ok": True,
        "visit_date": vdate.isoformat(),
        "status": "completed",
        "version": ver,
        "bcs_sync": bcs_sync,
        "bcs_pending_count": bcs_pending_count,
        "bcs_auto_dispatched": bcs_auto_dispatched,
        "bcs_robot_job": bcs_job,
    }


class ToggleCatchBody(BaseModel):
    visit_date: str | None = None
    caught: bool | None = None
    catch_irrelevant: bool | None = None
    reason: str | None = None


@router.post("/cows/{cow_number}/toggle-catch")
def toggle_cow_catch(farm_id: str, cow_number: str, body: ToggleCatchBody, request: Request):
    """Toggle catching-sheet mark (קשירה) atomically across all connected devices."""
    sess = require_farm_access(request, farm_id, allow_worker=True)
    vdate = _parse_date(body.visit_date)
    cow = _clean_text(cow_number)
    actor = sess.get("label") or "עובד"
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute("SELECT id::text, COALESCE(caught, FALSE) AS caught FROM vet_visit_cows WHERE farm_id=%s AND visit_date=%s AND cow_number=%s;", (farm_id, vdate, cow))
        r = cur.fetchone()
        if not r:
            raise HTTPException(status_code=404, detail="רשומת פרה לא נמצאה בביקור")
        new_caught = (not r["caught"]) if body.caught is None else bool(body.caught)
        cur.execute("""
            UPDATE vet_visit_cows
            SET caught = %s,
                caught_by = CASE WHEN %s THEN %s ELSE NULL END,
                caught_at = CASE WHEN %s THEN NOW() ELSE NULL END,
                catch_irrelevant = COALESCE(%s, catch_irrelevant),
                catch_irrelevant_reason = COALESCE(%s, catch_irrelevant_reason),
                updated_at = NOW()
            WHERE id = %s::uuid;
        """, (new_caught, new_caught, actor, new_caught, body.catch_irrelevant, body.reason, r["id"]))
        ver = _bump_version(cur, farm_id, "vet")
        conn.commit()
        return {"ok": True, "cow_number": cow, "caught": new_caught, "caught_by": actor if new_caught else None, "version": ver}
    finally:
        conn.close()


@router.post("/cows")
def add_vet_cow(farm_id: str, body: AddVetCowBody, request: Request):
    sess = require_farm_access(request, farm_id, allow_worker=True)
    vdate = _parse_date(body.visit_date)
    cow = _clean_text(body.cow_number)
    if not cow:
        raise HTTPException(status_code=400, detail="נא להזין מספר פרה")
    actor = sess.get("label") or "עובד"
    mark_caught = bool(body.caught)
    keep_reason = bool(body.preserve_existing_reason)
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            _ensure_vet_sync_cols(cur, farm_id)
            cur.execute("""
                INSERT INTO vet_visits (farm_id, visit_date, status, created_by)
                VALUES (%s, %s, 'active', %s)
                ON CONFLICT (farm_id, visit_date) DO UPDATE SET updated_at = NOW()
                RETURNING visit_id::text;
            """, (farm_id, vdate, sess.get("label") or "vet_app"))
            vid = cur.fetchone()["visit_id"]
            cur.execute("SELECT current_group FROM animals WHERE farm_tag=%s ORDER BY updated_at DESC LIMIT 1;", (cow,))
            ar = cur.fetchone()
            grp = ar["current_group"] if ar else None
            cur.execute("""
                INSERT INTO vet_visit_cows (
                    visit_id, farm_id, visit_date, cow_number, group_num, reason, visit_type, vet_notes,
                    added_in_app, deleted_in_app, status, caught, caught_by, caught_at
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, 'ידני', NULLIF(%s,''),
                    TRUE, FALSE, 'pending', %s,
                    CASE WHEN %s THEN %s ELSE NULL END,
                    CASE WHEN %s THEN NOW() ELSE NULL END
                )
                ON CONFLICT (farm_id, visit_date, cow_number) DO UPDATE SET
                    group_num = COALESCE(EXCLUDED.group_num, vet_visit_cows.group_num),
                    reason = CASE
                        WHEN %s AND COALESCE(vet_visit_cows.is_deleted, FALSE) = FALSE AND NULLIF(TRIM(vet_visit_cows.reason), '') IS NOT NULL
                        THEN vet_visit_cows.reason
                        ELSE EXCLUDED.reason
                    END,
                    visit_type = CASE
                        WHEN %s AND COALESCE(vet_visit_cows.is_deleted, FALSE) = FALSE
                        THEN vet_visit_cows.visit_type
                        ELSE 'ידני'
                    END,
                    vet_notes = COALESCE(NULLIF(EXCLUDED.vet_notes, ''), vet_visit_cows.vet_notes),
                    added_in_app = TRUE,
                    is_deleted = FALSE,
                    deleted_in_app = FALSE,
                    status = CASE WHEN COALESCE(vet_visit_cows.is_deleted, FALSE) THEN 'pending' ELSE vet_visit_cows.status END,
                    caught = CASE WHEN %s THEN TRUE WHEN COALESCE(vet_visit_cows.is_deleted, FALSE) THEN FALSE ELSE vet_visit_cows.caught END,
                    caught_by = CASE WHEN %s THEN %s WHEN COALESCE(vet_visit_cows.is_deleted, FALSE) THEN NULL ELSE vet_visit_cows.caught_by END,
                    caught_at = CASE WHEN %s THEN NOW() WHEN COALESCE(vet_visit_cows.is_deleted, FALSE) THEN NULL ELSE vet_visit_cows.caught_at END,
                    updated_at = NOW()
                RETURNING id::text AS id, COALESCE(caught, FALSE) AS caught;
            """, (
                vid, farm_id, vdate, cow, grp, _clean_text(body.reason) or "בדיקה כללית", _clean_text(body.vet_notes),
                mark_caught, mark_caught, actor, mark_caught,
                keep_reason, keep_reason,
                mark_caught, mark_caught, actor, mark_caught,
            ))
            row_ret = cur.fetchone()
            cid = row_ret["id"]
            ver = _bump_version(cur, farm_id, "vet")
        conn.commit()
        return {"id": cid, "cow_number": cow, "visit_date": vdate.isoformat(), "caught": bool(row_ret["caught"]), "version": ver}
    finally:
        conn.close()


class BulkDeleteCowsBody(BaseModel):
    cow_numbers: list[str]


def _soft_delete_visit_cows(cur, farm_id: str, vdate: dt.date, cow_numbers: list[str]) -> tuple[int, int]:
    clean_tags = [_clean_text(c) for c in cow_numbers if _clean_text(c)]
    if not clean_tags:
        return 0, 0
    cur.execute("""
        UPDATE vet_visit_cows
        SET is_deleted = TRUE,
            deleted_in_app = TRUE,
            updated_at = NOW()
        WHERE farm_id = %s
          AND visit_date = %s
          AND cow_number = ANY(%s)
          AND COALESCE(is_deleted, FALSE) = FALSE;
    """, (farm_id, vdate, clean_tags))
    deleted_cnt = cur.rowcount
    cur.execute("""
        DELETE FROM cow_work_claims
        WHERE farm_id = %s AND app_key = 'vet' AND work_date = %s AND cow_number = ANY(%s);
    """, (farm_id, vdate, clean_tags))
    cur.execute("""
        SELECT COUNT(*) AS cnt
        FROM vet_visit_cows
        WHERE farm_id = %s AND visit_date = %s AND COALESCE(is_deleted, FALSE) = FALSE;
    """, (farm_id, vdate))
    rem = int(cur.fetchone()["cnt"])
    return deleted_cnt, rem


@router.delete("/visits/{visit_date}/cows/{cow_number}")
@router.post("/visits/{visit_date}/cows/{cow_number}/delete")
def delete_vet_cow(farm_id: str, visit_date: str, cow_number: str, request: Request):
    require_farm_access(request, farm_id, allow_worker=True)
    vdate = _parse_date(visit_date)
    cow = _clean_text(cow_number)
    if not cow:
        raise HTTPException(status_code=400, detail="cow_number required")
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            deleted_cnt, remaining = _soft_delete_visit_cows(cur, farm_id, vdate, [cow])
            if not deleted_cnt:
                raise HTTPException(status_code=404, detail="הפרה לא נמצאה בביקור")
            ver = _bump_version(cur, farm_id, "vet")
        conn.commit()
        return {"ok": True, "deleted": deleted_cnt, "remaining_cows": remaining, "version": ver}
    finally:
        conn.close()


@router.post("/visits/{visit_date}/cows/bulk-delete")
def bulk_delete_vet_cows(farm_id: str, visit_date: str, body: BulkDeleteCowsBody, request: Request):
    require_farm_access(request, farm_id, allow_worker=True)
    vdate = _parse_date(visit_date)
    clean_tags = [_clean_text(c) for c in (body.cow_numbers or []) if _clean_text(c)]
    if not clean_tags:
        raise HTTPException(status_code=400, detail="יש לבחור לפחות פרה אחת למחיקה")
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            deleted_cnt, remaining = _soft_delete_visit_cows(cur, farm_id, vdate, clean_tags)
            ver = _bump_version(cur, farm_id, "vet")
        conn.commit()
        return {"ok": True, "deleted": deleted_cnt, "remaining_cows": remaining, "version": ver}
    finally:
        conn.close()


@router.delete("/visits/{visit_date}")
@router.post("/visits/{visit_date}/delete")
def delete_empty_vet_visit(farm_id: str, visit_date: str, request: Request):
    """Delete an empty vet visit (only allowed when 0 non-deleted cows remain)."""
    require_farm_access(request, farm_id, allow_worker=True)
    vdate = _parse_date(visit_date)
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT visit_id::text AS visit_id FROM vet_visits WHERE farm_id=%s AND visit_date=%s;", (farm_id, vdate))
            vrow = cur.fetchone()
            if not vrow:
                raise HTTPException(status_code=404, detail="הביקור לא נמצא")
            vid = vrow["visit_id"]
            cur.execute("""
                SELECT COUNT(*) AS cnt
                FROM vet_visit_cows
                WHERE visit_id = %s::uuid AND COALESCE(is_deleted, FALSE) = FALSE;
            """, (vid,))
            active_cnt = int(cur.fetchone()["cnt"])
            if active_cnt > 0:
                raise HTTPException(status_code=400, detail=f"לא ניתן למחוק ביקור עם {active_cnt} פרות פעילות — מחק קודם את הפרות")
            cur.execute("DELETE FROM vet_visit_cows WHERE visit_id = %s::uuid;", (vid,))
            cur.execute("DELETE FROM cow_work_claims WHERE farm_id=%s AND app_key='vet' AND work_date=%s;", (farm_id, vdate))
            cur.execute("DELETE FROM vet_visits WHERE visit_id = %s::uuid;", (vid,))
            ver = _bump_version(cur, farm_id, "vet")
        conn.commit()
        return {"ok": True, "deleted_visit": vdate.isoformat(), "version": ver}
    finally:
        conn.close()


class ClaimCowBody(BaseModel):
    visit_date: str | None = None
    device_id: str | None = None
    worker_name: str | None = None
    force: bool = False


@router.post("/cows/{cow_number}/claim")
def claim_vet_cow(farm_id: str, cow_number: str, body: ClaimCowBody, request: Request):
    sess = require_farm_access(request, farm_id, allow_worker=True)
    vdate = _parse_date(body.visit_date)
    cow = _clean_text(cow_number)
    actor = _clean_text(body.worker_name) or sess.get("label") or "עובד"
    dev = _clean_text(body.device_id) or actor
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM cow_work_claims WHERE expires_at <= NOW();")
            cur.execute("""
                SELECT claimed_by, device_id, expires_at
                FROM cow_work_claims
                WHERE farm_id=%s AND app_key='vet' AND work_date=%s AND cow_number=%s;
            """, (farm_id, vdate, cow))
            existing = cur.fetchone()
            if existing and existing["device_id"] != dev and not body.force:
                raise HTTPException(
                    status_code=409,
                    detail=f"הפרה {cow} תפוסה כרגע על ידי {existing['claimed_by']}",
                )
            cur.execute("""
                INSERT INTO cow_work_claims (farm_id, app_key, work_date, cow_number, claimed_by, device_id, claimed_at, expires_at)
                VALUES (%s, 'vet', %s, %s, %s, %s, NOW(), NOW() + INTERVAL '30 minutes')
                ON CONFLICT (farm_id, app_key, work_date, cow_number) DO UPDATE SET
                    claimed_by = EXCLUDED.claimed_by,
                    device_id = EXCLUDED.device_id,
                    claimed_at = NOW(),
                    expires_at = NOW() + INTERVAL '30 minutes';
            """, (farm_id, vdate, cow, actor, dev))
            cur.execute("""
                UPDATE vet_visit_cows
                SET status = CASE WHEN status = 'pending' THEN 'in_progress' ELSE status END,
                    updated_at = NOW()
                WHERE farm_id=%s AND visit_date=%s AND cow_number=%s;
            """, (farm_id, vdate, cow))
            ver = _bump_version(cur, farm_id, "vet")
        conn.commit()
        return {"ok": True, "cow_number": cow, "claimed_by": actor, "version": ver}
    finally:
        conn.close()


@router.post("/cows/{cow_number}/release")
def release_vet_cow(farm_id: str, cow_number: str, body: ClaimCowBody, request: Request):
    require_farm_access(request, farm_id, allow_worker=True)
    vdate = _parse_date(body.visit_date)
    cow = _clean_text(cow_number)
    dev = _clean_text(body.device_id)
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            if dev and not body.force:
                cur.execute("""
                    DELETE FROM cow_work_claims
                    WHERE farm_id=%s AND app_key='vet' AND work_date=%s AND cow_number=%s AND device_id=%s;
                """, (farm_id, vdate, cow, dev))
            else:
                cur.execute("""
                    DELETE FROM cow_work_claims
                    WHERE farm_id=%s AND app_key='vet' AND work_date=%s AND cow_number=%s;
                """, (farm_id, vdate, cow))
            cur.execute("""
                UPDATE vet_visit_cows
                SET status = CASE WHEN status = 'in_progress' THEN 'pending' ELSE status END,
                    updated_at = NOW()
                WHERE farm_id=%s AND visit_date=%s AND cow_number=%s;
            """, (farm_id, vdate, cow))
            ver = _bump_version(cur, farm_id, "vet")
        conn.commit()
        return {"ok": True, "version": ver}
    finally:
        conn.close()


def _parse_json_block(text: str) -> dict[str, Any]:
    s = (text or "").strip()
    m = re.search(r"\{.*\}", s, re.DOTALL)
    if not m:
        return {}
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


GEMINI_VET_MODELS = [
    "models/gemini-3-flash-preview",
    "models/gemini-3.1-flash-lite",
    "models/gemini-3.1-flash-lite-preview",
]


def _clean_audio_mime(mime_type: str | None) -> str:
    base = (mime_type or "audio/webm").split(";")[0].strip().lower()
    return base if base.startswith("audio/") else "audio/webm"


_VET_VOICE_PHRASES: list[tuple[str, str]] = [
    ("דלקת רכב", "דלקת רחם"),
    ("דלקת רכם", "דלקת רחם"),
    ("דלקת רכבים", "דלקת רחם"),
    ("דלקת רחב", "דלקת רחם"),
    ("שטיפת רכב", "שטיפת רחם"),
    ("שתיפת רחם", "שטיפת רחם"),
    ("שתיפת רכב", "שטיפת רחם"),
    ("רכב נקי", "רחם נקי"),
    ("רכם נקי", "רחם נקי"),
    ("רכב קטן", "רחם קטן"),
    ("רכב מוגדל", "רחם מוגדל"),
    ("רכב בטונוס", "רחם בטונוס"),
    ("לא שרה", "לא הרה"),
    ("לא ערה", "לא הרה"),
    ("לא ארה", "לא הרה"),
    ("לא חרה", "לא הרה"),
    ("לא הראה", "לא הרה"),
    ("הראה עובר", "הרה עובר"),
    ("ערה עובר", "הרה עובר"),
    ("ארה עובר", "הרה עובר"),
    ("עובר יכיד", "עובר יחיד"),
    ("ובר 1", "עובר אחד"),
    ("ובר אחד", "עובר אחד"),
    ("ובר יחיד", "עובר יחיד"),
    ("אובר 1", "עובר אחד"),
    ("אוור 1", "עובר אחד"),
    ("עבר 1", "עובר אחד"),
    ("אובר יחיד", "עובר יחיד"),
    ("אוור יחיד", "עובר יחיד"),
    ("עבר יחיד", "עובר יחיד"),
    ("אובר אחד", "עובר אחד"),
    ("אוור אחד", "עובר אחד"),
    ("עבר אחד", "עובר אחד"),
    ("צמד עוברים", "תאומים"),
    ("שני עוברים", "תאומים"),
    ("דלקת עטים", "דלקת עטין"),
    ("דלקת אתין", "דלקת עטין"),
    ("דלקת עתים", "דלקת עטין"),
    ("דלקת עתיים", "דלקת עטין"),
    ("בא מין", "ב.א. מין"),
    ("ב.ה. מין", "ב.א. מין"),
    ("ב ה מין", "ב.א. מין"),
    ("בי איי מין", "ב.א. מין"),
    ("בריאות מין", "ב.א. מין"),
    ("מין תקנה", "מין תקינה"),
    ("מין תכינה", "מין תקינה"),
    ("מין טקינה", "מין תקינה"),
    ("דלקת רחם התבה", "דלקת רחם הטבה"),
    ("רחם אתבה", "רחם הטבה"),
    ("רחם התבה", "רחם הטבה"),
    ("רחם הטווה", "רחם הטבה"),
    ("גוף צאוב", "גוף צהוב"),
    ("גוך צהוב", "גוף צהוב"),
    ("גוף זאוב", "גוף צהוב"),
    ("גו צהוב", "גוף צהוב"),
    ("גוץ ימין", "ג.צ. ימין"),
    ("גוץ שמאל", "ג.צ. שמאל"),
    ("דקיק ימין", "זקיק ימין"),
    ("דקיק שמאל", "זקיק שמאל"),
    ("עצירת שליח", "עצירת שליה"),
    ("עצירת שליאה", "עצירת שליה"),
    ("הפרעת איכול", "הפרעת עיכול"),
    ("הפרעות איכול", "הפרעת עיכול"),
    ("הפרעת עיקול", "הפרעת עיכול"),
    ("הפרעות עיקול", "הפרעות עיכול"),
    ("בעיות עיקול", "בעיות עיכול"),
    ("בעיית עיקול", "בעיית עיכול"),
    ("בעית עיקול", "בעית עיכול"),
    ("בעיות איכול", "בעיות עיכול"),
    ("כיב סולייה", "כיב סוליה"),
    ("קיו סוליה", "כיב סוליה"),
    ("כיב צוליה", "כיב סוליה"),
    ("היסת קיבה", "היסט קיבה"),
    ("הסט קיבה", "היסט קיבה"),
    ("אסת קיבה", "היסט קיבה"),
    ("מטרי קור", "מטריקור"),
    ("וטרי מוקסין", "וטרימוקסין"),
    ("קטו פרוסול", "קטופרוסול"),
    ("קטו פורסול", "קטופרוסול"),
    ("פרופילין גליקול", "פרופילן גליקול"),
    ("זימון כוזר", "זימון חוזר"),
    ("צ ג", "צ.ג."),
    ("בי סי אס", "צ.ג."),
]

_VET_VOICE_WORDS: list[tuple[str, str]] = [
    ("שרה", "הרה"),
    ("אהרה", "הרה"),
    ("הריום", "הריון"),
    ("עריון", "הריון"),
    ("אריון", "הריון"),
    ("הריו", "הריון"),
    ("תאומיים", "תאומים"),
    ("טאומים", "תאומים"),
    ("ובר", "עובר"),
    ("שיסטה", "ציסטה"),
    ("סיסטה", "ציסטה"),
    ("ציסטא", "ציסטה"),
    ("כיסטה", "ציסטה"),
    ("חיסטה", "ציסטה"),
    ("זקית", "זקיק"),
    ("זקיף", "זקיק"),
    ("לוטלית", "לוטאלית"),
    ("לוטאלי", "לוטאלית"),
    ("רכב", "רחם"),
    ("רכם", "רחם"),
    ("רקם", "רחם"),
    ("מדריטיס", "מטריטיס"),
    ("מתריטיס", "מטריטיס"),
    ("מטרידיס", "מטריטיס"),
    ("שליאה", "שליה"),
    ("אורומטרא", "אורומטרה"),
    ("פיומטרא", "פיומטרה"),
    ("כתוזיס", "קטוזיס"),
    ("כטוזיס", "קטוזיס"),
    ("קטוזי", "קטוזיס"),
    ("קיטוזיס", "קטוזיס"),
    ("קיתוזיס", "קטוזיס"),
    ("קטוסיס", "קטוזיס"),
    ("קטוזה", "קטוזיס"),
    ("קטוז", "קטוזיס"),
    ("למניטיס", "למיניטיס"),
    ("טלוף", "טילוף"),
    ("צליאה", "צליעה"),
    ("עיקול", "עיכול"),
    ("איכול", "עיכול"),
    ("שילשול", "שלשול"),
    ("רימאדיל", "רימדיל"),
    ("רמדיל", "רימדיל"),
    ("לימדיל", "רימדיל"),
    ("רימדים", "רימדיל"),
    ("רמדים", "רימדיל"),
    ("רימדין", "רימדיל"),
    ("רימידל", "רימדיל"),
    ("וטרימוקס", "וטרימוקסין"),
    ("וטרמוקסין", "וטרימוקסין"),
    ("מרבוזיל", "מרבוציל"),
    ("מרבוסיווה", "מרבוציל"),
    ("אקסמל", "אקסנל"),
    ("קטופרוזול", "קטופרוסול"),
    ("קטופרסול", "קטופרוסול"),
    ("נורוצלין", "נורוצילין"),
    ("פרופילין", "פרופילן"),
    ("בוסקוזול", "בוסקוסול"),
    ("קלצימיף", "קלצימיפ"),
    ("לוקסיקם", "לוקסיקום"),
    ("מתימה לסינכרון", "מתאימה לסינכרון"),
    ("מתאים לסינכ'", "מתאימה לסינכרון"),
    ("מתאימה לסינכ'", "מתאימה לסינכרון"),
    ("מועמדת לסינכ'", "מועמדת לסינכרון"),
    ("לסינכ'", "לסינכרון"),
    ("לסנכ'", "לסינכרון"),
    ("לסינחרון", "לסינכרון"),
    ("סינכ'", "סינכרון"),
    ("סינחרון", "סינכרון"),
    ("סנכ'", "סינכרון"),
    ("אובזינק", "אובסינק"),
    ("אופסינק", "אובסינק"),
]

_VET_VOICE_PREFIX_SAFE = {
    "שיסטה", "סיסטה", "ציסטא", "כיסטה", "חיסטה", "זקית", "זקיף",
    "מדריטיס", "מתריטיס", "מטרידיס", "שליאה", "אורומטרא", "פיומטרא",
    "כתוזיס", "כטוזיס", "קטוזי", "קיטוזיס", "קיתוזיס", "קטוסיס", "קטוזה", "קטוז",
    "למניטיס", "טלוף", "צליאה", "עיקול", "איכול", "שילשול",
    "רימאדיל", "רמדיל", "לימדיל", "רימדים", "רמדים", "רימדין", "רימידל", "וטרימוקס", "וטרמוקסין",
    "מרבוזיל", "מרבוסיווה", "אקסמל", "קטופרוזול", "קטופרסול",
    "נורוצלין", "פרופילין", "בוסקוזול", "קלצימיף", "לוקסיקם",
    "סינכ'", "סינחרון", "סנכ'", "אובזינק", "אופסינק",
}

def _build_voice_rule(src: str, dst: str) -> tuple[re.Pattern[str], str]:
    if src in _VET_VOICE_PREFIX_SAFE:
        pre = r"([ובלשכמה]?)"
    elif " " not in src and src in ("שרה", "רכב", "רכם"):
        pre = r"(ו?)"
    else:
        pre = r"()"
    rx = re.compile(rf"(?<![\u0590-\u05ff0-9A-Za-z]){pre}{re.escape(src)}(?![\u0590-\u05ff0-9A-Za-z])")
    return rx, dst

_VET_VOICE_RULES = [_build_voice_rule(src, dst) for src, dst in (_VET_VOICE_PHRASES + _VET_VOICE_WORDS)]


def _normalize_vet_hebrew_text(text: str | None) -> str:
    """Correct common dairy/veterinary Hebrew ASR and typing confusions safely on word boundaries."""
    s = _clean_text(text or "")
    if not s:
        return ""
    for rx, dst in _VET_VOICE_RULES:
        s = rx.sub(lambda m, d=dst: (m.group(1) or "") + d, s)
    return _clean_text(s)


_SILENT_TRANSCRIPT_MARKERS = {
    "", "silent", "[silent]", "(silent)", "no_speech", "[no_speech]", "no speech",
    "אין דיבור", "[אין דיבור]", "(אין דיבור)", "אין דיבור בהקלטה",
    "הקלטה ריקה", "הקלטה שקטה", "לא נשמע דיבור", "לא זוהה דיבור",
    "שקט", "[שקט]", "(שקט)", "...", "…", "-", "--", "---",
}


def _postprocess_vet_transcript(text: str) -> str:
    s = re.sub(r"^\s*(?:\[\s*)?\d{1,2}:\d{2}(?::\d{2})?(?:\s*\])?\s*[-–:]?\s*", "", (text or "").strip())
    s = s.strip().strip('"').strip("'").strip()
    if not s or s.lower().rstrip(".") in _SILENT_TRANSCRIPT_MARKERS:
        return ""
    if "silent" in s.lower() and re.fullmatch(r"[\[\(\s\]\)a-zA-Z_.-]+", s):
        return ""
    return _normalize_vet_hebrew_text(s)


def _store_vet_recording(
    cur, conn, farm_id: str, vdate: dt.date, cow: str, mime_type: str | None, raw_bytes: bytes, duration_sec: float | None, actor: str, set_primary: bool = True
) -> str:
    cur.execute("""
        INSERT INTO vet_voice_recordings (
            farm_id, visit_date, cow_number, mime_type, audio_bytes, duration_sec, created_by
        ) VALUES (%s, %s, %s, %s, %s, %s, %s)
        RETURNING recording_id::text;
    """, (farm_id, vdate, cow, _clean_text(mime_type) or "audio/webm", raw_bytes, duration_sec, actor))
    rec_id = cur.fetchone()["recording_id"]
    if set_primary:
        cur.execute("""
            UPDATE vet_visit_cows
            SET primary_recording_id = %s::uuid,
                updated_at = NOW()
            WHERE farm_id=%s AND visit_date=%s AND cow_number=%s;
        """, (rec_id, farm_id, vdate, cow))
    conn.commit()
    return rec_id


def _gemini_vet_transcribe(audio_b64: str, mime_type: str | None) -> tuple[str, str | None, str | None]:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return "", None, "GEMINI_API_KEY missing"
    prompt = (
        "תמלל אך ורק מילים בעברית שנשמעות בבירור בהקלטת האודיו של בדיקה וטרינרית ברפת חלב. "
        "אל תמציא, אל תשלים, ואל תנחש מילים, אבחנות או ממצאים שאינם נשמעים בבירור באודיו. "
        "אם ההקלטה שקטה, קצרה מדי, או מכילה רק רעשי רקע ללא דיבור אנושי ברור — החזר בדיוק: [SILENT]. "
        "אם יש דיבור ברור, החזר רק את טקסט התמלול הנקי בעברית ללא חותמות זמן (בלי 00:00), ללא גרשיים וללא הסברים."
    )
    payload = {
        "contents": [{"role": "user", "parts": [
            {"inlineData": {"mimeType": _clean_audio_mime(mime_type), "data": audio_b64}},
            {"text": prompt},
        ]}],
        "generationConfig": {"temperature": 0.0},
    }
    headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}
    last_err = ""
    for mpath in GEMINI_VET_MODELS:
        url = urlunparse(("https", "generativelanguage.googleapis.com", f"/v1beta/{mpath}:generateContent", "", "", ""))
        try:
            r = httpx.post(url, headers=headers, json=payload, timeout=22)
            if r.status_code == 200:
                data = r.json()
                txt = "".join(p.get("text", "") for p in data["candidates"][0]["content"].get("parts", []))
                return _postprocess_vet_transcript(txt), mpath, None
            last_err = f"HTTP {r.status_code}: {r.text[:160]}"
        except Exception as exc:
            last_err = str(exc)
    return "", None, last_err


_KEY_NOA_DIAG_HINT = [
    "הריון חיובי", "הריון שלילי", "הריון בספק", "הריון תאומים",
    "דלקת רחם קלה", "דלקת רחם מתונה", "דלקת רחם חמורה", "רחם הטבה",
    "קטוזיס שלילי", "קטוזיס חלש =<1.5", "קטוזיס בינוני", "קטוזיס חזק >= 8",
    "עצירת שליה", "ב.א. מין תקינה", "ציסטה ימין", "ציסטה שמאל",
    "זקיק ימין", "זקיק שמאל", "הפרעת עיכול", "ד.עטין קלינית קלה", "תקינה לפי רפתן",
]

_DRUG_HEB_ALIASES = {
    "רימדיל": "rimadyl",
    "וטרימוקסין": "vetrimoxin",
    "וטרימוקס": "vetrimoxin",
    "קטופרוסול": "ketoprosol",
    "מרבוציל": "marbocyl",
    "מרבוסיל": "marbocyl",
    "מרבוסיווה": "marbosyva veterinary",
    "אקסאנל": "excenel",
    "אקסנל": "excenel",
    "נורודין": "norodine",
    "נורוצילין": "norocillin",
    "אקטיוניס": "actionis",
    "אלמיצין": "alamaycin",
    "אמוקסי": "amoxy la",
    "אלקטרוליט": "electrolit",
    "אלקטרוליטים": "electrolit",
    "פרופילן": "propylene glycol",
    "פרופילן גליקול": "propylene glycol",
    "רקוקאם": "recocam",
    "סודיום": "sodium bicarbonara",
    "ביקרבונט": "sodium bicarbonara",
    "טרקסין": "terrexine",
    "קובקטן": "cobactan",
    "דקסאקל": "dexakal",
    "דקסא קל": "dexakal",
    "בוסקוסול": "buscosol",
    "קלצימיפ": "calcimip",
    "קלצי מיפ": "calcimip",
    "גנטא": "genta",
    "לוקסיקום": "loxicom",
    "אופטיקלוקס": "opticloc",
    "פלוניקסין": "flunixin",
    "אוקסיווט": "oxivet",
    "אוקסי וט": "oxivet",
    "אינטרמר": "intramar lc",
    "מיקוספקטון": "micospectone",
    "פרפין": "liquid paraffin",
}


def _canonicalize_noa_diagnoses(
    diags: list[str], notes_text: str, known_diags: list[str], reason: str = ""
) -> list[str]:
    """Map clinical diagnosis terms deterministically to official NOA catalog names (table 875) + embryo count."""
    known_upper = {d.upper(): d for d in known_diags}
    notes_l = _normalize_vet_hebrew_text(notes_text)
    reason_l = _clean_text(reason)
    out: list[str] = []

    def _add(name: str) -> None:
        canon = known_upper.get(name.upper(), name)
        if canon and canon not in out:
            out.append(canon)

    is_neg_preg = bool(re.search(r"(?:לא\s+הרה|הריון\s+שלילי|שלילי\s+להריון|(?<![\u0590-\u05ff])ריקה(?![\u0590-\u05ff]))", notes_l))
    is_doubt_preg = ("ספק" in notes_l and ("הריון" in notes_l or "ב.ה" in notes_l or "הרה" in notes_l))
    has_twins_notes = bool(re.search(r"(?:תאומים|(?<!\d)2\s*עוברים|עוברים\s*2(?!\d))", notes_l))
    has_single_embryo = bool(
        re.search(r"(?:עובר\s*(?:יחיד|אחד|1)(?![\u0590-\u05ff0-9])|(?<!\d)1\s*עובר(?![\u0590-\u05ff])|(?<![\u0590-\u05ff])יחיד(?![\u0590-\u05ff]))", notes_l)
    ) and not has_twins_notes
    is_postpartum_ctx = any(k in (reason_l + " " + notes_l) for k in ("המלט", "הפלה", "דלקת רחם", "רחם", "א.מין", "א. מין", "שליה"))
    has_clean_genital = bool(
        re.search(r"(?<![\u0590-\u05ff])(?:נקייה|נקיה|רחם\s+נקי|ב\.?\s*א\.?\s*(?:מין\s*)?תקינ\S*|אברי\s*מין\s*תקינים?)(?![\u0590-\u05ff])", notes_l)
    ) and not re.search(r"(?:לא\s+נקי|אינה\s+נקי)", notes_l)

    for raw in diags:
        d = _normalize_vet_hebrew_text(raw)
        if not d:
            continue
        if _has_sync_intent(d) or "סינכ" in d or "סנכרון" in d:
            continue
        if d.upper() in known_upper and d not in ("הריון", "דלקת רחם"):
            _add(known_upper[d.upper()])
            continue

        if "עובר יחיד" in d or "עובר אחד" in d or "עובר 1" in d:
            if not is_neg_preg and "הריון חיובי" not in out:
                _add("הריון חיובי")
            _add("עובר יחיד")
            continue
        if "תאומים" in d:
            if not is_neg_preg and "הריון חיובי" not in out:
                _add("הריון חיובי")
            _add("הריון תאומים")
            continue
        if "ספק" in d and ("הריון" in d or "ב.ה" in d or "הרה" in d):
            _add("הריון בספק")
            continue
        if any(tok in d for tok in ("שלילי", "ריקה", "לא הרה")) and ("הריון" in d or "ריקה" in d or "הרה" in d):
            _add("הריון שלילי")
            continue
        if "הריון" in d or re.search(r"(?<![\u0590-\u05ff])הרה(?![\u0590-\u05ff])", d):
            _add("הריון חיובי")
            continue

        if "דלקת רחם" in d or "מטריטיס" in d:
            if any(w in d for w in ("חמור", "חריפ")) or ("דלקת רחם חמורה" in notes_l or "דלקת רחם חריפה" in notes_l):
                _add("דלקת רחם חמורה")
            elif any(w in d for w in ("בינונ", "מתונ")) or ("דלקת רחם בינונית" in notes_l or "דלקת רחם מתונה" in notes_l):
                _add("דלקת רחם מתונה")
            elif "הטבה" in d:
                _add("רחם הטבה")
            else:
                _add("דלקת רחם קלה")
            continue

        if "קטוז" in d:
            if any(w in d for w in ("שלילי", "ללא", "אין")):
                _add("קטוזיס שלילי")
            elif any(w in d for w in ("חמור", "חזק", "+3")):
                _add("קטוזיס חזק >= 8")
            elif any(w in d for w in ("בינוני", "+2")):
                _add("קטוזיס בינוני")
            else:
                _add("קטוזיס חלש =<1.5")
            continue

        if "שליה" in d or "שלייה" in d:
            _add("עצירת שליה")
            continue
        if ("מין" in d and "תקינ" in d) or d in ("נקייה", "נקיה", "רחם נקי", "ב.א. תקינה", "ב.א תקינה"):
            _add("ב.א. מין תקינה")
            continue
        if "עיכול" in d:
            _add("הפרעת עיכול")
            continue
        if "ציסט" in d:
            if "ימין" in d:
                _add("ציסטה ימין")
            elif "שמאל" in d:
                _add("ציסטה שמאל")
            else:
                _add(d)
            continue
        if "זקיק" in d:
            if "ימין" in d:
                _add("זקיק ימין")
            elif "שמאל" in d:
                _add("זקיק שמאל")
            else:
                _add(d)
            continue

        hit = next((kd for kd in known_diags if d in kd or kd in d), None)
        _add(hit or d)

    # Deterministic notes recovery / enrichment (e.g. single embryo "עובר יחיד" or "הרה" when AI omits it)
    if notes_l:
        if has_twins_notes and not is_neg_preg:
            _add("הריון חיובי")
            _add("הריון תאומים")
        elif has_single_embryo and not is_neg_preg:
            if not is_doubt_preg and "הריון בספק" not in out:
                _add("הריון חיובי")
            _add("עובר יחיד")
        elif not any(x in out for x in ("הריון חיובי", "הריון שלילי", "הריון בספק")):
            if is_neg_preg:
                _add("הריון שלילי")
            elif is_doubt_preg:
                _add("הריון בספק")
            elif re.search(r"(?<![\u0590-\u05ff])(?:הרה|הריון\s+חיובי)(?![\u0590-\u05ff])", notes_l):
                _add("הריון חיובי")

        if has_clean_genital and (is_postpartum_ctx or not any(x in out for x in ("הריון חיובי", "הריון שלילי", "הריון בספק"))):
            _add("ב.א. מין תקינה")

        if not any("קטוזיס" in x for x in out) and "קטוז" in notes_l:
            if any(w in notes_l for w in ("קטוזיס שלילי", "ללא קטוזיס", "אין קטוזיס")):
                _add("קטוזיס שלילי")
            elif any(w in notes_l for w in ("קטוזיס חמור", "קטוזיס חזק")):
                _add("קטוזיס חזק >= 8")
            elif any(w in notes_l for w in ("קטוזיס בינוני", "קטוזיס חיובי")):
                _add("קטוזיס בינוני")
            elif any(w in notes_l for w in ("קטוזיס קל", "קטוזיס חלש")):
                _add("קטוזיס חלש =<1.5")

    return out


_HE_WEEKDAY_MAP = {
    "ראשון": 6, "א": 6, "א'": 6, "א׳": 6,
    "שני": 0, "ב": 0, "ב'": 0, "ב׳": 0,
    "שלישי": 1, "ג": 1, "ג'": 1, "ג׳": 1,
    "רביעי": 2, "ד": 2, "ד'": 2, "ד׳": 2,
    "חמישי": 3, "ה": 3, "ה'": 3, "ה׳": 3,
    "שישי": 4, "ו": 4, "ו'": 4, "ו׳": 4,
    "שבת": 5,
}


def _infer_days_from_hebrew_notes(notes_text: str | None, ref_date: dt.date | None = None) -> int | None:
    """Infer inclusive treatment days from Hebrew phrases like 'עד יום ראשון' or 'ל-4 ימים'."""
    s = _clean_text(notes_text or "")
    if not s:
        return None
    m_wd = re.search(r"עד\s+(?:ליום\s+|יום\s+)(ראשון|שני|שלישי|רביעי|חמישי|שישי|שבת|[אבגדהו]['׳]?)(?![\u0590-\u05ff])", s)
    if m_wd:
        tok = m_wd.group(1)
        target_wd = _HE_WEEKDAY_MAP.get(tok)
        if target_wd is not None:
            base = ref_date or _today_il()
            delta = (target_wd - base.weekday()) % 7
            return max(1, min(30, delta + 1))
    m_cnt = re.search(r"(?:ל[־\-]?\s*|משך\s+)?(\d{1,2})\s+ימים", s)
    if m_cnt:
        n = int(m_cnt.group(1))
        if 1 <= n <= 30:
            return n
    return None


def _match_drug_catalog_row(catalog: list[dict[str, Any]], raw_name: str) -> dict[str, Any] | None:
    q = _clean_text(raw_name).lower()
    if not q:
        return None
    q_base = re.sub(r"[-\s]*\d+(?:\.\d+)?\s*(?:cc|ml|מ\"ל|סמ\"ק|מיל|גר)?$", "", q).strip()
    mapped = next((v for k, v in _DRUG_HEB_ALIASES.items() if k in q), None)
    cands = [c for c in ([mapped] if mapped else []) + [q, q_base] if c]
    for cand in cands:
        for row in catalog:
            nm = (row.get("name") or "").strip().lower()
            noa_nm = (row.get("noa_name") or "").strip().lower()
            if cand == nm or (noa_nm and cand == noa_nm):
                return row
    for cand in cands:
        for row in catalog:
            nm = (row.get("name") or "").strip().lower()
            noa_nm = (row.get("noa_name") or "").strip().lower()
            if (nm and (cand in nm or nm in cand)) or (noa_nm and (cand in noa_nm or noa_nm in cand)):
                return row
    return None


def _drug_family_key(catalog: list[dict[str, Any]], raw_name: str) -> str:
    """Canonical key for deduplicating drug variants (e.g. 'NOROCILLIN-30CC' and 'Norocillin')."""
    dc = _match_drug_catalog_row(catalog, raw_name)
    if dc and dc.get("name"):
        return f"cat:{str(dc['name']).strip().lower()}"
    q = _clean_text(raw_name).lower()
    q_base = re.sub(r"[-\s]*\d+(?:\.\d+)?\s*(?:cc|ml|מ\"ל|סמ\"ק|מיל|גרם|גר)?$", "", q).strip()
    return f"raw:{q_base or q}"


def _dedupe_vet_treatments(catalog: list[dict[str, Any]], treats: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse duplicate drug entries (same active family) while preserving max days and dose."""
    out: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    for t in treats:
        if not isinstance(t, dict):
            continue
        t_name = _clean_text(t.get("treatment") or "")
        drug = _clean_text(t.get("drug") or "")
        if not t_name and not drug:
            continue
        key = _drug_family_key(catalog, drug) if drug else f"txt:{t_name.lower()}"
        days_val = max(1, min(30, int(t.get("days") or 1)))
        item = {
            "treatment": t_name or ("טיפול תרופתי" if drug else ""),
            "drug": drug,
            "dose": _clean_text(t.get("dose") or ""),
            "days": days_val,
            "times_per_day": _clean_text(t.get("times_per_day") or "") or "1",
        }
        if key in seen:
            prev = out[seen[key]]
            prev["days"] = max(int(prev.get("days") or 1), days_val)
            if not prev.get("dose") and item["dose"]:
                prev["dose"] = item["dose"]
            if (not prev.get("treatment") or prev.get("treatment") in ("טיפול", "טיפול תרופתי")) and item["treatment"]:
                prev["treatment"] = item["treatment"]
            continue
        seen[key] = len(out)
        out.append(item)
    return out


def _queue_vet_treatments_to_tasks(
    cur,
    farm_id: str,
    vrow_id: str,
    vdate: dt.date,
    cow: str,
    reason: str,
    clean_notes: str,
    treats: list[dict[str, Any]],
    actor: str,
    *,
    cat_rows: list[dict[str, Any]] | None = None,
    use_inferred_days: bool = False,
) -> int:
    """Write deduplicated vet visit treatments to treatment_tasks and prune removed/duplicate future tasks."""
    if cat_rows is None:
        cur.execute(
            "SELECT name, noa_name, dose, per_day, source_flags->>'image_url' AS image_url FROM drug_catalog WHERE farm_id=%s AND COALESCE(is_active, TRUE)=TRUE;",
            (farm_id,),
        )
        cat_rows = [dict(r) for r in cur.fetchall()]
    deduped = _dedupe_vet_treatments(cat_rows, treats)
    inferred_days = _infer_days_from_hebrew_notes(clean_notes, vdate) if use_inferred_days else None
    queued = 0
    expected_keys: list[str] = []
    for idx, t in enumerate(deduped):
        drug = t.get("drug") or ""
        if not drug:
            continue
        dc = _match_drug_catalog_row(cat_rows, drug) or {}
        dose = t.get("dose") or dc.get("dose") or ""
        tpd = t.get("times_per_day") or dc.get("per_day") or "1"
        days = int(t.get("days") or 1)
        if inferred_days and days <= 1:
            days = inferred_days
        for d_off in range(days):
            inj_date = vdate + dt.timedelta(days=d_off)
            ext_key = f"vet:{farm_id}:{vrow_id}:{idx}:{d_off}"
            expected_keys.append(ext_key)
            cur.execute("""
                INSERT INTO treatment_tasks (
                    farm_id, injection_date, section, cow_number, drug, treatment_type,
                    dose, times_per_day, start_date, end_date, done, source, reason,
                    image_url, notes, external_key, created_by
                ) VALUES (
                    %s, %s, 'treatment', %s, %s, %s,
                    NULLIF(%s,''), NULLIF(%s,''), %s, %s, FALSE, 'vet_visit', %s,
                    %s, %s, %s, %s
                )
                ON CONFLICT (farm_id, external_key) DO UPDATE SET
                    drug = EXCLUDED.drug,
                    treatment_type = EXCLUDED.treatment_type,
                    dose = EXCLUDED.dose,
                    times_per_day = EXCLUDED.times_per_day,
                    start_date = EXCLUDED.start_date,
                    end_date = EXCLUDED.end_date,
                    reason = EXCLUDED.reason,
                    image_url = COALESCE(EXCLUDED.image_url, treatment_tasks.image_url),
                    notes = EXCLUDED.notes,
                    is_deleted = FALSE,
                    updated_at = NOW();
            """, (
                farm_id, inj_date, cow, drug, t.get("treatment") or "טיפול וטרינרי",
                dose, tpd, vdate, vdate + dt.timedelta(days=days - 1),
                reason or "ביקור וטרינר",
                dc.get("image_url"), clean_notes or None,
                ext_key, actor,
            ))
            queued += 1

    key_prefix = f"vet:{farm_id}:{vrow_id}:%"
    if expected_keys:
        cur.execute("""
            UPDATE treatment_tasks
            SET is_deleted = TRUE, updated_at = NOW()
            WHERE farm_id = %s
              AND external_key LIKE %s
              AND external_key <> ALL(%s)
              AND COALESCE(done, FALSE) = FALSE
              AND COALESCE(is_deleted, FALSE) = FALSE;
        """, (farm_id, key_prefix, expected_keys))
    else:
        cur.execute("""
            UPDATE treatment_tasks
            SET is_deleted = TRUE, updated_at = NOW()
            WHERE farm_id = %s
              AND external_key LIKE %s
              AND COALESCE(done, FALSE) = FALSE
              AND COALESCE(is_deleted, FALSE) = FALSE;
        """, (farm_id, key_prefix))
    return queued


def _resolve_drug_defaults(
    cur,
    farm_id: str,
    treats: list[dict[str, Any]],
    notes_text: str | None = None,
    ref_date: dt.date | None = None,
) -> list[dict[str, Any]]:
    """Fill recommended dose, days, times_per_day, and method from drug_catalog when omitted."""
    cur.execute("""
        SELECT name, noa_name, dose, default_injections, per_day, method
        FROM drug_catalog
        WHERE farm_id = %s AND COALESCE(is_active, TRUE) = TRUE
        ORDER BY (dose IS NOT NULL) DESC, name;
    """, (farm_id,))
    catalog = [dict(r) for r in cur.fetchall()]
    inferred_days = _infer_days_from_hebrew_notes(notes_text, ref_date)

    resolved: list[dict[str, Any]] = []
    for t in treats:
        t_name = _clean_text(t.get("treatment") or "")
        d_raw = _clean_text(t.get("drug") or "")
        dose_raw = _clean_text(t.get("dose") or "")
        if dose_raw in ("לא צוין", "ללא", "-", "—", "None", "null"):
            dose_raw = ""
        dc = _match_drug_catalog_row(catalog, d_raw) if d_raw else None
        if dc:
            orig_drug = d_raw
            d_raw = dc["name"]
            if not dose_raw and dc.get("dose"):
                dose_raw = str(dc["dose"]).strip()
            is_generic_treat = (
                not t_name
                or t_name == "טיפול"
                or t_name.startswith("לתת")
                or (orig_drug and orig_drug.lower() in t_name.lower())
                or d_raw.lower() in t_name.lower()
            )
            if is_generic_treat and dc.get("method"):
                t_name = str(dc["method"]).strip()
        raw_days = t.get("days")
        days_num = int(raw_days) if isinstance(raw_days, int) and raw_days > 0 else 1
        if inferred_days and days_num <= 1:
            days_num = inferred_days
        elif dc and (raw_days is None or raw_days == "" or int(raw_days or 1) <= 1) and dc.get("default_injections"):
            m_d = re.search(r"(\d+)", str(dc["default_injections"]))
            if m_d:
                days_num = max(1, min(30, int(m_d.group(1))))
        tpd = _clean_text(t.get("times_per_day") or "")
        if dc and not tpd and dc.get("per_day"):
            tpd = str(dc["per_day"]).strip()
        resolved.append({
            "treatment": t_name or ("טיפול תרופתי" if d_raw else "טיפול"),
            "drug": d_raw,
            "dose": dose_raw,
            "days": days_num,
            "times_per_day": tpd or "1",
        })
    return _dedupe_vet_treatments(catalog, resolved)


def _gemini_vet_parse(
    audio_b64: str | None,
    mime_type: str | None,
    notes_text: str | None,
    cow_number: str,
    reason: str,
    known_diags: list[str],
    known_treats: list[str],
    known_drugs: list[str],
) -> tuple[dict[str, Any], str | None, str | None]:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return {}, None, "GEMINI_API_KEY missing"

    diag_list_str = ", ".join(list(dict.fromkeys(_KEY_NOA_DIAG_HINT + known_diags))[:120])
    prompt = f"""אתה עוזר וטרינרי מומחה לרפת חלב בישראל (BakAI-II).
התפקיד שלך:
1. אם יש הקלטת אודיו — תמלל אותה במדויק בעברית וטרינרית.
2. נתח את טקסט ההערות (ו/או התמלול) וחלץ אבחנות רשמיות של נעה וטיפולים/תרופות במבנה JSON בלבד.

פרה: {cow_number} | סיבת זימון: {reason}
הערות וטרינר לניתוח: {notes_text or '(אין)'}
אבחנות רשמיות בנעה (חובה לבחור בדיוק את השם הרשמי מהרשימה): {diag_list_str}
טיפולים רשמיים: {', '.join(known_treats[:60])}
תרופות בקטלוג המשק: {', '.join(known_drugs[:70])}

החזר JSON בדיוק במבנה הבא:
{{
  "transcript": "תמלול נקי של הדיבור אם יש אודיו",
  "diagnoses": ["שם אבחנה רשמי מדויק מנעה"],
  "treatments": [
    {{"treatment": "שם טיפול מהרשימה (למשל הזרקה לשריר / הגמעה)", "drug": "שם תרופה מהקטלוג או ריק", "dose": "רק אם צוין במפורש בהערות אחרת ריק", "days": 1, "times_per_day": 1}}
  ],
  "vet_bcs": null,
  "sync_candidate": false
}}
חוקים מחייבים:
- אם בהערות או בדיבור מצוין "מתאימה לסינכרון" / "לסינכרון" / "לסנכרן" / "מתאימה לסינכ'" / "אובסינק" / "ovsync", החזר "sync_candidate": true בלבד — אל תוסיף סינכרון ל-"diagnoses" או ל-"treatments" (אין להזין סינכרון לנעה ללא אישור מפורש של הרפתן).
- תקן אוטומטית טעויות זיהוי דיבור/הקלדה בהערות לפי הקשר של רפואת בקר (למשל "שרה"/"ערה" -> "הרה", "רכב" -> "רחם", "שיסטה" -> "ציסטה", "כתוזיס" -> "קטוזיס").
- אל תחזיר "הריון" בלבד — בחר תמיד "הריון חיובי", "הריון שלילי", "הריון בספק" או "הריון תאומים".
- אם צוין עובר יחיד / עובר אחד / עובר 1 בהקשר הריון, החזר גם "עובר יחיד" בנוסף ל"הריון חיובי" (כלומר ["הריון חיובי", "עובר יחיד"]).
- בפרה לאחר המלטה/הפלה או במעקב דלקת רחם, אם צוין "נקייה" / "נקיה" / "רחם נקי" / "אברי מין תקינים" / "ב.א. תקינה" (ללא "לא נקייה"), החזר "ב.א. מין תקינה".
- אל תשמיט חומרה בדלקת רחם — בחר "דלקת רחם קלה", "דלקת רחם מתונה" או "דלקת רחם חמורה".
- אם סיבת הזימון קשורה לציון גופני (צ.ג / שיא חלב / לאחר המלטה) ובהערות מופיע מספר בלבד (1.0 עד 5.0, למשל "2.75" או "3"), הצב אותו ב-"vet_bcs".
- אם הרופא לא ציין מינון מספרי בהערות, השאר "dose": "" (ריק) — השרת משלים את המינון המומלץ מקטלוג התרופות!
- אבחנות שליליות או תקינות (כגון קטוזיס שלילי, ב.א. מין תקינה, הריון שלילי) אינן מקבלות טיפול; שייך תרופות וטיפולים תמיד לאבחנה הפתולוגית (כגון דלקת רחם).
- אל תמציא אבחנות או תרופות שלא הופיעו בהערות."""

    parts: list[dict[str, Any]] = []
    if audio_b64:
        parts.append({"inlineData": {"mimeType": _clean_audio_mime(mime_type), "data": audio_b64}})
    parts.append({"text": prompt})

    headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}
    payload = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
    }
    last_err = ""
    for mpath in GEMINI_VET_MODELS:
        url = urlunparse(("https", "generativelanguage.googleapis.com", f"/v1beta/{mpath}:generateContent", "", "", ""))
        try:
            r = httpx.post(url, headers=headers, json=payload, timeout=30)
            if r.status_code == 200:
                data = r.json()
                cands = data.get("candidates") or []
                parts_out = (cands[0].get("content") or {}).get("parts") or [] if cands else []
                txt = "".join(p.get("text", "") for p in parts_out if p.get("text") and not p.get("thought"))
                parsed = _parse_json_block(txt)
                if parsed:
                    return parsed, mpath, None
                last_err = f"Empty JSON from {mpath}: {txt[:120]}"
                continue
            last_err = f"HTTP {r.status_code}: {r.text[:160]}"
        except Exception as exc:
            last_err = str(exc)
    return {}, None, last_err


class TranscribeBody(BaseModel):
    visit_date: str | None = None
    cow_number: str
    audio_base64: str
    mime_type: str | None = "audio/webm"
    duration_sec: float | None = None
    existing_notes: str | None = None


def _apply_voice_reset_commands(base_notes: str, new_transcript: str) -> tuple[bool, str]:
    """Support spoken reset commands ('מחק הכל' / 'מקליט מחדש'): clear prior notes and keep text after command."""
    t = _clean_text(new_transcript)
    if not t:
        return False, base_notes
    matches = list(re.finditer(r"(?:מחק\s+הכל|תמחק\s+הכל|נקה\s+הכל|מקליט\s+מחדש|להקליט\s+מחדש)", t))
    if not matches:
        combined = f"{base_notes} {t}".strip() if base_notes else t
        return False, combined
    last_m = matches[-1]
    after = _clean_text(t[last_m.end():].lstrip(" ,.:;-"))
    return True, after


@router.post("/transcribe")
def transcribe_vet_recording(farm_id: str, body: TranscribeBody, request: Request):
    """Save audio backup immediately, transcribe verbatim to Hebrew, and append to vet_notes without clinical breakdown."""
    sess = require_farm_access(request, farm_id, allow_worker=True)
    vdate = _parse_date(body.visit_date)
    cow = _clean_text(body.cow_number)
    if not cow:
        raise HTTPException(status_code=400, detail="cow_number required")

    b64_clean = (body.audio_base64 or "").split(",", 1)[-1].strip()
    if not b64_clean:
        raise HTTPException(status_code=400, detail="audio_base64 required")
    try:
        raw_bytes = base64.b64decode(b64_clean)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid audio_base64 payload")
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Empty audio recording")

    if len(raw_bytes) < 1200:
        return {
            "ok": False,
            "text": "",
            "transcript": "",
            "vet_notes": _clean_text(body.existing_notes or ""),
            "recording_id": None,
            "recording_url": None,
            "ai_model": None,
            "ai_error": None,
        }

    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            actor = sess.get("label") or "vet_app"
            recording_id = _store_vet_recording(
                cur, conn, farm_id, vdate, cow, body.mime_type, raw_bytes, body.duration_sec, actor, set_primary=False,
            )
            transcript, used_model, ai_err = _gemini_vet_transcribe(b64_clean, body.mime_type)

            if body.existing_notes is not None:
                base_notes = _clean_text(body.existing_notes)
            else:
                cur.execute(
                    "SELECT vet_notes FROM vet_visit_cows WHERE farm_id=%s AND visit_date=%s AND cow_number=%s LIMIT 1;",
                    (farm_id, vdate, cow),
                )
                row = cur.fetchone()
                base_notes = _clean_text(row.get("vet_notes") if row else "")

            did_reset, combined_notes = _apply_voice_reset_commands(base_notes, transcript)

            cur.execute("""
                UPDATE vet_voice_recordings
                SET transcript = NULLIF(%s,''),
                    extracted_json = %s,
                    ai_model = %s
                WHERE recording_id = %s::uuid;
            """, (transcript, Json({"error": ai_err} if ai_err else {"transcribe_only": True, "voice_reset": did_reset}), used_model, recording_id))

            attach_recording = bool(transcript) or bool(ai_err)
            if transcript:
                cur.execute("""
                    UPDATE vet_visit_cows
                    SET raw_transcript = CASE
                            WHEN %s THEN NULLIF(%s, '')
                            WHEN COALESCE(raw_transcript, '') = '' THEN %s
                            ELSE raw_transcript || ' ' || %s
                        END,
                        vet_notes = NULLIF(%s, ''),
                        primary_recording_id = %s::uuid,
                        updated_at = NOW()
                    WHERE farm_id=%s AND visit_date=%s AND cow_number=%s;
                """, (did_reset, combined_notes, transcript, transcript, combined_notes, recording_id, farm_id, vdate, cow))
            elif ai_err:
                cur.execute("""
                    UPDATE vet_visit_cows
                    SET primary_recording_id = %s::uuid,
                        updated_at = NOW()
                    WHERE farm_id=%s AND visit_date=%s AND cow_number=%s;
                """, (recording_id, farm_id, vdate, cow))
            conn.commit()
            _invalidate_vet_cache(farm_id)

            return {
                "ok": bool(transcript) and ai_err is None,
                "text": transcript,
                "transcript": transcript,
                "vet_notes": combined_notes,
                "recording_id": recording_id if attach_recording else None,
                "recording_url": f"/api/farms/{farm_id}/vet/recordings/{recording_id}" if attach_recording else None,
                "ai_model": used_model,
                "ai_error": ai_err,
            }
    finally:
        conn.close()


class VoiceAnalyzeBody(BaseModel):
    visit_date: str | None = None
    cow_number: str
    reason: str | None = None
    notes_text: str | None = None
    audio_base64: str | None = None
    mime_type: str | None = "audio/webm"
    duration_sec: float | None = None


@router.post("/voice-analyze")
def voice_analyze_vet(farm_id: str, body: VoiceAnalyzeBody, request: Request):
    """Save audio backup FIRST, then run Gemini transcription & structured extraction."""
    sess = require_farm_access(request, farm_id, allow_worker=True)
    vdate = _parse_date(body.visit_date)
    cow = _clean_text(body.cow_number)
    if not cow:
        raise HTTPException(status_code=400, detail="cow_number required")

    conn = resolve_farm_db_conn(farm_id)
    recording_id = None
    try:
        with conn.cursor() as cur:
            raw_bytes = b""
            b64_clean = None
            if body.audio_base64:
                b64_clean = body.audio_base64.split(",", 1)[-1].strip()
                try:
                    raw_bytes = base64.b64decode(b64_clean)
                except Exception:
                    raise HTTPException(status_code=400, detail="Invalid audio_base64 payload")
                recording_id = _store_vet_recording(
                    cur, conn, farm_id, vdate, cow, body.mime_type, raw_bytes, body.duration_sec,
                    sess.get("label") or "vet_app",
                )

            # Load reference names so Gemini + deterministic normalizer align cleanly with farm NOA catalog
            cur.execute("SELECT item_name FROM farm_reference_rows WHERE table_key='diagnoses' AND COALESCE(is_active, TRUE) = TRUE;")
            known_diags = [r["item_name"] for r in cur.fetchall() if r.get("item_name")]
            cur.execute("SELECT item_name FROM farm_reference_rows WHERE table_key='medical_treatments' AND COALESCE(is_active, TRUE) = TRUE;")
            known_treats = [r["item_name"] for r in cur.fetchall() if r.get("item_name")]
            cur.execute("SELECT name, noa_name FROM drug_catalog WHERE farm_id=%s AND COALESCE(is_active, TRUE)=TRUE ORDER BY (dose IS NOT NULL) DESC, name LIMIT 80;", (farm_id,))
            known_drugs = [
                f"{r['name']} ({r['noa_name']})" if r.get("noa_name") else r["name"]
                for r in cur.fetchall() if r.get("name")
            ]

            norm_input_notes = _normalize_vet_hebrew_text(body.notes_text or "")
            parsed, used_model, ai_err = _gemini_vet_parse(
                b64_clean, body.mime_type, norm_input_notes, cow, body.reason or "",
                known_diags, known_treats, known_drugs,
            )

            transcript = _normalize_vet_hebrew_text(parsed.get("transcript") or "")
            raw_notes_for_norm = transcript or norm_input_notes or ""
            clean_notes = _clean_text(norm_input_notes or transcript or "")
            raw_diags = [str(x).strip() for x in (parsed.get("diagnoses") or []) if str(x).strip()]
            diags = [d for d in _canonicalize_noa_diagnoses(raw_diags, raw_notes_for_norm, known_diags, reason=body.reason or "") if not _has_sync_intent(d)]
            raw_treats = [
                t for t in (parsed.get("treatments") or [])
                if isinstance(t, dict) and (t.get("treatment") or t.get("drug")) and not _is_sync_treat_label(t.get("treatment"))
            ]
            treats = _resolve_drug_defaults(cur, farm_id, raw_treats, notes_text=raw_notes_for_norm, ref_date=vdate)
            sync_cand = bool(parsed.get("sync_candidate")) or _has_sync_intent(raw_notes_for_norm) or _has_sync_intent(clean_notes)

            if recording_id:
                cur.execute("""
                    UPDATE vet_voice_recordings
                    SET transcript = COALESCE(NULLIF(%s,''), transcript),
                        extracted_json = %s,
                        ai_model = %s
                    WHERE recording_id = %s::uuid;
                """, (transcript, Json({"diagnoses": diags, "treatments": treats, "clean_notes": clean_notes, "sync_candidate": sync_cand, "error": ai_err}), used_model, recording_id))

            if body.audio_base64 and transcript:
                cur.execute("""
                    UPDATE vet_visit_cows
                    SET raw_transcript = COALESCE(NULLIF(%s,''), raw_transcript),
                        vet_notes = COALESCE(NULLIF(%s,''), vet_notes),
                        updated_at = NOW()
                    WHERE farm_id=%s AND visit_date=%s AND cow_number=%s;
                """, (transcript, clean_notes, farm_id, vdate, cow))
            conn.commit()

            parsed_bcs = parsed.get("vet_bcs")
            if parsed_bcs is None:
                parsed_bcs = _extract_vet_bcs(raw_notes_for_norm, body.reason)
            return {
                "ok": True,
                "recording_id": recording_id,
                "recording_url": f"/api/farms/{farm_id}/vet/recordings/{recording_id}" if recording_id else None,
                "ai_ok": ai_err is None,
                "ai_error": ai_err,
                "ai_model": used_model,
                "transcript": transcript,
                "clean_notes": clean_notes,
                "diagnoses": diags,
                "treatments": treats,
                "vet_bcs": parsed_bcs,
                "sync_candidate": sync_cand,
            }
    finally:
        conn.close()


@router.get("/recordings/{recording_id}")
def stream_vet_recording(farm_id: str, recording_id: str, request: Request):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            _ensure_vet_sync_cols(cur, farm_id)
            cur.execute("""
                SELECT mime_type, audio_bytes
                FROM vet_voice_recordings
                WHERE recording_id=%s::uuid AND farm_id=%s;
            """, (recording_id, farm_id))
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="הקלטה לא נמצאה")
            return Response(content=bytes(row["audio_bytes"]), media_type=row["mime_type"] or "audio/webm")
    finally:
        conn.close()


class SaveExamBody(BaseModel):
    visit_date: str | None = None
    diagnoses: list[str] = []
    treatments: list[dict[str, Any]] = []
    vet_bcs: float | None = None
    vet_notes: str | None = None
    mark_completed: bool = True
    needs_followup: bool = False
    send_to_trim: bool = False
    sync_candidate: bool = False
    sync_approved: bool | None = None
    sync_treat_name: str | None = None
    device_id: str | None = None
    worker_name: str | None = None
    queue_injections: bool = True


class SyncDecisionBody(BaseModel):
    visit_date: str | None = None
    approve: bool | None = None
    sync_treat_name: str | None = DEFAULT_SYNC_TREAT_NAME


def _upsert_vet_followup_summon(cur, farm_id: str, cow: str, vdate: dt.date, reason: str | None) -> None:
    target_date = vdate + dt.timedelta(days=7)
    cur.execute("""
        INSERT INTO vet_followup_summons (
            farm_id, cow_number, target_date, source_diag_date, reason, summon_kind, status, external_key
        ) VALUES (%s, %s, %s, %s, %s, 'חוזר', 'pending', %s)
        ON CONFLICT (farm_id, cow_number, target_date) DO UPDATE SET
            reason = EXCLUDED.reason,
            updated_at = NOW();
    """, (farm_id, cow, target_date, vdate, _clean_text(reason) or "זימון חוזר", f"APP_VET_FOLLOWUP:{vdate}:{cow}"))


class CowActionBody(BaseModel):
    visit_date: str | None = None
    action: str  # trim | sync | followup | injections
    treatments: list[dict[str, Any]] = []


@router.post("/cows/{cow_number}/action")
def vet_cow_action(farm_id: str, cow_number: str, body: CowActionBody, request: Request):
    """Persist quick action marks (לטלף / סינכרון / לזמן שוב / הזרקות) for a cow in a visit."""
    sess = require_farm_access(request, farm_id, allow_worker=True)
    vdate = _parse_date(body.visit_date)
    cow = _clean_text(cow_number)
    actor = sess.get("label") or "וטרינר"
    act = _clean_text(body.action).lower()
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id::text AS id, reason, vet_notes FROM vet_visit_cows WHERE farm_id=%s AND visit_date=%s AND cow_number=%s;", (farm_id, vdate, cow))
            vrow = cur.fetchone()
            if not vrow:
                raise HTTPException(status_code=404, detail="רשומת פרה בביקור לא נמצאה")
            if act == "trim":
                cur.execute("UPDATE vet_visit_cows SET send_to_trim=TRUE, updated_at=NOW() WHERE id=%s::uuid;", (vrow["id"],))
            elif act == "sync":
                cur.execute("UPDATE vet_visit_cows SET sync_candidate=TRUE, updated_at=NOW() WHERE id=%s::uuid;", (vrow["id"],))
            elif act == "followup":
                cur.execute("UPDATE vet_visit_cows SET needs_followup=TRUE, updated_at=NOW() WHERE id=%s::uuid;", (vrow["id"],))
                _upsert_vet_followup_summon(cur, farm_id, cow, vdate, vrow.get("reason"))
            elif act == "injections":
                queued = _queue_vet_treatments_to_tasks(
                    cur, farm_id, vrow["id"], vdate, cow,
                    vrow.get("reason") or "ביקור וטרינר",
                    _clean_text(vrow.get("vet_notes")),
                    body.treatments,
                    actor,
                )
                if not queued:
                    raise HTTPException(status_code=400, detail="יש לבחור תרופה לפני שליחה להזרקות")
                _bump_version(cur, farm_id, "treatments")
            else:
                raise HTTPException(status_code=400, detail="פעולה לא מוכרת")
            ver = _bump_version(cur, farm_id, "vet")
        conn.commit()
        return {"ok": True, "action": act, "version": ver}
    finally:
        conn.close()


@router.post("/cows/{cow_number}/save-exam")
def save_vet_exam(farm_id: str, cow_number: str, body: SaveExamBody, request: Request):
    sess = require_farm_access(request, farm_id, allow_worker=True)
    vdate = _parse_date(body.visit_date)
    cow = _clean_text(cow_number)
    actor = _clean_text(body.worker_name) or sess.get("label") or "וטרינר"

    diags = [_clean_text(d) for d in body.diagnoses if _clean_text(d)]
    treats = []
    for t in body.treatments:
        if not isinstance(t, dict):
            continue
        t_name = _clean_text(t.get("treatment"))
        d_name = _clean_text(t.get("drug"))
        if t_name or d_name:
            treats.append({
                "treatment": t_name or ("טיפול תרופתי" if d_name else ""),
                "drug": d_name,
                "dose": _clean_text(t.get("dose")),
                "days": max(1, min(30, int(t.get("days") or 1))),
                "times_per_day": _clean_text(t.get("times_per_day")) or "1",
            })

    bcs_val = body.vet_bcs
    if bcs_val is not None:
        if bcs_val < 1.0 or bcs_val > 5.0:
            raise HTTPException(status_code=400, detail="צ.ג. וטרינר חייב להיות בין 1.0 ל־5.0")

    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            _ensure_vet_sync_cols(cur, farm_id)
            cur.execute("""
                SELECT id::text AS id, reason, group_num
                FROM vet_visit_cows
                WHERE farm_id=%s AND visit_date=%s AND cow_number=%s;
            """, (farm_id, vdate, cow))
            vrow = cur.fetchone()
            if not vrow:
                raise HTTPException(status_code=404, detail="רשומת פרה בביקור לא נמצאה")

            clean_notes = _clean_text(body.vet_notes)
            cur.execute(
                "SELECT name, noa_name, dose, per_day, method, source_flags->>'image_url' AS image_url FROM drug_catalog WHERE farm_id=%s AND COALESCE(is_active, TRUE)=TRUE;",
                (farm_id,),
            )
            cat_rows = [dict(r) for r in cur.fetchall()]
            treats = _dedupe_vet_treatments(cat_rows, treats)
            sync_cand = bool(body.sync_candidate) or _has_sync_intent(clean_notes) or (body.sync_approved is not None)
            sync_app = body.sync_approved if sync_cand else None
            sync_t_name = _normalize_sync_treat_name(body.sync_treat_name) if sync_app is True else None
            treats = _apply_sync_treatment_gate(treats, sync_app, sync_t_name)

            new_status = "completed" if body.mark_completed else "in_progress"
            cur.execute("""
                UPDATE vet_visit_cows
                SET diagnoses_json = %s,
                    treatments_json = %s,
                    vet_bcs = %s,
                    vet_notes = NULLIF(%s,''),
                    needs_followup = %s,
                    send_to_trim = %s,
                    sync_candidate = %s,
                    sync_approved = %s,
                    sync_treat_name = %s,
                    status = %s,
                    examined_by = %s,
                    examined_at = CASE WHEN %s THEN NOW() ELSE examined_at END,
                    updated_at = NOW()
                WHERE id = %s::uuid
                RETURNING id::text;
            """, (
                Json(diags), Json(treats), bcs_val, clean_notes,
                bool(body.needs_followup), bool(body.send_to_trim), sync_cand,
                sync_app, sync_t_name,
                new_status, actor, body.mark_completed, vrow["id"],
            ))
            if body.needs_followup:
                _upsert_vet_followup_summon(cur, farm_id, cow, vdate, vrow.get("reason"))

            # Resolve animal_uuid and write ledger/outbox when completed
            if body.mark_completed:
                _sync_cow_ledger_and_outbox(
                    cur, farm_id, vrow, vdate, cow, diags, treats, bcs_val, clean_notes, actor
                )

            # Write-through treatments with drugs straight to treatment_tasks (Treatments app!)
            queued_tasks = 0
            if body.mark_completed and body.queue_injections:
                queued_tasks = _queue_vet_treatments_to_tasks(
                    cur, farm_id, vrow["id"], vdate, cow,
                    ", ".join(diags) or vrow.get("reason") or "ביקור וטרינר",
                    clean_notes, treats, actor,
                    cat_rows=cat_rows, use_inferred_days=True,
                )
                if queued_tasks:
                    _bump_version(cur, farm_id, "treatments")

            if body.mark_completed:
                # Release active vet claim cleanly on completion
                cur.execute("""
                    DELETE FROM cow_work_claims
                    WHERE farm_id=%s AND app_key='vet' AND work_date=%s AND cow_number=%s;
                """, (farm_id, vdate, cow))

            ver = _bump_version(cur, farm_id, "vet")
        conn.commit()
        _invalidate_vet_cache(farm_id)
        return {
            "ok": True,
            "cow_number": cow,
            "status": new_status,
            "queued_tasks": queued_tasks,
            "sync_candidate": sync_cand,
            "sync_approved": sync_app,
            "sync_treat_name": sync_t_name,
            "version": ver,
        }
    finally:
        conn.close()


def _sync_cow_ledger_and_outbox(
    cur,
    farm_id: str,
    vrow: dict[str, Any],
    vdate: dt.date,
    cow: str,
    diags: list[str],
    treats: list[dict[str, Any]],
    bcs_val: float | None,
    clean_notes: str,
    actor: str,
) -> None:
    """Write completed vet exam findings to events_ledger (APP_VET) and noa_vet_outbox."""
    cur.execute("SELECT animal_uuid FROM animals WHERE farm_tag=%s ORDER BY updated_at DESC LIMIT 1;", (cow,))
    ar = cur.fetchone()
    animal_uuid = ar["animal_uuid"] if ar else None

    if animal_uuid:
        now_ts = dt.datetime.now(dt.timezone.utc)
        ev_payload = {
            "event_type": "אבחנות וטיפולים",
            "fields": {
                "תאריך אירוע": vdate.isoformat(),
                "זיהוי בן בקר": cow,
                "סיבת זימון": vrow.get("reason") or "",
                "אבחנה": ", ".join(diags) if diags else "נבדקה",
                "טיפול": ", ".join(t["treatment"] for t in treats if t.get("treatment")) or "כללי",
                "תרופה": ", ".join(t["drug"] for t in treats if t.get("drug")) or "כללי",
                "מצב גופני": f"{bcs_val:.2f}" if bcs_val is not None else "",
                "רופא": actor,
                "הערות": clean_notes,
            },
            "source_app": "BakAI-II Vet",
        }
        cur.execute("""
            INSERT INTO events_ledger (animal_uuid, event_category, event_date, source_system, payload)
            VALUES (%s, 'DIAG_TREAT', %s, 'APP_VET', %s)
            ON CONFLICT (animal_uuid, event_category, event_date, source_system) DO UPDATE SET
                payload = EXCLUDED.payload;
        """, (animal_uuid, now_ts, Json(ev_payload)))

    if not diags and not treats and bcs_val is None:
        cur.execute(
            "DELETE FROM noa_vet_outbox WHERE farm_id=%s AND cow_visit_id=%s::uuid AND status IN ('pending', 'needs_review');",
            (farm_id, vrow["id"]),
        )
        return

    primary_diag = diags[0] if diags else None
    primary_treat = treats[0]["treatment"] if treats else None
    primary_drug = next((t["drug"] for t in treats if t.get("drug")), None)
    noa_diag_code = None
    noa_treat_code = None
    noa_drug_code = None
    if primary_diag:
        cur.execute("SELECT item_code FROM farm_reference_rows WHERE table_key='diagnoses' AND UPPER(item_name)=UPPER(%s) LIMIT 1;", (primary_diag,))
        dr = cur.fetchone()
        if dr and str(dr.get("item_code") or "").isdigit():
            noa_diag_code = int(dr["item_code"])
    if primary_treat:
        cur.execute("SELECT item_code FROM farm_reference_rows WHERE table_key='medical_treatments' AND UPPER(item_name)=UPPER(%s) LIMIT 1;", (primary_treat,))
        tr = cur.fetchone()
        if tr and str(tr.get("item_code") or "").isdigit():
            noa_treat_code = int(tr["item_code"])
    if primary_drug:
        cur.execute(
            "SELECT name, noa_name, noa_code FROM drug_catalog WHERE farm_id=%s AND COALESCE(is_active, TRUE)=TRUE;",
            (farm_id,),
        )
        dcr = _match_drug_catalog_row([dict(r) for r in cur.fetchall()], primary_drug)
        if dcr and dcr.get("noa_code") is not None:
            noa_drug_code = str(dcr["noa_code"]).strip()

    cur.execute("""
        UPDATE noa_vet_outbox
        SET diag_name = %s,
            noa_diag_code = %s,
            treat_name = %s,
            noa_treat_code = %s,
            drug_name = %s,
            noa_drug_code = %s,
            vet_bcs = %s,
            notes = %s,
            updated_at = NOW()
        WHERE farm_id = %s AND cow_visit_id = %s::uuid AND status IN ('pending', 'needs_review');
    """, (
        ", ".join(diags) or None, noa_diag_code,
        ", ".join(t["treatment"] for t in treats if t.get("treatment")) or None, noa_treat_code,
        ", ".join(t["drug"] for t in treats if t.get("drug")) or None, noa_drug_code,
        bcs_val, clean_notes or None,
        farm_id, vrow["id"],
    ))
    if cur.rowcount == 0:
        cur.execute("""
            INSERT INTO noa_vet_outbox (
                farm_id, cow_visit_id, cow_number, visit_date, event_kind,
                diag_name, noa_diag_code, treat_name, noa_treat_code,
                drug_name, noa_drug_code, vet_bcs, notes, status
            ) VALUES (%s, %s::uuid, %s, %s, 'vet_exam', %s, %s, %s, %s, %s, %s, %s, %s, 'pending');
        """, (
            farm_id, vrow["id"], cow, vdate,
            ", ".join(diags) or None, noa_diag_code,
            ", ".join(t["treatment"] for t in treats if t.get("treatment")) or None, noa_treat_code,
            ", ".join(t["drug"] for t in treats if t.get("drug")) or None, noa_drug_code,
            bcs_val, clean_notes or None,
        ))


@router.post("/cows/{cow_number}/sync-decision")
def vet_cow_sync_decision(farm_id: str, cow_number: str, body: SyncDecisionBody, request: Request):
    """Explicit farmer approval/rejection for feeding a sync recommendation into NOA as a treatment."""
    sess = require_farm_access(request, farm_id, allow_worker=True)
    vdate = _parse_date(body.visit_date)
    cow = _clean_cow_num(cow_number)
    actor = sess.get("label") or "רפתן"

    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            _ensure_vet_sync_cols(cur, farm_id)
            cur.execute("""
                SELECT id::text AS id, reason, diagnoses_json, treatments_json,
                       vet_bcs, vet_notes, status
                FROM vet_visit_cows
                WHERE farm_id=%s AND visit_date=%s AND cow_number=%s AND COALESCE(is_deleted, FALSE)=FALSE;
            """, (farm_id, vdate, cow))
            vrow = cur.fetchone()
            if not vrow:
                raise HTTPException(status_code=404, detail="רשומת פרה בביקור לא נמצאה")

            diags = [str(x).strip() for x in (vrow.get("diagnoses_json") or []) if str(x).strip()]
            bcs_val = float(vrow["vet_bcs"]) if vrow.get("vet_bcs") is not None else None
            clean_notes = _clean_text(vrow.get("vet_notes") or "")
            chosen_treat = _normalize_sync_treat_name(body.sync_treat_name) if body.approve is True else None
            treats = _apply_sync_treatment_gate(vrow.get("treatments_json") or [], body.approve, chosen_treat)
            new_status = "completed" if (body.approve is True and vrow.get("status") == "pending") else vrow.get("status")

            cur.execute("""
                UPDATE vet_visit_cows
                SET sync_candidate = TRUE,
                    sync_approved = %s,
                    sync_treat_name = %s,
                    treatments_json = %s,
                    status = %s,
                    examined_by = COALESCE(examined_by, %s),
                    examined_at = CASE WHEN %s = 'completed' AND examined_at IS NULL THEN NOW() ELSE examined_at END,
                    updated_at = NOW()
                WHERE id = %s::uuid;
            """, (
                body.approve, chosen_treat, Json(treats), new_status,
                actor, new_status, vrow["id"],
            ))

            if new_status == "completed":
                _sync_cow_ledger_and_outbox(
                    cur, farm_id, vrow, vdate, cow, diags, treats, bcs_val, clean_notes, actor
                )

            ver = _bump_version(cur, farm_id, "vet")
        conn.commit()
        _invalidate_vet_cache(farm_id)
        return {
            "ok": True,
            "cow_number": cow,
            "visit_date": vdate.isoformat(),
            "sync_candidate": True,
            "sync_approved": body.approve,
            "sync_treat_name": chosen_treat,
            "treatments": treats,
            "status": new_status,
            "version": ver,
        }
    finally:
        conn.close()


_BENIGN_OR_NEGATIVE_DIAGS = {
    "קטוזיס שלילי", "ב.א. מין תקינה", "ב.א.ס. רחם נקי", "בסדר",
    "הריון שלילי", "הריון חיובי", "הריון תאומים", "רחם הטבה", "ב.א.ס. רחם הטבה",
    "שיפור מאבחנה קודמת", "בדיקה כללית", "תקינה לפי רפתן", "היסט שלילי",
}


def _is_no_treatment_diag(diag: str) -> bool:
    d = _clean_text(diag or "")
    return d in _BENIGN_OR_NEGATIVE_DIAGS or "שלילי" in d or "תקינה" in d


def _norm_lookup_key(s: str | None) -> str:
    return re.sub(r'[\s"\'״׳.\-_/]+', "", _clean_text(s or "")).lower()


def _infer_bcs_type(reason: str | None, bcs: float | None) -> str | None:
    if bcs is None:
        return None
    r = _clean_text(reason or "")
    if "המלט" in r:
        return "המלטה"
    if "יבוש" in r or "ייבוש" in r:
        return "ייבוש"
    if "צ.ג" in r or 'צ"ג' in r or "שיא" in r:
        return "שיא חלב"
    return "אחר"


def _diag_treat_affinity(diag: str, drug: str, treat: str) -> int:
    """Score clinical match between a diagnosis and treatment/drug for multi-diagnosis pairing."""
    d, dr, tr = diag.lower(), drug.lower(), treat.lower()
    if "קטוז" in d and any(k in dr or k in tr for k in ("propyl", "פרופילן", "ketoprosol", "קטופרו", "הגמעה", "dextrose")):
        return 3
    if any(k in d for k in ("רחם", "שליה", "נרתיק", "בושת")) and any(
        k in dr or k in tr for k in ("excenel", "אקסנל", "metricure", "מטריקור", "marbo", "מרבו", "אובלט", "קפסול", "רחם", "pg", "בושת")
    ):
        return 3
    if any(k in d for k in ("צליע", "אבצס", "קרסול", "עטין")) and any(
        k in dr or k in tr for k in ("rimadyl", "רימדיל", "flunixin", "פלוניקסין", "marbo", "מרבו", "amox", "טלוף", "סנדל", "ניקוז", "עטין", "רבע")
    ):
        return 3
    if "עיכול" in d and any(k in dr or k in tr for k in ("paraffin", "פרפין", "bicarbon", "ביקרבונ", "buscosol", "בוסקוסול", "הגמעה")):
        return 3
    if any(k in d for k in ("ציסט", "זקיק", "ג.צ", "אין פעילות", "שחלות")) and any(
        k in dr or k in tr for k in ("pg", "gb", "סינכרון", "ציסטה", "זקיק", "צהוב", "סידר", "עיסוי")
    ):
        return 3
    return 0


def _build_visit_noa_feed(cur, farm_id: str, vdate: dt.date) -> dict[str, Any]:
    """Expand a vet visit's examined cows into NOA-ready rows (1 row per diagnosis/treatment pair) with codes 825/875/910/877."""
    # 1. Load official NOA tables (825, 875, 910, 877) and farm catalogs
    cur.execute("""
        SELECT table_key, item_code, item_name
        FROM farm_reference_rows
        WHERE table_key IN ('vet_call_reasons', 'diagnoses', 'medical_treatments', 'medicines')
          AND COALESCE(item_name, '') <> '';
    """)
    ref_exact: dict[str, dict[str, tuple[str, str]]] = {
        "vet_call_reasons": {}, "diagnoses": {}, "medical_treatments": {}, "medicines": {},
    }
    ref_norm: dict[str, dict[str, tuple[str, str]]] = {
        "vet_call_reasons": {}, "diagnoses": {}, "medical_treatments": {}, "medicines": {},
    }
    for r in cur.fetchall():
        tk = r["table_key"]
        code = str(r["item_code"] or "").strip()
        name = _clean_text(r["item_name"])
        if not name:
            continue
        ref_exact[tk][name.upper()] = (code, name)
        nk = _norm_lookup_key(name)
        if nk and nk not in ref_norm[tk]:
            ref_norm[tk][nk] = (code, name)

    # drug_catalog + drug_code_map + method_catalog
    cur.execute("SELECT name, noa_code, noa_name, method, dose, default_injections FROM drug_catalog WHERE farm_id=%s;", (farm_id,))
    drug_cat: dict[str, dict[str, Any]] = {}
    for r in cur.fetchall():
        drug_cat[str(r["name"] or "").strip().lower()] = dict(r)

    cur.execute("SELECT app_drug, noa_code, noa_name FROM drug_code_map WHERE farm_id=%s;", (farm_id,))
    drug_map: dict[str, dict[str, Any]] = {}
    for r in cur.fetchall():
        drug_map[str(r["app_drug"] or "").strip().lower()] = dict(r)

    cur.execute("SELECT name, noa_treatment_code FROM method_catalog WHERE farm_id=%s;", (farm_id,))
    method_code_map: dict[str, str] = {}
    for r in cur.fetchall():
        if r.get("noa_treatment_code") is not None:
            method_code_map[str(r["name"] or "").strip().lower()] = str(r["noa_treatment_code"]).strip()

    med910_by_code = {v[0]: v[1] for v in ref_exact["medical_treatments"].values() if v[0]}

    def _lookup_reason(raw_reason: str | None) -> tuple[str | None, str]:
        s = _clean_text(raw_reason or "")
        if not s:
            return None, ""
        nk = _norm_lookup_key(s)
        if nk in ("צג", "צגשיאחלב"):
            return ref_exact["vet_call_reasons"].get('צ"ג שיא חלב', ("14", 'צ"ג שיא חלב'))
        hit = ref_exact["vet_call_reasons"].get(s.upper()) or ref_norm["vet_call_reasons"].get(nk)
        if hit:
            return hit
        return None, s

    def _lookup_diag(name: str) -> tuple[str | None, str]:
        s = _clean_text(name)
        hit = ref_exact["diagnoses"].get(s.upper()) or ref_norm["diagnoses"].get(_norm_lookup_key(s))
        if hit:
            return hit
        return None, s

    def _lookup_treat(raw_t: str | None) -> tuple[str, str]:
        s = _clean_text(raw_t or "")
        if not s or s in ("כללי", "טיפול", "טיפול תרופתי"):
            return "999", "כללי"
        hit = ref_exact["medical_treatments"].get(s.upper()) or ref_norm["medical_treatments"].get(_norm_lookup_key(s))
        if hit:
            return hit
        mc = method_code_map.get(s.lower())
        if mc and mc in med910_by_code:
            return mc, med910_by_code[mc]
        if mc:
            return mc, s
        # Common phrasing fallback
        if "הגמע" in s or "בקבוק" in s:
            return "582", med910_by_code.get("582", "הגמעה בבקבוק")
        if "וריד" in s:
            return "593", med910_by_code.get("593", "הזרקה לוריד")
        if "תת עור" in s:
            return "592", med910_by_code.get("592", "הזרקה תת עורית")
        if "שריר" in s or "הזרקה" in s:
            return "591", med910_by_code.get("591", "הזרקה לשריר")
        if "מקומי" in s or "ספריי" in s or "משחה" in s:
            return "570", med910_by_code.get("570", "טפול מקומי")
        if "טיובה" in s or "רבע" in s or "עטין" in s:
            return "526", med910_by_code.get("526", "קפסולות לרחם")
        return "", s

    def _lookup_drug(raw_d: str | None) -> tuple[str, str, dict[str, Any] | None]:
        s = _clean_text(raw_d or "")
        if not s or s == "כללי":
            return "999", "כללי", None
        sl = s.lower()
        alias_eng = next((v for k, v in _DRUG_HEB_ALIASES.items() if k in sl), None)
        cands = ([alias_eng] if alias_eng else []) + [sl]
        dc = None
        for c in cands:
            if c in drug_cat:
                dc = drug_cat[c]
                break
        if dc is None:
            for c in cands:
                dc = next((v for k, v in drug_cat.items() if c in k or k in c), None)
                if dc:
                    break
        dm = None
        for c in cands:
            if c in drug_map:
                dm = drug_map[c]
                break
        if dm is None:
            for c in cands:
                dm = next((v for k, v in drug_map.items() if c in k or k in c), None)
                if dm:
                    break

        if dc and dc.get("noa_code") and str(dc["noa_code"]).strip() not in ("", "0"):
            return str(dc["noa_code"]).strip(), _clean_text(dc.get("noa_name") or dc.get("name") or s), dc
        if dm and dm.get("noa_code") and str(dm["noa_code"]).strip() not in ("", "0"):
            return str(dm["noa_code"]).strip(), _clean_text(dm.get("noa_name") or s), dc

        # Fallback: match against table 877 medicines directly
        heb_name = (dc or dm or {}).get("noa_name") or next((k for k, v in _DRUG_HEB_ALIASES.items() if v == alias_eng), s)
        hit = ref_exact["medicines"].get(s.upper()) or ref_exact["medicines"].get(_clean_text(heb_name).upper())
        if not hit and heb_name:
            tok = _clean_text(heb_name).split()[0]
            if len(tok) >= 3:
                hit = next((v for v in ref_exact["medicines"].values() if tok in v[1]), None)
        if hit:
            return hit[0], hit[1], dc
        return "", _clean_text((dc or dm or {}).get("noa_name") or s), dc

    # 2. Load existing outbox statuses + verified NOA events for that date
    cur.execute("""
        SELECT cow_number, status
        FROM noa_vet_outbox
        WHERE farm_id=%s AND visit_date=%s
        ORDER BY updated_at DESC;
    """, (farm_id, vdate))
    outbox_status: dict[str, str] = {}
    for r in cur.fetchall():
        cn = str(r["cow_number"]).strip()
        if cn not in outbox_status:
            outbox_status[cn] = r["status"]

    cur.execute("""
        SELECT a.farm_tag,
               BOOL_OR(e.event_category = 'DIAG_TREAT') AS has_diag_treat,
               BOOL_OR(
                   e.event_category = 'BCS'
                   OR (e.event_category = 'NOA_EVENT'
                       AND COALESCE(e.payload->>'event_type', e.payload->'fields'->>'סוג ארוע', '') = 'מצב גופני')
                   OR (e.event_category = 'DIAG_TREAT'
                       AND COALESCE(NULLIF(TRIM(e.payload->'fields'->>'מצב גופני'), ''), '') <> '')
               ) AS has_bcs_event
        FROM events_ledger e
        JOIN animals a ON a.animal_uuid = e.animal_uuid
        WHERE e.event_date::date = %s
          AND COALESCE(e.source_system, '') = 'NOA_EVENTS'
          AND COALESCE(e.payload->>'source_app', '') <> 'BakAI-II Vet'
          AND (
              e.event_category IN ('DIAG_TREAT', 'BCS')
              OR (e.event_category = 'NOA_EVENT'
                  AND COALESCE(e.payload->>'event_type', e.payload->'fields'->>'סוג ארוע', '') = 'מצב גופני')
          )
        GROUP BY a.farm_tag;
    """, (vdate,))
    verified_diag_cows: set[str] = set()
    verified_bcs_cows: set[str] = set()
    for vr in cur.fetchall():
        tag_s = str(vr["farm_tag"]).strip()
        if vr.get("has_diag_treat"):
            verified_diag_cows.add(tag_s)
        if vr.get("has_bcs_event"):
            verified_bcs_cows.add(tag_s)

    # 3. Load all cows in this visit
    _ensure_vet_sync_cols(cur, farm_id)
    cur.execute("""
        SELECT cow_number, group_num, reason, status, diagnoses_json, treatments_json,
               vet_bcs, vet_notes, needs_followup, send_to_trim, sync_candidate,
               sync_approved, sync_treat_name, added_in_app
        FROM vet_visit_cows
        WHERE farm_id=%s AND visit_date=%s AND COALESCE(is_deleted, FALSE)=FALSE
        ORDER BY
            CASE WHEN cow_number ~ '^[0-9]+$' THEN cow_number::bigint ELSE 999999 END,
            cow_number;
    """, (farm_id, vdate))
    vcows = [dict(r) for r in cur.fetchall()]

    feed_rows: list[dict[str, Any]] = []
    untreated_cows: list[str] = []
    pending_sync_approvals: list[dict[str, Any]] = []
    cow_summary_done = 0

    for vc in vcows:
        cow = str(vc["cow_number"]).strip()
        diags_raw = vc.get("diagnoses_json") or []
        raw_notes = _clean_text(vc.get("vet_notes") or "")
        sync_cand = bool(vc.get("sync_candidate")) or _has_sync_intent(raw_notes)
        sync_app = vc.get("sync_approved")
        sync_t_name = vc.get("sync_treat_name") or DEFAULT_SYNC_TREAT_NAME
        if sync_cand and sync_app is None:
            pending_sync_approvals.append({
                "cow_number": cow,
                "group_num": vc.get("group_num") or "",
                "reason": vc.get("reason") or "",
                "diagnoses": [str(x).strip() for x in diags_raw if str(x).strip()],
                "vet_notes": raw_notes,
                "recommended_treat_code": "510",
                "recommended_treat_name": DEFAULT_SYNC_TREAT_NAME,
                "sync_treat_name": _normalize_sync_treat_name(sync_t_name),
            })
        treats_raw = _apply_sync_treatment_gate(vc.get("treatments_json") or [], sync_app, sync_t_name)
        bcs_val = float(vc["vet_bcs"]) if vc.get("vet_bcs") is not None else _extract_vet_bcs(raw_notes, vc.get("reason"))
        is_documented = (
            bool(diags_raw)
            or bool(treats_raw)
            or bcs_val is not None
            or bool(vc.get("needs_followup") or vc.get("send_to_trim"))
        )
        if not is_documented:
            untreated_cows.append(cow)
            continue

        cow_summary_done += 1
        reason_code, reason_name = _lookup_reason(vc.get("reason"))
        bcs_type = _infer_bcs_type(vc.get("reason"), bcs_val)

        # --- Expand & canonicalize diagnoses per BakAI-1 -> NOA rules ---
        note_tags: list[str] = []
        raw_diag_tokens: list[str] = []
        for item in diags_raw:
            for part in re.split(r"[,;]+", str(item or "")):
                p = _normalize_vet_hebrew_text(part)
                if p:
                    raw_diag_tokens.append(p)

        has_single_embryo = any(t in ("עובר יחיד", "עובר אחד", "עובר 1") for t in raw_diag_tokens) or bool(
            re.search(r"(?:עובר\s*(?:יחיד|אחד|1)(?![0-9])|(?<!\d)1\s*עובר)", raw_notes)
        )
        has_twins = any("תאומים" in t for t in raw_diag_tokens)
        if has_single_embryo and not has_twins:
            note_tags.append("עובר 1")

        # Keep valid non-placeholder diagnoses; drop 'אבחנה זהה' when a specific diagnosis is already present
        filtered_raw = [t for t in raw_diag_tokens if t not in ("עובר יחיד", "עובר אחד", "עובר 1", "נבדקה")]
        known_diag_names = [v[1] for v in ref_exact["diagnoses"].values()]
        canon_diags = _canonicalize_noa_diagnoses(filtered_raw, "", known_diag_names, reason=reason_name) if filtered_raw else []
        if "הריון תאומים" in canon_diags and "הריון חיובי" in canon_diags:
            canon_diags = [d for d in canon_diags if d != "הריון חיובי"]
        canon_diags = [d for d in canon_diags if d not in ("עובר יחיד", "נבדקה")]
        specific_diags = [d for d in canon_diags if d != "אבחנה זהה"]
        if specific_diags:
            canon_diags = specific_diags

        # --- Expand treatments (splitting comma-joined drugs like "Excenel, Rimadyl") ---
        resolved_treats: list[dict[str, Any]] = []
        for tr in treats_raw:
            if not isinstance(tr, dict):
                continue
            raw_drug_str = _clean_text(tr.get("drug") or "")
            raw_treat_str = _clean_text(tr.get("treatment") or "")
            dose_str = _clean_text(tr.get("dose") or "")
            days_val = int(tr.get("days") or 1) if str(tr.get("days") or "").isdigit() else 1

            drug_parts = [p.strip() for p in re.split(r"[,;]+", raw_drug_str) if p.strip()]
            treat_parts = [p.strip() for p in re.split(r"[,;]+", raw_treat_str) if p.strip()]

            if len(drug_parts) > 1:
                for idx_d, dp in enumerate(drug_parts):
                    d_code, d_name, dc = _lookup_drug(dp)
                    tp_cand = treat_parts[idx_d] if idx_d < len(treat_parts) else (dc.get("method") if dc and dc.get("method") else (treat_parts[0] if treat_parts else ""))
                    if tp_cand in ("טיפול תרופתי", "טיפול", "") and dc and dc.get("method"):
                        tp_cand = str(dc["method"])
                    t_code, t_name = _lookup_treat(tp_cand)
                    use_dose = dose_str or (str(dc.get("dose") or "").strip() if dc else "")
                    use_days = days_val
                    if use_days <= 1 and dc and dc.get("default_injections"):
                        md = re.search(r"(\d+)", str(dc["default_injections"]))
                        if md:
                            use_days = int(md.group(1))
                    resolved_treats.append({
                        "treat_code": t_code, "treat_name": t_name,
                        "drug_code": d_code, "drug_name": d_name,
                        "app_drug": dp, "dose": use_dose, "days": use_days,
                    })
            elif len(drug_parts) == 1:
                dp = drug_parts[0]
                d_code, d_name, dc = _lookup_drug(dp)
                tp_cand = treat_parts[0] if treat_parts else (dc.get("method") if dc and dc.get("method") else "")
                if tp_cand in ("טיפול תרופתי", "טיפול", "") and dc and dc.get("method"):
                    tp_cand = str(dc["method"])
                t_code, t_name = _lookup_treat(tp_cand)
                use_dose = dose_str or (str(dc.get("dose") or "").strip() if dc else "")
                use_days = days_val
                if use_days <= 1 and dc and dc.get("default_injections"):
                    md = re.search(r"(\d+)", str(dc["default_injections"]))
                    if md:
                        use_days = int(md.group(1))
                resolved_treats.append({
                    "treat_code": t_code, "treat_name": t_name,
                    "drug_code": d_code, "drug_name": d_name,
                    "app_drug": dp, "dose": use_dose, "days": use_days,
                })
            elif treat_parts:
                for tp in treat_parts:
                    if tp in ("כללי", "טיפול תרופתי"):
                        continue
                    t_code, t_name = _lookup_treat(tp)
                    resolved_treats.append({
                        "treat_code": t_code, "treat_name": t_name,
                        "drug_code": "999", "drug_name": "כללי",
                        "app_drug": "", "dose": dose_str, "days": days_val,
                    })

        # Deduplicate resolved treatments (e.g. if both 'Excenel' and 'אקסאנל RTU' resolved to drug_code '2082')
        dedup_treats: dict[tuple[str, str], dict[str, Any]] = {}
        for rt in resolved_treats:
            dk = rt["drug_code"] if rt["drug_code"] and rt["drug_code"] != "999" else f"n:{rt['drug_name'].lower()}"
            key = (dk, "") if rt["drug_code"] and rt["drug_code"] != "999" else (dk, rt["treat_code"])
            prev = dedup_treats.get(key)
            if not prev:
                dedup_treats[key] = rt
            else:
                if (prev["treat_code"] in ("", "999")) and rt["treat_code"] not in ("", "999"):
                    prev["treat_code"], prev["treat_name"] = rt["treat_code"], rt["treat_name"]
                if not prev["dose"] and rt["dose"]:
                    prev["dose"] = rt["dose"]
                prev["days"] = max(prev["days"], rt["days"])
        resolved_treats = list(dedup_treats.values())

        # Fallback diagnosis when none selected
        if not canon_diags:
            if bcs_val is not None and not resolved_treats:
                canon_diags = ["בסדר"]
            else:
                canon_diags = ["כללי"]

        # --- Pair diagnoses & treatments: 1 row per diagnosis/treatment ---
        pairs: list[tuple[str, dict[str, Any] | None]] = []
        if not resolved_treats:
            pairs = [(d, None) for d in canon_diags]
        elif len(canon_diags) == 1:
            pairs = [(canon_diags[0], t) for t in resolved_treats]
        else:
            benign_d = [d for d in canon_diags if _is_no_treatment_diag(d)]
            path_d = [d for d in canon_diags if not _is_no_treatment_diag(d)]
            for bd in benign_d:
                pairs.append((bd, None))
            if not path_d:
                # Attach treatments to first diagnosis as separate rows, rest standalone
                for t in resolved_treats:
                    pairs.append((canon_diags[0], t))
                # avoid duplicating canon_diags[0] already emitted in benign_d
                pairs = [(d, t) for (d, t) in pairs if not (d == canon_diags[0] and t is None)]
            elif len(path_d) == 1:
                for t in resolved_treats:
                    pairs.append((path_d[0], t))
            else:
                bucket: dict[str, list[dict[str, Any]]] = {pd: [] for pd in path_d}
                for t in resolved_treats:
                    best_pd = max(path_d, key=lambda pd: _diag_treat_affinity(pd, t["drug_name"] + " " + t["app_drug"], t["treat_name"]))
                    bucket[best_pd].append(t)
                for pd in path_d:
                    if bucket[pd]:
                        for t in bucket[pd]:
                            pairs.append((pd, t))
                    else:
                        pairs.append((pd, None))

        if vc.get("needs_followup"):
            note_tags.append("לזמן שוב")
        if vc.get("send_to_trim"):
            note_tags.append("לטלף")

        is_pure_bcs = (canon_diags == ["בסדר"] and bcs_val is not None and not resolved_treats)
        is_verified_cow = (cow in verified_diag_cows) or (is_pure_bcs and cow in verified_bcs_cows)
        if is_verified_cow:
            cow_status = "verified"
        else:
            cow_status = outbox_status.get(cow) or "pending"

        for r_idx, (diag_str, t_obj) in enumerate(pairs):
            d_code, d_name = _lookup_diag(diag_str)
            if t_obj:
                t_code, t_name = t_obj["treat_code"], t_obj["treat_name"]
                dr_code, dr_name = t_obj["drug_code"], t_obj["drug_name"]
                t_meta = " · ".join(x for x in [
                    t_obj["dose"],
                    f"{t_obj['days']} ימים" if (t_obj["days"] or 1) > 1 else "",
                ] if x)
            else:
                t_code, t_name = "", ""
                dr_code, dr_name = "", ""
                t_meta = ""

            row_notes = list(note_tags)
            if t_meta:
                row_notes.append(t_meta)
            # Include short clean vet note only when no specific tags already captured it or unknown diag
            if not d_code and raw_notes:
                row_notes.append(raw_notes[:60])

            missing_codes = []
            if not d_code:
                missing_codes.append(f"אבחנה '{d_name}'")
            if t_name and not t_code:
                missing_codes.append(f"טיפול '{t_name}'")
            if dr_name and not dr_code:
                missing_codes.append(f"תרופה '{dr_name}'")

            feed_rows.append({
                "row_num": len(feed_rows) + 1,
                "cow_row_index": r_idx,
                "cow_row_count": len(pairs),
                "cow_number": cow,
                "group_num": vc.get("group_num") or "",
                "visit_date": vdate.isoformat(),
                "reason_code": reason_code or "",
                "reason_name": reason_name,
                "diag_code": d_code or "",
                "diag_name": d_name,
                "treat_code": t_code,
                "treat_name": t_name,
                "drug_code": dr_code,
                "drug_name": dr_name,
                "bcs": bcs_val,
                "bcs_type": bcs_type or "",
                "noa_note": " | ".join(dict.fromkeys(x for x in row_notes if x)),
                "vet_notes_raw": raw_notes,
                "noa_status": cow_status,
                "needs_review": bool(missing_codes),
                "missing_note": ", ".join(missing_codes),
            })

    summary = {
        "total_visit_cows": len(vcows),
        "documented_cows": cow_summary_done,
        "untreated_cows": len(untreated_cows),
        "total_rows": len(feed_rows),
        "verified_rows": sum(1 for r in feed_rows if r["noa_status"] == "verified"),
        "sent_rows": sum(1 for r in feed_rows if r["noa_status"] == "sent"),
        "pending_rows": sum(1 for r in feed_rows if r["noa_status"] == "pending"),
        "needs_review_rows": sum(1 for r in feed_rows if r["needs_review"]),
        "pending_sync_approvals": len(pending_sync_approvals),
    }
    return {
        "farm_id": farm_id,
        "visit_date": vdate.isoformat(),
        "summary": summary,
        "rows": feed_rows,
        "untreated_cows": untreated_cows,
        "pending_sync_approvals": pending_sync_approvals,
        "available_sync_treatments": NOA_SYNC_TREATMENTS,
    }


@router.get("/visits/{visit_date}/noa-feed")
def get_visit_noa_feed(farm_id: str, visit_date: str, request: Request, format: str = "json"):
    """Return expanded NOA-ready visit table (1 row per diagnosis/treatment) with official codes 825/875/910/877."""
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    vdate = _parse_date(visit_date)
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            data = _build_visit_noa_feed(cur, farm_id, vdate)
        if format.lower() == "csv":
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow([
                "#", "תאריך", "פרה", "קבוצה", "קוד סיבה 825", "סיבת זימון",
                "קוד אבחנה 875", "אבחנה לנעה", "קוד טיפול 910", "טיפול לנעה",
                "קוד תרופה 877", "תרופה לנעה", "צ.ג.", "סוג צ.ג.", "הערה לנעה", "סטטוס נעה",
            ])
            for r in data["rows"]:
                w.writerow([
                    r["row_num"], r["visit_date"], r["cow_number"], r["group_num"],
                    r["reason_code"], r["reason_name"], r["diag_code"], r["diag_name"],
                    r["treat_code"], r["treat_name"], r["drug_code"], r["drug_name"],
                    "" if r["bcs"] is None else r["bcs"], r["bcs_type"], r["noa_note"], r["noa_status"],
                ])
            csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
            return Response(
                content=csv_bytes,
                media_type="text/csv; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="vet_noa_feed_{vdate.isoformat()}.csv"'},
            )
        return data
    finally:
        conn.close()


class MarkNoaFeedBody(BaseModel):
    cow_numbers: list[str] | None = None
    status: str = "sent"


@router.post("/visits/{visit_date}/noa-feed/mark")
def mark_visit_noa_feed(farm_id: str, visit_date: str, body: MarkNoaFeedBody, request: Request):
    """Mark one or all cows in a vet visit as entered/pending/skipped in NOA outbox."""
    require_farm_access(request, farm_id, allow_worker=True)
    vdate = _parse_date(visit_date)
    st = _clean_text(body.status)
    if st not in ("sent", "pending", "skipped"):
        raise HTTPException(status_code=400, detail="Invalid status")
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            data = _build_visit_noa_feed(cur, farm_id, vdate)
            target_cows = set(str(x).strip() for x in (body.cow_numbers or []))
            if not target_cows:
                target_cows = {r["cow_number"] for r in data["rows"]}
            by_cow: dict[str, dict[str, Any]] = {}
            for r in data["rows"]:
                if r["cow_number"] in target_cows and r["cow_number"] not in by_cow:
                    by_cow[r["cow_number"]] = r
            updated = 0
            for cow in target_cows:
                cur.execute(
                    "SELECT id::text AS id FROM vet_visit_cows WHERE farm_id=%s AND visit_date=%s AND cow_number=%s AND COALESCE(is_deleted,FALSE)=FALSE LIMIT 1;",
                    (farm_id, vdate, cow),
                )
                vc_row = cur.fetchone()
                if not vc_row:
                    continue
                cur.execute(
                    "UPDATE noa_vet_outbox SET status=%s, updated_at=NOW() WHERE farm_id=%s AND visit_date=%s AND cow_number=%s;",
                    (st, farm_id, vdate, cow),
                )
                if cur.rowcount == 0:
                    rep = by_cow.get(cow) or {}
                    cur.execute("""
                        INSERT INTO noa_vet_outbox (
                            farm_id, cow_visit_id, cow_number, visit_date, event_kind,
                            diag_name, noa_diag_code, treat_name, noa_treat_code,
                            drug_name, noa_drug_code, vet_bcs, notes, status
                        ) VALUES (%s, %s::uuid, %s, %s, 'vet_exam', %s, %s, %s, %s, %s, %s, %s, %s, %s);
                    """, (
                        farm_id, vc_row["id"], cow, vdate,
                        rep.get("diag_name"), int(rep["diag_code"]) if str(rep.get("diag_code") or "").isdigit() else None,
                        rep.get("treat_name"), int(rep["treat_code"]) if str(rep.get("treat_code") or "").isdigit() else None,
                        rep.get("drug_name"), str(rep.get("drug_code") or "").strip() or None,
                        rep.get("bcs"), rep.get("noa_note"), st,
                    ))
                updated += 1
        conn.commit()
        _invalidate_vet_cache(farm_id)
        return {"ok": True, "updated_cows": updated, "status": st}
    finally:
        conn.close()
