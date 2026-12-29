"""BakAI-II Universal Herd Research & Early-Warning Precursor Engine.

Provides multi-farm, NOA-grounded clinical & operational research tools for BakAI AI Chat:
1. NOA definition discovery & user-refined preset management (strictly bounded to NOA items)
2. Backtesting disease/event precursor engine (T-14..T+3) with dual normalization:
   - Self-baseline (same cow, earlier pre-incubation window in same lactation)
   - Herd cohort (healthy peers in matching parity & DIM week)
3. Cross-table herd cohort & multi-metric slicing across active & exited cows
4. Internet veterinary literature lookup grounded via Google Search
"""
from __future__ import annotations

import base64
import datetime as dt
from html.parser import HTMLParser
import ipaddress
import json
import math
import os
import re
import socket
from typing import Any
from urllib.parse import urljoin, urlparse, urlunparse

import httpx

from backend.auth import resolve_farm_db_conn

_PRESET_SCHEMA_READY = False

# Curated NOA topic starters (strictly used as NOA matching seeds; user can expand/refine per farm)
DEFAULT_TOPIC_SEEDS: dict[str, dict[str, Any]] = {
    "mastitis": {
        "label": "דלקות עטין",
        "include_diagnoses": ["ד.עטין", "עטין חשודה", "עטין קלינית", "מסטיטיס", "mastitis"],
        "exclude_diagnoses": ["יבוש", "ייבוש", "dry"],
        "include_treatments": ["הזרקה לעטין", "עטין", "שטיפת עטין"],
        "exclude_treatments": ["תכשיר יובש לעטין", "ייבוש לעטין", "יבוש לעטין"],
        "include_drugs": ["טרקסין", "קובקטן", "מסטילקס", "סינולוקס LC", "קלובמילק", "אורבנין"],
        "exclude_drugs": ["נפפנזל", "אורבנין DC", "ספאקלוקס DC", "בובקלוקס"],
    },
    "metritis": {
        "label": "דלקות רחם / מטריטיס",
        "include_diagnoses": ["דלקת רחם", "מטריטיס", "רחם", "הפרשות רחם", "עצירת שליה", "שליה"],
        "exclude_diagnoses": ["ב.א. מין תקינה"],
        "include_treatments": ["שטיפת רחם", "נרות לרחם"],
        "exclude_treatments": [],
        "include_drugs": ["מטריקיור"],
        "exclude_drugs": [],
    },
    "ketosis": {
        "label": "קטוזיס והפרעות מטבוליות",
        "include_diagnoses": ["קטוזיס", "קטוז", "הפרעה מטבולית", "קדחת חלב", "חלבון", "חמצת"],
        "exclude_diagnoses": ["שלילי", "ללא קטוזיס", "תקין"],
        "include_treatments": ["פרופילן", "גליקול", "קלציום", "דקסטרוז", "עירוי"],
        "exclude_treatments": [],
        "include_drugs": ["פרופילן", "קלציום"],
        "exclude_drugs": [],
    },
    "lameness": {
        "label": "צליעות ובעיות טלפיים",
        "include_diagnoses": ["צליעה", "צולעת", "טילוף", "טלף", "פנריציום", "דרמטיטיס", "כיב", "סוליה"],
        "exclude_diagnoses": [],
        "include_treatments": ["טילוף", "סנדל", "חבישה"],
        "exclude_treatments": [],
        "include_drugs": [],
        "exclude_drugs": [],
    },
    "digestive": {
        "label": "בעיות עיכול / הסטת קיבה",
        "include_diagnoses": ["עיכול", "אצידוזיס", "הסטת קיבה", "קיבה", "שלשול", "נפיחות", "חוסר תיאבון"],
        "exclude_diagnoses": [],
        "include_treatments": ["זונדה", "הגמעה"],
        "exclude_treatments": [],
        "include_drugs": [],
        "exclude_drugs": [],
    },
    "abortion": {
        "label": "הפלות וכשלי הריון",
        "include_diagnoses": ["הפלה", "ספיגה"],
        "exclude_diagnoses": [],
        "include_treatments": [],
        "exclude_treatments": [],
        "include_drugs": [],
        "exclude_drugs": [],
        "event_categories": ["ABORTION", "DIAG_TREAT"],
    },
    "high_scc": {
        "label": "עליית תאים סומטיים בביקורת חלב (SCC)",
        "include_diagnoses": [],
        "exclude_diagnoses": [],
        "include_treatments": [],
        "exclude_treatments": [],
        "include_drugs": [],
        "exclude_drugs": [],
        "event_categories": [],
        "default_scc_min": 400,
    },
}

_TOPIC_ALIASES = {
    "דלקת עטין": "mastitis",
    "דלקות עטין": "mastitis",
    "עטין": "mastitis",
    "מסטיטיס": "mastitis",
    "mastitis": "mastitis",
    "דלקת רחם": "metritis",
    "דלקות רחם": "metritis",
    "מטריטיס": "metritis",
    "רחם": "metritis",
    "metritis": "metritis",
    "קטוזיס": "ketosis",
    "מטבולי": "ketosis",
    "קדחת חלב": "ketosis",
    "ketosis": "ketosis",
    "צליעה": "lameness",
    "צליעות": "lameness",
    "טילוף": "lameness",
    "lameness": "lameness",
    "עיכול": "digestive",
    "הסטת קיבה": "digestive",
    "אצידוזיס": "digestive",
    "digestive": "digestive",
    "הפלה": "abortion",
    "הפלות": "abortion",
    "abortion": "abortion",
    "סומטי": "high_scc",
    "סומטיות": "high_scc",
    "תאים סומטיים": "high_scc",
    "scc": "high_scc",
    "ביקורת חלב": "high_scc",
}


def _clean(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()


def _f(v: Any) -> float | None:
    if v is None:
        return None
    try:
        x = float(v)
        return None if (math.isnan(x) or math.isinf(x)) else x
    except (TypeError, ValueError):
        return None


def _ensure_presets_schema(conn) -> None:
    global _PRESET_SCHEMA_READY
    if _PRESET_SCHEMA_READY:
        return
    with conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS farm_research_presets (
                farm_id VARCHAR(20) NOT NULL,
                topic_key VARCHAR(64) NOT NULL,
                label TEXT NOT NULL,
                include_diagnoses JSONB NOT NULL DEFAULT '[]'::jsonb,
                exclude_diagnoses JSONB NOT NULL DEFAULT '[]'::jsonb,
                include_treatments JSONB NOT NULL DEFAULT '[]'::jsonb,
                exclude_treatments JSONB NOT NULL DEFAULT '[]'::jsonb,
                include_drugs JSONB NOT NULL DEFAULT '[]'::jsonb,
                exclude_drugs JSONB NOT NULL DEFAULT '[]'::jsonb,
                updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
                PRIMARY KEY (farm_id, topic_key)
            );
        """)
    conn.commit()
    _PRESET_SCHEMA_READY = True


def _resolve_topic_key(topic_or_query: str | None) -> str | None:
    q = _clean(topic_or_query).lower()
    if not q:
        return None
    if q in DEFAULT_TOPIC_SEEDS:
        return q
    for k, target in _TOPIC_ALIASES.items():
        if k in q:
            return target
    return None


def _load_noa_vocabulary(cur) -> dict[str, Any]:
    """Collect real NOA diagnoses, treatments, and drugs from reference tables and events_ledger."""
    ref_items: dict[str, list[dict[str, str]]] = {"diagnoses": [], "treatments": [], "drugs": []}
    try:
        cur.execute("""
            SELECT table_key, item_code, item_name
            FROM farm_reference_rows
            WHERE table_key IN ('diagnoses', 'treatments', 'drugs')
              AND COALESCE(is_active, TRUE) = TRUE
              AND NULLIF(TRIM(item_name), '') IS NOT NULL
            ORDER BY table_key, row_index ASC;
        """)
        for r in cur.fetchall():
            ref_items.setdefault(r["table_key"], []).append({
                "code": _clean(r.get("item_code")),
                "name": _clean(r.get("item_name")),
            })
    except Exception:
        cur.connection.rollback()

    observed_diag: dict[str, int] = {}
    observed_treat: dict[str, int] = {}
    observed_drug: dict[str, int] = {}
    cur.execute("""
        SELECT
            COALESCE(NULLIF(TRIM(payload->'fields'->>'אבחנה'), ''), NULLIF(TRIM(payload->>'diagnosis'), ''), '') AS diag,
            COALESCE(NULLIF(TRIM(payload->'fields'->>'טיפול'), ''), NULLIF(TRIM(payload->>'treatment'), ''), '') AS treat,
            COALESCE(NULLIF(TRIM(payload->'fields'->>'תרופה'), ''), NULLIF(TRIM(payload->>'medication'), ''), '') AS drug,
            COUNT(*) AS cnt
        FROM events_ledger
        WHERE event_category = 'DIAG_TREAT'
          AND event_date >= NOW() - INTERVAL '18 months'
        GROUP BY 1, 2, 3;
    """)
    for r in cur.fetchall():
        c = int(r["cnt"] or 0)
        if r["diag"]:
            observed_diag[r["diag"]] = observed_diag.get(r["diag"], 0) + c
        if r["treat"]:
            observed_treat[r["treat"]] = observed_treat.get(r["treat"], 0) + c
        if r["drug"]:
            observed_drug[r["drug"]] = observed_drug.get(r["drug"], 0) + c

    all_noa_diag_names = {x["name"] for x in ref_items.get("diagnoses", [])} | set(observed_diag.keys())
    all_noa_treat_names = {x["name"] for x in ref_items.get("treatments", [])} | set(observed_treat.keys())
    all_noa_drug_names = {x["name"] for x in ref_items.get("drugs", [])} | set(observed_drug.keys())

    return {
        "ref_items": ref_items,
        "observed_diag": observed_diag,
        "observed_treat": observed_treat,
        "observed_drug": all_noa_drug_names and observed_drug or {},
        "all_diag": all_noa_diag_names,
        "all_treat": all_noa_treat_names,
        "all_drug": all_noa_drug_names,
    }


def _get_sensor_coverage(cur) -> dict[str, Any]:
    """Inspect real date coverage across every telemetry table in the farm DB."""
    cov: dict[str, Any] = {}
    queries = [
        ("noa_daily_milk", "SELECT COUNT(*) AS rows, COUNT(DISTINCT animal_uuid) AS cows, MIN(milk_date) AS min_d, MAX(milk_date) AS max_d FROM noa_daily_milk"),
        ("rumination_history", "SELECT COUNT(*) AS rows, COUNT(DISTINCT animal_uuid) AS cows, MIN(report_date) AS min_d, MAX(report_date) AS max_d FROM afimilk_rumination_history WHERE daily_rumination_min IS NOT NULL OR daily_eating_min IS NOT NULL"),
        ("afimilk_daily_metrics", "SELECT COUNT(*) AS rows, COUNT(DISTINCT animal_uuid) AS cows, MIN(report_date) AS min_d, MAX(report_date) AS max_d FROM afimilk_daily_metrics"),
        ("afimilk_lactation_daily", "SELECT COUNT(*) AS rows, COUNT(DISTINCT farm_tag) AS cows, MIN(report_date) AS min_d, MAX(report_date) AS max_d FROM afimilk_lactation_daily"),
        ("milk_reviews", "SELECT COUNT(*) AS rows, COUNT(DISTINCT animal_uuid) AS cows, MIN(review_date) AS min_d, MAX(review_date) AS max_d FROM noa_milk_reviews"),
        ("cattleeye_observations", "SELECT COUNT(*) AS rows, COUNT(DISTINCT animal_uuid) AS cows, MIN(observed_date_il) AS min_d, MAX(observed_date_il) AS max_d FROM cattleeye_observations WHERE animal_uuid IS NOT NULL"),
        ("milking_events", "SELECT COUNT(*) AS rows, COUNT(DISTINCT animal_uuid) AS cows, MIN((event_date AT TIME ZONE 'Asia/Jerusalem')::date) AS min_d, MAX((event_date AT TIME ZONE 'Asia/Jerusalem')::date) AS max_d FROM events_ledger WHERE event_category = 'MILKING' AND NULLIF(payload->>'fat_pct','') IS NOT NULL"),
    ]
    for name, sql in queries:
        try:
            cur.execute(sql)
            r = dict(cur.fetchone() or {})
            cov[name] = {
                "rows": int(r.get("rows") or 0),
                "cows": int(r.get("cows") or 0),
                "min_date": str(r["min_d"]) if r.get("min_d") else None,
                "max_date": str(r["max_d"]) if r.get("max_d") else None,
            }
        except Exception:
            cur.connection.rollback()
            cov[name] = {"rows": 0, "cows": 0, "min_date": None, "max_date": None}
    return cov


def _load_effective_filter(
    cur,
    farm_id: str,
    topic: str | None,
    include_diagnoses: list[str] | None,
    exclude_diagnoses: list[str] | None,
    include_treatments: list[str] | None,
    exclude_treatments: list[str] | None,
    include_drugs: list[str] | None,
    exclude_drugs: list[str] | None,
    event_categories: list[str] | None,
) -> dict[str, Any]:
    tkey = _resolve_topic_key(topic)
    saved: dict[str, Any] | None = None
    if tkey:
        try:
            cur.execute("SELECT * FROM farm_research_presets WHERE farm_id = %s AND topic_key = %s;", (farm_id, tkey))
            row = cur.fetchone()
            if row:
                saved = dict(row)
        except Exception:
            cur.connection.rollback()

    seed = DEFAULT_TOPIC_SEEDS.get(tkey or "", {})
    base = saved or seed

    def _merge(explicit: list[str] | None, key: str) -> list[str]:
        if explicit is not None:
            return [_clean(x) for x in explicit if _clean(x)]
        return [_clean(x) for x in (base.get(key) or []) if _clean(x)]

    if event_categories is not None:
        cats = [_clean(x) for x in event_categories if _clean(x) and _clean(x) != "MILKING"]
    elif "event_categories" in seed:
        cats = [_clean(x) for x in (seed.get("event_categories") or []) if _clean(x)]
    else:
        cats = ["DIAG_TREAT"]
    return {
        "topic_key": tkey or _clean(topic) or "custom",
        "label": (saved or seed).get("label") or _clean(topic) or "מחקר מותאם אישית",
        "from_saved_preset": bool(saved),
        "include_diagnoses": _merge(include_diagnoses, "include_diagnoses"),
        "exclude_diagnoses": _merge(exclude_diagnoses, "exclude_diagnoses"),
        "include_treatments": _merge(include_treatments, "include_treatments"),
        "exclude_treatments": _merge(exclude_treatments, "exclude_treatments"),
        "include_drugs": _merge(include_drugs, "include_drugs"),
        "exclude_drugs": _merge(exclude_drugs, "exclude_drugs"),
        "event_categories": cats,
        "default_scc_min": seed.get("default_scc_min"),
    }


def discover_noa_research_definitions(
    topic_or_query: str = "",
    months_back: int = 12,
    farm_id: str = "0320013",
) -> dict[str, Any]:
    """Discover real NOA diagnoses/treatments/drugs, event counts, and telemetry coverage for a farm."""
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_presets_schema(conn)
        with conn.cursor() as cur:
            vocab = _load_noa_vocabulary(cur)
            coverage = _get_sensor_coverage(cur)
            tkey = _resolve_topic_key(topic_or_query)
            flt = _load_effective_filter(cur, farm_id, topic_or_query, None, None, None, None, None, None, None)

            safe_m = max(1, min(int(months_back or 12), 60))
            cur.execute("""
                SELECT
                    COALESCE(NULLIF(TRIM(payload->'fields'->>'אבחנה'), ''), NULLIF(TRIM(payload->>'diagnosis'), ''), '(ללא אבחנה)') AS diag,
                    COALESCE(NULLIF(TRIM(payload->'fields'->>'טיפול'), ''), NULLIF(TRIM(payload->>'treatment'), ''), '') AS treat,
                    COALESCE(NULLIF(TRIM(payload->'fields'->>'תרופה'), ''), NULLIF(TRIM(payload->>'medication'), ''), '') AS drug,
                    COUNT(*) AS raw_events,
                    COUNT(DISTINCT animal_uuid) AS cows
                FROM events_ledger
                WHERE event_category = 'DIAG_TREAT'
                  AND event_date >= NOW() - (%s || ' months')::interval
                GROUP BY 1, 2, 3
                ORDER BY raw_events DESC
                LIMIT 250;
            """, (safe_m,))
            combos = [dict(r) for r in cur.fetchall()]

            q_tokens = [tok.lower() for tok in re.split(r"[\s,]+", _clean(topic_or_query)) if len(tok) >= 2]
            inc_tokens = [x.lower() for x in (flt["include_diagnoses"] + flt["include_treatments"] + flt["include_drugs"])]
            exc_tokens = [x.lower() for x in (flt["exclude_diagnoses"] + flt["exclude_treatments"] + flt["exclude_drugs"])]
            search_tokens = list({*q_tokens, *inc_tokens})

            matched_combos: list[dict[str, Any]] = []
            excluded_or_nearby: list[dict[str, Any]] = []
            for row in combos:
                blob = f"{row['diag']} {row['treat']} {row['drug']}".lower()
                is_hit = any(t in blob for t in search_tokens) if search_tokens else False
                is_exc = any(t in blob for t in exc_tokens) if exc_tokens else False
                if is_hit and not is_exc:
                    matched_combos.append(row)
                elif is_hit and is_exc:
                    excluded_or_nearby.append({**row, "reason_excluded": "הוחרג (כגון ייבוש/תקין)"})

            top_diags = sorted(vocab["observed_diag"].items(), key=lambda kv: -kv[1])[:35]
            top_treats = sorted(vocab["observed_treat"].items(), key=lambda kv: -kv[1])[:25]

            return json.loads(json.dumps({
                "farm_id": farm_id,
                "months_back": safe_m,
                "resolved_topic": tkey,
                "effective_filter": flt,
                "matched_noa_events": matched_combos[:40],
                "excluded_candidates": excluded_or_nearby[:20],
                "top_observed_noa_diagnoses": [{"name": k, "events_18m": v} for k, v in top_diags],
                "top_observed_noa_treatments": [{"name": k, "events_18m": v} for k, v in top_treats],
                "noa_catalog_counts": {k: len(v) for k, v in vocab["ref_items"].items()},
                "sensor_coverage": coverage,
                "available_presets": [{"topic": k, "label": v["label"]} for k, v in DEFAULT_TOPIC_SEEDS.items()],
                "note": "הגדרות האבחנות והטיפולים מוגבלות לערכי נעה הקיימים ברפת; ניתן להרחיב או לסנן אבחנות, טיפולים, תרופות או סף סומטיים בכל שאילתה.",
            }, ensure_ascii=False, default=str))
    finally:
        conn.close()


def manage_noa_research_preset(
    action: str = "get",
    topic_key: str = "mastitis",
    label: str = "",
    include_diagnoses: list[str] | None = None,
    exclude_diagnoses: list[str] | None = None,
    include_treatments: list[str] | None = None,
    exclude_treatments: list[str] | None = None,
    include_drugs: list[str] | None = None,
    exclude_drugs: list[str] | None = None,
    farm_id: str = "0320013",
) -> dict[str, Any]:
    """Read or save farm-specific research filter presets strictly validated against NOA terms."""
    tkey = _resolve_topic_key(topic_key) or re.sub(r"[^a-zA-Z0-9_-]", "", _clean(topic_key)) or "custom"
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_presets_schema(conn)
        with conn.cursor() as cur:
            if (action or "get").lower() == "get":
                return discover_noa_research_definitions(topic_or_query=tkey, farm_id=farm_id)

            vocab = _load_noa_vocabulary(cur)
            known_diag_blob = " | ".join(vocab["all_diag"]).lower()
            known_treat_blob = " | ".join(vocab["all_treat"]).lower()
            known_drug_blob = " | ".join(vocab["all_drug"]).lower()

            def _validate_terms(terms: list[str] | None, blob: str, kind_lbl: str) -> tuple[list[str], list[str]]:
                kept, rejected = [], []
                for raw in terms or []:
                    t = _clean(raw)
                    if not t:
                        continue
                    if not blob or t.lower() in blob:
                        kept.append(t)
                    else:
                        rejected.append(f"{t} (לא קיים ברשימות נעה של {kind_lbl})")
                return kept, rejected

            inc_d, rej_d = _validate_terms(include_diagnoses, known_diag_blob, "אבחנות")
            exc_d, _ = _validate_terms(exclude_diagnoses, known_diag_blob, "אבחנות")
            inc_t, rej_t = _validate_terms(include_treatments, known_treat_blob, "טיפולים")
            exc_t, _ = _validate_terms(exclude_treatments, known_treat_blob, "טיפולים")
            inc_m, rej_m = _validate_terms(include_drugs, known_drug_blob, "תרופות")
            exc_m, _ = _validate_terms(exclude_drugs, known_drug_blob, "תרופות")

            rejected = rej_d + rej_t + rej_m
            if rejected and not (inc_d or inc_t or inc_m):
                return {
                    "ok": False,
                    "error": "הגדרות האבחנות והטיפולים מוגבלות לנעה בלבד; לא נמצאו המונחים ברשימות נעה.",
                    "rejected_terms": rejected,
                }

            eff_label = _clean(label) or (DEFAULT_TOPIC_SEEDS.get(tkey) or {}).get("label") or tkey
            cur.execute("""
                INSERT INTO farm_research_presets (
                    farm_id, topic_key, label, include_diagnoses, exclude_diagnoses,
                    include_treatments, exclude_treatments, include_drugs, exclude_drugs, updated_at
                ) VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb, NOW())
                ON CONFLICT (farm_id, topic_key) DO UPDATE SET
                    label = EXCLUDED.label,
                    include_diagnoses = EXCLUDED.include_diagnoses,
                    exclude_diagnoses = EXCLUDED.exclude_diagnoses,
                    include_treatments = EXCLUDED.include_treatments,
                    exclude_treatments = EXCLUDED.exclude_treatments,
                    include_drugs = EXCLUDED.include_drugs,
                    exclude_drugs = EXCLUDED.exclude_drugs,
                    updated_at = NOW();
            """, (
                farm_id, tkey, eff_label,
                json.dumps(inc_d, ensure_ascii=False), json.dumps(exc_d, ensure_ascii=False),
                json.dumps(inc_t, ensure_ascii=False), json.dumps(exc_t, ensure_ascii=False),
                json.dumps(inc_m, ensure_ascii=False), json.dumps(exc_m, ensure_ascii=False),
            ))
        conn.commit()
        return {
            "ok": True,
            "farm_id": farm_id,
            "topic_key": tkey,
            "label": eff_label,
            "saved": {
                "include_diagnoses": inc_d, "exclude_diagnoses": exc_d,
                "include_treatments": inc_t, "exclude_treatments": exc_t,
                "include_drugs": inc_m, "exclude_drugs": exc_m,
            },
            "rejected_non_noa_terms": rejected,
        }
    finally:
        conn.close()


def _matches_filter(ev: dict[str, Any], flt: dict[str, Any]) -> bool:
    diag = (ev.get("diag") or "").lower()
    treat = (ev.get("treat") or "").lower()
    drug = (ev.get("drug") or "").lower()
    desc = (ev.get("desc") or "").lower()
    cat = (ev.get("event_category") or "")

    for ex in flt["exclude_diagnoses"]:
        if ex.lower() in diag or ex.lower() in desc:
            return False
    for ex in flt["exclude_treatments"]:
        if ex.lower() in treat or ex.lower() in desc:
            return False
    for ex in flt["exclude_drugs"]:
        if ex.lower() in drug or ex.lower() in desc:
            return False

    if cat == "MILKING":
        return False

    if cat in ("ABORTION", "AFIMILK_DISTRESS") and cat in flt["event_categories"] and not (
        flt["include_diagnoses"] or flt["include_treatments"] or flt["include_drugs"]
    ):
        return True

    has_any_inc = bool(flt["include_diagnoses"] or flt["include_treatments"] or flt["include_drugs"])
    if not has_any_inc:
        return bool(cat == "DIAG_TREAT")

    if any(t.lower() in diag or t.lower() in desc for t in flt["include_diagnoses"]):
        return True
    if any(t.lower() in treat or t.lower() in desc for t in flt["include_treatments"]):
        return True
    if any(t.lower() in drug or t.lower() in desc for t in flt["include_drugs"]):
        return True
    return False


def _mean_or_none(vals: list[float]) -> float | None:
    return (sum(vals) / len(vals)) if vals else None


def _median_or_none(vals: list[float]) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    n = len(s)
    m = n // 2
    return s[m] if n % 2 else (s[m - 1] + s[m]) / 2.0


def _round_opt(v: float | None, d: int = 2) -> float | None:
    return round(v, d) if v is not None else None


def analyze_disease_precursors(
    topic: str = "mastitis",
    months_back: int = 12,
    days_before: int = 14,
    days_after: int = 3,
    episode_gap_days: int = 14,
    include_diagnoses: list[str] | None = None,
    exclude_diagnoses: list[str] | None = None,
    include_treatments: list[str] | None = None,
    exclude_treatments: list[str] | None = None,
    include_drugs: list[str] | None = None,
    exclude_drugs: list[str] | None = None,
    event_categories: list[str] | None = None,
    scc_min: int | None = None,
    herd_status: str = "ALL",
    lactation_filter: str = "ALL",
    dim_min: int | None = None,
    dim_max: int | None = None,
    group_filter: str | None = None,
    farm_id: str = "0320013",
) -> dict[str, Any]:
    """Backtest biological precursor signatures across herd events using self-baseline AND herd cohort normalization."""
    safe_m = max(1, min(int(months_back or 12), 60))
    pre_d = max(3, min(int(days_before or 14), 30))
    post_d = max(0, min(int(days_after if days_after is not None else 3), 14))
    gap_d = max(1, min(int(episode_gap_days or 14), 60))
    base_lookback = max(21, pre_d + 7)  # T-21..T-10 self-baseline window inside same lactation

    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_presets_schema(conn)
        with conn.cursor() as cur:
            flt = _load_effective_filter(
                cur, farm_id, topic,
                include_diagnoses, exclude_diagnoses,
                include_treatments, exclude_treatments,
                include_drugs, exclude_drugs,
                event_categories,
            )
            coverage = _get_sensor_coverage(cur)

            effective_scc_min = scc_min if scc_min is not None else flt.get("default_scc_min")
            if effective_scc_min is not None and not (
                flt["include_diagnoses"] or flt["include_treatments"] or flt["include_drugs"]
            ) and event_categories is None:
                flt["event_categories"] = []

            # 1. Fetch candidate events across ALL cows (ACTIVE + EXITED)
            raw_candidates: list[dict[str, Any]] = []
            if flt["event_categories"]:
                cur.execute("""
                    SELECT
                        e.animal_uuid::text AS animal_uuid,
                        a.farm_tag,
                        COALESCE(cms.herd_status, 'UNKNOWN') AS herd_status,
                        COALESCE(cms.current_group, a.current_group, '') AS current_group,
                        e.event_category,
                        (e.event_date AT TIME ZONE 'Asia/Jerusalem')::date AS ev_date,
                        COALESCE(NULLIF(TRIM(e.payload->'fields'->>'אבחנה'), ''), NULLIF(TRIM(e.payload->>'diagnosis'), ''), '') AS diag,
                        COALESCE(NULLIF(TRIM(e.payload->'fields'->>'טיפול'), ''), NULLIF(TRIM(e.payload->>'treatment'), ''), '') AS treat,
                        COALESCE(NULLIF(TRIM(e.payload->'fields'->>'תרופה'), ''), NULLIF(TRIM(e.payload->>'medication'), ''), '') AS drug,
                        COALESCE(NULLIF(TRIM(e.payload->'fields'->>'תאור הארוע'), ''), '') AS desc_txt
                    FROM events_ledger e
                    JOIN animals a ON a.animal_uuid = e.animal_uuid
                    LEFT JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
                    WHERE e.event_category = ANY(%s)
                      AND e.event_date >= NOW() - (%s || ' months')::interval
                    ORDER BY e.animal_uuid, e.event_date ASC;
                """, (flt["event_categories"], safe_m))

                for r in cur.fetchall():
                    ev = {
                        "animal_uuid": r["animal_uuid"],
                        "farm_tag": r["farm_tag"],
                        "herd_status": r["herd_status"],
                        "current_group": r["current_group"],
                        "event_category": r["event_category"],
                        "ev_date": r["ev_date"],
                        "diag": _clean(r["diag"]),
                        "treat": _clean(r["treat"]),
                        "drug": _clean(r["drug"]),
                        "desc": _clean(r["desc_txt"]),
                        "scc": None,
                    }
                    if _matches_filter(ev, flt):
                        raw_candidates.append(ev)

            if effective_scc_min is not None:
                cur.execute("""
                    WITH ordered_rev AS (
                        SELECT
                            r.animal_uuid::text AS animal_uuid,
                            a.farm_tag,
                            COALESCE(cms.herd_status, 'UNKNOWN') AS herd_status,
                            COALESCE(cms.current_group, a.current_group, '') AS current_group,
                            r.review_date AS ev_date,
                            r.scc,
                            r.lactose_pct,
                            r.fat_pct,
                            r.protein_pct,
                            r.milk_kg,
                            LAG(r.scc) OVER (PARTITION BY r.animal_uuid ORDER BY r.review_date ASC) AS prev_scc,
                            LAG(r.review_date) OVER (PARTITION BY r.animal_uuid ORDER BY r.review_date ASC) AS prev_rev_date
                        FROM noa_milk_reviews r
                        JOIN animals a ON a.animal_uuid = r.animal_uuid
                        LEFT JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
                        WHERE r.review_date >= CURRENT_DATE - (%s || ' days')::interval
                    )
                    SELECT *
                    FROM ordered_rev
                    WHERE scc >= %s
                      AND (prev_scc IS NULL OR prev_scc < %s)
                    ORDER BY animal_uuid, ev_date ASC;
                """, (safe_m * 31 + 60, int(effective_scc_min), int(effective_scc_min)))
                cutoff_scc = dt.date.today() - dt.timedelta(days=safe_m * 31)
                for r in cur.fetchall():
                    if r["ev_date"] < cutoff_scc:
                        continue
                    prev_tag = f" (מ-{r['prev_scc']}K)" if r.get("prev_scc") is not None else ""
                    raw_candidates.append({
                        "animal_uuid": r["animal_uuid"],
                        "farm_tag": r["farm_tag"],
                        "herd_status": r["herd_status"],
                        "current_group": r["current_group"],
                        "event_category": "HIGH_SCC",
                        "ev_date": r["ev_date"],
                        "diag": f"עלייה ל-SCC {r['scc']}K{prev_tag}",
                        "treat": "",
                        "drug": "",
                        "desc": "",
                        "scc": int(r["scc"]),
                    })

            # Herd status & group filters before episode dedup
            hs = (herd_status or "ALL").upper()
            gf = _clean(group_filter)
            filtered_raw: list[dict[str, Any]] = []
            for ev in raw_candidates:
                if hs in ("ACTIVE", "EXITED") and ev["herd_status"].upper() != hs:
                    continue
                if gf and gf not in (ev["current_group"] or ""):
                    continue
                filtered_raw.append(ev)

            filtered_raw.sort(key=lambda x: (x["animal_uuid"], x["ev_date"]))

            # Deduplicate repeated treatments into single index episodes (T0)
            episodes: list[dict[str, Any]] = []
            last_by_cow: dict[str, dt.date] = {}
            for ev in filtered_raw:
                uid = ev["animal_uuid"]
                d = ev["ev_date"]
                prev_d = last_by_cow.get(uid)
                if prev_d is not None and (d - prev_d).days <= gap_d:
                    # Merge follow-up shot metadata if helpful
                    if ev["drug"] and ev["drug"] not in (episodes[-1]["drug"] or ""):
                        episodes[-1]["drug"] = ", ".join(x for x in [episodes[-1]["drug"], ev["drug"]] if x)
                    continue
                last_by_cow[uid] = d
                episodes.append({
                    **ev,
                    "t0": d,
                    "ep_id": len(episodes),
                })

            if not episodes:
                return {
                    "farm_id": farm_id,
                    "filter_used": flt,
                    "months_back": safe_m,
                    "raw_events_found": 0,
                    "episodes_count": 0,
                    "sensor_coverage": coverage,
                    "message": "לא נמצאו אירועים התואמים להגדרה בטווח הזמן המבוקש. נסה להרחיב אבחנות/טיפולים או להפעיל discover_noa_research_definitions.",
                }

            ep_uuids = list({ep["animal_uuid"] for ep in episodes})
            min_t0 = min(ep["t0"] for ep in episodes)
            max_t0 = max(ep["t0"] for ep in episodes)
            win_start = min_t0 - dt.timedelta(days=base_lookback)
            win_end = max_t0 + dt.timedelta(days=post_d)

            # 2. Batch-fetch all daily series for episode cows + global herd cohorts across matching date range
            # 2a. NOA Daily Milk (cow + cohort averages by (date, parity_bucket, dim_week))
            cur.execute("""
                SELECT animal_uuid::text AS animal_uuid, milk_date AS d,
                       lactation, days_in_milk, milk_kg, milkings_count
                FROM noa_daily_milk
                WHERE animal_uuid = ANY(%s::uuid[])
                  AND milk_date BETWEEN %s AND %s
                  AND milk_kg IS NOT NULL;
            """, (ep_uuids, win_start, win_end))
            cow_milk: dict[tuple[str, dt.date], dict[str, Any]] = {}
            for r in cur.fetchall():
                cow_milk[(r["animal_uuid"], r["d"])] = dict(r)

            cur.execute("""
                SELECT milk_date AS d,
                       CASE WHEN COALESCE(lactation, 1) <= 1 THEN 1 ELSE 2 END AS parity,
                       FLOOR(COALESCE(days_in_milk, 0) / 7)::int AS dim_wk,
                       AVG(milk_kg) AS avg_milk,
                       STDDEV_SAMP(milk_kg) AS sd_milk,
                       COUNT(*) AS n_peers
                FROM noa_daily_milk
                WHERE milk_date BETWEEN %s AND %s
                  AND milk_kg > 0
                  AND days_in_milk IS NOT NULL
                GROUP BY 1, 2, 3;
            """, (win_start, win_end))
            cohort_milk: dict[tuple[dt.date, int, int], dict[str, Any]] = {}
            for r in cur.fetchall():
                cohort_milk[(r["d"], int(r["parity"]), int(r["dim_wk"]))] = dict(r)

            # 2b. Rumination & Eating history (SAVEFILE deep history + herd daily baseline)
            cur.execute("""
                SELECT animal_uuid::text AS animal_uuid, report_date AS d,
                       daily_rumination_min, daily_eating_min, rumin_deviation_pct, eating_deviation_pct
                FROM afimilk_rumination_history
                WHERE animal_uuid = ANY(%s::uuid[])
                  AND report_date BETWEEN %s AND %s;
            """, (ep_uuids, win_start, win_end))
            cow_rum: dict[tuple[str, dt.date], dict[str, Any]] = {}
            for r in cur.fetchall():
                cow_rum[(r["animal_uuid"], r["d"])] = dict(r)

            cur.execute("""
                SELECT report_date AS d,
                       AVG(daily_rumination_min) AS avg_rum,
                       STDDEV_SAMP(daily_rumination_min) AS sd_rum,
                       AVG(daily_eating_min) AS avg_eat,
                       STDDEV_SAMP(daily_eating_min) AS sd_eat
                FROM afimilk_rumination_history
                WHERE report_date BETWEEN %s AND %s
                  AND (daily_rumination_min IS NOT NULL OR daily_eating_min IS NOT NULL)
                GROUP BY 1;
            """, (win_start, win_end))
            cohort_rum = {r["d"]: dict(r) for r in cur.fetchall()}

            # 2c. AfiMilk daily metrics (AfiLab daily fat/protein kg, ECM, backup rumination/eating)
            cur.execute("""
                SELECT animal_uuid::text AS animal_uuid, report_date AS d,
                       MAX(daily_yield) AS afi_yield,
                       MAX(ecm_today) AS ecm_today,
                       MAX(daily_fat) AS fat_kg,
                       MAX(daily_protein) AS prot_kg,
                       MAX(rumination_minutes) AS afi_rum,
                       MAX(eating_minutes) AS afi_eat
                FROM afimilk_daily_metrics
                WHERE animal_uuid = ANY(%s::uuid[])
                  AND report_date BETWEEN %s AND %s
                GROUP BY 1, 2;
            """, (ep_uuids, win_start, win_end))
            cow_afi: dict[tuple[str, dt.date], dict[str, Any]] = {}
            for r in cur.fetchall():
                cow_afi[(r["animal_uuid"], r["d"])] = dict(r)

            cur.execute("""
                WITH per_day AS (
                    SELECT animal_uuid, report_date AS d,
                           MAX(ecm_today) AS ecm_today,
                           MAX(daily_fat) AS fat_kg,
                           MAX(daily_protein) AS prot_kg
                    FROM afimilk_daily_metrics
                    WHERE report_date BETWEEN %s AND %s
                    GROUP BY 1, 2
                )
                SELECT d,
                       AVG(ecm_today) FILTER (WHERE ecm_today > 0) AS avg_ecm,
                       AVG(CASE WHEN prot_kg > 0.05 AND fat_kg > 0.05 THEN fat_kg / prot_kg END) AS avg_fpr
                FROM per_day
                GROUP BY 1;
            """, (win_start, win_end))
            cohort_afi = {r["d"]: dict(r) for r in cur.fetchall()}

            # 2d. ICBA / MILKING canonical fat_pct, protein_pct & CattleEye mobility/BCS
            cur.execute("""
                SELECT animal_uuid::text AS animal_uuid,
                       (event_date AT TIME ZONE 'Asia/Jerusalem')::date AS d,
                       MAX(NULLIF(payload->>'fat_pct', '')::numeric) AS fat_pct,
                       MAX(NULLIF(payload->>'protein_pct', '')::numeric) AS prot_pct
                FROM events_ledger
                WHERE animal_uuid = ANY(%s::uuid[])
                  AND event_category = 'MILKING'
                  AND event_date BETWEEN %s::date AND (%s::date + 1)
                GROUP BY 1, 2;
            """, (ep_uuids, win_start, win_end))
            cow_milking_pct: dict[tuple[str, dt.date], dict[str, Any]] = {}
            for r in cur.fetchall():
                cow_milking_pct[(r["animal_uuid"], r["d"])] = dict(r)

            # 2d-ext. Backfill missing milk/fat%/protein%/lactose%/FPR/rumination/eating/ECM from afimilk_lactation_daily
            try:
                cur.execute("""
                    SELECT animal_uuid::text AS animal_uuid, report_date AS d,
                           days_in_milk, milk_kg, ecm_kg, fat_pct, protein_pct, lactose_pct, fpr,
                           conductivity, activity_index, rumination_minutes, eating_minutes
                    FROM afimilk_lactation_daily
                    WHERE animal_uuid = ANY(%s::uuid[])
                      AND report_date BETWEEN %s AND %s;
                """, (ep_uuids, win_start, win_end))
                for r in cur.fetchall():
                    key = (r["animal_uuid"], r["d"])
                    if r.get("milk_kg") is not None:
                        existing_mk = cow_milk.get(key)
                        if not existing_mk:
                            cow_milk[key] = {
                                "animal_uuid": r["animal_uuid"],
                                "d": r["d"],
                                "lactation": None,
                                "days_in_milk": r.get("days_in_milk"),
                                "milk_kg": r["milk_kg"],
                            }
                    if r.get("fat_pct") is not None or r.get("protein_pct") is not None or r.get("lactose_pct") is not None:
                        existing_mp = cow_milking_pct.setdefault(key, {"animal_uuid": r["animal_uuid"], "d": r["d"]})
                        if existing_mp.get("fat_pct") is None and r.get("fat_pct") is not None:
                            existing_mp["fat_pct"] = r["fat_pct"]
                        if existing_mp.get("prot_pct") is None and r.get("protein_pct") is not None:
                            existing_mp["prot_pct"] = r["protein_pct"]
                        if existing_mp.get("lac_pct") is None and r.get("lactose_pct") is not None:
                            existing_mp["lac_pct"] = r["lactose_pct"]
                    if r.get("ecm_kg") is not None:
                        existing_afi = cow_afi.setdefault(key, {"animal_uuid": r["animal_uuid"], "d": r["d"]})
                        if existing_afi.get("ecm_today") is None:
                            existing_afi["ecm_today"] = r["ecm_kg"]
                    if r.get("rumination_minutes") is not None or r.get("eating_minutes") is not None:
                        existing_rum = cow_rum.setdefault(key, {"animal_uuid": r["animal_uuid"], "d": r["d"]})
                        if existing_rum.get("daily_rumination_min") is None:
                            existing_rum["daily_rumination_min"] = r["rumination_minutes"]
                        if existing_rum.get("daily_eating_min") is None:
                            existing_rum["daily_eating_min"] = r["eating_minutes"]
            except Exception:
                cur.connection.rollback()

            cow_ce: dict[tuple[str, dt.date], dict[str, Any]] = {}
            try:
                cur.execute("""
                    SELECT animal_uuid::text AS animal_uuid, observed_date_il AS d,
                           AVG(mobility_score) AS mobility_score, AVG(bcs) AS bcs
                    FROM cattleeye_observations
                    WHERE animal_uuid = ANY(%s::uuid[])
                      AND observed_date_il BETWEEN %s AND %s
                    GROUP BY 1, 2;
                """, (ep_uuids, win_start, win_end))
                for r in cur.fetchall():
                    cow_ce[(r["animal_uuid"], r["d"])] = dict(r)
            except Exception:
                cur.connection.rollback()

            # 2e. Monthly NOA Milk Reviews (for lactose_pct, SCC, fat/protein 2-6 weeks before T0)
            cow_reviews: dict[str, list[dict[str, Any]]] = {}
            cur.execute("""
                SELECT animal_uuid::text AS animal_uuid, review_date, milk_kg, ecm_kg,
                       fat_pct, protein_pct, lactose_pct, scc
                FROM noa_milk_reviews
                WHERE animal_uuid = ANY(%s::uuid[])
                  AND review_date BETWEEN (%s::date - INTERVAL '45 days') AND (%s::date + INTERVAL '7 days')
                ORDER BY animal_uuid, review_date ASC;
            """, (ep_uuids, min_t0, max_t0))
            for r in cur.fetchall():
                cow_reviews.setdefault(r["animal_uuid"], []).append(dict(r))

            # 3. Filter episodes by lactation / DIM at T0 and construct aligned daily metrics
            rel_days = list(range(-pre_d, post_d + 1))
            daily_buckets: dict[int, dict[str, list[float]]] = {
                t: {
                    "milk": [], "milk_self_pct": [], "milk_coh_pct": [],
                    "ecm": [],
                    "rum": [], "rum_self_pct": [], "rum_coh_pct": [],
                    "eat": [], "eat_self_pct": [], "eat_coh_pct": [],
                    "fat_pct": [], "fat_self_delta": [],
                    "prot_pct": [], "prot_self_delta": [],
                    "lac_pct": [], "lac_self_delta": [],
                    "fpr": [], "fpr_self_delta": [], "fpr_coh_delta": [],
                    "mob": [],
                }
                for t in rel_days
            }

            kept_episodes: list[dict[str, Any]] = []
            episode_outliers: list[dict[str, Any]] = []

            for ep in episodes:
                uid = ep["animal_uuid"]
                t0 = ep["t0"]

                # Determine T0 lactation & DIM (check T0, or nearest prior day in [-3..0])
                m0 = None
                for shift in (0, -1, -2, -3, 1):
                    m0 = cow_milk.get((uid, t0 + dt.timedelta(days=shift)))
                    if m0:
                        break
                lac = m0.get("lactation") if m0 else None
                dim = m0.get("days_in_milk") if m0 else None

                lf = _clean(lactation_filter).upper()
                if lf == "1" and lac != 1:
                    continue
                if lf in ("2+", ">=2") and (lac is None or lac < 2):
                    continue
                if lf.isdigit() and lf != "1" and lac != int(lf):
                    continue
                if dim_min is not None and (dim is None or int(dim) < int(dim_min)):
                    continue
                if dim_max is not None and (dim is None or int(dim) > int(dim_max)):
                    continue

                ep["lactation"] = lac
                ep["dim"] = dim
                kept_episodes.append(ep)

                parity = 1 if (lac is not None and int(lac) <= 1) else 2
                dim0 = int(dim) if dim is not None else None

                def _point_metrics(d: dt.date, t_rel: int) -> dict[str, float | None]:
                    mk = cow_milk.get((uid, d)) or {}
                    rm = cow_rum.get((uid, d)) or {}
                    af = cow_afi.get((uid, d)) or {}
                    mp = cow_milking_pct.get((uid, d)) or {}
                    ce = cow_ce.get((uid, d)) or {}

                    # Same-lactation guard for baseline
                    if lac is not None and mk.get("lactation") is not None and mk.get("lactation") != lac and t_rel < -pre_d:
                        mk = {}

                    milk_v = _f(mk.get("milk_kg"))
                    ecm_v = _f(af.get("ecm_today"))
                    rum_v = _f(rm.get("daily_rumination_min")) or _f(af.get("afi_rum"))
                    eat_v = _f(rm.get("daily_eating_min")) or _f(af.get("afi_eat"))

                    fat_pct = _f(mp.get("fat_pct"))
                    prot_pct = _f(mp.get("prot_pct"))
                    lac_pct = _f(mp.get("lac_pct"))
                    fat_kg = _f(af.get("fat_kg"))
                    prot_kg = _f(af.get("prot_kg"))
                    if fat_pct is None and fat_kg is not None and ecm_v and ecm_v > 5:
                        cand_fp = (fat_kg / ecm_v) * 100.0
                        if 1.5 <= cand_fp <= 9.5:
                            fat_pct = cand_fp
                    if prot_pct is None and prot_kg is not None and ecm_v and ecm_v > 5:
                        cand_pp = (prot_kg / ecm_v) * 100.0
                        if 1.8 <= cand_pp <= 6.5:
                            prot_pct = cand_pp

                    fpr = None
                    if fat_pct and prot_pct and prot_pct > 0.5:
                        fpr = fat_pct / prot_pct
                    elif fat_kg and prot_kg and prot_kg > 0.05:
                        cand_fpr = fat_kg / prot_kg
                        if 0.5 <= cand_fpr <= 3.0:
                            fpr = cand_fpr

                    # Cohort values on matching date & parity/DIM-week
                    dim_wk = max(0, (dim0 + t_rel) // 7) if dim0 is not None else None
                    cm = cohort_milk.get((d, parity, dim_wk)) if dim_wk is not None else None
                    cr = cohort_rum.get(d)
                    ca = cohort_afi.get(d)

                    return {
                        "milk": milk_v,
                        "ecm": ecm_v,
                        "rum": rum_v,
                        "eat": eat_v,
                        "fat_kg": fat_kg,
                        "prot_kg": prot_kg,
                        "fat_pct": fat_pct,
                        "prot_pct": prot_pct,
                        "lac_pct": lac_pct,
                        "fpr": fpr,
                        "mob": _f(ce.get("mobility_score")),
                        "coh_milk": _f(cm.get("avg_milk")) if cm else None,
                        "coh_rum": _f(cr.get("avg_rum")) if cr else None,
                        "coh_eat": _f(cr.get("avg_eat")) if cr else None,
                        "coh_fpr": _f(ca.get("avg_fpr")) if ca else None,
                    }

                # Self-baseline over [T-21 .. T-10] (fallback [T-14 .. T-8])
                base_rows = [_point_metrics(t0 + dt.timedelta(days=tr), tr) for tr in range(-base_lookback, -9)]
                sb_milk = _mean_or_none([x["milk"] for x in base_rows if x["milk"] and x["milk"] > 0])
                sb_rum = _mean_or_none([x["rum"] for x in base_rows if x["rum"] and x["rum"] > 0])
                sb_eat = _mean_or_none([x["eat"] for x in base_rows if x["eat"] and x["eat"] > 0])
                sb_fat = _mean_or_none([x["fat_pct"] for x in base_rows if x["fat_pct"] and x["fat_pct"] > 0])
                sb_prot = _mean_or_none([x["prot_pct"] for x in base_rows if x["prot_pct"] and x["prot_pct"] > 0])
                sb_lac = _mean_or_none([x["lac_pct"] for x in base_rows if x["lac_pct"] and x["lac_pct"] > 0])
                sb_fpr = _mean_or_none([x["fpr"] for x in base_rows if x["fpr"] and x["fpr"] > 0])

                if sb_milk is None or sb_rum is None or sb_lac is None:
                    fb_rows = [_point_metrics(t0 + dt.timedelta(days=tr), tr) for tr in range(-min(pre_d, 14), -7)]
                    if sb_milk is None:
                        sb_milk = _mean_or_none([x["milk"] for x in fb_rows if x["milk"] and x["milk"] > 0])
                    if sb_rum is None:
                        sb_rum = _mean_or_none([x["rum"] for x in fb_rows if x["rum"] and x["rum"] > 0])
                    if sb_eat is None:
                        sb_eat = _mean_or_none([x["eat"] for x in fb_rows if x["eat"] and x["eat"] > 0])
                    if sb_fat is None:
                        sb_fat = _mean_or_none([x["fat_pct"] for x in fb_rows if x["fat_pct"] and x["fat_pct"] > 0])
                    if sb_prot is None:
                        sb_prot = _mean_or_none([x["prot_pct"] for x in fb_rows if x["prot_pct"] and x["prot_pct"] > 0])
                    if sb_lac is None:
                        sb_lac = _mean_or_none([x["lac_pct"] for x in fb_rows if x["lac_pct"] and x["lac_pct"] > 0])
                    if sb_fpr is None:
                        sb_fpr = _mean_or_none([x["fpr"] for x in fb_rows if x["fpr"] and x["fpr"] > 0])

                late_milk_drops, late_rum_drops, late_fpr_deltas = [], [], []
                pre_milks, pre_fkg, pre_pkg, pre_fpct, pre_ppct, pre_fprs, pre_rums, pre_mobs = [], [], [], [], [], [], [], []
                win_pts: dict[str, dict[str, list[float]]] = {
                    k: {"milk": [], "rum": [], "eat": [], "fat_pct": [], "prot_pct": [], "lac_pct": [], "fpr": []}
                    for k in ("early", "late", "post")
                }
                for tr in rel_days:
                    pm = _point_metrics(t0 + dt.timedelta(days=tr), tr)
                    b = daily_buckets[tr]
                    wk = "early" if (-7 <= tr <= -4) else ("late" if (-3 <= tr <= -1) else ("post" if (1 <= tr <= 3) else None))
                    if wk:
                        for mk, pk in (("milk", "milk"), ("rum", "rum"), ("eat", "eat"), ("fat_pct", "fat_pct"), ("prot_pct", "prot_pct"), ("lac_pct", "lac_pct"), ("fpr", "fpr")):
                            if pm[pk] is not None:
                                win_pts[wk][mk].append(pm[pk])
                    if -14 <= tr <= -1:
                        if pm["milk"] is not None:
                            pre_milks.append(pm["milk"])
                        if pm["fat_kg"] is not None:
                            pre_fkg.append(pm["fat_kg"])
                        if pm["prot_kg"] is not None:
                            pre_pkg.append(pm["prot_kg"])
                        if pm["fat_pct"] is not None:
                            pre_fpct.append(pm["fat_pct"])
                        if pm["prot_pct"] is not None:
                            pre_ppct.append(pm["prot_pct"])
                        if pm["fpr"] is not None:
                            pre_fprs.append(pm["fpr"])
                        if pm["rum"] is not None:
                            pre_rums.append(pm["rum"])
                        if pm["mob"] is not None:
                            pre_mobs.append(pm["mob"])
                    if pm["milk"] is not None:
                        b["milk"].append(pm["milk"])
                        if sb_milk and sb_milk > 1:
                            pct_s = ((pm["milk"] - sb_milk) / sb_milk) * 100.0
                            b["milk_self_pct"].append(pct_s)
                            if -3 <= tr <= -1:
                                late_milk_drops.append(pct_s)
                        if pm["coh_milk"] and pm["coh_milk"] > 1:
                            b["milk_coh_pct"].append(((pm["milk"] - pm["coh_milk"]) / pm["coh_milk"]) * 100.0)
                    if pm["ecm"] is not None:
                        b["ecm"].append(pm["ecm"])
                    if pm["rum"] is not None:
                        b["rum"].append(pm["rum"])
                        if sb_rum and sb_rum > 20:
                            pct_s = ((pm["rum"] - sb_rum) / sb_rum) * 100.0
                            b["rum_self_pct"].append(pct_s)
                            if -3 <= tr <= -1:
                                late_rum_drops.append(pct_s)
                        if pm["coh_rum"] and pm["coh_rum"] > 20:
                            b["rum_coh_pct"].append(((pm["rum"] - pm["coh_rum"]) / pm["coh_rum"]) * 100.0)
                    if pm["eat"] is not None:
                        b["eat"].append(pm["eat"])
                        if sb_eat and sb_eat > 15:
                            b["eat_self_pct"].append(((pm["eat"] - sb_eat) / sb_eat) * 100.0)
                        if pm["coh_eat"] and pm["coh_eat"] > 15:
                            b["eat_coh_pct"].append(((pm["eat"] - pm["coh_eat"]) / pm["coh_eat"]) * 100.0)
                    if pm["fat_pct"] is not None:
                        b["fat_pct"].append(pm["fat_pct"])
                        if sb_fat is not None:
                            b["fat_self_delta"].append(pm["fat_pct"] - sb_fat)
                    if pm["prot_pct"] is not None:
                        b["prot_pct"].append(pm["prot_pct"])
                        if sb_prot is not None:
                            b["prot_self_delta"].append(pm["prot_pct"] - sb_prot)
                    if pm["lac_pct"] is not None:
                        b["lac_pct"].append(pm["lac_pct"])
                        if sb_lac is not None:
                            b["lac_self_delta"].append(pm["lac_pct"] - sb_lac)
                    if pm["fpr"] is not None:
                        b["fpr"].append(pm["fpr"])
                        if sb_fpr is not None:
                            d_f = pm["fpr"] - sb_fpr
                            b["fpr_self_delta"].append(d_f)
                            if -5 <= tr <= -1:
                                late_fpr_deltas.append(d_f)
                        if pm["coh_fpr"] is not None:
                            b["fpr_coh_delta"].append(pm["fpr"] - pm["coh_fpr"])
                    if pm["mob"] is not None:
                        b["mob"].append(pm["mob"])

                # Find prior NOA milk review 10-45 days before T0 & review at T0 (if any) for lactose/SCC/solids
                revs = cow_reviews.get(uid, [])
                prior_rev = None
                t0_rev = None
                for rv in revs:
                    rd = rv["review_date"]
                    if -3 <= (rd - t0).days <= 3:
                        t0_rev = rv
                    elif -45 <= (rd - t0).days <= -10:
                        prior_rev = rv

                min_milk_d = min(late_milk_drops) if late_milk_drops else None
                min_rum_d = min(late_rum_drops) if late_rum_drops else None
                max_fpr_d = max(late_fpr_deltas) if late_fpr_deltas else None

                def _ep_win_summary(wk: str) -> dict[str, Any]:
                    pts = win_pts[wk]
                    m_avg = _mean_or_none(pts["milk"])
                    r_avg = _mean_or_none(pts["rum"])
                    e_avg = _mean_or_none(pts["eat"])
                    f_avg = _mean_or_none(pts["fat_pct"])
                    p_avg = _mean_or_none(pts["prot_pct"])
                    l_avg = _mean_or_none(pts["lac_pct"])
                    return {
                        "milk_kg": _round_opt(m_avg, 1),
                        "milk_vs_self_pct": _round_opt(((m_avg - sb_milk) / sb_milk) * 100.0, 1) if (m_avg is not None and sb_milk and sb_milk > 1) else None,
                        "rum_min": _round_opt(r_avg, 0),
                        "rum_vs_self_pct": _round_opt(((r_avg - sb_rum) / sb_rum) * 100.0, 1) if (r_avg is not None and sb_rum and sb_rum > 20) else None,
                        "eat_min": _round_opt(e_avg, 0),
                        "eat_vs_self_pct": _round_opt(((e_avg - sb_eat) / sb_eat) * 100.0, 1) if (e_avg is not None and sb_eat and sb_eat > 15) else None,
                        "fat_pct": _round_opt(f_avg, 2),
                        "fat_delta": _round_opt(f_avg - sb_fat, 2) if (f_avg is not None and sb_fat is not None) else None,
                        "prot_pct": _round_opt(p_avg, 2),
                        "prot_delta": _round_opt(p_avg - sb_prot, 2) if (p_avg is not None and sb_prot is not None) else None,
                        "lac_pct": _round_opt(l_avg, 2),
                        "lac_delta": _round_opt(l_avg - sb_lac, 2) if (l_avg is not None and sb_lac is not None) else None,
                        "fpr": _round_opt(_mean_or_none(pts["fpr"]), 2),
                    }

                episode_outliers.append({
                    "cow": ep["farm_tag"],
                    "t0": t0.isoformat(),
                    "herd_status": ep["herd_status"],
                    "lactation": lac,
                    "dim": dim,
                    "diag": ep["diag"] or ep["treat"],
                    "drug": ep["drug"],
                    "min_milk_self_pct_T3_1": _round_opt(min_milk_d, 1),
                    "min_rum_self_pct_T3_1": _round_opt(min_rum_d, 1),
                    "max_fpr_delta_T5_1": _round_opt(max_fpr_d, 2),
                    "self_baseline_T21_10": {
                        "milk_kg": _round_opt(sb_milk, 1),
                        "rum_min": _round_opt(sb_rum, 0),
                        "eat_min": _round_opt(sb_eat, 0),
                        "fat_pct": _round_opt(sb_fat, 2),
                        "prot_pct": _round_opt(sb_prot, 2),
                        "lac_pct": _round_opt(sb_lac, 2),
                        "fpr": _round_opt(sb_fpr, 2),
                    },
                    "early_T7_4": _ep_win_summary("early"),
                    "late_T3_1": _ep_win_summary("late"),
                    "post_T1_3": _ep_win_summary("post"),
                    "pre_14d": {
                        "milk_avg_kg": _round_opt(_mean_or_none(pre_milks), 1),
                        "fat_kg_avg": _round_opt(_mean_or_none(pre_fkg), 2),
                        "prot_kg_avg": _round_opt(_mean_or_none(pre_pkg), 2),
                        "fat_pct_avg": _round_opt(_mean_or_none(pre_fpct), 2),
                        "prot_pct_avg": _round_opt(_mean_or_none(pre_ppct), 2),
                        "fpr_avg": _round_opt(_mean_or_none(pre_fprs), 2),
                        "rum_avg_min": _round_opt(_mean_or_none(pre_rums), 0),
                        "mobility_avg": _round_opt(_mean_or_none(pre_mobs), 1),
                    },
                    "prior_milk_review_2_6w": {
                        "date": str(prior_rev["review_date"]),
                        "milk_kg": _round_opt(_f(prior_rev.get("milk_kg")), 1),
                        "fat_pct": _round_opt(_f(prior_rev.get("fat_pct")), 2),
                        "protein_pct": _round_opt(_f(prior_rev.get("protein_pct")), 2),
                        "lactose_pct": _round_opt(_f(prior_rev.get("lactose_pct")), 2),
                        "scc": prior_rev.get("scc"),
                    } if prior_rev else None,
                    "milk_review_at_t0": {
                        "date": str(t0_rev["review_date"]),
                        "lactose_pct": _round_opt(_f(t0_rev.get("lactose_pct")), 2),
                        "scc": t0_rev.get("scc"),
                    } if t0_rev else None,
                })

            # 4. Build daily aligned curve summary table
            curve: list[dict[str, Any]] = []
            for tr in rel_days:
                b = daily_buckets[tr]
                curve.append({
                    "t": f"T{tr:+d}" if tr != 0 else "T0",
                    "t_day": tr,
                    "n_milk": len(b["milk"]),
                    "milk_avg": _round_opt(_mean_or_none(b["milk"]), 1),
                    "milk_vs_self_pct": _round_opt(_mean_or_none(b["milk_self_pct"]), 1),
                    "milk_vs_cohort_pct": _round_opt(_mean_or_none(b["milk_coh_pct"]), 1),
                    "n_rum": len(b["rum"]),
                    "rum_avg": _round_opt(_mean_or_none(b["rum"]), 0),
                    "rum_vs_self_pct": _round_opt(_mean_or_none(b["rum_self_pct"]), 1),
                    "rum_vs_cohort_pct": _round_opt(_mean_or_none(b["rum_coh_pct"]), 1),
                    "n_eat": len(b["eat"]),
                    "eat_avg": _round_opt(_mean_or_none(b["eat"]), 0),
                    "eat_vs_self_pct": _round_opt(_mean_or_none(b["eat_self_pct"]), 1),
                    "n_fpr": len(b["fpr"]),
                    "fat_pct_avg": _round_opt(_mean_or_none(b["fat_pct"]), 2),
                    "fat_vs_self": _round_opt(_mean_or_none(b["fat_self_delta"]), 2),
                    "prot_pct_avg": _round_opt(_mean_or_none(b["prot_pct"]), 2),
                    "prot_vs_self": _round_opt(_mean_or_none(b["prot_self_delta"]), 2),
                    "lac_pct_avg": _round_opt(_mean_or_none(b["lac_pct"]), 2),
                    "lac_vs_self": _round_opt(_mean_or_none(b["lac_self_delta"]), 2),
                    "fpr_avg": _round_opt(_mean_or_none(b["fpr"]), 2),
                    "fpr_vs_self": _round_opt(_mean_or_none(b["fpr_self_delta"]), 2),
                    "fpr_vs_cohort": _round_opt(_mean_or_none(b["fpr_coh_delta"]), 2),
                    "n_mob": len(b["mob"]),
                    "mob_avg": _round_opt(_mean_or_none(b["mob"]), 1),
                })

            # 5. Window summaries & Early Warning Signature findings
            def _win_stats(t_from: int, t_to: int, key: str) -> tuple[float | None, int]:
                vals = [v for tr in range(t_from, t_to + 1) if tr in daily_buckets for v in daily_buckets[tr][key]]
                return _round_opt(_mean_or_none(vals), 2), len(vals)

            late_milk_self, _ = _win_stats(-3, -1, "milk_self_pct")
            late_milk_coh, _ = _win_stats(-3, -1, "milk_coh_pct")
            early_milk_self, _ = _win_stats(-7, -4, "milk_self_pct")
            late_rum_self, _ = _win_stats(-3, -1, "rum_self_pct")
            late_rum_coh, _ = _win_stats(-3, -1, "rum_coh_pct")
            early_rum_self, _ = _win_stats(-7, -4, "rum_self_pct")
            late_eat_self, _ = _win_stats(-3, -1, "eat_self_pct")
            early_eat_self, _ = _win_stats(-7, -4, "eat_self_pct")
            early_fat_d, _ = _win_stats(-7, -4, "fat_self_delta")
            late_fat_d, _ = _win_stats(-3, -1, "fat_self_delta")
            early_prot_d, _ = _win_stats(-7, -4, "prot_self_delta")
            late_prot_d, _ = _win_stats(-3, -1, "prot_self_delta")
            early_lac_d, _ = _win_stats(-7, -4, "lac_self_delta")
            late_lac_d, _ = _win_stats(-3, -1, "lac_self_delta")
            late_fpr_self, n_fpr_late = _win_stats(-5, -1, "fpr_self_delta")
            late_fpr_coh, _ = _win_stats(-5, -1, "fpr_coh_delta")

            # Count incidence rates per episode
            ep_with_rum = [e for e in episode_outliers if e["min_rum_self_pct_T3_1"] is not None]
            ep_rum_drop15 = [e for e in ep_with_rum if e["min_rum_self_pct_T3_1"] <= -15.0]
            ep_with_milk = [e for e in episode_outliers if e["min_milk_self_pct_T3_1"] is not None]
            ep_milk_drop15 = [e for e in ep_with_milk if e["min_milk_self_pct_T3_1"] <= -15.0]

            signatures: list[str] = []
            if late_rum_self is not None:
                pct_r15 = round(len(ep_rum_drop15) / max(1, len(ep_with_rum)) * 100) if ep_with_rum else None
                signatures.append(
                    f"רומינציה (T-3..T-1): שינוי ממוצע {late_rum_self:+.1f}% לעומת בסיס עצמי"
                    + (f" ({late_rum_coh:+.1f}% לעומת עמיתות עדר)" if late_rum_coh is not None else "")
                    + (f" · ירידה של ≥15% הופיעה ב-{pct_r15}% מהאירועים ({len(ep_rum_drop15)}/{len(ep_with_rum)})" if pct_r15 is not None else "")
                )
            if late_milk_self is not None:
                pct_m15 = round(len(ep_milk_drop15) / max(1, len(ep_with_milk)) * 100) if ep_with_milk else None
                signatures.append(
                    f"תנובת חלב (T-3..T-1): שינוי ממוצע {late_milk_self:+.1f}% לעומת בסיס עצמי"
                    + (f" ({late_milk_coh:+.1f}% לעומת עמיתות עדר)" if late_milk_coh is not None else "")
                    + (f" · ירידה של ≥15% הופיעה ב-{pct_m15}% מהאירועים ({len(ep_milk_drop15)}/{len(ep_with_milk)})" if pct_m15 is not None else "")
                )
            if late_eat_self is not None:
                signatures.append(f"אכילה (T-3..T-1): שינוי ממוצע {late_eat_self:+.1f}% לעומת בסיס עצמי")
            if late_fpr_self is not None and n_fpr_late > 0:
                signatures.append(
                    f"יחס שומן/חלבון FPR (T-5..T-1): שינוי {late_fpr_self:+.2f} לעומת בסיס עצמי"
                    + (f" ({late_fpr_coh:+.2f} לעומת עמיתות עדר)" if late_fpr_coh is not None else "")
                    + f" (n={n_fpr_late} מדידות יומיות)"
                )

            # Prior milk review lactose/solids comparison (T-45d..-10d vs T0)
            lact_priors = [
                e["prior_milk_review_2_6w"]["lactose_pct"]
                for e in episode_outliers
                if e.get("prior_milk_review_2_6w") and e["prior_milk_review_2_6w"].get("lactose_pct") is not None
            ]
            lact_t0s = [
                e["milk_review_at_t0"]["lactose_pct"]
                for e in episode_outliers
                if e.get("milk_review_at_t0") and e["milk_review_at_t0"].get("lactose_pct") is not None
            ]
            if lact_priors:
                msg_lac = f"לקטוז בביקורת החלב (2-6 שבועות טרם T0): ממוצע {round(_mean_or_none(lact_priors) or 0, 2)}% (n={len(lact_priors)})"
                if lact_t0s:
                    msg_lac += f" לעומת {round(_mean_or_none(lact_t0s) or 0, 2)}% בביקורת האירוע"
                signatures.append(msg_lac)

            # Sort outliers by strongest combined pre-clinical drop
            episode_outliers.sort(
                key=lambda x: min(
                    x["min_rum_self_pct_T3_1"] if x["min_rum_self_pct_T3_1"] is not None else 0.0,
                    x["min_milk_self_pct_T3_1"] if x["min_milk_self_pct_T3_1"] is not None else 0.0,
                )
            )

            active_eps = sum(1 for e in kept_episodes if e["herd_status"] == "ACTIVE")
            exited_eps = sum(1 for e in kept_episodes if e["herd_status"] == "EXITED")

            return json.loads(json.dumps({
                "farm_id": farm_id,
                "topic": flt["label"],
                "filter_used": flt,
                "months_back": safe_m,
                "raw_matching_events": len(filtered_raw),
                "episodes_analyzed": len(kept_episodes),
                "unique_cows": len({e["animal_uuid"] for e in kept_episodes}),
                "active_episodes": active_eps,
                "exited_episodes": exited_eps,
                "windows": {
                    "early_incubation_T7_T4": {
                        "milk_self_pct": early_milk_self, "rum_self_pct": early_rum_self, "eat_self_pct": early_eat_self,
                        "fat_self_delta": early_fat_d, "prot_self_delta": early_prot_d, "lac_self_delta": early_lac_d,
                    },
                    "late_incubation_T3_T1": {
                        "milk_self_pct": late_milk_self, "milk_cohort_pct": late_milk_coh,
                        "rum_self_pct": late_rum_self, "rum_cohort_pct": late_rum_coh,
                        "eat_self_pct": late_eat_self,
                        "fat_self_delta": late_fat_d, "prot_self_delta": late_prot_d, "lac_self_delta": late_lac_d,
                        "fpr_self_delta": late_fpr_self, "fpr_cohort_delta": late_fpr_coh,
                    },
                },
                "milk_review_prior_summary": {
                    "cows_with_prior_review_2_6w": len(lact_priors),
                    "avg_prior_lactose_pct": _round_opt(_mean_or_none(lact_priors), 2),
                    "avg_t0_lactose_pct": _round_opt(_mean_or_none(lact_t0s), 2),
                },
                "early_warning_signatures": signatures,
                "daily_curve": curve,
                "strongest_precursor_episodes": episode_outliers[:25],
                "sensor_coverage": coverage,
            }, ensure_ascii=False, default=str))
    finally:
        conn.close()


def run_herd_cohort_analysis(
    group_by: str = "group",
    herd_status: str = "ACTIVE",
    group_filter: str | None = None,
    lactation_min: int | None = None,
    lactation_max: int | None = None,
    dim_min: int | None = None,
    dim_max: int | None = None,
    milk_min: float | None = None,
    milk_max: float | None = None,
    scc_min: int | None = None,
    rumination_max: int | None = None,
    mobility_min: float | None = None,
    diagnosis_filter: str | None = None,
    diagnosis_days: int = 90,
    limit: int = 30,
    farm_id: str = "0320013",
) -> dict[str, Any]:
    """General cross-table cohort slicing & aggregation across ALL herd telemetry, SCC, CattleEye, and health tables."""
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            hs = (herd_status or "ACTIVE").upper()
            cur.execute("""
                WITH latest_afi AS (
                    SELECT DISTINCT ON (animal_uuid)
                        animal_uuid, lactation, days_in_milk, daily_yield, ecm_today,
                        daily_fat, daily_protein, rumination_minutes, eating_minutes, insem_count
                    FROM afimilk_daily_metrics
                    ORDER BY animal_uuid, report_date DESC, report_at DESC
                ),
                latest_rum AS (
                    SELECT DISTINCT ON (animal_uuid)
                        animal_uuid, daily_rumination_min, daily_eating_min, rumin_deviation_pct
                    FROM afimilk_rumination_history
                    ORDER BY animal_uuid, report_date DESC
                ),
                latest_rev AS (
                    SELECT DISTINCT ON (animal_uuid)
                        animal_uuid, review_date, fat_pct, protein_pct, scc, ecm_kg
                    FROM noa_milk_reviews
                    ORDER BY animal_uuid, review_date DESC
                ),
                latest_ce AS (
                    SELECT DISTINCT ON (animal_uuid)
                        animal_uuid, observed_date_il, mobility_score, bcs
                    FROM cattleeye_observations
                    WHERE animal_uuid IS NOT NULL
                    ORDER BY animal_uuid, observed_date_il DESC, observed_at_utc DESC
                ),
                diag_cnt AS (
                    SELECT animal_uuid,
                           COUNT(*) AS diag_hits,
                           STRING_AGG(DISTINCT NULLIF(TRIM(COALESCE(payload->'fields'->>'אבחנה', payload->>'diagnosis', '')), ''), ', ') AS diags
                    FROM events_ledger
                    WHERE event_category = 'DIAG_TREAT'
                      AND event_date >= NOW() - (%s || ' days')::interval
                      AND (%s = '' OR payload::text ILIKE ('%%' || %s || '%%'))
                    GROUP BY animal_uuid
                )
                SELECT
                    a.farm_tag,
                    COALESCE(cms.herd_status, 'UNKNOWN') AS herd_status,
                    COALESCE(cms.current_group, a.current_group, '') AS current_group,
                    COALESCE(a.breed, '') AS breed,
                    af.lactation,
                    af.days_in_milk AS dim,
                    COALESCE(cms.last_daily_yield, af.daily_yield) AS daily_milk,
                    COALESCE(cms.weekly_ecm, af.ecm_today) AS weekly_ecm,
                    COALESCE(lr.daily_rumination_min, af.rumination_minutes) AS rumination_min,
                    COALESCE(lr.daily_eating_min, af.eating_minutes) AS eating_min,
                    lr.rumin_deviation_pct,
                    rv.fat_pct,
                    rv.protein_pct,
                    CASE
                        WHEN rv.fat_pct IS NOT NULL AND rv.protein_pct > 0.5 THEN ROUND((rv.fat_pct / rv.protein_pct)::numeric, 2)
                        WHEN af.daily_fat > 0.05 AND af.daily_protein > 0.05 THEN ROUND((af.daily_fat / af.daily_protein)::numeric, 2)
                        ELSE NULL
                    END AS fpr,
                    rv.scc,
                    ce.mobility_score,
                    ce.bcs,
                    COALESCE(dc.diag_hits, 0) AS diag_hits,
                    dc.diags
                FROM animals a
                LEFT JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
                LEFT JOIN latest_afi af ON af.animal_uuid = a.animal_uuid
                LEFT JOIN latest_rum lr ON lr.animal_uuid = a.animal_uuid
                LEFT JOIN latest_rev rv ON rv.animal_uuid = a.animal_uuid
                LEFT JOIN latest_ce ce ON ce.animal_uuid = a.animal_uuid
                LEFT JOIN diag_cnt dc ON dc.animal_uuid = a.animal_uuid
                ORDER BY a.farm_tag ASC;
            """, (max(1, int(diagnosis_days or 90)), _clean(diagnosis_filter), _clean(diagnosis_filter)))

            rows: list[dict[str, Any]] = []
            gf = _clean(group_filter)
            df = _clean(diagnosis_filter)
            for r in cur.fetchall():
                d = dict(r)
                if hs in ("ACTIVE", "EXITED") and str(d["herd_status"]).upper() != hs:
                    continue
                if gf and gf not in (d["current_group"] or ""):
                    continue
                if lactation_min is not None and (d["lactation"] is None or int(d["lactation"]) < int(lactation_min)):
                    continue
                if lactation_max is not None and (d["lactation"] is None or int(d["lactation"]) > int(lactation_max)):
                    continue
                if dim_min is not None and (d["dim"] is None or int(d["dim"]) < int(dim_min)):
                    continue
                if dim_max is not None and (d["dim"] is None or int(d["dim"]) > int(dim_max)):
                    continue
                dm = _f(d["daily_milk"])
                if milk_min is not None and (dm is None or dm < float(milk_min)):
                    continue
                if milk_max is not None and (dm is None or dm > float(milk_max)):
                    continue
                if scc_min is not None and (d["scc"] is None or int(d["scc"]) < int(scc_min)):
                    continue
                rm = _f(d["rumination_min"])
                if rumination_max is not None and (rm is None or rm > float(rumination_max)):
                    continue
                mb = _f(d["mobility_score"])
                if mobility_min is not None and (mb is None or mb < float(mobility_min)):
                    continue
                if df and int(d["diag_hits"] or 0) <= 0:
                    continue
                rows.append(d)

            gb = _clean(group_by).lower() or "group"

            def _bucket_key(r: dict[str, Any]) -> str:
                if gb == "lactation":
                    lac = r.get("lactation")
                    if lac is None:
                        return "ללא תחלובה"
                    return "תחלובה 1 (מבכירות)" if int(lac) <= 1 else f"תחלובה {lac}"
                if gb == "dim_bucket":
                    dm_v = r.get("dim")
                    if dm_v is None:
                        return "ללא ימ״ח"
                    dv = int(dm_v)
                    if dv <= 30:
                        return "0–30 ימ״ח"
                    if dv <= 100:
                        return "31–100 ימ״ח"
                    if dv <= 200:
                        return "101–200 ימ״ח"
                    return "200+ ימ״ח"
                if gb == "herd_status":
                    return str(r.get("herd_status") or "UNKNOWN")
                if gb == "none":
                    return "סה״כ חתך"
                return r.get("current_group") or "ללא קבוצה"

            buckets: dict[str, list[dict[str, Any]]] = {}
            for r in rows:
                buckets.setdefault(_bucket_key(r), []).append(r)

            summary_groups: list[dict[str, Any]] = []
            for bkey, items in sorted(buckets.items(), key=lambda kv: -len(kv[1])):
                summary_groups.append({
                    "cohort": bkey,
                    "cows": len(items),
                    "avg_daily_milk": _round_opt(_mean_or_none([_f(x["daily_milk"]) for x in items if _f(x["daily_milk"]) is not None]), 1),
                    "avg_weekly_ecm": _round_opt(_mean_or_none([_f(x["weekly_ecm"]) for x in items if _f(x["weekly_ecm"]) is not None]), 1),
                    "avg_rumination_min": _round_opt(_mean_or_none([_f(x["rumination_min"]) for x in items if _f(x["rumination_min"]) is not None]), 0),
                    "avg_eating_min": _round_opt(_mean_or_none([_f(x["eating_min"]) for x in items if _f(x["eating_min"]) is not None]), 0),
                    "avg_fat_pct": _round_opt(_mean_or_none([_f(x["fat_pct"]) for x in items if _f(x["fat_pct"]) is not None]), 2),
                    "avg_protein_pct": _round_opt(_mean_or_none([_f(x["protein_pct"]) for x in items if _f(x["protein_pct"]) is not None]), 2),
                    "avg_fpr": _round_opt(_mean_or_none([_f(x["fpr"]) for x in items if _f(x["fpr"]) is not None]), 2),
                    "avg_scc": _round_opt(_mean_or_none([_f(x["scc"]) for x in items if _f(x["scc"]) is not None]), 0),
                    "avg_mobility": _round_opt(_mean_or_none([_f(x["mobility_score"]) for x in items if _f(x["mobility_score"]) is not None]), 1),
                    "diag_hits_cows": sum(1 for x in items if int(x.get("diag_hits") or 0) > 0),
                })

            safe_lim = max(1, min(int(limit or 30), 60))
            return json.loads(json.dumps({
                "farm_id": farm_id,
                "matched_cows": len(rows),
                "group_by": gb,
                "cohorts": summary_groups,
                "sample_cows": rows[:safe_lim],
            }, ensure_ascii=False, default=str))
    finally:
        conn.close()


_HEBREW_VET_TERMS = {
    "דלקת עטין": "mastitis",
    "דלקות עטין": "mastitis",
    "עטין": "mastitis udder",
    "רומינציה": "rumination",
    "העלאת גרה": "rumination",
    "אכילה": "eating feeding time",
    "קטוזיס": "ketosis",
    "מטריטיס": "metritis",
    "דלקת רחם": "metritis endometritis",
    "צליעה": "lameness mobility score",
    "צליעות": "lameness claw lesions",
    "יחס שומן חלבון": "fat to protein ratio",
    "שומן חלבון": "fat protein ratio",
    "סומטיים": "somatic cell count SCC",
    "תאים סומטיים": "somatic cell count",
    "סימנים מקדימים": "early warning precursor biomarkers",
    "תנובת חלב": "milk yield drop",
    "מבכירות": "primiparous heifers",
    "יובש": "dry period transition cow",
}


def _to_english_vet_query(q: str) -> str:
    """Translate common Hebrew dairy terms to concise English scientific keywords for EuropePMC/PubMed."""
    eng = q
    for he, en in _HEBREW_VET_TERMS.items():
        if he in eng:
            eng = eng.replace(he, f" {en} ")
    ascii_tokens = re.findall(r"[a-zA-Z0-9\-/+]{2,}", eng)
    skip = {"early", "warning", "precursor", "biomarkers", "to", "ratio", "time", "feeding", "milk", "yield", "drop"}
    core = []
    seen = set()
    for t in ascii_tokens:
        tl = t.lower()
        if tl not in skip and tl not in seen:
            seen.add(tl)
            core.append(t)
    if not core:
        core = list(dict.fromkeys(ascii_tokens))[:4]
    base = " ".join(core[:4])
    if base and "dairy" not in base.lower() and "cow" not in base.lower():
        base += " dairy cows"
    return base or "mastitis rumination dairy cows"


_GEMINI_SEARCH_MODELS = (
    "models/gemini-2.5-flash",
    "models/gemini-3-flash-preview",
    "models/gemini-2.5-pro",
)


def _gemini_google_search(prompt: str, timeout_sec: float = 24.0) -> tuple[str | None, list[dict[str, str]], str | None]:
    """Run Gemini GenerateContent with live Google Search Grounding; return (text, sources, error)."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None, [], "GEMINI_API_KEY is not configured"
    headers = {"Content-Type": "application/json", "X-goog-api-key": api_key}
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "tools": [{"google_search": {}}],
        "generationConfig": {"temperature": 0.15},
    }
    last_err = ""
    for model_path in _GEMINI_SEARCH_MODELS:
        url = urlunparse(("https", "generativelanguage.googleapis.com", f"/v1beta/{model_path}:generateContent", "", "", ""))
        try:
            r = httpx.post(url, headers=headers, json=payload, timeout=timeout_sec)
            if r.status_code == 200:
                data = r.json()
                cand = (data.get("candidates") or [{}])[0]
                parts = (cand.get("content") or {}).get("parts") or []
                text = "".join(p.get("text", "") for p in parts).strip()
                gm = cand.get("groundingMetadata") or {}
                chunks = gm.get("groundingChunks") or []
                sources: list[dict[str, str]] = []
                seen_u: set[str] = set()
                for ch in chunks[:10]:
                    web = ch.get("web") or {}
                    u = str(web.get("uri") or "").strip()
                    if u and u not in seen_u:
                        seen_u.add(u)
                        sources.append({"title": str(web.get("title") or u), "url": u})
                if text or sources:
                    return text, sources, None
            last_err = f"HTTP {r.status_code}: {r.text[:200]}"
        except Exception as exc:
            last_err = str(exc)
    return None, [], last_err or "Google Search returned no results"


class _DDGResultParser(HTMLParser):
    """Extract search titles, links, and snippets from DuckDuckGo HTML fallback."""

    def __init__(self) -> None:
        super().__init__()
        self.results: list[dict[str, str]] = []
        self._in_a = False
        self._in_snip = False
        self._cur_title: list[str] = []
        self._cur_url = ""
        self._cur_snip: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        ad = dict(attrs)
        cls = ad.get("class") or ""
        if tag == "a" and "result__a" in cls:
            self._in_a = True
            self._cur_title = []
            self._cur_url = str(ad.get("href") or "")
        elif "result__snippet" in cls:
            self._in_snip = True
            self._cur_snip = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_a:
            self._in_a = False
            title = " ".join("".join(self._cur_title).split())
            if title and self._cur_url:
                self.results.append({"title": title, "url": self._cur_url, "snippet": ""})
        elif self._in_snip and tag in ("a", "div", "td", "span"):
            self._in_snip = False
            if self.results:
                self.results[-1]["snippet"] = " ".join("".join(self._cur_snip).split())[:350]

    def handle_data(self, data: str) -> None:
        if self._in_a:
            self._cur_title.append(data)
        elif self._in_snip:
            self._cur_snip.append(data)


def _is_public_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def _validate_public_url(raw_url: str) -> tuple[str | None, str | None]:
    """Validate that url is public http/https and does not resolve to internal/loopback/private IPs."""
    u = str(raw_url or "").strip()
    if not u:
        return None, "חובה לציין כתובת URL תקינה"
    if not re.match(r"^https?://", u, re.I):
        u = "https://" + u
    try:
        parsed = urlparse(u)
    except Exception as exc:
        return None, f"כתובת URL לא תקינה: {exc}"
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        return None, "מותרת גישה רק לכתובות http/https ציבוריות"
    host = parsed.hostname.strip().lower()
    if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0", "metadata.google.internal") or host.endswith((".local", ".internal")):
        return None, "גישה לכתובות מקומיות או פנימיות אסורה מטעמי אבטחה"
    if re.match(r"^\d+\.\d+\.\d+\.\d+$", host) or ":" in host:
        if not _is_public_ip(host):
            return None, "כתובת IP פנימית חסומה מטעמי אבטחה"
        return u, None
    try:
        infos = socket.getaddrinfo(host, None)
    except Exception as exc:
        return None, f"לא ניתן לאתר את השרת ({host}): {exc}"
    ips = {info[4][0] for info in infos if info and info[4]}
    if not ips or not all(_is_public_ip(ip) for ip in ips):
        return None, f"הדומיין {host} מפנה לכתובת פנימית וחסום מטעמי אבטחה"
    return u, None


class _HTMLReadableParser(HTMLParser):
    """Extract clean readable text, pipe-formatted HTML tables, and links without external dependencies."""

    def __init__(self, base_url: str) -> None:
        super().__init__()
        self.base_url = base_url
        self._skip_depth = 0
        self._in_title = False
        self._in_row = False
        self._in_cell = False
        self._in_a = False
        self._cur_href = ""
        self._cur_link_text: list[str] = []
        self._cur_cell: list[str] = []
        self._cur_row: list[str] = []
        self.title = ""
        self.chunks: list[str] = []
        self.links: list[dict[str, str]] = []
        self._seen_links: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg", "template"):
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if t == "title":
            self._in_title = True
        elif t in ("p", "div", "section", "article", "h1", "h2", "h3", "h4", "li", "br"):
            self.chunks.append("\n")
        elif t == "tr":
            self._in_row = True
            self._cur_row = []
        elif t in ("td", "th") and self._in_row:
            self._in_cell = True
            self._cur_cell = []
        elif t == "a":
            href = str(dict(attrs).get("href") or "").strip()
            if href and not href.startswith(("#", "javascript:", "mailto:")):
                self._in_a = True
                self._cur_href = urljoin(self.base_url, href)
                self._cur_link_text = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg", "template"):
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return
        if t == "title":
            self._in_title = False
        elif t in ("td", "th") and self._in_cell:
            self._in_cell = False
            self._cur_row.append(" ".join("".join(self._cur_cell).split()))
        elif t == "tr" and self._in_row:
            self._in_row = False
            if any(self._cur_row):
                self.chunks.append("\n| " + " | ".join(self._cur_row) + " |\n")
        elif t == "a" and self._in_a:
            self._in_a = False
            lbl = " ".join("".join(self._cur_link_text).split())[:90]
            if self._cur_href and self._cur_href not in self._seen_links and len(self.links) < 30:
                self._seen_links.add(self._cur_href)
                self.links.append({"text": lbl or self._cur_href, "url": self._cur_href})

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._in_title:
            self.title += data
        if self._in_a:
            self._cur_link_text.append(data)
        if self._in_cell:
            self._cur_cell.append(data)
        elif not self._in_row:
            self.chunks.append(data)


def web_search(
    query: str,
    context: str = "",
    farm_id: str = "0320013",
) -> dict[str, Any]:
    """General live web search for dairy industry catalogs (e.g. Sion/Prion bulls), suppliers, regulations, feed, equipment & specs."""
    del farm_id
    q = _clean(query)
    if not q:
        return {"error": "נא לציין שאילתת חיפוש באינטרנט"}

    prompt = (
        "אתה עוזר מחקר מקצועי לרפתן בישראל. בצע חיפוש עדכני באינטרנט והשב בעברית מדויקת ועובדתית.\n"
        f"נושא החיפוש: {q}\n"
        + (f"הקשר מהרפת: {_clean(context)}\n" if context else "")
        + "ציין שמות, מספרים, קישורים מדויקים לאתרים רשמיים ומקורות שמצאת. אם פרט מסוים אינו מופיע ברשת — ציין זאת ביושר."
    )
    text, sources, g_err = _gemini_google_search(prompt, timeout_sec=24.0)
    if text:
        return {
            "query": q,
            "provider": "google_search",
            "summary": text,
            "sources": sources,
            "note": "ניתן להפעיל fetch_web_page על כל כתובת URL מהמקורות לקריאת נתונים מלאים, טבלאות או פידים.",
        }

    # Open DuckDuckGo HTML fallback when Gemini Search is unavailable
    try:
        r = httpx.get(
            "https://html.duckduckgo.com/html/",
            params={"q": q},
            headers={"User-Agent": "BakAI-II/2.0 (+dairy-research)"},
            timeout=15.0,
        )
        if r.status_code == 200:
            parser = _DDGResultParser()
            parser.feed(r.text)
            if parser.results:
                return {
                    "query": q,
                    "provider": "duckduckgo_web",
                    "results": parser.results[:8],
                    "sources": [{"title": x["title"], "url": x["url"]} for x in parser.results[:8]],
                    "note": "ניתן להפעיל fetch_web_page על הכתובות שנמצאו לקריאת התוכן המלא.",
                }
    except Exception as exc:
        g_err = f"{g_err}; DDG: {exc}".strip("; ")
    return {"query": q, "error": g_err or "חיפוש האינטרנט לא החזיר תוצאות"}


def fetch_web_page(
    url: str,
    max_chars: int = 16000,
    farm_id: str = "0320013",
) -> dict[str, Any]:
    """Safely fetch & parse a public web URL (HTML page/tables, JSON feed, CSV/TXT, or PDF via Gemini)."""
    del farm_id
    clean_url, err = _validate_public_url(url)
    if err or not clean_url:
        return {"url": url, "error": err or "כתובת URL לא תקינה"}

    lim = max(2000, min(int(max_chars or 16000), 28000))
    cur_url = clean_url
    resp = None
    headers = {"User-Agent": "BakAI-II/2.0 (+dairy-research)", "Accept": "*/*"}
    try:
        for _ in range(4):
            resp = httpx.get(cur_url, headers=headers, timeout=22.0, follow_redirects=False)
            if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                next_u = urljoin(cur_url, resp.headers["location"])
                validated_next, r_err = _validate_public_url(next_u)
                if r_err or not validated_next:
                    return {"url": cur_url, "error": r_err or "הפניה חסומה מטעמי אבטחה"}
                cur_url = validated_next
                continue
            break
    except Exception as exc:
        return {"url": cur_url, "error": f"שגיאת רשת בגישה לכתובת: {exc}"}

    if resp is None:
        return {"url": cur_url, "error": "לא התקבלה תגובה מהשרת"}
    if resp.status_code >= 400:
        return {"url": cur_url, "status_code": resp.status_code, "error": f"HTTP {resp.status_code} בקריאת הכתובת"}

    raw_bytes = resp.content[:6_000_000]
    ctype = str(resp.headers.get("content-type") or "").lower()

    # PDF handling (extract tables/text via Gemini document reader if available)
    if "application/pdf" in ctype or cur_url.lower().split("?")[0].endswith(".pdf"):
        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if not api_key:
            return {"url": cur_url, "content_type": "pdf", "error": "קובץ PDF התקבל אך GEMINI_API_KEY אינו מוגדר לחילוץ טקסט"}
        b64 = base64.b64encode(raw_bytes).decode("ascii")
        g_payload = {
            "contents": [{
                "role": "user",
                "parts": [
                    {"inlineData": {"mimeType": "application/pdf", "data": b64}},
                    {"text": "חלץ את כל הטקסט, הטבלאות, השמות, המספרים והמחירים מהמסמך בנאמנות מוחלטת בלי לדלג ובלי להמציא מידע."},
                ],
            }],
            "generationConfig": {"temperature": 0.05},
        }
        for mpath in ("models/gemini-2.5-flash", "models/gemini-3-flash-preview"):
            try:
                gr = httpx.post(
                    f"https://generativelanguage.googleapis.com/v1beta/{mpath}:generateContent",
                    headers={"Content-Type": "application/json", "X-goog-api-key": api_key},
                    json=g_payload,
                    timeout=35.0,
                )
                if gr.status_code == 200:
                    cands = (gr.json().get("candidates") or [{}])[0]
                    txt = "".join(p.get("text", "") for p in ((cands.get("content") or {}).get("parts") or [])).strip()
                    if txt:
                        return {"url": cur_url, "content_type": "pdf", "extracted_text": txt[:lim], "truncated": len(txt) > lim}
            except Exception:
                continue
        return {"url": cur_url, "content_type": "pdf", "error": "קובץ PDF הורד אך החילוץ נכשל"}

    # Text / JSON / HTML decoding
    try:
        text_body = raw_bytes.decode(resp.encoding or "utf-8", errors="replace")
    except Exception:
        text_body = raw_bytes.decode("utf-8", errors="replace")

    stripped = text_body.lstrip()
    if "application/json" in ctype or stripped.startswith(("{", "[")):
        try:
            parsed = json.loads(text_body)
            if isinstance(parsed, dict) and isinstance(parsed.get("Data"), list):
                rows = parsed["Data"]
                preview = json.dumps(rows[:80], ensure_ascii=False, default=str)[:lim]
                return {"url": cur_url, "content_type": "json", "total_rows": len(rows), "data_preview": preview, "truncated": len(rows) > 80}
            if isinstance(parsed, list):
                preview = json.dumps(parsed[:80], ensure_ascii=False, default=str)[:lim]
                return {"url": cur_url, "content_type": "json", "total_rows": len(parsed), "data_preview": preview, "truncated": len(parsed) > 80}
            dumped = json.dumps(parsed, ensure_ascii=False, default=str)
            return {"url": cur_url, "content_type": "json", "data_preview": dumped[:lim], "truncated": len(dumped) > lim}
        except Exception:
            pass

    if "html" in ctype or "<html" in stripped[:400].lower():
        parser = _HTMLReadableParser(cur_url)
        parser.feed(text_body)
        joined = re.sub(r"[ \t]+", " ", "".join(parser.chunks))
        joined = re.sub(r"\n{3,}", "\n\n", joined).strip()
        return {
            "url": cur_url,
            "content_type": "html",
            "title": " ".join(parser.title.split())[:200],
            "text": joined[:lim],
            "truncated": len(joined) > lim,
            "links": parser.links[:20],
        }

    return {
        "url": cur_url,
        "content_type": ctype or "text",
        "text": text_body[:lim],
        "truncated": len(text_body) > lim,
    }


def search_veterinary_literature(
    query: str,
    context: str = "",
    farm_id: str = "0320013",
) -> dict[str, Any]:
    """Enrich farm analysis with internet veterinary & dairy science literature (Gemini Google Search + OpenAlex/PubMed fallback)."""
    del farm_id
    q = _clean(query)
    if not q:
        return {"error": "נא לציין נושא לחיפוש בספרות המקצועית"}

    prompt = (
        "אתה חוקר וטרינרי ורפתן מומחה. השב בעברית תמציתית ומדויקת על השאלה הבאה בהתבסס על ספרות וטרינרית ומידע מקצועי עדכני מהאינטרנט (בנוגע לפרות חלב, חיישני רפת, דלקות עטין, מטבוליזם, רומינציה, יחס שומן/חלבון וכו').\n"
        f"שאלה: {q}\n"
        + (f"הקשר מהרפת: {_clean(context)}\n" if context else "")
        + "ציין מספרים/סף מחקרי מקובל וזמני הקדמה (כמה ימים/שעות לפני מופע קליני מופיעים הסימנים)."
    )
    text, sources, last_err = _gemini_google_search(prompt, timeout_sec=25.0)
    if text:
        return {"query": q, "provider": "google_search", "summary": text, "sources": sources[:6]}
    last_err = last_err or ""

    # Open scientific literature fallback: Europe PMC (with abstracts) + PubMed
    eng_q = _to_english_vet_query(q)
    papers: list[dict[str, Any]] = []
    sources: list[dict[str, str]] = []
    try:
        r_ep = httpx.get(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            params={"query": eng_q, "format": "json", "resultType": "core", "pageSize": 5},
            timeout=15,
        )
        if r_ep.status_code == 200:
            for item in (r_ep.json().get("resultList") or {}).get("result") or []:
                title = re.sub(r"<[^>]+>", "", _clean(item.get("title")))
                year = _clean(item.get("pubYear"))
                pmid = _clean(item.get("pmid"))
                doi = _clean(item.get("doi"))
                url = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else (f"https://doi.org/{doi}" if doi else "")
                abstract = re.sub(r"<[^>]+>", "", _clean(item.get("abstractText")))[:700]
                if title:
                    papers.append({"title": title, "year": year, "url": url, "excerpt": abstract})
                    if url:
                        sources.append({"title": f"{title} ({year})" if year else title, "url": url})
    except Exception as exc:
        last_err = f"{last_err}; EuropePMC: {exc}".strip("; ")

    if not papers:
        try:
            r_pm = httpx.get(
                "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
                params={"db": "pubmed", "term": eng_q, "retmax": 4, "retmode": "json", "sort": "relevance"},
                timeout=12,
            )
            pmids = (r_pm.json().get("esearchresult") or {}).get("idlist", []) if r_pm.status_code == 200 else []
            if pmids:
                r_sum = httpx.get(
                    "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
                    params={"db": "pubmed", "id": ",".join(pmids), "retmode": "json"},
                    timeout=12,
                )
                res_map = (r_sum.json().get("result") or {}) if r_sum.status_code == 200 else {}
                for pid in pmids:
                    item = res_map.get(pid) or {}
                    t = _clean(item.get("title"))
                    if t:
                        pub_url = f"https://pubmed.ncbi.nlm.nih.gov/{pid}/"
                        sources.append({"title": t, "url": pub_url})
                        papers.append({"title": t, "year": _clean(item.get("pubdate"))[:4], "url": pub_url, "excerpt": _clean(item.get("fulljournalname"))})
        except Exception:
            pass

    if papers:
        return {
            "query": q,
            "english_query": eng_q,
            "provider": "europepmc_pubmed",
            "papers": papers[:5],
            "sources": sources[:5],
            "note": "ממצאי ספרות וטרינרית ישירים מ-Europe PMC ו-PubMed (לציטוט ולהשוואה לנתוני הרפת).",
        }
    return {"query": q, "error": last_err or "שגיאה בחיפוש מקוון"}
