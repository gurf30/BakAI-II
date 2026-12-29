"""Idempotent, farm-optional ingestion for AfiFarm HerdMgmt_CowMilk_*.json exports.

Populates per-day weighted AfiLab components (milk_kg, ecm_kg, fat_pct,
protein_pct, lactose_pct, fpr, conductivity) and raw session breakdowns
(extra_metrics.cowmilk_json_sessions) inside `afimilk_lactation_daily`, without
conflicting with ICBA.DAT, SAVEFILE, or farms that do not produce this export.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
from pathlib import Path
from typing import Any

from psycopg2.extras import Json, execute_values

from ingestion.db_conn import get_farm_ingestion_conn
from ingestion.ingest_afimilk_lactation import ensure_afimilk_lactation_schema
from ingestion.ingest_icba import compute_ecm

FILE_TYPE = "AFIMILK_COWMILK_JSON"
_MAX_SESSIONS = 5


def _pos_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) and f > 0 else None


def _weighted_avg(pairs: list[tuple[float | None, float | None]]) -> float | None:
    weighted = [(v, w) for v, w in pairs if v is not None and w is not None and w > 0]
    if weighted:
        tot_w = sum(w for _, w in weighted)
        return round(sum(v * w for v, w in weighted) / tot_w, 2)
    plain = [v for v, _ in pairs if v is not None]
    if plain:
        return round(sum(plain) / len(plain), 2)
    return None


def _parse_cowmilk_row(row: dict[str, Any], export_time: str | None) -> dict[str, Any] | None:
    raw_cow = str(row.get("cowId") or "").strip()
    raw_date = str(row.get("date") or "").strip()[:10]
    if not raw_cow or not raw_date:
        return None
    try:
        report_date = dt.date.fromisoformat(raw_date)
    except ValueError:
        return None

    farm_tag = raw_cow.lstrip("0") or "0" if raw_cow.isdigit() else raw_cow
    sessions: list[dict[str, Any]] = []
    yields_g: list[float] = []
    cond_pairs: list[tuple[float | None, float | None]] = []
    fat_pairs: list[tuple[float | None, float | None]] = []
    prot_pairs: list[tuple[float | None, float | None]] = []
    lac_pairs: list[tuple[float | None, float | None]] = []

    for idx in range(1, _MAX_SESSIONS + 1):
        y_g = _pos_float(row.get(f"yieldSession{idx}"))
        cond = _pos_float(row.get(f"conductivitySession{idx}"))
        fat = _pos_float(row.get(f"fatSession{idx}"))
        prot = _pos_float(row.get(f"proteinSession{idx}"))
        lac = _pos_float(row.get(f"lactoseSession{idx}"))
        if y_g is None and cond is None and fat is None and prot is None and lac is None:
            continue
        if y_g is not None:
            yields_g.append(y_g)
        cond_pairs.append((cond, y_g))
        fat_pairs.append((fat, y_g))
        prot_pairs.append((prot, y_g))
        lac_pairs.append((lac, y_g))
        sessions.append({
            "session": idx,
            "milk_kg": round(y_g / 1000.0, 3) if y_g is not None else None,
            "conductivity": round(cond, 2) if cond is not None else None,
            "fat_pct": round(fat, 2) if fat is not None else None,
            "protein_pct": round(prot, 2) if prot is not None else None,
            "lactose_pct": round(lac, 2) if lac is not None else None,
        })

    if not sessions:
        return None

    milk_kg = round(sum(yields_g) / 1000.0, 2) if yields_g else None
    fat_pct = _weighted_avg(fat_pairs)
    protein_pct = _weighted_avg(prot_pairs)
    lactose_pct = _weighted_avg(lac_pairs)
    conductivity = _weighted_avg(cond_pairs)
    fpr = round(fat_pct / protein_pct, 2) if (fat_pct and protein_pct and protein_pct > 0) else None
    ecm_kg = compute_ecm(milk_kg, fat_pct, protein_pct) if milk_kg else None
    max_cond = max((s["conductivity"] for s in sessions if s["conductivity"] is not None), default=None)

    extra_metrics: dict[str, Any] = {
        "cowmilk_json_sessions": sessions,
        "cowmilk_session_count": len(sessions),
        "cowmilk_max_conductivity": max_cond,
    }
    if export_time:
        extra_metrics["cowmilk_export_time"] = export_time

    return {
        "farm_tag": farm_tag,
        "report_date": report_date,
        "milk_kg": milk_kg,
        "ecm_kg": ecm_kg,
        "fat_pct": fat_pct,
        "protein_pct": protein_pct,
        "lactose_pct": lactose_pct,
        "conductivity": conductivity,
        "fpr": fpr,
        "extra_metrics": extra_metrics,
    }


def parse_cowmilk_json(path: Path) -> tuple[str | None, list[dict[str, Any]]]:
    """Parse AfiFarm HerdMgmt_CowMilk_*.json into normalized per-(cow, date) records."""
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    export_time: str | None = None
    if isinstance(raw, dict):
        if "milkCowDays" not in raw or not isinstance(raw["milkCowDays"], list):
            raise ValueError(f"Not a valid HerdMgmt_CowMilk JSON (missing milkCowDays): {path.name}")
        export_time = str(raw.get("exportTime") or "").strip() or None
        raw_rows = raw["milkCowDays"]
    elif isinstance(raw, list):
        raw_rows = raw
    else:
        raise ValueError(f"Unexpected JSON top-level type {type(raw).__name__} in {path.name}")

    dedup: dict[tuple[str, dt.date], dict[str, Any]] = {}
    for item in raw_rows:
        if not isinstance(item, dict):
            continue
        parsed = _parse_cowmilk_row(item, export_time)
        if parsed:
            dedup[(parsed["farm_tag"], parsed["report_date"])] = parsed
    rows = sorted(dedup.values(), key=lambda r: (r["report_date"], r["farm_tag"]))
    return export_time, rows


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def ingest_cowmilk_json_file(
    path: Path | str,
    farm_id: str | None = None,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """Idempotently ingest an AfiFarm CowMilk JSON snapshot into `afimilk_lactation_daily`."""
    p = Path(path)
    digest = _file_sha256(p)
    export_time, rows = parse_cowmilk_json(p)
    if not rows:
        return {"file": p.name, "status": "EMPTY", "sha256": digest, "rows": 0}

    dates = [r["report_date"] for r in rows]
    unique_cows = sorted({r["farm_tag"] for r in rows})
    meta = {
        "file": p.name,
        "export_time": export_time,
        "rows": len(rows),
        "cows": len(unique_cows),
        "first_date": min(dates).isoformat(),
        "last_date": max(dates).isoformat(),
    }

    conn = get_farm_ingestion_conn(farm_id, connect_timeout=20)
    try:
        ensure_afimilk_lactation_schema(conn)
        with conn.cursor() as cur:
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
            ingestion_id = str(ing_row[0] if isinstance(ing_row, (tuple, list)) else ing_row["ingestion_id"])
            status = ing_row[1] if isinstance(ing_row, (tuple, list)) else ing_row["status"]
            if status == "VERIFIED" and not force:
                conn.rollback()
                return {"status": "ALREADY_VERIFIED", "sha256": digest, **meta}

            cur.execute(
                """
                SELECT farm_tag, animal_uuid::text AS animal_uuid
                FROM animals
                WHERE farm_tag = ANY(%s)
                ORDER BY CASE WHEN herd_status = 'ACTIVE' THEN 0 ELSE 1 END, updated_at DESC
                """,
                (unique_cows,),
            )
            uuid_by_tag: dict[str, str] = {}
            for arow in cur.fetchall():
                ft = arow[0] if isinstance(arow, (tuple, list)) else arow["farm_tag"]
                au = arow[1] if isinstance(arow, (tuple, list)) else arow["animal_uuid"]
                if ft not in uuid_by_tag and au:
                    uuid_by_tag[ft] = au

            tuples = [
                (
                    uuid_by_tag.get(r["farm_tag"]),
                    r["farm_tag"],
                    r["report_date"],
                    r["milk_kg"],
                    r["ecm_kg"],
                    r["fat_pct"],
                    r["protein_pct"],
                    r["lactose_pct"],
                    r["conductivity"],
                    r["fpr"],
                    Json(r["extra_metrics"]),
                    ingestion_id,
                )
                for r in rows
            ]
            execute_values(
                cur,
                """
                INSERT INTO afimilk_lactation_daily (
                    animal_uuid, farm_tag, report_date,
                    milk_kg, ecm_kg, fat_pct, protein_pct, lactose_pct,
                    conductivity, fpr, extra_metrics, ingestion_id, updated_at
                )
                VALUES %s
                ON CONFLICT (farm_tag, report_date) DO UPDATE SET
                    animal_uuid = COALESCE(EXCLUDED.animal_uuid, afimilk_lactation_daily.animal_uuid),
                    milk_kg = COALESCE(EXCLUDED.milk_kg, afimilk_lactation_daily.milk_kg),
                    ecm_kg = COALESCE(EXCLUDED.ecm_kg, afimilk_lactation_daily.ecm_kg),
                    fat_pct = COALESCE(EXCLUDED.fat_pct, afimilk_lactation_daily.fat_pct),
                    protein_pct = COALESCE(EXCLUDED.protein_pct, afimilk_lactation_daily.protein_pct),
                    lactose_pct = COALESCE(EXCLUDED.lactose_pct, afimilk_lactation_daily.lactose_pct),
                    conductivity = COALESCE(EXCLUDED.conductivity, afimilk_lactation_daily.conductivity),
                    fpr = COALESCE(EXCLUDED.fpr, afimilk_lactation_daily.fpr),
                    extra_metrics = afimilk_lactation_daily.extra_metrics || EXCLUDED.extra_metrics,
                    ingestion_id = EXCLUDED.ingestion_id,
                    updated_at = NOW()
                """,
                tuples,
                template="(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())",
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
        return {"status": "VERIFIED", "sha256": digest, **meta}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Ingest AfiFarm HerdMgmt_CowMilk_*.json")
    parser.add_argument("path", help="Path to HerdMgmt_CowMilk_*.json file")
    parser.add_argument("--farm-id", default=None)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    print(json.dumps(ingest_cowmilk_json_file(args.path, farm_id=args.farm_id, force=args.force), ensure_ascii=False, indent=2))
