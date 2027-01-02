"""BakAI-II Production Plan & Dairy Quota Simulator API (/api/farms/{farm_id}/production-plan/*).

Implements NOA's monthly & seasonal herd-to-milk Production Plan math with 100% fidelity,
enhanced with:
- Israel Dairy Board (halavi.org.il) 2025-2027 Winter/Summer over-quota penalties & 60 agorot summer incentive
- Smart pregnant-heifer purchase calving projection (default 180 pregnancy days -> ~100 days to calving)
- Prior-year actuals & live NOA daily milk comparison + +5% annual yield improvement forecast
- Real-time herd reality overlay & actionable cow-level culling / early dry-off recommendations
- What-if scenario saving & remote NOA robot sync trigger
"""
from __future__ import annotations

import calendar
import datetime as dt
import json
import math
import tempfile
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from pydantic import BaseModel

from backend.auth import require_farm_access, resolve_farm_db_conn
from ingestion.ingest_noa_production_plan import (
    DEFAULT_TIER_A_BY_YEAR,
    HEBREW_MONTHS,
    NOA_ROW_DEFS,
    compute_seasonal_summary,
    ensure_production_plan_schema,
    parse_noa_production_plan_xlsx,
    upsert_production_plan,
)

try:
    IL_TZ = ZoneInfo("Asia/Jerusalem")
except Exception:
    IL_TZ = dt.timezone(dt.timedelta(hours=2))

router = APIRouter(prefix="/api/farms/{farm_id}/production-plan", tags=["production-plan"])


def _days_in_months(year: int) -> list[int]:
    return [calendar.monthrange(year, m)[1] for m in range(1, 13)]


def _arr12(monthly_rows: dict[str, Any], key: str) -> list[float]:
    raw = (monthly_rows.get(key) or {}).get("months") or [0.0] * 12
    out = [float(raw[i]) if i < len(raw) and raw[i] is not None else 0.0 for i in range(12)]
    return out


def recompute_production_plan(
    monthly_rows: dict[str, Any],
    general_params: dict[str, Any],
    plan_year: int | None = None,
) -> dict[str, Any]:
    """Deterministically recompute all NOA calculated rows, seasonal summary, financials & alerts."""
    yr = int(plan_year or general_params.get("plan_year") or 2027)
    days = _days_in_months(yr)
    params = dict(general_params or {})
    params["plan_year"] = yr
    density = float(params.get("milk_density") or 1.032)
    preg_days = int(params.get("heifer_purchase_preg_days") or 180)
    apply_heifer_buy = bool(params.get("apply_heifer_purchase_calving", False))
    months_to_calv = max(1, min(9, int(round(max(280 - preg_days, 15) / 30.4))))

    # Read editable input vectors
    calv_cows = _arr12(monthly_rows, "calv_cows")
    prev_added_heif = params.get("added_heifer_calvings_from_purchases") or [0.0] * 12
    calv_heifers_raw = _arr12(monthly_rows, "calv_heifers")
    calv_heifers_base = [
        max(0.0, calv_heifers_raw[i] - float(prev_added_heif[i] if i < len(prev_added_heif) else 0.0))
        for i in range(12)
    ]
    buy_heifers = _arr12(monthly_rows, "buy_heifers")
    buy_cows = _arr12(monthly_rows, "buy_cows")
    dry_offs = _arr12(monthly_rows, "dry_offs")
    exit_heifers = _arr12(monthly_rows, "exit_heifers")
    exit_cows = _arr12(monthly_rows, "exit_cows")
    fatten_out = _arr12(monthly_rows, "fatten_out")
    to_fatten = _arr12(monthly_rows, "to_fatten")
    yield_kg = _arr12(monthly_rows, "yield_kg_milking")
    internal_l = _arr12(monthly_rows, "internal_l")
    monthly_quota = _arr12(monthly_rows, "monthly_quota_l")

    # Apply smart pregnant-heifer calving projection if requested
    calv_heifers = list(calv_heifers_base)
    added_heifer_calvings = [0.0] * 12
    spillover_heifer_calvings_next_year = 0.0
    if apply_heifer_buy:
        for m in range(12):
            qty = buy_heifers[m]
            if qty > 0:
                target_m = m + months_to_calv
                if target_m < 12:
                    calv_heifers[target_m] += qty
                    added_heifer_calvings[target_m] += qty
                else:
                    spillover_heifer_calvings_next_year += qty

    # Initial herd state (from params or existing month 0 starts)
    m_start_0 = float(params.get("initial_milking_start") if params.get("initial_milking_start") is not None else _arr12(monthly_rows, "milking_start")[0])
    d_start_0 = float(params.get("initial_dry_start") if params.get("initial_dry_start") is not None else _arr12(monthly_rows, "dry_start")[0])
    h_start_0 = float(params.get("initial_heifers_start") if params.get("initial_heifers_start") is not None else _arr12(monthly_rows, "avg_heifers")[0])

    # Arrays to fill
    milking_start = [0.0] * 12
    cows_start = [0.0] * 12
    cows_end = [0.0] * 12
    dry_start = [0.0] * 12
    avg_milking = [0.0] * 12
    avg_cows = [0.0] * 12
    avg_dry = [0.0] * 12
    avg_heifers = [0.0] * 12
    yield_l_milking = [0.0] * 12
    yield_l_cow = [0.0] * 12
    daily_quota_l = [0.0] * 12
    daily_prod_l = [0.0] * 12
    daily_mkt_l = [0.0] * 12
    monthly_prod_l = [0.0] * 12
    monthly_mkt_l = [0.0] * 12
    monthly_diff_l = [0.0] * 12
    cum_diff_l = [0.0] * 12
    monthly_diff_pct = [0.0] * 12
    cum_diff_pct = [0.0] * 12

    m_cur = m_start_0
    d_cur = d_start_0
    h_cur = h_start_0
    cum_diff = 0.0
    cum_quota = 0.0

    # Keep NOA original avg_heifers if buy_heifers untouched & base row exists, or project dynamically when modified
    base_avg_heifers = _arr12(monthly_rows, "avg_heifers")
    base_buy_heifers = _arr12(monthly_rows, "buy_heifers")

    m_step_adj = params.get("cal_m_step_adj") or [0.0] * 12
    d_step_adj = params.get("cal_d_step_adj") or [0.0] * 12
    avg_m_adj = params.get("cal_avg_m_adj") or [0.0] * 12

    for m in range(12):
        milking_start[m] = round(m_cur, 1)
        dry_start[m] = round(d_cur, 1)
        cows_start[m] = round(m_cur + d_cur, 1)

        # Real exits removing milking/adult cows: (exit_cows - fatten_out) + to_fatten
        net_adult_exit = max(exit_cows[m] - fatten_out[m], 0.0) + to_fatten[m]
        m_end = max(0.0, m_cur + calv_cows[m] + calv_heifers[m] + buy_cows[m] - dry_offs[m] - net_adult_exit + float(m_step_adj[m] if m < len(m_step_adj) else 0.0))
        d_end = max(0.0, d_cur + dry_offs[m] - calv_cows[m] + float(d_step_adj[m] if m < len(d_step_adj) else 0.0))
        c_end = m_end + d_end

        cows_end[m] = round(c_end, 1)
        avg_m = max(0.0, (m_cur + m_end) / 2.0 + float(avg_m_adj[m] if m < len(avg_m_adj) else 0.0))
        avg_c = (cows_start[m] + c_end) / 2.0
        avg_d = (d_cur + d_end) / 2.0
        avg_milking[m] = round(avg_m, 1)
        avg_cows[m] = round(avg_c, 1)
        avg_dry[m] = round(avg_d, 1)

        h_end = max(0.0, h_cur + buy_heifers[m] - exit_heifers[m] - added_heifer_calvings[m])
        if any(base_avg_heifers) and not apply_heifer_buy and buy_heifers[m] == base_buy_heifers[m]:
            avg_heifers[m] = round(base_avg_heifers[m], 1)
        else:
            avg_heifers[m] = round((h_cur + h_end) / 2.0, 1)
        h_cur = h_end

        yk = yield_kg[m]
        yl = round(yk / density, 2) if density > 0 else 0.0
        yield_l_milking[m] = yl

        dp = round(avg_m * yl)
        mp = dp * days[m]
        mm = mp - round(internal_l[m])
        dm = round(mm / days[m]) if days[m] > 0 else 0
        yc = round(dp / avg_c, 2) if avg_c > 0 else 0.0

        mq = round(monthly_quota[m])
        dq = round(mq / days[m]) if days[m] > 0 else 0
        mdiff = mm - mq
        cum_diff += mdiff
        cum_quota += mq

        daily_prod_l[m] = dp
        monthly_prod_l[m] = mp
        monthly_mkt_l[m] = mm
        daily_mkt_l[m] = dm
        yield_l_cow[m] = yc
        daily_quota_l[m] = dq
        monthly_diff_l[m] = mdiff
        cum_diff_l[m] = cum_diff
        monthly_diff_pct[m] = round(100.0 * mdiff / mq, 1) if mq > 0 else 0.0
        cum_diff_pct[m] = round(100.0 * cum_diff / cum_quota, 1) if cum_quota > 0 else 0.0

        m_cur = m_end
        d_cur = d_end

    def _pack(key: str, vals: list[float]) -> dict[str, Any]:
        meta = next(d for d in NOA_ROW_DEFS if d["key"] == key)
        mode = meta["summary_mode"]
        if mode == "sum":
            s = round(sum(vals), 2)
        elif mode == "avg_int":
            s = round(sum(vals) / 12.0)
        elif mode == "avg_1":
            s = round(sum(vals) / 12.0, 1)
        elif mode == "avg_2":
            s = round(sum(vals) / 12.0, 2)
        elif mode == "last":
            s = vals[-1]
        else:
            s = None
        return {"id": meta["id"], "label": meta["label"], "months": vals, "summary": s}

    rebuilt = {
        "milking_start": _pack("milking_start", milking_start),
        "cows_start": _pack("cows_start", cows_start),
        "cows_end": _pack("cows_end", cows_end),
        "dry_start": _pack("dry_start", dry_start),
        "calv_cows": _pack("calv_cows", calv_cows),
        "calv_heifers": _pack("calv_heifers", calv_heifers),
        "buy_heifers": _pack("buy_heifers", buy_heifers),
        "buy_cows": _pack("buy_cows", buy_cows),
        "dry_offs": _pack("dry_offs", dry_offs),
        "exit_heifers": _pack("exit_heifers", exit_heifers),
        "exit_cows": _pack("exit_cows", exit_cows),
        "fatten_out": _pack("fatten_out", fatten_out),
        "to_fatten": _pack("to_fatten", to_fatten),
        "avg_milking": _pack("avg_milking", avg_milking),
        "avg_cows": _pack("avg_cows", avg_cows),
        "avg_dry": _pack("avg_dry", avg_dry),
        "avg_heifers": _pack("avg_heifers", avg_heifers),
        "yield_kg_milking": _pack("yield_kg_milking", yield_kg),
        "yield_l_milking": _pack("yield_l_milking", yield_l_milking),
        "yield_l_cow": _pack("yield_l_cow", yield_l_cow),
        "daily_quota_l": _pack("daily_quota_l", daily_quota_l),
        "daily_prod_l": _pack("daily_prod_l", daily_prod_l),
        "daily_mkt_l": _pack("daily_mkt_l", daily_mkt_l),
        "monthly_prod_l": _pack("monthly_prod_l", monthly_prod_l),
        "internal_l": _pack("internal_l", internal_l),
        "monthly_mkt_l": _pack("monthly_mkt_l", monthly_mkt_l),
        "monthly_quota_l": _pack("monthly_quota_l", monthly_quota),
        "monthly_diff_l": _pack("monthly_diff_l", monthly_diff_l),
        "cum_diff_l": _pack("cum_diff_l", cum_diff_l),
        "monthly_diff_pct": _pack("monthly_diff_pct", monthly_diff_pct),
        "cum_diff_pct": _pack("cum_diff_pct", cum_diff_pct),
    }

    # Weighted annual general metrics matching NOA 'כללי'
    tot_days = sum(days)
    tot_prod = sum(monthly_prod_l)
    avg_c_year = sum(avg_cows) / 12.0
    params["annual_quota_l"] = int(round(sum(monthly_quota)))
    params["annual_yield_per_cow_l"] = round(tot_prod / avg_c_year) if avg_c_year > 0 else 0
    params["planned_cull_pct"] = round(100.0 * sum(exit_cows) / avg_c_year) if avg_c_year > 0 else 0
    params["year_cum_excess_pct"] = cum_diff_pct[-1]
    params["heifer_months_to_calving"] = months_to_calv
    params["added_heifer_calvings_from_purchases"] = added_heifer_calvings
    params["spillover_heifer_calvings_next_year"] = spillover_heifer_calvings_next_year

    seasonal = compute_seasonal_summary(monthly_quota, monthly_mkt_l, params)
    alerts = build_policy_alerts(rebuilt, seasonal, params)

    return {
        "monthly_rows": rebuilt,
        "general_params": params,
        "seasonal_summary": seasonal,
        "alerts": alerts,
    }


def build_policy_alerts(
    monthly_rows: dict[str, Any],
    seasonal: dict[str, Any],
    params: dict[str, Any],
) -> list[dict[str, Any]]:
    """Generate clear Winter/Summer Dairy Board penalty & 60-agorot opportunity alerts."""
    alerts: list[dict[str, Any]] = []
    rows_by_key = {r["key"]: r for r in seasonal.get("rows") or []}
    adj = seasonal.get("adjusted") or {}
    fin = seasonal.get("financial") or {}
    yr = int(params.get("plan_year") or 2027)
    tier_a_pct_txt = f"{round(float(params.get('tier_a_pct', 0.04)) * 100, 1):g}%"

    w1 = rows_by_key.get("winter_1") or {}
    w2 = rows_by_key.get("winter_2") or {}
    summer = rows_by_key.get("summer") or {}

    # 1. Winter 2 (Nov-Dec) Tier-B 40% trap alert
    w2_diff = int(w2.get("diff_l") or 0)
    w2_tier_b = int(w2.get("tier_b_l") or 0)
    w2_pct = float(w2.get("diff_pct") or 0.0)
    if w2_tier_b > 0:
        alerts.append({
            "severity": "critical",
            "code": "WINTER2_TIER_B",
            "season": "חורף 2 (נוב'–דצמ')",
            "title": f"התראת חריגת חורף 2: +{w2_diff:,} ל' (+{w2_pct}%) — מתוכם {w2_tier_b:,} ל' במדרגת 40%",
            "detail": (
                f"נובמבר–דצמבר אינם משתתפים בהעברת מכסה לקיץ. חריגה מעל {tier_a_pct_txt} נופלת למקדמת 40% בלבד "
                f"(חיתוך מיידי של {fin.get('w2_separate_cut_nis', 0):,} ₪ בחישוב עונתי נפרד)."
            ),
            "nis_impact": -int(fin.get("w2_separate_cut_nis") or 0),
        })
    elif w2_diff > 0:
        alerts.append({
            "severity": "warning",
            "code": "WINTER2_TIER_A",
            "season": "חורף 2 (נוב'–דצמ')",
            "title": f"חורף 2 בחריגה א' (+{w2_diff:,} ל', +{w2_pct}%)",
            "detail": "עודף קל בחורף 2 מקבל 80% ממחיר המטרה (או מתקזז עם חוסר מחורף 1 בהתחשבנות סוף שנה).",
            "nis_impact": 0,
        })

    # 2. Winter 1 >15% extra -0.50 NIS surcharge
    w1_over15 = int(w1.get("over15_l") or 0)
    w1_diff = int(w1.get("diff_l") or 0)
    w1_pct = float(w1.get("diff_pct") or 0.0)
    if w1_over15 > 0:
        alerts.append({
            "severity": "critical",
            "code": "WINTER1_OVER15",
            "season": "חורף 1",
            "title": f"הפחתה נוספת של 50 אג' בחורף 1 ({w1_over15:,} ל' מעל 15%)",
            "detail": "בפברואר–אפריל כל ליטר מעל 15% חריגה סופג הפחתה נוספת של 0.50 ₪/ל' מתחת למקדמת ה-40% (נטו ~0.41 ₪/ל').",
            "nis_impact": -int(fin.get("winter_over15_cut_nis") or 0),
        })

    # 3. Winter 1 positive -> losing 60 agorot bonus + summer Tier-B offset
    summer_tier_b = int(adj.get("adj_summer_tier_b_l") or 0)
    transfer_l = int(adj.get("transfer_winter_to_summer_l") or 0)
    w1_cap_l = int(adj.get("w1_transfer_cap_l") or 0)
    spread = float(fin.get("marginal_shift_gain_per_l_nis") or 1.0534)
    if w1_diff >= 0 and int(summer.get("diff_l") or 0) > 0:
        potential_shift = min(w1_cap_l, int(summer.get("diff_l") or 0))
        potential_gain = round(potential_shift * spread)
        alerts.append({
            "severity": "warning",
            "code": "MISSED_60AG_BONUS",
            "season": "חורף 1 ← קיץ",
            "title": f"אין העברה לקיץ (חורף 1 בעודף +{w1_diff:,} ל') — הפסד פוטנציאלי של 60 אג'/ל'",
            "detail": (
                f"כל ליטר שיופחת מחורף 1 ויושלם בקיץ במקום חריג ב' שווה +{spread:.4f} ₪/ל' "
                f"(60 אג' מענק + הימנעות מקנס קיץ). תקרת העברה 30%: עד {w1_cap_l:,} ל' (פוטנציאל רווח כולל: ~{potential_gain:,} ₪)."
            ),
            "nis_impact": -potential_gain,
        })
    elif transfer_l > 0:
        rem_cap = int(adj.get("w1_transfer_remaining_cap_l") or 0)
        alerts.append({
            "severity": "ok",
            "code": "ACTIVE_60AG_BONUS",
            "season": "חורף 1 ← קיץ",
            "title": f"מועבר {transfer_l:,} ל' מחורף 1 לקיץ — מענק צפוי +{int(fin.get('summer_bonus_nis') or 0):,} ₪",
            "detail": (
                f"שיעור חוסר בחורף 1: {w1_pct}%. נותרו עוד {rem_cap:,} ל' עד תקרת ה-30% "
                f"(עוד ~{round(min(rem_cap, summer_tier_b) * spread):,} ₪ פוטנציאל אם מעבירים חלב מעודף קיץ)."
            ),
            "nis_impact": int(fin.get("summer_bonus_nis") or 0),
        })

    # 4. Summer Tier-B check
    if summer_tier_b > 0:
        alerts.append({
            "severity": "warning" if summer_tier_b > 60000 else "ok",
            "code": "SUMMER_TIER_B",
            "season": "קיץ (מאי–אוקטובר)",
            "title": f"עודף קיץ ב' לאחר קיזוז: {summer_tier_b:,} ל' בתעריף 80%",
            "detail": f"חריגה מעל {tier_a_pct_txt} בקיץ משולמת ב-80% (קיצוץ -{int(fin.get('summer_cut_b_nis') or 0):,} ₪ מתחת למטרה).",
            "nis_impact": -int(fin.get("summer_cut_b_nis") or 0),
        })

    return alerts


def _get_live_herd_insights(cur, farm_id: str, plan_year: int) -> dict[str, Any]:
    """Pull real-time herd state, expected calvings/dry-offs, and actionable cow recommendations."""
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
        SELECT c.animal_uuid::text AS animal_uuid,
               c.farm_tag,
               COALESCE(ls.group_name, c.current_group, '') AS group_name,
               COALESCE(ls.lactation, 0) AS lactation,
               ls.days_in_milk,
               ls.days_pregnant,
               ls.days_since_insem,
               COALESCE(ls.breeding_stopped, FALSE) AS breeding_stopped,
               ls.snap_date,
               COALESCE(c.last_daily_yield, 0)::float AS last_daily_yield
        FROM cattle_master_state c
        LEFT JOIN latest_snap ls ON ls.animal_uuid = c.animal_uuid
        WHERE c.herd_status = 'ACTIVE'
          AND NULLIF(TRIM(c.farm_tag), '') IS NOT NULL;
        """
    )
    cows = [dict(r) for r in cur.fetchall()]

    milking_cnt = 0
    dry_cnt = 0
    fatten_cnt = 0
    preg_heifers_cnt = 0
    calv_cows_m = [0] * 12
    calv_heifers_m = [0] * 12
    dry_offs_m = [0] * 12
    cull_candidates: list[dict[str, Any]] = []
    early_dry_candidates: list[dict[str, Any]] = []

    for r in cows:
        grp = str(r.get("group_name") or "").strip()
        lact = int(r.get("lactation") or 0)
        dp = r.get("days_pregnant")
        dim = r.get("days_in_milk")
        milk_kg = float(r.get("last_daily_yield") or 0.0)
        stop = bool(r.get("breeding_stopped"))
        snap_dt = r.get("snap_date") or dt.datetime.now(IL_TZ).date()
        is_milking_grp = ("חולב" in grp)
        is_fatten_grp = ("פיטום" in grp)
        is_dry_grp = ("יבש" in grp or "חנאל" in grp)

        if is_milking_grp:
            milking_cnt += 1
        elif is_fatten_grp:
            fatten_cnt += 1
        elif lact >= 1 and (is_dry_grp or not is_milking_grp):
            dry_cnt += 1
        elif lact == 0 and dp and int(dp) > 0:
            preg_heifers_cnt += 1

        if dp and int(dp) > 0 and snap_dt:
            due = snap_dt + dt.timedelta(days=280 - int(dp))
            if due.year == plan_year:
                if lact == 0:
                    calv_heifers_m[due.month - 1] += 1
                else:
                    calv_cows_m[due.month - 1] += 1
            if lact >= 1 and is_milking_grp:
                dry_due = due - dt.timedelta(days=60)
                if dry_due.year == plan_year:
                    dry_offs_m[dry_due.month - 1] += 1
                # Candidate for early dry-off (170..225 days pregnant)
                if 170 <= int(dp) <= 225 and milk_kg > 0:
                    days_early = max(1, 220 - int(dp))
                    est_shift_l = round((milk_kg / 1.032) * min(days_early, 30))
                    early_dry_candidates.append({
                        "farm_tag": r["farm_tag"],
                        "group_name": grp,
                        "lactation": lact,
                        "days_in_milk": dim,
                        "days_pregnant": int(dp),
                        "last_daily_yield_kg": round(milk_kg, 1),
                        "scheduled_dry_date": dry_due.isoformat(),
                        "est_shift_liters_30d": est_shift_l,
                    })

        if is_milking_grp and (stop or (milk_kg > 0 and milk_kg <= 24.0)):
            cull_candidates.append({
                "farm_tag": r["farm_tag"],
                "group_name": grp,
                "lactation": lact,
                "days_in_milk": dim,
                "days_pregnant": int(dp) if dp else 0,
                "breeding_stopped": stop,
                "last_daily_yield_kg": round(milk_kg, 1),
                "est_monthly_liters": round((milk_kg / 1.032) * 30.0) if milk_kg > 0 else 0,
            })

    cull_candidates.sort(key=lambda x: (0 if x["breeding_stopped"] else 1, x["last_daily_yield_kg"]))
    early_dry_candidates.sort(key=lambda x: (x["last_daily_yield_kg"], -x["days_pregnant"]))

    return {
        "counts": {
            "milking": milking_cnt,
            "dry": dry_cnt,
            "fatten": fatten_cnt,
            "pregnant_heifers": preg_heifers_cnt,
            "total_adult": milking_cnt + dry_cnt,
            "snap_date": cows[0]["snap_date"].isoformat() if cows and cows[0].get("snap_date") else None,
        },
        "expected_2027_months": {
            "calv_cows": calv_cows_m,
            "calv_heifers": calv_heifers_m,
            "dry_offs": dry_offs_m,
        },
        "recommendations": {
            "cull_candidates": cull_candidates[:20],
            "early_dry_candidates": early_dry_candidates[:20],
        },
    }


def _get_actuals_and_prior_yield(
    cur,
    farm_id: str,
    plan_year: int,
    improvement_pct: float = 5.0,
) -> dict[str, Any]:
    """Fetch Dairy Board saved actuals, live noa_daily_milk monthly proxy, and prior-year +5% curve."""
    cur.execute(
        """
        SELECT plan_month, marketed_liters, quota_liters, avg_price_nis, source, notes
        FROM dairy_board_marketing_actuals
        WHERE farm_id = %s AND plan_year = %s
        ORDER BY plan_month;
        """,
        (farm_id, plan_year),
    )
    saved_map: dict[int, dict[str, Any]] = {int(r["plan_month"]): dict(r) for r in cur.fetchall()}

    # noa_daily_milk monthly summary (milk_kg -> liters/1.032)
    cur.execute(
        """
        SELECT EXTRACT(MONTH FROM milk_date)::int AS mo,
               COUNT(DISTINCT milk_date) AS days_logged,
               ROUND(SUM(milk_kg)::numeric, 1) AS total_kg,
               ROUND(AVG(milk_kg)::numeric, 2) AS avg_kg_per_cow
        FROM noa_daily_milk
        WHERE milk_date >= %s::date AND milk_date < %s::date
        GROUP BY 1 ORDER BY 1;
        """,
        (f"{plan_year}-01-01", f"{plan_year + 1}-01-01"),
    )
    daily_milk_map: dict[int, dict[str, Any]] = {int(r["mo"]): dict(r) for r in cur.fetchall()}

    # Also read NOA plan from year-1 (e.g., 2026 for 2027) for actuals / yield comparison
    cur.execute(
        """
        SELECT monthly_rows
        FROM production_plans
        WHERE farm_id = %s AND plan_year = %s AND scenario_key = 'noa_latest'
        LIMIT 1;
        """,
        (farm_id, plan_year - 1),
    )
    prev_row = cur.fetchone()
    prev_yield_kg = [0.0] * 12
    prev_mkt_l = [0.0] * 12
    if prev_row and prev_row.get("monthly_rows"):
        pmr = prev_row["monthly_rows"]
        prev_yield_kg = _arr12(pmr, "yield_kg_milking")
        prev_mkt_l = _arr12(pmr, "monthly_mkt_l")

    mult = 1.0 + (improvement_pct / 100.0)
    improved_yield_kg = [round(v * mult, 2) if v > 0 else 0.0 for v in prev_yield_kg]

    months_actuals = []
    for m in range(1, 13):
        sv = saved_map.get(m)
        dm = daily_milk_map.get(m)
        est_l = int(round(float(dm["total_kg"]) / 1.032)) if dm and dm.get("total_kg") else None
        months_actuals.append({
            "month": m,
            "official_marketed_l": int(sv["marketed_liters"]) if sv else None,
            "official_quota_l": int(sv["quota_liters"]) if sv and sv.get("quota_liters") is not None else None,
            "official_source": sv["source"] if sv else None,
            "official_notes": sv["notes"] if sv else None,
            "daily_milk_est_l": est_l,
            "daily_milk_days": int(dm["days_logged"]) if dm else 0,
            "daily_milk_avg_kg": float(dm["avg_kg_per_cow"]) if dm and dm.get("avg_kg_per_cow") else None,
            "prior_year_yield_kg": prev_yield_kg[m - 1] or None,
            "prior_year_plus_pct_yield_kg": improved_yield_kg[m - 1] or None,
            "prior_year_mkt_l": int(round(prev_mkt_l[m - 1])) if prev_mkt_l[m - 1] else None,
        })

    return {
        "plan_year": plan_year,
        "improvement_pct": improvement_pct,
        "has_prior_year_plan": bool(prev_row),
        "improved_yield_kg_curve": improved_yield_kg,
        "months": months_actuals,
    }


@router.get("/bootstrap")
def production_plan_bootstrap(
    farm_id: str,
    request: Request,
    year: int | None = None,
    scenario: str = "noa_latest",
):
    require_farm_access(request, farm_id, allow_worker=False, allow_viewer=False)
    conn = resolve_farm_db_conn(farm_id)
    try:
        ensure_production_plan_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT DISTINCT plan_year
                FROM production_plans
                WHERE farm_id = %s
                ORDER BY plan_year DESC;
                """,
                (farm_id,),
            )
            years = [int(r["plan_year"]) for r in cur.fetchall()]
            if not years:
                return {
                    "ok": True,
                    "empty": True,
                    "years": [],
                    "selected_year": year or dt.datetime.now(IL_TZ).year,
                    "row_defs": NOA_ROW_DEFS,
                    "month_names": HEBREW_MONTHS,
                }

            sel_year = year if (year in years) else (2027 if 2027 in years else years[0])
            cur.execute(
                """
                SELECT scenario_key, scenario_label, source_file, report_date, updated_at
                FROM production_plans
                WHERE farm_id = %s AND plan_year = %s
                ORDER BY CASE WHEN scenario_key = 'noa_latest' THEN 0 ELSE 1 END, updated_at DESC;
                """,
                (farm_id, sel_year),
            )
            scenarios = [
                {
                    "scenario_key": r["scenario_key"],
                    "scenario_label": r["scenario_label"],
                    "source_file": r["source_file"],
                    "report_date": r["report_date"].isoformat() if r.get("report_date") else None,
                    "updated_at": r["updated_at"].isoformat() if r.get("updated_at") else None,
                }
                for r in cur.fetchall()
            ]
            sel_scen = scenario if any(s["scenario_key"] == scenario for s in scenarios) else scenarios[0]["scenario_key"]
            cur.execute(
                """
                SELECT monthly_rows, general_params, seasonal_summary, scenario_label, source_file, report_date, updated_at
                FROM production_plans
                WHERE farm_id = %s AND plan_year = %s AND scenario_key = %s
                LIMIT 1;
                """,
                (farm_id, sel_year, sel_scen),
            )
            plan_row = cur.fetchone()
            params = dict(plan_row["general_params"] or {})
            recomputed = recompute_production_plan(plan_row["monthly_rows"], params, sel_year)
            imp_pct = float(params.get("annual_yield_improvement_pct", 5.0))
            actuals = _get_actuals_and_prior_yield(cur, farm_id, sel_year, improvement_pct=imp_pct)
            live_herd = _get_live_herd_insights(cur, farm_id, sel_year)

        return {
            "ok": True,
            "empty": False,
            "farm_id": farm_id,
            "years": years,
            "selected_year": sel_year,
            "selected_scenario": sel_scen,
            "scenario_label": plan_row["scenario_label"],
            "source_file": plan_row["source_file"],
            "report_date": plan_row["report_date"].isoformat() if plan_row.get("report_date") else None,
            "updated_at": plan_row["updated_at"].isoformat() if plan_row.get("updated_at") else None,
            "scenarios": scenarios,
            "row_defs": NOA_ROW_DEFS,
            "month_names": HEBREW_MONTHS,
            "monthly_rows": recomputed["monthly_rows"],
            "general_params": recomputed["general_params"],
            "seasonal_summary": recomputed["seasonal_summary"],
            "alerts": recomputed["alerts"],
            "actuals": actuals,
            "live_herd": live_herd,
        }
    finally:
        conn.close()


class SimulateBody(BaseModel):
    plan_year: int = 2027
    monthly_rows: dict[str, Any]
    general_params: dict[str, Any] = {}


@router.post("/simulate")
def simulate_production_plan(farm_id: str, body: SimulateBody, request: Request):
    require_farm_access(request, farm_id, allow_worker=False, allow_viewer=False)
    recomputed = recompute_production_plan(body.monthly_rows, body.general_params, body.plan_year)
    return {"ok": True, **recomputed}


class SaveScenarioBody(BaseModel):
    plan_year: int
    scenario_key: str
    scenario_label: str
    monthly_rows: dict[str, Any]
    general_params: dict[str, Any] = {}


@router.post("/scenarios")
def save_production_plan_scenario(farm_id: str, body: SaveScenarioBody, request: Request):
    require_farm_access(request, farm_id, allow_worker=False, allow_viewer=False)
    key = "".join(c for c in body.scenario_key.strip() if c.isalnum() or c in ("_", "-"))[:40]
    if not key or key == "noa_latest":
        raise HTTPException(status_code=400, detail="נא לבחור שם מזהה לסימולציה (לא noa_latest)")
    recomputed = recompute_production_plan(body.monthly_rows, body.general_params, body.plan_year)
    conn = resolve_farm_db_conn(farm_id)
    try:
        parsed = {
            "plan_year": body.plan_year,
            "source_file": "BakAI Simulator",
            "report_date": dt.datetime.now(IL_TZ).date().isoformat(),
            "file_hash": f"sim:{farm_id}:{body.plan_year}:{key}",
            "monthly_rows": recomputed["monthly_rows"],
            "general_params": recomputed["general_params"],
        }
        saved = upsert_production_plan(
            conn,
            farm_id,
            parsed,
            scenario_key=key,
            scenario_label=body.scenario_label.strip() or key,
        )
        return {"ok": True, "saved": saved, **recomputed}
    finally:
        conn.close()


@router.delete("/scenarios/{scenario_key}")
def delete_production_plan_scenario(farm_id: str, scenario_key: str, year: int, request: Request):
    require_farm_access(request, farm_id, allow_worker=False, allow_viewer=False)
    if scenario_key == "noa_latest":
        raise HTTPException(status_code=400, detail="לא ניתן למחוק את תוכנית נעה המקורית")
    conn = resolve_farm_db_conn(farm_id)
    try:
        ensure_production_plan_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM production_plans WHERE farm_id = %s AND plan_year = %s AND scenario_key = %s;",
                (farm_id, year, scenario_key),
            )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


class ActualMonthItem(BaseModel):
    month: int
    marketed_liters: int
    quota_liters: int | None = None
    avg_price_nis: float | None = None
    source: str = "dairy_board"
    notes: str | None = None


class ActualsSaveBody(BaseModel):
    plan_year: int
    items: list[ActualMonthItem]


@router.post("/actuals")
def save_dairy_board_actuals(farm_id: str, body: ActualsSaveBody, request: Request):
    user = require_farm_access(request, farm_id, allow_worker=False, allow_viewer=False)
    conn = resolve_farm_db_conn(farm_id)
    try:
        ensure_production_plan_schema(conn)
        with conn.cursor() as cur:
            for item in body.items:
                if not (1 <= item.month <= 12):
                    continue
                cur.execute(
                    """
                    INSERT INTO dairy_board_marketing_actuals (
                        farm_id, plan_year, plan_month, marketed_liters, quota_liters, avg_price_nis, source, notes, updated_by, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
                    ON CONFLICT (farm_id, plan_year, plan_month) DO UPDATE SET
                        marketed_liters = EXCLUDED.marketed_liters,
                        quota_liters = EXCLUDED.quota_liters,
                        avg_price_nis = EXCLUDED.avg_price_nis,
                        source = EXCLUDED.source,
                        notes = EXCLUDED.notes,
                        updated_by = EXCLUDED.updated_by,
                        updated_at = NOW();
                    """,
                    (
                        farm_id,
                        body.plan_year,
                        item.month,
                        int(item.marketed_liters),
                        int(item.quota_liters) if item.quota_liters is not None else None,
                        item.avg_price_nis,
                        (item.source or "dairy_board")[:32],
                        item.notes,
                        user.get("label") or user.get("role"),
                    ),
                )
        conn.commit()
        return {"ok": True, "saved": len(body.items)}
    finally:
        conn.close()


@router.post("/upload-xlsx")
async def upload_production_plan_xlsx(farm_id: str, request: Request, file: UploadFile = File(...)):
    require_farm_access(request, farm_id, allow_worker=False, allow_viewer=False)
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="קובץ ריק")
    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tf:
        tf.write(raw)
        tmp_path = Path(tf.name)
    try:
        parsed = parse_noa_production_plan_xlsx(tmp_path)
        conn = resolve_farm_db_conn(farm_id)
        try:
            saved = upsert_production_plan(conn, farm_id, parsed, scenario_key="noa_latest")
        finally:
            conn.close()
        return {"ok": True, "plan_year": parsed["plan_year"], "saved": saved}
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass


@router.post("/sync-now")
def trigger_production_plan_sync(farm_id: str, request: Request, years: str | None = None):
    """Queue a remote robot job for Bakai2_ProductionPlan.ps1 on the farm PC."""
    require_farm_access(request, farm_id, allow_worker=False, allow_viewer=False)
    cur_yr = dt.datetime.now(IL_TZ).year
    yr_arg = (years or f"{cur_yr - 1},{cur_yr},{cur_yr + 1}").strip()
    from backend.main import _get_robot_db
    conn = _get_robot_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO robot_jobs (farm_id, script_name, script_content, status)
                VALUES (%s, %s, %s, 'pending')
                RETURNING id;
                """,
                (
                    farm_id,
                    "Bakai2_ProductionPlan.ps1",
                    f"& 'C:\\Users\\SagiGurfinkel\\BakAI-II\\edge_agent\\robot_runner\\Bakai2_ProductionPlan.ps1' -Years '{yr_arg}'",
                ),
            )
            job_id = cur.fetchone()[0]
        conn.commit()
        return {"ok": True, "job_id": job_id, "years": yr_arg}
    finally:
        conn.close()
