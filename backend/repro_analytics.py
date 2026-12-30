"""Deterministic Reproduction, Conception Rate, Pregnancy Retention & Calf Sex Analytics for BakAI-II.

Solves systemic NOA events_ledger pitfalls across all farms:
  1. Filters strictly to canonical NOA_INSEM / NOA_CALVINGS / NOA_ABORTIONS / NOA_EXITS rows
     (excludes duplicate summary rows from NOA_ALLEVENTS which lack lactation/sexed/preg-check fields).
  2. Deduplicates multiple historical snapshots of the same insemination (created when NOA later
     populates `בד הריון` from '' to '+' or '-'), always preferring non-empty pregnancy check results
     and the latest snapshot.
  3. Computes dairy-standard true conception rate (counting cows/heifers that returned to heat and
     were re-inseminated with blank `בד הריון`, while excluding recent <45-day unchecked inseminations).
  4. Computes statistically unbiased right-censored pregnancy retention to calving (separating the
     mature gestation cohort `insem_date <= as_of_date - 290d` from ongoing pregnancies not yet due).
  5. Counts calf sex distribution accurately from both `מין 1` and `מין 2` (`נ` female vs `ז` male),
     including twin calvings and live-birth status.
"""
from __future__ import annotations

import datetime as dt
import json
from collections import Counter, defaultdict
from typing import Any

from backend.chat_vet_tools import _require_explicit_farm_id


def _norm_int_str(v: Any) -> str:
    if v is None:
        return ""
    s = str(v).strip()
    if s.endswith(".0"):
        s = s[:-2]
    return s


def _parse_iso_date(v: Any) -> dt.date | None:
    if v is None or v == "":
        return None
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    s = str(v).strip()
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y", "%d/%m/%y", "%d.%m.%Y"):
        try:
            return dt.datetime.strptime(s[:19], fmt).date()
        except Exception:
            pass
    try:
        return dt.date.fromisoformat(s[:10])
    except Exception:
        return None


def _pct(num: int, den: int) -> float | None:
    if den <= 0:
        return None
    return round(100.0 * num / den, 1)


def _compute_bucket_stats(
    sub_insems: list[dict[str, Any]],
    *,
    as_of_date: dt.date,
    all_insem_by_cow: dict[str, list[dict[str, Any]]],
    calv_by_cow: dict[str, list[dict[str, Any]]],
    ab_by_cow: dict[str, list[dict[str, Any]]],
    ex_by_cow: dict[str, list[dict[str, Any]]],
    include_abortion_list: bool = True,
) -> dict[str, Any]:
    gestation_cutoff = as_of_date - dt.timedelta(days=290)

    n_total = len(sub_insems)
    n_pos = 0
    n_neg = 0
    n_blank_recent = 0
    n_blank_reinsem = 0
    n_blank_calved = 0
    n_blank_other = 0

    diag_preg_rows: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
    all_calved_rows: list[tuple[dict[str, Any], dict[str, Any]]] = []

    for r in sub_insems:
        cid = r["animal_uuid"]
        idate = r["insem_date"]
        pc = r["preg_check"]

        # Match calving within 240..305 days where no later insemination is also within 240..305 days
        matched_calv = None
        for cv in calv_by_cow.get(cid, ()):
            diff = (cv["event_date"] - idate).days
            if 240 <= diff <= 305:
                has_later_better = any(
                    r2["insem_date"] > idate and 240 <= (cv["event_date"] - r2["insem_date"]).days <= 305
                    for r2 in all_insem_by_cow.get(cid, ())
                )
                if not has_later_better:
                    matched_calv = cv
                    break

        if matched_calv is not None:
            all_calved_rows.append((r, matched_calv))

        if pc in ("+", "הרה", "הריון", "חיובי"):
            n_pos += 1
            diag_preg_rows.append((r, matched_calv))
        elif pc in ("-", "ריקה", "שלילי"):
            n_neg += 1
        else:
            has_reinsem = any(
                0 < (r2["insem_date"] - idate).days <= 120
                for r2 in all_insem_by_cow.get(cid, ())
            )
            if matched_calv is not None:
                n_blank_calved += 1
            elif has_reinsem:
                n_blank_reinsem += 1
            elif (as_of_date - idate).days < 45:
                n_blank_recent += 1
            else:
                n_blank_other += 1

    effective_conceived = n_pos + n_blank_calved
    mature_inseminations = n_total - n_blank_recent
    known_outcome_inseminations = n_pos + n_neg + n_blank_reinsem + n_blank_calved

    # Pregnancy retention split cleanly into mature (insem_date <= as_of - 290d) vs ongoing
    def _empty_ret() -> dict[str, Any]:
        return {
            "diagnosed_pregnant": 0,
            "calved": 0,
            "aborted": 0,
            "reinsem_loss": 0,
            "exited_while_pregnant": 0,
            "still_pregnant_not_due": 0,
            "unresolved": 0,
            "aborted_cases": [],
        }

    ret_mature = _empty_ret()
    ret_ongoing = _empty_ret()

    sex_from_diag = Counter()
    live_sex_from_diag = Counter()
    diag_calvings_count = 0

    for r, matched_calv in diag_preg_rows:
        cid = r["animal_uuid"]
        idate = r["insem_date"]
        is_mature = idate <= gestation_cutoff
        bucket = ret_mature if is_mature else ret_ongoing
        bucket["diagnosed_pregnant"] += 1

        if matched_calv is not None:
            bucket["calved"] += 1
            diag_calvings_count += 1
            for mk, gk in (("sex1", "fate1"), ("sex2", "fate2")):
                mv = matched_calv.get(mk, "")
                gv = matched_calv.get(gk, "")
                if mv:
                    sex_from_diag[mv] += 1
                    if "חי" in gv:
                        live_sex_from_diag[mv] += 1
            continue

        ab = next(
            (a for a in ab_by_cow.get(cid, ()) if 25 <= (a["event_date"] - idate).days <= 295),
            None,
        )
        if ab is not None:
            bucket["aborted"] += 1
            if include_abortion_list and len(bucket["aborted_cases"]) < 25:
                bucket["aborted_cases"].append({
                    "cow_tag": r["farm_tag"],
                    "insem_date": idate.isoformat(),
                    "abortion_date": ab["event_date"].isoformat(),
                    "gestation_days": (ab["event_date"] - idate).days,
                })
            continue

        reins = next(
            (r2 for r2 in all_insem_by_cow.get(cid, ()) if 35 <= (r2["insem_date"] - idate).days <= 295),
            None,
        )
        if reins is not None:
            bucket["reinsem_loss"] += 1
            continue

        ex = next(
            (e for e in ex_by_cow.get(cid, ()) if 0 <= (e["event_date"] - idate).days <= 300),
            None,
        )
        if ex is not None:
            bucket["exited_while_pregnant"] += 1
            continue

        if not is_mature:
            bucket["still_pregnant_not_due"] += 1
        else:
            bucket["unresolved"] += 1

    # Add retention percentages
    m_n = ret_mature["diagnosed_pregnant"]
    m_no_exit = m_n - ret_mature["exited_while_pregnant"]
    ret_mature["retention_to_calving_pct"] = _pct(ret_mature["calved"], m_n)
    ret_mature["retention_excl_exits_pct"] = _pct(ret_mature["calved"], m_no_exit)
    ret_mature["abortion_rate_pct"] = _pct(ret_mature["aborted"], m_n)

    o_n = ret_ongoing["diagnosed_pregnant"]
    ret_ongoing["aborted_so_far_pct"] = _pct(ret_ongoing["aborted"], o_n)

    if not include_abortion_list:
        ret_mature.pop("aborted_cases", None)
        ret_ongoing.pop("aborted_cases", None)

    # All matched calvings sex distribution (including rare calvings where '+' wasn't recorded)
    sex_all = Counter()
    for _, mc in all_calved_rows:
        for mk in ("sex1", "sex2"):
            mv = mc.get(mk, "")
            if mv:
                sex_all[mv] += 1

    diag_f = int(sex_from_diag.get("נ", 0))
    diag_m = int(sex_from_diag.get("ז", 0))
    diag_other = sum(v for k, v in sex_from_diag.items() if k not in ("נ", "ז"))
    diag_tot = diag_f + diag_m

    all_f = int(sex_all.get("נ", 0))
    all_m = int(sex_all.get("ז", 0))
    all_tot = all_f + all_m

    return {
        "total_inseminations": n_total,
        "mature_inseminations": mature_inseminations,
        "pending_recent_under_45d": n_blank_recent,
        "diagnosed_pregnant_plus": n_pos,
        "calved_without_preg_flag": n_blank_calved,
        "effective_conceived": effective_conceived,
        "diagnosed_open_minus": n_neg,
        "returned_to_heat_reinseminated": n_blank_reinsem,
        "unchecked_other_old": n_blank_other,
        "conception_rate_pct": _pct(effective_conceived, mature_inseminations),
        "conception_rate_known_outcome_pct": _pct(effective_conceived, known_outcome_inseminations),
        "pregnancy_retention_mature_cohort": ret_mature,
        "pregnancy_retention_ongoing_cohort": ret_ongoing,
        "calvings_from_diagnosed_pregnant": {
            "calvings_count": diag_calvings_count,
            "total_calves_sexed": diag_tot,
            "female_calves": diag_f,
            "male_calves": diag_m,
            "other_unknown_sex": diag_other,
            "female_pct": _pct(diag_f, diag_tot),
            "male_pct": _pct(diag_m, diag_tot),
            "live_female_calves": int(live_sex_from_diag.get("נ", 0)),
            "live_male_calves": int(live_sex_from_diag.get("ז", 0)),
        },
        "calvings_all_matched": {
            "calvings_count": len(all_calved_rows),
            "total_calves_sexed": all_tot,
            "female_calves": all_f,
            "male_calves": all_m,
            "female_pct": _pct(all_f, all_tot),
            "male_pct": _pct(all_m, all_tot),
        },
    }


def analyze_reproduction_and_calving_stats(
    farm_id: str = "",
    start_date: str | None = None,
    end_date: str | None = None,
    years: int | None = None,
    animal_group: str = "all",
    breakdown_by_year: bool = True,
    include_abortion_list: bool = True,
) -> dict[str, Any]:
    """
    Deterministic farm reproduction analytics:
      - Conception rate (sexed vs conventional semen, heifers vs cows, overall & per year)
      - Pregnancy retention to calving (unbiased right-censored mature cohort >=290d vs ongoing cohort)
      - Calf sex distribution (female vs male calves, including twins and live births)
    """
    from backend.ai_agent import _get_conn

    fid = _require_explicit_farm_id(farm_id)
    today = dt.date.today()

    e_dt = _parse_iso_date(end_date) or today
    if start_date:
        s_dt = _parse_iso_date(start_date) or dt.date(e_dt.year - 2, 1, 1)
    elif years is not None and int(years) > 0:
        yrs = max(1, min(int(years), 15))
        s_dt = dt.date(e_dt.year - (yrs - 1), 1, 1)
    else:
        s_dt = dt.date(e_dt.year - 2, 1, 1)

    grp_norm = (animal_group or "all").strip().lower()
    if grp_norm in ("heifer", "heifers", "עגלות", "עגלה", "0"):
        grp_norm = "heifers"
    elif grp_norm in ("cow", "cows", "פרות", "פרה", "חולבות"):
        grp_norm = "cows"
    elif grp_norm in ("first_lact", "primiparous", "מבכירות", "1"):
        grp_norm = "first_lact"
    else:
        grp_norm = "all"

    conn = _get_conn(fid)
    try:
        with conn.cursor() as cur:
            # 1. Fetch canonical INSEM rows (exclude NOA_ALLEVENTS summary duplicates!)
            cur.execute(
                """
                SELECT
                    e.animal_uuid::text AS animal_uuid,
                    COALESCE(a.farm_tag, e.payload->'fields'->>'זיהוי בן בקר', e.payload->'fields'->>'זיהוי בן-בקר', '') AS farm_tag,
                    e.event_date::date AS ev_date,
                    e.source_system,
                    COALESCE(e.payload->'fields'->>'תאריך הזרעה', '') AS raw_insem_date,
                    COALESCE(e.payload->'fields'->>'תח', '') AS lact,
                    COALESCE(e.payload->'fields'->>'מס הזר', '') AS insem_num,
                    COALESCE(e.payload->'fields'->>'זרמה ממוינת', '') AS sexed_raw,
                    COALESCE(e.payload->'fields'->>'בד הריון', '') AS preg_check,
                    COALESCE(e.payload->'fields'->>'מספר פר', '') AS bull_id,
                    COALESCE(e.payload->'fields'->>'שם פר', '') AS bull_name
                FROM events_ledger e
                LEFT JOIN animals a ON a.animal_uuid = e.animal_uuid
                WHERE e.event_category IN ('INSEM', 'INSEMINATION')
                  AND (
                      (e.source_system = 'NOA_EVENTS' AND COALESCE(e.payload->>'event_type', '') = 'INSEM')
                      OR e.source_system = 'APP_INSEM'
                  )
                  AND e.event_date::date >= %s
                ORDER BY e.event_date ASC
                """,
                (s_dt - dt.timedelta(days=35),),
            )
            raw_insems = cur.fetchall()

            # 2. Fetch canonical CALVING rows (exclude NOA_ALLEVENTS / NOA_YEZIA duplicates)
            cur.execute(
                """
                SELECT
                    e.animal_uuid::text AS animal_uuid,
                    e.event_date::date AS ev_date,
                    COALESCE(e.payload->'fields'->>'תאריך המלטה', '') AS raw_date,
                    COALESCE(e.payload->'fields'->>'מס המל.', '') AS calv_num,
                    COALESCE(e.payload->'fields'->>'מין 1', '') AS sex1,
                    COALESCE(e.payload->'fields'->>'גורל 1', '') AS fate1,
                    COALESCE(e.payload->'fields'->>'מין 2', '') AS sex2,
                    COALESCE(e.payload->'fields'->>'גורל 2', '') AS fate2
                FROM events_ledger e
                WHERE e.event_category = 'CALVING'
                  AND e.source_system = 'NOA_EVENTS'
                  AND COALESCE(e.payload->>'event_type', '') = 'CALVING'
                  AND e.event_date::date >= %s
                ORDER BY e.event_date ASC
                """,
                (s_dt,),
            )
            raw_calvings = cur.fetchall()

            # 3. Fetch canonical ABORTION rows
            cur.execute(
                """
                SELECT
                    e.animal_uuid::text AS animal_uuid,
                    e.event_date::date AS ev_date,
                    COALESCE(e.payload->'fields'->>'תאריך הפלה', '') AS raw_date
                FROM events_ledger e
                WHERE e.event_category = 'ABORTION'
                  AND e.source_system = 'NOA_EVENTS'
                  AND COALESCE(e.payload->>'event_type', '') = 'ABORTION'
                  AND e.event_date::date >= %s
                ORDER BY e.event_date ASC
                """,
                (s_dt,),
            )
            raw_aborts = cur.fetchall()

            # 4. Fetch canonical EXIT rows
            cur.execute(
                """
                SELECT
                    e.animal_uuid::text AS animal_uuid,
                    e.event_date::date AS ev_date,
                    COALESCE(e.payload->'fields'->>'תאריך יציאה', '') AS raw_date
                FROM events_ledger e
                WHERE e.event_category = 'EXIT'
                  AND e.source_system = 'NOA_EVENTS'
                  AND COALESCE(e.payload->>'event_type', '') = 'EXIT'
                  AND e.event_date::date >= %s
                ORDER BY e.event_date ASC
                """,
                (s_dt,),
            )
            raw_exits = cur.fetchall()
    finally:
        conn.close()

    # Deduplicate INSEM by (animal_uuid, insem_date), preferring NOA_EVENTS + non-empty preg_check + lact
    insem_dedup: dict[tuple[str, dt.date], dict[str, Any]] = {}
    for row in raw_insems:
        cid = str(row["animal_uuid"] or "")
        idate = _parse_iso_date(row.get("raw_insem_date")) or row.get("ev_date")
        if not cid or not isinstance(idate, dt.date):
            continue
        insem_num = _norm_int_str(row.get("insem_num"))
        lact = _norm_int_str(row.get("lact"))
        sexed = str(row.get("sexed_raw") or "").strip() == "כן"
        pc = str(row.get("preg_check") or "").strip()
        src = str(row.get("source_system") or "")
        score = (1 if src == "NOA_EVENTS" else 0, 1 if pc else 0, 1 if lact else 0, 1 if insem_num else 0)
        rec = {
            "animal_uuid": cid,
            "farm_tag": _norm_int_str(row.get("farm_tag")),
            "insem_date": idate,
            "lact": lact,
            "insem_num": insem_num,
            "sexed": sexed,
            "preg_check": pc,
            "bull_id": _norm_int_str(row.get("bull_id")),
            "bull_name": str(row.get("bull_name") or "").strip(),
            "source_system": src,
            "_score": score,
        }
        key = (cid, idate)
        prev = insem_dedup.get(key)
        if prev is not None and prev["_score"] > score:
            continue
        insem_dedup[key] = rec

    all_insems = list(insem_dedup.values())

    # Deduplicate CALVING, ABORTION, EXIT
    calv_dedup: dict[tuple[str, dt.date], dict[str, Any]] = {}
    for row in raw_calvings:
        cid = str(row["animal_uuid"] or "")
        cdate = _parse_iso_date(row.get("raw_date")) or row.get("ev_date")
        if not cid or not isinstance(cdate, dt.date):
            continue
        calv_dedup[(cid, cdate)] = {
            "animal_uuid": cid,
            "event_date": cdate,
            "calv_num": _norm_int_str(row.get("calv_num")),
            "sex1": str(row.get("sex1") or "").strip(),
            "fate1": str(row.get("fate1") or "").strip(),
            "sex2": str(row.get("sex2") or "").strip(),
            "fate2": str(row.get("fate2") or "").strip(),
        }

    ab_dedup: dict[tuple[str, dt.date], dict[str, Any]] = {}
    for row in raw_aborts:
        cid = str(row["animal_uuid"] or "")
        adate = _parse_iso_date(row.get("raw_date")) or row.get("ev_date")
        if not cid or not isinstance(adate, dt.date):
            continue
        ab_dedup[(cid, adate)] = {"animal_uuid": cid, "event_date": adate}

    ex_dedup: dict[tuple[str, dt.date], dict[str, Any]] = {}
    for row in raw_exits:
        cid = str(row["animal_uuid"] or "")
        xdate = _parse_iso_date(row.get("raw_date")) or row.get("ev_date")
        if not cid or not isinstance(xdate, dt.date):
            continue
        ex_dedup[(cid, xdate)] = {"animal_uuid": cid, "event_date": xdate}

    all_insem_by_cow: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in all_insems:
        all_insem_by_cow[r["animal_uuid"]].append(r)
    for cid in all_insem_by_cow:
        all_insem_by_cow[cid].sort(key=lambda x: x["insem_date"])

    calv_by_cow: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in calv_dedup.values():
        calv_by_cow[c["animal_uuid"]].append(c)
    for cid in calv_by_cow:
        calv_by_cow[cid].sort(key=lambda x: x["event_date"])

    ab_by_cow: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for a in ab_dedup.values():
        ab_by_cow[a["animal_uuid"]].append(a)
    for cid in ab_by_cow:
        ab_by_cow[cid].sort(key=lambda x: x["event_date"])

    ex_by_cow: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in ex_dedup.values():
        ex_by_cow[e["animal_uuid"]].append(e)
    for cid in ex_by_cow:
        ex_by_cow[cid].sort(key=lambda x: x["event_date"])

    # Determine effective as_of_date (capped at today)
    latest_insem_dt = max((r["insem_date"] for r in all_insems), default=None)
    latest_calv_dt = max((c["event_date"] for c in calv_dedup.values()), default=None)
    as_of_date = min(e_dt, today)

    window_insems = [r for r in all_insems if s_dt <= r["insem_date"] <= e_dt]

    def _matches_group(r: dict[str, Any], g: str) -> bool:
        l = r["lact"]
        if g == "heifers":
            return l == "0"
        if g == "first_lact":
            return l == "1"
        if g == "cows":
            return l.isdigit() and int(l) >= 1
        return True

    def _build_group_block(g_key: str) -> dict[str, Any]:
        g_rows = [r for r in window_insems if _matches_group(r, g_key)]
        sexed_rows = [r for r in g_rows if r["sexed"]]
        conv_rows = [r for r in g_rows if not r["sexed"]]
        block: dict[str, Any] = {
            "sexed": _compute_bucket_stats(
                sexed_rows,
                as_of_date=as_of_date,
                all_insem_by_cow=all_insem_by_cow,
                calv_by_cow=calv_by_cow,
                ab_by_cow=ab_by_cow,
                ex_by_cow=ex_by_cow,
                include_abortion_list=include_abortion_list,
            ),
            "conventional": _compute_bucket_stats(
                conv_rows,
                as_of_date=as_of_date,
                all_insem_by_cow=all_insem_by_cow,
                calv_by_cow=calv_by_cow,
                ab_by_cow=ab_by_cow,
                ex_by_cow=ex_by_cow,
                include_abortion_list=include_abortion_list,
            ),
            "total": _compute_bucket_stats(
                g_rows,
                as_of_date=as_of_date,
                all_insem_by_cow=all_insem_by_cow,
                calv_by_cow=calv_by_cow,
                ab_by_cow=ab_by_cow,
                ex_by_cow=ex_by_cow,
                include_abortion_list=False,
            ),
        }
        if breakdown_by_year:
            by_yr: dict[str, Any] = {}
            yrs_present = sorted({r["insem_date"].year for r in g_rows})
            for yr in yrs_present:
                yr_rows = [r for r in g_rows if r["insem_date"].year == yr]
                yr_sx = [r for r in yr_rows if r["sexed"]]
                yr_cv = [r for r in yr_rows if not r["sexed"]]
                by_yr[str(yr)] = {
                    "sexed": _compute_bucket_stats(
                        yr_sx,
                        as_of_date=as_of_date,
                        all_insem_by_cow=all_insem_by_cow,
                        calv_by_cow=calv_by_cow,
                        ab_by_cow=ab_by_cow,
                        ex_by_cow=ex_by_cow,
                        include_abortion_list=False,
                    ),
                    "conventional": _compute_bucket_stats(
                        yr_cv,
                        as_of_date=as_of_date,
                        all_insem_by_cow=all_insem_by_cow,
                        calv_by_cow=calv_by_cow,
                        ab_by_cow=ab_by_cow,
                        ex_by_cow=ex_by_cow,
                        include_abortion_list=False,
                    ),
                    "total": _compute_bucket_stats(
                        yr_rows,
                        as_of_date=as_of_date,
                        all_insem_by_cow=all_insem_by_cow,
                        calv_by_cow=calv_by_cow,
                        ab_by_cow=ab_by_cow,
                        ex_by_cow=ex_by_cow,
                        include_abortion_list=False,
                    ),
                }
            block["by_year"] = by_yr
        return block

    groups_out: dict[str, Any] = {}
    if grp_norm == "all":
        groups_out["heifers_lact_0"] = _build_group_block("heifers")
        groups_out["cows_lact_1_plus"] = _build_group_block("cows")
        groups_out["all_animals"] = _build_group_block("all")
    elif grp_norm == "heifers":
        groups_out["heifers_lact_0"] = _build_group_block("heifers")
    elif grp_norm == "first_lact":
        groups_out["first_lact_1"] = _build_group_block("first_lact")
    else:
        groups_out["cows_lact_1_plus"] = _build_group_block("cows")

    result = {
        "farm_id": fid,
        "window": {
            "start_date": s_dt.isoformat(),
            "end_date": e_dt.isoformat(),
            "as_of_date": as_of_date.isoformat(),
            "mature_gestation_cutoff_date": (as_of_date - dt.timedelta(days=290)).isoformat(),
        },
        "data_freshness": {
            "latest_insem_date": latest_insem_dt.isoformat() if latest_insem_dt else None,
            "latest_calving_date": latest_calv_dt.isoformat() if latest_calv_dt else None,
            "dedup_insem_rows_in_window": len(window_insems),
            "raw_insem_rows_scanned": len(raw_insems),
        },
        "methodology_notes": (
            "אחוז התעברות אמיתי = (אובחנו הרות '+' + המלטות ללא '+') / כלל ההזרעות בניכוי הזרעות חדשות מ־45 הימים האחרונים שטרם נבדקו (בהזרעות חוזרות נעה משאירה 'בד הריון' ריק ולכן אסור לחשב pos/(pos+neg)). "
            "שמירת היריון עד המלטה מחושבת בקוהורט בשל (הזרעות שלפחות 290 יום חלפו מהן, עד mature_gestation_cutoff_date) בנפרד מהריונות פעילים שטרם הגיע מועד המלטתם."
        ),
        "groups": groups_out,
    }
    return json.loads(json.dumps(result, ensure_ascii=False, default=str))
