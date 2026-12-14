#!/usr/bin/env python3
"""Merge BakAI-II-Drug-Catalog-NOA seed files into Neon unified drug_catalog & drug_code_map.

Applies:
- all 44 DrugCodeMap.json records (exact NOA table 877 code + Hebrew name + confidence)
- catalog_extras.json (PG, Nafpenzal DC, PGF-VAX, Gentagect 10%, Calci-Cal 500, etc.)
- curated drug_images_resolved.json (40 drug images) + method_images_resolved.json (6 method icons)
- updates treatment_tasks missing images from the curated catalogs
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import RealDictCursor

REPO_ROOT = Path(__file__).resolve().parent.parent
SEED_DIR = REPO_ROOT / "ingestion" / "seed_data"
load_dotenv(REPO_ROOT / ".env.local")
load_dotenv(REPO_ROOT / ".env")


def _norm_alpha(s: str) -> str:
    return re.sub(r"[^A-Za-z]", "", (s or "")).upper()


def _parse_int(v):
    if v in (None, ""):
        return None
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def main(farm_id: str = "0320013") -> dict:
    db_url = os.getenv("DATABASE_URL") or os.getenv("NEON_DATABASE_URL")
    conn = psycopg2.connect(db_url, cursor_factory=RealDictCursor)
    try:
        cur = conn.cursor()

        # Ensure updated status check constraint on noa_treatment_outbox
        cur.execute("""
            DO $$
            DECLARE c_name text;
            BEGIN
                SELECT conname INTO c_name
                FROM pg_constraint
                WHERE conrelid = 'noa_treatment_outbox'::regclass
                  AND contype = 'c'
                  AND pg_get_constraintdef(oid) LIKE '%status%';
                IF c_name IS NOT NULL THEN
                    EXECUTE format('ALTER TABLE noa_treatment_outbox DROP CONSTRAINT %I', c_name);
                END IF;
                ALTER TABLE noa_treatment_outbox
                    ADD CONSTRAINT noa_treatment_outbox_status_check
                    CHECK (status IN ('pending', 'needs_review', 'sent', 'verified', 'skipped', 'failed'));
            END $$;
        """)

        dcm = json.loads((SEED_DIR / "DrugCodeMap.json").read_text(encoding="utf-8-sig"))
        extras = json.loads((SEED_DIR / "catalog_extras.json").read_text(encoding="utf-8-sig")).get("drugs", [])
        drug_imgs = json.loads((SEED_DIR / "drug_images_resolved.json").read_text(encoding="utf-8"))
        method_imgs = json.loads((SEED_DIR / "method_images_resolved.json").read_text(encoding="utf-8"))

        # Load NOA 877 reference rows by code
        cur.execute("SELECT item_code, item_name, row_data FROM farm_reference_rows WHERE table_key = 'medicines'")
        noa_by_code = {str(r["item_code"]).strip(): r for r in cur.fetchall() if r.get("item_code")}

        # 1) Curated method icons
        methods_updated = 0
        for mname, url in method_imgs.items():
            cur.execute(
                """
                UPDATE method_catalog
                SET icon_url = %s, info_url = COALESCE(NULLIF(info_url,''), %s), updated_at = NOW()
                WHERE farm_id = %s AND name = %s
                """,
                (url, url, farm_id, mname),
            )
            methods_updated += cur.rowcount
        # Add 'עירוי תת עורי' and 'יבוש' if missing
        cur.execute(
            """
            INSERT INTO method_catalog (farm_id, name, noa_treatment_code, noa_treatment_name, verb, icon_url, info_url, is_active)
            VALUES (%s, 'עירוי תת עורי', '592', 'הזרקה תת עורית', 'הזרקה', %s, %s, TRUE)
            ON CONFLICT (farm_id, name) DO UPDATE SET icon_url = EXCLUDED.icon_url, updated_at = NOW()
            """,
            (farm_id, method_imgs.get("עירוי תת עורי"), method_imgs.get("עירוי תת עורי")),
        )
        cur.execute(
            """
            INSERT INTO method_catalog (farm_id, name, noa_treatment_code, noa_treatment_name, verb, is_active)
            VALUES (%s, 'יבוש', NULL, NULL, 'ייבוש', TRUE)
            ON CONFLICT (farm_id, name) DO NOTHING
            """,
            (farm_id,),
        )

        # 2) Upsert all 44 DrugCodeMap entries into drug_code_map + merge into drug_catalog
        img_by_alpha = {_norm_alpha(k): v for k, v in drug_imgs.items() if _norm_alpha(k)}
        dcm_count = 0
        drugs_merged = 0
        for row in dcm:
            app_drug = str(row.get("app_drug") or "").strip()
            if not app_drug:
                continue
            noa_code_raw = row.get("noa_code")
            noa_code = str(int(float(noa_code_raw))) if noa_code_raw is not None else None
            noa_name = row.get("noa_name")
            conf = row.get("confidence") or "high"
            cur.execute(
                """
                INSERT INTO drug_code_map (farm_id, app_drug, noa_code, noa_name, confidence, verified)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (farm_id, app_drug) DO UPDATE SET
                    noa_code = EXCLUDED.noa_code,
                    noa_name = EXCLUDED.noa_name,
                    confidence = EXCLUDED.confidence,
                    verified = EXCLUDED.verified,
                    updated_at = NOW()
                """,
                (farm_id, app_drug, noa_code, noa_name, conf, conf == "high"),
            )
            dcm_count += 1

            # Merge into drug_catalog (match by exact name or alpha key, skip inserting DOCTOR=0 as injectable drug unless kept separate)
            nref = noa_by_code.get(noa_code or "")
            rd = (nref or {}).get("row_data") or {}
            img_url = drug_imgs.get(app_drug) or img_by_alpha.get(_norm_alpha(app_drug))
            if noa_code == "0":
                continue

            cur.execute(
                "SELECT drug_id, name FROM drug_catalog WHERE farm_id = %s AND UPPER(name) = UPPER(%s) LIMIT 1",
                (farm_id, app_drug),
            )
            hit = cur.fetchone()
            if not hit:
                # Try matching normalized alpha key among existing Excel drugs
                cur.execute("SELECT drug_id, name FROM drug_catalog WHERE farm_id = %s", (farm_id,))
                ak = _norm_alpha(app_drug)
                for dc in cur.fetchall():
                    if _norm_alpha(dc["name"]) == ak and ak:
                        hit = dc
                        break

            flags = {"from_dcm": True, "dcm_confidence": conf, "from_noa": bool(noa_code)}
            if hit:
                cur.execute(
                    """
                    UPDATE drug_catalog SET
                        noa_code = COALESCE(%s, noa_code),
                        noa_name = COALESCE(%s, noa_name),
                        noa_group = COALESCE(%s, noa_group),
                        package_type = COALESCE(%s, package_type),
                        package_volume = COALESCE(%s, package_volume),
                        unit = COALESCE(%s, unit),
                        info_url = COALESCE(%s, info_url),
                        source_flags = source_flags || %s::jsonb,
                        updated_at = NOW()
                    WHERE drug_id = %s
                    """,
                    (
                        noa_code, noa_name,
                        rd.get("קבוצה"), rd.get("מארז"), rd.get("גודל/נפח"), rd.get("יחמ\"ד"),
                        img_url, json.dumps(flags), hit["drug_id"]
                    ),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO drug_catalog (
                        farm_id, name, noa_code, noa_name, noa_group, package_type, package_volume, unit,
                        milk_discard_days, meat_discard_days, info_url, source_flags
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NULL, %s, %s::jsonb)
                    ON CONFLICT (farm_id, name) DO UPDATE SET
                        noa_code = COALESCE(EXCLUDED.noa_code, drug_catalog.noa_code),
                        noa_name = COALESCE(EXCLUDED.noa_name, drug_catalog.noa_name),
                        info_url = COALESCE(EXCLUDED.info_url, drug_catalog.info_url),
                        updated_at = NOW()
                    """,
                    (
                        farm_id, app_drug, noa_code, noa_name,
                        rd.get("קבוצה"), rd.get("מארז"), rd.get("גודל/נפח"), rd.get("יחמ\"ד"),
                        _parse_int(rd.get("ימי המתנה חלב")), img_url, json.dumps(flags)
                    ),
                )
            drugs_merged += 1

        # 3) Upsert catalog_extras.json (PG, Nafpenzal DC, etc.) + curated images
        extras_merged = 0
        for ex in extras:
            name = str(ex.get("name") or "").strip()
            if not name:
                continue
            img_url = drug_imgs.get(name) or img_by_alpha.get(_norm_alpha(name)) or (ex.get("info_url") or None)
            milk_days = _parse_int(ex.get("milk_discard_days"))
            cur.execute(
                """
                INSERT INTO drug_catalog (
                    farm_id, name, dose, default_injections, per_day,
                    milk_discard_days, meat_discard_days, allowed_pregnant, method, info_url, description, source_flags
                )
                VALUES (%s, %s, %s, %s, %s, %s, NULL, %s, %s, %s, %s, '{"from_extras": true}'::jsonb)
                ON CONFLICT (farm_id, name) DO UPDATE SET
                    dose = COALESCE(NULLIF(EXCLUDED.dose, ''), drug_catalog.dose),
                    default_injections = COALESCE(NULLIF(EXCLUDED.default_injections, ''), drug_catalog.default_injections),
                    per_day = COALESCE(NULLIF(EXCLUDED.per_day, ''), drug_catalog.per_day),
                    milk_discard_days = COALESCE(EXCLUDED.milk_discard_days, drug_catalog.milk_discard_days),
                    allowed_pregnant = COALESCE(NULLIF(EXCLUDED.allowed_pregnant, ''), drug_catalog.allowed_pregnant),
                    method = COALESCE(NULLIF(EXCLUDED.method, ''), drug_catalog.method),
                    info_url = COALESCE(NULLIF(EXCLUDED.info_url, ''), drug_catalog.info_url),
                    source_flags = drug_catalog.source_flags || EXCLUDED.source_flags,
                    updated_at = NOW()
                """,
                (
                    farm_id, name,
                    ex.get("dose") or None,
                    str(ex.get("default_injections")) if ex.get("default_injections") not in (None, "") else None,
                    str(ex.get("per_day")) if ex.get("per_day") not in (None, "") else None,
                    milk_days,
                    ex.get("allowed_pregnant") or None,
                    ex.get("method") or None,
                    img_url,
                    ex.get("_note") or None,
                ),
            )
            extras_merged += 1

        # 4) Apply curated images for any remaining drug_catalog rows matching drug_images_resolved.json
        for raw_name, url in drug_imgs.items():
            cur.execute(
                """
                UPDATE drug_catalog
                SET info_url = %s, updated_at = NOW()
                WHERE farm_id = %s AND (UPPER(name) = UPPER(%s) OR UPPER(REPLACE(name,' ','')) = UPPER(REPLACE(%s,' ','')))
                """,
                (url, farm_id, raw_name, raw_name),
            )

        # Bump state version so connected phones pick up updated images/catalog immediately
        cur.execute(
            """
            INSERT INTO app_state_versions (farm_id, app_key, version, updated_at)
            VALUES (%s, 'treatments', 1, NOW())
            ON CONFLICT (farm_id, app_key) DO UPDATE SET
                version = app_state_versions.version + 1,
                updated_at = NOW()
            """,
            (farm_id,),
        )
        conn.commit()
        cur.execute("SELECT COUNT(*) AS dcm_cnt FROM drug_code_map WHERE farm_id = %s", (farm_id,))
        dcm_total = cur.fetchone()["dcm_cnt"]
        cur.execute("SELECT COUNT(*) AS img_cnt FROM drug_catalog WHERE farm_id = %s AND info_url LIKE '/app/%%'", (farm_id,))
        local_imgs = cur.fetchone()["img_cnt"]
        return {
            "drug_code_map_total": dcm_total,
            "dcm_rows_processed": dcm_count,
            "drugs_merged": drugs_merged,
            "extras_merged": extras_merged,
            "methods_updated": methods_updated,
            "local_vendored_drug_images": local_imgs,
        }
    finally:
        conn.close()


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2))
