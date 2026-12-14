#!/usr/bin/env python3
"""Import recent Base44 gurfimilk-320013-injections.json records idempotently into Neon."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path

import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import RealDictCursor

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_JSON = Path("C:/Users/SagiGurfinkel/.gemini/antigravity/brain/7287238b-9d92-4b8e-bbe5-889aeaa3baab/scratch/recent_injections.json")
load_dotenv(REPO_ROOT / ".env.local")
load_dotenv(REPO_ROOT / ".env")


def _d10(v):
    if not v:
        return None
    s = str(v).strip()
    return s[:10] if len(s) >= 10 else None


def _norm_drug_key(s: str) -> str:
    return re.sub(r"[\s_-]+", "", re.sub(r"[\s-]*\d+[\s.]*cc$", "", (s or "").lower())).strip()


def run(json_path: Path = DEFAULT_JSON, farm_id: str = "0320013") -> dict:
    payload = json.loads(json_path.read_text(encoding="utf-8-sig"))
    app_recs = list(payload.get("InjectionTask") or [])
    ofd_recs = list((payload.get("official_farm_db") or {}).get("InjectionTask") or [])

    # Combine without duplicates by natural identity (cow, injection_date, drug, section)
    merged: dict[tuple, dict] = {}
    for rec in app_recs + ofd_recs:
        cow = str(rec.get("cow_number") or "").strip()
        inj = _d10(rec.get("injection_date"))
        drug = str(rec.get("drug") or "").strip()
        sec = str(rec.get("section") or "treatment").strip()
        if not cow or not inj or not drug:
            continue
        k = (cow, inj, drug.upper(), sec)
        prev = merged.get(k)
        if not prev:
            merged[k] = rec
        else:
            # Prefer done=True or richer protocol/reason fields
            if (rec.get("done") and not prev.get("done")) or (rec.get("protocol_name") and not prev.get("protocol_name")):
                merged[k] = {**prev, **rec}

    db_url = os.getenv("DATABASE_URL") or os.getenv("NEON_DATABASE_URL")
    conn = psycopg2.connect(db_url, cursor_factory=RealDictCursor)
    try:
        cur = conn.cursor()
        # Ensure columns added in farm_schema.sql exist on live Neon
        cur.execute("""
            ALTER TABLE treatment_tasks
                ADD COLUMN IF NOT EXISTS pregnant_days INTEGER,
                ADD COLUMN IF NOT EXISTS pregnant_warning_text TEXT,
                ADD COLUMN IF NOT EXISTS protocol_name TEXT,
                ADD COLUMN IF NOT EXISTS protocol_steps TEXT;
        """)

        cur.execute("SELECT name, info_url FROM drug_catalog WHERE farm_id = %s", (farm_id,))
        drug_img_map = {_norm_drug_key(r["name"]): r["info_url"] for r in cur.fetchall() if r.get("info_url")}

        cur.execute("SELECT name, icon_url, info_url FROM method_catalog WHERE farm_id = %s", (farm_id,))
        meth_img_map = {str(r["name"]).strip(): (r.get("icon_url") or r.get("info_url")) for r in cur.fetchall() if (r.get("icon_url") or r.get("info_url"))}

        inserted = updated = 0
        for (cow, inj, _d_up, sec), rec in merged.items():
            drug = str(rec.get("drug") or "").strip()
            method = str(rec.get("treatment_type") or "").strip() or None
            img_url = drug_img_map.get(_norm_drug_key(drug)) or rec.get("image_url")
            m_img_url = meth_img_map.get(method or "") or rec.get("method_image_url")
            b44_id = str(rec.get("id") or "").strip()
            ext_key = f"base44:{b44_id}" if b44_id else f"base44:{cow}:{inj}:{drug.upper()}:{sec}"
            done_flag = bool(rec.get("done", False))
            done_at = rec.get("done_at")
            done_by = "ייבוא מ-Base44" if done_flag else None

            # Update existing identical row from earlier import if present cleanly, else upsert on external_key
            cur.execute(
                """
                SELECT id, done FROM treatment_tasks
                WHERE farm_id = %s AND cow_number = %s AND injection_date = %s
                  AND UPPER(drug) = UPPER(%s) AND section = %s AND is_deleted = FALSE
                LIMIT 1
                """,
                (farm_id, cow, inj, drug, sec),
            )
            existing = cur.fetchone()
            if existing:
                cur.execute(
                    """
                    UPDATE treatment_tasks SET
                        done = treatment_tasks.done OR %s,
                        done_at = COALESCE(treatment_tasks.done_at, %s),
                        done_by = COALESCE(treatment_tasks.done_by, %s),
                        protocol_name = COALESCE(%s, treatment_tasks.protocol_name),
                        protocol_steps = COALESCE(%s, treatment_tasks.protocol_steps),
                        reason = COALESCE(%s, treatment_tasks.reason),
                        reason_noa_code = COALESCE(%s, treatment_tasks.reason_noa_code),
                        reason_noa_name = COALESCE(%s, treatment_tasks.reason_noa_name),
                        reason_leg = COALESCE(%s, treatment_tasks.reason_leg),
                        reason_note = COALESCE(%s, treatment_tasks.reason_note),
                        milk_discard_required = COALESCE(%s, treatment_tasks.milk_discard_required),
                        milk_discard_until = COALESCE(%s, treatment_tasks.milk_discard_until),
                        milk_ok_date = COALESCE(%s, treatment_tasks.milk_ok_date),
                        pregnant_warning = treatment_tasks.pregnant_warning OR %s,
                        pregnant_days = COALESCE(%s, treatment_tasks.pregnant_days),
                        pregnant_warning_text = COALESCE(%s, treatment_tasks.pregnant_warning_text),
                        image_url = COALESCE(%s, treatment_tasks.image_url),
                        method_image_url = COALESCE(%s, treatment_tasks.method_image_url),
                        updated_at = NOW()
                    WHERE id = %s
                    """,
                    (
                        done_flag, done_at, done_by,
                        rec.get("protocol_name"), rec.get("protocol_steps"),
                        rec.get("reason"), rec.get("reason_noa_code"), rec.get("reason_noa_name"),
                        rec.get("reason_leg"), rec.get("reason_note"),
                        bool(rec.get("milk_discard_required")) if rec.get("milk_discard_required") is not None else None,
                        _d10(rec.get("milk_discard_until")), _d10(rec.get("milk_ok_date")),
                        bool(rec.get("pregnant_warning", False)),
                        rec.get("pregnant_days"), rec.get("pregnant_warning_text"),
                        img_url, m_img_url, existing["id"]
                    ),
                )
                updated += 1
            else:
                cur.execute(
                    """
                    INSERT INTO treatment_tasks (
                        farm_id, injection_date, section, cow_number, drug, treatment_type, dose,
                        times_per_day, start_date, end_date, done, done_at, done_by, source,
                        reason, reason_noa_code, reason_noa_name, reason_leg, reason_note,
                        pregnant_warning, pregnant_days, pregnant_warning_text,
                        milk_discard_required, milk_discard_until, milk_ok_date,
                        image_url, method_image_url, protocol_name, protocol_steps, notes,
                        external_key, created_by
                    )
                    VALUES (
                        %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s,
                        %s, %s, %s,
                        %s, %s, %s,
                        %s, %s, %s, %s, %s,
                        %s, 'base44_import'
                    )
                    ON CONFLICT (farm_id, external_key) DO UPDATE SET
                        done = EXCLUDED.done,
                        done_at = EXCLUDED.done_at,
                        updated_at = NOW()
                    """,
                    (
                        farm_id, inj, sec, cow, drug, method, rec.get("dose"),
                        str(rec.get("times_per_day")) if rec.get("times_per_day") not in (None, "") else None,
                        _d10(rec.get("start_date")) or inj, _d10(rec.get("end_date")) or inj,
                        done_flag, done_at, done_by, str(rec.get("source") or "excel"),
                        rec.get("reason"), rec.get("reason_noa_code"), rec.get("reason_noa_name"),
                        rec.get("reason_leg"), rec.get("reason_note"),
                        bool(rec.get("pregnant_warning", False)),
                        rec.get("pregnant_days"), rec.get("pregnant_warning_text"),
                        bool(rec.get("milk_discard_required", False)),
                        _d10(rec.get("milk_discard_until")), _d10(rec.get("milk_ok_date")),
                        img_url, m_img_url, rec.get("protocol_name"), rec.get("protocol_steps"), rec.get("notes"),
                        ext_key,
                    ),
                )
                inserted += 1

        cur.execute(
            """
            INSERT INTO treatment_sync_meta (farm_id, synced_at, source_name, details)
            VALUES (%s, NOW(), 'gurfimilk-320013-injections.json', %s::jsonb)
            ON CONFLICT (farm_id) DO UPDATE SET
                synced_at = NOW(),
                source_name = EXCLUDED.source_name,
                details = EXCLUDED.details
            """,
            (farm_id, json.dumps({"inserted": inserted, "updated": updated, "merged_total": len(merged)})),
        )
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

        cur.execute("""
            SELECT injection_date::text AS dt,
                   COUNT(*) AS total,
                   COUNT(*) FILTER (WHERE done) AS done_cnt,
                   COUNT(*) FILTER (WHERE NOT done) AS open_cnt
            FROM treatment_tasks
            WHERE farm_id = %s AND is_deleted = FALSE AND injection_date >= '2026-12-12'
            GROUP BY 1 ORDER BY 1
        """, (farm_id,))
        recent_summary = [dict(r) for r in cur.fetchall()]
        return {
            "source_app_records": len(app_recs),
            "source_official_records": len(ofd_recs),
            "deduped_merged": len(merged),
            "inserted": inserted,
            "updated": updated,
            "recent_dates": recent_summary,
        }
    finally:
        conn.close()


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
