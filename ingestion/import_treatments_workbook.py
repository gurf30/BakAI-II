#!/usr/bin/env python3
"""One-time importer & unified Neon catalog synchronizer for BakAI-II Treatments.

Merges:
1. BakAI-II DDL (database/farm_schema.sql) + farm_worker access codes (000101, 000102, 000103)
2. Farm Excel workbook ('טיפולים והזרקות-20260526.xlsm'):
   - שיטות יישום תרופה -> method_catalog (mapped to NOA table 910 codes & verbs)
   - תרופות + NOA table 877 (medicines in farm_reference_rows) -> unified drug_catalog
   - הזרקות חדש -> treatment_tasks (multi-day expansion, exclusive end semantics)
   - סינכרון / דאבל אובסינק / שילשול יונקים -> sync_protocols + scheduled treatment_tasks
3. Recent NOA DIAG_TREAT events from events_ledger -> treatment_tasks (history + milk discard)
4. Live pregnant_warning evaluation from cattle_master_state + drug_catalog.allowed_pregnant

Note: meat_discard_days stays strictly NULL unless explicitly verified (never coerced to 0).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
import sys
import uuid
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import RealDictCursor, execute_values

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend"))
from auth import ensure_auth_schema, hash_code, create_access_code_record  # noqa: E402

load_dotenv(REPO_ROOT / ".env.local")
load_dotenv(REPO_ROOT / ".env")

DEFAULT_WORKBOOK = Path("C:/Users/SagiGurfinkel/OneDrive/טיפולים והזרקות-20260526.xlsm")
try:
    IL_TZ = ZoneInfo("Asia/Jerusalem")
except Exception:
    IL_TZ = dt.timezone(dt.timedelta(hours=2))

METHOD_NOA_MAP = {
    "הזרקה לשריר": ("591", "הזרקה לשריר", "הזרקה"),
    "הזרקה תת עורית": ("592", "הזרקה תת עורית", "הזרקה"),
    "הזרקה לוריד": ("593", "הזרקה לוריד", "הזרקה"),
    "ערוי לוריד": ("593", "ערוי לוריד", "עירוי"),
    "עירוי": ("593", "ערוי לוריד", "עירוי"),
    "הגמעה": ("582", "הגמעה בבקבוק", "הגמעה"),
    "בקבוק": ("582", "הגמעה בבקבוק", "הגמעה"),
    "הגמעה בבקבוק": ("582", "הגמעה בבקבוק", "הגמעה"),
    "הגמעה בזונדה": ("581", "הגמעה בזונדה", "הגמעה"),
    "זונדה": ("581", "הגמעה בזונדה", "הגמעה"),
    "טיובה לרבע": ("526", "קפסולות לרחם", "טיובה"),
    "קפסולות לרחם": ("526", "קפסולות לרחם", "קפסולות"),
    "ספריי": ("570", "טפול מקומי", "ריסוס"),
    "משחה לעין": ("570", "טפול מקומי", "משחה"),
    "משחה": ("570", "טפול מקומי", "משחה"),
    "טיפול מקומי": ("570", "טפול מקומי", "טיפול מקומי"),
}

# Initial bilingual hints linking farm English drug names to NOA table 877 Hebrew tokens
SEED_NOA_HINTS = {
    "ACTIONIS": ["אקסניל", "צפטיופור", "אקטיוניס", "ACTIONIS"],
    "ALAMAYCIN": ["אלמיצין", "אלאמיצין", "אוקסיטטרציקלין"],
    "AMOXY LA": ["אמוקסי", "AMOXY"],
    "BUSCOSOL": ["בוסקופאן", "בוסקוסול"],
    "CALCIMIP": ["קלצי", "CALCIMIP", "סידן"],
    "CENSULFTRIM": ["צנסולפטרים", "סולפה"],
    "CENSULFATHRIM": ["צנסולפטרים", "סולפה"],
    "COBACTAN": ["קובקטן", "קובקטאן"],
    "COLVASONE": ["קולבזון", "דקסמטזון"],
    "DEXAKAL": ["דקסקל", "דקסאקל"],
    "DEXAKEL": ["דקסקל", "דקסאקל"],
    "EXCENEL": ["אקסנל", "EXCENEL"],
    "KETOPROSOL": ["קטופרוסול", "קטופרופן", "KETOPROFEN"],
    "MARBOCYL": ["מרבוסיל", "MARBOCYL"],
    "MICOSPECTONE": ["מיקוספקטון"],
    "NOROCILLIN": ["נורוצילין", "NOROCILLIN"],
    "OPTICLOX": ["אופטיקלוקס", "OPTICLOX"],
    "RIMADYL": ["רימדיל", "רימאדיל", "RIMADYL"],
    "SYNULOX": ["סינולוקס", "SYNULOX"],
    "TERREXINE": ["טרקסין", "TERREXINE"],
    "CEPRAVIN": ["צפרבין", "CEPRAVIN"],
    "NAFPENZAL": ["נפפנזל", "NAFPENZAL"],
    "PG-2CC": ["אסטרומט", "פרוסטגלנדין", "פרוסטאווט", "דינוליטיק"],
    "GB-1CC": ["גונבריד", "גונאבריד", "בוסרלין", "רצפטל"],
    "PARAFFIN": ["פרפין", "שמן פרפין"],
    "LIQUID PARAFFIN": ["פרפין", "שמן פרפין"],
    "PROPYLENE GLYCOL": ["פרופילן גליקול"],
    "BOVELA": ["בובלה", "BOVELA"],
    "BOVALTO": ["בובלטו", "BOVALTO"],
    "GENTAMOX": ["גנטמוקס", "GENTAMOX"],
}


def _clean_str(val) -> str:
    if val is None:
        return ""
    s = str(val).replace("\r", " ").replace("\n", " ").strip()
    if s.startswith("#VALUE") or s.startswith("#REF") or s.startswith("#N/A"):
        return ""
    return re.sub(r"\s+", " ", s).strip()


def _parse_pos_int(val) -> int | None:
    s = _clean_str(val)
    if not s:
        return None
    m = re.search(r"-?\d+", s)
    if not m:
        return None
    try:
        return int(m.group(0))
    except ValueError:
        return None


def _excel_serial_to_date(val) -> dt.date | None:
    s = _clean_str(val)
    if not s:
        return None
    try:
        f = float(s)
        if 35000 <= f <= 60000:
            return (dt.datetime(1899, 12, 30) + dt.timedelta(days=int(math.floor(f)))).date()
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return dt.datetime.strptime(s[:10], fmt).date()
        except ValueError:
            pass
    return None


def _col_idx(ref: str) -> int:
    n = 0
    for ch in ref:
        if ch.isalpha():
            n = n * 26 + (ord(ch.upper()) - 64)
        else:
            break
    return n - 1


def read_xlsx_sheets(path: Path) -> dict[str, list[dict[int, str]]]:
    sheets: dict[str, list[dict[int, str]]] = {}
    with zipfile.ZipFile(path) as z:
        ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        sst: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            sr = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in sr.findall("s:si", ns):
                sst.append("".join(t.text or "" for t in si.iter() if t.tag.endswith("}t")))
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        rel_map = {r.attrib["Id"]: r.attrib["Target"] for r in rels}
        for sh in wb.iter():
            if not sh.tag.endswith("}sheet"):
                continue
            name = sh.attrib["name"]
            rid = next(v for k, v in sh.attrib.items() if k.endswith("}id"))
            target = "xl/" + rel_map[rid].lstrip("/")
            if target.startswith("xl/xl/"):
                target = target[3:]
            if target not in z.namelist():
                continue
            root = ET.fromstring(z.read(target))
            rows = []
            for row in root.findall(".//s:sheetData/s:row", ns):
                d: dict[int, str] = {}
                for c in row.findall("s:c", ns):
                    ref = c.attrib.get("r", "")
                    if not ref:
                        continue
                    t = c.attrib.get("t")
                    v = c.find("s:v", ns)
                    if v is None:
                        continue
                    val = sst[int(v.text)] if t == "s" else v.text
                    if val is not None and str(val).strip() != "":
                        d[_col_idx(ref)] = str(val)
                if d:
                    rows.append(d)
            sheets[name] = rows
    return sheets


def apply_schema(conn) -> None:
    schema_sql = (REPO_ROOT / "database" / "farm_schema.sql").read_text(encoding="utf-8-sig")
    with conn.cursor() as cur:
        cur.execute(schema_sql)
        cur.execute("""
            DO $$
            DECLARE c_name text;
            BEGIN
                SELECT conname INTO c_name
                FROM pg_constraint
                WHERE conrelid = 'access_codes'::regclass
                  AND contype = 'c'
                  AND pg_get_constraintdef(oid) LIKE '%role%';
                IF c_name IS NOT NULL THEN
                    EXECUTE format('ALTER TABLE access_codes DROP CONSTRAINT %I', c_name);
                END IF;
                ALTER TABLE access_codes
                    ADD CONSTRAINT access_codes_role_check
                    CHECK (role IN ('super_admin', 'farm_admin', 'farm_worker', 'farm_viewer_ai'));
            END $$;
        """)
    conn.commit()


def ensure_worker_codes(conn, farm_id: str) -> list[str]:
    workers = [
        ("000101", "בן"),
        ("000102", "גובין"),
        ("000103", "חדש"),
    ]
    created_or_active = []
    ensure_auth_schema(conn)
    with conn.cursor() as cur:
        for plain, label in workers:
            digest = hash_code(plain)
            cur.execute("SELECT code_id, label, role, is_active FROM access_codes WHERE code_hash = %s", (digest,))
            row = cur.fetchone()
            if row:
                cur.execute(
                    "UPDATE access_codes SET label = %s, role = 'farm_worker', farm_id = %s, is_active = TRUE WHERE code_id = %s",
                    (label, farm_id, row["code_id"]),
                )
                created_or_active.append(f"{label} (updated)")
            else:
                create_access_code_record(label=label, role="farm_worker", farm_id=farm_id, plain_code=plain)
                created_or_active.append(f"{label} (created)")
    conn.commit()
    return created_or_active


def _norm_token(s: str) -> str:
    s = re.sub(r"[-_\s]*\d+\s*(CC|ML|סמ\"ק|סמק|מ\"ל)$", "", (s or "").upper().strip())
    s = re.sub(r"[^A-Z0-9\u0590-\u05FF ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _match_noa_medicine(excel_name: str, noa_meds: list[dict], explicit_map: dict[str, tuple[str, str]]) -> tuple[dict | None, str]:
    up = _norm_token(excel_name)
    if up in explicit_map:
        code, _nname = explicit_map[up]
        for m in noa_meds:
            if str(m.get("code") or "") == str(code):
                return m, "drug_code_map"
    # Direct exact/substring on English or Hebrew
    for m in noa_meds:
        nm = _norm_token(m.get("name") or "")
        if nm and (nm == up or (len(up) >= 4 and up in nm)):
            return m, "name_match"
    for hint_key, tokens in SEED_NOA_HINTS.items():
        if hint_key in up or up in hint_key:
            for m in noa_meds:
                nm = _clean_str(m.get("name"))
                for tok in tokens:
                    if tok.lower() in nm.lower():
                        return m, "hint_match"
    return None, "unmatched"


def _drug_label_for(drug_name: str, method: str, dose: str) -> str:
    base = _clean_str(drug_name)
    d = _clean_str(dose)
    is_inj = "הזרקה" in (method or "")
    if not is_inj or not d or "-" in base:
        return base
    m = re.match(r"^(\d+(?:\.\d+)?)\s*(?:CC|ML)?$", d, re.IGNORECASE)
    if m:
        return f"{base}-{m.group(1)}CC"
    return f"{base}-{d}" if d else base


def run_import(farm_id: str, workbook_path: Path) -> dict:
    db_url = os.getenv("DATABASE_URL") or os.getenv("NEON_DATABASE_URL")
    if not db_url:
        raise RuntimeError("DATABASE_URL missing")
    conn = psycopg2.connect(db_url, cursor_factory=RealDictCursor)
    try:
        apply_schema(conn)
        worker_summary = ensure_worker_codes(conn, farm_id)
        sheets = read_xlsx_sheets(workbook_path)
        today = dt.datetime.now(IL_TZ).date()

        cur = conn.cursor()

        # 1) Load NOA 877 medicines + explicit drug_code_map if any
        cur.execute("""
            SELECT item_code, item_name, row_data
            FROM farm_reference_rows
            WHERE table_key = 'medicines'
        """)
        noa_meds = []
        for r in cur.fetchall():
            rd = r["row_data"] or {}
            noa_meds.append({
                "code": str(r["item_code"] or rd.get("קוד תרופה") or "").strip(),
                "name": _clean_str(r["item_name"] or rd.get("שם תרופה")),
                "group": _clean_str(rd.get("קבוצה")),
                "package": _clean_str(rd.get("מארז")),
                "volume": _clean_str(rd.get("גודל/נפח")),
                "unit": _clean_str(rd.get("יחמ\"ד")),
                "milk_days": _parse_pos_int(rd.get("ימי המתנה חלב")),
                "in_farmer_use": str(rd.get("בשימוש רפתן") or "").strip() in ("1", "כן", "True", "true"),
                "available": str(rd.get("זמין לשימוש") or "").strip() in ("1", "כן", "True", "true"),
            })

        cur.execute("SELECT app_drug, noa_code, noa_name FROM drug_code_map WHERE farm_id = %s", (farm_id,))
        explicit_map = {_norm_token(r["app_drug"]): (str(r["noa_code"] or ""), _clean_str(r["noa_name"])) for r in cur.fetchall()}

        # 2) Import MethodCatalog from sheet 'שיטות יישום תרופה' + standard NOA routes
        methods_count = 0
        method_icons: dict[str, str] = {}
        for row in sheets.get("שיטות יישום תרופה", [])[1:]:
            mname = _clean_str(row.get(2))
            if not mname or mname.lower().startswith("place"):
                continue
            url = _clean_str(row.get(3)) or None
            noa_code, noa_name, verb = METHOD_NOA_MAP.get(mname, ("591", "הזרקה לשריר", "הזרקה"))
            cur.execute("""
                INSERT INTO method_catalog (farm_id, name, noa_treatment_code, noa_treatment_name, verb, info_url, icon_url, is_active, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, TRUE, NOW())
                ON CONFLICT (farm_id, name) DO UPDATE SET
                    noa_treatment_code = EXCLUDED.noa_treatment_code,
                    noa_treatment_name = EXCLUDED.noa_treatment_name,
                    verb = EXCLUDED.verb,
                    info_url = COALESCE(NULLIF(EXCLUDED.info_url, ''), method_catalog.info_url),
                    icon_url = COALESCE(NULLIF(EXCLUDED.icon_url, ''), method_catalog.icon_url),
                    updated_at = NOW()
            """, (farm_id, mname, noa_code, noa_name, verb, url, url))
            if url:
                method_icons[mname] = url
            methods_count += 1
        # Ensure 'אחר' + 'הזרקה לוריד' exist too
        for extra_m in ("הזרקה לוריד", "טיפול מקומי", "אחר"):
            nc, nn, vb = METHOD_NOA_MAP.get(extra_m, ("591", "הזרקה לשריר", "טיפול"))
            cur.execute("""
                INSERT INTO method_catalog (farm_id, name, noa_treatment_code, noa_treatment_name, verb, is_active)
                VALUES (%s, %s, %s, %s, %s, TRUE)
                ON CONFLICT (farm_id, name) DO NOTHING
            """, (farm_id, extra_m, nc, nn, vb))

        # 3) Unified DrugCatalog: Excel 'תרופות' merged with NOA 877 medicines
        excel_drugs_map: dict[str, dict] = {}
        matched_noa_codes: set[str] = set()
        for row in sheets.get("תרופות", [])[1:]:
            dname = _clean_str(row.get(1))
            if not dname:
                continue
            dose = _clean_str(row.get(2)) or None
            def_inj = _clean_str(row.get(3)) or None
            per_day = _clean_str(row.get(4)) or None
            milk_days = _parse_pos_int(row.get(5))
            allowed_preg = _clean_str(row.get(6)) or None
            method = _clean_str(row.get(7)) or None
            info_url = _clean_str(row.get(8)) or None
            desc = _clean_str(row.get(10)) or None

            noa_hit, match_via = _match_noa_medicine(dname, noa_meds, explicit_map)
            if noa_hit:
                matched_noa_codes.add(noa_hit["code"])
            flags = {"from_excel": True, "from_noa": bool(noa_hit), "noa_match": match_via}
            cur.execute("""
                INSERT INTO drug_catalog (
                    farm_id, name, noa_code, noa_name, noa_group, package_type, package_volume, unit,
                    in_farmer_use, available_in_noa, dose, default_injections, per_day,
                    milk_discard_days, meat_discard_days, allowed_pregnant, method, info_url, description, source_flags
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NULL, %s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (farm_id, name) DO UPDATE SET
                    noa_code = COALESCE(EXCLUDED.noa_code, drug_catalog.noa_code),
                    noa_name = COALESCE(EXCLUDED.noa_name, drug_catalog.noa_name),
                    noa_group = COALESCE(EXCLUDED.noa_group, drug_catalog.noa_group),
                    package_type = COALESCE(EXCLUDED.package_type, drug_catalog.package_type),
                    package_volume = COALESCE(EXCLUDED.package_volume, drug_catalog.package_volume),
                    unit = COALESCE(EXCLUDED.unit, drug_catalog.unit),
                    dose = COALESCE(NULLIF(EXCLUDED.dose, ''), drug_catalog.dose),
                    default_injections = COALESCE(NULLIF(EXCLUDED.default_injections, ''), drug_catalog.default_injections),
                    per_day = COALESCE(NULLIF(EXCLUDED.per_day, ''), drug_catalog.per_day),
                    milk_discard_days = COALESCE(EXCLUDED.milk_discard_days, drug_catalog.milk_discard_days),
                    allowed_pregnant = COALESCE(NULLIF(EXCLUDED.allowed_pregnant, ''), drug_catalog.allowed_pregnant),
                    method = COALESCE(NULLIF(EXCLUDED.method, ''), drug_catalog.method),
                    info_url = COALESCE(NULLIF(EXCLUDED.info_url, ''), drug_catalog.info_url),
                    description = COALESCE(NULLIF(EXCLUDED.description, ''), drug_catalog.description),
                    source_flags = drug_catalog.source_flags || EXCLUDED.source_flags,
                    updated_at = NOW()
                RETURNING *
            """, (
                farm_id, dname,
                noa_hit["code"] if noa_hit else None,
                noa_hit["name"] if noa_hit else None,
                noa_hit["group"] if noa_hit else None,
                noa_hit["package"] if noa_hit else None,
                noa_hit["volume"] if noa_hit else None,
                noa_hit["unit"] if noa_hit else None,
                noa_hit["in_farmer_use"] if noa_hit else True,
                noa_hit["available"] if noa_hit else None,
                dose, def_inj, per_day, milk_days, allowed_preg, method, info_url, desc, json.dumps(flags)
            ))
            rec = dict(cur.fetchone())
            excel_drugs_map[dname.upper()] = rec

        # Also pull active / recently used NOA 877 medicines that weren't matched to an Excel drug yet
        cur.execute("""
            SELECT DISTINCT COALESCE(payload->'fields'->>'תרופה', payload->>'drug_name', '') AS dname
            FROM events_ledger
            WHERE event_category IN ('DIAG_TREAT', 'DRY_OFF')
              AND event_date >= NOW() - INTERVAL '365 days'
        """)
        used_noa_names = {_clean_str(r["dname"]) for r in cur.fetchall() if _clean_str(r["dname"])}
        noa_extra_added = 0
        for m in noa_meds:
            if m["code"] in matched_noa_codes:
                continue
            if not (m["in_farmer_use"] or m["name"] in used_noa_names):
                continue
            if not m["name"]:
                continue
            flags = {"from_excel": False, "from_noa": True, "noa_match": "noa_877_only"}
            cur.execute("""
                INSERT INTO drug_catalog (
                    farm_id, name, noa_code, noa_name, noa_group, package_type, package_volume, unit,
                    in_farmer_use, available_in_noa, milk_discard_days, meat_discard_days, source_flags
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NULL, %s::jsonb)
                ON CONFLICT (farm_id, name) DO UPDATE SET
                    noa_code = COALESCE(EXCLUDED.noa_code, drug_catalog.noa_code),
                    noa_name = COALESCE(EXCLUDED.noa_name, drug_catalog.noa_name),
                    updated_at = NOW()
            """, (
                farm_id, m["name"], m["code"], m["name"], m["group"], m["package"], m["volume"], m["unit"],
                m["in_farmer_use"], m["available"], m["milk_days"], json.dumps(flags)
            ))
            noa_extra_added += 1

        # Helper lookup by normalized drug token
        def lookup_drug(raw_drug: str) -> dict | None:
            up = _norm_token(raw_drug)
            if up in excel_drugs_map:
                return excel_drugs_map[up]
            for k, v in excel_drugs_map.items():
                if up and (k.startswith(up) or up.startswith(k)):
                    return v
            return None

        # 4) Collect 'הזרקות חדש' rows into treatment_tasks (multi-day expansion, batched!)
        task_batch: list[tuple] = []
        seen_ext: set[str] = set()
        for row in sheets.get("הזרקות חדש", [])[2:]:
            cow_raw = _clean_str(row.get(0))
            dname = _clean_str(row.get(1))
            if not cow_raw or not dname or not re.match(r"^\d+$", cow_raw):
                continue
            start_dt = _excel_serial_to_date(row.get(3))
            if not start_dt:
                continue
            dose = _clean_str(row.get(2))
            times_total = _parse_pos_int(row.get(4)) or 1
            end_raw_dt = _excel_serial_to_date(row.get(5))
            if end_raw_dt and end_raw_dt > start_dt:
                incl_end = end_raw_dt - dt.timedelta(days=1)
            else:
                incl_end = start_dt + dt.timedelta(days=max(0, times_total - 1))
            if (incl_end - start_dt).days > 21:
                incl_end = start_dt + dt.timedelta(days=21)

            cat = lookup_drug(dname)
            method = (cat.get("method") if cat else None) or "הזרקה לשריר"
            per_day = (cat.get("per_day") if cat else None) or "1"
            drug_label = _drug_label_for(dname, method, dose or (cat.get("dose") if cat else ""))
            img_url = cat.get("info_url") if cat else None
            m_img_url = method_icons.get(method)

            discard_days = _parse_pos_int(row.get(9))
            if discard_days is None and cat:
                discard_days = cat.get("milk_discard_days")
            milk_ok = _excel_serial_to_date(row.get(6))
            milk_req = bool((discard_days and discard_days > 0) or (milk_ok and milk_ok > incl_end))
            milk_until = (milk_ok - dt.timedelta(days=1)) if (milk_req and milk_ok and milk_ok > start_dt) else (
                incl_end + dt.timedelta(days=discard_days) if (milk_req and discard_days) else None
            )
            if milk_req and not milk_ok and milk_until:
                milk_ok = milk_until + dt.timedelta(days=1)

            cur_dt = start_dt
            while cur_dt <= incl_end:
                ext_key = f"excel:inj:{cow_raw}:{cur_dt.isoformat()}:{drug_label.upper()}"
                if ext_key not in seen_ext:
                    seen_ext.add(ext_key)
                    is_past_done = cur_dt < today
                    task_batch.append((
                        farm_id, cur_dt, "treatment", cow_raw, drug_label, method, dose or None, per_day,
                        start_dt, incl_end, is_past_done,
                        dt.datetime.combine(cur_dt, dt.time(12, 0), tzinfo=IL_TZ) if is_past_done else None,
                        "ייבוא מאקסל" if is_past_done else None, "excel",
                        None, None, None,
                        milk_req, milk_until, milk_ok, img_url, m_img_url, None, ext_key, None, "excel_import"
                    ))
                cur_dt += dt.timedelta(days=1)

        # 5) Collect 'סינכרון' and 'דאבל אובסינק' enrollments + schedule steps
        sync_headers = ["GB-1CC", "PG-2CC", "PG-2CC", "GB-1CC", "Doctor"]
        dbl_headers = ["GB-1CC", "PG-2CC", "GB-1CC", "GB-1CC", "PG-2CC", "PG-2CC", "GB-1CC (PM)", "Doctor"]
        sync_rows: list[tuple] = []
        seen_sync_ext: set[str] = set()
        pending_sync_tasks: list[tuple] = []

        def collect_sync(ptype: str, cow_raw: str, start_dt: dt.date | None, group_num: str, note: str, marked_exit: str, prev_sync: str, steps: list[dict]):
            is_neg = cow_raw.startswith("-")
            cow = cow_raw.lstrip("-")
            if not cow.isdigit():
                return
            is_active = not is_neg
            ext_key = f"excel:{ptype}:{cow_raw}:{start_dt.isoformat() if start_dt else 'na'}"
            if ext_key in seen_sync_ext:
                return
            seen_sync_ext.add(ext_key)
            sync_rows.append((farm_id, ptype, cow, group_num or None, start_dt, note or None, marked_exit or None, prev_sync or None, json.dumps(steps), is_active, ext_key))
            if not is_active:
                return
            for idx, st in enumerate(steps):
                sdate = _excel_serial_to_date(st["date"]) if isinstance(st["date"], str) else st["date"]
                if not sdate:
                    continue
                drug = st["step"]
                cat = lookup_drug(drug)
                img_url = cat.get("info_url") if cat else None
                m_img_url = method_icons.get("הזרקה לשריר")
                t_ext = f"excel:{ptype}:{cow}:{sdate.isoformat()}:{drug}:{idx}"
                if t_ext in seen_ext:
                    continue
                seen_ext.add(t_ext)
                is_past_done = sdate < today
                pending_sync_tasks.append((
                    farm_id, sdate, "sync", cow, drug,
                    "בדיקת רופא" if "DOCTOR" in drug.upper() else "הזרקה לשריר",
                    None, "1", start_dt or sdate, sdate, is_past_done,
                    dt.datetime.combine(sdate, dt.time(12, 0), tzinfo=IL_TZ) if is_past_done else None,
                    "ייבוא סינכרון" if is_past_done else None, "sync",
                    None, None, None,
                    False, None, None, img_url, m_img_url, note or None, t_ext, ext_key, "excel_import"
                ))

        for row in sheets.get("סינכרון", [])[3:]:
            cow_raw = _clean_str(row.get(1))
            if not cow_raw or not re.match(r"^-?\d+$", cow_raw):
                continue
            start_dt = _excel_serial_to_date(row.get(0))
            steps = []
            for idx, hdr in enumerate(sync_headers):
                s_dt = _excel_serial_to_date(row.get(5 + idx))
                if s_dt:
                    steps.append({"step": hdr, "date": s_dt.isoformat()})
            collect_sync("sync", cow_raw, start_dt, _clean_str(row.get(4)), _clean_str(row.get(2)), _clean_str(row.get(3)), _clean_str(row.get(10)), steps)

        for row in sheets.get("דאבל אובסינק", [])[4:]:
            cow_raw = _clean_str(row.get(1))
            if not cow_raw or not re.match(r"^-?\d+$", cow_raw):
                continue
            start_dt = _excel_serial_to_date(row.get(0))
            steps = []
            for idx, hdr in enumerate(dbl_headers):
                s_dt = _excel_serial_to_date(row.get(6 + idx))
                if s_dt:
                    steps.append({"step": hdr, "date": s_dt.isoformat()})
            collect_sync("double_ovsynch", cow_raw, start_dt, _clean_str(row.get(2)), "", "", "", steps)

        sync_count = 0
        pid_by_ext: dict[str, str] = {}
        if sync_rows:
            res_sync = execute_values(
                cur,
                """
                INSERT INTO sync_protocols (
                    farm_id, protocol_type, cow_number, group_num, start_date, note,
                    marked_exit, previous_sync, steps_json, is_active, external_key
                )
                VALUES %s
                ON CONFLICT (farm_id, external_key) DO UPDATE SET
                    steps_json = EXCLUDED.steps_json,
                    is_active = EXCLUDED.is_active,
                    updated_at = NOW()
                RETURNING external_key, protocol_id
                """,
                sync_rows,
                template="(%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s)",
                fetch=True,
            )
            pid_by_ext = {r["external_key"]: r["protocol_id"] for r in res_sync}
            sync_count = len(pid_by_ext)

        for pt in pending_sync_tasks:
            lst = list(pt)
            lst[24] = pid_by_ext.get(lst[24])
            task_batch.append(tuple(lst))

        # 6) Backfill recent 120d NOA DIAG_TREAT events in memory against drug_catalog
        cur.execute("SELECT * FROM drug_catalog WHERE farm_id = %s", (farm_id,))
        all_dcats = list(cur.fetchall())
        cur.execute("""
            SELECT DISTINCT ON (a.farm_tag, e.event_date::date, COALESCE(e.payload->'fields'->>'תרופה', ''))
                a.farm_tag, e.event_date::date AS edate, e.payload
            FROM events_ledger e
            JOIN animals a ON a.animal_uuid = e.animal_uuid
            WHERE e.event_category = 'DIAG_TREAT'
              AND e.event_date >= NOW() - INTERVAL '120 days'
            ORDER BY a.farm_tag, e.event_date::date, COALESCE(e.payload->'fields'->>'תרופה', ''), e.event_date DESC
        """)
        noa_hist_tasks = 0
        for r in cur.fetchall():
            cow = _clean_str(r["farm_tag"])
            edate = r["edate"]
            fields = (r["payload"] or {}).get("fields") or {}
            raw_drug = _clean_str(fields.get("תרופה"))
            if not cow or not raw_drug or raw_drug == "כללי":
                continue
            treat_method = _clean_str(fields.get("טיפול")) or "הזרקה לשריר"
            diag = _clean_str(fields.get("אבחנה"))
            notes = _clean_str(fields.get("הערות"))
            dcat = None
            rd_up = raw_drug.upper()
            for cand in all_dcats:
                if (cand["name"] or "").upper() == rd_up or (cand.get("noa_name") or "").upper() == rd_up or ((cand["name"] or "") and (cand["name"] or "").upper() in rd_up):
                    dcat = cand
                    break
            display_drug = dcat["name"] if dcat else raw_drug
            mdays = dcat["milk_discard_days"] if dcat and dcat["milk_discard_days"] is not None else None
            milk_req = bool(mdays and mdays > 0)
            milk_until = (edate + dt.timedelta(days=mdays)) if milk_req else None
            milk_ok = (milk_until + dt.timedelta(days=1)) if milk_until else None
            ext_key = f"noa:diag:{cow}:{edate.isoformat()}:{display_drug.upper()}"
            if ext_key in seen_ext:
                continue
            seen_ext.add(ext_key)
            task_batch.append((
                farm_id, edate, "treatment", cow, display_drug, treat_method, None, "1",
                edate, edate, True,
                dt.datetime.combine(edate, dt.time(12, 0), tzinfo=IL_TZ),
                "נועה (אבחנות וטיפולים)", "noa",
                diag or None, diag or None, f"נועה: {raw_drug}" + (f" · {notes}" if notes else ""),
                milk_req, milk_until, milk_ok,
                dcat["info_url"] if dcat else None,
                method_icons.get(treat_method),
                None, ext_key, None, "noa_sync"
            ))
            noa_hist_tasks += 1

        inj_tasks = len(task_batch)
        sync_tasks = len(pending_sync_tasks)
        if task_batch:
            execute_values(
                cur,
                """
                INSERT INTO treatment_tasks (
                    farm_id, injection_date, section, cow_number, drug, treatment_type, dose,
                    times_per_day, start_date, end_date, done, done_at, done_by, source,
                    reason, reason_noa_name, reason_note,
                    milk_discard_required, milk_discard_until, milk_ok_date,
                    image_url, method_image_url, notes, external_key, protocol_id, created_by
                )
                VALUES %s
                ON CONFLICT (farm_id, external_key) DO NOTHING
                """,
                task_batch,
                page_size=250,
            )

        # 7) Recompute pregnant_warning for upcoming/recent tasks against HERD_SNAPSHOT latest_snap
        cur.execute("""
            WITH latest_snap AS (
                SELECT DISTINCT ON (a.farm_tag)
                    a.farm_tag,
                    COALESCE(NULLIF(e.payload->>'days_pregnant', '')::int, 0) AS days_pregnant
                FROM events_ledger e
                JOIN animals a ON a.animal_uuid = e.animal_uuid
                WHERE e.event_category = 'HERD_SNAPSHOT'
                  AND a.herd_status = 'ACTIVE'
                ORDER BY a.farm_tag, e.event_date DESC
            )
            UPDATE treatment_tasks t
            SET pregnant_warning = TRUE
            FROM latest_snap ls, drug_catalog d
            WHERE t.farm_id = %s
              AND t.is_deleted = FALSE
              AND t.injection_date >= %s
              AND ls.farm_tag = t.cow_number
              AND ls.days_pregnant > 0
              AND d.farm_id = t.farm_id
              AND (UPPER(t.drug) = UPPER(d.name) OR UPPER(t.drug) LIKE UPPER(d.name) || '-%%')
              AND COALESCE(d.allowed_pregnant, '') LIKE 'לא%%'
        """, (farm_id, today - dt.timedelta(days=14)))

        # 8) Stamp sync meta & version
        cur.execute("""
            INSERT INTO treatment_sync_meta (farm_id, synced_at, source_name, details)
            VALUES (%s, NOW(), %s, %s::jsonb)
            ON CONFLICT (farm_id) DO UPDATE SET
                synced_at = NOW(),
                source_name = EXCLUDED.source_name,
                details = EXCLUDED.details
        """, (farm_id, workbook_path.name, json.dumps({"inj_tasks": inj_tasks, "sync_tasks": sync_tasks, "noa_hist": noa_hist_tasks})))

        cur.execute("""
            INSERT INTO app_state_versions (farm_id, app_key, version, updated_at)
            VALUES (%s, 'treatments', 1, NOW())
            ON CONFLICT (farm_id, app_key) DO UPDATE SET
                version = app_state_versions.version + 1,
                updated_at = NOW()
        """, (farm_id,))

        conn.commit()
        cur.execute("SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE noa_code IS NOT NULL) AS with_noa FROM drug_catalog WHERE farm_id = %s", (farm_id,))
        dc_stats = dict(cur.fetchone())
        cur.execute("SELECT COUNT(*) AS total FROM treatment_tasks WHERE farm_id = %s AND is_deleted = FALSE", (farm_id,))
        tt_stats = dict(cur.fetchone())
        return {
            "farm_id": farm_id,
            "workers": worker_summary,
            "methods_imported": methods_count,
            "drug_catalog": dc_stats,
            "noa_extra_drugs_added": noa_extra_added,
            "excel_inj_tasks_inserted": inj_tasks,
            "sync_protocols_upserted": sync_count,
            "sync_tasks_inserted": sync_tasks,
            "noa_recent_tasks_inserted": noa_hist_tasks,
            "treatment_tasks_total": tt_stats["total"],
        }
    finally:
        conn.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--farm", default="0320013")
    ap.add_argument("--workbook", default=str(DEFAULT_WORKBOOK))
    args = ap.parse_args()
    res = run_import(args.farm, Path(args.workbook))
    print(json.dumps(res, ensure_ascii=False, indent=2))
