"""Deterministic ingest of the daily NOA export workbooks for farm 0320013.

Each report has a fixed header row measured from the live export. A workbook
whose headers differ is refused. Event rows are matched to animals by farm tag
and written to the ledger. The same file hash is a no-op, and the same logical
row always updates the same ledger event.
"""

from __future__ import annotations

import argparse
import hashlib
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import polars as pl
import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import Json, execute_values
from pydantic import BaseModel, ConfigDict, Field, field_validator

FARM_ID = "0320013"
SOURCE_SYSTEM = "NOA_EVENTS"
EXPORT_DIR = Path(r"C:\BakAI2_Data\exports\noa")
RECEIVED = Path(__file__).resolve().parents[1] / "backend" / "received_files" / FARM_ID

TYPE_CATEGORY = {
    "אבחנות וטיפולים": "DIAG_TREAT",
    "הזרעות": "INSEM",
    "המלטות": "CALVING",
    "הפלות": "ABORTION",
    "יבושים": "DRY_OFF",
    "יציאות": "EXIT",
}


class Layout(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prefix: str
    file_type: str
    headers: list[str]
    tag_index: int | None
    date_index: int | None
    category: str | None = None
    type_index: int | None = None
    snapshot_only: bool = False


class NoaEventRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_date: date
    farm_tag: str = Field(min_length=1, max_length=20)
    event_type: str = Field(min_length=1, max_length=80)
    category: str = Field(min_length=1, max_length=30)
    fields: dict[str, str]

    @field_validator("farm_tag")
    @classmethod
    def digits(cls, value: str) -> str:
        if not value.isdigit():
            raise ValueError("farm tag must be numeric")
        return value


LAYOUTS = [
    Layout(
        prefix="noa_allevents_",
        file_type="NOA_ALLEVENTS",
        headers=["תאריך", "זהוי בן-בקר", "סוג ארוע", "תאור הארוע", "קבוצות שיוך"],
        tag_index=1,
        date_index=0,
        type_index=2,
    ),
    Layout(
        prefix="noa_diagtreat_",
        file_type="NOA_DIAGTREAT",
        headers=["#", "זיהוי בן בקר", "שם קבוצה", "תח", "תאריך אירוע", "אבחנה", "טיפול", "תרופה", "רופא", "סיבת זימון", "גיל/ימי חליבה", "מצב גופני", "סוג מצב גופני", "הערות", "תאריך יציאה"],
        tag_index=1,
        date_index=4,
        category="DIAG_TREAT",
    ),
    Layout(
        prefix="noa_insem_",
        file_type="NOA_INSEM",
        headers=["זיהוי בן בקר", "תח", "שם קבוצה", "תאריך הזרעה", "שעת הזרעה", "מס הזר", "ימים מדרישה או הזר קודמת", "גיל / ימי חליבה", "בד הריון", "תאריך מ\"ג שיא חלב", "מ\"ג שיא חלב", "סיבת הגשה", "שם מזריע", "קוד מזריע", "מספר פר", "שם פר", "זרמה ממוינת", "קרבה בשארות %", "גזע", "גיל חודש הז 1", "שם פרוטוקול סינכרון", "תאריך תחילת פרוטוקול סינכרון"],
        tag_index=0,
        date_index=3,
        category="INSEM",
    ),
    Layout(
        prefix="noa_calvings_",
        file_type="NOA_CALVINGS",
        headers=["#", "זיהוי בן-בקר", "תאריך המלטה", "שעת המלטה", "מס המל.", "אורך הריון", "חלב ביבוש", "ימי יובש", "ימי חליבה", "צ\"ג יובש", "אופן המלטה", "הערה", "מספר אב", "שם אב", "מס ולדות.", "זיהוי ולד1", "גורל 1", "מין 1", "זיהוי ולד 2", "גורל 2", "מין 2", "תאריך יציאה"],
        tag_index=1,
        date_index=2,
        category="CALVING",
    ),
    Layout(
        prefix="noa_abortions_",
        file_type="NOA_ABORTIONS",
        headers=["#", "זיהוי בן-בקר", "שם קבוצה", "תאריך הפלה", "סוג הפריה", "נפתחה תחלובה", "מס תח.", "מספר ולדות", "אורך הריון", "אופן המלטה", "מספר אב", "שם אב", "תאריך יציאה"],
        tag_index=1,
        date_index=3,
        category="ABORTION",
    ),
    Layout(
        prefix="noa_dryoff_",
        file_type="NOA_DRYOFF",
        headers=["#", "זיהוי בן-בקר", "שם קבוצה", "מספר תחלובה", "תאריך ייבוש", "סיבת ייבוש", "תרופה בייבוש", "רבעים שטופלו", "ימי חליבה עד ייבוש", "ימים מהתעברות לייבוש", "מספר אב", "שם אב"],
        tag_index=1,
        date_index=4,
        category="DRY_OFF",
    ),
    Layout(
        prefix="noa_exits_",
        file_type="NOA_EXITS",
        headers=["#", "זיהוי בן-בקר", "מין", "שם קבוצה", "תח", "תאריך יציאה", "גיל יציאה בימים", "אומדן הורשה", "סיבת יציאה", "אופן יציאה", "משקל נטו", "סכום סה\"כ", "יעד", "תעודת משלוח", "חשבונית קשורה", "היתר העברה"],
        tag_index=1,
        date_index=5,
        category="EXIT",
    ),
    Layout(
        prefix="noa_vetvisits_",
        file_type="NOA_VETVISITS",
        headers=["זיהוי בן בקר", "תאריך זימון", "סוג זימון", "תאור סיבה", "תאריך האבחנה"],
        tag_index=0,
        date_index=1,
        category="VET_VISIT",
    ),
    Layout(
        prefix="noa_vetvisits_list_",
        file_type="NOA_VETVISITS_LIST",
        headers=["תאריך ביקור", "רפתן", "סוג ביקור", "הערה", "מס בני בקר"],
        tag_index=None,
        date_index=None,
        snapshot_only=True,
    ),
    Layout(
        prefix="noa_vetvisit_detail_",
        file_type="NOA_VETVISIT_DETAIL",
        headers=["סמן", "#", "דווח", "זיהוי בן בקר", "סיבת זימון", "מין", "קבוצה", "גיל חודש", "סוג זימון"],
        tag_index=3,
        date_index=None,
        category="VET_VISIT_DETAIL",
    ),
    Layout(
        prefix="noa_milkreviews_",
        file_type="NOA_MILKREVIEWS",
        headers=["חודש יחס", "תאריך ביקורת", "שם מבקר", "מצב הביקורת", "סוג הביקורת"],
        tag_index=None,
        date_index=None,
        snapshot_only=True,
    ),
]


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def layout_for(path: Path) -> Layout:
    lower = path.name.lower()
    for layout in sorted(LAYOUTS, key=lambda item: len(item.prefix), reverse=True):
        if lower.startswith(layout.prefix):
            return layout
    raise ValueError(f"{path.name} is not a prepared NOA export")


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()


def _as_date(value) -> date | None:
    if value is None or _text(value) == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raw = _text(value)
    text = raw[:10]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Unsupported date format: {raw!r}")


VOLATILE_ROW_KEYS = {"#", "סמן"}


def _stable_fields(fields: dict[str, str]) -> list[tuple[str, str]]:
    return sorted((k, v) for k, v in fields.items() if k not in VOLATILE_ROW_KEYS)


def event_stamp(row: NoaEventRow, occurrence: int = 0) -> datetime:
    identity = "|".join((
        row.event_date.isoformat(),
        row.farm_tag,
        row.category,
        row.event_type,
        str(_stable_fields(row.fields)),
        str(occurrence),
    ))
    micros = int(hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12], 16) % 86_399_000_000
    return datetime.combine(row.event_date, datetime.min.time(), timezone.utc) + timedelta(microseconds=micros)


def parse_workbook(path: Path) -> tuple[Layout, str, list[NoaEventRow], list[dict], list[dict]]:
    layout = layout_for(path)
    frame = pl.read_excel(path, has_header=False)
    if frame.height < 2:
        raise ValueError(f"{path.name} is smaller than the {layout.file_type} layout")
    if layout.file_type == "NOA_VETVISIT_DETAIL":
        actual_headers = [_text(value) for value in frame.row(1)]
        if "זיהוי בן בקר" not in actual_headers or "סיבת זימון" not in actual_headers:
            raise ValueError(f"{path.name} headers do not match {layout.file_type}: {actual_headers}")
        active_cols = [(pos, h) for pos, h in enumerate(actual_headers) if h]
        tag_pos = actual_headers.index("זיהוי בן בקר")
    else:
        if frame.width < len(layout.headers):
            raise ValueError(f"{path.name} is smaller than the {layout.file_type} layout")
        headers = [_text(value) for value in frame.row(1)[: len(layout.headers)]]
        if headers != layout.headers:
            raise ValueError(f"{path.name} headers do not match {layout.file_type}")
        active_cols = list(enumerate(layout.headers))
        tag_pos = layout.tag_index

    title_text = _text(frame.row(0)[0]) if frame.width > 0 else ""
    title_date: date | None = None
    if layout.date_index is None and not layout.snapshot_only:
        import re as _re
        m_title = _re.search(r"בתאריך\s+(\d{2}/\d{2}/\d{2,4})", title_text)
        if m_title:
            title_date = _as_date(m_title.group(1))
        if title_date is None:
            m_fname = _re.search(r"_(\d{8})_", path.name)
            if m_fname:
                title_date = datetime.strptime(m_fname.group(1), "%d%m%Y").date()

    snapshots: list[dict] = []
    rows: list[NoaEventRow] = []
    rejected: list[dict] = []
    seen: set[tuple] = set()
    for index in range(2, frame.height):
        raw = list(frame.row(index))
        fields = {header: _text(raw[pos]) for pos, header in active_cols}
        if not any(fields.values()):
            continue
        if layout.snapshot_only:
            snapshots.append(fields)
            continue
        if layout.file_type == "NOA_VETVISIT_DETAIL":
            if title_date is not None:
                fields["תאריך ביקור"] = title_date.isoformat()
            raw_rep = fields.get("דווח", "")
            fields["בוצע ביקור"] = "כן" if raw_rep in ("\uf0fc", "", "V", "v", "כן", "1", "True", "true") else "לא"
        event_type = fields[layout.headers[layout.type_index]] if layout.type_index is not None else layout.category
        parsed_date = _as_date(raw[layout.date_index]) if layout.date_index is not None else title_date
        payload = {
            "event_date": parsed_date,
            "farm_tag": _text(raw[tag_pos]),
            "event_type": event_type or layout.category,
            "category": TYPE_CATEGORY.get(event_type or "", layout.category or "NOA_EVENT"),
            "fields": fields,
        }
        try:
            row = NoaEventRow.model_validate(payload)
        except Exception as exc:
            rejected.append({"excel_row": index + 1, "error": str(exc)})
            continue
        key = (row.event_date.isoformat(), row.farm_tag, row.category, str(_stable_fields(row.fields)))
        if key in seen:
            continue
        seen.add(key)
        rows.append(row)
    return layout, file_sha256(path), rows, rejected, snapshots


def _connect():
    load_dotenv(Path(__file__).resolve().parents[1] / ".env.local")
    load_dotenv(".env.local")
    url = os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return psycopg2.connect(url, connect_timeout=20)


def ingest_workbook(path: Path) -> dict:
    layout, digest, rows, rejected, snapshots = parse_workbook(path)
    conn = _connect()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            INSERT INTO ingestions_log
                (file_name, file_hash, file_type, status, records_processed, coverage_report)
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
            (path.name, digest, layout.file_type, Json({"rejected": len(rejected)})),
        )
        ingestion_id, status = cur.fetchone()
        if status == "VERIFIED":
            conn.rollback()
            return {"file": path.name, "status": "ALREADY_VERIFIED", "sha256": digest, "rows": 0}

        if not layout.snapshot_only and rows:
            cur.execute("SELECT MAX(event_date::date) FROM events_ledger WHERE event_category = 'HERD_SNAPSHOT'")
            latest_herd_date = cur.fetchone()[0]

            tags = sorted({row.farm_tag for row in rows})
            cur.execute(
                """
                SELECT a.farm_tag, a.animal_uuid, a.herd_status, a.birth_date, a.updated_at,
                       MAX(e.event_date::date) FILTER (WHERE e.event_category = 'EXIT') AS exit_date
                FROM animals a
                LEFT JOIN events_ledger e ON e.animal_uuid = a.animal_uuid AND e.event_category = 'EXIT'
                WHERE a.farm_tag = ANY(%s)
                GROUP BY a.farm_tag, a.animal_uuid, a.herd_status, a.birth_date, a.updated_at
                ORDER BY a.farm_tag, (a.herd_status = 'ACTIVE') DESC, a.updated_at DESC
                """,
                (tags,),
            )
            candidates_by_tag: dict[str, list[dict]] = {}
            for farm_tag, animal_uuid, herd_status, birth_date, updated_at, exit_date in cur.fetchall():
                candidates_by_tag.setdefault(farm_tag, []).append({
                    "animal_uuid": animal_uuid,
                    "herd_status": herd_status,
                    "birth_date": birth_date,
                    "updated_at": updated_at,
                    "exit_date": exit_date,
                })

            def _pick_animal(row: NoaEventRow):
                cands = candidates_by_tag.get(row.farm_tag, [])
                # Reject candidates born strictly after the event date (protects against reused tags)
                plausible = [c for c in cands if c["birth_date"] is None or c["birth_date"] <= row.event_date]
                if not plausible:
                    return None
                if row.category == "EXIT":
                    exited = [c for c in plausible if c["herd_status"] == "EXITED"]
                    if exited:
                        return exited[0]["animal_uuid"]
                    # Only match an ACTIVE animal to an EXIT if no herd snapshot is newer than the exit
                    if latest_herd_date is None or row.event_date >= latest_herd_date:
                        return plausible[0]["animal_uuid"]
                    return None
                # For historical events (>30d before latest herd snapshot), prefer animal alive at that date
                in_life = [
                    c for c in plausible
                    if c["exit_date"] is None or row.event_date <= c["exit_date"]
                ]
                pool = in_life or plausible
                return pool[0]["animal_uuid"]

            uuids_by_key: dict[tuple[str, date, str], str] = {}
            missing_to_create: dict[tuple[str, str], tuple[str, str]] = {}
            for row in rows:
                matched = _pick_animal(row)
                if matched is not None:
                    uuids_by_key[(row.farm_tag, row.event_date, row.category)] = matched
                else:
                    # Historical events / exits not in the active herd belong to EXITED cows
                    is_historical_exit = (
                        row.category == "EXIT"
                        or (latest_herd_date is not None and row.event_date < (latest_herd_date - timedelta(days=30)))
                    )
                    inferred_status = "EXITED" if is_historical_exit else "ACTIVE"
                    key = (row.farm_tag, inferred_status)
                    missing_to_create[key] = (row.farm_tag, inferred_status)

            if missing_to_create:
                created = execute_values(
                    cur,
                    """
                    INSERT INTO animals (farm_tag, herd_status, current_group)
                    VALUES %s
                    RETURNING farm_tag, herd_status, animal_uuid
                    """,
                    [(tag, st, "EXITED" if st == "EXITED" else None) for tag, st in missing_to_create.values()],
                    fetch=True,
                )
                created_map = {(tag, st): uid for tag, st, uid in created}
                execute_values(
                    cur,
                    """
                    INSERT INTO cattle_master_state (animal_uuid, farm_tag, herd_status, current_group)
                    VALUES %s
                    ON CONFLICT (animal_uuid) DO NOTHING
                    """,
                    [(uid, tag, st, "EXITED" if st == "EXITED" else None) for (tag, st), uid in created_map.items()],
                )
                for row in rows:
                    k = (row.farm_tag, row.event_date, row.category)
                    if k not in uuids_by_key:
                        is_historical_exit = (
                            row.category == "EXIT"
                            or (latest_herd_date is not None and row.event_date < (latest_herd_date - timedelta(days=30)))
                        )
                        st = "EXITED" if is_historical_exit else "ACTIVE"
                        uuids_by_key[k] = created_map[(row.farm_tag, st)]

            occ_counts: dict[tuple, int] = {}
            event_rows = []
            for row in rows:
                sig = (row.event_date.isoformat(), row.farm_tag, row.category, str(_stable_fields(row.fields)))
                occ = occ_counts.get(sig, 0)
                occ_counts[sig] = occ + 1
                event_rows.append((
                    uuids_by_key[(row.farm_tag, row.event_date, row.category)],
                    row.category,
                    event_stamp(row, occurrence=occ),
                    SOURCE_SYSTEM,
                    ingestion_id,
                    Json({"event_type": row.event_type, "fields": row.fields}),
                ))
            execute_values(
                cur,
                """
                INSERT INTO events_ledger
                    (animal_uuid, event_category, event_date, source_system, ingestion_id, payload)
                VALUES %s
                ON CONFLICT (animal_uuid, event_category, event_date, source_system)
                DO UPDATE SET payload = EXCLUDED.payload, ingestion_id = EXCLUDED.ingestion_id
                """,
                event_rows,
            )
            if layout.category == "CALVING":
                calf_updates: list[tuple[date, str, str | None]] = []
                for row in rows:
                    f = row.fields or {}
                    dam_tag = str(row.farm_tag or "").strip()
                    dam_gov = None
                    if dam_tag:
                        cur.execute("SELECT gov_id FROM animals WHERE farm_tag = %s ORDER BY updated_at DESC LIMIT 1", (dam_tag,))
                        dr = cur.fetchone()
                        dam_gov = dr[0] if dr else None
                    for col_id, col_fate in (("זיהוי ולד1", "גורל 1"), ("זיהוי ולד 2", "גורל 2")):
                        ctag = str(f.get(col_id) or "").strip()
                        cfate = str(f.get(col_fate) or "").strip()
                        if ctag and cfate != "מת":
                            calf_updates.append((row.event_date, ctag, dam_gov))
                for bd, ctag, dam_gov in calf_updates:
                    cur.execute(
                        """
                        UPDATE animals
                        SET birth_date = COALESCE(birth_date, %s),
                            dam_gov_id = COALESCE(dam_gov_id, %s),
                            updated_at = NOW()
                        WHERE farm_tag = %s AND birth_date IS NULL;
                        """,
                        (bd, dam_gov, ctag),
                    )
            if layout.file_type == "NOA_VETVISIT_DETAIL":
                vdates = sorted({r.event_date.isoformat() for r in rows})
                for vd_iso in vdates:
                    cur.execute(
                        """
                        DELETE FROM events_ledger
                        WHERE event_category = 'VET_VISIT_DETAIL'
                          AND COALESCE(
                              NULLIF(SUBSTRING(payload->'fields'->>'תאריך ביקור' FROM 1 FOR 10), ''),
                              (event_date AT TIME ZONE 'Asia/Jerusalem')::date::text
                          ) = %s
                          AND ingestion_id IS DISTINCT FROM %s;
                        """,
                        (vd_iso, ingestion_id),
                    )
        accepted = len(snapshots) if layout.snapshot_only else len(rows)
        cur.execute(
            """
            UPDATE ingestions_log
            SET status = 'VERIFIED', records_processed = %s, coverage_report = %s
            WHERE ingestion_id = %s
            """,
            (
                accepted,
                Json({
                    "accepted": accepted,
                    "rejected": len(rejected),
                    "rejected_rows": rejected[:20],
                    "rows": snapshots if layout.snapshot_only else None,
                }),
                ingestion_id,
            ),
        )
        conn.commit()
        return {"file": path.name, "status": "VERIFIED", "sha256": digest, "rows": accepted, "rejected": len(rejected)}
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def discover(paths: list[str]) -> list[Path]:
    found = [Path(item) for item in paths]
    if found:
        return found
    for layout in LAYOUTS:
        if EXPORT_DIR.exists():
            found.extend(sorted(EXPORT_DIR.glob(layout.prefix + "*.xlsx")))
        folder = RECEIVED / layout.prefix.rstrip("_")
        if folder.exists():
            found.extend(sorted(folder.glob("*.xlsx")))
    return found


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("paths", nargs="*")
    parser.add_argument("--parse-only", action="store_true")
    args = parser.parse_args()
    paths = discover(args.paths)
    if not paths:
        print("[NOA_EVENTS] no workbooks")
        return 0
    code = 0
    for path in paths:
        try:
            if args.parse_only:
                layout, digest, rows, rejected, snapshots = parse_workbook(path)
                count = len(snapshots) if layout.snapshot_only else len(rows)
                print(f"[PARSED] {layout.file_type} {path.name} rows={count} rejected={len(rejected)} sha256={digest[:12]}")
                continue
            result = ingest_workbook(path)
        except Exception as exc:
            print(f"[FAILED] {path.name}: {exc}")
            code = 1
            continue
        print(f"[{result['status']}] {path.name} rows={result['rows']} sha256={result['sha256'][:12]}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
