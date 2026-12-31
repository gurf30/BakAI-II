"""Sync 10+ historical vet visits (VET_VISIT_DETAIL + DIAG_TREAT) and repeat-followup summons (VET_VISIT) cleanly into Neon."""
from __future__ import annotations

import os
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import Json, execute_values

try:
    IL_TZ = ZoneInfo("Asia/Jerusalem")
except Exception:
    IL_TZ = timezone(timedelta(hours=2))


def _today_il() -> date:
    return datetime.now(IL_TZ).date()

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env.local")
load_dotenv(ROOT / ".env")

_VET_SCHEMA_ENSURED_FARMS: set[str] = set()
_VET_SCHEMA_LOCK = threading.Lock()
_REQUIRED_VET_COW_COLS = (
    "caught",
    "caught_by",
    "caught_at",
    "catch_irrelevant",
    "catch_irrelevant_reason",
    "added_in_app",
    "deleted_in_app",
    "needs_followup",
    "send_to_trim",
    "sync_candidate",
    "sync_approved",
    "sync_treat_name",
)


def _txt(v) -> str:
    return " ".join(str(v or "").split()).strip()


def ensure_vet_schema(cur, farm_id: str | None = None) -> None:
    """Idempotently ensure all vet_visit_cows columns and vet_followup_summons exist for farm_id."""
    fid = (farm_id or "").strip()
    if fid:
        with _VET_SCHEMA_LOCK:
            if fid in _VET_SCHEMA_ENSURED_FARMS:
                return
    cur.execute(
        """
        SELECT
            (SELECT COUNT(*)
             FROM information_schema.columns
             WHERE table_schema = 'public'
               AND table_name = 'vet_visit_cows'
               AND column_name = ANY(%s)) AS col_cnt,
            to_regclass('public.vet_followup_summons') IS NOT NULL AS has_summons;
        """,
        (list(_REQUIRED_VET_COW_COLS),),
    )
    row = cur.fetchone()
    col_cnt = int((row["col_cnt"] if isinstance(row, dict) else row[0]) or 0)
    has_summons = bool((row["has_summons"] if isinstance(row, dict) else row[1]) if row else False)
    if col_cnt >= len(_REQUIRED_VET_COW_COLS) and has_summons:
        if fid:
            with _VET_SCHEMA_LOCK:
                _VET_SCHEMA_ENSURED_FARMS.add(fid)
        return

    cur.execute("""
        ALTER TABLE vet_visit_cows ADD COLUMN IF NOT EXISTS caught BOOLEAN NOT NULL DEFAULT FALSE;
        ALTER TABLE vet_visit_cows ADD COLUMN IF NOT EXISTS caught_by TEXT;
        ALTER TABLE vet_visit_cows ADD COLUMN IF NOT EXISTS caught_at TIMESTAMPTZ;
        ALTER TABLE vet_visit_cows ADD COLUMN IF NOT EXISTS catch_irrelevant BOOLEAN NOT NULL DEFAULT FALSE;
        ALTER TABLE vet_visit_cows ADD COLUMN IF NOT EXISTS catch_irrelevant_reason TEXT;
        ALTER TABLE vet_visit_cows ADD COLUMN IF NOT EXISTS added_in_app BOOLEAN NOT NULL DEFAULT FALSE;
        ALTER TABLE vet_visit_cows ADD COLUMN IF NOT EXISTS deleted_in_app BOOLEAN NOT NULL DEFAULT FALSE;
        ALTER TABLE vet_visit_cows ADD COLUMN IF NOT EXISTS needs_followup BOOLEAN NOT NULL DEFAULT FALSE;
        ALTER TABLE vet_visit_cows ADD COLUMN IF NOT EXISTS send_to_trim BOOLEAN NOT NULL DEFAULT FALSE;
        ALTER TABLE vet_visit_cows ADD COLUMN IF NOT EXISTS sync_candidate BOOLEAN NOT NULL DEFAULT FALSE;
        ALTER TABLE vet_visit_cows ADD COLUMN IF NOT EXISTS sync_approved BOOLEAN;
        ALTER TABLE vet_visit_cows ADD COLUMN IF NOT EXISTS sync_treat_name TEXT;

        CREATE TABLE IF NOT EXISTS vet_followup_summons (
            summon_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
            cow_number VARCHAR(32) NOT NULL,
            target_date DATE NOT NULL,
            source_diag_date DATE,
            reason TEXT,
            summon_kind VARCHAR(24) NOT NULL DEFAULT 'חוזר',
            status VARCHAR(24) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'added', 'dismissed')),
            added_visit_date DATE,
            notes TEXT,
            external_key TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (farm_id, cow_number, target_date)
        );
    """)
    cur.connection.commit()
    if fid:
        with _VET_SCHEMA_LOCK:
            _VET_SCHEMA_ENSURED_FARMS.add(fid)


def sync_vet_history(
    farm_id: str = "0320013",
    conn=None,
    limit_dates: int = 12,
    ensure_schema: bool = True,
) -> dict[str, int]:
    """Sync NOA VET_VISIT_DETAIL visits/cows and VET_VISIT follow-up summons into vet tables."""
    own_conn = conn is None
    if own_conn:
        from ingestion.db_conn import get_farm_ingestion_conn

        conn = get_farm_ingestion_conn(farm_id, connect_timeout=30)
    cur = conn.cursor(cursor_factory=psycopg2.extensions.cursor)

    if ensure_schema:
        ensure_vet_schema(cur, farm_id)

    # Clean old mis-classified follow-up-only synthetic active visit (2026-12-17 had only VET_VISIT חוזר rows, no VET_VISIT_DETAIL!)
    cur.execute("""
        DELETE FROM vet_visits v
        WHERE v.farm_id = %s
          AND NOT EXISTS (
              SELECT 1 FROM vet_visit_cows c
              WHERE c.visit_id = v.visit_id AND c.external_key LIKE 'VET_VISIT_DETAIL:%%'
          )
          AND EXISTS (
              SELECT 1 FROM vet_visit_cows c
              WHERE c.visit_id = v.visit_id AND c.external_key LIKE 'VET_VISIT:%%'
          );
    """, (farm_id,))

    # Fetch last 12 distinct VET_VISIT_DETAIL dates from events_ledger (>= 10 past visits guaranteed!)
    cur.execute("""
        SELECT DISTINCT
            COALESCE(
                NULLIF(SUBSTRING(payload->'fields'->>'תאריך ביקור' FROM 1 FOR 10), '')::date,
                (event_date AT TIME ZONE 'Asia/Jerusalem')::date
            ) AS vdate
        FROM events_ledger
        WHERE event_category = 'VET_VISIT_DETAIL'
        ORDER BY 1 DESC
        LIMIT %s;
    """, (limit_dates,))
    past_dates = [r[0] for r in cur.fetchall() if r[0] is not None]

    # Preload DIAG_TREAT events around those past dates to populate diagnoses/treatments/drugs cleanly on historical summary
    diag_map: dict[tuple[date, str], list[dict]] = {}
    if past_dates:
        min_d, max_d = min(past_dates), max(past_dates)
        cur.execute("""
            SELECT
                a.farm_tag,
                COALESCE(
                    NULLIF(SUBSTRING(e.payload->'fields'->>'תאריך אירוע' FROM 1 FOR 10), '')::date,
                    (e.event_date AT TIME ZONE 'Asia/Jerusalem')::date
                ) AS ev_date,
                e.payload->'fields' AS f
            FROM events_ledger e
            JOIN animals a ON a.animal_uuid = e.animal_uuid
            WHERE e.event_category = 'DIAG_TREAT'
              AND COALESCE(e.source_system, '') = 'NOA_EVENTS'
              AND COALESCE(e.payload->>'source_app', '') <> 'BakAI-II Vet'
              AND (e.event_date AT TIME ZONE 'Asia/Jerusalem')::date BETWEEN %s - 1 AND %s + 1;
        """, (min_d, max_d))
        for ftag, evd, f in cur.fetchall():
            if f:
                diag_map.setdefault((evd, ftag), []).append(f)

    today_il = _today_il()
    visits_done = 0
    cows_done = 0
    for vd in past_dates:
        init_status = "active" if vd >= today_il else "completed"
        cur.execute("""
            INSERT INTO vet_visits (farm_id, visit_date, status, created_by)
            VALUES (%s, %s, %s, 'noa_history')
            ON CONFLICT (farm_id, visit_date) DO UPDATE SET
                status = CASE
                    WHEN vet_visits.visit_date < %s THEN 'completed'
                    ELSE vet_visits.status
                END,
                updated_at = NOW()
            RETURNING visit_id::text;
        """, (farm_id, vd, init_status, today_il))
        vid = cur.fetchone()[0]
        visits_done += 1

        cur.execute("""
            SELECT e.ingestion_id
            FROM events_ledger e
            LEFT JOIN ingestions_log il ON il.ingestion_id = e.ingestion_id
            WHERE e.event_category = 'VET_VISIT_DETAIL'
              AND COALESCE(
                  NULLIF(SUBSTRING(e.payload->'fields'->>'תאריך ביקור' FROM 1 FOR 10), '')::date,
                  (e.event_date AT TIME ZONE 'Asia/Jerusalem')::date
              ) = %s
            ORDER BY COALESCE(il.ingested_at, e.event_date) DESC
            LIMIT 1;
        """, (vd,))
        ing_row = cur.fetchone()
        latest_ing_id = ing_row[0] if ing_row else None

        if latest_ing_id is not None:
            cur.execute("""
                SELECT a.farm_tag, e.payload->'fields' AS f
                FROM events_ledger e
                JOIN animals a ON a.animal_uuid = e.animal_uuid
                WHERE e.event_category = 'VET_VISIT_DETAIL'
                  AND e.ingestion_id = %s
                  AND COALESCE(
                      NULLIF(SUBSTRING(e.payload->'fields'->>'תאריך ביקור' FROM 1 FOR 10), '')::date,
                      (e.event_date AT TIME ZONE 'Asia/Jerusalem')::date
                  ) = %s
                ORDER BY a.farm_tag, e.event_date DESC;
            """, (latest_ing_id, vd))
        else:
            cur.execute("""
                SELECT a.farm_tag, e.payload->'fields' AS f
                FROM events_ledger e
                JOIN animals a ON a.animal_uuid = e.animal_uuid
                WHERE e.event_category = 'VET_VISIT_DETAIL'
                  AND COALESCE(
                      NULLIF(SUBSTRING(e.payload->'fields'->>'תאריך ביקור' FROM 1 FOR 10), '')::date,
                      (e.event_date AT TIME ZONE 'Asia/Jerusalem')::date
                  ) = %s
                ORDER BY a.farm_tag, e.event_date DESC;
            """, (vd,))
        by_cow: dict[str, list[dict]] = {}
        for ftag, f in cur.fetchall():
            by_cow.setdefault(ftag, []).append(f or {})

        cow_upsert_rows: list[tuple] = []
        for ftag, recs in by_cow.items():
            reasons_seen: list[str] = []
            vtypes_seen: list[str] = []
            grp = ""
            done_yn = vd < today_il
            for fd in recs:
                r_txt = _txt(fd.get("סיבת זימון"))
                if r_txt and r_txt not in reasons_seen:
                    reasons_seen.append(r_txt)
                vt_txt = _txt(fd.get("סוג זימון"))
                if vt_txt and vt_txt not in vtypes_seen:
                    vtypes_seen.append(vt_txt)
                if not grp:
                    grp = _txt(fd.get("קבוצה"))
                if _txt(fd.get("בוצע ביקור")) == "כן":
                    done_yn = True
            reason = " + ".join(reasons_seen) if reasons_seen else "בדיקה"
            vtype = "ידני" if "ידני" in vtypes_seen else (vtypes_seen[0] if vtypes_seen else "אוטומטי")
            matched_dt = diag_map.get((vd, ftag), [])
            diags = []
            treats = []
            vet_nm = None
            bcs_val = None
            for drec in matched_dt:
                dg = _txt(drec.get("אבחנה"))
                if dg and dg not in ("כללי", "") and dg not in diags:
                    diags.append(dg)
                tr = _txt(drec.get("טיפול"))
                dr = _txt(drec.get("תרופה"))
                if (tr and tr != "כללי") or (dr and dr != "כללי"):
                    treats.append({"treatment": tr, "drug": "" if dr == "כללי" else dr, "dose": "", "days": 1})
                if drec.get("רופא") and not vet_nm:
                    vet_nm = _txt(drec.get("רופא"))
                if drec.get("מצב גופני"):
                    try:
                        bcs_val = float(str(drec.get("מצב גופני")).strip())
                    except ValueError:
                        pass

            cow_upsert_rows.append((
                vid, farm_id, vd, ftag, grp or None, reason, vtype,
                Json(diags), Json(treats), bcs_val, vet_nm,
                "completed" if done_yn else "pending",
                f"VET_VISIT_DETAIL:{vd}:{ftag}",
                done_yn,
            ))

        if cow_upsert_rows:
            execute_values(
                cur,
                """
                INSERT INTO vet_visit_cows (
                    visit_id, farm_id, visit_date, cow_number, group_num, reason, visit_type,
                    diagnoses_json, treatments_json, vet_bcs, examined_by, status, external_key, caught
                ) VALUES %s
                ON CONFLICT (farm_id, visit_date, cow_number) DO UPDATE SET
                    group_num = COALESCE(NULLIF(EXCLUDED.group_num, ''), vet_visit_cows.group_num),
                    reason = CASE WHEN vet_visit_cows.added_in_app THEN vet_visit_cows.reason ELSE EXCLUDED.reason END,
                    visit_type = CASE WHEN vet_visit_cows.added_in_app THEN vet_visit_cows.visit_type ELSE EXCLUDED.visit_type END,
                    diagnoses_json = CASE WHEN vet_visit_cows.examined_at IS NULL AND jsonb_array_length(EXCLUDED.diagnoses_json) > 0 THEN EXCLUDED.diagnoses_json ELSE vet_visit_cows.diagnoses_json END,
                    treatments_json = CASE WHEN vet_visit_cows.examined_at IS NULL AND jsonb_array_length(EXCLUDED.treatments_json) > 0 THEN EXCLUDED.treatments_json ELSE vet_visit_cows.treatments_json END,
                    status = CASE WHEN vet_visit_cows.status = 'completed' THEN 'completed' ELSE EXCLUDED.status END,
                    caught = vet_visit_cows.caught OR EXCLUDED.caught,
                    is_deleted = CASE WHEN COALESCE(vet_visit_cows.deleted_in_app, FALSE) THEN TRUE ELSE FALSE END,
                    external_key = EXCLUDED.external_key;
                """,
                cow_upsert_rows,
            )
            cows_done += len(cow_upsert_rows)

        # Remove cows that were deleted from the visit in NOA (never touching cows manually added in the app)
        latest_noa_tags = list(by_cow.keys())
        cur.execute("""
            UPDATE vet_visit_cows
            SET is_deleted = TRUE,
                deleted_in_app = FALSE,
                updated_at = NOW()
            WHERE farm_id = %s
              AND visit_date = %s
              AND COALESCE(added_in_app, FALSE) = FALSE
              AND COALESCE(is_deleted, FALSE) = FALSE
              AND cow_number <> ALL(%s)
              AND status <> 'completed'
              AND jsonb_array_length(COALESCE(diagnoses_json, '[]'::jsonb)) = 0;
        """, (farm_id, vd, latest_noa_tags))

    # Also reconcile active/upcoming visits that dropped to 0 cows in the latest NOA_VETVISITS_LIST snapshot
    cur.execute("""
        SELECT coverage_report->'rows'
        FROM ingestions_log
        WHERE file_type = 'NOA_VETVISITS_LIST' AND status = 'VERIFIED'
        ORDER BY ingested_at DESC
        LIMIT 1;
    """)
    list_row = cur.fetchone()
    if list_row and isinstance(list_row[0], list):
        from datetime import datetime as _dt
        zero_dates: list[date] = []
        for item in list_row[0]:
            if not isinstance(item, dict):
                continue
            cnt_s = str(item.get("מס בני בקר") or "0").strip()
            try:
                cnt_val = int(float(cnt_s))
            except ValueError:
                cnt_val = 0
            if cnt_val > 0:
                continue
            ds = str(item.get("תאריך ביקור") or "").strip()[:10]
            for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d/%m/%y"):
                try:
                    pdt = _dt.strptime(ds, fmt).date()
                    if pdt >= today_il:
                        zero_dates.append(pdt)
                    break
                except ValueError:
                    pass
        if zero_dates:
            cur.execute("""
                UPDATE vet_visit_cows
                SET is_deleted = TRUE, deleted_in_app = FALSE, updated_at = NOW()
                WHERE farm_id = %s
                  AND visit_date = ANY(%s)
                  AND COALESCE(added_in_app, FALSE) = FALSE
                  AND COALESCE(is_deleted, FALSE) = FALSE
                  AND status <> 'completed'
                  AND jsonb_array_length(COALESCE(diagnoses_json, '[]'::jsonb)) = 0;
            """, (farm_id, zero_dates))

    # Import repeat-followup summons (VET_VISIT where target_date >= max past date or סוג זימון = 'חוזר')
    cur.execute("""
        SELECT DISTINCT ON (a.farm_tag, tdate)
            a.farm_tag,
            COALESCE(NULLIF(SUBSTRING(e.payload->'fields'->>'תאריך זימון' FROM 1 FOR 10), '')::date, (e.event_date AT TIME ZONE 'Asia/Jerusalem')::date) AS tdate,
            NULLIF(SUBSTRING(e.payload->'fields'->>'תאריך האבחנה' FROM 1 FOR 10), '')::date AS diag_date,
            e.payload->'fields'->>'תאור סיבה' AS reason,
            e.payload->'fields'->>'סוג זימון' AS kind
        FROM events_ledger e
        JOIN animals a ON a.animal_uuid = e.animal_uuid
        WHERE e.event_category = 'VET_VISIT'
          AND e.event_date >= NOW() - INTERVAL '30 days'
        ORDER BY a.farm_tag, tdate DESC, e.event_date DESC;
    """)
    summon_rows = [
        (farm_id, ftag, tdate, ddate, _txt(reason) or "אחר", _txt(kind) or "חוזר", f"VET_VISIT:{tdate}:{ftag}")
        for ftag, tdate, ddate, reason, kind in cur.fetchall()
        if tdate
    ]
    summons_cnt = len(summon_rows)
    if summon_rows:
        execute_values(
            cur,
            """
            INSERT INTO vet_followup_summons (
                farm_id, cow_number, target_date, source_diag_date, reason, summon_kind, status, external_key
            ) VALUES %s
            ON CONFLICT (farm_id, cow_number, target_date) DO UPDATE SET
                reason = EXCLUDED.reason,
                summon_kind = EXCLUDED.summon_kind,
                updated_at = NOW();
            """,
            summon_rows,
            template="(%s, %s, %s, %s, %s, %s, 'pending', %s)",
        )

    conn.commit()
    cur.close()
    if own_conn:
        conn.close()
    return {"past_visits_synced": visits_done, "past_visit_cows": cows_done, "followup_summons": summons_cnt}


if __name__ == "__main__":
    print("Vet history sync:", sync_vet_history())
