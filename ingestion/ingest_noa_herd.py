"""Deterministic ingest of a NOA herd workbook (noa_herd_*.xlsx) for farm 0320013.

The parser reads the fixed column layout of the NOA screen
"הצגת נתונים וטיפול בבני בקר", validates every row with Pydantic, and
upserts animals, the current herd state, and one HERD_SNAPSHOT event per
animal per report date. Re-running the same file hash is a no-op.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from datetime import date, datetime, timezone
from pathlib import Path

import polars as pl
import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import Json, execute_values
from pydantic import BaseModel, ConfigDict, Field, field_validator

FARM_ID = "0320013"
FILE_TYPE = "NOA_HERD"
FILE_TYPE_ALL = "NOA_HERD_ALL"
SOURCE_SYSTEM = "NOA_HERD"
SOURCE_SYSTEM_ALL = "NOA_HERD_ALL"
EVENT_CATEGORY = "HERD_SNAPSHOT"
EVENT_CATEGORY_ALL = "HERD_ALL_SNAPSHOT"
IGNORED_HERD_FILES = {"noa_herd_all_20261212_211148.xlsx"}
ONBOARDING_STATE_PATH = Path(r"C:\BakAI2_Data\config\farm_onboarding.json")
YES = "\u05db\u05df"

EXPECTED_HEADERS = [
    "#",
    "\u05de\u05e1\u05e4\u05e8 \u05e7\u05d1\u05d5\u05e6\u05d4",
    "\u05d6\u05d9\u05d4\u05d5\u05d9 \u05d1\u05df-\u05d1\u05e7\u05e8",
    "\u05de\u05de\u05e9\u05dc\u05ea\u05d9",
    "\u05de\u05d9\u05df",
    "\u05ea\u05d7\u05dc\u05d5\u05d1\u05d4",
    "\u05e9\u05dd \u05e7\u05d1\u05d5\u05e6\u05d4",
    "\u05de\u05e1\u05e4\u05e8 \u05ea\u05d2",
    "\u05d9\u05de\u05d9 \u05d7\u05dc\u05d9\u05d1\u05d4",
    "\u05d4\u05e4\u05e1\u05e7\u05ea \u05d4\u05d6\u05e8\u05e2\u05d4",
    "\u05de\u05e1\u05d5\u05de\u05e0\u05ea \u05dc\u05d9\u05e6\u05d9\u05d0\u05d4",
    "\u05de\u05e1 \u05d4\u05d6\u05e8 \u05d0\u05d7\u05e8\u05d5\u05e0\u05d4",
    "\u05d9\u05de\u05d9\u05dd \u05de\u05d4\u05d6\u05e8\u05e2\u05d4",
    "\u05d9\u05de\u05d9\u05dd \u05d1\u05d4\u05e8\u05d9\u05d5\u05df",
    "\u05d9\u05de\u05d9\u05dd \u05de\u05d3\u05e8\u05d9\u05e9\u05d4",
    "\u05e8\u05ea\"\u05e1 \u05d0\u05d7\u05e8\u05d5\u05df",
    "\u05de\u05de\u05d5\u05e6\u05e2 \u05d7\u05dc\u05d1 \u05d9\u05d5\u05de\u05d9",
    "\u05d7\u05dc\u05d1 \u05d9\u05d5\u05de\u05d9 \u05d0\u05d7\u05e8\u05d5\u05df",
    "\u05d7\u05de\"\u05de \u05e9\u05d1\u05d5\u05e2\u05d9",
    "\u05d7\u05de\"\u05de \u05de\u05d5\u05d0\u05e8\u05da",
    "\u05d2\u05d9\u05dc \u05d1\u05d7\u05d5\u05d3\u05e9",
    "\u05de\u05d7\u05dc\u05d5\u05ea \u05de\u05d3\u05d1\u05e7\u05d5\u05ea",
]

SEX_MAP = {"\u05e0": "F", "\u05d6": "M"}
TITLE_DATE = re.compile(r"(\d{2})/(\d{2})/(\d{4})")
RECEIVED_DIR = (
    Path(__file__).resolve().parents[1]
    / "backend"
    / "received_files"
    / FARM_ID
    / "noa_herd"
)


def _text(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _number(value):
    text = _text(value).replace(",", "")
    if not text:
        return None
    return float(text)


def _whole(value):
    number = _number(value)
    if number is None:
        return None
    return int(number)


def _yes(value) -> bool:
    return _text(value) == YES


class NoaHerdRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row_no: int = Field(ge=1)
    group_no: str = Field(min_length=1, max_length=20)
    farm_tag: str = Field(min_length=1, max_length=20)
    gov_id: str = Field(pattern=r"^\d{6,20}$")
    sex: str | None = None
    lactation: int | None = Field(default=None, ge=0, le=20)
    group_name: str | None = Field(default=None, max_length=50)
    ear_tag: str | None = Field(default=None, max_length=30)
    days_in_milk: int | None = Field(default=None, ge=0, le=2000)
    breeding_stopped: bool = False
    marked_for_exit: bool = False
    last_insemination_no: int | None = Field(default=None, ge=0, le=50)
    days_since_insemination: int | None = Field(default=None, ge=0, le=2000)
    days_pregnant: int | None = Field(default=None, ge=0, le=400)
    days_since_heat: int | None = Field(default=None, ge=0, le=2000)
    last_scc: float | None = Field(default=None, ge=0)
    avg_daily_milk: float | None = Field(default=None, ge=0, le=120)
    last_daily_milk: float | None = Field(default=None, ge=0, le=120)
    weekly_ecm: float | None = Field(default=None, ge=0, le=120)
    extended_ecm: float | None = Field(default=None, ge=0)
    age_months: float | None = Field(default=None, ge=0, le=300)
    infectious_diseases: str | None = Field(default=None, max_length=80)

    @field_validator("sex", mode="before")
    @classmethod
    def normalize_sex(cls, value):
        text = _text(value)
        if not text:
            return None
        mapped = SEX_MAP.get(text)
        if mapped is None:
            raise ValueError(f"unknown sex {text!r}")
        return mapped

    @field_validator("group_name", "ear_tag", "infectious_diseases", mode="before")
    @classmethod
    def blank_to_none(cls, value):
        text = _text(value)
        return text or None


class HerdWorkbook(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    file_hash: str
    report_date: date
    rows: list[NoaHerdRow]
    rejected: list[dict]


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_report_date(title: str, path: Path) -> date:
    match = TITLE_DATE.search(title or "")
    if match:
        day, month, year = (int(match.group(i)) for i in (1, 2, 3))
        return date(year, month, day)
    orig = path.name.split("__", 2)[-1]
    named = re.search(r"noa_herd_(?:all_)?(\d{4})(\d{2})(\d{2})", orig)
    if named:
        return date(int(named.group(1)), int(named.group(2)), int(named.group(3)))
    raise ValueError(f"report date missing from title and filename: {path.name}")


def parse_noa_herd_xlsx(path: Path) -> HerdWorkbook:
    frame = pl.read_excel(path, has_header=False)
    if frame.height < 3 or frame.width < len(EXPECTED_HEADERS):
        raise ValueError(f"{path.name} does not have the NOA herd table shape")

    headers = [_text(value) for value in frame.row(1)[: len(EXPECTED_HEADERS)]]
    if headers != EXPECTED_HEADERS:
        raise ValueError(
            "unexpected NOA herd headers: " + json.dumps(headers, ensure_ascii=False)
        )

    report_date = parse_report_date(_text(frame.row(0)[0]), path)
    rows_by_gov: dict[str, NoaHerdRow] = {}
    rejected: list[dict] = []

    for index in range(2, frame.height):
        raw = list(frame.row(index))
        if not _text(raw[2]) and not _text(raw[3]):
            continue
        payload = {
            "row_no": _whole(raw[0]) or (index - 1),
            "group_no": _text(raw[1]),
            "farm_tag": _text(raw[2]),
            "gov_id": _text(raw[3]),
            "sex": raw[4],
            "lactation": _whole(raw[5]),
            "group_name": raw[6],
            "ear_tag": raw[7],
            "days_in_milk": _whole(raw[8]),
            "breeding_stopped": _yes(raw[9]),
            "marked_for_exit": _yes(raw[10]),
            "last_insemination_no": _whole(raw[11]),
            "days_since_insemination": _whole(raw[12]),
            "days_pregnant": _whole(raw[13]),
            "days_since_heat": _whole(raw[14]),
            "last_scc": _number(raw[15]),
            "avg_daily_milk": _number(raw[16]),
            "last_daily_milk": _number(raw[17]),
            "weekly_ecm": _number(raw[18]),
            "extended_ecm": _number(raw[19]),
            "age_months": _number(raw[20]),
            "infectious_diseases": raw[21],
        }
        try:
            row = NoaHerdRow.model_validate(payload)
        except Exception as exc:
            rejected.append({"excel_row": index + 1, "gov_id": _text(raw[3]), "error": str(exc)})
            continue
        rows_by_gov[row.gov_id] = row

    return HerdWorkbook(
        path=str(path),
        file_hash=file_sha256(path),
        report_date=report_date,
        rows=list(rows_by_gov.values()),
        rejected=rejected,
    )


def _connect():
    load_dotenv(Path(__file__).resolve().parents[1] / ".env.local")
    load_dotenv(".env.local")
    url = os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return psycopg2.connect(url, connect_timeout=20)


def _gov_base(gov_id: str | None) -> str | None:
    if not gov_id:
        return None
    text = gov_id.strip()
    if len(text) == 15 and text.isdigit():
        return text[:14]
    return text


def ensure_schema(cur) -> None:
    cur.execute(
        """
        ALTER TABLE cattle_master_state
        ADD COLUMN IF NOT EXISTS marked_for_exit BOOLEAN NOT NULL DEFAULT FALSE
        """
    )
    cur.execute(
        """
        ALTER TABLE cattle_master_state
        ADD COLUMN IF NOT EXISTS weekly_ecm DECIMAL(6,2)
        """
    )
    cur.execute(
        """
        UPDATE cattle_master_state
        SET marked_for_exit = TRUE,
            needs_review = FALSE,
            review_reason = NULL,
            updated_at = NOW()
        WHERE review_reason = 'marked_for_exit'
        """
    )


def _merge_animal_pair(cur, canon_uuid, dup_uuid) -> None:
    """Merge duplicate animal row `dup_uuid` into canonical `canon_uuid`."""
    cur.execute(
        """
        UPDATE animals AS canon
        SET rfid_chip = COALESCE(canon.rfid_chip, dup.rfid_chip),
            dam_gov_id = COALESCE(canon.dam_gov_id, dup.dam_gov_id),
            birth_date = COALESCE(canon.birth_date, dup.birth_date),
            sex = COALESCE(canon.sex, dup.sex),
            breed = COALESCE(canon.breed, dup.breed),
            updated_at = NOW()
        FROM animals AS dup
        WHERE canon.animal_uuid = %s AND dup.animal_uuid = %s
        """,
        (canon_uuid, dup_uuid),
    )
    cur.execute(
        """
        UPDATE cattle_master_state AS canon
        SET last_milk_date = CASE
                WHEN dup.last_milk_date IS NOT NULL
                 AND (canon.last_milk_date IS NULL OR dup.last_milk_date > canon.last_milk_date)
                THEN dup.last_milk_date
                ELSE canon.last_milk_date
            END,
            last_daily_yield = CASE
                WHEN dup.last_milk_date IS NOT NULL
                 AND (canon.last_milk_date IS NULL OR dup.last_milk_date > canon.last_milk_date)
                THEN dup.last_daily_yield
                ELSE canon.last_daily_yield
            END,
            last_milk_source = CASE
                WHEN dup.last_milk_date IS NOT NULL
                 AND (canon.last_milk_date IS NULL OR dup.last_milk_date > canon.last_milk_date)
                THEN dup.last_milk_source
                ELSE canon.last_milk_source
            END,
            marked_for_exit = canon.marked_for_exit OR dup.marked_for_exit
        FROM cattle_master_state AS dup
        WHERE canon.animal_uuid = %s AND dup.animal_uuid = %s
        """,
        (canon_uuid, dup_uuid),
    )
    cur.execute(
        """
        DELETE FROM events_ledger dup_e
        USING events_ledger canon_e
        WHERE dup_e.animal_uuid = %s
          AND canon_e.animal_uuid = %s
          AND dup_e.event_category = canon_e.event_category
          AND dup_e.event_date = canon_e.event_date
          AND dup_e.source_system = canon_e.source_system
        """,
        (dup_uuid, canon_uuid),
    )
    cur.execute("UPDATE events_ledger SET animal_uuid = %s WHERE animal_uuid = %s", (canon_uuid, dup_uuid))
    for tbl in ("afimilk_daily_metrics", "afimilk_rumination_history", "noa_daily_milk"):
        cur.execute(
            "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = %s)",
            (tbl,),
        )
        if cur.fetchone()[0]:
            cur.execute(f"UPDATE {tbl} SET animal_uuid = %s WHERE animal_uuid = %s", (canon_uuid, dup_uuid))
    cur.execute(
        """
        DELETE FROM animal_identifiers dup_id
        USING animal_identifiers canon_id
        WHERE dup_id.animal_uuid = %s
          AND canon_id.animal_uuid = %s
          AND dup_id.source_system = canon_id.source_system
          AND dup_id.external_id = canon_id.external_id
          AND dup_id.valid_from = canon_id.valid_from
        """,
        (dup_uuid, canon_uuid),
    )
    cur.execute(
        "UPDATE animal_identifiers SET animal_uuid = %s WHERE animal_uuid = %s",
        (canon_uuid, dup_uuid),
    )
    cur.execute("DELETE FROM cattle_master_state WHERE animal_uuid = %s", (dup_uuid,))
    cur.execute("DELETE FROM animals WHERE animal_uuid = %s", (dup_uuid,))


def resolve_and_upsert_animals(
    cur,
    rows: list[NoaHerdRow],
    report_date: date,
    all_cattle: bool = False,
) -> dict[str, str]:
    """Match NOA herd rows to existing 14/15-digit gov_id or NULL-gov_id stub rows and merge duplicates."""
    bases = sorted({_gov_base(row.gov_id) for row in rows if _gov_base(row.gov_id)})
    tags = sorted({row.farm_tag for row in rows})
    cur.execute(
        """
        SELECT animal_uuid, gov_id, farm_tag, birth_date, herd_status, created_at
        FROM animals
        WHERE (gov_id IS NOT NULL AND LEFT(gov_id, 14) = ANY(%s))
           OR (gov_id IS NULL AND farm_tag = ANY(%s))
        """,
        (bases, tags),
    )
    by_base: dict[str, list[dict]] = {}
    null_by_tag: dict[str, list[dict]] = {}
    for animal_uuid, gov_id, farm_tag, birth_date, herd_status, created_at in cur.fetchall():
        rec = {
            "animal_uuid": animal_uuid,
            "gov_id": gov_id,
            "farm_tag": farm_tag,
            "birth_date": birth_date,
            "herd_status": herd_status,
            "created_at": created_at,
        }
        if gov_id:
            by_base.setdefault(_gov_base(gov_id), []).append(rec)
        else:
            null_by_tag.setdefault(farm_tag, []).append(rec)

    uuids: dict[str, str] = {}
    to_update: list[tuple] = []
    to_insert: list[tuple] = []
    alias_rows: list[tuple] = []
    default_new_status = "EXITED" if all_cattle else "ACTIVE"

    for row in rows:
        base = _gov_base(row.gov_id)
        seen_ids: set[str] = set()
        candidates: list[dict] = []
        matched_base = by_base.get(base, [])
        tag_stubs = null_by_tag.get(row.farm_tag, [])
        if all_cattle and matched_base and any(c["herd_status"] == "ACTIVE" for c in matched_base) and any(s["herd_status"] == "EXITED" for s in tag_stubs):
            stub_matches = []
        else:
            stub_matches = null_by_tag.pop(row.farm_tag, [])
        for item in matched_base + stub_matches:
            key = str(item["animal_uuid"])
            if key not in seen_ids:
                seen_ids.add(key)
                candidates.append(item)

        if not candidates:
            new_group = (row.group_name or "EXITED") if all_cattle else row.group_name
            to_insert.append((row.gov_id, row.farm_tag, row.sex, default_new_status, new_group))
            continue

        candidates.sort(
            key=lambda c: (
                0 if c["herd_status"] == "ACTIVE" else 1,
                0 if c["gov_id"] else 1,
                0 if (c["gov_id"] and len(c["gov_id"]) == 15) else 1,
                0 if c["birth_date"] else 1,
                c["created_at"],
            )
        )
        canon = candidates[0]
        canon_uuid = canon["animal_uuid"]
        for dup in candidates[1:]:
            _merge_animal_pair(cur, canon_uuid, dup["animal_uuid"])

        if canon["gov_id"] is None:
            cur.execute("UPDATE animals SET gov_id = %s WHERE animal_uuid = %s", (row.gov_id, canon_uuid))
            canon["gov_id"] = row.gov_id

        if canon["gov_id"] != row.gov_id:
            alias_rows.append((canon_uuid, SOURCE_SYSTEM, row.gov_id, report_date))

        to_update.append((str(canon_uuid), row.farm_tag, row.sex, row.group_name))
        uuids[row.gov_id] = canon_uuid

    if to_update:
        if all_cattle:
            execute_values(
                cur,
                """
                UPDATE animals AS a
                SET farm_tag = COALESCE(NULLIF(a.farm_tag, ''), v.farm_tag),
                    sex = COALESCE(a.sex, v.sex),
                    updated_at = NOW()
                FROM (VALUES %s) AS v(animal_uuid, farm_tag, sex, current_group)
                WHERE a.animal_uuid = v.animal_uuid::uuid
                """,
                to_update,
            )
        else:
            execute_values(
                cur,
                """
                UPDATE animals AS a
                SET farm_tag = v.farm_tag,
                    sex = COALESCE(v.sex, a.sex),
                    herd_status = 'ACTIVE',
                    current_group = COALESCE(v.current_group, a.current_group),
                    updated_at = NOW()
                FROM (VALUES %s) AS v(animal_uuid, farm_tag, sex, current_group)
                WHERE a.animal_uuid = v.animal_uuid::uuid
                """,
                to_update,
            )

    if to_insert:
        conflict_set = (
            "herd_status = animals.herd_status"
            if all_cattle
            else "herd_status = 'ACTIVE', current_group = COALESCE(EXCLUDED.current_group, animals.current_group)"
        )
        inserted = execute_values(
            cur,
            f"""
            INSERT INTO animals (gov_id, farm_tag, sex, herd_status, current_group)
            VALUES %s
            ON CONFLICT (gov_id) DO UPDATE SET
                farm_tag = EXCLUDED.farm_tag,
                sex = COALESCE(EXCLUDED.sex, animals.sex),
                {conflict_set},
                updated_at = NOW()
            RETURNING gov_id, animal_uuid
            """,
            to_insert,
            fetch=True,
        )
        uuids.update(dict(inserted))

    if alias_rows:
        execute_values(
            cur,
            """
            INSERT INTO animal_identifiers (animal_uuid, source_system, external_id, valid_from)
            VALUES %s
            ON CONFLICT (source_system, external_id, valid_from) DO NOTHING
            """,
            alias_rows,
        )

    return uuids


def _mark_bootstrap_done(file_name: str, rows_count: int) -> None:
    try:
        ONBOARDING_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        payload = {}
        if ONBOARDING_STATE_PATH.exists():
            try:
                payload = json.loads(ONBOARDING_STATE_PATH.read_text(encoding="utf-8"))
            except Exception:
                payload = {}
        payload["farm_id"] = FARM_ID
        payload["herd_all_bootstrap_done"] = True
        payload["herd_all_last_file"] = file_name
        payload["herd_all_rows"] = rows_count
        payload["herd_all_verified_at"] = datetime.now(timezone.utc).isoformat()
        ONBOARDING_STATE_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def ingest_workbook(path: Path) -> dict:
    orig_name = path.name.split("__", 2)[-1]
    if orig_name.lower() in IGNORED_HERD_FILES:
        return {"file": path.name, "status": "IGNORED_INCOMPLETE", "rows": 0}

    all_cattle = orig_name.lower().startswith("noa_herd_all_")
    target_file_type = FILE_TYPE_ALL if all_cattle else FILE_TYPE
    target_source_system = SOURCE_SYSTEM_ALL if all_cattle else SOURCE_SYSTEM
    target_event_category = EVENT_CATEGORY_ALL if all_cattle else EVENT_CATEGORY

    parsed = parse_noa_herd_xlsx(path)
    if not parsed.rows:
        raise RuntimeError(f"{path.name} produced no valid herd rows")

    conn = _connect()
    cur = conn.cursor()
    try:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('ingest_noa_herd'))")
        ensure_schema(cur)
        cur.execute(
            """
            INSERT INTO ingestions_log
                (file_name, file_hash, file_type, status, source_exported_at)
            VALUES (%s, %s, %s, 'PROCESSING', %s)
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
            (path.name, parsed.file_hash, target_file_type, datetime.combine(parsed.report_date, datetime.min.time(), timezone.utc)),
        )
        ingestion_id, status = cur.fetchone()
        if status == "VERIFIED":
            conn.commit()
            if all_cattle:
                _mark_bootstrap_done(path.name, len(parsed.rows))
            return {
                "file": path.name,
                "status": "ALREADY_VERIFIED",
                "file_type": target_file_type,
                "sha256": parsed.file_hash,
                "rows": 0,
            }

        uuids = resolve_and_upsert_animals(cur, parsed.rows, parsed.report_date, all_cattle=all_cattle)
        missing = [row.gov_id for row in parsed.rows if row.gov_id not in uuids]
        if missing:
            raise RuntimeError(f"animals missing after upsert: {missing[:5]}")

        state_rows = []
        event_rows = []
        freshness = {
            "source": target_source_system,
            "farm_id": FARM_ID,
            "report_date": parsed.report_date.isoformat(),
            "file": path.name,
            "sha256": parsed.file_hash,
        }
        event_at = datetime.combine(parsed.report_date, datetime.min.time(), timezone.utc)
        NON_MILKING_GROUPS = {"יבשות", "פיטום", "לול ישן", "יונקים", "עגלות הרות"}
        for row in parsed.rows:
            is_non_milking = (row.group_name or "") in NON_MILKING_GROUPS
            daily_milk = None if (all_cattle or is_non_milking) else row.last_daily_milk
            weekly_ecm = None if (all_cattle or is_non_milking) else row.weekly_ecm
            state_rows.append(
                (
                    uuids[row.gov_id],
                    row.farm_tag,
                    "EXITED" if all_cattle else "ACTIVE",
                    (row.group_name or "EXITED") if all_cattle else row.group_name,
                    parsed.report_date if daily_milk is not None else None,
                    daily_milk,
                    weekly_ecm,
                    target_source_system if (daily_milk is not None or weekly_ecm is not None) else None,
                    Json(freshness),
                    row.marked_for_exit,
                    False,
                    None,
                )
            )
            event_rows.append(
                (
                    uuids[row.gov_id],
                    target_event_category,
                    event_at,
                    target_source_system,
                    ingestion_id,
                    None if is_non_milking else row.last_daily_milk,
                    Json(row.model_dump()),
                )
            )

        if all_cattle:
            execute_values(
                cur,
                """
                INSERT INTO cattle_master_state (
                    animal_uuid, farm_tag, herd_status, current_group,
                    last_milk_date, last_daily_yield, weekly_ecm, last_milk_source,
                    data_freshness, marked_for_exit, needs_review, review_reason
                ) VALUES %s
                ON CONFLICT (animal_uuid) DO NOTHING
                """,
                state_rows,
            )
        else:
            execute_values(
                cur,
                """
                INSERT INTO cattle_master_state (
                    animal_uuid, farm_tag, herd_status, current_group,
                    last_milk_date, last_daily_yield, weekly_ecm, last_milk_source,
                    data_freshness, marked_for_exit, needs_review, review_reason
                ) VALUES %s
                ON CONFLICT (animal_uuid) DO UPDATE SET
                    farm_tag = EXCLUDED.farm_tag,
                    herd_status = EXCLUDED.herd_status,
                    current_group = COALESCE(EXCLUDED.current_group, cattle_master_state.current_group),
                    last_milk_date = EXCLUDED.last_milk_date,
                    last_daily_yield = EXCLUDED.last_daily_yield,
                    weekly_ecm = EXCLUDED.weekly_ecm,
                    last_milk_source = EXCLUDED.last_milk_source,
                    data_freshness = EXCLUDED.data_freshness,
                    marked_for_exit = EXCLUDED.marked_for_exit,
                    needs_review = CASE
                        WHEN cattle_master_state.review_reason = 'marked_for_exit' THEN FALSE
                        ELSE cattle_master_state.needs_review
                    END,
                    review_reason = CASE
                        WHEN cattle_master_state.review_reason = 'marked_for_exit' THEN NULL
                        ELSE cattle_master_state.review_reason
                    END,
                    updated_at = NOW()
                """,
                state_rows,
            )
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

        # Reconcile stale ACTIVE rows ONLY on active daily census (never on noa_herd_all)
        if not all_cattle:
            cur.execute(
                "SELECT MAX(event_date::date) FROM events_ledger WHERE event_category = %s",
                (EVENT_CATEGORY,),
            )
            latest_snapshot_date = cur.fetchone()[0]
            if latest_snapshot_date is None or parsed.report_date >= latest_snapshot_date:
                active_uuids = [str(uid) for uid in uuids.values()]
                cur.execute(
                    """
                    UPDATE animals
                    SET herd_status = 'EXITED',
                        current_group = 'EXITED',
                        updated_at = NOW()
                    WHERE herd_status = 'ACTIVE'
                      AND NOT (animal_uuid = ANY(%s::uuid[]))
                    """,
                    (active_uuids,),
                )
                cur.execute(
                    """
                    UPDATE cattle_master_state
                    SET herd_status = 'EXITED',
                        current_group = 'EXITED',
                        marked_for_exit = FALSE,
                        updated_at = NOW()
                    WHERE herd_status = 'ACTIVE'
                      AND NOT (animal_uuid = ANY(%s::uuid[]))
                    """,
                    (active_uuids,),
                )
        coverage = {
            "farm_id": FARM_ID,
            "mode": target_file_type,
            "accepted": len(parsed.rows),
            "rejected": len(parsed.rejected),
            "marked_for_exit": sum(1 for row in parsed.rows if row.marked_for_exit),
            "rejected_rows": parsed.rejected[:20],
        }
        cur.execute(
            """
            UPDATE ingestions_log
            SET status = 'VERIFIED', records_processed = %s, coverage_report = %s
            WHERE ingestion_id = %s
            """,
            (len(parsed.rows), Json(coverage), ingestion_id),
        )
        conn.commit()
        if all_cattle:
            _mark_bootstrap_done(path.name, len(parsed.rows))
        return {
            "file": path.name,
            "status": "VERIFIED",
            "file_type": target_file_type,
            "sha256": parsed.file_hash,
            "rows": len(parsed.rows),
            "rejected": len(parsed.rejected),
            "report_date": parsed.report_date.isoformat(),
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingest NOA herd workbooks for farm 0320013")
    parser.add_argument("paths", nargs="*", help="xlsx files; default is the received noa_herd inbox")
    parser.add_argument("--parse-only", action="store_true", help="validate the workbook and do not write to the database")
    args = parser.parse_args(argv)
    paths = [Path(item) for item in args.paths] if args.paths else sorted(RECEIVED_DIR.glob("noa_herd_*.xlsx"))
    if not paths:
        print(f"[NOA_HERD] no workbooks in {RECEIVED_DIR}")
        return 0

    exit_code = 0
    for path in paths:
        if args.parse_only:
            parsed = parse_noa_herd_xlsx(path)
            print(
                f"[PARSE] {path.name} date={parsed.report_date.isoformat()} "
                f"rows={len(parsed.rows)} rejected={len(parsed.rejected)} sha256={parsed.file_hash[:12]}"
            )
            continue
        try:
            result = ingest_workbook(path)
        except Exception as exc:
            print(f"[FAILED] {path.name}: {exc}")
            exit_code = 1
            continue
        print(
            f"[{result['status']}] {result['file']} rows={result['rows']} sha256={result['sha256'][:12]}"
        )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
