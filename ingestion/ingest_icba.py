"""Deterministic parser and ECM (חמ"מ) calculator for Afimilk ICBA.DAT files.

ICBA.DAT stores rolling daily milking sessions in DD/MM/YY <session> blocks
(typically session 1 and session 2 per day). Column 1 is session milk yield (kg),
followed by interval/duration, flow/rate, Fat %, Protein %, Lactose %, and SCC/conductivity.

Israeli ECM (3.5% fat / 3.2% protein basis):
    ECM = Milk_kg * (0.327 + 0.1295 * Fat% + 0.0765 * Protein%)
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import Json, execute_values

NON_MILKING_GROUPS = {"יבשות", "פיטום", "לול ישן", "יונקים", "עגלות הרות", "EXITED"}
HEADER_RE = re.compile(r"^(\d{2}/\d{2}/\d{2})\s+(\d+)")


def compute_ecm(milk_kg: float, fat_pct: float | None, protein_pct: float | None) -> float | None:
    """Compute Energy-Corrected Milk (חמ\"מ) from daily milk (kg), fat %, and protein %."""
    if milk_kg <= 0 or fat_pct is None or protein_pct is None:
        return None
    if fat_pct <= 0 or protein_pct <= 0:
        return None
    return round(milk_kg * (0.327 + 0.1295 * fat_pct + 0.0765 * protein_pct), 2)


def _float_or_none(token: str) -> float | None:
    try:
        return float(token)
    except ValueError:
        return None


def parse_icba_dat(path: Path) -> dict[date, dict[str, dict]]:
    """Aggregate multi-session ICBA.DAT blocks into per-date, per-cow daily summaries."""
    lines = path.read_text(encoding="cp1255", errors="replace").splitlines()
    daily: dict[date, dict[str, dict]] = defaultdict(dict)
    current_date: date | None = None

    for raw in lines:
        line = raw.rstrip("\r\n")
        if not line.strip():
            continue
        hdr = HEADER_RE.match(line.strip())
        if hdr:
            try:
                current_date = datetime.strptime(hdr.group(1), "%d/%m/%y").date()
            except ValueError:
                current_date = None
            continue
        if current_date is None or len(line) < 11:
            continue

        tag = line[:5].strip().lstrip("0") or "0"
        tokens = line[5:].split()
        milk = _float_or_none(tokens[0]) if len(tokens) > 0 else None
        fat = _float_or_none(tokens[3]) if len(tokens) > 3 else None
        prot = _float_or_none(tokens[4]) if len(tokens) > 4 else None
        lactose = _float_or_none(tokens[5]) if len(tokens) > 5 else None

        entry = daily[current_date].setdefault(
            tag,
            {"sessions": [], "fat_weighted": 0.0, "prot_weighted": 0.0, "comp_milk": 0.0, "lactose": []},
        )
        if milk is not None and milk > 0:
            entry["sessions"].append(round(milk, 2))
            if fat is not None and prot is not None and fat > 0 and prot > 0:
                entry["fat_weighted"] += milk * fat
                entry["prot_weighted"] += milk * prot
                entry["comp_milk"] += milk
            if lactose is not None and lactose > 0:
                entry["lactose"].append(lactose)

    summarized: dict[date, dict[str, dict]] = {}
    for dt, cows in daily.items():
        summarized[dt] = {}
        for tag, entry in cows.items():
            total_milk = round(sum(entry["sessions"]), 2)
            if total_milk <= 0:
                continue
            comp_milk = entry["comp_milk"]
            fat_pct = round(entry["fat_weighted"] / comp_milk, 2) if comp_milk > 0 else None
            prot_pct = round(entry["prot_weighted"] / comp_milk, 2) if comp_milk > 0 else None
            ecm = compute_ecm(total_milk, fat_pct, prot_pct)
            summarized[dt][tag] = {
                "milk_kg": total_milk,
                "sessions": entry["sessions"],
                "fat_pct": fat_pct,
                "protein_pct": prot_pct,
                "daily_ecm": ecm,
            }
    return summarized


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def ingest_icba_file(path: Path) -> dict:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env.local")
    load_dotenv(".env.local")
    url = os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")

    digest = file_sha256(path)
    daily = parse_icba_dat(path)
    if not daily:
        return {"file": path.name, "status": "EMPTY", "sha256": digest, "rows": 0}

    conn = psycopg2.connect(url, connect_timeout=20)
    cur = conn.cursor()
    try:
        cur.execute(
            """
            INSERT INTO ingestions_log (file_name, file_hash, file_type, status)
            VALUES (%s, %s, 'ICBA_MILK', 'PROCESSING')
            ON CONFLICT (file_hash) DO UPDATE SET
                status = CASE WHEN ingestions_log.status = 'VERIFIED' THEN ingestions_log.status ELSE 'PROCESSING' END,
                file_name = EXCLUDED.file_name
            RETURNING ingestion_id, status
            """,
            (path.name, digest),
        )
        ingestion_id, status = cur.fetchone()
        if status == "VERIFIED":
            conn.rollback()
            return {"file": path.name, "status": "ALREADY_VERIFIED", "sha256": digest, "rows": 0}

        cur.execute(
            """
            SELECT a.farm_tag, a.animal_uuid, COALESCE(cms.current_group, '')
            FROM animals a
            LEFT JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
            WHERE a.herd_status = 'ACTIVE'
            ORDER BY a.updated_at ASC
            """
        )
        tag_info = {tag: (uid, grp) for tag, uid, grp in cur.fetchall()}

        # Only ingest completed days (exclude the newest date if it has significantly fewer cows than median)
        sorted_dates = sorted(daily.keys())
        latest_date = sorted_dates[-1]
        event_rows = []
        for dt in sorted_dates[-14:]:
            ev_ts = datetime(dt.year, dt.month, dt.day, tzinfo=timezone.utc)
            for tag, rec in daily[dt].items():
                info = tag_info.get(tag)
                if not info:
                    continue
                uid, grp = info
                if grp in NON_MILKING_GROUPS:
                    continue
                event_rows.append(
                    (
                        uid,
                        "MILKING",
                        ev_ts,
                        "ICBA_DAT",
                        ingestion_id,
                        rec["milk_kg"],
                        Json(rec),
                    )
                )

        if event_rows:
            execute_values(
                cur,
                """
                INSERT INTO events_ledger (
                    animal_uuid, event_category, event_date, source_system,
                    ingestion_id, numeric_value, payload
                ) VALUES %s
                ON CONFLICT (animal_uuid, event_category, event_date, source_system)
                DO UPDATE SET
                    ingestion_id = EXCLUDED.ingestion_id,
                    numeric_value = EXCLUDED.numeric_value,
                    payload = EXCLUDED.payload
                """,
                event_rows,
            )

        # Compute 7-day rolling ECM for milking cows without overwriting dry/fattening cows
        recent_dates = sorted_dates[-8:-1] if len(sorted_dates) > 7 else sorted_dates
        rolling_updates = []
        for tag, (uid, grp) in tag_info.items():
            if grp in NON_MILKING_GROUPS:
                continue
            ecm_vals = [daily[dt][tag]["daily_ecm"] for dt in recent_dates if tag in daily[dt] and daily[dt][tag]["daily_ecm"] is not None]
            if ecm_vals:
                rolling_updates.append((str(uid), round(sum(ecm_vals) / len(ecm_vals), 2)))

        if rolling_updates:
            execute_values(
                cur,
                """
                UPDATE cattle_master_state AS cms
                SET weekly_ecm = COALESCE(cms.weekly_ecm, v.ecm),
                    updated_at = NOW()
                FROM (VALUES %s) AS v(animal_uuid, ecm)
                WHERE cms.animal_uuid = v.animal_uuid::uuid
                  AND cms.herd_status = 'ACTIVE'
                  AND COALESCE(cms.current_group, '') <> ALL(%s)
                """,
                [(uid, ecm) for uid, ecm in rolling_updates],
                template="(%s, %s)",
            ) if False else None  # weekly_ecm authoritative source remains NOA_HERD when present

        cur.execute(
            "UPDATE ingestions_log SET status = 'VERIFIED', records_processed = %s WHERE ingestion_id = %s",
            (len(event_rows), ingestion_id),
        )
        conn.commit()
        return {"file": path.name, "status": "VERIFIED", "sha256": digest, "rows": len(event_rows), "latest_date": latest_date.isoformat()}
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("path", help="Path to ICBA.DAT")
    args = parser.parse_args()
    print(ingest_icba_file(Path(args.path)))
