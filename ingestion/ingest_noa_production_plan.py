"""Parser, PostgreSQL schema, and upserter for NOA Production Plan ('תוכנית ייצור') workbooks
and Dairy Board monthly milk marketing actuals.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

import polars as pl
from psycopg2.extras import Json

HEBREW_MONTHS = [
    "ינואר",
    "פברואר",
    "מרץ",
    "אפריל",
    "מאי",
    "יוני",
    "יולי",
    "אוגוסט",
    "ספטמבר",
    "אוקטובר",
    "נובמבר",
    "דצמבר",
]

# Official Dairy Board (halavi.org.il) Tier-A thresholds by year
DEFAULT_TIER_A_BY_YEAR: dict[int, float] = {
    2025: 0.03,
    2026: 0.01,
    2027: 0.04,
    2028: 0.04,
}

# Official Israel Dairy Board (halavi.org.il) monthly quota allocation keys (% of annual quota)
DAIRY_BOARD_MONTHLY_KEYS: dict[int, list[float]] = {
    2025: [8.460, 7.730, 8.870, 8.680, 9.070, 8.480, 8.370, 8.030, 7.660, 8.050, 8.000, 8.600],
    2026: [8.438, 7.790, 8.802, 8.660, 8.980, 8.456, 8.358, 8.056, 7.727, 8.106, 8.029, 8.598],
    2027: [8.431, 7.869, 8.747, 8.600, 8.901, 8.446, 8.362, 8.100, 7.815, 8.115, 8.077, 8.539],
}


def get_dairy_board_monthly_key(plan_year: int) -> list[float]:
    if plan_year in DAIRY_BOARD_MONTHLY_KEYS:
        return list(DAIRY_BOARD_MONTHLY_KEYS[plan_year])
    if plan_year < 2025:
        return list(DAIRY_BOARD_MONTHLY_KEYS[2025])
    return list(DAIRY_BOARD_MONTHLY_KEYS[2027])


def allocate_annual_quota_by_law(
    annual_quota_l: float,
    plan_year: int,
    custom_weights_pct: list[float] | None = None,
) -> list[float]:
    """Allocate annual quota across 12 months by Israel Dairy Board monthly keys (exact integer sum)."""
    total = max(0, int(round(float(annual_quota_l or 0))))
    if total == 0:
        return [0.0] * 12
    weights = list(custom_weights_pct) if (custom_weights_pct and len(custom_weights_pct) == 12) else get_dairy_board_monthly_key(plan_year)
    w_sum = sum(float(x or 0) for x in weights)
    if w_sum <= 0:
        weights = get_dairy_board_monthly_key(plan_year)
        w_sum = sum(weights)
    exact = [total * (float(w) / w_sum) for w in weights]
    floored = [int(x) for x in exact]
    rem = total - sum(floored)
    if rem > 0:
        order = sorted(range(12), key=lambda i: exact[i] - floored[i], reverse=True)
        for i in order[:rem]:
            floored[i] += 1
    return [float(x) for x in floored]

# Row metadata matching NOA Production Plan export (#1..#31)
NOA_ROW_DEFS: list[dict[str, Any]] = [
    {"id": 1, "key": "milking_start", "label": "נחלבות בתחילת החודש", "kind": "calc", "unit": "head", "summary_mode": "avg_int"},
    {"id": 2, "key": "cows_start", "label": "פרות בתחילת חודש", "kind": "calc", "unit": "head", "summary_mode": "avg_int"},
    {"id": 3, "key": "cows_end", "label": "פרות בסוף חודש", "kind": "calc", "unit": "head", "summary_mode": "avg_int"},
    {"id": 4, "key": "dry_start", "label": "יבשות בתחילת חודש", "kind": "calc", "unit": "head", "summary_mode": "avg_int"},
    {"id": 5, "key": "calv_cows", "label": "המלטות פרות (מהריונות)", "kind": "calc", "unit": "head", "summary_mode": "sum"},
    {"id": 6, "key": "calv_heifers", "label": "המלטות עגלות (מהריונות+רכש)", "kind": "calc", "unit": "head", "summary_mode": "sum"},
    {"id": 7, "key": "buy_heifers", "label": "קניית עגלות הרות", "kind": "input", "unit": "head", "summary_mode": "sum"},
    {"id": 8, "key": "buy_cows", "label": "קניית פרות", "kind": "input", "unit": "head", "summary_mode": "sum"},
    {"id": 9, "key": "dry_offs", "label": "יבושים (מחושב לפני המלטה)", "kind": "calc", "unit": "head", "summary_mode": "sum"},
    {"id": 10, "key": "exit_heifers", "label": "יציאת עגלות הרות", "kind": "input", "unit": "head", "summary_mode": "sum"},
    {"id": 11, "key": "exit_cows", "label": "יציאת פרות", "kind": "input", "unit": "head", "summary_mode": "sum"},
    {"id": 12, "key": "fatten_out", "label": "פרות פיטום שיצאו", "kind": "input", "unit": "head", "summary_mode": "sum"},
    {"id": 13, "key": "to_fatten", "label": "פרות שהועברו לפיטום", "kind": "input", "unit": "head", "summary_mode": "sum"},
    {"id": 14, "key": "avg_milking", "label": "ממוצע נחלבות", "kind": "calc", "unit": "float1", "summary_mode": "avg_1"},
    {"id": 15, "key": "avg_cows", "label": "ממוצע פרות", "kind": "calc", "unit": "float1", "summary_mode": "avg_1"},
    {"id": 16, "key": "avg_dry", "label": "ממוצע יבשות", "kind": "calc", "unit": "float1", "summary_mode": "avg_1"},
    {"id": 17, "key": "avg_heifers", "label": "ממוצע עגלות", "kind": "calc", "unit": "float1", "summary_mode": "avg_1"},
    {"id": 18, "key": "yield_kg_milking", "label": 'תנובה יומית לנחלבת בק"ג', "kind": "input", "unit": "float2", "summary_mode": "avg_2"},
    {"id": 19, "key": "yield_l_milking", "label": "תנובה יומית לנחלבת בליטר", "kind": "calc", "unit": "float2", "summary_mode": "avg_2"},
    {"id": 20, "key": "yield_l_cow", "label": "תנובה יומית לפרה בליטר", "kind": "calc", "unit": "float2", "summary_mode": "avg_2"},
    {"id": 21, "key": "daily_quota_l", "label": "מכסה יומית בליטר", "kind": "calc", "unit": "int", "summary_mode": "avg_int"},
    {"id": 22, "key": "daily_prod_l", "label": "ייצור יומי בליטר", "kind": "calc", "unit": "int", "summary_mode": "avg_int"},
    {"id": 23, "key": "daily_mkt_l", "label": "שיווק יומי בליטר", "kind": "calc", "unit": "int", "summary_mode": "avg_int"},
    {"id": 24, "key": "monthly_prod_l", "label": "ייצור חודשי בליטר", "kind": "calc", "unit": "int", "summary_mode": "sum"},
    {"id": 25, "key": "internal_l", "label": "ייצור פנימי בליטר", "kind": "input", "unit": "int", "summary_mode": "sum"},
    {"id": 26, "key": "monthly_mkt_l", "label": "שיווק חודשי בליטר", "kind": "calc", "unit": "int", "summary_mode": "sum"},
    {"id": 27, "key": "monthly_quota_l", "label": "מיכסה חודשית בליטר (מועצה)", "kind": "calc", "unit": "int", "summary_mode": "sum"},
    {"id": 28, "key": "monthly_diff_l", "label": "חריגה חודשית בליטר", "kind": "calc", "unit": "int", "summary_mode": "sum"},
    {"id": 29, "key": "cum_diff_l", "label": "חריגה חודשית מצטברת", "kind": "calc", "unit": "int", "summary_mode": "last"},
    {"id": 30, "key": "monthly_diff_pct", "label": "אחוז חריגה חודשית", "kind": "calc", "unit": "pct1", "summary_mode": "none"},
    {"id": 31, "key": "cum_diff_pct", "label": "אחוז חריגה מצטברת", "kind": "calc", "unit": "pct1", "summary_mode": "last"},
]

ROW_KEY_BY_ID: dict[int, str] = {d["id"]: d["key"] for d in NOA_ROW_DEFS}

PRODUCTION_PLAN_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS production_plans (
    plan_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    farm_id VARCHAR(20) NOT NULL,
    plan_year INTEGER NOT NULL,
    scenario_key TEXT NOT NULL DEFAULT 'noa_latest',
    scenario_label TEXT NOT NULL DEFAULT 'תוכנית נעה',
    source_file TEXT,
    report_date DATE,
    file_hash TEXT,
    monthly_rows JSONB NOT NULL DEFAULT '{}'::jsonb,
    general_params JSONB NOT NULL DEFAULT '{}'::jsonb,
    seasonal_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_id, plan_year, scenario_key)
);
CREATE INDEX IF NOT EXISTS idx_production_plans_farm_year
    ON production_plans (farm_id, plan_year DESC, updated_at DESC);

CREATE TABLE IF NOT EXISTS dairy_board_marketing_actuals (
    actual_id BIGSERIAL PRIMARY KEY,
    farm_id VARCHAR(20) NOT NULL,
    plan_year INTEGER NOT NULL,
    plan_month INTEGER NOT NULL CHECK (plan_month BETWEEN 1 AND 12),
    marketed_liters INTEGER NOT NULL DEFAULT 0,
    quota_liters INTEGER,
    avg_price_nis NUMERIC(8, 4),
    source TEXT NOT NULL DEFAULT 'manual',
    notes TEXT,
    updated_by TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_id, plan_year, plan_month)
);
CREATE INDEX IF NOT EXISTS idx_dairy_board_actuals_farm_yr
    ON dairy_board_marketing_actuals (farm_id, plan_year, plan_month);
"""


def ensure_production_plan_schema(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(PRODUCTION_PLAN_SCHEMA_SQL)
    conn.commit()


def _num(val: Any) -> float:
    if val is None or val == "":
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).replace(",", "").strip()
    if not s:
        return 0.0
    return float(s)


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_noa_production_plan_xlsx(path: Path) -> dict[str, Any]:
    """Parse an exported NOA Production Plan Excel sheet into structured JSON."""
    frame = pl.read_excel(path, has_header=False)
    if frame.height < 5 or frame.width < 14:
        raise ValueError(f"Workbook {path.name} is empty or has unexpected dimensions ({frame.height}x{frame.width})")

    title = ""
    for r_idx in range(min(3, frame.height)):
        c0 = str(frame.row(r_idx)[0] or "").strip()
        if "תוכנית" in c0 or "תכנית" in c0 or re.search(r"\b20\d{2}\b", c0):
            title = c0
            break
    year_match = re.search(r"\b(20\d{2})\b", title) or re.search(r"_(20\d{2})_", path.name)
    if not year_match:
        raise ValueError(f"Could not detect plan year from title={title!r} / file={path.name}")
    plan_year = int(year_match.group(1))

    report_date_iso: str | None = None
    dm = re.search(r"(\d{2})/(\d{2})/(\d{4})", title)
    if dm:
        try:
            report_date_iso = date(int(dm.group(3)), int(dm.group(2)), int(dm.group(1))).isoformat()
        except ValueError:
            report_date_iso = None

    monthly_rows: dict[str, dict[str, Any]] = {}
    for r_idx in range(frame.height):
        row_vals = frame.row(r_idx)
        raw_id = row_vals[0]
        if raw_id is None:
            continue
        try:
            rid = int(float(str(raw_id).strip()))
        except Exception:
            continue
        key = ROW_KEY_BY_ID.get(rid)
        if not key:
            continue
        months = [_num(row_vals[c] if c < len(row_vals) else None) for c in range(2, 14)]
        summary_val = row_vals[14] if len(row_vals) > 14 else None
        monthly_rows[key] = {
            "id": rid,
            "label": str(row_vals[1] or "").strip(),
            "months": months,
            "summary": None if summary_val is None or str(summary_val).strip() == "" else _num(summary_val),
        }

    if "monthly_quota_l" not in monthly_rows or "milking_start" not in monthly_rows:
        raise ValueError(f"Workbook {path.name} does not contain expected NOA Production Plan rows")

    annual_quota = int(round(sum(monthly_rows["monthly_quota_l"]["months"])))
    total_exits = sum(monthly_rows.get("exit_cows", {}).get("months", [0.0] * 12))
    avg_cows_year = monthly_rows.get("avg_cows", {}).get("summary") or 0.0
    cull_pct = round(100.0 * total_exits / avg_cows_year) if avg_cows_year > 0 else 18

    # Compute exact per-month calibration offsets against deterministic herd chain
    # so zero-edit simulations reproduce NOA's historical mid-month weights & dry exits to the exact liter.
    m_s = monthly_rows["milking_start"]["months"]
    d_s = monthly_rows["dry_start"]["months"]
    avg_m_xl = monthly_rows["avg_milking"]["months"]
    cc = monthly_rows.get("calv_cows", {}).get("months", [0.0] * 12)
    ch = monthly_rows.get("calv_heifers", {}).get("months", [0.0] * 12)
    bc = monthly_rows.get("buy_cows", {}).get("months", [0.0] * 12)
    dr = monthly_rows.get("dry_offs", {}).get("months", [0.0] * 12)
    ec = monthly_rows.get("exit_cows", {}).get("months", [0.0] * 12)
    fo = monthly_rows.get("fatten_out", {}).get("months", [0.0] * 12)
    tf = monthly_rows.get("to_fatten", {}).get("months", [0.0] * 12)

    m_step_adj = [0.0] * 12
    d_step_adj = [0.0] * 12
    avg_m_adj = [0.0] * 12
    for i in range(12):
        net_ex = max(ec[i] - fo[i], 0.0) + tf[i]
        m_end_raw = m_s[i] + cc[i] + ch[i] + bc[i] - dr[i] - net_ex
        d_end_raw = d_s[i] + dr[i] - cc[i]
        if i < 11:
            m_step_adj[i] = round(m_s[i + 1] - m_end_raw, 2)
            d_step_adj[i] = round(d_s[i + 1] - d_end_raw, 2)
            m_end_actual = m_s[i + 1]
        else:
            m_end_actual = m_end_raw
        avg_m_adj[i] = round(avg_m_xl[i] - ((m_s[i] + m_end_actual) / 2.0), 3)

    net_ex_11 = max(ec[11] - fo[11], 0.0) + tf[11]
    base_dec_m = round(m_s[11] + cc[11] + ch[11] + bc[11] - dr[11] - net_ex_11, 1)
    base_dec_d = round(d_s[11] + dr[11] - cc[11], 1)

    general_params = {
        "plan_year": plan_year,
        "annual_quota_l": annual_quota,
        "quota_auto_mode": True,
        "quota_monthly_weights_pct": get_dairy_board_monthly_key(plan_year),
        "calvings_auto_from_preg": True,
        "gestation_mode": "9m",
        "include_pending_insems": True,
        "pending_conception_rate_pct": 40.0,
        "chain_years": True,
        "tier_a_pct": DEFAULT_TIER_A_BY_YEAR.get(plan_year, 0.04),
        "winter_to_summer_bonus_nis": 0.60,
        "summer_transfer_cap_pct": 0.30,
        "target_price_nis": 2.2672,
        "winter_tier_a_rate": 0.80,
        "winter_tier_b_rate": 0.40,
        "winter_over15_extra_cut_nis": 0.50,
        "summer_tier_a_rate": 0.90,
        "summer_tier_b_rate": 0.80,
        "milk_density": 1.032,
        "exclude_january_2027": (plan_year >= 2027),
        "heifer_purchase_preg_days": 180,
        "apply_heifer_purchase_calving": True,
        "annual_yield_improvement_pct": 5.0,
        "planned_cull_pct": cull_pct,
        "initial_milking_start": int(round(monthly_rows["milking_start"]["months"][0])),
        "initial_dry_start": int(round(monthly_rows["dry_start"]["months"][0])),
        "initial_heifers_start": round(float(monthly_rows.get("avg_heifers", {}).get("months", [0.0])[0]), 1),
        "noa_anchor_milking_start": int(round(monthly_rows["milking_start"]["months"][0])),
        "noa_anchor_dry_start": int(round(monthly_rows["dry_start"]["months"][0])),
        "noa_baseline_dec_milking": base_dec_m,
        "noa_baseline_dec_dry": base_dec_d,
        "cal_m_step_adj": m_step_adj,
        "cal_d_step_adj": d_step_adj,
        "cal_avg_m_adj": avg_m_adj,
    }

    return {
        "plan_year": plan_year,
        "title": title,
        "report_date": report_date_iso,
        "file_hash": _file_sha256(path),
        "source_file": path.name,
        "monthly_rows": monthly_rows,
        "general_params": general_params,
    }


def compute_seasonal_summary(
    monthly_quota: list[float],
    monthly_mkt: list[float],
    params: dict[str, Any],
) -> dict[str, Any]:
    """Compute exact NOA seasonal summary + Dairy Board 2027 financial & penalty breakdown."""
    tier_a_pct = float(params.get("tier_a_pct", 0.04))
    cap_pct = float(params.get("summer_transfer_cap_pct", 0.30))
    bonus_nis = float(params.get("winter_to_summer_bonus_nis", 0.60))
    target_price = float(params.get("target_price_nis", 2.2672))
    w_a_rate = float(params.get("winter_tier_a_rate", 0.80))
    w_b_rate = float(params.get("winter_tier_b_rate", 0.40))
    w_over15_cut = float(params.get("winter_over15_extra_cut_nis", 0.50))
    s_a_rate = float(params.get("summer_tier_a_rate", 0.90))
    s_b_rate = float(params.get("summer_tier_b_rate", 0.80))
    exclude_jan = bool(params.get("exclude_january_2027", False)) and int(params.get("plan_year", 2027)) >= 2027

    w1_idx = [1, 2, 3] if exclude_jan else [0, 1, 2, 3]  # Feb-Apr vs Jan-Apr
    s_idx = [4, 5, 6, 7, 8, 9]                           # May-Oct
    w2_idx = [10, 11]                                    # Nov-Dec

    def _season_block(label: str, idxs: list[int], key: str) -> dict[str, Any]:
        q = sum(float(monthly_quota[i]) for i in idxs)
        m = sum(float(monthly_mkt[i]) for i in idxs)
        diff = m - q
        diff_pct = round(100.0 * diff / q, 1) if q > 0 else 0.0
        max_a = int(q * tier_a_pct)
        tier_a = min(max(diff, 0.0), float(max_a)) if diff > 0 else 0.0
        tier_b = max(diff - tier_a, 0.0) if diff > 0 else 0.0
        over15_thresh = q * 0.15
        over15_l = max(diff - over15_thresh, 0.0) if diff > over15_thresh else 0.0
        return {
            "key": key,
            "label": label,
            "quota_l": int(round(q)),
            "mkt_l": int(round(m)),
            "diff_l": int(round(diff)),
            "diff_pct": diff_pct,
            "tier_a_l": int(round(tier_a)),
            "tier_b_l": int(round(tier_b)),
            "over15_l": int(round(over15_l)),
        }

    w1 = _season_block("חלב חורף 1 (פב'–אפר')" if exclude_jan else "חלב חורף 1", w1_idx, "winter_1")
    jan_exempt = _season_block("ינואר (מוחרג 100%)", [0], "jan_exempt") if exclude_jan else None
    summer = _season_block("חלב קיץ", s_idx, "summer")
    w2 = _season_block("חלב חורף 2", w2_idx, "winter_2")

    # Combined Winter (W1 + W2) matching NOA 'סה"כ חלב חורף'
    w_all_q = w1["quota_l"] + w2["quota_l"]
    w_all_m = w1["mkt_l"] + w2["mkt_l"]
    w_all_diff = w_all_m - w_all_q
    w_all_max_a = int(w_all_q * tier_a_pct)
    w_all_a = min(max(w_all_diff, 0), w_all_max_a) if w_all_diff > 0 else 0
    w_all_b = max(w_all_diff - w_all_a, 0) if w_all_diff > 0 else 0
    winter_total = {
        "key": "winter_total",
        "label": 'סה"כ חלב חורף',
        "quota_l": w_all_q,
        "mkt_l": w_all_m,
        "diff_l": w_all_diff,
        "diff_pct": round(100.0 * w_all_diff / w_all_q, 1) if w_all_q > 0 else 0.0,
        "tier_a_l": w_all_a,
        "tier_b_l": w_all_b,
        "over15_l": int(round(w1["over15_l"])),
    }

    yr_q = sum(float(x) for x in monthly_quota)
    yr_m = sum(float(x) for x in monthly_mkt)
    yr_diff = yr_m - yr_q
    yr_max_a = int(yr_q * tier_a_pct)
    yr_a = min(max(yr_diff, 0.0), float(yr_max_a)) if yr_diff > 0 else 0.0
    yr_b = max(yr_diff - yr_a, 0.0) if yr_diff > 0 else 0.0
    year_total = {
        "key": "year_total",
        "label": 'סה"כ שנתי',
        "quota_l": int(round(yr_q)),
        "mkt_l": int(round(yr_m)),
        "diff_l": int(round(yr_diff)),
        "diff_pct": round(100.0 * yr_diff / yr_q, 1) if yr_q > 0 else 0.0,
        "tier_a_l": int(round(yr_a)),
        "tier_b_l": int(round(yr_b)),
    }

    # Transfer calculation:
    # - 60 agorot bonus eligibility comes from Winter 1 deficit (capped at 30% of Winter 1 quota)
    #   covered by Summer surplus.
    # - For seasonal net excess ('חריג חורף מתוקן' / 'חריג קיץ מתוקן'), overall Winter surplus/deficit
    #   (W1 + W2) offsets Winter 2 first, and any net annual Winter deficit shifts into Summer.
    w1_deficit = max(-w1["diff_l"], 0)
    w1_cap_l = int(round(w1["quota_l"] * cap_pct))
    summer_surplus = max(summer["diff_l"], 0)
    transfer_l = min(w1_deficit, w1_cap_l, summer_surplus)

    winter_net_deficit = max(-w_all_diff, 0)
    summer_offset = min(winter_net_deficit, summer_surplus)
    adj_winter_diff = max(w_all_diff, 0)
    adj_summer_diff = summer["diff_l"] - summer_offset

    adj_s_max_a = int(summer["quota_l"] * tier_a_pct)
    adj_s_a = min(max(adj_summer_diff, 0), adj_s_max_a) if adj_summer_diff > 0 else 0
    adj_s_b = max(adj_summer_diff - adj_s_a, 0) if adj_summer_diff > 0 else 0

    # When Winter total (W1 + W2) is pooled vs separate (W1 and W2 settled separately)
    adj_w_a = min(max(adj_winter_diff, 0), w_all_max_a) if adj_winter_diff > 0 else 0
    adj_w_b = max(adj_winter_diff - adj_w_a, 0) if adj_winter_diff > 0 else 0

    # Financial translation in NIS
    summer_bonus_nis = round(transfer_l * bonus_nis)
    summer_cut_a_nis = round(adj_s_a * target_price * (1.0 - s_a_rate))
    summer_cut_b_nis = round(adj_s_b * target_price * (1.0 - s_b_rate))

    winter_pooled_cut_a_nis = round(adj_w_a * target_price * (1.0 - w_a_rate))
    winter_pooled_cut_b_nis = round(adj_w_b * target_price * (1.0 - w_b_rate))
    winter_over15_cut_nis = round(w1["over15_l"] * w_over15_cut)

    # Strict separate settlement (if W2 excess is not cushioned by W1/Jan)
    w1_cut_nis = (
        round(w1["tier_a_l"] * target_price * (1.0 - w_a_rate))
        + round(w1["tier_b_l"] * target_price * (1.0 - w_b_rate))
        + winter_over15_cut_nis
    )
    w2_cut_nis = (
        round(w2["tier_a_l"] * target_price * (1.0 - w_a_rate))
        + round(w2["tier_b_l"] * target_price * (1.0 - w_b_rate))
    )

    total_penalties_pooled_nis = (
        summer_cut_a_nis + summer_cut_b_nis + winter_pooled_cut_a_nis + winter_pooled_cut_b_nis + winter_over15_cut_nis
    )
    total_penalties_strict_nis = summer_cut_a_nis + summer_cut_b_nis + w1_cut_nis + w2_cut_nis

    gross_at_target_nis = round(yr_m * target_price)
    net_impact_pooled_nis = summer_bonus_nis - total_penalties_pooled_nis
    net_impact_strict_nis = summer_bonus_nis - total_penalties_strict_nis

    # Marginal swing of moving 1 liter from Winter 1 into Summer transfer
    w1_headroom_to_cap = max(w1_cap_l - w1_deficit, 0)
    marginal_summer_rate = s_b_rate if adj_s_b > 0 else (s_a_rate if adj_s_a > 0 else 1.0)
    marginal_shift_gain_per_l = round(
        (target_price + bonus_nis) - (target_price * marginal_summer_rate), 4
    )

    return {
        "rows": [r for r in [jan_exempt, w1, summer, w2, winter_total, year_total] if r is not None],
        "adjusted": {
            "adj_winter_diff_l": adj_winter_diff,
            "adj_winter_tier_a_l": adj_w_a,
            "adj_winter_tier_b_l": adj_w_b,
            "adj_summer_diff_l": adj_summer_diff,
            "adj_summer_tier_a_l": adj_s_a,
            "adj_summer_tier_b_l": adj_s_b,
            "transfer_winter_to_summer_l": transfer_l,
            "w1_transfer_cap_l": w1_cap_l,
            "w1_transfer_remaining_cap_l": w1_headroom_to_cap,
            "exclude_january_2027": exclude_jan,
        },
        "financial": {
            "target_price_nis": target_price,
            "gross_at_target_nis": gross_at_target_nis,
            "summer_bonus_nis": summer_bonus_nis,
            "summer_cut_a_nis": summer_cut_a_nis,
            "summer_cut_b_nis": summer_cut_b_nis,
            "winter_pooled_cut_a_nis": winter_pooled_cut_a_nis,
            "winter_pooled_cut_b_nis": winter_pooled_cut_b_nis,
            "winter_over15_cut_nis": winter_over15_cut_nis,
            "w2_separate_cut_nis": w2_cut_nis,
            "total_penalties_pooled_nis": total_penalties_pooled_nis,
            "total_penalties_strict_nis": total_penalties_strict_nis,
            "net_impact_pooled_nis": net_impact_pooled_nis,
            "net_impact_strict_nis": net_impact_strict_nis,
            "net_revenue_pooled_nis": gross_at_target_nis + net_impact_pooled_nis,
            "marginal_shift_gain_per_l_nis": marginal_shift_gain_per_l,
        },
    }


def upsert_production_plan(
    conn,
    farm_id: str,
    parsed: dict[str, Any],
    scenario_key: str = "noa_latest",
    scenario_label: str | None = None,
) -> dict[str, Any]:
    ensure_production_plan_schema(conn)
    plan_year = int(parsed["plan_year"])
    monthly_rows = parsed["monthly_rows"]
    general_params = parsed["general_params"]
    seasonal = compute_seasonal_summary(
        monthly_rows["monthly_quota_l"]["months"],
        monthly_rows["monthly_mkt_l"]["months"],
        general_params,
    )
    label = scenario_label or f"תוכנית נעה {plan_year}"
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO production_plans (
                farm_id, plan_year, scenario_key, scenario_label,
                source_file, report_date, file_hash,
                monthly_rows, general_params, seasonal_summary, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s::date, %s, %s::jsonb, %s::jsonb, %s::jsonb, NOW())
            ON CONFLICT (farm_id, plan_year, scenario_key) DO UPDATE SET
                scenario_label = EXCLUDED.scenario_label,
                source_file = EXCLUDED.source_file,
                report_date = EXCLUDED.report_date,
                file_hash = EXCLUDED.file_hash,
                monthly_rows = EXCLUDED.monthly_rows,
                general_params = EXCLUDED.general_params,
                seasonal_summary = EXCLUDED.seasonal_summary,
                updated_at = NOW()
            RETURNING plan_id::text AS plan_id, farm_id, plan_year, scenario_key, updated_at;
            """,
            (
                farm_id,
                plan_year,
                scenario_key,
                label,
                parsed.get("source_file"),
                parsed.get("report_date"),
                parsed.get("file_hash"),
                json.dumps(monthly_rows, ensure_ascii=False),
                json.dumps(general_params, ensure_ascii=False),
                json.dumps(seasonal, ensure_ascii=False),
            ),
        )
        row = cur.fetchone()
        if isinstance(row, dict):
            res = dict(row)
        else:
            res = {
                "plan_id": row[0],
                "farm_id": row[1],
                "plan_year": row[2],
                "scenario_key": row[3],
                "updated_at": row[4],
            }
    conn.commit()
    return res


def ingest_noa_production_plan_workbook(path: Path, farm_id: str | None = None) -> dict[str, Any]:
    """Ingest a NOA Production Plan Excel export and record it in ingestions_log + production_plans."""
    from ingestion.db_conn import get_farm_ingestion_conn

    fid = (farm_id or "0320013").strip()
    parsed = parse_noa_production_plan_xlsx(path)
    conn = get_farm_ingestion_conn(fid, connect_timeout=20)
    try:
        saved = upsert_production_plan(conn, fid, parsed, scenario_key="noa_latest")
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO ingestions_log (file_name, file_hash, file_type, status, coverage_report, records_processed)
                VALUES (%s, %s, 'NOA_PRODUCTION_PLAN', 'VERIFIED', %s, %s)
                ON CONFLICT (file_hash) DO UPDATE SET
                    file_type = 'NOA_PRODUCTION_PLAN',
                    status = 'VERIFIED',
                    coverage_report = EXCLUDED.coverage_report,
                    records_processed = EXCLUDED.records_processed;
                """,
                (
                    path.name,
                    parsed["file_hash"],
                    Json({
                        "plan_year": parsed["plan_year"],
                        "report_date": parsed.get("report_date"),
                        "annual_quota_l": parsed["general_params"]["annual_quota_l"],
                    }),
                    len(parsed["monthly_rows"]),
                ),
            )
        conn.commit()
        return {
            "status": "INGESTED",
            "farm_id": fid,
            "plan_year": parsed["plan_year"],
            "plan_id": saved["plan_id"],
            "annual_quota_l": parsed["general_params"]["annual_quota_l"],
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
