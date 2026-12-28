"""Deterministic BakAI-II Veterinary & Freshness Tools for Chat Engine v2.

Preserves BakAI-II's isolated per-farm Neon PostgreSQL architecture (`allow_implicit_default=False`)
and computes exact clinical/operational metrics in Python/SQL rather than LLM estimation:
  - Source freshness checks (`check_farm_data_freshness`)
  - Last-milking ICBA / AfiFarm Fat:Protein Ratio (FPR) -> ketosis (>1.4) / acidosis (<1.0) suspicion
  - Mastitis suspicion (>=25% yield drop OR >=50% conductivity rise) — distinct from CattleEye lameness
  - Strict active-cow filtering (exited cows never appear in distress/health alerts)
  - BakAI Hebrew terminology normalizer (`תחלובה`, `העלאת גרה`, `טילוף`/`נטלפה`)
"""
from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any


def _require_explicit_farm_id(farm_id: str | None) -> str:
    fid = str(farm_id or "").strip()
    if not fid or fid.upper() == "MAIN":
        raise ValueError("allow_implicit_default=false: חובה לציין מזהה משק מפורש (כגון '0320013' או '155100').")
    return "0320013" if fid == "320013" else fid


def normalize_bakai_hebrew_terms(text: str) -> str:
    """Enforce BakAI-II Hebrew terminology and remove any external legacy app URLs."""
    s = str(text or "")
    s = re.sub(r"https?://[^\s)\"'>]*base44\.app[^\s)\"'>]*", "", s, flags=re.IGNORECASE)
    repls = (
        ("לקטציות", "תחלובות"),
        ("הלקטציה", "התחלובה"),
        ("בלקטציה", "בתחלובה"),
        ("ללקטציה", "לתחלובה"),
        ("לקטציה", "תחלובה"),
        ("מטולפות", "מטולפות"),
        ("טולפה", "טילוף"),
    )
    for src, dst in repls:
        s = s.replace(src, dst)
    s = re.sub(r"(?<![א-ת])([בהלמוכש]?)רעייה(?![א-ת])", lambda m: f"{m.group(1)}העלאת גרה", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def check_farm_data_freshness(farm_id: str = "") -> dict[str, Any]:
    """Return latest dates across all core BakAI-II telemetry & NOA tables for this farm."""
    from backend.ai_agent import _get_conn

    fid = _require_explicit_farm_id(farm_id)
    conn = _get_conn(fid)
    try:
        today = dt.date.today()
        feeds: dict[str, Any] = {}
        warnings: list[str] = []
        queries = {
            "herd_snapshot": ("events_ledger", "MAX(event_date::date)", "event_category = 'HERD_SNAPSHOT'"),
            "noa_milk_daily": ("noa_daily_milk", "MAX(milk_date::date)", "TRUE"),
            "afimilk_daily": ("afimilk_daily_metrics", "MAX(report_date::date)", "TRUE"),
            "afimilk_lactation": ("afimilk_lactation_daily", "MAX(report_date::date)", "TRUE"),
            "afimilk_anomalies": ("afimilk_health_anomalies", "MAX(report_date::date)", "TRUE"),
            "diag_treat": ("events_ledger", "MAX(event_date::date)", "event_category = 'DIAG_TREAT'"),
            "insem": ("events_ledger", "MAX(event_date::date)", "event_category IN ('INSEM','INSEMINATION')"),
            "cattleeye": ("cattleeye_observations", "MAX(observed_date_il::date)", "TRUE"),
        }
        with conn.cursor() as cur:
            for key, (tbl, expr, cond) in queries.items():
                try:
                    cur.execute(f"SELECT {expr} AS latest_dt, COUNT(*) AS rows FROM {tbl} WHERE {cond}")
                    r = cur.fetchone() or {}
                    ldt = r.get("latest_dt")
                    age_days = (today - ldt).days if isinstance(ldt, dt.date) else None
                    feeds[key] = {
                        "latest_date": str(ldt) if ldt else None,
                        "age_days": age_days,
                        "rows": int(r.get("rows") or 0),
                    }
                    if key in ("herd_snapshot", "afimilk_daily", "noa_milk_daily") and (age_days is None or age_days > 3):
                        warnings.append(f"מקור '{key}' אינו עדכני (תאריך אחרון: {ldt or 'חסר'}).")
                except Exception:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    feeds[key] = {"latest_date": None, "age_days": None, "rows": 0}
        return json.loads(json.dumps({
            "farm_id": fid,
            "checked_at": today.isoformat(),
            "feeds": feeds,
            "stale_warnings": warnings,
            "all_core_fresh": len(warnings) == 0,
        }, ensure_ascii=False, default=str))
    finally:
        conn.close()


def analyze_cow_health_and_fpr(
    farm_tag: str | None = None,
    mode: str = "all",
    limit: int = 35,
    farm_id: str = "",
) -> dict[str, Any]:
    """
    Deterministic clinical screener for active cows:
      - Filters strictly to ACTIVE herd (exited cows are excluded).
      - Computes recent Fat:Protein Ratio (FPR) from latest ICBA/AfiFarm milkings (never monthly averages):
          * FPR > 1.4 with yield drop in DIM <= 80 -> ketosis suspicion (`חשד לקטוזיס`)
          * FPR < 1.0 with yield drop -> acidosis suspicion (`חשד לחמצת`)
      - Mastitis suspicion (`חשד לדלקת עטין`): >=25% yield drop OR >=50% conductivity rise (not diagnosis).
      - Includes live data freshness status and active farm isolation (`farm_id` required).
    """
    from backend.ai_agent import _get_conn

    fid = _require_explicit_farm_id(farm_id)
    freshness = check_farm_data_freshness(fid)
    tag_filter = re.sub(r"\s+", "", str(farm_tag or "").lstrip("#"))
    lim = max(1, min(int(limit or 35), 100))
    m_mode = (mode or "all").strip().lower()

    conn = _get_conn(fid)
    try:
        where_tag = "AND a.farm_tag = %s" if tag_filter else ""
        params: list[Any] = [tag_filter] if tag_filter else []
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
                latest_milk AS (
                    SELECT DISTINCT ON (animal_uuid)
                        animal_uuid,
                        milk_date::date AS milk_date,
                        milk_kg
                    FROM noa_daily_milk
                    WHERE milk_kg IS NOT NULL
                    ORDER BY animal_uuid, milk_date DESC
                ),
                latest_afimilk AS (
                    SELECT DISTINCT ON (animal_uuid)
                        animal_uuid,
                        report_date::date AS afi_date,
                        daily_fat AS afi_fat_pct,
                        daily_protein AS afi_protein_pct,
                        rumination_minutes AS afi_rum_min,
                        eating_minutes AS afi_eat_min
                    FROM afimilk_daily_metrics
                    ORDER BY animal_uuid, report_date DESC, report_at DESC
                ),
                latest_lac AS (
                    SELECT DISTINCT ON (animal_uuid)
                        animal_uuid,
                        report_date::date AS lac_date,
                        milk_kg AS lac_milk_kg,
                        fat_pct AS lac_fat_pct,
                        protein_pct AS lac_protein_pct,
                        conductivity AS lac_cond,
                        fpr AS lac_fpr,
                        rumination_minutes AS lac_rum_min,
                        eating_minutes AS lac_eat_min
                    FROM afimilk_lactation_daily
                    ORDER BY animal_uuid, report_date DESC
                ),
                latest_anom AS (
                    SELECT DISTINCT ON (farm_tag)
                        farm_tag,
                        report_date::date AS anom_date,
                        avg_daily_milk,
                        daily_yield,
                        daily_yield_dev_pct,
                        cond_dev_1,
                        cond_dev_2
                    FROM afimilk_health_anomalies
                    ORDER BY farm_tag, report_date DESC, report_at DESC
                ),
                latest_distress AS (
                    SELECT DISTINCT ON (animal_uuid)
                        animal_uuid,
                        event_date::date AS distress_date
                    FROM events_ledger
                    WHERE event_category = 'AFIMILK_DISTRESS'
                      AND event_date >= CURRENT_DATE - INTERVAL '3 days'
                    ORDER BY animal_uuid, event_date DESC
                )
                SELECT
                    a.farm_tag,
                    cms.current_group,
                    cms.last_daily_yield,
                    cms.weekly_ecm,
                    ls.lactation,
                    ls.days_in_milk,
                    ls.last_scc,
                    lm.milk_date,
                    lm.milk_kg AS noa_milk_kg,
                    la_d.afi_date,
                    la_d.afi_fat_pct,
                    la_d.afi_protein_pct,
                    la_d.afi_rum_min,
                    la_d.afi_eat_min,
                    ll.lac_date,
                    ll.lac_milk_kg,
                    ll.lac_fat_pct,
                    ll.lac_protein_pct,
                    ll.lac_fpr,
                    ll.lac_cond,
                    ll.lac_rum_min,
                    ll.lac_eat_min,
                    la.anom_date,
                    la.avg_daily_milk,
                    la.daily_yield AS anom_daily_yield,
                    la.daily_yield_dev_pct,
                    la.cond_dev_1,
                    la.cond_dev_2,
                    ld.distress_date
                FROM animals a
                JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
                LEFT JOIN latest_snap ls ON ls.animal_uuid = a.animal_uuid
                LEFT JOIN latest_milk lm ON lm.animal_uuid = a.animal_uuid
                LEFT JOIN latest_afimilk la_d ON la_d.animal_uuid = a.animal_uuid
                LEFT JOIN latest_lac ll ON ll.animal_uuid = a.animal_uuid
                LEFT JOIN latest_anom la ON la.farm_tag = a.farm_tag
                LEFT JOIN latest_distress ld ON ld.animal_uuid = a.animal_uuid
                WHERE cms.herd_status = 'ACTIVE'
                  {where_tag}
                ORDER BY a.farm_tag ASC
                """,
                tuple(params),
            )
            raw_rows = [dict(r) for r in cur.fetchall()]

        findings: list[dict[str, Any]] = []
        for r in raw_rows:
            fat = r.get("afi_fat_pct") if r.get("afi_fat_pct") is not None else r.get("lac_fat_pct")
            prot = r.get("afi_protein_pct") if r.get("afi_protein_pct") is not None else r.get("lac_protein_pct")
            fpr = None
            if fat is not None and prot is not None and float(prot) > 0:
                fpr = round(float(fat) / float(prot), 2)
            elif r.get("lac_fpr") is not None:
                fpr = float(r["lac_fpr"])

            y_dev = float(r["daily_yield_dev_pct"]) if r.get("daily_yield_dev_pct") is not None else None
            if y_dev is None and r.get("avg_daily_milk") and float(r["avg_daily_milk"]) > 0 and r.get("anom_daily_yield") is not None:
                y_dev = round(((float(r["anom_daily_yield"]) - float(r["avg_daily_milk"])) / float(r["avg_daily_milk"])) * 100.0, 1)

            c1 = float(r["cond_dev_1"]) if r.get("cond_dev_1") is not None else 0.0
            c2 = float(r["cond_dev_2"]) if r.get("cond_dev_2") is not None else 0.0
            cond_max = max(c1, c2)
            dim = int(r["days_in_milk"]) if r.get("days_in_milk") is not None else None
            has_drop = (y_dev is not None and y_dev <= -15.0) or (
                r.get("last_daily_yield") is not None and r.get("avg_daily_milk") and float(r["last_daily_yield"]) < float(r["avg_daily_milk"]) * 0.85
            )

            suspicions: list[str] = []
            if fpr is not None and fpr > 1.4 and has_drop and (dim is None or dim <= 80):
                suspicions.append("חשד לקטוזיס (FPR > 1.4 עם ירידת תנובה בתחילת תחלובה)")
            elif fpr is not None and fpr < 1.0 and has_drop:
                suspicions.append("חשד לחמצת (FPR < 1.0 עם ירידת תנובה)")

            if (y_dev is not None and y_dev <= -25.0) or cond_max >= 50.0:
                suspicions.append("חשד לדלקת עטין (ירידת חלב >=25% או עליית מוליכות >=50%)")

            if r.get("distress_date"):
                suspicions.append(f"התראת מצוקה פעילה מאפימילק ({r['distress_date']})")

            if m_mode == "ketosis" and not any("קטוזיס" in s for s in suspicions):
                continue
            if m_mode == "acidosis" and not any("חמצת" in s for s in suspicions):
                continue
            if m_mode == "mastitis" and not any("עטין" in s for s in suspicions):
                continue
            if not tag_filter and not suspicions:
                continue

            findings.append({
                "farm_tag": r["farm_tag"],
                "current_group": r["current_group"],
                "lactation": r["lactation"],
                "days_in_milk": dim,
                "daily_milk_kg": r["last_daily_yield"],
                "weekly_ecm_kg": r["weekly_ecm"],
                "fpr": fpr,
                "fat_pct": fat,
                "protein_pct": prot,
                "yield_dev_pct": y_dev,
                "cond_dev_max_pct": cond_max if cond_max > 0 else None,
                "last_scc": r["last_scc"],
                "rumination_min": r.get("afi_rum_min") if r.get("afi_rum_min") is not None else r.get("lac_rum_min"),
                "eating_min": r.get("afi_eat_min") if r.get("afi_eat_min") is not None else r.get("lac_eat_min"),
                "suspicions": suspicions,
            })

        return json.loads(json.dumps({
            "farm_id": fid,
            "mode": m_mode,
            "active_only": True,
            "freshness": freshness,
            "matched_count": len(findings),
            "note": "הממצאים הם אינדיקציות מדדים (חשדות קליניים) מתוך חליבות ICBA/אפימילק של פרות פעילות בלבד — אינם תחליף לבדיקת רופא.",
            "cows": findings[:lim],
        }, ensure_ascii=False, default=str))
    finally:
        conn.close()
