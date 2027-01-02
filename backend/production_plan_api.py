"""BakAI-II Production Plan & Dairy Quota Simulator API (/api/farms/{farm_id}/production-plan/*).

Implements NOA's monthly & seasonal herd-to-milk Production Plan math with:
- Multi-year continuity (2025 -> 2026 -> 2027 -> 2028): Dec ending herd & late-year heifer purchases
  flow seamlessly into Jan 1 of the next year, including rolling back 2026 to real historical truth.
- Calculated calvings & dry-offs from real pregnancies: every conceived cow/heifer calves
  9 months (+280d option) after her conception insemination date, plus bought pregnant heifers (180d -> +3m).
- Annual quota input with automatic monthly Dairy Board legal distribution (halavi.org.il).
- Israel Dairy Board 2025-2027 Winter/Summer over-quota penalties, 60 agorot summer incentive,
  live herd reality overlay, +5% YoY yield improvement, and cow-level culling/dry-off recommendations.
"""
from __future__ import annotations

import calendar
import datetime as dt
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
    allocate_annual_quota_by_law,
    compute_seasonal_summary,
    ensure_production_plan_schema,
    get_dairy_board_monthly_key,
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
    return [float(raw[i]) if i < len(raw) and raw[i] is not None else 0.0 for i in range(12)]


def _add_months(src_date: dt.date, months: int) -> dt.date:
    y = src_date.year + (src_date.month - 1 + months) // 12
    m = (src_date.month - 1 + months) % 12 + 1
    max_d = calendar.monthrange(y, m)[1]
    return dt.date(y, m, min(src_date.day, max_d))


def _query_herd_biology_and_reality(
    cur,
    farm_id: str,
    target_years: list[int],
) -> dict[str, Any]:
    """Build exact pregnancy-based calvings (+9m from insem_date), pre-calving dry-offs,
    and historical actual events (CALVING, DRY_OFF, adult EXIT, daily milk kg) across years.
    """
    today = dt.datetime.now(IL_TZ).date()

    # 1. Active cows + latest HERD_SNAPSHOT + conception INSEM date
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
        ),
        latest_insem AS (
            SELECT DISTINCT ON (animal_uuid)
                animal_uuid,
                event_date::date AS insem_date
            FROM events_ledger
            WHERE event_category = 'INSEM'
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
               li.insem_date,
               COALESCE(c.last_daily_yield, 0)::float AS last_daily_yield
        FROM cattle_master_state c
        LEFT JOIN latest_snap ls ON ls.animal_uuid = c.animal_uuid
        LEFT JOIN latest_insem li ON li.animal_uuid = c.animal_uuid
        WHERE c.herd_status = 'ACTIVE'
          AND NULLIF(TRIM(c.farm_tag), '') IS NOT NULL;
        """
    )
    active_cows = [dict(r) for r in cur.fetchall()]

    milking_cnt = 0
    dry_cnt = 0
    fatten_cnt = 0
    preg_heifers_cnt = 0
    cull_candidates: list[dict[str, Any]] = []
    early_dry_candidates: list[dict[str, Any]] = []

    # Per-year pregnancy maps (both '9m' and '280d')
    preg_by_year: dict[int, dict[str, Any]] = {}
    for yr in target_years:
        preg_by_year[yr] = {
            "cow_9m": [0] * 12,
            "heif_9m": [0] * 12,
            "dry_9m": [0] * 12,
            "cow_280d": [0] * 12,
            "heif_280d": [0] * 12,
            "dry_280d": [0] * 12,
            "pending_cow_9m": [0.0] * 12,
            "pending_heif_9m": [0.0] * 12,
            "details": [[] for _ in range(12)],
        }

    for r in active_cows:
        grp = str(r.get("group_name") or "").strip()
        lact = int(r.get("lactation") or 0)
        dp = r.get("days_pregnant")
        dsi = r.get("days_since_insem")
        dim = r.get("days_in_milk")
        milk_kg = float(r.get("last_daily_yield") or 0.0)
        stop = bool(r.get("breeding_stopped"))
        snap_dt = r.get("snap_date") or today
        insem_dt = r.get("insem_date")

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

        # Confirmed pregnancy -> conception insemination date -> +9 months (and +280d)
        if dp and int(dp) > 0:
            conc_dt = insem_dt or (snap_dt - dt.timedelta(days=int(dp)))
            due_9m = _add_months(conc_dt, 9)
            due_280 = conc_dt + dt.timedelta(days=280)
            dry_9m = due_9m - dt.timedelta(days=60)
            dry_280 = due_280 - dt.timedelta(days=60)

            kind = "heifer" if lact == 0 else "cow"
            if due_9m.year in preg_by_year:
                yb = preg_by_year[due_9m.year]
                mi = due_9m.month - 1
                yb["heif_9m" if kind == "heifer" else "cow_9m"][mi] += 1
                yb["details"][mi].append({
                    "farm_tag": r["farm_tag"],
                    "kind": kind,
                    "group_name": grp,
                    "lactation": lact,
                    "insem_date": conc_dt.isoformat(),
                    "due_date": due_9m.isoformat(),
                    "due_date_280d": due_280.isoformat(),
                    "days_pregnant": int(dp),
                    "source": "confirmed_preg",
                })
            if due_280.year in preg_by_year:
                yb2 = preg_by_year[due_280.year]
                yb2["heif_280d" if kind == "heifer" else "cow_280d"][due_280.month - 1] += 1

            if kind == "cow":
                if dry_9m.year in preg_by_year and is_milking_grp:
                    preg_by_year[dry_9m.year]["dry_9m"][dry_9m.month - 1] += 1
                if dry_280.year in preg_by_year and is_milking_grp:
                    preg_by_year[dry_280.year]["dry_280d"][dry_280.month - 1] += 1

                if is_milking_grp and 170 <= int(dp) <= 225 and milk_kg > 0:
                    days_early = max(1, 220 - int(dp))
                    early_dry_candidates.append({
                        "farm_tag": r["farm_tag"],
                        "group_name": grp,
                        "lactation": lact,
                        "days_in_milk": dim,
                        "days_pregnant": int(dp),
                        "last_daily_yield_kg": round(milk_kg, 1),
                        "scheduled_dry_date": dry_9m.isoformat(),
                        "est_shift_liters_30d": round((milk_kg / 1.032) * min(days_early, 30)),
                    })

        # Pending recent inseminations (1..65d since insem, not confirmed pregnant yet)
        elif dsi is not None and 1 <= int(dsi) <= 65 and not stop:
            conc_dt = insem_dt or (snap_dt - dt.timedelta(days=int(dsi)))
            due_9m = _add_months(conc_dt, 9)
            if due_9m.year in preg_by_year:
                yb = preg_by_year[due_9m.year]
                mi = due_9m.month - 1
                k = "pending_heif_9m" if lact == 0 else "pending_cow_9m"
                yb[k][mi] += 1.0
                yb["details"][mi].append({
                    "farm_tag": r["farm_tag"],
                    "kind": "heifer" if lact == 0 else "cow",
                    "group_name": grp,
                    "lactation": lact,
                    "insem_date": conc_dt.isoformat(),
                    "due_date": due_9m.isoformat(),
                    "days_pregnant": 0,
                    "days_since_insem": int(dsi),
                    "source": "pending_insem",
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

    # 2. Historical monthly events (CALVING, DRY_OFF, adult EXIT) from v_canonical_events
    min_yr = min(target_years) if target_years else 2025
    max_yr = max(target_years) if target_years else 2028
    hist_by_year: dict[int, dict[str, list[int]]] = {
        yr: {
            "calv_cows": [0] * 12,
            "calv_heifers": [0] * 12,
            "dry_offs": [0] * 12,
            "exit_cows": [0] * 12,
        }
        for yr in target_years
    }
    cur.execute(
        """
        SELECT EXTRACT(YEAR FROM event_date)::int AS yr,
               EXTRACT(MONTH FROM event_date)::int AS mo,
               CASE WHEN COALESCE(NULLIF(payload->'fields'->>'מס המל.', ''), '1')::int >= 2 THEN 'cow' ELSE 'heifer' END AS kind,
               COUNT(DISTINCT animal_uuid) AS cnt
        FROM v_canonical_events
        WHERE event_category = 'CALVING'
          AND event_date >= %s::date AND event_date < %s::date
        GROUP BY 1, 2, 3;
        """,
        (f"{min_yr}-01-01", f"{max_yr + 1}-01-01"),
    )
    for r in cur.fetchall():
        yr = int(r["yr"])
        if yr in hist_by_year:
            k = "calv_cows" if r["kind"] == "cow" else "calv_heifers"
            hist_by_year[yr][k][int(r["mo"]) - 1] = int(r["cnt"])

    cur.execute(
        """
        SELECT EXTRACT(YEAR FROM event_date)::int AS yr,
               EXTRACT(MONTH FROM event_date)::int AS mo,
               COUNT(DISTINCT animal_uuid) AS cnt
        FROM v_canonical_events
        WHERE event_category = 'DRY_OFF'
          AND event_date >= %s::date AND event_date < %s::date
        GROUP BY 1, 2;
        """,
        (f"{min_yr}-01-01", f"{max_yr + 1}-01-01"),
    )
    for r in cur.fetchall():
        yr = int(r["yr"])
        if yr in hist_by_year:
            hist_by_year[yr]["dry_offs"][int(r["mo"]) - 1] = int(r["cnt"])

    cur.execute(
        """
        SELECT EXTRACT(YEAR FROM event_date)::int AS yr,
               EXTRACT(MONTH FROM event_date)::int AS mo,
               COUNT(DISTINCT animal_uuid) AS cnt
        FROM v_canonical_events
        WHERE event_category = 'EXIT'
          AND event_date >= %s::date AND event_date < %s::date
          AND COALESCE(NULLIF(payload->'fields'->>'תח', ''), '0')::int >= 1
        GROUP BY 1, 2;
        """,
        (f"{min_yr}-01-01", f"{max_yr + 1}-01-01"),
    )
    for r in cur.fetchall():
        yr = int(r["yr"])
        if yr in hist_by_year:
            hist_by_year[yr]["exit_cows"][int(r["mo"]) - 1] = int(r["cnt"])

    # 3. Historical monthly daily milk yield from noa_daily_milk
    cur.execute(
        """
        SELECT EXTRACT(YEAR FROM milk_date)::int AS yr,
               EXTRACT(MONTH FROM milk_date)::int AS mo,
               COUNT(DISTINCT milk_date) AS days_logged,
               ROUND(AVG(milk_kg)::numeric, 2)::float AS avg_kg,
               ROUND(SUM(milk_kg)::numeric, 1)::float AS sum_kg
        FROM noa_daily_milk
        WHERE milk_date >= %s::date AND milk_date < %s::date
        GROUP BY 1, 2 ORDER BY 1, 2;
        """,
        (f"{min_yr}-01-01", f"{max_yr + 1}-01-01"),
    )
    daily_milk_by_year: dict[int, dict[int, dict[str, Any]]] = {yr: {} for yr in target_years}
    for r in cur.fetchall():
        yr = int(r["yr"])
        if yr in daily_milk_by_year:
            daily_milk_by_year[yr][int(r["mo"])] = dict(r)

    return {
        "today": today.isoformat(),
        "counts": {
            "milking": milking_cnt,
            "dry": dry_cnt,
            "fatten": fatten_cnt,
            "pregnant_heifers": preg_heifers_cnt,
            "total_adult": milking_cnt + dry_cnt,
            "snap_date": active_cows[0]["snap_date"].isoformat() if active_cows and active_cows[0].get("snap_date") else today.isoformat(),
        },
        "preg_by_year": preg_by_year,
        "hist_by_year": hist_by_year,
        "daily_milk_by_year": daily_milk_by_year,
        "recommendations": {
            "cull_candidates": cull_candidates[:20],
            "early_dry_candidates": early_dry_candidates[:20],
        },
    }


def _build_default_future_year(prev_plan_rows: dict[str, Any], prev_params: dict[str, Any], target_year: int) -> dict[str, Any]:
    """Synthesize a future planning year (e.g. 2028) chained from the prior year + +5% YoY improvement."""
    imp_mult = 1.0 + float(prev_params.get("annual_yield_improvement_pct", 5.0)) / 100.0
    prev_yk = _arr12(prev_plan_rows, "yield_kg_milking")
    new_yk = [round(v * imp_mult, 2) if v > 0 else 33.0 for v in prev_yk]
    prev_quota = float(prev_params.get("annual_quota_l") or sum(_arr12(prev_plan_rows, "monthly_quota_l")))
    alloc_q = allocate_annual_quota_by_law(prev_quota, target_year)
    m_rows = {
        "milking_start": {"months": [0.0] * 12},
        "cows_start": {"months": [0.0] * 12},
        "cows_end": {"months": [0.0] * 12},
        "dry_start": {"months": [0.0] * 12},
        "calv_cows": {"months": [0.0] * 12},
        "calv_heifers": {"months": [0.0] * 12},
        "buy_heifers": {"months": [0.0] * 12},
        "buy_cows": {"months": [0.0] * 12},
        "dry_offs": {"months": [0.0] * 12},
        "exit_heifers": {"months": [0.0] * 12},
        "exit_cows": {"months": [3.0] * 12},
        "fatten_out": {"months": [0.0] * 12},
        "to_fatten": {"months": [0.0] * 12},
        "avg_heifers": {"months": [0.0] * 12},
        "yield_kg_milking": {"months": new_yk},
        "internal_l": {"months": [0.0] * 12},
        "monthly_quota_l": {"months": alloc_q},
    }
    gp = {
        **prev_params,
        "plan_year": target_year,
        "annual_quota_l": int(round(prev_quota)),
        "quota_auto_mode": True,
        "quota_monthly_weights_pct": get_dairy_board_monthly_key(target_year),
        "tier_a_pct": DEFAULT_TIER_A_BY_YEAR.get(target_year, 0.04),
        "cal_m_step_adj": [0.0] * 12,
        "cal_d_step_adj": [0.0] * 12,
        "cal_avg_m_adj": [0.0] * 12,
        "exclude_january_2027": True,
        "calvings_auto_from_preg": True,
        "apply_heifer_purchase_calving": True,
        "noa_anchor_milking_start": None,
        "noa_anchor_dry_start": None,
        "noa_baseline_dec_milking": None,
        "noa_baseline_dec_dry": None,
    }
    return {"monthly_rows": m_rows, "general_params": gp, "scenario_label": f"תחזית אוטומטית {target_year}"}


def recompute_production_plan(
    monthly_rows: dict[str, Any],
    general_params: dict[str, Any],
    plan_year: int | None = None,
    biology_for_year: dict[str, Any] | None = None,
    carryover_from_prev: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Deterministically recompute NOA grid + pregnancy calvings + quota law allocation + financials."""
    yr = int(plan_year or general_params.get("plan_year") or 2027)
    days = _days_in_months(yr)
    params = dict(general_params or {})
    params["plan_year"] = yr
    density = float(params.get("milk_density") or 1.032)
    preg_days = int(params.get("heifer_purchase_preg_days") or 180)
    apply_heifer_buy = bool(params.get("apply_heifer_purchase_calving", True))
    calvings_from_preg = bool(params.get("calvings_auto_from_preg", True))
    gest_mode = str(params.get("gestation_mode") or "9m")
    include_pending = bool(params.get("include_pending_insems", True))
    pending_cr = float(params.get("pending_conception_rate_pct", 40.0)) / 100.0
    quota_auto = bool(params.get("quota_auto_mode", True))
    months_to_calv = max(1, min(9, int(round(max(280 - preg_days, 15) / 30.4))))

    today = dt.datetime.now(IL_TZ).date()

    # Editable inputs (#7, #8, #10, #11, #12, #13, #18, #25, and optional manual #27)
    buy_heifers = _arr12(monthly_rows, "buy_heifers")
    buy_cows = _arr12(monthly_rows, "buy_cows")
    exit_heifers = _arr12(monthly_rows, "exit_heifers")
    exit_cows = _arr12(monthly_rows, "exit_cows")
    fatten_out = _arr12(monthly_rows, "fatten_out")
    to_fatten = _arr12(monthly_rows, "to_fatten")
    yield_kg = _arr12(monthly_rows, "yield_kg_milking")
    internal_l = _arr12(monthly_rows, "internal_l")

    # Quota allocation from annual_quota_l under Israel Dairy Board monthly distribution rules
    if quota_auto and params.get("annual_quota_l") is not None:
        annual_q_in = float(params.get("annual_quota_l") or 0)
        weights = params.get("quota_monthly_weights_pct") or get_dairy_board_monthly_key(yr)
        monthly_quota = allocate_annual_quota_by_law(annual_q_in, yr, weights)
    else:
        monthly_quota = _arr12(monthly_rows, "monthly_quota_l")
        params["annual_quota_l"] = int(round(sum(monthly_quota)))

    # Simulation adjustment deltas (applied cleanly via "סמלץ" without turning #9/#11 back into raw inputs)
    sim_dry_delta = params.get("sim_dry_delta") or [0.0] * 12

    # Calculated calvings (#5, #6) & dry-offs (#9) from pregnancy data (+ elapsed actuals)
    prev_added_heif = params.get("added_heifer_calvings_from_purchases") or [0.0] * 12
    calv_cows_stored = _arr12(monthly_rows, "calv_cows")
    calv_heifers_stored = _arr12(monthly_rows, "calv_heifers")
    dry_offs_stored = _arr12(monthly_rows, "dry_offs")

    calv_cows = list(calv_cows_stored)
    calv_heifers_base = [
        max(0.0, calv_heifers_stored[i] - float(prev_added_heif[i] if i < len(prev_added_heif) else 0.0))
        for i in range(12)
    ]
    dry_offs = list(dry_offs_stored)

    calving_details: list[list[dict[str, Any]]] = [[] for _ in range(12)]
    preg_source_tags = ["stored"] * 12

    if calvings_from_preg and biology_for_year:
        preg_y = biology_for_year.get("preg") or {}
        hist_y = biology_for_year.get("hist") or {}
        details_y = preg_y.get("details") or [[] for _ in range(12)]
        cow_key = "cow_280d" if gest_mode == "280d" else "cow_9m"
        heif_key = "heif_280d" if gest_mode == "280d" else "heif_9m"
        dry_key = "dry_280d" if gest_mode == "280d" else "dry_9m"
        pend_c = preg_y.get("pending_cow_9m") or [0.0] * 12
        pend_h = preg_y.get("pending_heif_9m") or [0.0] * 12

        for m in range(12):
            m_num = m + 1
            calving_details[m] = list(details_y[m]) if m < len(details_y) else []
            is_past_yr = (yr < today.year) or (yr == today.year and m_num < today.month)
            if is_past_yr:
                # For elapsed months, use historical canonical counts only when explicitly requested (excluding to_fatten from dry_offs)
                hc = (hist_y.get("calv_cows") or [0] * 12)[m]
                hh = (hist_y.get("calv_heifers") or [0] * 12)[m]
                hd = (hist_y.get("dry_offs") or [0] * 12)[m]
                tf_m = int(round(to_fatten[m]))
                if hc + hh > 0 and params.get("use_db_history_counts"):
                    calv_cows[m] = float(hc)
                    calv_heifers_base[m] = float(hh)
                    dry_offs[m] = float(max(0, hd - tf_m))
                    preg_source_tags[m] = "db_history"
                else:
                    preg_source_tags[m] = "noa_actual"
            else:
                conf_c = float((preg_y.get(cow_key) or [0] * 12)[m])
                conf_h = float((preg_y.get(heif_key) or [0] * 12)[m])
                est_pc = round(float(pend_c[m]) * pending_cr) if include_pending else 0
                est_ph = round(float(pend_h[m]) * pending_cr) if include_pending else 0

                # Months strictly beyond ~9 months from today have zero inseminations yet -> keep open-herd forecast if present & requested
                months_ahead = (yr - today.year) * 12 + (m_num - today.month)
                if months_ahead >= 9 and conf_c == 0 and est_pc == 0:
                    # Preserve open breeding expectation from baseline if available
                    preg_source_tags[m] = "open_forecast"
                    # dry_offs for open forecast months still derive from #5 2 months ahead if empty
                else:
                    calv_cows[m] = conf_c + float(est_pc)
                    calv_heifers_base[m] = conf_h + float(est_ph)
                    dry_offs[m] = float((preg_y.get(dry_key) or [0] * 12)[m]) + float(sim_dry_delta[m] if m < len(sim_dry_delta) else 0.0)
                    preg_source_tags[m] = "pregnancies_plus_9m"

        # Add pending dry-offs ~2 months before calv_cows for cows whose dry-off shifts inside future months
        for m in range(12):
            if preg_source_tags[m] == "pregnancies_plus_9m" and dry_offs[m] == 0 and (m + 2) < 12:
                if calv_cows[m + 2] > 0:
                    dry_offs[m] = float(calv_cows[m + 2]) + float(sim_dry_delta[m] if m < len(sim_dry_delta) else 0.0)

    # Apply bought pregnant heifers (#7 -> #6 at 180 preg-days -> +months_to_calv, + cross-year carryover!)
    calv_heifers = list(calv_heifers_base)
    added_heifer_calvings = [0.0] * 12
    spillover_next_year = [0.0] * 12

    if carryover_from_prev and carryover_from_prev.get("spillover_heifer_calvings"):
        co = carryover_from_prev["spillover_heifer_calvings"]
        for m in range(12):
            qty = float(co[m] if m < len(co) else 0.0)
            if qty > 0:
                calv_heifers[m] += qty
                added_heifer_calvings[m] += qty
                calving_details[m].append({
                    "farm_tag": f"רכש שנה קודמת ({int(qty)})",
                    "kind": "heifer",
                    "group_name": "עגלות רכש",
                    "lactation": 0,
                    "insem_date": f"{yr - 1} ({preg_days}d)",
                    "due_date": f"{yr}-{str(m + 1).zfill(2)}",
                    "days_pregnant": preg_days,
                    "source": "purchased_carryover",
                })

    if apply_heifer_buy and yr >= today.year:
        for m in range(12):
            if yr == today.year and (m + 1) < today.month:
                continue
            qty = buy_heifers[m]
            if qty > 0:
                target_m = m + months_to_calv
                if target_m < 12:
                    calv_heifers[target_m] += qty
                    added_heifer_calvings[target_m] += qty
                    calving_details[target_m].append({
                        "farm_tag": f"רכש {HEBREW_MONTHS[m]} ({int(qty)})",
                        "kind": "heifer",
                        "group_name": "קניית עגלות הרות",
                        "lactation": 0,
                        "insem_date": f"{HEBREW_MONTHS[m]} ({preg_days} י׳ הריון)",
                        "due_date": f"{yr}-{str(target_m + 1).zfill(2)}",
                        "days_pregnant": preg_days,
                        "source": "purchased_heifer",
                    })
                else:
                    nxt_m = target_m - 12
                    if 0 <= nxt_m < 12:
                        spillover_next_year[nxt_m] += qty

    # Initial herd state (from previous year ending state if chained, else params/row start)
    if carryover_from_prev and carryover_from_prev.get("milking_end") is not None:
        m_start_0 = float(carryover_from_prev["milking_end"])
        d_start_0 = float(carryover_from_prev["dry_end"])
        h_start_0 = float(carryover_from_prev.get("heifers_end") or 0.0)
        chained_from_prev = True
    else:
        m_start_0 = float(params.get("initial_milking_start") if params.get("initial_milking_start") is not None else _arr12(monthly_rows, "milking_start")[0])
        d_start_0 = float(params.get("initial_dry_start") if params.get("initial_dry_start") is not None else _arr12(monthly_rows, "dry_start")[0])
        h_start_0 = float(params.get("initial_heifers_start") if params.get("initial_heifers_start") is not None else _arr12(monthly_rows, "avg_heifers")[0])
        chained_from_prev = False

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

    base_avg_heifers = _arr12(monthly_rows, "avg_heifers")
    base_buy_heifers = _arr12(monthly_rows, "buy_heifers")
    # Keep NOA calibration on completed past years unless user loads raw DB event counts
    use_cal = (not params.get("use_db_history_counts"))
    is_past_completed_year = yr < today.year
    apply_step_cal = use_cal and (is_past_completed_year or (not chained_from_prev and not calvings_from_preg))
    m_step_adj = (params.get("cal_m_step_adj") or [0.0] * 12) if apply_step_cal else [0.0] * 12
    d_step_adj = (params.get("cal_d_step_adj") or [0.0] * 12) if apply_step_cal else [0.0] * 12
    avg_m_adj = (params.get("cal_avg_m_adj") or [0.0] * 12) if (use_cal and is_past_completed_year) else [0.0] * 12

    for m in range(12):
        milking_start[m] = round(m_cur, 1)
        dry_start[m] = round(d_cur, 1)
        cows_start[m] = round(m_cur + d_cur, 1)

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
        if any(base_avg_heifers) and not apply_heifer_buy and buy_heifers[m] == base_buy_heifers[m] and not chained_from_prev:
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

    tot_prod = sum(monthly_prod_l)
    avg_c_year = sum(avg_cows) / 12.0
    params["annual_quota_l"] = int(round(sum(monthly_quota)))
    params["quota_auto_mode"] = quota_auto
    params["calvings_auto_from_preg"] = calvings_from_preg
    params["gestation_mode"] = gest_mode
    params["apply_heifer_purchase_calving"] = apply_heifer_buy
    params["annual_yield_per_cow_l"] = round(tot_prod / avg_c_year) if avg_c_year > 0 else 0
    params["planned_cull_pct"] = round(100.0 * sum(exit_cows) / avg_c_year) if avg_c_year > 0 else 0
    params["year_cum_excess_pct"] = cum_diff_pct[-1]
    params["heifer_months_to_calving"] = months_to_calv
    params["added_heifer_calvings_from_purchases"] = added_heifer_calvings
    params["spillover_heifer_calvings_next_year"] = round(sum(spillover_next_year), 1)
    params["chained_from_prev"] = chained_from_prev
    params["initial_milking_start"] = round(m_start_0, 1)
    params["initial_dry_start"] = round(d_start_0, 1)
    params["initial_heifers_start"] = round(h_start_0, 1)

    seasonal = compute_seasonal_summary(monthly_quota, monthly_mkt_l, params)
    alerts = build_policy_alerts(rebuilt, seasonal, params)

    ending_state = {
        "year": yr,
        "milking_end": round(m_cur, 1),
        "dry_end": round(d_cur, 1),
        "cows_end": round(m_cur + d_cur, 1),
        "heifers_end": round(h_cur, 1),
        "spillover_heifer_calvings": spillover_next_year,
    }

    return {
        "monthly_rows": rebuilt,
        "general_params": params,
        "seasonal_summary": seasonal,
        "alerts": alerts,
        "ending_state": ending_state,
        "calving_details": calving_details,
        "preg_source_tags": preg_source_tags,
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
    tier_a_pct_txt = f"{round(float(params.get('tier_a_pct', 0.04)) * 100, 1):g}%"

    w1 = rows_by_key.get("winter_1") or {}
    w2 = rows_by_key.get("winter_2") or {}
    summer = rows_by_key.get("summer") or {}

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


def _apply_db_reality_to_year(
    monthly_rows: dict[str, Any],
    general_params: dict[str, Any],
    plan_year: int,
    biology: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Overlay true DB daily milk yields (noa_daily_milk) & missing herd events onto a past year (e.g. 2026)."""
    mr = {k: dict(v) for k, v in monthly_rows.items()}
    gp = dict(general_params)
    hist = (biology.get("hist_by_year") or {}).get(plan_year) or {}
    dm_map = (biology.get("daily_milk_by_year") or {}).get(plan_year) or {}

    # Fill event counts from v_canonical_events only if baseline NOA events are absent; preserve exact NOA audited totals otherwise
    if hist:
        to_fat = _arr12(mr, "to_fatten")
        for k in ("calv_cows", "calv_heifers", "exit_cows"):
            if sum(_arr12(mr, k)) == 0 and sum(hist.get(k) or []) > 0:
                mr[k] = {"months": [float(x) for x in hist[k]]}
        if sum(_arr12(mr, "dry_offs")) == 0 and sum(hist.get("dry_offs") or []) > 0:
            mr["dry_offs"] = {
                "months": [float(max(0, hist["dry_offs"][i] - int(round(to_fat[i])))) for i in range(12)]
            }
    if dm_map:
        cur_yk = list(_arr12(mr, "yield_kg_milking"))
        for mo, dm in dm_map.items():
            if int(dm.get("days_logged") or 0) >= 15 and dm.get("avg_kg"):
                cur_yk[mo - 1] = float(dm["avg_kg"])
        mr["yield_kg_milking"] = {"months": cur_yk}

    gp["use_db_history_counts"] = False
    return mr, gp


def _get_actuals_and_prior_yield(
    cur,
    farm_id: str,
    plan_year: int,
    improvement_pct: float = 5.0,
) -> dict[str, Any]:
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


def _recompute_multi_year_chain(
    plans_by_year: dict[int, dict[str, Any]],
    biology: dict[str, Any],
    chain_years: bool = True,
    override_params_selected: tuple[int, dict[str, Any]] | None = None,
) -> tuple[dict[int, dict[str, Any]], list[dict[str, Any]]]:
    """Recompute all stored years in chronological order, optionally chaining Dec -> Jan."""
    sorted_yrs = sorted(plans_by_year.keys())
    if not sorted_yrs:
        return {}, []

    # Ensure year after max_year (e.g. 2028 after 2027) exists if max_year <= 2027
    max_yr = sorted_yrs[-1]
    if max_yr == 2027 and 2028 not in plans_by_year:
        base_27 = plans_by_year[2027]
        plans_by_year[2028] = _build_default_future_year(
            base_27["monthly_rows"], base_27["general_params"], 2028
        )
        sorted_yrs = sorted(plans_by_year.keys())

    computed_by_year: dict[int, dict[str, Any]] = {}
    chain_cards: list[dict[str, Any]] = []
    prev_ending: dict[str, Any] | None = None
    prev_baseline_ending: dict[str, Any] | None = None

    for yr in sorted_yrs:
        raw = plans_by_year[yr]
        gp = dict(raw.get("general_params") or {})
        if override_params_selected and override_params_selected[0] == yr:
            gp.update(override_params_selected[1])

        if override_params_selected:
            for global_k in ("chain_years", "calvings_auto_from_preg", "gestation_mode", "heifer_purchase_preg_days", "apply_heifer_purchase_calving", "include_pending_insems", "pending_conception_rate_pct"):
                if global_k in override_params_selected[1]:
                    gp[global_k] = override_params_selected[1][global_k]

        bio_y = {
            "preg": (biology.get("preg_by_year") or {}).get(yr),
            "hist": (biology.get("hist_by_year") or {}).get(yr),
        }

        # Compute unmodified baseline ending state for idempotent Jan 1 alignment when next year has stored anchor
        carry = None
        if chain_years and prev_ending is not None:
            anchor_m = gp.get("noa_anchor_milking_start")
            anchor_d = gp.get("noa_anchor_dry_start")
            if anchor_m is not None and anchor_d is not None and prev_baseline_ending is not None:
                dm = float(prev_ending["milking_end"]) - float(prev_baseline_ending["milking_end"])
                dd = float(prev_ending["dry_end"]) - float(prev_baseline_ending["dry_end"])
                dh = float(prev_ending["heifers_end"]) - float(prev_baseline_ending["heifers_end"])
                carry = {
                    "milking_end": max(0.0, float(anchor_m) + dm),
                    "dry_end": max(0.0, float(anchor_d) + dd),
                    "heifers_end": max(0.0, float(gp.get("initial_heifers_start") or 0.0) + dh),
                    "spillover_heifer_calvings": prev_ending.get("spillover_heifer_calvings") or [0.0] * 12,
                }
            else:
                carry = prev_ending

        res = recompute_production_plan(
            raw["monthly_rows"],
            gp,
            yr,
            biology_for_year=bio_y,
            carryover_from_prev=carry,
        )
        computed_by_year[yr] = res
        prev_ending = res["ending_state"]
        base_m_end = gp.get("noa_baseline_dec_milking")
        base_d_end = gp.get("noa_baseline_dec_dry")
        if base_m_end is not None and base_d_end is not None:
            prev_baseline_ending = {
                "milking_end": float(base_m_end),
                "dry_end": float(base_d_end),
                "heifers_end": float(res["ending_state"]["heifers_end"]),
            }
        else:
            prev_baseline_ending = res["ending_state"]
        fin = res["seasonal_summary"]["financial"]
        adj = res["seasonal_summary"]["adjusted"]
        chain_cards.append({
            "year": yr,
            "scenario_label": raw.get("scenario_label") or f"תוכנית {yr}",
            "annual_quota_l": int(res["general_params"]["annual_quota_l"]),
            "annual_mkt_l": int(round(res["monthly_rows"]["monthly_mkt_l"]["summary"])),
            "milking_start_jan": float(res["monthly_rows"]["milking_start"]["months"][0]),
            "cows_start_jan": float(res["monthly_rows"]["cows_start"]["months"][0]),
            "cows_end_dec": float(res["ending_state"]["cows_end"]),
            "milking_end_dec": float(res["ending_state"]["milking_end"]),
            "dry_end_dec": float(res["ending_state"]["dry_end"]),
            "transfer_l": int(adj["transfer_winter_to_summer_l"]),
            "net_impact_nis": int(fin["net_impact_pooled_nis"]),
            "chained_from_prev": bool(res["general_params"].get("chained_from_prev")),
        })

    return computed_by_year, chain_cards


@router.get("/bootstrap")
def production_plan_bootstrap(
    farm_id: str,
    request: Request,
    year: int | None = None,
    scenario: str = "noa_latest",
    chain: bool = True,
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
                ORDER BY plan_year ASC;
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

            all_yrs_for_bio = sorted(set(years + ([2028] if 2027 in years else [])))
            sel_year = year if (year in all_yrs_for_bio) else (2027 if 2027 in all_yrs_for_bio else years[-1])

            # Load preferred scenario per year ('noa_latest' baseline, or active/selected scenario for sel_year)
            plans_by_year: dict[int, dict[str, Any]] = {}
            scenarios_for_sel: list[dict[str, Any]] = []
            sel_scen_meta: dict[str, Any] = {}

            for yr in years:
                cur.execute(
                    """
                    SELECT scenario_key, scenario_label, source_file, report_date, updated_at,
                           monthly_rows, general_params
                    FROM production_plans
                    WHERE farm_id = %s AND plan_year = %s
                    ORDER BY CASE WHEN scenario_key = 'noa_latest' THEN 0 ELSE 1 END, updated_at DESC;
                    """,
                    (farm_id, yr),
                )
                rows_yr = cur.fetchall()
                chosen = rows_yr[0]
                if yr == sel_year:
                    scenarios_for_sel = [
                        {
                            "scenario_key": r["scenario_key"],
                            "scenario_label": r["scenario_label"],
                            "source_file": r["source_file"],
                            "report_date": r["report_date"].isoformat() if r.get("report_date") else None,
                            "updated_at": r["updated_at"].isoformat() if r.get("updated_at") else None,
                        }
                        for r in rows_yr
                    ]
                    for r in rows_yr:
                        if r["scenario_key"] == scenario:
                            chosen = r
                            break
                    sel_scen_meta = {
                        "scenario_key": chosen["scenario_key"],
                        "scenario_label": chosen["scenario_label"],
                        "source_file": chosen["source_file"],
                        "report_date": chosen["report_date"].isoformat() if chosen.get("report_date") else None,
                        "updated_at": chosen["updated_at"].isoformat() if chosen.get("updated_at") else None,
                    }
                plans_by_year[yr] = {
                    "monthly_rows": chosen["monthly_rows"],
                    "general_params": chosen["general_params"] or {},
                    "scenario_label": chosen["scenario_label"],
                }

            biology = _query_herd_biology_and_reality(cur, farm_id, all_yrs_for_bio)
            computed_by_year, chain_cards = _recompute_multi_year_chain(
                plans_by_year, biology, chain_years=chain
            )

            all_years_out = sorted(computed_by_year.keys(), reverse=True)
            if sel_year not in computed_by_year:
                sel_year = all_years_out[0]
            if sel_year == 2028 and not sel_scen_meta:
                sel_scen_meta = {
                    "scenario_key": "noa_latest",
                    "scenario_label": "תחזית אוטומטית 2028 (המשך רציף מ-2027)",
                    "source_file": "BakAI Chain",
                    "report_date": dt.datetime.now(IL_TZ).date().isoformat(),
                    "updated_at": dt.datetime.now(IL_TZ).isoformat(),
                }
                scenarios_for_sel = [sel_scen_meta]

            sel_comp = computed_by_year[sel_year]
            imp_pct = float(sel_comp["general_params"].get("annual_yield_improvement_pct", 5.0))
            actuals = _get_actuals_and_prior_yield(cur, farm_id, sel_year, improvement_pct=imp_pct)

        return {
            "ok": True,
            "empty": False,
            "farm_id": farm_id,
            "years": all_years_out,
            "selected_year": sel_year,
            "selected_scenario": sel_scen_meta.get("scenario_key", "noa_latest"),
            "scenario_label": sel_scen_meta.get("scenario_label", ""),
            "source_file": sel_scen_meta.get("source_file"),
            "report_date": sel_scen_meta.get("report_date"),
            "updated_at": sel_scen_meta.get("updated_at"),
            "scenarios": scenarios_for_sel,
            "row_defs": NOA_ROW_DEFS,
            "month_names": HEBREW_MONTHS,
            "monthly_rows": sel_comp["monthly_rows"],
            "general_params": sel_comp["general_params"],
            "seasonal_summary": sel_comp["seasonal_summary"],
            "alerts": sel_comp["alerts"],
            "ending_state": sel_comp["ending_state"],
            "calving_details": sel_comp["calving_details"],
            "preg_source_tags": sel_comp["preg_source_tags"],
            "chain_cards": chain_cards,
            "chain_plans_compact": {
                str(yr): {
                    "monthly_rows": c["monthly_rows"],
                    "general_params": c["general_params"],
                }
                for yr, c in computed_by_year.items()
            },
            "actuals": actuals,
            "live_herd": {
                "counts": biology["counts"],
                "recommendations": biology["recommendations"],
            },
        }
    finally:
        conn.close()


class SimulateBody(BaseModel):
    plan_year: int = 2027
    monthly_rows: dict[str, Any]
    general_params: dict[str, Any] = {}
    chain_plans: dict[str, Any] | None = None
    chain_years: bool = True


@router.post("/simulate")
def simulate_production_plan(farm_id: str, body: SimulateBody, request: Request):
    require_farm_access(request, farm_id, allow_worker=False, allow_viewer=False)
    conn = resolve_farm_db_conn(farm_id)
    try:
        ensure_production_plan_schema(conn)
        with conn.cursor() as cur:
            # Load other years from chain_plans payload or DB so continuity runs end-to-end
            plans_by_year: dict[int, dict[str, Any]] = {}
            if body.chain_plans:
                for yk, pdata in body.chain_plans.items():
                    try:
                        yi = int(yk)
                    except Exception:
                        continue
                    plans_by_year[yi] = {
                        "monthly_rows": pdata["monthly_rows"],
                        "general_params": dict(pdata.get("general_params") or {}),
                    }
            else:
                cur.execute(
                    """
                    SELECT DISTINCT ON (plan_year) plan_year, monthly_rows, general_params, scenario_label
                    FROM production_plans
                    WHERE farm_id = %s
                    ORDER BY plan_year ASC, CASE WHEN scenario_key='noa_latest' THEN 0 ELSE 1 END, updated_at DESC;
                    """,
                    (farm_id,),
                )
                for r in cur.fetchall():
                    plans_by_year[int(r["plan_year"])] = {
                        "monthly_rows": r["monthly_rows"],
                        "general_params": dict(r["general_params"] or {}),
                        "scenario_label": r["scenario_label"],
                    }

            plans_by_year[body.plan_year] = {
                "monthly_rows": body.monthly_rows,
                "general_params": dict(body.general_params or {}),
            }
            all_yrs = sorted(set(list(plans_by_year.keys()) + ([2028] if 2027 in plans_by_year else [])))
            biology = _query_herd_biology_and_reality(cur, farm_id, all_yrs)

        computed_by_year, chain_cards = _recompute_multi_year_chain(
            plans_by_year,
            biology,
            chain_years=body.chain_years,
            override_params_selected=(body.plan_year, dict(body.general_params or {})),
        )
        sel = computed_by_year[body.plan_year]
        return {
            "ok": True,
            "monthly_rows": sel["monthly_rows"],
            "general_params": sel["general_params"],
            "seasonal_summary": sel["seasonal_summary"],
            "alerts": sel["alerts"],
            "ending_state": sel["ending_state"],
            "calving_details": sel["calving_details"],
            "preg_source_tags": sel["preg_source_tags"],
            "chain_cards": chain_cards,
            "chain_plans_compact": {
                str(yr): {
                    "monthly_rows": c["monthly_rows"],
                    "general_params": c["general_params"],
                }
                for yr, c in computed_by_year.items()
            },
        }
    finally:
        conn.close()


@router.post("/rollback-reality")
def rollback_year_to_reality(farm_id: str, request: Request, year: int = 2026):
    """Apply true historical events & real daily milk yields to a past year (e.g. 2026) and chain forward into 2027+."""
    require_farm_access(request, farm_id, allow_worker=False, allow_viewer=False)
    conn = resolve_farm_db_conn(farm_id)
    try:
        ensure_production_plan_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT DISTINCT ON (plan_year) plan_year, monthly_rows, general_params, scenario_label
                FROM production_plans
                WHERE farm_id = %s
                ORDER BY plan_year ASC, CASE WHEN scenario_key='noa_latest' THEN 0 ELSE 1 END, updated_at DESC;
                """,
                (farm_id,),
            )
            plans_by_year = {
                int(r["plan_year"]): {
                    "monthly_rows": r["monthly_rows"],
                    "general_params": dict(r["general_params"] or {}),
                    "scenario_label": r["scenario_label"],
                }
                for r in cur.fetchall()
            }
            if year not in plans_by_year:
                raise HTTPException(status_code=404, detail=f"לא נמצאה תוכנית לשנת {year}")

            all_yrs = sorted(set(list(plans_by_year.keys()) + ([2028] if 2027 in plans_by_year else [])))
            biology = _query_herd_biology_and_reality(cur, farm_id, all_yrs)

            mr_real, gp_real = _apply_db_reality_to_year(
                plans_by_year[year]["monthly_rows"],
                plans_by_year[year]["general_params"],
                year,
                biology,
            )
            plans_by_year[year]["monthly_rows"] = mr_real
            plans_by_year[year]["general_params"] = gp_real
            plans_by_year[year]["scenario_label"] = f"{year} — אמת בפועל (רפת)"

        computed_by_year, chain_cards = _recompute_multi_year_chain(
            plans_by_year, biology, chain_years=True
        )
        sel = computed_by_year[year]
        return {
            "ok": True,
            "selected_year": year,
            "monthly_rows": sel["monthly_rows"],
            "general_params": sel["general_params"],
            "seasonal_summary": sel["seasonal_summary"],
            "alerts": sel["alerts"],
            "ending_state": sel["ending_state"],
            "calving_details": sel["calving_details"],
            "preg_source_tags": sel["preg_source_tags"],
            "chain_cards": chain_cards,
            "chain_plans_compact": {
                str(yr): {
                    "monthly_rows": c["monthly_rows"],
                    "general_params": c["general_params"],
                }
                for yr, c in computed_by_year.items()
            },
        }
    finally:
        conn.close()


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
    conn = resolve_farm_db_conn(farm_id)
    try:
        ensure_production_plan_schema(conn)
        with conn.cursor() as cur:
            biology = _query_herd_biology_and_reality(cur, farm_id, [body.plan_year])
        bio_y = {
            "preg": (biology.get("preg_by_year") or {}).get(body.plan_year),
            "hist": (biology.get("hist_by_year") or {}).get(body.plan_year),
        }
        recomputed = recompute_production_plan(
            body.monthly_rows, body.general_params, body.plan_year, biology_for_year=bio_y
        )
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
