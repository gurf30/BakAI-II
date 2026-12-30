"""BakAI-II Mating Engine (3 Sion + 3 Fertility bulls per cow, Quaas Inbreeding, Live Boards).

Single source of truth backed by Farm Neon PostgreSQL:
- Reads pedigree + BV merits from bull_catalog and cow_pedigree_merits
- Reads rules from mating_criteria
- Computes Quaas additive kinship (F% = 100 * f(cow, bull))
- Ranks Top 3 Sion ('שיאון') + Top 3 Fertility ('פריון') bulls per female
- Evaluates configurable criteria & flags beef_recommended when criteria fail
"""
from __future__ import annotations

import base64
import datetime as dt
import gc
import io
import json
import os
import re
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import fastexcel
import httpx
from psycopg2.extras import Json, execute_batch

DEFAULT_SION_URL = "https://akol.co.il/SionFin/Bulls/Read"
MAX_DEPTH = 14
DEFAULT_CRITERIA: dict[str, Any] = {
    "sum_pct_min": 0.37,
    "pi_min": 2100.0,
    "forecast_pi_min": 1400.0,
    "forecast_solids_min": 900.0,
    "inbreeding_max": 10.0,
    "cheap_pool_insem_threshold": 3,
    "cheap_pool_price_limit": 50.0,
    "proven_305d_kg": 13000.0,
    "pi_fat_factor": 2.0,
    "pi_milk_factor": -1.0,
    "min_fertility": None,
    "max_scs": None,
    "min_calving_ease": None,
    "min_bull_ecm": None,
}

PRION_DEFAULT_PRICES = {
    "6167": 99, "6213": 99, "6133": 89, "6217": 99, "6214": 99, "6132": 79, "6137": 79,
    "6215": 99, "6185": 79, "6216": 79, "6165": 69, "6218": 79, "6164": 65, "6181": 99,
    "6219": 89, "6183": 89, "6186": 85, "6166": 179, "6057": 65, "6152": 89, "6120": 89,
    "6107": 79, "5634": 99, "6150": 165, "6000": 89, "6169": 59,
}


def _norm(s: Any) -> str:
    t = unicodedata.normalize("NFKC", str(s or ""))
    t = " ".join(t.split()).strip().lower()
    return t


def _cid(v: Any) -> str:
    s = str(v or "").strip()
    if s.isdigit():
        s = s.lstrip("0") or "0"
    return s


def _numf(v: Any) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "")
    if not s or s in ("—", "-", "null", "None"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


class PedigreeEngine:
    """In-memory cycle-safe Quaas kinship graph loaded from Neon tables."""

    def __init__(self, bulls: list[dict[str, Any]], cows: list[dict[str, Any]]) -> None:
        self.parents: dict[tuple, tuple[tuple | None, tuple | None]] = {}
        self.bull_by_num: dict[str, tuple] = {}
        self.bull_by_name: dict[str, tuple] = {}
        self.cow_ids: set[str] = set()
        self._memo: dict[tuple[tuple, tuple], float] = {}
        self._anc_memo: dict[tuple, set[tuple]] = {}

        # 1. Index bulls first so cow sires/mgs link to canonical bull nodes
        for b in bulls:
            bid = _cid(b.get("bull_id"))
            if not bid:
                continue
            k = ("bull", bid)
            self.bull_by_num[bid] = k
            nm = _norm(b.get("bull_name"))
            if nm:
                self.bull_by_name.setdefault(nm, k)
            self.parents[k] = (None, None)

        # Link bull's sire/mgs (virtual dam node when MGS present)
        for b in bulls:
            bid = _cid(b.get("bull_id"))
            k = self.bull_by_num.get(bid)
            if not k:
                continue
            s_node = self._resolve_bull(b.get("sire_id"), b.get("sire_name"))
            mgs_node = self._resolve_bull(b.get("mgs_id"), b.get("mgs_name"))
            d_node = None
            if mgs_node is not None:
                d_node = ("bdam", bid)
                self.parents[d_node] = (mgs_node, None)
            self.parents[k] = (s_node, d_node)

        # 2. Index cows
        gov_to_tag: dict[str, str] = {}
        for c in cows:
            ft = _cid(c.get("farm_tag"))
            gi = _cid(c.get("gov_id"))
            if ft:
                self.cow_ids.add(ft)
                if gi:
                    gov_to_tag[gi] = ft
                    self.cow_ids.add(gi)

        for c in cows:
            ft = _cid(c.get("farm_tag"))
            if not ft:
                continue
            ck = ("cow", ft)
            dam_ref = _cid(c.get("dam_gov_id"))
            dam_tag = gov_to_tag.get(dam_ref, dam_ref) if dam_ref else ""
            dam_node = ("cow", dam_tag) if dam_tag and dam_tag in self.cow_ids and dam_tag != ft else None
            sire_node = self._resolve_bull(c.get("sire_id"), c.get("sire_name"))
            mgs_node = self._resolve_bull(c.get("mgs_id"), c.get("mgs_name"))
            if dam_node is None and mgs_node is not None:
                vdam = ("vdam", ft)
                self.parents[vdam] = (mgs_node, None)
                dam_node = vdam
            self.parents[ck] = (sire_node, dam_node)

    def _resolve_bull(self, num: Any, name: Any) -> tuple | None:
        c = _cid(num)
        nm = _norm(name)
        if c and c in self.bull_by_num:
            return self.bull_by_num[c]
        if nm and nm in self.bull_by_name:
            return self.bull_by_name[nm]
        if c:
            k = ("bull", c)
            self.bull_by_num[c] = k
            if nm:
                self.bull_by_name.setdefault(nm, k)
            self.parents.setdefault(k, (None, None))
            return k
        if nm:
            k = ("bullname", nm)
            self.bull_by_name[nm] = k
            self.parents.setdefault(k, (None, None))
            return k
        return None

    def _ancestors(self, x: tuple) -> set[tuple]:
        hit = self._anc_memo.get(x)
        if hit is not None:
            return hit
        out: set[tuple] = set()
        stack = [p for p in self.parents.get(x, (None, None)) if p is not None]
        while stack:
            n = stack.pop()
            if n == x or n in out:
                continue
            out.add(n)
            for p in self.parents.get(n, (None, None)):
                if p is not None:
                    stack.append(p)
        self._anc_memo[x] = out
        return out

    def _F(self, a: tuple | None, depth: int = 0) -> float:
        if a is None or depth > MAX_DEPTH:
            return 0.0
        s, d = self.parents.get(a, (None, None))
        if s is None or d is None:
            return 0.0
        return self._f(s, d, depth + 1)

    def _f(self, a: tuple | None, b: tuple | None, depth: int = 0) -> float:
        if a is None or b is None or depth > MAX_DEPTH:
            return 0.0
        if a > b:
            a, b = b, a
        k = (a, b)
        hit = self._memo.get(k)
        if hit is not None:
            return hit
        if a == b:
            val = 0.5 * (1.0 + self._F(a, depth))
        elif b in self._ancestors(a):
            s, d = self.parents.get(a, (None, None))
            val = 0.5 * (self._f(s, b, depth + 1) + self._f(d, b, depth + 1))
        elif a in self._ancestors(b):
            s, d = self.parents.get(b, (None, None))
            val = 0.5 * (self._f(a, s, depth + 1) + self._f(a, d, depth + 1))
        else:
            pa = self.parents.get(a)
            pb = self.parents.get(b)
            if pa and (pa[0] or pa[1]):
                val = 0.5 * (self._f(pa[0], b, depth + 1) + self._f(pa[1], b, depth + 1))
            elif pb and (pb[0] or pb[1]):
                val = 0.5 * (self._f(a, pb[0], depth + 1) + self._f(a, pb[1], depth + 1))
            else:
                val = 0.0
        self._memo[k] = val
        return val

    def pair_pct(self, cow_tag: str, bull_id: str, bull_name: str | None = None) -> float:
        ck = ("cow", _cid(cow_tag))
        if ck not in self.parents:
            return 0.0
        bk = self._resolve_bull(bull_id, bull_name)
        if bk is None:
            return 0.0
        return round(100.0 * self._f(ck, bk, 0), 3)


def load_farm_criteria(cur, farm_id: str) -> tuple[dict[str, Any], str | None, str]:
    cur.execute("""
        SELECT criteria_json, perion_board_url, sion_board_url
        FROM mating_criteria
        WHERE farm_id = %s;
    """, (farm_id,))
    r = cur.fetchone()
    crit = dict(DEFAULT_CRITERIA)
    if r and isinstance(r.get("criteria_json"), dict):
        crit.update({k: v for k, v in r["criteria_json"].items() if v is not None})
    return crit, (r.get("perion_board_url") if r else None), ((r.get("sion_board_url") if r else None) or DEFAULT_SION_URL)


def evaluate_pairing(
    cow: dict[str, Any],
    bull: dict[str, Any],
    criteria: dict[str, Any],
    inbreeding_pct: float,
) -> dict[str, Any]:
    """Evaluate a (cow, bull) pairing against all criteria. Returns metrics, passed flag, and failure reasons."""
    fails: list[str] = []
    pi_f = float(criteria.get("pi_fat_factor") or 2.0)
    pi_m = float(criteria.get("pi_milk_factor") or -1.0)

    b_milk = _numf(bull.get("milk_bv"))
    b_ecm = _numf(bull.get("ecm_bv"))
    b_pi = _numf(bull.get("pi_score"))
    if b_pi is None and b_ecm is not None and b_milk is not None:
        b_pi = pi_f * b_ecm + pi_m * b_milk

    b_fp = _numf(bull.get("fat_pct_bv"))
    b_pp = _numf(bull.get("protein_pct_bv"))
    sum_pct = round(b_fp + b_pp, 4) if (b_fp is not None and b_pp is not None) else None

    c_pi = _numf(cow.get("pi_score"))
    c_ecm = _numf(cow.get("ecm_bv"))
    c_milk = _numf(cow.get("milk_bv"))
    if c_pi is None and c_ecm is not None and c_milk is not None:
        c_pi = pi_f * c_ecm + pi_m * c_milk

    forecast_pi = round((b_pi + c_pi) / 2.0, 1) if (b_pi is not None and c_pi is not None) else None
    forecast_ecm = round((b_ecm + c_ecm) / 2.0, 1) if (b_ecm is not None and c_ecm is not None) else None

    # 1. % Fat + % Protein sum
    sum_min = _numf(criteria.get("sum_pct_min"))
    if sum_min is not None:
        if sum_pct is None or sum_pct < sum_min:
            val_txt = f"{sum_pct:.2f}" if sum_pct is not None else "חסר"
            fails.append(f"ש+ח {val_txt}<{sum_min:.2f}")

    # 2. Bull PI threshold
    pi_min = _numf(criteria.get("pi_min"))
    if pi_min is not None and b_pi is not None and b_pi <= pi_min:
        fails.append(f"מ\"י פר {round(b_pi)}≤{round(pi_min)}")

    # 3. Embryo Forecast PI
    f_pi_min = _numf(criteria.get("forecast_pi_min"))
    if f_pi_min is not None and forecast_pi is not None and forecast_pi < f_pi_min:
        fails.append(f"מ\"י עובר {round(forecast_pi)}<{round(f_pi_min)}")

    # 4. Embryo Forecast Solids (ECM)
    f_sol_min = _numf(criteria.get("forecast_solids_min"))
    if f_sol_min is not None and forecast_ecm is not None and forecast_ecm < f_sol_min:
        fails.append(f"חמ\"מ עובר {round(forecast_ecm)}<{round(f_sol_min)}")

    # 5. Inbreeding max
    inb_max = _numf(criteria.get("inbreeding_max"))
    if inb_max is not None and inbreeding_pct > inb_max:
        fails.append(f"שאר. {inbreeding_pct:.1f}%>{inb_max:.1f}%")

    # Optional extensible genetic criteria
    min_b_ecm = _numf(criteria.get("min_bull_ecm"))
    if min_b_ecm is not None and (b_ecm is None or b_ecm < min_b_ecm):
        val_txt = f"{round(b_ecm)}" if b_ecm is not None else "חסר"
        fails.append(f"חמ\"מ פר {val_txt}<{round(min_b_ecm)}")

    min_fert = _numf(criteria.get("min_fertility"))
    b_fert = _numf(bull.get("fertility_index"))
    if min_fert is not None and (b_fert is None or b_fert < min_fert):
        val_txt = f"{b_fert:.1f}" if b_fert is not None else "חסר"
        fails.append(f"פור׳ {val_txt}<{min_fert:.1f}")

    max_scs = _numf(criteria.get("max_scs"))
    b_scs = _numf(bull.get("scs_score"))
    if max_scs is not None and b_scs is not None and b_scs > max_scs:
        fails.append(f"רת\"ס {b_scs:.2f}>{max_scs:.2f}")

    min_ce = _numf(criteria.get("min_calving_ease"))
    b_ce = _numf(bull.get("calving_ease"))
    if min_ce is not None and b_ce is not None and b_ce < min_ce:
        fails.append(f"המל׳ {b_ce:.1f}<{min_ce:.1f}")

    rp = bull.get("raw_payload") or {}
    return {
        "bull_id": str(bull["bull_id"]),
        "bull_name": str(bull["bull_name"]),
        "company": str(bull["company"]),
        "is_sexed": bool(bull.get("is_sexed")),
        "price": rp.get("price"),
        "pool": rp.get("sion_pool") or ("cheap" if (rp.get("price") is not None and float(rp["price"]) < float(criteria.get("cheap_pool_price_limit") or 50)) else "premium"),
        "bull_pi": round(b_pi, 1) if b_pi is not None else None,
        "bull_ecm": round(b_ecm, 1) if b_ecm is not None else None,
        "bull_milk": round(b_milk, 1) if b_milk is not None else None,
        "sum_pct": round(sum_pct, 3) if sum_pct is not None else None,
        "forecast_pi": forecast_pi,
        "forecast_ecm": forecast_ecm,
        "inbreeding_pct": round(inbreeding_pct, 2),
        "passed": len(fails) == 0,
        "fail_reasons": fails,
    }


def _bull_belongs_to_insem_tier(bull: dict[str, Any], company: str, insem_count: int | None, criteria: dict[str, Any]) -> bool:
    thresh = int(criteria.get("cheap_pool_insem_threshold") or 3)
    needs_cheap = (insem_count is not None and int(insem_count) >= thresh)
    rp = bull.get("raw_payload") or {}
    if not needs_cheap:
        return True
    if company == "פריון":
        price = rp.get("price") if rp.get("price") is not None else PRION_DEFAULT_PRICES.get(str(bull["bull_id"]))
        limit = float(criteria.get("cheap_pool_price_limit") or 50.0)
        return price is not None and float(price) < limit
    # Sion cheap pool = Israeli bulls
    if rp.get("sion_pool") == "cheap":
        return True
    noa_status = str(rp.get("noa_status") or "")
    return bool(noa_status and "יבוא" not in noa_status)


def recompute_all_matings(conn, farm_id: str) -> dict[str, Any]:
    """Compute and persist Top 3 Sion + Top 3 Fertility bulls per female in mating_recommendations."""
    cur = conn.cursor()
    criteria, _, _ = load_farm_criteria(cur, farm_id)

    cur.execute("""
        SELECT bull_id, bull_name, company, is_dairy, is_beef, is_active, on_board, is_sexed,
               sire_id, sire_name, mgs_id, mgs_name,
               milk_bv, fat_bv, fat_pct_bv, protein_bv, protein_pct_bv, ecm_bv, pi_score,
               fertility_index, scs_score, calving_ease, in_stock, raw_payload
        FROM bull_catalog
        WHERE farm_id = %s;
    """, (farm_id,))
    all_bulls = [dict(r) for r in cur.fetchall()]

    cur.execute("""
        SELECT cpm.farm_tag, cpm.gov_id, COALESCE(cpm.group_num, a.current_group) AS group_num,
               cpm.lactation, cpm.is_heifer, cpm.dam_gov_id, cpm.sire_id, cpm.sire_name,
               cpm.mgs_id, cpm.mgs_name, cpm.milk_bv, cpm.ecm_bv, cpm.pi_score,
               COALESCE(latest_afi.insem_count, latest_snap.last_insemination_no, 0) AS insem_count
        FROM cow_pedigree_merits cpm
        LEFT JOIN animals a ON a.farm_tag = cpm.farm_tag AND a.herd_status = 'ACTIVE'
        LEFT JOIN LATERAL (
            SELECT m.insem_count
            FROM afimilk_daily_metrics m
            WHERE m.farm_tag = cpm.farm_tag
            ORDER BY m.report_date DESC, m.report_at DESC
            LIMIT 1
        ) latest_afi ON TRUE
        LEFT JOIN LATERAL (
            SELECT NULLIF(e.payload->>'last_insemination_no', '')::int AS last_insemination_no
            FROM events_ledger e
            WHERE e.animal_uuid = a.animal_uuid AND e.event_category = 'HERD_SNAPSHOT'
            ORDER BY e.event_date DESC
            LIMIT 1
        ) latest_snap ON TRUE
        WHERE cpm.farm_id = %s
          AND (a.animal_uuid IS NOT NULL OR cpm.source = 'noa_cows_est');
    """, (farm_id,))
    cows = [dict(r) for r in cur.fetchall()]

    ped = PedigreeEngine(all_bulls, cows)
    active_board_bulls = [
        b for b in all_bulls
        if b.get("is_active") and b.get("on_board") and b.get("in_stock", True)
        and not b.get("is_beef") and str(b.get("bull_id")) != "66667"
    ]
    sion_bulls = [b for b in active_board_bulls if b.get("company") == "שיאון"]
    prion_bulls = [b for b in active_board_bulls if b.get("company") == "פריון"]

    recs = []
    stats = {"total": 0, "with_sion_3": 0, "with_fertility_3": 0, "beef_recommended": 0}

    for cow in cows:
        tag = str(cow["farm_tag"])
        insem_cnt = int(cow.get("insem_count") or 0)
        stats["total"] += 1

        def top_3_for_company(pool_bulls: list[dict[str, Any]], comp: str) -> tuple[list[dict[str, Any]], list[str]]:
            tier_bulls = [b for b in pool_bulls if _bull_belongs_to_insem_tier(b, comp, insem_cnt, criteria)]
            # Note: if cheap pool tier is empty (e.g. Prion current board has all bulls >50₪), mark clearly & fallback only check premium or flag beef
            evaluated = []
            for b in tier_bulls:
                f_pct = ped.pair_pct(tag, str(b["bull_id"]), b.get("bull_name"))
                ev = evaluate_pairing(cow, b, criteria, f_pct)
                evaluated.append(ev)
            passed = [e for e in evaluated if e["passed"]]
            passed.sort(
                key=lambda x: (
                    -(x["bull_pi"] if x["bull_pi"] is not None else -1e9),
                    -(x["forecast_ecm"] if x["forecast_ecm"] is not None else -1e9),
                    x["inbreeding_pct"],
                )
            )
            top3 = passed[:3]
            if top3:
                return top3, []
            reasons = []
            if not tier_bulls:
                reasons.append(f"{comp}: אין פרים מתאימים במאגר להז׳ #{insem_cnt + 1} (זול/בשר)")
            else:
                sample_fails = []
                for e in evaluated[:3]:
                    if e["fail_reasons"]:
                        sample_fails.append(f"{e['bull_name']}: {', '.join(e['fail_reasons'][:2])}")
                reasons.append(f"{comp}: פסולי סף ({' · '.join(sample_fails)})")
            return [], reasons

        top_sion, sion_notes = top_3_for_company(sion_bulls, "שיאון")
        top_fert, fert_notes = top_3_for_company(prion_bulls, "פריון")

        if len(top_sion) >= 1:
            stats["with_sion_3"] += 1
        if len(top_fert) >= 1:
            stats["with_fertility_3"] += 1

        beef_rec = (len(top_sion) == 0 or len(top_fert) == 0)
        if not top_sion and not top_fert:
            stats["beef_recommended"] += 1

        recs.append({
            "farm_id": farm_id,
            "farm_tag": tag,
            "gov_id": cow.get("gov_id"),
            "cow_name": None,
            "group_num": cow.get("group_num"),
            "lactation": cow.get("lactation"),
            "cow_pi": round(float(cow["pi_score"]), 1) if cow.get("pi_score") is not None else None,
            "cow_milk_bv": round(float(cow["milk_bv"]), 1) if cow.get("milk_bv") is not None else None,
            "cow_ecm_bv": round(float(cow["ecm_bv"]), 1) if cow.get("ecm_bv") is not None else None,
            "sion_bulls": Json(top_sion),
            "fertility_bulls": Json(top_fert),
            "beef_recommended": bool(beef_rec),
            "beef_reasons": Json(sion_notes + fert_notes),
            "best_sion_bull_id": top_sion[0]["bull_id"] if top_sion else None,
            "best_sion_bull_name": top_sion[0]["bull_name"] if top_sion else "פר בשר",
            "best_fertility_bull_id": top_fert[0]["bull_id"] if top_fert else None,
            "best_fertility_bull_name": top_fert[0]["bull_name"] if top_fert else "פר בשר",
        })

    execute_batch(cur, """
        INSERT INTO mating_recommendations (
            farm_id, farm_tag, gov_id, cow_name, group_num, lactation,
            cow_pi, cow_milk_bv, cow_ecm_bv,
            sion_bulls, fertility_bulls, beef_recommended, beef_reasons,
            best_sion_bull_id, best_sion_bull_name, best_fertility_bull_id, best_fertility_bull_name,
            computed_at
        ) VALUES (
            %(farm_id)s, %(farm_tag)s, %(gov_id)s, %(cow_name)s, %(group_num)s, %(lactation)s,
            %(cow_pi)s, %(cow_milk_bv)s, %(cow_ecm_bv)s,
            %(sion_bulls)s, %(fertility_bulls)s, %(beef_recommended)s, %(beef_reasons)s,
            %(best_sion_bull_id)s, %(best_sion_bull_name)s, %(best_fertility_bull_id)s, %(best_fertility_bull_name)s,
            NOW()
        )
        ON CONFLICT (farm_id, farm_tag) DO UPDATE SET
            gov_id = COALESCE(EXCLUDED.gov_id, mating_recommendations.gov_id),
            group_num = COALESCE(EXCLUDED.group_num, mating_recommendations.group_num),
            lactation = COALESCE(EXCLUDED.lactation, mating_recommendations.lactation),
            cow_pi = EXCLUDED.cow_pi,
            cow_milk_bv = EXCLUDED.cow_milk_bv,
            cow_ecm_bv = EXCLUDED.cow_ecm_bv,
            sion_bulls = EXCLUDED.sion_bulls,
            fertility_bulls = EXCLUDED.fertility_bulls,
            beef_recommended = EXCLUDED.beef_recommended,
            beef_reasons = EXCLUDED.beef_reasons,
            best_sion_bull_id = EXCLUDED.best_sion_bull_id,
            best_sion_bull_name = EXCLUDED.best_sion_bull_name,
            best_fertility_bull_id = EXCLUDED.best_fertility_bull_id,
            best_fertility_bull_name = EXCLUDED.best_fertility_bull_name,
            computed_at = NOW();
    """, recs, page_size=200)

    active_tags = [r["farm_tag"] for r in recs]
    if active_tags:
        cur.execute(
            "DELETE FROM mating_recommendations WHERE farm_id = %s AND NOT (farm_tag = ANY(%s));",
            (farm_id, active_tags),
        )
    else:
        cur.execute("DELETE FROM mating_recommendations WHERE farm_id = %s;", (farm_id,))

    conn.commit()
    invalidate_mating_catalog_cache(farm_id)
    return stats


def _infer_sion_pool(row: dict[str, Any], bid: str) -> tuple[str, str]:
    """Classify SION board bull as Israeli cheap pool (9xxx / local) vs imported premium pool."""
    meshek = str(row.get("MeshekAm") or "").strip()
    status_par = str(row.get("StatusPar") or "").strip()
    if meshek or status_par or re.fullmatch(r"9\d{3}", bid):
        noa_st = "צעיר-מבטיח" if ("ג'נומיק" in status_par or "גנומי" in status_par) else "נבחן"
        return "cheap", noa_st
    return "premium", "יבוא חלב"


def sync_sion_board_live(conn, farm_id: str, url: str = DEFAULT_SION_URL) -> dict[str, Any]:
    """Pull live Sion board from akol.co.il and update bull_catalog with all proof metrics."""
    r = httpx.get(url, headers={"User-Agent": "BakAI-II/2.0"}, timeout=45)
    r.raise_for_status()
    payload = r.json()
    rows = payload.get("Data") or []
    cur = conn.cursor()

    cur.execute(
        "SELECT bull_id, on_board, raw_payload FROM bull_catalog WHERE farm_id = %s AND company = 'שיאון';",
        (farm_id,),
    )
    prev_map = {str(x["bull_id"]).strip(): x for x in cur.fetchall()}

    live_ids: list[str] = []
    added_ids: list[str] = []
    for row in rows:
        bid = str(row.get("BullNo") or "").strip()
        if not bid:
            continue
        live_ids.append(bid)
        if bid not in prev_map or not prev_map[bid].get("on_board"):
            added_ids.append(bid)
        bname = " ".join(str(row.get("BullName") or bid).split())
        sire = " ".join(str(row.get("BullFather") or "").split()) or None
        mgs = " ".join(str(row.get("BullMather") or "").split()) or None
        milk = _numf(row.get("Milk"))
        fat = _numf(row.get("Fat"))
        fat_pct = _numf(row.get("FatPercent"))
        prot = _numf(row.get("Protein"))
        prot_pct = _numf(row.get("ProteinPercent"))
        ecm = _numf(row.get("Hamam"))
        pi = _numf(row.get("ProductIndex"))
        if ecm is not None and milk is not None:
            pi_calc = 2.0 * ecm - milk
        else:
            pi_calc = pi
        fert = _numf(row.get("FertilityBanot"))
        lartas = _numf(row.get("Lartas"))
        calving_ease = _numf(row.get("HamlatotMaavaAmlataKasha"))
        sion_pool, noa_status = _infer_sion_pool(row, bid)

        prev_rp = dict((prev_map.get(bid) or {}).get("raw_payload") or {})
        merged_rp = {
            **prev_rp,
            "sion_pool": sion_pool,
            "noa_status": noa_status,
            "board_synced_at": dt.datetime.now().isoformat(),
            "raw": row,
        }

        cur.execute("""
            INSERT INTO bull_catalog (
                farm_id, bull_id, bull_name, company, is_dairy, is_beef, is_active, on_board,
                sire_name, mgs_name, milk_bv, fat_bv, fat_pct_bv, protein_bv, protein_pct_bv,
                ecm_bv, pi_score, fertility_index, scs_score, calving_ease,
                in_stock, source, raw_payload
            ) VALUES (
                %s, %s, %s, 'שיאון', TRUE, FALSE, TRUE, TRUE,
                %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s,
                TRUE, 'sion_board_live', %s
            )
            ON CONFLICT (farm_id, bull_id) DO UPDATE SET
                bull_name = EXCLUDED.bull_name,
                company = 'שיאון',
                is_active = TRUE,
                on_board = TRUE,
                sire_name = COALESCE(EXCLUDED.sire_name, bull_catalog.sire_name),
                mgs_name = COALESCE(EXCLUDED.mgs_name, bull_catalog.mgs_name),
                milk_bv = COALESCE(EXCLUDED.milk_bv, bull_catalog.milk_bv),
                fat_bv = COALESCE(EXCLUDED.fat_bv, bull_catalog.fat_bv),
                fat_pct_bv = COALESCE(EXCLUDED.fat_pct_bv, bull_catalog.fat_pct_bv),
                protein_bv = COALESCE(EXCLUDED.protein_bv, bull_catalog.protein_bv),
                protein_pct_bv = COALESCE(EXCLUDED.protein_pct_bv, bull_catalog.protein_pct_bv),
                ecm_bv = COALESCE(EXCLUDED.ecm_bv, bull_catalog.ecm_bv),
                pi_score = COALESCE(EXCLUDED.pi_score, bull_catalog.pi_score),
                fertility_index = COALESCE(EXCLUDED.fertility_index, bull_catalog.fertility_index),
                scs_score = COALESCE(EXCLUDED.scs_score, bull_catalog.scs_score),
                calving_ease = COALESCE(EXCLUDED.calving_ease, bull_catalog.calving_ease),
                raw_payload = EXCLUDED.raw_payload,
                source = 'sion_board_live',
                updated_at = NOW();
        """, (
            farm_id, bid, bname, sire, mgs, milk, fat, fat_pct, prot, prot_pct,
            ecm, pi_calc, fert, lartas, calving_ease, Json(merged_rp),
        ))
    removed_ids: list[str] = []
    if live_ids:
        cur.execute("""
            UPDATE bull_catalog
            SET on_board = FALSE, updated_at = NOW()
            WHERE farm_id = %s AND company = 'שיאון' AND on_board = TRUE AND NOT (bull_id = ANY(%s))
            RETURNING bull_id;
        """, (farm_id, live_ids))
        removed_ids = [str(x["bull_id"]) for x in cur.fetchall()]
    conn.commit()
    invalidate_mating_catalog_cache(farm_id)
    return {
        "company": "שיאון",
        "synced_count": len(live_ids),
        "added_count": len(added_ids),
        "added_ids": added_ids,
        "removed_count": len(removed_ids),
        "removed_ids": removed_ids,
    }


def parse_and_sync_prion_html(conn, farm_id: str, html_or_url: str) -> dict[str, Any]:
    """Pull Prion board from OneDrive/web share URL or parse uploaded HTML containing const DATA = [...]."""
    raw = html_or_url.strip()
    html_text = raw
    if raw.startswith("http"):
        # Always persist the configured board URL first
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO mating_criteria (farm_id, perion_board_url)
            VALUES (%s, %s)
            ON CONFLICT (farm_id) DO UPDATE SET perion_board_url = EXCLUDED.perion_board_url, updated_at = NOW();
        """, (farm_id, raw))
        conn.commit()

        fetched = None
        clean_no_q = raw.split("?", 1)[0]
        candidates = []
        for base_u in (clean_no_q, raw):
            b64 = base64.urlsafe_b64encode(base_u.encode()).decode().rstrip("=")
            candidates.append(f"https://graph.microsoft.com/v1.0/shares/u!{b64}/driveItem/content")
        candidates.append(raw + ("&download=1" if "?" in raw else "?download=1"))
        candidates.append(raw)
        with httpx.Client(follow_redirects=True, timeout=30, headers={"User-Agent": "Mozilla/5.0"}) as cli:
            for cand in candidates:
                try:
                    r = cli.get(cand)
                    if r.status_code == 200 and "const DATA" in r.text:
                        fetched = r.text
                        break
                except Exception:
                    pass
        if not fetched:
            raise ValueError(
                "הקישור של OneDrive נשמר בהצלחה, אך OneDrive של פריון מפנה לעמוד צפייה אינטראקטיבי ואינו מאפשר הורדה אוטומטית ישירה לשרת. הורד את קובץ ה-HTML מתוך הקישור בדפדפן והעלה אותו כאן דרך כפתור 'העלה HTML'."
            )
        html_text = fetched

    m = re.search(r"const DATA\s*=\s*(\[.*?\]);\s*\n", html_text, re.DOTALL)
    if not m:
        raise ValueError("לא נמצא const DATA = [...] בקובץ לוח פריון")
    bulls_data = json.loads(m.group(1))
    cur = conn.cursor()
    live_ids: list[str] = []
    for row in bulls_data:
        bid = str(row.get('מספר ס"ע') or row.get("code") or "").strip()
        if not bid:
            continue
        live_ids.append(bid)
        bname = " ".join(str(row.get("שם הפר") or bid).split())
        is_sexed = str(row.get("ממוינת") or "").strip() == "✓"
        sire = " ".join(str(row.get("אב הפר") or "").split()) or None
        mgs = " ".join(str(row.get("אב האם") or "").split()) or None
        cur.execute("""
            INSERT INTO bull_catalog (
                farm_id, bull_id, bull_name, company, is_dairy, is_beef, is_active, on_board, is_sexed,
                sire_name, mgs_name, fertility_index, scs_score, calving_ease, source, raw_payload
            ) VALUES (
                %s, %s, %s, 'פריון', TRUE, FALSE, TRUE, TRUE, %s,
                %s, %s, %s, %s, %s, 'prion_board_live', %s
            )
            ON CONFLICT (farm_id, bull_id) DO UPDATE SET
                bull_name = EXCLUDED.bull_name,
                company = 'פריון',
                is_active = TRUE,
                on_board = TRUE,
                is_sexed = EXCLUDED.is_sexed,
                sire_name = COALESCE(bull_catalog.sire_name, EXCLUDED.sire_name),
                mgs_name = COALESCE(bull_catalog.mgs_name, EXCLUDED.mgs_name),
                source = 'prion_board_live',
                updated_at = NOW();
        """, (
            farm_id, bid, bname, is_sexed, sire, mgs,
            _numf(row.get("התעברות פרות CCR")),
            _numf(row.get("רת\"ס SCS")),
            _numf(row.get("המלטה קשה SCE")),
            Json({"naab": row.get("NAAB #"), "price": PRION_DEFAULT_PRICES.get(bid), "raw": row}),
        ))
    if live_ids:
        cur.execute("""
            UPDATE bull_catalog
            SET on_board = FALSE, updated_at = NOW()
            WHERE farm_id = %s AND company = 'פריון' AND NOT (bull_id = ANY(%s));
        """, (farm_id, live_ids))
    if raw.startswith("http"):
        cur.execute("""
            INSERT INTO mating_criteria (farm_id, perion_board_url)
            VALUES (%s, %s)
            ON CONFLICT (farm_id) DO UPDATE SET perion_board_url = EXCLUDED.perion_board_url, updated_at = NOW();
        """, (farm_id, raw))
    conn.commit()
    return {"company": "פריון", "synced_count": len(live_ids)}


def ensure_cow_pedigree_merits_schema(cur) -> None:
    """Idempotently add extended_traits column to cow_pedigree_merits on existing farm DBs."""
    cur.execute(
        "ALTER TABLE cow_pedigree_merits ADD COLUMN IF NOT EXISTS extended_traits JSONB NOT NULL DEFAULT '{}'::jsonb;"
    )


def extract_noa_proof_date(columns: list[Any] | tuple[Any, ...]) -> str | None:
    """Extract DD/MM/YYYY proof date from the NOA cow genetic merits workbook title."""
    for c in columns or ():
        m = re.search(r"(\d{2}/\d{2}/\d{4})", str(c or ""))
        if m:
            return m.group(1)
    return None


def parse_noa_cow_est_row(r: list[Any] | tuple[Any, ...], proof_date: str | None = None) -> dict[str, Any] | None:
    """Parse one row of NOA 'אומדני הורשה ושיפוט' Excel export into cow_pedigree_merits fields + extended_traits."""
    ft = str(r[1] or r[0] or "").strip() if len(r) > 1 else ""
    if not ft or ft in ("מספר בן בקר", "זהוי פרה"):
        return None
    milk = _numf(r[7] if len(r) > 7 else None)
    ecm = _numf(r[13] if len(r) > 13 else None)
    pi = (2.0 * ecm - milk) if (ecm is not None and milk is not None) else None
    lact = int(_numf(r[3]) or 0) if len(r) > 3 and _numf(r[3]) is not None else None
    calc_type = " ".join(str(r[4] or "").split()) or None if len(r) > 4 else None
    ext: dict[str, Any] = {}
    if proof_date:
        ext["proof_date"] = proof_date
    if calc_type:
        ext["calc_type"] = calc_type
    trait_idx_map = {
        "kbs": 5,
        "fat_pct_bv": 9,
        "protein_pct_bv": 11,
        "scs_bv": 12,
        "ati_score": 14,
        "udder_score": 15,
        "feet_legs_score": 16,
        "fertility_bv": 20,
        "survival_bv": 21,
        "persistency_bv": 22,
        "stillbirth_bv": 24,
        "body_size_score": 25,
    }
    for key, idx in trait_idx_map.items():
        if len(r) > idx:
            val = _numf(r[idx])
            if val is not None:
                ext[key] = val
    return {
        "farm_tag": ft,
        "gov_id": str(r[0] or ft).strip(),
        "lactation": lact,
        "is_heifer": (lact == 0) if lact is not None else False,
        "dam_gov_id": " ".join(str(r[17] or "").split()) or None if len(r) > 17 else None,
        "sire_name": " ".join(str(r[18] or "").split()) or None if len(r) > 18 else None,
        "mgs_name": " ".join(str(r[19] or "").split()) or None if len(r) > 19 else None,
        "milk_bv": milk,
        "fat_bv": _numf(r[8] if len(r) > 8 else None),
        "protein_bv": _numf(r[10] if len(r) > 10 else None),
        "ecm_bv": ecm,
        "pi_score": pi,
        "calving_ease": _numf(r[23] if len(r) > 23 else None),
        "extended_traits": ext,
    }


def import_noa_excel_bytes(conn, farm_id: str, kind: str, content: bytes) -> dict[str, Any]:
    """Import NOA prion_bulls_est.xlsx or prion_cows_est.xlsx directly from uploaded bytes."""
    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tf:
        tf.write(content)
        tmp_path = tf.name
    df = None
    try:
        df = fastexcel.read_excel(tmp_path).load_sheet(0).to_polars()
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass

    cur = conn.cursor()
    updated = 0
    if kind == "bulls":
        rows = []
        for r in df.iter_rows():
            bid = str(r[3] or "").strip() if len(r) > 3 else ""
            if not bid or bid == "מספר פר":
                continue
            bname = " ".join(str(r[2] or bid).split())
            milk, ecm = _numf(r[11]), _numf(r[17])
            pi = (2.0 * ecm - milk) if (ecm is not None and milk is not None) else None
            rows.append((
                farm_id, bid, bname,
                " ".join(str(r[5] or "").split()) or None,
                " ".join(str(r[6] or "").split()) or None,
                milk, _numf(r[12]), _numf(r[13]), _numf(r[14]), _numf(r[15]),
                ecm, pi, _numf(r[21]), _numf(r[16]), _numf(r[25]),
            ))
        execute_batch(cur, """
            INSERT INTO bull_catalog (
                farm_id, bull_id, bull_name, sire_name, mgs_name,
                milk_bv, fat_bv, fat_pct_bv, protein_bv, protein_pct_bv,
                ecm_bv, pi_score, fertility_index, scs_score, calving_ease, source
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'noa_bulls_est_upload')
            ON CONFLICT (farm_id, bull_id) DO UPDATE SET
                sire_name = COALESCE(EXCLUDED.sire_name, bull_catalog.sire_name),
                mgs_name = COALESCE(EXCLUDED.mgs_name, bull_catalog.mgs_name),
                milk_bv = EXCLUDED.milk_bv, fat_bv = EXCLUDED.fat_bv, fat_pct_bv = EXCLUDED.fat_pct_bv,
                protein_bv = EXCLUDED.protein_bv, protein_pct_bv = EXCLUDED.protein_pct_bv,
                ecm_bv = EXCLUDED.ecm_bv, pi_score = EXCLUDED.pi_score,
                fertility_index = EXCLUDED.fertility_index, scs_score = EXCLUDED.scs_score,
                calving_ease = EXCLUDED.calving_ease, updated_at = NOW();
        """, rows, page_size=400)
        updated = len(rows)
    else:
        ensure_cow_pedigree_merits_schema(cur)
        proof_dt = extract_noa_proof_date(df.columns)
        rows = []
        for r in df.iter_rows():
            parsed = parse_noa_cow_est_row(r, proof_date=proof_dt)
            if not parsed:
                continue
            rows.append((
                farm_id, parsed["farm_tag"], parsed["gov_id"], parsed["lactation"], parsed["is_heifer"],
                parsed["dam_gov_id"], parsed["sire_name"], parsed["mgs_name"],
                parsed["milk_bv"], parsed["fat_bv"], parsed["protein_bv"], parsed["ecm_bv"],
                parsed["pi_score"], parsed["calving_ease"], Json(parsed["extended_traits"]),
            ))
        execute_batch(cur, """
            INSERT INTO cow_pedigree_merits (
                farm_id, farm_tag, gov_id, lactation, is_heifer,
                dam_gov_id, sire_name, mgs_name,
                milk_bv, fat_bv, protein_bv, ecm_bv, pi_score, calving_ease, extended_traits, source
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'noa_cows_est_upload')
            ON CONFLICT (farm_id, farm_tag) DO UPDATE SET
                gov_id = EXCLUDED.gov_id, lactation = EXCLUDED.lactation,
                dam_gov_id = COALESCE(EXCLUDED.dam_gov_id, cow_pedigree_merits.dam_gov_id),
                sire_name = COALESCE(EXCLUDED.sire_name, cow_pedigree_merits.sire_name),
                mgs_name = COALESCE(EXCLUDED.mgs_name, cow_pedigree_merits.mgs_name),
                milk_bv = EXCLUDED.milk_bv, fat_bv = EXCLUDED.fat_bv, protein_bv = EXCLUDED.protein_bv,
                ecm_bv = EXCLUDED.ecm_bv, pi_score = EXCLUDED.pi_score, calving_ease = EXCLUDED.calving_ease,
                extended_traits = COALESCE(cow_pedigree_merits.extended_traits, '{}'::jsonb) || EXCLUDED.extended_traits,
                source = EXCLUDED.source,
                updated_at = NOW();
        """, rows, page_size=300)
        updated = len(rows)

    conn.commit()
    try:
        del df
    except Exception:
        pass
    gc.collect()
    return {"kind": kind, "rows_imported": updated}


_MATING_CATALOG_CACHE: dict[str, tuple[float, dict[str, Any], list[dict[str, Any]], "PedigreeEngine"]] = {}
_MATING_CATALOG_LOCK = threading.Lock()
_PEDIGREE_ONLY_CACHE: dict[str, tuple[float, "PedigreeEngine"]] = {}


def invalidate_mating_catalog_cache(farm_id: str | None = None) -> None:
    """Clear cached farm bull catalog & pedigree engine after uploads/edits."""
    with _MATING_CATALOG_LOCK:
        if farm_id:
            _MATING_CATALOG_CACHE.pop(str(farm_id), None)
            _PEDIGREE_ONLY_CACHE.pop(str(farm_id), None)
        else:
            _MATING_CATALOG_CACHE.clear()
            _PEDIGREE_ONLY_CACHE.clear()


def _prune_mating_cache(cache_dict: dict[str, Any], now_m: float, max_entries: int = 6, ttl_sec: float = 120.0) -> None:
    expired = [k for k, v in cache_dict.items() if (now_m - v[0]) >= ttl_sec]
    for k in expired:
        cache_dict.pop(k, None)
    while len(cache_dict) >= max_entries:
        oldest_k = min(cache_dict.items(), key=lambda kv: kv[1][0])[0]
        cache_dict.pop(oldest_k, None)


def _build_pedigree_engine_slim(cur, farm_id: str) -> "PedigreeEngine":
    cur.execute("SELECT bull_id, bull_name, sire_id, sire_name, mgs_id, mgs_name FROM bull_catalog WHERE farm_id=%s;", (farm_id,))
    ped_bulls = [dict(r) for r in cur.fetchall()]
    cur.execute("SELECT farm_tag, gov_id, dam_gov_id, sire_id, sire_name, mgs_id, mgs_name FROM cow_pedigree_merits WHERE farm_id=%s;", (farm_id,))
    ped_cows = [dict(r) for r in cur.fetchall()]
    ped = PedigreeEngine(ped_bulls, ped_cows)
    del ped_bulls, ped_cows
    return ped


def get_pedigree_engine_cached(cur, farm_id: str) -> "PedigreeEngine":
    """Return shared, memory-slim PedigreeEngine for a farm (used by both mating & insem APIs)."""
    now_m = time.monotonic()
    with _MATING_CATALOG_LOCK:
        cat_hit = _MATING_CATALOG_CACHE.get(farm_id)
        if cat_hit and (now_m - cat_hit[0]) < 120.0:
            return cat_hit[3]
        ped_hit = _PEDIGREE_ONLY_CACHE.get(farm_id)
        if ped_hit and (now_m - ped_hit[0]) < 120.0:
            return ped_hit[1]
    ped = _build_pedigree_engine_slim(cur, farm_id)
    now_store = time.monotonic()
    with _MATING_CATALOG_LOCK:
        _prune_mating_cache(_PEDIGREE_ONLY_CACHE, now_store)
        _PEDIGREE_ONLY_CACHE[farm_id] = (now_store, ped)
    return ped


def _get_mating_catalog_cached(cur, farm_id: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], "PedigreeEngine"]:
    now_m = time.monotonic()
    with _MATING_CATALOG_LOCK:
        hit = _MATING_CATALOG_CACHE.get(farm_id)
        if hit and (now_m - hit[0]) < 120.0:
            return hit[1], hit[2], [], hit[3]
        ped_hit = _PEDIGREE_ONLY_CACHE.get(farm_id)
        ped = ped_hit[1] if (ped_hit and (now_m - ped_hit[0]) < 120.0) else None
    criteria, _, _ = load_farm_criteria(cur, farm_id)
    # Only cache active/board/beef bulls with slim raw_payload fields (avoids pinning 8,100 full JSONB payloads in RAM)
    cur.execute("""
        SELECT bull_id, bull_name, company, is_dairy, is_beef, is_active, on_board, is_sexed,
               sire_id, sire_name, mgs_id, mgs_name, milk_bv, fat_bv, fat_pct_bv,
               protein_bv, protein_pct_bv, ecm_bv, pi_score, fertility_index, scs_score,
               calving_ease, in_stock,
               jsonb_build_object(
                   'naab', raw_payload->>'naab',
                   'tpi', raw_payload->'tpi',
                   'nm_usd', raw_payload->'nm_usd',
                   'sion_pool', raw_payload->>'sion_pool',
                   'pool', raw_payload->>'pool',
                   'price', raw_payload->'price',
                   'noa_status', raw_payload->>'noa_status'
               ) AS raw_payload
        FROM bull_catalog
        WHERE farm_id=%s
          AND is_active=TRUE
          AND (on_board=TRUE OR is_beef=TRUE OR bull_id='66667');
    """, (farm_id,))
    active_bulls = [dict(r) for r in cur.fetchall()]
    if ped is None:
        ped = _build_pedigree_engine_slim(cur, farm_id)
    now_store = time.monotonic()
    with _MATING_CATALOG_LOCK:
        _prune_mating_cache(_MATING_CATALOG_CACHE, now_store)
        _MATING_CATALOG_CACHE[farm_id] = (now_store, criteria, active_bulls, ped)
        _PEDIGREE_ONLY_CACHE.pop(farm_id, None)
    return criteria, active_bulls, [], ped


def build_cow_genetics_mating(cur, farm_id: str, farm_tag: str, insem_count: int | None = None) -> dict[str, Any]:
    """Return full genetics, pedigree, criteria, saved 3+3 recommendations, and ALL mating modes with extended params."""
    tag = str(farm_tag).strip()
    criteria, all_bulls, _all_cows, ped = _get_mating_catalog_cached(cur, farm_id)

    cur.execute("SELECT * FROM cow_pedigree_merits WHERE farm_id=%s AND farm_tag=%s;", (farm_id, tag))
    cpm = cur.fetchone()
    cow_m = dict(cpm) if cpm else {"farm_tag": tag}

    cur.execute("SELECT * FROM mating_recommendations WHERE farm_id=%s AND farm_tag=%s;", (farm_id, tag))
    rec_row = cur.fetchone()
    rec = dict(rec_row) if rec_row else None
    if rec and rec.get("computed_at"):
        rec["computed_at"] = rec["computed_at"].isoformat()
    board_bulls = [
        b for b in all_bulls
        if b.get("is_active") and b.get("on_board") and b.get("in_stock", True)
        and not b.get("is_beef") and str(b.get("bull_id")) != "66667"
    ]
    beef_bulls = [b for b in all_bulls if b.get("is_active") and (b.get("is_beef") or str(b.get("bull_id")) == "66667")]

    def _ext_eval(b: dict[str, Any]) -> dict[str, Any]:
        f_pct = ped.pair_pct(tag, str(b["bull_id"]), b.get("bull_name"))
        ev = evaluate_pairing(cow_m, b, criteria, f_pct)
        rp = b.get("raw_payload") or {}
        ev.update({
            "sire_name": b.get("sire_name"),
            "mgs_name": b.get("mgs_name"),
            "fat_pct_bv": _numf(b.get("fat_pct_bv")),
            "protein_pct_bv": _numf(b.get("protein_pct_bv")),
            "fat_bv": _numf(b.get("fat_bv")),
            "protein_bv": _numf(b.get("protein_bv")),
            "fertility_index": _numf(b.get("fertility_index")),
            "scs_score": _numf(b.get("scs_score")),
            "calving_ease": _numf(b.get("calving_ease")),
            "naab": rp.get("naab"),
            "tpi": rp.get("tpi"),
            "nm_usd": rp.get("nm_usd"),
            "sion_pool": rp.get("sion_pool"),
        })
        return ev

    evaluated_board = [_ext_eval(b) for b in board_bulls]
    evaluated_board.sort(key=lambda x: (0 if x["passed"] else 1, -(x["bull_pi"] if x["bull_pi"] is not None else -1e9), x["inbreeding_pct"]))

    sion_all = [x for x in evaluated_board if x["company"] == "שיאון"]
    prion_all = [x for x in evaluated_board if x["company"] == "פריון"]
    sion_cheap = [x for x in sion_all if x.get("sion_pool") == "cheap" or x.get("pool") == "cheap"]
    prion_cheap_limit = float(criteria.get("cheap_pool_price_limit") or 50.0)
    prion_cheap = [x for x in prion_all if x.get("price") is not None and float(x["price"]) < prion_cheap_limit]
    sexed_all = [x for x in evaluated_board if x.get("is_sexed")]

    beef_list = [
        {
            "bull_id": str(bb["bull_id"]),
            "bull_name": str(bb["bull_name"]),
            "company": "בשר",
            "is_beef": True,
            "sire_name": bb.get("sire_name"),
            "passed": True,
            "fail_reasons": [],
        }
        for bb in beef_bulls[:10]
    ]

    for k in ("milk_bv", "fat_bv", "protein_bv", "ecm_bv", "pi_score", "calving_ease", "proven_305_milk", "proven_305_ecm"):
        if cow_m.get(k) is not None:
            cow_m[k] = float(cow_m[k])

    ext_traits = cow_m.get("extended_traits") if isinstance(cow_m.get("extended_traits"), dict) else {}

    return {
        "farm_tag": tag,
        "insem_count": insem_count,
        "pedigree": {
            "gov_id": cow_m.get("gov_id"),
            "dam_gov_id": cow_m.get("dam_gov_id"),
            "sire_id": cow_m.get("sire_id"),
            "sire_name": cow_m.get("sire_name"),
            "mgs_id": cow_m.get("mgs_id"),
            "mgs_name": cow_m.get("mgs_name"),
            "is_heifer": bool(cow_m.get("is_heifer")),
            "lactation": cow_m.get("lactation"),
        },
        "merits": {
            "milk_bv": cow_m.get("milk_bv"),
            "fat_bv": cow_m.get("fat_bv"),
            "protein_bv": cow_m.get("protein_bv"),
            "fat_pct_bv": ext_traits.get("fat_pct_bv"),
            "protein_pct_bv": ext_traits.get("protein_pct_bv"),
            "scs_bv": ext_traits.get("scs_bv"),
            "fertility_bv": ext_traits.get("fertility_bv"),
            "survival_bv": ext_traits.get("survival_bv"),
            "persistency_bv": ext_traits.get("persistency_bv"),
            "stillbirth_bv": ext_traits.get("stillbirth_bv"),
            "ati_score": ext_traits.get("ati_score"),
            "udder_score": ext_traits.get("udder_score"),
            "feet_legs_score": ext_traits.get("feet_legs_score"),
            "body_size_score": ext_traits.get("body_size_score"),
            "calc_type": ext_traits.get("calc_type"),
            "proof_date": ext_traits.get("proof_date"),
            "ecm_bv": cow_m.get("ecm_bv"),
            "pi_score": cow_m.get("pi_score"),
            "calving_ease": cow_m.get("calving_ease"),
            "proven_305_milk": cow_m.get("proven_305_milk"),
            "proven_305_ecm": cow_m.get("proven_305_ecm"),
            "production_potential": ext_traits.get("production_potential"),
            "source": cow_m.get("source"),
            "updated_at": cow_m["updated_at"].isoformat() if cow_m.get("updated_at") else None,
        },
        "criteria": criteria,
        "current_recommendation": rec,
        "mating_modes": {
            "sion_premium": sion_all,
            "sion_cheap": sion_cheap,
            "prion_premium": prion_all,
            "prion_cheap": prion_cheap,
            "sexed": sexed_all,
            "beef": beef_list,
        },
    }
