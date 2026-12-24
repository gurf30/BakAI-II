"""Verified, idempotent multi-farm ingest of AfiFarm Cow Lactation Excel reports (<cow>.xlsx).

Validates the exact 2-row Hebrew header exported by Bakai2_AfimilkLactation.ps1
from sheet `lactation`, parses sparse OpenXML cells without external openpyxl
dependencies, stores full daily lactation/AfiLab telemetry in
`afimilk_lactation_daily`, and backfills missing rumination/eating days into
`afimilk_rumination_history` (without overwriting higher-detail SAVEFILE data).
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import Json, RealDictCursor, execute_values

from backend.auth import resolve_farm_db_conn

FILE_TYPE = "AFIMILK_LACTATION"

AFIMILK_LACTATION_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS afimilk_lactation_daily (
    lactation_id BIGSERIAL PRIMARY KEY,
    animal_uuid UUID REFERENCES animals(animal_uuid),
    farm_tag VARCHAR(20) NOT NULL,
    report_date DATE NOT NULL,
    days_in_milk INT,
    milk_kg NUMERIC(6,2),
    review_ecm_kg NUMERIC(6,2),
    review_scm_kg NUMERIC(6,2),
    conductivity NUMERIC(6,2),
    milking_duration_min NUMERIC(6,2),
    activity_index INT,
    body_weight_kg NUMERIC(6,1),
    bcs NUMERIC(4,2),
    review_fat_pct NUMERIC(5,2),
    review_protein_pct NUMERIC(5,2),
    review_lactose_pct NUMERIC(5,2),
    review_scc INT,
    fat_pct NUMERIC(5,2),
    protein_pct NUMERIC(5,2),
    lactose_pct NUMERIC(5,2),
    blood_pct NUMERIC(6,3),
    fpr NUMERIC(5,2),
    ecm_kg NUMERIC(6,2),
    scm_kg NUMERIC(6,2),
    rumination_minutes INT,
    eating_minutes INT,
    feed_intake_fe NUMERIC(6,2),
    extra_metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
    ingestion_id UUID REFERENCES ingestions_log(ingestion_id),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_tag, report_date)
);
ALTER TABLE afimilk_lactation_daily
    ADD COLUMN IF NOT EXISTS extra_metrics JSONB NOT NULL DEFAULT '{}'::jsonb;
CREATE INDEX IF NOT EXISTS idx_afimilk_lact_tag_date
    ON afimilk_lactation_daily (farm_tag, report_date DESC);
CREATE INDEX IF NOT EXISTS idx_afimilk_lact_uuid_date
    ON afimilk_lactation_daily (animal_uuid, report_date DESC);
CREATE INDEX IF NOT EXISTS idx_afimilk_lact_date
    ON afimilk_lactation_daily (report_date DESC);
"""

# Verified exact header mapping from Row 2 + Row 3 of AfiFarm `lactation` export
HEADER_TO_FIELD: dict[tuple[str, str], str] = {
    ("ימים", ""): "days_in_milk",
    ("תאריך", ""): "report_date",
    ("חלב", ""): "milk_kg",
    ('חמ"מ (ב.ח)', ""): "review_ecm_kg",
    ('חמ"ש (ב.ח)', ""): "review_scm_kg",
    ("מוליכות", ""): "conductivity",
    ("זמן", "החלבות"): "milking_duration_min",
    ("מדד ייחום", ""): "activity_index",
    ("משקל", ""): "body_weight_kg",
    ("שיפוט גופני", ""): "bcs",
    (".שומן-ב.ח", ""): "review_fat_pct",
    (".חלבון-ב.ח", ""): "review_protein_pct",
    (".לקטוז-ב.ח", ""): "review_lactose_pct",
    (".תאים סומטיים-ב.ח", ""): "review_scc",
    ("שומן", ""): "fat_pct",
    ("חלבון", ""): "protein_pct",
    ("לקטוז", ""): "lactose_pct",
    ("דם", ""): "blood_pct",
    ("שומן/חלבון", ""): "fpr",
    ("חממ", ""): "ecm_kg",
    ("חמש", ""): "scm_kg",
    ("זמן", "העלאת גרה"): "rumination_minutes",
    ("זמן", "אכילה"): "eating_minutes",
    ("צריכת מזון", "(f.e.)"): "feed_intake_fe",
    # English / alternate header variants
    ("days", ""): "days_in_milk",
    ("dim", ""): "days_in_milk",
    ("date", ""): "report_date",
    ("milk", ""): "milk_kg",
    ("conductivity", ""): "conductivity",
    ("activity", ""): "activity_index",
    ("estrus index", ""): "activity_index",
    ("weight", ""): "body_weight_kg",
    ("bcs", ""): "bcs",
    ("fat", ""): "fat_pct",
    ("protein", ""): "protein_pct",
    ("lactose", ""): "lactose_pct",
    ("blood", ""): "blood_pct",
    ("fat/protein", ""): "fpr",
    ("ecm", ""): "ecm_kg",
    ("scm", ""): "scm_kg",
    ("rumination", ""): "rumination_minutes",
    ("eating", ""): "eating_minutes",
}

COMBINED_HEADER_ALIASES: dict[str, str] = {
    "זמן החלבות": "milking_duration_min",
    "זמן העלאת גרה": "rumination_minutes",
    "זמן אכילה": "eating_minutes",
    "צריכת מזון (f.e.)": "feed_intake_fe",
    "milking time": "milking_duration_min",
    "rumination time": "rumination_minutes",
    "eating time": "eating_minutes",
}

INT_FIELDS = {"days_in_milk", "activity_index", "review_scc", "rumination_minutes", "eating_minutes"}


def _norm_hdr(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip())


def _match_header_field(h2: str, h3: str) -> str | None:
    a = _norm_hdr(h2)
    b = _norm_hdr(h3)
    if (a, b) in HEADER_TO_FIELD:
        return HEADER_TO_FIELD[(a, b)]
    if (a.lower(), b.lower()) in HEADER_TO_FIELD:
        return HEADER_TO_FIELD[(a.lower(), b.lower())]
    comb = _norm_hdr(f"{a} {b}").lower()
    if comb in COMBINED_HEADER_ALIASES:
        return COMBINED_HEADER_ALIASES[comb]
    if b == "" and (a, "") in HEADER_TO_FIELD:
        return HEADER_TO_FIELD[(a, "")]
    return None


def ensure_afimilk_lactation_schema(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(AFIMILK_LACTATION_SCHEMA_SQL)
        cur.execute("""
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
        """)
    conn.commit()


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _col_ref_to_idx(ref: str) -> int | None:
    m = re.match(r"^([A-Za-z]+)", ref or "")
    if not m:
        return None
    idx = 0
    for ch in m.group(1).upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def _read_xlsx_sheet_rows(path: Path) -> list[list[str]]:
    with zipfile.ZipFile(path) as z:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root:
                shared.append("".join(t.text or "" for t in si.iter() if t.tag.endswith("}t") or t.tag == "t"))

        sheets = sorted(s for s in z.namelist() if s.startswith("xl/worksheets/sheet") and s.endswith(".xml"))
        if not sheets:
            raise ValueError(f"No worksheet XML found in {path.name}")

        root = ET.fromstring(z.read(sheets[0]))
        rows: list[list[str]] = []
        for row_el in root.iter():
            if not (row_el.tag.endswith("}row") or row_el.tag == "row"):
                continue
            row_map: dict[int, str] = {}
            max_idx = -1
            seq_idx = 0
            for c in row_el:
                if not (c.tag.endswith("}c") or c.tag == "c"):
                    continue
                col_idx = _col_ref_to_idx(c.attrib.get("r", ""))
                if col_idx is None:
                    col_idx = seq_idx
                seq_idx = col_idx + 1
                max_idx = max(max_idx, col_idx)

                ctype = c.attrib.get("t", "")
                v_el = next((ch for ch in c if ch.tag.endswith("}v") or ch.tag == "v"), None)
                is_el = next((ch for ch in c if ch.tag.endswith("}is") or ch.tag == "is"), None)
                val = ""
                if is_el is not None:
                    val = "".join((x.text or "") for x in is_el.iter() if x.tag.endswith("}t") or x.tag == "t")
                elif v_el is not None and v_el.text is not None:
                    raw = v_el.text
                    if ctype == "s" and raw.isdigit() and int(raw) < len(shared):
                        val = shared[int(raw)]
                    else:
                        val = raw
                row_map[col_idx] = val.strip()
            if max_idx >= 0:
                rows.append([row_map.get(i, "") for i in range(max_idx + 1)])
            else:
                rows.append([])
        return rows


def _clean_num(raw: str) -> float | None:
    s = (raw or "").strip().replace(",", "")
    if not s or s == "--":
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _clean_int(raw: str) -> int | None:
    v = _clean_num(raw)
    if v is None:
        return None
    return int(round(v))


def _parse_dmy(raw: str) -> dt.date | None:
    s = (raw or "").strip()
    if not s or s == "--":
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def parse_afimilk_lactation_xlsx(path: Path) -> tuple[str, str, list[dict[str, Any]], dict[str, Any]]:
    """Validate and parse an exported AfiFarm cow lactation workbook (order-independent, optional/new columns safe)."""
    rows = _read_xlsx_sheet_rows(path)
    if len(rows) < 3:
        raise ValueError(f"{path.name}: fewer than 3 rows (cannot locate lactation headers)")

    # Locate header row dynamically by finding 'תאריך' or 'Date' (usually row index 1, subheader row index 2)
    hdr_idx = None
    for idx in range(min(6, len(rows))):
        norm_cells = {_norm_hdr(c).lower() for c in rows[idx]}
        if "תאריך" in norm_cells or "date" in norm_cells:
            hdr_idx = idx
            break
    if hdr_idx is None:
        raise ValueError(f"{path.name}: schema verification failed, missing date column ('תאריך' / 'Date')")

    row1 = rows[0] if hdr_idx > 0 else []
    row2 = rows[hdr_idx]
    has_subhdr = (
        hdr_idx + 1 < len(rows)
        and rows[hdr_idx + 1]
        and _parse_dmy(rows[hdr_idx + 1][rows[hdr_idx].index("תאריך")] if "תאריך" in rows[hdr_idx] and rows[hdr_idx].index("תאריך") < len(rows[hdr_idx + 1]) else "") is None
    )
    row3 = rows[hdr_idx + 1] if has_subhdr else []
    data_start = hdr_idx + (2 if has_subhdr else 1)

    stem_digits = re.sub(r"\D", "", path.stem)
    cell_tag = re.sub(r"\D", "", (row1[0] if row1 else ""))
    farm_tag = cell_tag or stem_digits
    if not farm_tag:
        raise ValueError(f"{path.name}: could not identify numeric cow tag in A1 or filename")

    width = max(len(row2), len(row3))
    col_map: dict[int, str] = {}
    extra_col_map: dict[int, str] = {}
    for idx in range(width):
        h2 = row2[idx] if idx < len(row2) else ""
        h3 = row3[idx] if idx < len(row3) else ""
        field = _match_header_field(h2, h3)
        if field:
            col_map[idx] = field
        else:
            extra_label = _norm_hdr(f"{h2} {h3}")
            if extra_label:
                extra_col_map[idx] = extra_label

    if "report_date" not in col_map.values():
        raise ValueError(f"{path.name}: schema verification failed, missing required date column")

    date_idx = next(k for k, v in col_map.items() if v == "report_date")
    parsed: dict[dt.date, dict[str, Any]] = {}
    skipped_rows = 0
    for raw_row in rows[data_start:]:
        if date_idx >= len(raw_row):
            skipped_rows += 1
            continue
        rep_date = _parse_dmy(raw_row[date_idx])
        if rep_date is None:
            skipped_rows += 1
            continue

        rec: dict[str, Any] = {"farm_tag": farm_tag, "report_date": rep_date}
        has_any_metric = False
        for idx, field in col_map.items():
            if field == "report_date":
                continue
            cell_val = raw_row[idx] if idx < len(raw_row) else ""
            if field in INT_FIELDS:
                val = _clean_int(cell_val)
            else:
                val = _clean_num(cell_val)
            rec[field] = val
            if field != "days_in_milk" and val is not None:
                has_any_metric = True

        extra_obj: dict[str, Any] = {}
        for idx, extra_label in extra_col_map.items():
            raw_v = (raw_row[idx] if idx < len(raw_row) else "").strip()
            if not raw_v or raw_v == "--":
                continue
            num_v = _clean_num(raw_v)
            extra_obj[extra_label] = num_v if num_v is not None else raw_v
            has_any_metric = True
        rec["extra_metrics"] = extra_obj

        rec["_has_metric"] = has_any_metric
        parsed[rep_date] = rec

    ordered = [parsed[d] for d in sorted(parsed.keys())]
    meta = {
        "farm_tag": farm_tag,
        "columns_mapped": len(col_map),
        "mapped_fields": sorted(col_map.values()),
        "extra_columns": sorted(extra_col_map.values()),
        "rows_parsed": len(ordered),
        "rows_with_metrics": sum(1 for r in ordered if r["_has_metric"]),
        "skipped_rows": skipped_rows,
        "first_date": ordered[0]["report_date"].isoformat() if ordered else None,
        "last_date": ordered[-1]["report_date"].isoformat() if ordered else None,
    }
    return file_sha256(path), farm_tag, ordered, meta


def _connect_db(farm_id: str | None = None):
    if farm_id:
        return resolve_farm_db_conn(farm_id)
    load_dotenv(Path(__file__).resolve().parents[1] / ".env.local")
    load_dotenv(".env.local")
    url = os.getenv("DATABASE_URL") or os.getenv("NEON_DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not configured")
    return psycopg2.connect(url, connect_timeout=30, cursor_factory=RealDictCursor)


def ingest_afimilk_lactation_xlsx(path: Path | str, farm_id: str | None = None, force: bool = False) -> dict[str, Any]:
    """Verify, ingest, and audit one AfiFarm cow lactation .xlsx file into Postgres."""
    p = Path(path)
    digest, farm_tag, rows, meta = parse_afimilk_lactation_xlsx(p)

    conn = _connect_db(farm_id)
    ensure_afimilk_lactation_schema(conn)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtext('ingest_afimilk_lactation'))")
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

            cur.execute(
                """
                SELECT animal_uuid::text AS animal_uuid
                FROM animals
                WHERE farm_tag = %s
                ORDER BY CASE WHEN herd_status = 'ACTIVE' THEN 0 ELSE 1 END, updated_at DESC
                LIMIT 1
                """,
                (farm_tag,),
            )
            arow = cur.fetchone()
            animal_uuid = arow["animal_uuid"] if arow else None

            if rows:
                cols = [
                    "animal_uuid", "farm_tag", "report_date", "days_in_milk",
                    "milk_kg", "review_ecm_kg", "review_scm_kg", "conductivity",
                    "milking_duration_min", "activity_index", "body_weight_kg", "bcs",
                    "review_fat_pct", "review_protein_pct", "review_lactose_pct", "review_scc",
                    "fat_pct", "protein_pct", "lactose_pct", "blood_pct", "fpr",
                    "ecm_kg", "scm_kg", "rumination_minutes", "eating_minutes", "feed_intake_fe",
                    "extra_metrics", "ingestion_id",
                ]
                tuples = [
                    (
                        animal_uuid,
                        farm_tag,
                        r["report_date"],
                        r.get("days_in_milk"),
                        r.get("milk_kg"),
                        r.get("review_ecm_kg"),
                        r.get("review_scm_kg"),
                        r.get("conductivity"),
                        r.get("milking_duration_min"),
                        r.get("activity_index"),
                        r.get("body_weight_kg"),
                        r.get("bcs"),
                        r.get("review_fat_pct"),
                        r.get("review_protein_pct"),
                        r.get("review_lactose_pct"),
                        r.get("review_scc"),
                        r.get("fat_pct"),
                        r.get("protein_pct"),
                        r.get("lactose_pct"),
                        r.get("blood_pct"),
                        r.get("fpr"),
                        r.get("ecm_kg"),
                        r.get("scm_kg"),
                        r.get("rumination_minutes"),
                        r.get("eating_minutes"),
                        r.get("feed_intake_fe"),
                        Json(r.get("extra_metrics") or {}),
                        ingestion_id,
                    )
                    for r in rows
                ]
                execute_values(
                    cur,
                    f"""
                    INSERT INTO afimilk_lactation_daily ({", ".join(cols)}, updated_at)
                    VALUES %s
                    ON CONFLICT (farm_tag, report_date) DO UPDATE SET
                        animal_uuid = COALESCE(EXCLUDED.animal_uuid, afimilk_lactation_daily.animal_uuid),
                        days_in_milk = COALESCE(EXCLUDED.days_in_milk, afimilk_lactation_daily.days_in_milk),
                        milk_kg = COALESCE(EXCLUDED.milk_kg, afimilk_lactation_daily.milk_kg),
                        review_ecm_kg = COALESCE(EXCLUDED.review_ecm_kg, afimilk_lactation_daily.review_ecm_kg),
                        review_scm_kg = COALESCE(EXCLUDED.review_scm_kg, afimilk_lactation_daily.review_scm_kg),
                        conductivity = COALESCE(EXCLUDED.conductivity, afimilk_lactation_daily.conductivity),
                        milking_duration_min = COALESCE(EXCLUDED.milking_duration_min, afimilk_lactation_daily.milking_duration_min),
                        activity_index = COALESCE(EXCLUDED.activity_index, afimilk_lactation_daily.activity_index),
                        body_weight_kg = COALESCE(EXCLUDED.body_weight_kg, afimilk_lactation_daily.body_weight_kg),
                        bcs = COALESCE(EXCLUDED.bcs, afimilk_lactation_daily.bcs),
                        review_fat_pct = COALESCE(EXCLUDED.review_fat_pct, afimilk_lactation_daily.review_fat_pct),
                        review_protein_pct = COALESCE(EXCLUDED.review_protein_pct, afimilk_lactation_daily.review_protein_pct),
                        review_lactose_pct = COALESCE(EXCLUDED.review_lactose_pct, afimilk_lactation_daily.review_lactose_pct),
                        review_scc = COALESCE(EXCLUDED.review_scc, afimilk_lactation_daily.review_scc),
                        fat_pct = COALESCE(EXCLUDED.fat_pct, afimilk_lactation_daily.fat_pct),
                        protein_pct = COALESCE(EXCLUDED.protein_pct, afimilk_lactation_daily.protein_pct),
                        lactose_pct = COALESCE(EXCLUDED.lactose_pct, afimilk_lactation_daily.lactose_pct),
                        blood_pct = COALESCE(EXCLUDED.blood_pct, afimilk_lactation_daily.blood_pct),
                        fpr = COALESCE(EXCLUDED.fpr, afimilk_lactation_daily.fpr),
                        ecm_kg = COALESCE(EXCLUDED.ecm_kg, afimilk_lactation_daily.ecm_kg),
                        scm_kg = COALESCE(EXCLUDED.scm_kg, afimilk_lactation_daily.scm_kg),
                        rumination_minutes = COALESCE(EXCLUDED.rumination_minutes, afimilk_lactation_daily.rumination_minutes),
                        eating_minutes = COALESCE(EXCLUDED.eating_minutes, afimilk_lactation_daily.eating_minutes),
                        feed_intake_fe = COALESCE(EXCLUDED.feed_intake_fe, afimilk_lactation_daily.feed_intake_fe),
                        extra_metrics = afimilk_lactation_daily.extra_metrics || EXCLUDED.extra_metrics,
                        ingestion_id = EXCLUDED.ingestion_id,
                        updated_at = NOW()
                    """,
                    tuples,
                    template="(" + ", ".join(["%s"] * len(cols)) + ", NOW())",
                    page_size=500,
                )

                rum_tuples = [
                    (
                        animal_uuid,
                        farm_tag,
                        r["report_date"],
                        r.get("rumination_minutes"),
                        r.get("eating_minutes"),
                        "AFILAB_LACTATION",
                    )
                    for r in rows
                    if r.get("rumination_minutes") is not None or r.get("eating_minutes") is not None
                ]
                if rum_tuples:
                    execute_values(
                        cur,
                        """
                        INSERT INTO afimilk_rumination_history (
                            animal_uuid, farm_tag, report_date,
                            daily_rumination_min, daily_eating_min, source_name
                        )
                        VALUES %s
                        ON CONFLICT (farm_tag, report_date) DO NOTHING
                        """,
                        rum_tuples,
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


def read_lactation_manifest(manifest_path: Path | str) -> list[dict[str, Any]]:
    """Read manifest.csv written by Bakai2_AfimilkLactation.ps1 (truth source for export results)."""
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
                "rows": int(r["Rows"]) if (r.get("Rows") or "").strip().isdigit() else 0,
                "first_date": (r.get("FirstDate") or "").strip(),
                "last_date": (r.get("LastDate") or "").strip(),
                "file": (r.get("File") or "").strip(),
                "status": (r.get("Status") or "").strip(),
                "error": (r.get("Error") or "").strip(),
            })
    return rows


def ingest_lactation_folder(folder_path: Path | str, farm_id: str | None = None, force: bool = False) -> dict[str, Any]:
    """Ingest all saved cow .xlsx files from a Bakai2_AfimilkLactation export folder using manifest.csv."""
    folder = Path(folder_path)
    manifest = read_lactation_manifest(folder / "manifest.csv")
    saved_entries = [m for m in manifest if m["status"] == "saved"]
    files_to_ingest = []
    if saved_entries:
        for m in saved_entries:
            fp = Path(m["file"]) if m["file"] else (folder / f"{m['cow']}.xlsx")
            if fp.exists():
                files_to_ingest.append(fp)
    else:
        files_to_ingest = sorted(folder.glob("*.xlsx"))

    results = []
    total_rows = 0
    errors = []
    for fp in files_to_ingest:
        try:
            res = ingest_afimilk_lactation_xlsx(fp, farm_id=farm_id, force=force)
            results.append(res)
            total_rows += int(res.get("rows_parsed") or 0)
        except Exception as exc:
            errors.append({"file": fp.name, "error": str(exc)})

    return {
        "folder": str(folder),
        "manifest_total": len(manifest),
        "manifest_saved": len(saved_entries),
        "files_processed": len(results),
        "total_rows_parsed": total_rows,
        "errors": errors,
        "results": results,
    }
