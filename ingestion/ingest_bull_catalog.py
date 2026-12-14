"""Idempotent ingestion of Israeli / US bull genetic merits (ק"ג חמ"מ / PD20) into Neon.

Supports:
1. NOA sire allocation Excel exports (`פרים *.xlsx`, header row 2, `ק"ג חמ"מ`).
2. Israeli weighted sire table Excel exports (`*לוח פרים*.xlsx`, header row 1, `חמ''מ PD20`).
3. Verified active Feryon/Sion US proof catalog (`לוח פרים ספטמבר - דצמבר 2026 פריון.pdf`, Aug 2026 proof).
"""
from __future__ import annotations

import argparse
import os
from datetime import date
from pathlib import Path
from typing import Any

import polars as pl
import psycopg2
from dotenv import load_dotenv

# Verified bulls from C:\Users\SagiGurfinkel\OneDrive\AIShare\לוחות פרים\לוח פרים ספטמבר - דצמבר 2026 פריון.pdf (Aug 2026 proof)
FERYON_AUG_2026_BULLS: list[dict[str, Any]] = [
    {"bull_id": "6167", "bull_name": "סאק G", "ecm_bv": 1637.0, "milk_kg": 1755.0, "fat_kg": 104.0, "protein_kg": 58.0},
    {"bull_id": "6213", "bull_name": "ש. אמו G", "ecm_bv": 1571.0, "milk_kg": 1088.0, "fat_kg": 129.0, "protein_kg": 58.0},
    {"bull_id": "6133", "bull_name": "דיי טריפ G", "ecm_bv": 1494.0, "milk_kg": 1268.0, "fat_kg": 108.0, "protein_kg": 49.0},
    {"bull_id": "6217", "bull_name": "ר. טינן G", "ecm_bv": 1490.0, "milk_kg": 2377.0, "fat_kg": 99.0, "protein_kg": 67.0},
    {"bull_id": "6214", "bull_name": "הייליין G", "ecm_bv": 1369.0, "milk_kg": 732.0, "fat_kg": 119.0, "protein_kg": 47.0},
    {"bull_id": "6132", "bull_name": "אטוז G", "ecm_bv": 1534.0, "milk_kg": 717.0, "fat_kg": 110.0, "protein_kg": 54.0},
    {"bull_id": "6137", "bull_name": "רוקרס G", "ecm_bv": 1502.0, "milk_kg": 606.0, "fat_kg": 110.0, "protein_kg": 51.0},
    {"bull_id": "6215", "bull_name": "פ. רוני G", "ecm_bv": 1407.0, "milk_kg": 316.0, "fat_kg": 124.0, "protein_kg": 46.0},
    {"bull_id": "6185", "bull_name": "הודיה G", "ecm_bv": 1265.0, "milk_kg": 905.0, "fat_kg": 80.0, "protein_kg": 38.0},
    {"bull_id": "6216", "bull_name": "סולאס G", "ecm_bv": 1210.0, "milk_kg": 993.0, "fat_kg": 90.0, "protein_kg": 45.0},
    {"bull_id": "6165", "bull_name": "קאסדיה G", "ecm_bv": 1272.0, "milk_kg": 692.0, "fat_kg": 59.0, "protein_kg": 40.0},
    {"bull_id": "6218", "bull_name": "פא-קינג G", "ecm_bv": 1537.0, "milk_kg": 491.0, "fat_kg": 114.0, "protein_kg": 47.0},
    {"bull_id": "6164", "bull_name": "אוליוור G", "ecm_bv": 1281.0, "milk_kg": -191.0, "fat_kg": 89.0, "protein_kg": 30.0},
    {"bull_id": "6181", "bull_name": "מיינרד G", "ecm_bv": 1699.0, "milk_kg": 2000.0, "fat_kg": 117.0, "protein_kg": 76.0},
    {"bull_id": "6219", "bull_name": "רטלסנייק G", "ecm_bv": 1419.0, "milk_kg": 1271.0, "fat_kg": 105.0, "protein_kg": 55.0},
    {"bull_id": "6183", "bull_name": "אינדיפנדט G", "ecm_bv": 1444.0, "milk_kg": 961.0, "fat_kg": 111.0, "protein_kg": 50.0},
    {"bull_id": "6186", "bull_name": "ר.פירס G", "ecm_bv": 1578.0, "milk_kg": 2295.0, "fat_kg": 112.0, "protein_kg": 72.0},
    {"bull_id": "6166", "bull_name": "רפיוט G", "ecm_bv": 1518.0, "milk_kg": 1044.0, "fat_kg": 122.0, "protein_kg": 60.0},
    {"bull_id": "6057", "bull_name": "ספרנקל G", "ecm_bv": 1482.0, "milk_kg": 501.0, "fat_kg": 118.0, "protein_kg": 53.0},
    {"bull_id": "6152", "bull_name": "אוליוס G", "ecm_bv": 1463.0, "milk_kg": 555.0, "fat_kg": 101.0, "protein_kg": 53.0},
    {"bull_id": "6120", "bull_name": "סרנו G", "ecm_bv": 1606.0, "milk_kg": 812.0, "fat_kg": 124.0, "protein_kg": 57.0},
    {"bull_id": "6107", "bull_name": "קוקיו G", "ecm_bv": 1488.0, "milk_kg": 1180.0, "fat_kg": 95.0, "protein_kg": 51.0},
    {"bull_id": "5634", "bull_name": "אסקומנדר G", "ecm_bv": 1676.0, "milk_kg": 1932.0, "fat_kg": 125.0, "protein_kg": 75.0},
    {"bull_id": "6150", "bull_name": "טרופיקנה G", "ecm_bv": 1470.0, "milk_kg": 933.0, "fat_kg": 81.0, "protein_kg": 59.0},
    {"bull_id": "6000", "bull_name": "ג'מפרונד G", "ecm_bv": 1502.0, "milk_kg": 1387.0, "fat_kg": 87.0, "protein_kg": 64.0},
]


def _num(v: Any) -> float | None:
    if v is None:
        return None
    s = str(v).strip().replace(",", "")
    if not s or s in ("--", "-", "None"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def ensure_bull_schema(conn) -> None:
    with conn.cursor() as cur:
        cur.execute("""
            ALTER TABLE animals ADD COLUMN IF NOT EXISTS genetic_ecm_bv DECIMAL(8,2);
            CREATE TABLE IF NOT EXISTS bull_genetic_merits (
                bull_id VARCHAR(30) PRIMARY KEY,
                bull_name TEXT,
                breed VARCHAR(40),
                ecm_bv DECIMAL(8,2),
                ecm_pd20 DECIMAL(8,2),
                milk_kg DECIMAL(8,2),
                fat_kg DECIMAL(8,2),
                protein_kg DECIMAL(8,2),
                ati DECIMAL(8,2),
                source_name TEXT,
                proof_date DATE,
                updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
            );
        """)
    conn.commit()


def _upsert_bulls(conn, records: list[dict[str, Any]]) -> int:
    if not records:
        return 0
    ensure_bull_schema(conn)
    with conn.cursor() as cur:
        for r in records:
            cur.execute("""
                INSERT INTO bull_genetic_merits (
                    bull_id, bull_name, breed, ecm_bv, ecm_pd20,
                    milk_kg, fat_kg, protein_kg, ati, source_name, proof_date, updated_at
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, NOW())
                ON CONFLICT (bull_id) DO UPDATE SET
                    bull_name = COALESCE(NULLIF(EXCLUDED.bull_name, ''), bull_genetic_merits.bull_name),
                    breed = COALESCE(NULLIF(EXCLUDED.breed, ''), bull_genetic_merits.breed),
                    ecm_bv = CASE
                        WHEN bull_genetic_merits.proof_date IS NULL OR EXCLUDED.proof_date >= bull_genetic_merits.proof_date
                        THEN COALESCE(EXCLUDED.ecm_bv, bull_genetic_merits.ecm_bv)
                        ELSE bull_genetic_merits.ecm_bv
                    END,
                    ecm_pd20 = COALESCE(EXCLUDED.ecm_pd20, bull_genetic_merits.ecm_pd20),
                    milk_kg = COALESCE(EXCLUDED.milk_kg, bull_genetic_merits.milk_kg),
                    fat_kg = COALESCE(EXCLUDED.fat_kg, bull_genetic_merits.fat_kg),
                    protein_kg = COALESCE(EXCLUDED.protein_kg, bull_genetic_merits.protein_kg),
                    ati = COALESCE(EXCLUDED.ati, bull_genetic_merits.ati),
                    source_name = CASE
                        WHEN bull_genetic_merits.proof_date IS NULL OR EXCLUDED.proof_date >= bull_genetic_merits.proof_date
                        THEN EXCLUDED.source_name
                        ELSE bull_genetic_merits.source_name
                    END,
                    proof_date = GREATEST(COALESCE(bull_genetic_merits.proof_date, EXCLUDED.proof_date), EXCLUDED.proof_date),
                    updated_at = NOW()
            """, (
                r["bull_id"],
                r.get("bull_name"),
                r.get("breed") or "הולשטיין",
                r.get("ecm_bv"),
                r.get("ecm_pd20"),
                r.get("milk_kg"),
                r.get("fat_kg"),
                r.get("protein_kg"),
                r.get("ati"),
                r.get("source_name"),
                r.get("proof_date"),
            ))
    conn.commit()
    return len(records)


def ingest_weighted_bull_xlsx(path: Path, conn, proof_date: date | None = None) -> int:
    df = pl.read_excel(path, has_header=False)
    rows = df.rows()
    hdr_idx = None
    for i, r in enumerate(rows[:5]):
        vals = [str(c or "").strip() for c in r]
        if "מספר הפר" in vals and "שם הפר" in vals:
            hdr_idx = i
            break
    if hdr_idx is None:
        return 0
    hdrs = [str(c or "").strip() for c in rows[hdr_idx]]
    idx_map = {h: idx for idx, h in enumerate(hdrs)}
    pdate = proof_date or date(2025, 4, 23)
    recs: list[dict[str, Any]] = []
    for r in rows[hdr_idx + 1:]:
        bid = str(r[idx_map["מספר הפר"]] or "").strip()
        if not bid or not bid.isdigit():
            continue
        bname = str(r[idx_map["שם הפר"]] or "").strip()
        pd20 = _num(r[idx_map["חמ''מ PD20"]]) if "חמ''מ PD20" in idx_map else None
        milk = _num(r[idx_map["חלב ק''ג"]]) if "חלב ק''ג" in idx_map else None
        fat = _num(r[idx_map["שומן ק''ג"]]) if "שומן ק''ג" in idx_map else None
        prot = _num(r[idx_map["חלבון"]]) if "חלבון" in idx_map else None
        if pd20 is None:
            continue
        recs.append({
            "bull_id": bid,
            "bull_name": bname,
            "breed": "הולשטיין",
            "ecm_bv": pd20,
            "ecm_pd20": pd20,
            "milk_kg": milk,
            "fat_kg": fat,
            "protein_kg": prot,
            "source_name": path.name,
            "proof_date": pdate,
        })
    return _upsert_bulls(conn, recs)


def ingest_noa_bull_allocation_xlsx(path: Path, conn, proof_date: date | None = None) -> int:
    df = pl.read_excel(path, read_options={"header_row": 2})
    if "מספר פר" not in df.columns:
        return 0
    pdate = proof_date or date(2026, 10, 13)
    recs: list[dict[str, Any]] = []
    for r in df.to_dicts():
        bid = str(r.get("מספר פר") or "").strip()
        if not bid or not bid.isdigit():
            continue
        ecm = _num(r.get('ק"ג חמ"מ'))
        if ecm is None:
            continue
        recs.append({
            "bull_id": bid,
            "bull_name": str(r.get("שם פר") or "").strip(),
            "breed": "הולשטיין",
            "ecm_bv": ecm,
            "ecm_pd20": ecm,
            "milk_kg": _num(r.get('ק"ג חלב')),
            "fat_kg": _num(r.get('ק"ג שומן')),
            "protein_kg": _num(r.get('ק"ג חלבון')),
            "ati": _num(r.get('אט"י')),
            "source_name": path.name,
            "proof_date": pdate,
        })
    return _upsert_bulls(conn, recs)


def load_all_known_catalogs(conn) -> dict[str, int]:
    counts: dict[str, int] = {}
    p_2025 = Path(r"C:\Users\SagiGurfinkel\Desktop\20250423 לוח פרים מדורג ממושקל.xlsx")
    if p_2025.exists():
        counts["weighted_2025"] = ingest_weighted_bull_xlsx(p_2025, conn, date(2025, 4, 23))

    feryon_recs = [
        {
            **b,
            "breed": "הולשטיין",
            "ecm_pd20": b["ecm_bv"],
            "source_name": "לוח פרים ספטמבר - דצמבר 2026 פריון.pdf",
            "proof_date": date(2026, 8, 15),
        }
        for b in FERYON_AUG_2026_BULLS
    ]
    counts["feryon_aug2026"] = _upsert_bulls(conn, feryon_recs)

    p_noa_bulls = Path(r"C:\Users\SagiGurfinkel\OneDrive\AIShare\NOAShare\פרים 20261013.xlsx")
    if p_noa_bulls.exists():
        counts["noa_bulls_20261013"] = ingest_noa_bull_allocation_xlsx(p_noa_bulls, conn, date(2026, 10, 13))
    return counts


if __name__ == "__main__":
    load_dotenv(Path(__file__).resolve().parents[1] / ".env.local")
    parser = argparse.ArgumentParser(description="Ingest bull ECM catalogs into Neon bull_genetic_merits")
    parser.add_argument("--xlsx", type=Path, help="Optional single bull Excel file to ingest")
    args = parser.parse_args()

    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    try:
        if args.xlsx:
            n = ingest_noa_bull_allocation_xlsx(args.xlsx, conn) or ingest_weighted_bull_xlsx(args.xlsx, conn)
            print({"ingested": n, "file": str(args.xlsx)})
        else:
            print(load_all_known_catalogs(conn))
    finally:
        conn.close()
