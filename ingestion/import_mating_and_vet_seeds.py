from __future__ import annotations

import json
import os
from datetime import date, datetime
from pathlib import Path
from typing import Any

import fastexcel
import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import Json, execute_batch

ROOT = Path(__file__).resolve().parent.parent
SEEDS_DIR = ROOT / "database" / "mating_seeds"

load_dotenv(ROOT / ".env.local")
load_dotenv(ROOT / ".env")

PRION_PRICE = {
    "6167": 99, "6213": 99, "6133": 89, "6217": 99, "6214": 99, "6132": 79, "6137": 79,
    "6215": 99, "6185": 79, "6216": 79, "6165": 69, "6218": 79, "6164": 65, "6181": 99,
    "6219": 89, "6183": 89, "6186": 85, "6166": 179, "6057": 65, "6152": 89, "6120": 89,
    "6107": 79, "5634": 99, "6150": 165, "6000": 89, "6169": 59,
}

BEEF_BREED_KEYWORDS = ("בשר", "אנגוס", "שרולה", "לימוזין", "סימנטל", "בלגי", "חיג'ו", "וואגיו", "angus", "charolais", "limousin")


def _num(v: Any) -> float | None:
    if v is None:
        return None
    s = str(v).strip().replace(",", "")
    if not s or s in ("—", "-", "null", "None"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _txt(v: Any) -> str:
    return " ".join(str(v or "").split()).strip()


def _is_beef_breed(breed: str, name: str = "", bull_id: str = "") -> bool:
    if bull_id == "66667":
        return True
    hay = f"{breed} {name}".lower()
    return any(k in hay for k in BEEF_BREED_KEYWORDS)


def _norm_date(v: Any) -> date | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()[:10]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def import_all(farm_id: str = "0320013") -> dict[str, int]:
    db_url = os.getenv("DATABASE_URL") or os.getenv("NEON_DATABASE_URL")
    if not db_url:
        raise RuntimeError("DATABASE_URL missing")

    conn = psycopg2.connect(db_url)
    counts: dict[str, int] = {}
    try:
        cur = conn.cursor()

        # 1. Mating Criteria
        crit_path = SEEDS_DIR / "MatingCriteria-320013.json"
        if crit_path.exists():
            raw_list = json.loads(crit_path.read_text(encoding="utf-8"))
            cobj = raw_list[0] if isinstance(raw_list, list) and raw_list else (raw_list if isinstance(raw_list, dict) else {})
            criteria = {
                "sum_pct_min": float(cobj.get("sum_pct_min", 0.4)),
                "pi_min": float(cobj.get("pi_min", 2100.0)),
                "forecast_pi_min": float(cobj.get("forecast_pi_min", 1400.0)),
                "forecast_solids_min": float(cobj.get("forecast_solids_min", 900.0)),
                "inbreeding_max": float(cobj.get("inbreeding_max", 10.0)),
                "cheap_pool_insem_threshold": int(float(cobj.get("cheap_pool_insem_threshold", 3.0))),
                "cheap_pool_price_limit": float(cobj.get("cheap_pool_price_limit", 50.0)),
                "proven_305d_kg": float(cobj.get("proven_305d_kg", 13000.0)),
                "pi_fat_factor": float(cobj.get("pi_fat_factor", 2.0)),
                "pi_milk_factor": float(cobj.get("pi_milk_factor", -1.0)),
            }
            cur.execute("""
                INSERT INTO mating_criteria (farm_id, criteria_json, sion_board_url, updated_by)
                VALUES (%s, %s, 'https://akol.co.il/SionFin/Bulls/Read', 'seed_importer')
                ON CONFLICT (farm_id) DO UPDATE SET
                    criteria_json = EXCLUDED.criteria_json,
                    updated_at = NOW();
            """, (farm_id, Json(criteria)))
            counts["mating_criteria"] = 1

        # 2. Bull Catalog: start with NOA 806 bulls -> overlay NOA evals -> overlay Sion & Prion live boards
        bulls: dict[str, dict[str, Any]] = {}

        cur.execute("""
            SELECT item_code, item_name, is_active, row_data
            FROM farm_reference_rows
            WHERE table_key = 'bulls';
        """)
        for item_code, item_name, is_active, row_data in cur.fetchall():
            rd = row_data or {}
            bid = _txt(rd.get("זיהוי פר") or item_code)
            if not bid:
                continue
            bname = _txt(rd.get("שם פר") or rd.get("שם אב") or item_name or bid)
            breed = _txt(rd.get("גזע הפר"))
            is_beef = _is_beef_breed(breed, bname, bid)
            is_sexed = "ממוי" in _txt(rd.get("סוג זירמה ממוין/רגיל"))
            bulls[bid] = {
                "bull_id": bid,
                "bull_name": bname,
                "company": "בשר" if is_beef else "נעה",
                "is_dairy": not is_beef,
                "is_beef": is_beef,
                "is_active": bool(is_active),
                "on_board": False,
                "is_sexed": is_sexed,
                "sire_id": _txt(rd.get("אב")) or None,
                "sire_name": _txt(rd.get("שם אב")) or None,
                "mgs_id": None,
                "mgs_name": None,
                "milk_bv": None,
                "fat_bv": None,
                "fat_pct_bv": None,
                "protein_bv": None,
                "protein_pct_bv": None,
                "ecm_bv": None,
                "pi_score": None,
                "fertility_index": None,
                "scs_score": None,
                "calving_ease": None,
                "in_stock": True,
                "source": "noa_806",
                "raw_payload": {"breed": breed},
            }

        # Always ensure a clean generic Beef Bull option exists
        bulls.setdefault("66667", {
            "bull_id": "66667",
            "bull_name": "פר בשר (כללי)",
            "company": "בשר",
            "is_dairy": False,
            "is_beef": True,
            "is_active": True,
            "on_board": True,
            "is_sexed": False,
            "sire_id": None, "sire_name": None, "mgs_id": None, "mgs_name": None,
            "milk_bv": None, "fat_bv": None, "fat_pct_bv": None, "protein_bv": None,
            "protein_pct_bv": None, "ecm_bv": None, "pi_score": None,
            "fertility_index": None, "scs_score": None, "calving_ease": None,
            "in_stock": True, "source": "bakai_default", "raw_payload": {"breed": "בשר"},
        })

        bulls_est_path = SEEDS_DIR / "prion_bulls_est.xlsx"
        if bulls_est_path.exists():
            df = fastexcel.read_excel(str(bulls_est_path)).load_sheet(0).to_polars()
            for r in df.iter_rows():
                bid = _txt(r[3] if len(r) > 3 else None)
                if not bid or bid == "מספר פר":
                    continue
                bname = _txt(r[2]) or bid
                if bid == "6169":
                    bname = "טנק (סקיפר)"
                milk = _num(r[11] if len(r) > 11 else None)
                fat_kg = _num(r[12] if len(r) > 12 else None)
                fat_pct = _num(r[13] if len(r) > 13 else None)
                prot_kg = _num(r[14] if len(r) > 14 else None)
                prot_pct = _num(r[15] if len(r) > 15 else None)
                scs = _num(r[16] if len(r) > 16 else None)
                ecm = _num(r[17] if len(r) > 17 else None)
                fert = _num(r[21] if len(r) > 21 else None)
                ce = _num(r[25] if len(r) > 25 else None)
                sire_nm = _txt(r[5] if len(r) > 5 else None) or None
                mgs_nm = _txt(r[6] if len(r) > 6 else None) or None
                breed = _txt(r[4] if len(r) > 4 else None)
                pi = (2.0 * ecm - milk) if (ecm is not None and milk is not None) else None
                rec = bulls.get(bid, {
                    "bull_id": bid, "bull_name": bname, "company": "נעה",
                    "is_dairy": not _is_beef_breed(breed, bname, bid),
                    "is_beef": _is_beef_breed(breed, bname, bid),
                    "is_active": True, "on_board": False, "is_sexed": False,
                    "sire_id": None, "mgs_id": None, "in_stock": True, "raw_payload": {},
                })
                rec["bull_name"] = bname or rec["bull_name"]
                if sire_nm:
                    rec["sire_name"] = sire_nm
                if mgs_nm:
                    rec["mgs_name"] = mgs_nm
                rec.update({
                    "milk_bv": milk, "fat_bv": fat_kg, "fat_pct_bv": fat_pct,
                    "protein_bv": prot_kg, "protein_pct_bv": prot_pct,
                    "ecm_bv": ecm, "pi_score": pi,
                    "fertility_index": fert, "scs_score": scs, "calving_ease": ce,
                    "source": "noa_bulls_est",
                })
                rp = dict(rec.get("raw_payload") or {})
                rp.update({"noa_status": _txt(r[1]), "breed": breed, "available_noa": _txt(r[7])})
                rec["raw_payload"] = rp
                bulls[bid] = rec

        # Overlay Sion pools + live Sion board
        sion_pools = {}
        sp_path = SEEDS_DIR / "sion_pools.json"
        if sp_path.exists():
            sion_pools = json.loads(sp_path.read_text(encoding="utf-8"))
        sion_cheap_set = set(str(x) for x in sion_pools.get("cheap", []))
        sion_prem_set = set(str(x) for x in sion_pools.get("premium", []))

        sion_path = SEEDS_DIR / "sion_board_live.json"
        if sion_path.exists():
            sd = json.loads(sion_path.read_text(encoding="utf-8"))
            for row in sd.get("bulls", []):
                bid = _txt(row.get("bull_no"))
                if not bid:
                    continue
                rec = bulls.get(bid, {
                    "bull_id": bid, "bull_name": _txt(row.get("name")) or bid,
                    "is_dairy": True, "is_beef": False, "is_active": True,
                    "is_sexed": False, "sire_id": None, "mgs_id": None,
                    "fat_pct_bv": None, "protein_pct_bv": None, "calving_ease": None,
                    "in_stock": True, "raw_payload": {},
                })
                milk = _num(row.get("milk_kg")) if rec.get("milk_bv") is None else rec.get("milk_bv")
                ecm = _num(row.get("hamam")) if rec.get("ecm_bv") is None else rec.get("ecm_bv")
                pi = rec.get("pi_score") or ((2.0 * ecm - milk) if (ecm is not None and milk is not None) else _num(row.get("product_index")))
                rec.update({
                    "bull_name": _txt(row.get("name")) or rec["bull_name"],
                    "company": "שיאון",
                    "on_board": True,
                    "is_active": True,
                    "sire_name": _txt(row.get("sire")) or rec.get("sire_name"),
                    "mgs_name": _txt(row.get("mgs")) or rec.get("mgs_name"),
                    "milk_bv": rec.get("milk_bv") if rec.get("milk_bv") is not None else milk,
                    "fat_bv": rec.get("fat_bv") if rec.get("fat_bv") is not None else _num(row.get("fat_kg")),
                    "protein_bv": rec.get("protein_bv") if rec.get("protein_bv") is not None else _num(row.get("protein_kg")),
                    "ecm_bv": rec.get("ecm_bv") if rec.get("ecm_bv") is not None else ecm,
                    "pi_score": pi,
                    "fertility_index": rec.get("fertility_index") if rec.get("fertility_index") is not None else _num(row.get("fertility")),
                    "scs_score": rec.get("scs_score") if rec.get("scs_score") is not None else _num(row.get("lartas")),
                    "source": "sion_board_live",
                })
                rp = dict(rec.get("raw_payload") or {})
                rp["sion_pool"] = "cheap" if bid in sion_cheap_set else ("premium" if bid in sion_prem_set else "board")
                rp["board_hamam"] = _num(row.get("hamam"))
                rp["board_downloaded"] = sd.get("downloaded")
                rec["raw_payload"] = rp
                bulls[bid] = rec

        # Mark remaining sion_pools codes
        for bid in sion_prem_set | sion_cheap_set:
            if bid in bulls and bulls[bid]["company"] in ("נעה", "שיאון"):
                bulls[bid]["company"] = "שיאון"
                bulls[bid]["on_board"] = True
                rp = dict(bulls[bid].get("raw_payload") or {})
                rp.setdefault("sion_pool", "cheap" if bid in sion_cheap_set else "premium")
                bulls[bid]["raw_payload"] = rp

        # Overlay Prion live board
        prion_path = SEEDS_DIR / "prion_board_live.json"
        if prion_path.exists():
            pd = json.loads(prion_path.read_text(encoding="utf-8"))
            for row in pd.get("bulls", []):
                bid = _txt(row.get('מספר ס"ע') or row.get("code"))
                if not bid:
                    continue
                rec = bulls.get(bid, {
                    "bull_id": bid, "bull_name": _txt(row.get("שם הפר")) or bid,
                    "is_dairy": True, "is_beef": False, "is_active": True,
                    "sire_id": None, "mgs_id": None,
                    "milk_bv": None, "fat_bv": None, "fat_pct_bv": None,
                    "protein_bv": None, "protein_pct_bv": None, "ecm_bv": None,
                    "pi_score": None, "in_stock": True, "raw_payload": {},
                })
                rec.update({
                    "bull_name": _txt(row.get("שם הפר")) or rec["bull_name"],
                    "company": "פריון",
                    "on_board": True,
                    "is_active": True,
                    "is_sexed": _txt(row.get("ממוינת")) == "✓" or rec.get("is_sexed", False),
                    "sire_name": rec.get("sire_name") or _txt(row.get("אב הפר")) or None,
                    "mgs_name": rec.get("mgs_name") or _txt(row.get("אב האם")) or None,
                    "fertility_index": rec.get("fertility_index") if rec.get("fertility_index") is not None else _num(row.get("התעברות פרות CCR")),
                    "scs_score": rec.get("scs_score") if rec.get("scs_score") is not None else _num(row.get("רת\"ס SCS")),
                    "calving_ease": rec.get("calving_ease") if rec.get("calving_ease") is not None else _num(row.get("המלטה קשה SCE")),
                    "source": "prion_board_live",
                })
                rp = dict(rec.get("raw_payload") or {})
                price = PRION_PRICE.get(bid)
                rp.update({
                    "naab": _txt(row.get("NAAB #")),
                    "price": price,
                    "board_hamam": _num(row.get("חמ\"מ")),
                    "tpi": _num(row.get("TPI")),
                    "nm_usd": _num(row.get("NM$")),
                    "sexed_available": _txt(row.get("ממוינת")) == "✓",
                    "regular_available": _txt(row.get("רגילה")) == "✓",
                    "board_downloaded": pd.get("downloaded"),
                })
                rec["raw_payload"] = rp
                bulls[bid] = rec

        for bid, price in PRION_PRICE.items():
            if bid in bulls and bulls[bid]["company"] in ("נעה", "פריון"):
                bulls[bid]["company"] = "פריון"
                bulls[bid]["on_board"] = True
                rp = dict(bulls[bid].get("raw_payload") or {})
                rp.setdefault("price", price)
                bulls[bid]["raw_payload"] = rp

        execute_batch(cur, """
            INSERT INTO bull_catalog (
                farm_id, bull_id, bull_name, company, is_dairy, is_beef, is_active, on_board,
                is_sexed, sire_id, sire_name, mgs_id, mgs_name,
                milk_bv, fat_bv, fat_pct_bv, protein_bv, protein_pct_bv, ecm_bv, pi_score,
                fertility_index, scs_score, calving_ease, in_stock, source, raw_payload
            ) VALUES (
                %(farm_id)s, %(bull_id)s, %(bull_name)s, %(company)s, %(is_dairy)s, %(is_beef)s, %(is_active)s, %(on_board)s,
                %(is_sexed)s, %(sire_id)s, %(sire_name)s, %(mgs_id)s, %(mgs_name)s,
                %(milk_bv)s, %(fat_bv)s, %(fat_pct_bv)s, %(protein_bv)s, %(protein_pct_bv)s, %(ecm_bv)s, %(pi_score)s,
                %(fertility_index)s, %(scs_score)s, %(calving_ease)s, %(in_stock)s, %(source)s, %(raw_payload)s
            )
            ON CONFLICT (farm_id, bull_id) DO UPDATE SET
                bull_name = EXCLUDED.bull_name,
                company = EXCLUDED.company,
                is_dairy = EXCLUDED.is_dairy,
                is_beef = EXCLUDED.is_beef,
                is_active = EXCLUDED.is_active,
                on_board = EXCLUDED.on_board,
                is_sexed = EXCLUDED.is_sexed,
                sire_id = COALESCE(EXCLUDED.sire_id, bull_catalog.sire_id),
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
                source = EXCLUDED.source,
                raw_payload = EXCLUDED.raw_payload,
                updated_at = NOW();
        """, [{**v, "farm_id": farm_id, "raw_payload": Json(v.get("raw_payload") or {})} for v in bulls.values()], page_size=500)
        counts["bull_catalog"] = len(bulls)

        # 3. Cow Pedigree & Merits from prion_cows_est.xlsx + animals
        cow_rows: dict[str, dict[str, Any]] = {}
        cows_est_path = SEEDS_DIR / "prion_cows_est.xlsx"
        if cows_est_path.exists():
            df_c = fastexcel.read_excel(str(cows_est_path)).load_sheet(0).to_polars()
            for r in df_c.iter_rows():
                ftag = _txt(r[1] if len(r) > 1 else None) or _txt(r[0])
                if not ftag or ftag in ("מספר בן בקר", "זהוי פרה"):
                    continue
                gov_id = _txt(r[0]) or ftag
                lact = int(_num(r[3]) or 0) if _num(r[3]) is not None else None
                milk = _num(r[7] if len(r) > 7 else None)
                fat = _num(r[8] if len(r) > 8 else None)
                prot = _num(r[10] if len(r) > 10 else None)
                ecm = _num(r[13] if len(r) > 13 else None)
                pi = (2.0 * ecm - milk) if (ecm is not None and milk is not None) else None
                cow_rows[ftag] = {
                    "farm_id": farm_id,
                    "farm_tag": ftag,
                    "gov_id": gov_id,
                    "group_num": None,
                    "lactation": lact,
                    "is_heifer": (lact == 0) if lact is not None else False,
                    "dam_gov_id": _txt(r[17] if len(r) > 17 else None) or None,
                    "sire_name": _txt(r[18] if len(r) > 18 else None) or None,
                    "mgs_name": _txt(r[19] if len(r) > 19 else None) or None,
                    "milk_bv": milk,
                    "fat_bv": fat,
                    "protein_bv": prot,
                    "ecm_bv": ecm,
                    "pi_score": pi,
                    "calving_ease": _num(r[23] if len(r) > 23 else None),
                    "source": "noa_cows_est",
                }

        # Overlay active female animals from Neon + proven 305d yield
        cur.execute("""
            SELECT a.farm_tag, a.gov_id, a.current_group, a.dam_gov_id, a.birth_date, a.sex
            FROM animals a
            WHERE a.herd_status = 'ACTIVE' AND COALESCE(a.sex, 'F') <> 'M';
        """)
        for ftag, gid, grp, dam_gid, bdate, _sex in cur.fetchall():
            rec = cow_rows.setdefault(ftag, {
                "farm_id": farm_id, "farm_tag": ftag, "gov_id": gid or ftag,
                "group_num": grp, "lactation": None, "is_heifer": False,
                "dam_gov_id": dam_gid, "sire_name": None, "mgs_name": None,
                "milk_bv": None, "fat_bv": None, "protein_bv": None, "ecm_bv": None,
                "pi_score": None, "calving_ease": None, "source": "animals",
            })
            if grp:
                rec["group_num"] = grp
            if dam_gid and not rec.get("dam_gov_id"):
                rec["dam_gov_id"] = dam_gid

        execute_batch(cur, """
            INSERT INTO cow_pedigree_merits (
                farm_id, farm_tag, gov_id, group_num, lactation, is_heifer,
                dam_gov_id, sire_name, mgs_name,
                milk_bv, fat_bv, protein_bv, ecm_bv, pi_score, calving_ease, source
            ) VALUES (
                %(farm_id)s, %(farm_tag)s, %(gov_id)s, %(group_num)s, %(lactation)s, %(is_heifer)s,
                %(dam_gov_id)s, %(sire_name)s, %(mgs_name)s,
                %(milk_bv)s, %(fat_bv)s, %(protein_bv)s, %(ecm_bv)s, %(pi_score)s, %(calving_ease)s, %(source)s
            )
            ON CONFLICT (farm_id, farm_tag) DO UPDATE SET
                gov_id = COALESCE(EXCLUDED.gov_id, cow_pedigree_merits.gov_id),
                group_num = COALESCE(EXCLUDED.group_num, cow_pedigree_merits.group_num),
                lactation = COALESCE(EXCLUDED.lactation, cow_pedigree_merits.lactation),
                dam_gov_id = COALESCE(EXCLUDED.dam_gov_id, cow_pedigree_merits.dam_gov_id),
                sire_name = COALESCE(EXCLUDED.sire_name, cow_pedigree_merits.sire_name),
                mgs_name = COALESCE(EXCLUDED.mgs_name, cow_pedigree_merits.mgs_name),
                milk_bv = COALESCE(EXCLUDED.milk_bv, cow_pedigree_merits.milk_bv),
                fat_bv = COALESCE(EXCLUDED.fat_bv, cow_pedigree_merits.fat_bv),
                protein_bv = COALESCE(EXCLUDED.protein_bv, cow_pedigree_merits.protein_bv),
                ecm_bv = COALESCE(EXCLUDED.ecm_bv, cow_pedigree_merits.ecm_bv),
                pi_score = COALESCE(EXCLUDED.pi_score, cow_pedigree_merits.pi_score),
                calving_ease = COALESCE(EXCLUDED.calving_ease, cow_pedigree_merits.calving_ease),
                updated_at = NOW();
        """, list(cow_rows.values()), page_size=300)
        counts["cow_pedigree_merits"] = len(cow_rows)

        # 4. Seed Vet Visits & Vet Visit Cows from VET_VISIT + recent VET_VISIT_DETAIL (last 45 days)
        cur.execute("""
            SELECT DISTINCT ON (a.farm_tag, vdate)
                a.farm_tag, vdate, f, event_category
            FROM (
                SELECT
                    e.animal_uuid,
                    e.event_category,
                    COALESCE(
                        NULLIF(SUBSTRING(e.payload->'fields'->>'תאריך זימון' FROM 1 FOR 10), '')::date,
                        NULLIF(SUBSTRING(e.payload->'fields'->>'תאריך ביקור' FROM 1 FOR 10), '')::date,
                        (e.event_date AT TIME ZONE 'Asia/Jerusalem')::date
                    ) AS vdate,
                    e.payload->'fields' AS f
                FROM events_ledger e
                WHERE e.event_category IN ('VET_VISIT', 'VET_VISIT_DETAIL')
                  AND e.event_date >= NOW() - INTERVAL '45 days'
            ) sub
            JOIN animals a ON a.animal_uuid = sub.animal_uuid
            WHERE vdate IS NOT NULL
            ORDER BY a.farm_tag, vdate DESC, event_category ASC;
        """)
        vet_rows = cur.fetchall()
        visits_seen: dict[date, str] = {}
        vc_count = 0
        for ftag, vdate, fields, cat in vet_rows:
            if vdate not in visits_seen:
                cur.execute("""
                    INSERT INTO vet_visits (farm_id, visit_date, status, created_by)
                    VALUES (%s, %s, 'active', 'noa_sync')
                    ON CONFLICT (farm_id, visit_date) DO UPDATE SET updated_at = NOW()
                    RETURNING visit_id::text;
                """, (farm_id, vdate))
                visits_seen[vdate] = cur.fetchone()[0]
            vid = visits_seen[vdate]
            fdict = fields or {}
            reason = _txt(fdict.get("סיבת זימון") or fdict.get("תאור סיבה")) or "בדיקה"
            vtype = _txt(fdict.get("סוג זימון"))
            grp = _txt(fdict.get("קבוצה"))
            done_flag = _txt(fdict.get("בוצע ביקור")) == "כן" or (cat == "VET_VISIT_DETAIL" and vdate < date.today())
            status = "completed" if done_flag else "pending"
            cur.execute("""
                INSERT INTO vet_visit_cows (
                    visit_id, farm_id, visit_date, cow_number, group_num, reason, visit_type, status, external_key
                ) VALUES (%s, %s, %s, %s, NULLIF(%s,''), %s, NULLIF(%s,''), %s, %s)
                ON CONFLICT (farm_id, visit_date, cow_number) DO UPDATE SET
                    reason = COALESCE(NULLIF(EXCLUDED.reason,''), vet_visit_cows.reason),
                    group_num = COALESCE(EXCLUDED.group_num, vet_visit_cows.group_num),
                    visit_type = COALESCE(EXCLUDED.visit_type, vet_visit_cows.visit_type);
            """, (vid, farm_id, vdate, ftag, grp, reason, vtype, status, f"{cat}:{vdate}:{ftag}"))
            vc_count += 1
        counts["vet_visits"] = len(visits_seen)
        counts["vet_visit_cows"] = vc_count

        # 5. Seed today/latest Inseminator Candidates from afimilk_ready_for_insem latest report_date
        cur.execute("SELECT MAX(report_date) FROM afimilk_ready_for_insem;")
        max_afi_date = cur.fetchone()[0]
        ic_count = 0
        if max_afi_date:
            cur.execute("""
                SELECT r.farm_tag, r.group_no, r.lactation, r.insem_count, r.days_in_milk,
                       r.gynecological_status, r.heat_onset, r.insem_window, r.conception_chance,
                       COALESCE(a.current_group, '')
                FROM afimilk_ready_for_insem r
                LEFT JOIN animals a ON a.animal_uuid = r.animal_uuid
                WHERE r.report_date = %s;
            """, (max_afi_date,))
            for ftag, grp, lact, icnt, dim, gstat, honset, iwin, cchance, agrp in cur.fetchall():
                grp_val = grp or agrp or ""
                is_h = (lact == 0) or ("עגל" in grp_val)
                cur.execute("""
                    INSERT INTO insem_candidates (
                        farm_id, work_date, cow_number, group_num, lactation, insem_count,
                        days_in_milk, gynec_status, source, heat_onset, insem_window,
                        conception_chance, is_heifer, status
                    ) VALUES (%s, %s, %s, NULLIF(%s,''), %s, %s, %s, %s, 'afimilk_heat', %s, %s, %s, %s, 'pending')
                    ON CONFLICT (farm_id, work_date, cow_number) DO UPDATE SET
                        group_num = COALESCE(EXCLUDED.group_num, insem_candidates.group_num),
                        lactation = COALESCE(EXCLUDED.lactation, insem_candidates.lactation),
                        insem_count = COALESCE(EXCLUDED.insem_count, insem_candidates.insem_count),
                        days_in_milk = COALESCE(EXCLUDED.days_in_milk, insem_candidates.days_in_milk),
                        gynec_status = COALESCE(EXCLUDED.gynec_status, insem_candidates.gynec_status),
                        heat_onset = COALESCE(EXCLUDED.heat_onset, insem_candidates.heat_onset),
                        insem_window = COALESCE(EXCLUDED.insem_window, insem_candidates.insem_window),
                        conception_chance = COALESCE(EXCLUDED.conception_chance, insem_candidates.conception_chance);
                """, (farm_id, max_afi_date, ftag, grp_val, lact, icnt, dim, gstat, honset, iwin, cchance, is_h))
                ic_count += 1
        counts["insem_candidates"] = ic_count

        conn.commit()
        return counts
    finally:
        conn.close()


if __name__ == "__main__":
    print("Seed import result:", import_all())
