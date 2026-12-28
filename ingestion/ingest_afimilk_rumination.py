"""Idempotent multi-farm ingest of AfiFarm hourly heat-graph exports (<cow>.csv).

Parses UTF-8-BOM / cp1255 CSVs exported by Bakai2_AfimilkRumination.ps1:
  cow, hour_index, hour_ts, מדד ייחום, חריגה בהעלאת גרה, חריגה באכילה
Maps `--` values cleanly to SQL NULL, resolves `animal_uuid` using the same
active-first lookup as other AfiFarm ingests, audits receipts in
`ingestions_log`, and upserts hourly rows into `afimilk_heat_graph_hourly`
without modifying the daily SAVEFILE `afimilk_rumination_history` table.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import io
import os
import re
from pathlib import Path
from typing import Any

import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import Json, RealDictCursor, execute_values

from backend.auth import resolve_farm_db_conn

FILE_TYPE = "AFIMILK_RUMINATION"

AFIMILK_RUMINATION_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS afimilk_heat_graph_hourly (
    hourly_id BIGSERIAL PRIMARY KEY,
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    farm_tag VARCHAR(20) NOT NULL,
    animal_uuid UUID REFERENCES animals(animal_uuid),
    hour_ts TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    hour_index INT NOT NULL,
    heat_index INT,
    rumination_dev NUMERIC(7,2),
    eating_dev NUMERIC(7,2),
    source_file TEXT,
    ingestion_id UUID REFERENCES ingestions_log(ingestion_id),
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_tag, hour_ts)
);
CREATE INDEX IF NOT EXISTS idx_afi_heat_graph_tag_ts
    ON afimilk_heat_graph_hourly (farm_tag, hour_ts DESC);
CREATE INDEX IF NOT EXISTS idx_afi_heat_graph_uuid_ts
    ON afimilk_heat_graph_hourly (animal_uuid, hour_ts DESC);
CREATE INDEX IF NOT EXISTS idx_afi_heat_graph_ts
    ON afimilk_heat_graph_hourly (hour_ts DESC);
"""

HEADER_ALIASES: dict[str, str] = {
    "cow": "cow",
    "farm_tag": "cow",
    "פרה": "cow",
    "מספר פרה": "cow",
    "hour_index": "hour_index",
    "hour": "hour_index",
    "שעה": "hour_index",
    "hour_ts": "hour_ts",
    "timestamp": "hour_ts",
    "תאריך שעה": "hour_ts",
    "מדד ייחום": "heat_index",
    "מדד יחום": "heat_index",
    "heat_index": "heat_index",
    "activity_index": "heat_index",
    "חריגה בהעלאת גרה": "rumination_dev",
    "חריגה בגרה": "rumination_dev",
    "rumination_dev": "rumination_dev",
    "חריגה באכילה": "eating_dev",
    "eating_dev": "eating_dev",
}


def ensure_afimilk_rumination_schema(conn) -> None:
    """Create `afimilk_heat_graph_hourly` and indexes if missing."""
    with conn.cursor() as cur:
        cur.execute(AFIMILK_RUMINATION_SCHEMA_SQL)
    conn.commit()


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _decode_csv_text(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1255", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _norm_hdr(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip()).lower()


def _clean_float(raw: str | None) -> float | None:
    s = (raw or "").strip().replace(",", "")
    if not s or s in ("--", "-", "null", "NULL", "N/A", "n/a"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _clean_int(raw: str | None) -> int | None:
    v = _clean_float(raw)
    if v is None:
        return None
    return int(round(v))


def _parse_hour_ts(raw: str | None) -> dt.datetime | None:
    s = (raw or "").strip()
    if not s or s == "--":
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return dt.datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def parse_afimilk_rumination_csv(path: Path | str, farm_id: str | None = None) -> tuple[str, str, list[dict[str, Any]], dict[str, Any]]:
    """Validate and parse an hourly heat-graph CSV exported by Bakai2_AfimilkRumination.ps1."""
    p = Path(path)
    raw = p.read_bytes()
    if not raw.strip():
        raise ValueError(f"{p.name}: empty rumination CSV")

    text = _decode_csv_text(raw)
    reader = csv.reader(io.StringIO(text))
    all_rows = [row for row in reader if any(cell.strip() for cell in row)]
    if len(all_rows) < 2:
        raise ValueError(f"{p.name}: no hourly data rows (header-only or empty)")

    raw_headers = all_rows[0]
    field_by_idx: dict[int, str] = {}
    for idx, hdr in enumerate(raw_headers):
        mapped = HEADER_ALIASES.get(_norm_hdr(hdr))
        if mapped:
            field_by_idx[idx] = mapped

    required = {"hour_ts", "heat_index", "rumination_dev", "eating_dev"}
    missing = sorted(required - set(field_by_idx.values()))
    if missing:
        raise ValueError(f"{p.name}: missing required heat-graph columns: {', '.join(missing)}")

    # Ignore manifest.csv or accidental wrong CSV schemas
    if {"status", "seriescount"}.issubset({_norm_hdr(h) for h in raw_headers}):
        raise ValueError(f"{p.name}: manifest.csv is not a cow hourly export")

    idx_map = {field: idx for idx, field in field_by_idx.items()}
    stem_digits = re.sub(r"\D", "", p.stem)
    eff_farm_id = (farm_id or "0320013").strip() or "0320013"

    deduped: dict[tuple[str, dt.datetime], dict[str, Any]] = {}
    skipped_rows = 0
    for seq_idx, r in enumerate(all_rows[1:]):
        cow_raw = r[idx_map["cow"]] if "cow" in idx_map and idx_map["cow"] < len(r) else stem_digits
        cow_tag = re.sub(r"\D", "", cow_raw or "") or stem_digits
        ts_val = _parse_hour_ts(r[idx_map["hour_ts"]] if idx_map["hour_ts"] < len(r) else "")
        if not cow_tag or ts_val is None:
            skipped_rows += 1
            continue

        h_idx_raw = r[idx_map["hour_index"]] if "hour_index" in idx_map and idx_map["hour_index"] < len(r) else str(seq_idx)
        h_idx = _clean_int(h_idx_raw)
        if h_idx is None:
            h_idx = seq_idx

        heat_v = _clean_int(r[idx_map["heat_index"]] if idx_map["heat_index"] < len(r) else "")
        rum_v = _clean_float(r[idx_map["rumination_dev"]] if idx_map["rumination_dev"] < len(r) else "")
        eat_v = _clean_float(r[idx_map["eating_dev"]] if idx_map["eating_dev"] < len(r) else "")

        deduped[(cow_tag, ts_val)] = {
            "farm_id": eff_farm_id,
            "farm_tag": cow_tag,
            "hour_ts": ts_val,
            "hour_index": h_idx,
            "heat_index": heat_v,
            "rumination_dev": round(rum_v, 2) if rum_v is not None else None,
            "eating_dev": round(eat_v, 2) if eat_v is not None else None,
        }

    ordered = [deduped[k] for k in sorted(deduped.keys())]
    if not ordered:
        raise ValueError(f"{p.name}: zero valid timestamped hourly rows parsed")

    cows_seen = sorted({r["farm_tag"] for r in ordered})
    primary_tag = cows_seen[0]
    meta = {
        "farm_id": eff_farm_id,
        "farm_tag": primary_tag,
        "cows_in_file": cows_seen,
        "rows_parsed": len(ordered),
        "rows_with_heat": sum(1 for r in ordered if r["heat_index"] is not None),
        "rows_with_rumination": sum(1 for r in ordered if r["rumination_dev"] is not None),
        "rows_with_eating": sum(1 for r in ordered if r["eating_dev"] is not None),
        "skipped_rows": skipped_rows,
        "first_ts": ordered[0]["hour_ts"].strftime("%Y-%m-%d %H:%M"),
        "last_ts": ordered[-1]["hour_ts"].strftime("%Y-%m-%d %H:%M"),
    }
    return file_sha256(p), primary_tag, ordered, meta


def _connect_db(farm_id: str | None = None):
    if farm_id:
        return resolve_farm_db_conn(farm_id)
    load_dotenv(Path(__file__).resolve().parents[1] / ".env.local")
    load_dotenv(".env.local")
    url = os.getenv("DATABASE_URL") or os.getenv("NEON_DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not configured")
    return psycopg2.connect(url, connect_timeout=30, cursor_factory=RealDictCursor)


def _resolve_animal_uuids(cur, tags: list[str]) -> dict[str, str | None]:
    out: dict[str, str | None] = {t: None for t in tags}
    if not tags:
        return out
    cur.execute(
        """
        SELECT farm_tag, animal_uuid::text AS animal_uuid
        FROM animals
        WHERE farm_tag = ANY(%s)
        ORDER BY farm_tag,
                 CASE WHEN herd_status = 'ACTIVE' THEN 0 ELSE 1 END,
                 updated_at DESC
        """,
        (tags,),
    )
    for row in cur.fetchall():
        tag = str(row["farm_tag"])
        if out.get(tag) is None:
            out[tag] = row["animal_uuid"]
    return out


def ingest_afimilk_rumination_csv(
    path: Path | str,
    farm_id: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Verify, ingest, and audit one hourly AfiFarm heat-graph CSV into `afimilk_heat_graph_hourly`."""
    p = Path(path)
    eff_farm_id = (farm_id or "0320013").strip() or "0320013"
    digest, farm_tag, rows, meta = parse_afimilk_rumination_csv(p, farm_id=eff_farm_id)

    conn = _connect_db(farm_id)
    ensure_afimilk_rumination_schema(conn)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtext('ingest_afimilk_rumination'))")
            cur.execute(
                """
                INSERT INTO ingestions_log (file_name, file_hash, file_type, status, records_processed, coverage_report)
                VALUES (%s, %s, %s, 'PROCESSING', 0, %s)
                ON CONFLICT (file_hash) DO UPDATE SET
                    status = CASE
                        WHEN ingestions_log.status = 'VERIFIED'
                             AND ingestions_log.file_type = EXCLUDED.file_type THEN ingestions_log.status
                        ELSE 'PROCESSING'
                    END,
                    file_name = EXCLUDED.file_name,
                    file_type = EXCLUDED.file_type
                RETURNING ingestion_id, status
                """,
                (p.name, digest, FILE_TYPE, Json(meta)),
            )
            ing_row = cur.fetchone()
            ingestion_id = str(ing_row["ingestion_id"])
            status = ing_row["status"]
            if status == "VERIFIED" and not force:
                conn.rollback()
                return {"file": p.name, "farm_tag": farm_tag, "status": "ALREADY_VERIFIED", **meta}

            uuids = _resolve_animal_uuids(cur, meta["cows_in_file"])
            tuples = [
                (
                    r["farm_id"],
                    r["farm_tag"],
                    uuids.get(r["farm_tag"]),
                    r["hour_ts"],
                    r["hour_index"],
                    r["heat_index"],
                    r["rumination_dev"],
                    r["eating_dev"],
                    p.name,
                    ingestion_id,
                )
                for r in rows
            ]
            execute_values(
                cur,
                """
                INSERT INTO afimilk_heat_graph_hourly (
                    farm_id, farm_tag, animal_uuid, hour_ts, hour_index,
                    heat_index, rumination_dev, eating_dev, source_file, ingestion_id, ingested_at
                )
                VALUES %s
                ON CONFLICT (farm_tag, hour_ts) DO UPDATE SET
                    farm_id = EXCLUDED.farm_id,
                    animal_uuid = COALESCE(EXCLUDED.animal_uuid, afimilk_heat_graph_hourly.animal_uuid),
                    hour_index = EXCLUDED.hour_index,
                    heat_index = COALESCE(EXCLUDED.heat_index, afimilk_heat_graph_hourly.heat_index),
                    rumination_dev = COALESCE(EXCLUDED.rumination_dev, afimilk_heat_graph_hourly.rumination_dev),
                    eating_dev = COALESCE(EXCLUDED.eating_dev, afimilk_heat_graph_hourly.eating_dev),
                    source_file = EXCLUDED.source_file,
                    ingestion_id = EXCLUDED.ingestion_id,
                    ingested_at = NOW()
                """,
                tuples,
                template="(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())",
                page_size=500,
            )
            cur.execute(
                """
                UPDATE ingestions_log
                SET status = 'VERIFIED', records_processed = %s, coverage_report = %s
                WHERE ingestion_id = %s::uuid
                """,
                (len(rows), Json(meta), ingestion_id),
            )
        conn.commit()
        return {"file": p.name, "farm_tag": farm_tag, "status": "VERIFIED", **meta}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def read_rumination_manifest(manifest_path: Path | str) -> list[dict[str, Any]]:
    """Read manifest.csv written by Bakai2_AfimilkRumination.ps1 (truth source for export results)."""
    mp = Path(manifest_path)
    if not mp.exists():
        return []
    rows: list[dict[str, Any]] = []
    with open(mp, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for r in reader:
            rows.append({
                "cow": (r.get("Cow") or "").strip(),
                "group": (r.get("Group") or "").strip(),
                "series_count": int(r["SeriesCount"]) if (r.get("SeriesCount") or "").strip().isdigit() else 0,
                "rows": int(r["Rows"]) if (r.get("Rows") or "").strip().isdigit() else 0,
                "first_ts": (r.get("FirstTimestamp") or "").strip(),
                "last_ts": (r.get("LastTimestamp") or "").strip(),
                "file": (r.get("File") or "").strip(),
                "status": (r.get("Status") or "").strip(),
                "error": (r.get("Error") or "").strip(),
            })
    return rows


def ingest_rumination_folder(
    folder_path: Path | str,
    farm_id: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Strictly ingest only `Status=saved` CSVs listed in manifest.csv (never `no_graph_data`)."""
    folder = Path(folder_path)
    manifest_path = folder / "manifest.csv"
    manifest = read_rumination_manifest(manifest_path)
    files_to_ingest: list[Path] = []
    if manifest:
        for m in manifest:
            if m["status"] != "saved":
                continue
            fp = Path(m["file"]) if m["file"] else (folder / f"{m['cow']}.csv")
            if fp.exists():
                files_to_ingest.append(fp)
    else:
        files_to_ingest = sorted(p for p in folder.glob("*.csv") if p.name.lower() != "manifest.csv")

    results: list[dict[str, Any]] = []
    total_rows = 0
    errors: list[dict[str, str]] = []
    for fp in files_to_ingest:
        try:
            res = ingest_afimilk_rumination_csv(fp, farm_id=farm_id, force=force)
            results.append(res)
            total_rows += int(res.get("rows_parsed") or 0)
        except Exception as exc:
            errors.append({"file": fp.name, "error": str(exc)})

    return {
        "folder": str(folder),
        "manifest_total": len(manifest),
        "manifest_saved": sum(1 for m in manifest if m["status"] == "saved"),
        "manifest_no_graph_data": sum(1 for m in manifest if m["status"] == "no_graph_data"),
        "files_processed": len(results),
        "total_rows_parsed": total_rows,
        "errors": errors,
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingest AfiFarm hourly heat-graph CSVs into BakAI-II")
    parser.add_argument("--file", help="Single <cow>.csv file path")
    parser.add_argument("--folder", help="Export folder containing manifest.csv and <cow>.csv files")
    parser.add_argument("--farm-id", default=None, help="Target farm_id (e.g. 0320013)")
    parser.add_argument("--force", action="store_true", help="Re-ingest even if file SHA-256 already VERIFIED")
    args = parser.parse_args(argv)

    if args.file:
        print(ingest_afimilk_rumination_csv(args.file, farm_id=args.farm_id, force=args.force))
        return 0
    if args.folder:
        print(ingest_rumination_folder(args.folder, farm_id=args.farm_id, force=args.force))
        return 0
    parser.error("Provide --file or --folder")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
