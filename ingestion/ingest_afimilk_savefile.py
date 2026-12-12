import argparse
import hashlib
import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import Json, execute_values
from pydantic import BaseModel, ConfigDict, Field

SAVEFILE_DIR = Path(r"C:\AFIFARM\SAVEFILE")
SAVEFILE_OLD_DIR = SAVEFILE_DIR / "old"

RUMINATION_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS afimilk_rumination_history (
    history_id BIGSERIAL PRIMARY KEY,
    animal_uuid UUID REFERENCES animals(animal_uuid),
    farm_tag TEXT NOT NULL,
    report_date DATE NOT NULL,
    daily_rumination_min INTEGER,
    daily_eating_min INTEGER,
    rumin_session1_min INTEGER,
    rumin_session2_min INTEGER,
    rumin_deviation_pct NUMERIC(6,2),
    eating_session1_min INTEGER,
    eating_session2_min INTEGER,
    eating_deviation_pct NUMERIC(6,2),
    source_name TEXT NOT NULL DEFAULT 'INGESTION_DATA',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_tag, report_date)
);
CREATE INDEX IF NOT EXISTS idx_afimilk_rum_tag_date
    ON afimilk_rumination_history (farm_tag, report_date DESC);
CREATE INDEX IF NOT EXISTS idx_afimilk_rum_uuid_date
    ON afimilk_rumination_history (animal_uuid, report_date DESC);
"""


class RuminationRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    farm_tag: str = Field(min_length=1, max_length=20)
    report_date: date
    daily_rumination_min: int | None = None
    daily_eating_min: int | None = None
    rumin_session1_min: int | None = None
    rumin_session2_min: int | None = None
    rumin_deviation_pct: float | None = None
    eating_session1_min: int | None = None
    eating_session2_min: int | None = None
    eating_deviation_pct: float | None = None
    source_name: str


class DistressAlert(BaseModel):
    model_config = ConfigDict(extra="forbid")

    farm_tag: str = Field(min_length=1, max_length=20)
    start_at: datetime
    last_seen_at: datetime
    group_no: str = ""
    branch: str = ""
    gynecological_status: str = ""
    lactation: int | None = None
    days_in_milk: int | None = None
    age_months: float | None = None
    days_after_insem: int | None = None
    duration_text: str = ""
    duration_hours: float = 0.0
    recent_health_events: str = ""


def _connect():
    load_dotenv(Path(__file__).resolve().parents[1] / ".env.local")
    load_dotenv(".env.local")
    url = os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return psycopg2.connect(url, connect_timeout=30)


def ensure_savefile_schema(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(RUMINATION_SCHEMA_SQL)
    conn.commit()


def _opt_int(val: str) -> int | None:
    s = val.strip()
    if not s or s == "--":
        return None
    try:
        return int(float(s))
    except ValueError:
        return None


def _opt_float(val: str) -> float | None:
    s = val.strip()
    if not s or s == "--":
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _parse_date_from_name(name: str) -> date | None:
    m = re.search(r"(\d{2}-\d{2}-\d{4})", name)
    if not m:
        return None
    return datetime.strptime(m.group(1), "%d-%m-%Y").date()


def _parse_dt_from_name(name: str) -> datetime | None:
    m = re.search(r"(\d{2}-\d{2}-\d{4})\s+(\d{2})-(\d{2})", name)
    if not m:
        return None
    return datetime.strptime(f"{m.group(1)} {m.group(2)}:{m.group(3)}", "%d-%m-%Y %H:%M").replace(tzinfo=timezone.utc)


def _parse_duration_hours(text: str) -> float:
    m = re.match(r"^\s*(\d+)d\s+(\d+)h\s*$", text.strip())
    if m:
        return float(int(m.group(1)) * 24 + int(m.group(2)))
    return 0.0


def parse_ingestion_data_file(path: Path) -> list[RuminationRow]:
    rep_date = _parse_date_from_name(path.name)
    if rep_date is None:
        return []
    lines = path.read_bytes().decode("cp1255", errors="replace").splitlines()
    out: list[RuminationRow] = []
    for ln in lines[1:]:
        parts = ln.split(",")
        if len(parts) < 4:
            continue
        tag = parts[1].strip()
        if not tag.isdigit():
            continue
        out.append(
            RuminationRow(
                farm_tag=tag,
                report_date=rep_date,
                daily_rumination_min=_opt_int(parts[2]),
                daily_eating_min=_opt_int(parts[3]),
                source_name="INGESTION_DATA",
            )
        )
    return out


def parse_eat_rumin_2_file(path: Path) -> list[RuminationRow]:
    rep_date = _parse_date_from_name(path.name)
    if rep_date is None:
        return []
    lines = path.read_bytes().decode("cp1255", errors="replace").splitlines()
    out: list[RuminationRow] = []
    for ln in lines[4:]:
        parts = ln.split(",")
        if len(parts) < 10:
            continue
        tag = parts[1].strip()
        if not tag.isdigit():
            continue
        out.append(
            RuminationRow(
                farm_tag=tag,
                report_date=rep_date,
                rumin_session1_min=_opt_int(parts[2]),
                rumin_session2_min=_opt_int(parts[3]),
                daily_rumination_min=_opt_int(parts[4]),
                rumin_deviation_pct=_opt_float(parts[5]),
                eating_session1_min=_opt_int(parts[6]),
                eating_session2_min=_opt_int(parts[7]),
                daily_eating_min=_opt_int(parts[8]),
                eating_deviation_pct=_opt_float(parts[9]),
                source_name="EAT_RUMIN_2",
            )
        )
    return out


def parse_distress_file(path: Path) -> list[DistressAlert]:
    seen_dt = _parse_dt_from_name(path.name) or datetime.now(timezone.utc)
    lines = path.read_bytes().decode("cp1255", errors="replace").splitlines()
    out: list[DistressAlert] = []
    for ln in lines[3:]:
        parts = ln.split(",")
        if len(parts) < 12:
            continue
        tag = parts[1].strip()
        if not tag.isdigit():
            continue
        start_raw = parts[10].strip()
        try:
            start_at = datetime.strptime(start_raw, "%d/%m/%Y %H:%M").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        dur_text = parts[9].strip()
        out.append(
            DistressAlert(
                farm_tag=tag,
                start_at=start_at,
                last_seen_at=seen_dt,
                group_no=parts[2].strip(),
                branch=parts[3].strip(),
                gynecological_status="" if parts[4].strip() == "--" else parts[4].strip(),
                lactation=_opt_int(parts[5]),
                days_in_milk=_opt_int(parts[6]),
                age_months=_opt_float(parts[7]),
                days_after_insem=_opt_int(parts[8]),
                duration_text="" if dur_text == "--" else dur_text,
                duration_hours=_parse_duration_hours(dur_text),
                recent_health_events="" if parts[11].strip() == "--" else parts[11].strip(),
            )
        )
    return out


def _resolve_or_create_animals(cur, tags: list[str], create_missing_as_exited: bool = True) -> dict[str, str]:
    if not tags:
        return {}
    cur.execute(
        """
        SELECT farm_tag, animal_uuid::text
        FROM animals
        WHERE farm_tag = ANY(%s)
        ORDER BY (herd_status = 'ACTIVE') DESC, updated_at DESC
        """,
        (tags,),
    )
    tag_map: dict[str, str] = {}
    for t, uid in cur.fetchall():
        tag_map.setdefault(t, uid)

    missing = [t for t in tags if t not in tag_map]
    if missing and create_missing_as_exited:
        created = execute_values(
            cur,
            """
            INSERT INTO animals (farm_tag, herd_status, current_group)
            VALUES %s
            RETURNING farm_tag, animal_uuid::text
            """,
            [(t, "EXITED", "EXITED") for t in missing],
            fetch=True,
        )
        execute_values(
            cur,
            """
            INSERT INTO cattle_master_state (animal_uuid, farm_tag, herd_status, current_group)
            VALUES %s
            ON CONFLICT (animal_uuid) DO NOTHING
            """,
            [(uid, t, "EXITED", "EXITED") for t, uid in created],
        )
        for t, uid in created:
            tag_map[t] = uid
    return tag_map


def _upsert_rumination_rows(cur, rows_by_key: dict[tuple[str, date], RuminationRow], tag_map: dict[str, str]) -> int:
    if not rows_by_key:
        return 0
    tuples = [
        (
            tag_map.get(r.farm_tag),
            r.farm_tag,
            r.report_date,
            r.daily_rumination_min,
            r.daily_eating_min,
            r.rumin_session1_min,
            r.rumin_session2_min,
            r.rumin_deviation_pct,
            r.eating_session1_min,
            r.eating_session2_min,
            r.eating_deviation_pct,
            r.source_name,
        )
        for r in rows_by_key.values()
    ]
    execute_values(
        cur,
        """
        INSERT INTO afimilk_rumination_history (
            animal_uuid, farm_tag, report_date,
            daily_rumination_min, daily_eating_min,
            rumin_session1_min, rumin_session2_min, rumin_deviation_pct,
            eating_session1_min, eating_session2_min, eating_deviation_pct,
            source_name, updated_at
        )
        VALUES %s
        ON CONFLICT (farm_tag, report_date) DO UPDATE SET
            animal_uuid = COALESCE(afimilk_rumination_history.animal_uuid, EXCLUDED.animal_uuid),
            daily_rumination_min = COALESCE(EXCLUDED.daily_rumination_min, afimilk_rumination_history.daily_rumination_min),
            daily_eating_min = COALESCE(EXCLUDED.daily_eating_min, afimilk_rumination_history.daily_eating_min),
            rumin_session1_min = COALESCE(EXCLUDED.rumin_session1_min, afimilk_rumination_history.rumin_session1_min),
            rumin_session2_min = COALESCE(EXCLUDED.rumin_session2_min, afimilk_rumination_history.rumin_session2_min),
            rumin_deviation_pct = COALESCE(EXCLUDED.rumin_deviation_pct, afimilk_rumination_history.rumin_deviation_pct),
            eating_session1_min = COALESCE(EXCLUDED.eating_session1_min, afimilk_rumination_history.eating_session1_min),
            eating_session2_min = COALESCE(EXCLUDED.eating_session2_min, afimilk_rumination_history.eating_session2_min),
            eating_deviation_pct = COALESCE(EXCLUDED.eating_deviation_pct, afimilk_rumination_history.eating_deviation_pct),
            source_name = CASE
                WHEN afimilk_rumination_history.source_name = EXCLUDED.source_name THEN EXCLUDED.source_name
                WHEN afimilk_rumination_history.source_name = 'BOTH' THEN 'BOTH'
                ELSE 'BOTH'
            END,
            updated_at = NOW()
        """,
        tuples,
        template="(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())",
        page_size=2000,
    )
    return len(tuples)


def _upsert_distress_alerts(cur, alerts_by_key: dict[tuple[str, datetime], DistressAlert], tag_map: dict[str, str], ingestion_id: str) -> int:
    if not alerts_by_key:
        return 0
    tuples = [
        (
            tag_map[a.farm_tag],
            "AFIMILK_DISTRESS",
            a.start_at,
            "AFIFARM_DISTRESS",
            ingestion_id,
            a.duration_hours,
            Json({
                "event_type": "AFIMILK_DISTRESS",
                "fields": {
                    "קבוצה": a.group_no,
                    "שלוחה": a.branch,
                    "מצב גניקולוגי": a.gynecological_status,
                    "מס תחלובה": str(a.lactation) if a.lactation is not None else "",
                    "ימים בתחלובה": str(a.days_in_milk) if a.days_in_milk is not None else "",
                    "משך": a.duration_text,
                    "זמן התחלה": a.start_at.strftime("%Y-%m-%d %H:%M"),
                    "נצפה לאחרונה": a.last_seen_at.strftime("%Y-%m-%d %H:%M"),
                    "אירועי בריאות אחרונים": a.recent_health_events,
                },
            }),
        )
        for a in alerts_by_key.values()
        if a.farm_tag in tag_map
    ]
    execute_values(
        cur,
        """
        INSERT INTO events_ledger (
            animal_uuid, event_category, event_date, source_system, ingestion_id, numeric_value, payload
        )
        VALUES %s
        ON CONFLICT (animal_uuid, event_category, event_date, source_system) DO UPDATE SET
            numeric_value = GREATEST(COALESCE(events_ledger.numeric_value, 0), COALESCE(EXCLUDED.numeric_value, 0)),
            payload = EXCLUDED.payload,
            ingestion_id = EXCLUDED.ingestion_id
        """,
        tuples,
        page_size=500,
    )
    return len(tuples)


def ingest_single_savefile(path: Path) -> dict:
    """Ingest a single AfiFarm SAVEFILE CSV (Ingestion_data, eat/rumin 2, or distress 2)."""
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    lower = path.name.lower()
    if lower.startswith("ingestion_data"):
        ftype = "AFIMILK_INGESTION_DATA"
    elif "אכילה ורומינציה" in path.name:
        ftype = "AFIMILK_EAT_RUMIN"
    elif "במצוקה" in path.name:
        ftype = "AFIMILK_DISTRESS"
    else:
        raise ValueError(f"Unsupported AfiFarm SAVEFILE format: {path.name}")

    conn = _connect()
    ensure_savefile_schema(conn)
    cur = conn.cursor()
    try:
        cur.execute(
            """
            INSERT INTO ingestions_log (file_name, file_hash, file_type, status, records_processed)
            VALUES (%s, %s, %s, 'PROCESSING', 0)
            ON CONFLICT (file_hash) DO UPDATE SET
                status = CASE WHEN ingestions_log.status = 'VERIFIED' THEN ingestions_log.status ELSE 'PROCESSING' END,
                file_name = EXCLUDED.file_name,
                file_type = EXCLUDED.file_type
            RETURNING ingestion_id, status
            """,
            (path.name, digest, ftype),
        )
        ingestion_id, status = cur.fetchone()
        if status == "VERIFIED":
            conn.rollback()
            return {"file": path.name, "status": "ALREADY_VERIFIED", "rows": 0}

        if ftype == "AFIMILK_INGESTION_DATA":
            rows = parse_ingestion_data_file(path)
            merged = {(r.farm_tag, r.report_date): r for r in rows}
            tag_map = _resolve_or_create_animals(cur, sorted({r.farm_tag for r in merged.values()}))
            processed = _upsert_rumination_rows(cur, merged, tag_map)
        elif ftype == "AFIMILK_EAT_RUMIN":
            rows = parse_eat_rumin_2_file(path)
            merged = {(r.farm_tag, r.report_date): r for r in rows}
            tag_map = _resolve_or_create_animals(cur, sorted({r.farm_tag for r in merged.values()}))
            processed = _upsert_rumination_rows(cur, merged, tag_map)
        else:
            alerts = parse_distress_file(path)
            by_key: dict[tuple[str, datetime], DistressAlert] = {}
            for a in alerts:
                by_key[(a.farm_tag, a.start_at)] = a
            tag_map = _resolve_or_create_animals(cur, sorted({a.farm_tag for a in by_key.values()}))
            processed = _upsert_distress_alerts(cur, by_key, tag_map, str(ingestion_id))

        cur.execute(
            "UPDATE ingestions_log SET status = 'VERIFIED', records_processed = %s WHERE ingestion_id = %s",
            (processed, ingestion_id),
        )
        conn.commit()
        return {"file": path.name, "status": "VERIFIED", "file_type": ftype, "rows": processed}
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def ingest_bulk_savefiles(savefile_dir: Path = SAVEFILE_DIR) -> dict:
    """Fast in-memory deduplicated bulk load of Ingestion_data, eat/rumin 2, and distress 2."""
    ing_files = sorted((savefile_dir / "old").glob("Ingestion_data*.csv"))
    er_files = sorted(savefile_dir.glob("נתונים אכילה ורומינציה 2 *.csv"), key=lambda p: p.stat().st_mtime)
    dist_files = sorted(savefile_dir.glob("בעלי חיים במצוקה 2 *.csv"), key=lambda p: p.stat().st_mtime)

    rum_merged: dict[tuple[str, date], RuminationRow] = {}
    for fp in ing_files:
        for r in parse_ingestion_data_file(fp):
            rum_merged[(r.farm_tag, r.report_date)] = r

    for fp in er_files:
        for r in parse_eat_rumin_2_file(fp):
            k = (r.farm_tag, r.report_date)
            prev = rum_merged.get(k)
            if prev:
                rum_merged[k] = RuminationRow(
                    farm_tag=r.farm_tag,
                    report_date=r.report_date,
                    daily_rumination_min=r.daily_rumination_min if r.daily_rumination_min is not None else prev.daily_rumination_min,
                    daily_eating_min=r.daily_eating_min if r.daily_eating_min is not None else prev.daily_eating_min,
                    rumin_session1_min=r.rumin_session1_min,
                    rumin_session2_min=r.rumin_session2_min,
                    rumin_deviation_pct=r.rumin_deviation_pct,
                    eating_session1_min=r.eating_session1_min,
                    eating_session2_min=r.eating_session2_min,
                    eating_deviation_pct=r.eating_deviation_pct,
                    source_name="BOTH",
                )
            else:
                rum_merged[k] = r

    dist_merged: dict[tuple[str, datetime], DistressAlert] = {}
    for fp in dist_files:
        for a in parse_distress_file(fp):
            k = (a.farm_tag, a.start_at)
            prev = dist_merged.get(k)
            if prev is None or a.duration_hours >= prev.duration_hours or a.last_seen_at >= prev.last_seen_at:
                dist_merged[k] = a

    all_tags = sorted({r.farm_tag for r in rum_merged.values()} | {a.farm_tag for a in dist_merged.values()})
    batch_digest = hashlib.sha256(
        f"SAVEFILE_BULK:{len(ing_files)}:{len(er_files)}:{len(dist_files)}:{len(rum_merged)}:{len(dist_merged)}".encode()
    ).hexdigest()

    conn = _connect()
    ensure_savefile_schema(conn)
    cur = conn.cursor()
    try:
        tag_map = _resolve_or_create_animals(cur, all_tags)
        cur.execute(
            """
            INSERT INTO ingestions_log (file_name, file_hash, file_type, status, records_processed, coverage_report)
            VALUES (%s, %s, 'AFIMILK_SAVEFILE_BULK', 'PROCESSING', 0, %s)
            ON CONFLICT (file_hash) DO UPDATE SET status = 'PROCESSING', coverage_report = EXCLUDED.coverage_report
            RETURNING ingestion_id
            """,
            (
                f"SAVEFILE_BULK_{date.today().isoformat()}",
                batch_digest,
                Json({
                    "ingestion_data_files": len(ing_files),
                    "eat_rumin_2_files": len(er_files),
                    "distress_2_files": len(dist_files),
                    "rumination_rows": len(rum_merged),
                    "distress_unique_alerts": len(dist_merged),
                }),
            ),
        )
        ingestion_id = str(cur.fetchone()[0])

        rum_count = _upsert_rumination_rows(cur, rum_merged, tag_map)
        dist_count = _upsert_distress_alerts(cur, dist_merged, tag_map, ingestion_id)

        cur.execute(
            "UPDATE ingestions_log SET status = 'VERIFIED', records_processed = %s WHERE ingestion_id = %s",
            (rum_count + dist_count, ingestion_id),
        )
        conn.commit()
        return {
            "status": "VERIFIED",
            "ingestion_data_files": len(ing_files),
            "eat_rumin_2_files": len(er_files),
            "distress_2_files": len(dist_files),
            "rumination_rows_upserted": rum_count,
            "distress_alerts_upserted": dist_count,
            "distinct_cows": len(all_tags),
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def main():
    parser = argparse.ArgumentParser(description="Ingest AfiFarm SAVEFILE rumination, eating, and distress archives")
    parser.add_argument("files", nargs="*", help="Optional CSV paths; omit to use --bulk")
    parser.add_argument("--bulk", action="store_true", help="Deduplicate & ingest all SAVEFILE archives")
    args = parser.parse_args()

    if args.files:
        for f in args.files:
            print(ingest_single_savefile(Path(f)))
    else:
        print(ingest_bulk_savefiles())


if __name__ == "__main__":
    main()
