"""BakAI-II Native Treatments & Injections API (Neon PostgreSQL Single Source of Truth).

Replaces Base44 entities/functions for the Treatments app and provides the desktop
management screen APIs replacing the legacy Excel workbook.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from psycopg2.extras import RealDictCursor
from pydantic import BaseModel

from backend.auth import require_farm_access

logger = logging.getLogger("bakai.treatments")

_SEED_DIR = Path(__file__).resolve().parent.parent / "ingestion" / "seed_data"


def _norm_drug_seed_key(s: str) -> str:
    txt = re.sub(r"\([^)]*\)", "", str(s or "")).lower()
    txt = re.sub(r"[\s-]*\d+(?:\.\d+)?\s*(?:cc|ml|l)\b", "", txt)
    return re.sub(r"[^a-z0-9\u0590-\u05ff]+", "", txt).strip()


def _load_seed_fallbacks() -> tuple[dict[str, str], dict[str, str], dict[str, dict[str, Any]], dict[str, str]]:
    img_exact: dict[str, str] = {}
    img_norm: dict[str, str] = {}
    def_exact: dict[str, dict[str, Any]] = {}
    meth_icons: dict[str, str] = {}
    try:
        p = _SEED_DIR / "drug_images_resolved.json"
        if p.exists():
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if k and v:
                        img_exact[str(k).strip().upper()] = str(v).strip()
                        nk = _norm_drug_seed_key(k)
                        if nk and nk not in img_norm:
                            img_norm[nk] = str(v).strip()
    except Exception:
        pass
    try:
        p2 = _SEED_DIR / "catalog_extras.json"
        if p2.exists():
            raw2 = json.loads(p2.read_text(encoding="utf-8-sig"))
            for ex in (raw2.get("drugs") if isinstance(raw2, dict) else []) or []:
                nm = str(ex.get("name") or "").strip()
                if nm and (ex.get("method") or ex.get("dose") or ex.get("default_injections")):
                    def_exact[nm.upper()] = ex
    except Exception:
        pass
    try:
        p3 = _SEED_DIR / "method_images_resolved.json"
        if p3.exists():
            raw3 = json.loads(p3.read_text(encoding="utf-8"))
            if isinstance(raw3, dict):
                for k, v in raw3.items():
                    if k and v:
                        meth_icons[str(k).strip()] = str(v).strip()
    except Exception:
        pass
    return img_exact, img_norm, def_exact, meth_icons


_DRUG_IMG_EXACT, _DRUG_IMG_NORM, _DRUG_DEF_EXACT, _METHOD_ICON_FALLBACK = _load_seed_fallbacks()

try:
    IL_TZ = ZoneInfo("Asia/Jerusalem")
except Exception:
    IL_TZ = dt.timezone(dt.timedelta(hours=2))

router = APIRouter(prefix="/api/farms/{farm_id}/treatments", tags=["treatments"])

_TREAT_CACHE: dict[tuple[str, str], tuple[float, Any]] = {}
_TREAT_LOCK = threading.Lock()


def _treat_cache_set_locked(key: tuple[str, str], val: Any, now_m: float | None = None) -> None:
    ts = now_m if now_m is not None else time.monotonic()
    expired = [k for k, v in _TREAT_CACHE.items() if (ts - v[0]) >= 300.0]
    for k in expired:
        _TREAT_CACHE.pop(k, None)
    while len(_TREAT_CACHE) >= 32:
        oldest_k = min(_TREAT_CACHE.items(), key=lambda kv: kv[1][0])[0]
        _TREAT_CACHE.pop(oldest_k, None)
    _TREAT_CACHE[key] = (ts, val)


def _invalidate_treat_cache(farm_id: str, include_catalogs: bool = False) -> None:
    with _TREAT_LOCK:
        for k in [k for k in _TREAT_CACHE if k[0] == farm_id]:
            if include_catalogs or not str(k[1]).startswith("cat:"):
                _TREAT_CACHE.pop(k, None)

ALLOWED_TASK_FIELDS = {
    "injection_date",
    "section",
    "cow_number",
    "drug",
    "treatment_type",
    "dose",
    "times_per_day",
    "start_date",
    "end_date",
    "done",
    "done_at",
    "done_by",
    "source",
    "reason",
    "reason_noa_code",
    "reason_noa_name",
    "reason_leg",
    "reason_note",
    "pregnant_warning",
    "pregnant_days",
    "pregnant_warning_text",
    "milk_discard_required",
    "milk_discard_until",
    "milk_ok_date",
    "meat_discard_days",
    "meat_ok_date",
    "image_url",
    "method_image_url",
    "protocol_name",
    "protocol_steps",
    "notes",
}

DATE_FIELDS = {
    "injection_date",
    "start_date",
    "end_date",
    "milk_discard_until",
    "milk_ok_date",
    "meat_ok_date",
}


def _today_il() -> dt.date:
    return dt.datetime.now(IL_TZ).date()


def _d10(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, (dt.date, dt.datetime)):
        return v.strftime("%Y-%m-%d")
    s = str(v).strip()
    return s[:10] if len(s) >= 10 else (s or None)


def _iso(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, dt.datetime):
        return v.isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    return str(v)


def _bump_version(cur, farm_id: str) -> int:
    _invalidate_treat_cache(farm_id, include_catalogs=False)
    cur.execute(
        """
        INSERT INTO app_state_versions (farm_id, app_key, version, updated_at)
        VALUES (%s, 'treatments', 1, NOW())
        ON CONFLICT (farm_id, app_key) DO UPDATE SET
            version = app_state_versions.version + 1,
            updated_at = NOW()
        RETURNING version
        """,
        (farm_id,),
    )
    row = cur.fetchone()
    return int(row["version"]) if row else 1


def _serialize_task(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    out["id"] = str(out["id"])
    if out.get("done_by_code_id"):
        out["done_by_code_id"] = str(out["done_by_code_id"])
    if out.get("protocol_id"):
        out["protocol_id"] = str(out["protocol_id"])
    for df in DATE_FIELDS:
        out[df] = _d10(out.get(df))
    for tf in ("done_at", "created_at", "updated_at"):
        out[tf] = _iso(out.get(tf))
    out["created_date"] = out.get("created_at")
    return out


def _serialize_drug(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    out["id"] = str(out["drug_id"])
    out["drug_id"] = str(out["drug_id"])
    out["updated_at"] = _iso(out.get("updated_at"))
    out["created_at"] = _iso(out.get("created_at"))
    sf = out.get("source_flags")
    if isinstance(sf, str):
        try:
            sf = json.loads(sf)
        except Exception:
            sf = {}
    if not isinstance(sf, dict):
        sf = {}

    name_str = str(out.get("name") or "").strip()
    if not str(out.get("info_url") or "").strip() and name_str:
        out["info_url"] = (
            _DRUG_IMG_EXACT.get(name_str.upper())
            or _DRUG_IMG_NORM.get(_norm_drug_seed_key(name_str))
            or str(sf.get("image_url") or "").strip()
            or None
        )

    fb = _DRUG_DEF_EXACT.get(name_str.upper()) if name_str else None
    if fb:
        if not str(out.get("method") or "").strip() and fb.get("method"):
            out["method"] = str(fb["method"]).strip()
        if not str(out.get("dose") or "").strip() and fb.get("dose"):
            out["dose"] = str(fb["dose"]).strip()
        if not str(out.get("default_injections") or "").strip() and fb.get("default_injections") not in (None, ""):
            out["default_injections"] = str(fb["default_injections"]).strip()
        if not str(out.get("per_day") or "").strip() and fb.get("per_day") not in (None, ""):
            out["per_day"] = str(fb["per_day"]).strip()

    has_defaults = bool(
        str(out.get("method") or "").strip()
        or str(out.get("dose") or "").strip()
        or str(out.get("default_injections") or "").strip()
    )
    if "in_picker" in sf:
        out["in_picker"] = bool(sf["in_picker"])
    else:
        out["in_picker"] = bool(
            sf.get("from_excel")
            or sf.get("from_manage")
            or has_defaults
            or str(out.get("info_url") or "").strip()
        )

    out["milk_discard_days"] = (
        str(out["milk_discard_days"]) if out.get("milk_discard_days") is not None else ""
    )
    out["meat_discard_display"] = (
        str(out["meat_discard_days"]) if out.get("meat_discard_days") is not None else "לא ידוע"
    )
    return out


def _finalize_drug_catalog(drugs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if drugs and not any(d.get("in_picker") for d in drugs):
        for d in drugs:
            d["in_picker"] = True
    return drugs


def _serialize_method(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    out["id"] = str(out["method_id"])
    out["method_id"] = str(out["method_id"])
    out["updated_at"] = _iso(out.get("updated_at"))
    if not str(out.get("icon_url") or "").strip():
        nm = str(out.get("name") or "").strip()
        if nm in _METHOD_ICON_FALLBACK:
            out["icon_url"] = _METHOD_ICON_FALLBACK[nm]
    return out


def _get_cow_pregnancy_status(cur, cow_number: str) -> bool:
    cur.execute(
        """
        SELECT COALESCE(NULLIF(e.payload->>'days_pregnant', '')::int, 0) AS dp
        FROM events_ledger e
        JOIN animals a ON a.animal_uuid = e.animal_uuid
        WHERE a.farm_tag = %s
          AND e.event_category = 'HERD_SNAPSHOT'
        ORDER BY e.event_date DESC
        LIMIT 1
        """,
        (str(cow_number).strip(),),
    )
    r = cur.fetchone()
    return bool(r and float(r["dp"] or 0) > 0)


def _is_drug_forbidden_pregnant(cur, farm_id: str, drug_label: str) -> bool:
    cur.execute(
        """
        SELECT allowed_pregnant
        FROM drug_catalog
        WHERE farm_id = %s
          AND (UPPER(name) = UPPER(%s) OR UPPER(%s) LIKE UPPER(name) || '-%%')
        ORDER BY LENGTH(name) DESC
        LIMIT 1
        """,
        (farm_id, drug_label, drug_label),
    )
    r = cur.fetchone()
    if not r or not r.get("allowed_pregnant"):
        return False
    return str(r["allowed_pregnant"]).strip().startswith("לא")


def _write_through_event_ledger(
    cur,
    task: dict[str, Any],
    done: bool,
    actor_label: str,
) -> None:
    """Record or revert an executed treatment in Neon events_ledger immediately."""
    task_id_str = str(task["id"])
    cow = str(task.get("cow_number") or "").strip()
    if not cow:
        return
    cur.execute(
        """
        SELECT animal_uuid
        FROM animals
        WHERE farm_tag = %s
        ORDER BY updated_at DESC NULLS LAST, created_at DESC NULLS LAST
        LIMIT 1
        """,
        (cow,),
    )
    arow = cur.fetchone()
    if not arow:
        return
    animal_uuid = arow["animal_uuid"]
    ev_date = task.get("done_at") or dt.datetime.now(IL_TZ)
    inj_date = _d10(task.get("injection_date")) or _today_il().isoformat()

    cur.execute(
        """
        SELECT event_id, payload
        FROM events_ledger
        WHERE animal_uuid = %s
          AND source_system = 'BAKAI2_APP_TREATMENTS'
          AND payload->>'task_id' = %s
        LIMIT 1
        """,
        (animal_uuid, task_id_str),
    )
    existing = cur.fetchone()

    diag_label = task.get("reason_noa_name") or task.get("reason") or "טיפול"
    method_label = task.get("treatment_type") or "הזרקה"
    drug_label = task.get("drug") or ""
    payload = {
        "task_id": task_id_str,
        "event_type": "אבחנות וטיפולים",
        "executed": bool(done),
        "executed_by": actor_label,
        "reverted": not bool(done),
        "reverted_at": None if done else dt.datetime.now(IL_TZ).isoformat(),
        "reverted_by": None if done else actor_label,
        "fields": {
            "זיהוי בן בקר": cow,
            "תאריך אירוע": f"{inj_date} 00:00:00",
            "סוג ארוע": "אבחנות וטיפולים",
            "אבחנה": diag_label,
            "טיפול": method_label,
            "תרופה": drug_label,
            "מינון": task.get("dose") or "",
            "הערות": f"בקאי-2 ({actor_label})" + (f" · {task['reason_note']}" if task.get("reason_note") else ""),
        },
    }

    if existing:
        cur.execute(
            """
            UPDATE events_ledger
            SET event_date = %s,
                payload = %s::jsonb
            WHERE event_id = %s
            """,
            (ev_date, json.dumps(payload, ensure_ascii=False), existing["event_id"]),
        )
    elif done:
        cur.execute(
            """
            INSERT INTO events_ledger (
                event_id, animal_uuid, event_category, event_date, source_system, payload
            )
            VALUES (gen_random_uuid(), %s, 'DIAG_TREAT', %s, 'BAKAI2_APP_TREATMENTS', %s::jsonb)
            """,
            (animal_uuid, ev_date, json.dumps(payload, ensure_ascii=False)),
        )


_OUTBOX_NOTES_READY: set[str] = set()


def ensure_treatment_outbox_schema(cur, farm_id: str) -> None:
    """Idempotently add notes column on noa_treatment_outbox once per farm."""
    if farm_id in _OUTBOX_NOTES_READY:
        return
    cur.execute("ALTER TABLE noa_treatment_outbox ADD COLUMN IF NOT EXISTS notes TEXT;")
    _OUTBOX_NOTES_READY.add(farm_id)


def build_treatment_queue_line(
    cow_number: str,
    treatment_date: str | dt.date | None,
    diag_code: int | str | None,
    noa_treat_code: int | str | None,
    noa_drug_code: str | None,
    verb: str | None = None,
    dose: str | None = None,
    repeat_days: int | None = 1,
    notes: str | None = None,
) -> str | None:
    """Build deterministic NOA treatment queue line with cp1255 hex remark."""
    if not noa_drug_code or not noa_treat_code:
        return None
    tdate = _d10(treatment_date)
    if not tdate:
        return None
    try:
        ddmmyy = dt.date.fromisoformat(tdate).strftime("%d%m%y")
    except ValueError:
        return None
    d_code = int(diag_code) if str(diag_code or "").isdigit() else 999
    n_days = max(1, int(repeat_days or 1))
    dose_txt = str(dose or "").strip()
    tail = "חזרה אחת" if n_days == 1 else f"{n_days} חזרות"
    v_txt = str(verb or "").strip() or "הזרקה"
    body = f"{v_txt} {dose_txt}" if dose_txt and v_txt not in dose_txt else (dose_txt or v_txt)
    remark = f"{body}, {tail}"
    note_txt = " ".join(str(notes or "").split())[:120]
    if note_txt:
        remark = f"{remark} | {note_txt}"
    hx = remark.encode("cp1255", "replace").hex().upper()
    return f"{str(cow_number or '').strip()};{ddmmyy};{d_code}@{noa_treat_code}@{noa_drug_code};hx:{hx}"


def _enqueue_noa_outbox(cur, farm_id: str, task: dict[str, Any]) -> None:
    """Queue app-born manual treatments into noa_treatment_outbox with strict validation."""
    ensure_treatment_outbox_schema(cur, farm_id)
    if str(task.get("section") or "") != "treatment":
        return
    if str(task.get("source") or "") not in ("manual", "vet", "calf"):
        return
    cow = str(task.get("cow_number") or "").strip()
    inj_d = _d10(task.get("injection_date"))
    start_d = _d10(task.get("start_date"))
    tdate = start_d or inj_d
    drug = str(task.get("drug") or "").strip()
    if not cow or not tdate or not drug:
        return

    # Multi-day courses must be entered in NOA ONLY once, on the first day of treatment (start_date).
    if inj_d and start_d and inj_d > start_d:
        cur.execute(
            """
            SELECT 1 FROM noa_treatment_outbox
            WHERE farm_id = %s AND cow_number = %s AND treatment_date = %s::date
              AND UPPER(app_drug) = UPPER(%s)
            LIMIT 1
            """,
            (farm_id, cow, tdate, drug),
        )
        if cur.fetchone():
            return

    # 1) Lookup drug against drug_catalog & explicit drug_code_map (letter-only key like drug_code_lookup.py)
    cur.execute(
        """
        SELECT noa_code, noa_name, method
        FROM drug_catalog
        WHERE farm_id = %s
          AND (UPPER(name) = UPPER(%s) OR UPPER(%s) LIKE UPPER(name) || '-%%')
        ORDER BY LENGTH(name) DESC
        LIMIT 1
        """,
        (farm_id, drug, drug),
    )
    drow = cur.fetchone()
    noa_drug_code = str(drow["noa_code"]).strip() if drow and drow.get("noa_code") is not None else None
    noa_drug_name = drow.get("noa_name") if drow else None
    confidence = "high" if noa_drug_code else None

    alpha_key = re.sub(r"[^A-Za-z]", "", drug).upper()
    if alpha_key:
        cur.execute("SELECT app_drug, noa_code, noa_name, confidence FROM drug_code_map WHERE farm_id = %s", (farm_id,))
        best = None
        for m in cur.fetchall():
            mkey = re.sub(r"[^A-Za-z]", "", m["app_drug"] or "").upper()
            if not mkey:
                continue
            if mkey == alpha_key:
                best = m
                break
            if alpha_key.startswith(mkey) or mkey.startswith(alpha_key):
                if not best or len(mkey) > len(re.sub(r"[^A-Za-z]", "", best["app_drug"] or "")):
                    best = m
        if best and best.get("noa_code") is not None:
            mapped_code = str(best["noa_code"]).strip()
            if mapped_code != "0" or not noa_drug_code:
                noa_drug_code = mapped_code
                noa_drug_name = best.get("noa_name") or noa_drug_name
                confidence = best.get("confidence") or "high"

    # Skip D_SKIP (DOCTOR = 0, doctor/inseminator summons, not a medicine)
    if noa_drug_code == "0" and ("DOCTOR" in drug.upper() or "DOCTOR" in str(noa_drug_name or "").upper()):
        cur.execute(
            """
            INSERT INTO noa_treatment_outbox (
                farm_id, task_id, cow_number, treatment_date, app_drug,
                noa_drug_code, noa_drug_name, status, error_message
            )
            VALUES (%s, %s, %s, %s, %s, '0', %s, 'skipped', 'DOCTOR (קוד 0) — אינו תרופה')
            ON CONFLICT (farm_id, cow_number, treatment_date, app_drug) DO UPDATE SET
                status = 'skipped',
                error_message = 'DOCTOR (קוד 0) — אינו תרופה',
                updated_at = NOW()
            """,
            (farm_id, task["id"], cow, tdate, drug, noa_drug_name or "DOCTOR"),
        )
        return

    # 2) Resolve method strictly (do NOT blindly guess 591 if method is unknown)
    method = str(task.get("treatment_type") or (drow.get("method") if drow else "") or "").strip()
    cur.execute(
        "SELECT noa_treatment_code, verb FROM method_catalog WHERE farm_id = %s AND name = %s LIMIT 1",
        (farm_id, method),
    )
    mrow = cur.fetchone()
    noa_treat_code = int(mrow["noa_treatment_code"]) if mrow and str(mrow.get("noa_treatment_code") or "").isdigit() else None
    verb = (mrow.get("verb") if mrow else None) or ""

    diag_code = task.get("reason_noa_code") or 999
    diag_name = task.get("reason_noa_name") or task.get("reason") or "כללי"

    try:
        ddmmyy = dt.date.fromisoformat(tdate).strftime("%d%m%y")
    except ValueError:
        return

    review_issues = []
    if not noa_drug_code:
        review_issues.append("חסר קוד תרופה 877 (DrugCodeMap)")
    elif confidence in ("low", "medium"):
        review_issues.append(f"מיפוי {confidence} דורש אימות")
    if not noa_treat_code:
        review_issues.append(f"שיטת מתן '{method or 'ריקה'}' ללא קוד 910")

    start_d = _d10(task.get("start_date")) or tdate
    end_d = _d10(task.get("end_date")) or tdate
    try:
        n_days = max(1, (dt.date.fromisoformat(end_d) - dt.date.fromisoformat(start_d)).days + 1)
    except ValueError:
        n_days = 1

    note_val = " ".join(str(task.get("reason_note") or task.get("notes") or "").split()) or None
    status = "needs_review" if review_issues else "pending"
    queue_line = build_treatment_queue_line(
        cow_number=cow,
        treatment_date=tdate,
        diag_code=diag_code,
        noa_treat_code=noa_treat_code,
        noa_drug_code=noa_drug_code,
        verb=verb,
        dose=task.get("dose"),
        repeat_days=n_days,
        notes=note_val,
    )

    cur.execute(
        """
        INSERT INTO noa_treatment_outbox (
            farm_id, task_id, cow_number, treatment_date, app_drug,
            noa_drug_code, noa_drug_name, noa_diag_code, noa_diag_name,
            noa_treat_code, verb, dose, times_per_day, repeat_days, notes, queue_line, status, error_message
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (farm_id, cow_number, treatment_date, app_drug) DO UPDATE SET
            task_id = EXCLUDED.task_id,
            noa_drug_code = COALESCE(EXCLUDED.noa_drug_code, noa_treatment_outbox.noa_drug_code),
            noa_drug_name = COALESCE(EXCLUDED.noa_drug_name, noa_treatment_outbox.noa_drug_name),
            noa_diag_code = CASE
                WHEN COALESCE(noa_treatment_outbox.noa_diag_code, 999) <> 999 AND COALESCE(EXCLUDED.noa_diag_code, 999) = 999
                THEN noa_treatment_outbox.noa_diag_code
                ELSE EXCLUDED.noa_diag_code
            END,
            noa_diag_name = CASE
                WHEN COALESCE(noa_treatment_outbox.noa_diag_code, 999) <> 999 AND COALESCE(EXCLUDED.noa_diag_code, 999) = 999
                THEN noa_treatment_outbox.noa_diag_name
                ELSE EXCLUDED.noa_diag_name
            END,
            noa_treat_code = EXCLUDED.noa_treat_code,
            verb = EXCLUDED.verb,
            dose = EXCLUDED.dose,
            times_per_day = EXCLUDED.times_per_day,
            repeat_days = EXCLUDED.repeat_days,
            notes = COALESCE(NULLIF(noa_treatment_outbox.notes, ''), EXCLUDED.notes),
            queue_line = CASE
                WHEN noa_treatment_outbox.status IN ('sent', 'verified', 'skipped')
                THEN noa_treatment_outbox.queue_line
                ELSE COALESCE(EXCLUDED.queue_line, noa_treatment_outbox.queue_line)
            END,
            status = CASE
                WHEN noa_treatment_outbox.status IN ('sent', 'verified', 'skipped')
                THEN noa_treatment_outbox.status
                ELSE EXCLUDED.status
            END,
            error_message = CASE
                WHEN noa_treatment_outbox.status IN ('sent', 'verified', 'skipped')
                THEN noa_treatment_outbox.error_message
                ELSE EXCLUDED.error_message
            END,
            updated_at = NOW()
        """,
        (
            farm_id,
            task["id"],
            cow,
            tdate,
            drug,
            noa_drug_code,
            noa_drug_name,
            diag_code,
            diag_name,
            noa_treat_code,
            verb or None,
            task.get("dose"),
            task.get("times_per_day") or "1",
            n_days,
            note_val,
            queue_line,
            status,
            "; ".join(review_issues) if review_issues else None,
        ),
    )


def _match_filter(row: dict[str, Any], query: dict[str, Any] | None) -> bool:
    if not query:
        return True
    for k, cond in query.items():
        if k in ("farm_id", "$or", "$and"):
            continue
        val = row.get(k)
        if k in DATE_FIELDS and val is not None:
            val = _d10(val)
        if isinstance(cond, dict):
            for op, target in cond.items():
                if k in DATE_FIELDS and isinstance(target, str):
                    target = _d10(target)
                if op == "$gte":
                    if val is None or str(val) < str(target):
                        return False
                elif op == "$lte":
                    if val is None or str(val) > str(target):
                        return False
                elif op == "$gt":
                    if val is None or str(val) <= str(target):
                        return False
                elif op == "$lt":
                    if val is None or str(val) >= str(target):
                        return False
                elif op == "$in":
                    tlist = [_d10(x) if k in DATE_FIELDS else x for x in (target or [])]
                    if val not in tlist:
                        return False
                elif op == "$ne":
                    if val == target:
                        return False
        else:
            if k in DATE_FIELDS and isinstance(cond, str):
                cond = _d10(cond)
            if val != cond:
                return False
    return True


def _apply_sort(rows: list[dict[str, Any]], sort: str | None) -> list[dict[str, Any]]:
    if not sort:
        return rows
    desc = sort.startswith("-")
    field = sort[1:] if desc else sort
    if field == "created_date":
        field = "created_at"
    return sorted(rows, key=lambda r: (r.get(field) is None, str(r.get(field) or "")), reverse=desc)


class FarmDataReq(BaseModel):
    action: str
    entity: str
    id: str | None = None
    ids: list[str] | None = None
    query: dict[str, Any] | None = None
    data: Any = None
    updates: list[dict[str, Any]] | None = None
    sort: str | None = None
    limit: int | None = 500
    skip: int | None = 0
    field: str | None = None
    operation: str | None = None


class DrugUpsertReq(BaseModel):
    name: str
    noa_code: str | None = None
    noa_name: str | None = None
    noa_group: str | None = None
    dose: str | None = None
    default_injections: str | None = None
    per_day: str | None = None
    milk_discard_days: int | None = None
    meat_discard_days: int | None = None
    allowed_pregnant: str | None = None
    method: str | None = None
    info_url: str | None = None
    description: str | None = None


class SyncEnrollReq(BaseModel):
    protocol_type: str = "sync"
    cow_number: str
    start_date: str
    group_num: str | None = None
    note: str | None = None


@router.get("/state-version")
def get_state_version(farm_id: str, request: Request):
    user = require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    from backend.main import get_db_conn

    conn = get_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT version, updated_at FROM app_state_versions WHERE farm_id = %s AND app_key = 'treatments'",
                (farm_id,),
            )
            ver = cur.fetchone()
            cur.execute("SELECT synced_at FROM treatment_sync_meta WHERE farm_id = %s", (farm_id,))
            sm = cur.fetchone()
        return {
            "version": int(ver["version"]) if ver else 1,
            "updated_at": _iso(ver["updated_at"]) if ver else None,
            "synced_at": _iso(sm["synced_at"]) if sm else None,
            "user": {
                "code_id": user.get("code_id"),
                "label": user.get("label"),
                "role": user.get("role"),
                "farm_id": user.get("farm_id") or farm_id,
                "can_edit": user.get("role") in ("super_admin", "farm_admin", "farm_worker"),
                "can_delete": user.get("role") in ("super_admin", "farm_admin"),
                "is_admin": user.get("role") in ("super_admin", "farm_admin"),
            },
        }
    finally:
        conn.close()


@router.get("/home-bootstrap")
def get_home_bootstrap(farm_id: str, request: Request, date: str | None = None):
    """Single fast cached endpoint returning all daily home screen data + catalogs in 1 HTTP call."""
    user = require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    target_date = _d10(date) or _today_il().isoformat()
    today_dt = _today_il()
    tomorrow_dt = today_dt + dt.timedelta(days=1)

    with _TREAT_LOCK:
        cached_hit = _TREAT_CACHE.get((farm_id, f"boot:{target_date}"))
        if cached_hit and (time.monotonic() - cached_hit[0]) < 15.0:
            res = dict(cached_hit[1])
            res["user_role"] = user.get("role")
            return res

    from backend.main import get_db_conn

    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT version, updated_at FROM app_state_versions WHERE farm_id = %s AND app_key = 'treatments'",
            (farm_id,),
        )
        ver_row = cur.fetchone()
        ver_num = int(ver_row["version"]) if ver_row else 1

        td = dt.date.fromisoformat(target_date)
        raw_from = (td - dt.timedelta(days=30)).isoformat()
        disc_from = (td - dt.timedelta(days=45)).isoformat()
        up_to = (td + dt.timedelta(days=7)).isoformat()

        cur.execute(
            """
            SELECT * FROM treatment_tasks
            WHERE farm_id = %s AND is_deleted = FALSE
              AND (
                  (injection_date BETWEEN %s::date AND %s::date)
                  OR (section = 'treatment' AND milk_discard_required = TRUE AND injection_date >= %s::date)
                  OR (section IN ('treatment', 'sync') AND injection_date > %s::date AND injection_date <= %s::date)
                  OR (pregnant_warning = TRUE AND injection_date IN (%s::date, %s::date))
              )
            ORDER BY injection_date DESC, cow_number;
            """,
            (
                farm_id,
                raw_from,
                target_date,
                disc_from,
                target_date,
                up_to,
                today_dt.isoformat(),
                tomorrow_dt.isoformat(),
            ),
        )
        all_rows = [_serialize_task(r) for r in cur.fetchall()]
        raw = [r for r in all_rows if r.get("injection_date") and raw_from <= r["injection_date"] <= target_date]
        discard_source = [
            r for r in all_rows
            if r.get("section") == "treatment" and r.get("milk_discard_required") is True
            and (r.get("injection_date") or "") >= disc_from
        ]
        upcoming = sorted(
            [
                r for r in all_rows
                if r.get("section") in ("treatment", "sync")
                and target_date < (r.get("injection_date") or "") <= up_to
            ],
            key=lambda x: x.get("injection_date") or "",
        )[:40]
        warn_tasks = [
            r for r in all_rows
            if r.get("pregnant_warning") is True
            and r.get("injection_date") in (today_dt.isoformat(), tomorrow_dt.isoformat())
        ]

        now_m = time.monotonic()
        with _TREAT_LOCK:
            cat_drugs = _TREAT_CACHE.get((farm_id, "cat:DrugCatalog"))
            cat_methods = _TREAT_CACHE.get((farm_id, "cat:MethodCatalog"))
            cat_cows = _TREAT_CACHE.get((farm_id, "cat:AllowedCow"))

        if cat_drugs and (now_m - cat_drugs[0]) < 300.0:
            drugs = cat_drugs[1]
        else:
            cur.execute("SELECT * FROM drug_catalog WHERE farm_id = %s AND is_active = TRUE ORDER BY name", (farm_id,))
            drugs = _finalize_drug_catalog([_serialize_drug(r) for r in cur.fetchall()])
            with _TREAT_LOCK:
                _treat_cache_set_locked((farm_id, "cat:DrugCatalog"), drugs, now_m)

        if cat_methods and (now_m - cat_methods[0]) < 300.0:
            methods = cat_methods[1]
        else:
            cur.execute("SELECT * FROM method_catalog WHERE farm_id = %s AND is_active = TRUE ORDER BY name", (farm_id,))
            methods = [_serialize_method(r) for r in cur.fetchall()]
            with _TREAT_LOCK:
                _treat_cache_set_locked((farm_id, "cat:MethodCatalog"), methods, now_m)

        if cat_cows and (now_m - cat_cows[0]) < 120.0:
            cows_list = cat_cows[1]
        else:
            cur.execute(
                """
                WITH latest_snap AS (
                    SELECT DISTINCT ON (animal_uuid)
                        animal_uuid,
                        NULLIF(payload->>'lactation', '')::int AS lactation,
                        NULLIF(payload->>'days_in_milk', '')::int AS days_in_milk,
                        NULLIF(payload->>'days_pregnant', '')::int AS days_pregnant
                    FROM events_ledger
                    WHERE event_category = 'HERD_SNAPSHOT'
                    ORDER BY animal_uuid, event_date DESC
                )
                SELECT
                    c.farm_tag AS cow_number,
                    COALESCE(c.current_group, '') AS group_name,
                    COALESCE(ls.days_in_milk, 0) AS days_in_milk,
                    COALESCE(ls.lactation, 0) AS lactation,
                    COALESCE(ls.days_pregnant, 0) AS days_pregnant,
                    COALESCE(c.last_daily_yield, 0) AS last_daily_yield
                FROM cattle_master_state c
                LEFT JOIN latest_snap ls ON ls.animal_uuid = c.animal_uuid
                WHERE c.herd_status = 'ACTIVE'
                  AND NULLIF(TRIM(c.farm_tag), '') IS NOT NULL
                ORDER BY c.farm_tag
                """
            )
            cows_list = []
            for r in cur.fetchall():
                grp = str(r["group_name"] or "")
                lact = int(r["lactation"] or 0)
                milk = float(r["last_daily_yield"] or 0)
                is_non_milk = any(tok in grp for tok in ("יבש", "יונק", "עגלות", "פיטום", "עגלים"))
                is_milking = (milk > 0 or (lact > 0 and not is_non_milk)) and not is_non_milk
                cows_list.append({
                    "id": r["cow_number"],
                    "farm_id": farm_id,
                    "cow_number": r["cow_number"],
                    "group_name": grp,
                    "is_milking": is_milking,
                    "days_in_milk": int(r["days_in_milk"] or 0),
                    "lactation": lact,
                    "days_pregnant": int(r["days_pregnant"] or 0),
                })
            with _TREAT_LOCK:
                _treat_cache_set_locked((farm_id, "cat:AllowedCow"), cows_list, now_m)

        milking_map = {}
        for row in cows_list:
            cow = str(row.get("cow_number") or "").strip()
            if not cow:
                continue
            if row.get("is_milking") is True:
                milking_map[cow] = True
            elif row.get("is_milking") is False and milking_map.get(cow) is not True:
                milking_map[cow] = False

        payload = {
            "farm_id": farm_id,
            "date": target_date,
            "version": ver_num,
            "raw": raw,
            "discard_source": discard_source,
            "upcoming": upcoming,
            "warn_tasks": warn_tasks,
            "drug_catalog": drugs,
            "method_catalog": methods,
            "milking_map": milking_map,
        }
        with _TREAT_LOCK:
            _treat_cache_set_locked((farm_id, f"boot:{target_date}"), payload)
        return payload
    finally:
        conn.close()


@router.post("/farm-data")
def handle_farm_data(farm_id: str, body: FarmDataReq, request: Request):
    action = body.action
    entity = body.entity
    is_read = action in ("list", "filter", "get", "count", "aggregate")
    is_delete = action in ("delete", "deleteMany")

    if is_read:
        user = require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    elif is_delete:
        user = require_farm_access(request, farm_id, allow_viewer=False, allow_worker=False)
    else:
        # Both admins and barn workers can mark done, document, add, or edit treatments
        if entity == "InjectionTask":
            user = require_farm_access(request, farm_id, allow_viewer=False, allow_worker=True)
        else:
            user = require_farm_access(request, farm_id, allow_viewer=False, allow_worker=False)

    from backend.main import get_db_conn

    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()

        # ---------- READ-ONLY CATALOG / REFERENCE ENTITIES ----------
        if entity in ("AllowedCow", "NoaDiagnosis", "DrugCatalog", "MethodCatalog", "InjectionRules") and action != "count":
            ttl = 120.0 if entity == "AllowedCow" else 300.0
            with _TREAT_LOCK:
                hit = _TREAT_CACHE.get((farm_id, f"cat:{entity}"))
                if hit and (time.monotonic() - hit[0]) < ttl:
                    return hit[1]

        if entity == "AllowedCow" and is_read:
            cur.execute(
                """
                WITH latest_snap AS (
                    SELECT DISTINCT ON (animal_uuid)
                        animal_uuid,
                        NULLIF(payload->>'lactation', '')::int AS lactation,
                        NULLIF(payload->>'days_in_milk', '')::int AS days_in_milk,
                        NULLIF(payload->>'days_pregnant', '')::int AS days_pregnant
                    FROM events_ledger
                    WHERE event_category = 'HERD_SNAPSHOT'
                    ORDER BY animal_uuid, event_date DESC
                )
                SELECT
                    c.farm_tag AS cow_number,
                    COALESCE(c.current_group, '') AS group_name,
                    COALESCE(ls.days_in_milk, 0) AS days_in_milk,
                    COALESCE(ls.lactation, 0) AS lactation,
                    COALESCE(ls.days_pregnant, 0) AS days_pregnant,
                    COALESCE(c.last_daily_yield, 0) AS last_daily_yield
                FROM cattle_master_state c
                LEFT JOIN latest_snap ls ON ls.animal_uuid = c.animal_uuid
                WHERE c.herd_status = 'ACTIVE'
                  AND NULLIF(TRIM(c.farm_tag), '') IS NOT NULL
                ORDER BY c.farm_tag
                """
            )
            items = []
            for r in cur.fetchall():
                grp = str(r["group_name"] or "")
                lact = int(r["lactation"] or 0)
                milk = float(r["last_daily_yield"] or 0)
                is_non_milk = any(tok in grp for tok in ("יבש", "יונק", "עגלות", "פיטום", "עגלים"))
                is_milking = (milk > 0 or (lact > 0 and not is_non_milk)) and not is_non_milk
                items.append({
                    "id": r["cow_number"],
                    "farm_id": farm_id,
                    "cow_number": r["cow_number"],
                    "group_name": grp,
                    "is_milking": is_milking,
                    "days_in_milk": int(r["days_in_milk"] or 0),
                    "lactation": lact,
                    "days_pregnant": int(r["days_pregnant"] or 0),
                })
            if action == "count":
                return {"count": len(items)}
            with _TREAT_LOCK:
                _treat_cache_set_locked((farm_id, "cat:AllowedCow"), items)
            return items

        if entity == "NoaDiagnosis" and is_read:
            cur.execute(
                """
                SELECT item_code, item_name, row_data
                FROM farm_reference_rows
                WHERE table_key = 'diagnoses'
                ORDER BY row_index
                """
            )
            items = []
            for r in cur.fetchall():
                rd = r["row_data"] or {}
                code_str = str(r["item_code"] or rd.get("קוד אבחנה") or "").strip()
                if not code_str.isdigit():
                    continue
                name = str(r["item_name"] or rd.get("תאור אבחנה") or "").strip()
                topic = str(rd.get("נושא") or "").strip()
                in_use = str(rd.get("בשימוש") or "").strip() not in ("0", "לא", "False", "false")
                items.append({
                    "id": code_str,
                    "farm_id": farm_id,
                    "code": int(code_str),
                    "name": name,
                    "topic": topic,
                    "in_use": in_use,
                    "search_key": f"{code_str} {name} {topic}",
                })
            with _TREAT_LOCK:
                _treat_cache_set_locked((farm_id, "cat:NoaDiagnosis"), items)
            return items

        if entity == "DrugCatalog" and is_read:
            cur.execute("SELECT * FROM drug_catalog WHERE farm_id = %s AND is_active = TRUE ORDER BY name", (farm_id,))
            drugs_res = _finalize_drug_catalog([_serialize_drug(r) for r in cur.fetchall()])
            with _TREAT_LOCK:
                _treat_cache_set_locked((farm_id, "cat:DrugCatalog"), drugs_res)
            return drugs_res

        if entity == "MethodCatalog" and is_read:
            cur.execute("SELECT * FROM method_catalog WHERE farm_id = %s AND is_active = TRUE ORDER BY name", (farm_id,))
            methods_res = [_serialize_method(r) for r in cur.fetchall()]
            with _TREAT_LOCK:
                _treat_cache_set_locked((farm_id, "cat:MethodCatalog"), methods_res)
            return methods_res

        if entity == "SyncMeta" and is_read:
            cur.execute("SELECT farm_id, synced_at, source_name FROM treatment_sync_meta WHERE farm_id = %s", (farm_id,))
            r = cur.fetchone()
            return [{"id": farm_id, "synced_at": _iso(r["synced_at"]) if r else None, "source_name": r["source_name"] if r else None}] if r else []

        if entity == "InjectionRules" and is_read:
            cur.execute("SELECT * FROM treatment_rules_config WHERE farm_id = %s", (farm_id,))
            r = cur.fetchone()
            return [dict(r)] if r else []

        # ---------- TREATMENT TASKS (InjectionTask) ----------
        if entity != "InjectionTask":
            raise HTTPException(status_code=400, detail=f"Unsupported entity operation: {entity}.{action}")

        if action in ("list", "filter", "count", "aggregate"):
            sql = "SELECT * FROM treatment_tasks WHERE farm_id = %s AND is_deleted = FALSE"
            params: list[Any] = [farm_id]
            q = body.query or {}
            if isinstance(q, dict) and action != "list":
                inj_cond = q.get("injection_date")
                if isinstance(inj_cond, str) and len(inj_cond) >= 10:
                    sql += " AND injection_date = %s::date"
                    params.append(_d10(inj_cond))
                elif isinstance(inj_cond, dict):
                    if "$gte" in inj_cond and inj_cond["$gte"]:
                        sql += " AND injection_date >= %s::date"
                        params.append(_d10(inj_cond["$gte"]))
                    if "$lte" in inj_cond and inj_cond["$lte"]:
                        sql += " AND injection_date <= %s::date"
                        params.append(_d10(inj_cond["$lte"]))
                    if "$gt" in inj_cond and inj_cond["$gt"]:
                        sql += " AND injection_date > %s::date"
                        params.append(_d10(inj_cond["$gt"]))
                if isinstance(q.get("cow_number"), str):
                    sql += " AND cow_number = %s"
                    params.append(q["cow_number"])
                if isinstance(q.get("done"), bool):
                    sql += " AND done = %s"
                    params.append(q["done"])
                if isinstance(q.get("section"), str):
                    sql += " AND section = %s"
                    params.append(q["section"])
            cur.execute(sql, tuple(params))
            all_rows = [_serialize_task(r) for r in cur.fetchall()]
            filtered = [r for r in all_rows if _match_filter(r, body.query)] if action != "list" else all_rows

            if action == "count":
                return {"count": len(filtered)}
            if action == "aggregate":
                field = body.field or "injection_date"
                counts: dict[str, int] = {}
                for r in filtered:
                    key = str(r.get(field) or "")
                    if key:
                        counts[key] = counts.get(key, 0) + 1
                rows_out = [{field: k, "count": v} for k, v in sorted(counts.items(), reverse=True)]
                return {"rows": rows_out}

            sorted_rows = _apply_sort(filtered, body.sort)
            skip = max(0, int(body.skip or 0))
            lim = max(1, min(int(body.limit or 500), 2000))
            return sorted_rows[skip : skip + lim]

        if action == "get":
            if not body.id:
                raise HTTPException(status_code=400, detail="id required")
            cur.execute("SELECT * FROM treatment_tasks WHERE farm_id = %s AND id = %s::uuid AND is_deleted = FALSE", (farm_id, body.id))
            r = cur.fetchone()
            if not r:
                raise HTTPException(status_code=404, detail="Task not found")
            return _serialize_task(r)

        if action in ("create", "bulkCreate"):
            items = body.data if isinstance(body.data, list) else [body.data]
            created = []
            for raw in items:
                if not isinstance(raw, dict):
                    continue
                row = {k: v for k, v in raw.items() if k in ALLOWED_TASK_FIELDS}
                cow = str(row.get("cow_number") or "").strip()
                drug = str(row.get("drug") or "").strip()
                inj_date = _d10(row.get("injection_date")) or _today_il().isoformat()
                if not cow or not drug:
                    continue
                sec_val = str(row.get("section") or "treatment").strip()
                src_val = str(row.get("source") or "manual").strip()
                r_txt = str(row.get("reason") or "").strip()
                r_noa = str(row.get("reason_noa_name") or "").strip()
                if sec_val == "treatment" and src_val == "manual":
                    if not (r_txt or r_noa):
                        raise HTTPException(status_code=400, detail="נא לבחור סיבה לטיפול (אבחנה)")
                    if not r_txt and r_noa:
                        row["reason"] = r_noa
                    if not r_noa and r_txt:
                        row["reason_noa_name"] = r_txt
                is_preg = _get_cow_pregnancy_status(cur, cow)
                forbid_preg = _is_drug_forbidden_pregnant(cur, farm_id, drug)
                preg_warn = bool(row.get("pregnant_warning")) or (is_preg and forbid_preg)
                done_flag = bool(row.get("done", False))
                done_at = row.get("done_at") or (dt.datetime.now(IL_TZ) if done_flag else None)
                done_by = user.get("label") if done_flag else None
                done_by_id = user.get("code_id") if done_flag else None
                ext_key = f"app:{cow}:{inj_date}:{drug.upper()}:{row.get('treatment_type') or ''}"

                cur.execute(
                    """
                    INSERT INTO treatment_tasks (
                        farm_id, injection_date, section, cow_number, drug, treatment_type, dose,
                        times_per_day, start_date, end_date, done, done_at, done_by, done_by_code_id,
                        source, reason, reason_noa_code, reason_noa_name, reason_leg, reason_note,
                        pregnant_warning, milk_discard_required, milk_discard_until, milk_ok_date,
                        meat_discard_days, image_url, method_image_url, notes, external_key, created_by
                    )
                    VALUES (
                        %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s::uuid,
                        %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        NULL, %s, %s, %s, %s, %s
                    )
                    ON CONFLICT (farm_id, external_key) DO UPDATE SET
                        is_deleted = FALSE,
                        dose = COALESCE(EXCLUDED.dose, treatment_tasks.dose),
                        times_per_day = COALESCE(EXCLUDED.times_per_day, treatment_tasks.times_per_day),
                        reason = COALESCE(EXCLUDED.reason, treatment_tasks.reason),
                        reason_noa_code = COALESCE(EXCLUDED.reason_noa_code, treatment_tasks.reason_noa_code),
                        reason_noa_name = COALESCE(EXCLUDED.reason_noa_name, treatment_tasks.reason_noa_name),
                        reason_leg = COALESCE(EXCLUDED.reason_leg, treatment_tasks.reason_leg),
                        reason_note = COALESCE(EXCLUDED.reason_note, treatment_tasks.reason_note),
                        pregnant_warning = EXCLUDED.pregnant_warning OR treatment_tasks.pregnant_warning,
                        updated_at = NOW()
                    RETURNING *
                    """,
                    (
                        farm_id,
                        inj_date,
                        row.get("section") or "treatment",
                        cow,
                        drug,
                        row.get("treatment_type"),
                        row.get("dose"),
                        row.get("times_per_day") or "1",
                        _d10(row.get("start_date")) or inj_date,
                        _d10(row.get("end_date")) or inj_date,
                        done_flag,
                        done_at,
                        done_by,
                        done_by_id,
                        row.get("source") or "manual",
                        row.get("reason"),
                        row.get("reason_noa_code"),
                        row.get("reason_noa_name"),
                        row.get("reason_leg"),
                        row.get("reason_note"),
                        preg_warn,
                        bool(row.get("milk_discard_required", False)),
                        _d10(row.get("milk_discard_until")),
                        _d10(row.get("milk_ok_date")),
                        row.get("image_url"),
                        row.get("method_image_url"),
                        row.get("notes"),
                        ext_key,
                        user.get("label"),
                    ),
                )
                saved = cur.fetchone()
                _enqueue_noa_outbox(cur, farm_id, saved)
                if done_flag:
                    _write_through_event_ledger(cur, saved, True, user.get("label") or "עובד")
                created.append(_serialize_task(saved))

            _bump_version(cur, farm_id)
            conn.commit()
            return created[0] if action == "create" and created else created

        if action in ("update", "bulkUpdate", "updateMany"):
            updates_list: list[dict[str, Any]] = []
            if action == "update":
                if not body.id or not isinstance(body.data, dict):
                    raise HTTPException(status_code=400, detail="id and data required")
                updates_list = [{"id": body.id, **body.data}]
            elif action == "bulkUpdate":
                updates_list = list(body.updates or [])
            else:
                patch = dict(body.data or {})
                for tid in body.ids or []:
                    updates_list.append({"id": tid, **patch})

            updated = []
            for upd in updates_list:
                tid = upd.get("id")
                if not tid:
                    continue
                cur.execute("SELECT * FROM treatment_tasks WHERE farm_id = %s AND id = %s::uuid AND is_deleted = FALSE", (farm_id, tid))
                prev = cur.fetchone()
                if not prev:
                    continue
                cols = []
                vals = []
                for k, v in upd.items():
                    if k == "id" or k not in ALLOWED_TASK_FIELDS:
                        continue
                    cols.append(f"{k} = %s")
                    vals.append(_d10(v) if k in DATE_FIELDS else v)
                if "done" in upd:
                    done_flag = bool(upd["done"])
                    cols.append("done_by = %s")
                    vals.append(user.get("label") if done_flag else None)
                    cols.append("done_by_code_id = %s::uuid")
                    vals.append(user.get("code_id") if done_flag else None)
                    if "done_at" not in upd:
                        cols.append("done_at = %s")
                        vals.append(dt.datetime.now(IL_TZ) if done_flag else None)
                cols.append("updated_at = NOW()")
                vals.extend([farm_id, tid])
                cur.execute(
                    f"UPDATE treatment_tasks SET {', '.join(cols)} WHERE farm_id = %s AND id = %s::uuid RETURNING *",
                    vals,
                )
                saved = cur.fetchone()
                if "done" in upd:
                    try:
                        cur.execute("SAVEPOINT sp_treat_ledger")
                        _write_through_event_ledger(cur, saved, bool(saved["done"]), user.get("label") or "עובד")
                        cur.execute("RELEASE SAVEPOINT sp_treat_ledger")
                    except Exception:
                        cur.execute("ROLLBACK TO SAVEPOINT sp_treat_ledger")
                        logger.exception("Failed ledger write-through for task %s", tid)
                updated.append(_serialize_task(saved))

            new_ver = _bump_version(cur, farm_id)
            conn.commit()
            if action == "update" and updated:
                res_obj = dict(updated[0])
                res_obj["state_version"] = new_ver
                return res_obj
            return updated

        if action in ("delete", "deleteMany"):
            target_ids = [body.id] if action == "delete" and body.id else list(body.ids or [])
            if not target_ids:
                return {"deleted": 0}
            cur.execute(
                "UPDATE treatment_tasks SET is_deleted = TRUE, updated_at = NOW() WHERE farm_id = %s AND id = ANY(%s::uuid[])",
                (farm_id, target_ids),
            )
            deleted = cur.rowcount
            cur.execute(
                "DELETE FROM noa_treatment_outbox WHERE farm_id = %s AND task_id = ANY(%s::uuid[]) AND status IN ('pending', 'needs_review')",
                (farm_id, target_ids),
            )
            _bump_version(cur, farm_id)
            conn.commit()
            return {"deleted": deleted}

        raise HTTPException(status_code=400, detail=f"Unsupported action: {action}")
    finally:
        conn.close()


@router.get("/cow-summary/{cow_number}")
def get_cow_treatment_summary(farm_id: str, cow_number: str, request: Request):
    """Neon-backed cow summary for CowInfoDialog (replaces Base44 vetCowData.js)."""
    require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    from backend.main import get_db_conn

    cow = str(cow_number).strip()
    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            WITH latest_snap AS (
                SELECT DISTINCT ON (animal_uuid)
                    animal_uuid,
                    NULLIF(payload->>'lactation', '')::int AS lactation,
                    NULLIF(payload->>'days_in_milk', '')::int AS days_in_milk,
                    NULLIF(payload->>'days_pregnant', '')::int AS days_pregnant
                FROM events_ledger
                WHERE event_category = 'HERD_SNAPSHOT'
                ORDER BY animal_uuid, event_date DESC
            )
            SELECT c.farm_tag, c.current_group, ls.lactation, ls.days_in_milk, ls.days_pregnant, c.last_daily_yield, c.herd_status
            FROM cattle_master_state c
            LEFT JOIN latest_snap ls ON ls.animal_uuid = c.animal_uuid
            WHERE c.farm_tag = %s
            LIMIT 1
            """,
            (cow,),
        )
        cms = cur.fetchone() or {}
        grp = str(cms.get("current_group") or "")
        is_non_milk = any(tok in grp for tok in ("יבש", "יונק", "עגלות", "פיטום", "עגלים"))
        milk_val = float(cms["last_daily_yield"]) if cms.get("last_daily_yield") is not None else None
        is_milking = ((milk_val or 0) > 0 or (int(cms.get("lactation") or 0) > 0 and not is_non_milk)) and not is_non_milk

        cur.execute(
            """
            SELECT e.event_date::date AS edate, e.event_category, e.payload
            FROM events_ledger e
            JOIN animals a ON a.animal_uuid = e.animal_uuid
            WHERE a.farm_tag = %s
              AND e.event_category IN ('DIAG_TREAT', 'VET_VISIT_DETAIL', 'DRY_OFF')
              AND e.event_date >= NOW() - INTERVAL '180 days'
            ORDER BY e.event_date DESC
            LIMIT 12
            """,
            (cow,),
        )
        diags = []
        seen = set()
        for r in cur.fetchall():
            fields = (r["payload"] or {}).get("fields") or {}
            diag = str(fields.get("אבחנה") or fields.get("ממצא") or "").strip()
            drug = str(fields.get("תרופה") or fields.get("תרופה בייבוש") or "").strip()
            treat = str(fields.get("טיפול") or "").strip()
            dt_str = _d10(r["edate"])
            key = (dt_str, diag, drug)
            if not (diag or drug) or key in seen:
                continue
            seen.add(key)
            diags.append({
                "date": dt_str,
                "diagnosis": diag,
                "treatment": treat,
                "drug": drug,
                "note": str(fields.get("הערות") or "").strip(),
            })

        return {
            "profile": {
                "cow_number": cow,
                "group_name": grp,
                "lactation": int(cms["lactation"]) if cms.get("lactation") is not None else None,
                "days_in_milk": int(cms["days_in_milk"]) if cms.get("days_in_milk") is not None else None,
                "days_pregnant": int(cms["days_pregnant"]) if cms.get("days_pregnant") is not None else None,
                "milk_kg": milk_val,
                "is_milking": is_milking,
                "herd_status": cms.get("herd_status") or "UNKNOWN",
            },
            "diagnoses": diags[:6],
            "stats": {
                "milk_kg": milk_val,
                "lactation": int(cms["lactation"]) if cms.get("lactation") is not None else None,
                "days_in_milk": int(cms["days_in_milk"]) if cms.get("days_in_milk") is not None else None,
                "days_pregnant": int(cms["days_pregnant"]) if cms.get("days_pregnant") is not None else None,
            },
        }
    finally:
        conn.close()


# =========================================================================
# Desktop Management Console API (Excel Replacement + NOA System Sync)
# =========================================================================

@router.get("/manage/overview")
def manage_overview(farm_id: str, request: Request):
    user = require_farm_access(request, farm_id, allow_viewer=False, allow_worker=False)
    from backend.main import get_db_conn

    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM drug_catalog WHERE farm_id = %s AND is_active = TRUE ORDER BY name", (farm_id,))
        drugs = [_serialize_drug(r) for r in cur.fetchall()]

        cur.execute("SELECT * FROM method_catalog WHERE farm_id = %s AND is_active = TRUE ORDER BY name", (farm_id,))
        methods = [_serialize_method(r) for r in cur.fetchall()]

        cur.execute(
            """
            SELECT * FROM treatment_tasks
            WHERE farm_id = %s AND is_deleted = FALSE
            ORDER BY injection_date DESC, cow_number
            LIMIT 400
            """,
            (farm_id,),
        )
        tasks = [_serialize_task(r) for r in cur.fetchall()]

        cur.execute(
            "SELECT * FROM sync_protocols WHERE farm_id = %s ORDER BY start_date DESC NULLS LAST, cow_number LIMIT 400",
            (farm_id,),
        )
        protocols = []
        for r in cur.fetchall():
            d = dict(r)
            d["protocol_id"] = str(d["protocol_id"])
            d["start_date"] = _d10(d.get("start_date"))
            protocols.append(d)

        from backend.noa_outbox_api import ensure_outboxes_verified
        ensure_outboxes_verified(cur, farm_id)

        cur.execute(
            "SELECT * FROM noa_treatment_outbox WHERE farm_id = %s ORDER BY treatment_date DESC, created_at DESC LIMIT 200",
            (farm_id,),
        )
        outbox = []
        for r in cur.fetchall():
            d = dict(r)
            d["outbox_id"] = str(d["outbox_id"])
            if d.get("task_id"):
                d["task_id"] = str(d["task_id"])
            d["treatment_date"] = _d10(d.get("treatment_date"))
            d["created_at"] = _iso(d.get("created_at"))
            outbox.append(d)

        # Official NOA reference tables for unified mapping & inspection
        cur.execute(
            """
            SELECT item_code, item_name, row_data
            FROM farm_reference_rows
            WHERE table_key = 'medicines'
            ORDER BY row_index
            """
        )
        noa_medicines = [
            {
                "code": r["item_code"],
                "name": r["item_name"],
                "group": (r["row_data"] or {}).get("קבוצה"),
                "package": (r["row_data"] or {}).get("מארז"),
                "volume": (r["row_data"] or {}).get("גודל/נפח"),
                "in_use": (r["row_data"] or {}).get("בשימוש רפתן"),
            }
            for r in cur.fetchall()
        ]
        cur.execute(
            "SELECT item_code, item_name, row_data FROM farm_reference_rows WHERE table_key = 'diagnoses' ORDER BY row_index"
        )
        noa_diagnoses = [
            {"code": r["item_code"], "name": r["item_name"], "topic": (r["row_data"] or {}).get("נושא"), "in_use": (r["row_data"] or {}).get("בשימוש")}
            for r in cur.fetchall()
        ]
        cur.execute(
            "SELECT item_code, item_name, row_data FROM farm_reference_rows WHERE table_key = 'medical_treatments' ORDER BY row_index"
        )
        noa_treatments = [
            {"code": r["item_code"], "name": r["item_name"], "group": (r["row_data"] or {}).get("קבוצת טיפולים"), "in_use": (r["row_data"] or {}).get("בשימוש")}
            for r in cur.fetchall()
        ]

        return {
            "user": {"label": user.get("label"), "role": user.get("role")},
            "drugs": drugs,
            "methods": methods,
            "tasks": tasks,
            "protocols": protocols,
            "outbox": outbox,
            "noa_medicines": noa_medicines,
            "noa_diagnoses": noa_diagnoses,
            "noa_treatments": noa_treatments,
        }
    finally:
        conn.close()


@router.post("/manage/sync-bakai1")
def sync_bakai1_now(farm_id: str, request: Request):
    """Pull latest Treatments & Injections from live BakAI-1 into BakAI-II Neon."""
    require_farm_access(request, farm_id, allow_viewer=False, allow_worker=False)
    from backend.bakai1_sync import sync_bakai1_treatments

    try:
        return sync_bakai1_treatments(farm_id=farm_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"שגיאה במשיכת נתונים מבקאי 1: {exc}") from exc


@router.post("/manage/drugs")
def upsert_drug(farm_id: str, body: DrugUpsertReq, request: Request):
    require_farm_access(request, farm_id, allow_viewer=False, allow_worker=False)
    from backend.main import get_db_conn

    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="שם תרופה חסר")

    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        # If noa_code provided, enrich with NOA 877 official attributes automatically
        noa_name = body.noa_name
        noa_group = body.noa_group
        pkg_type = pkg_vol = unit = None
        if body.noa_code:
            cur.execute(
                "SELECT item_name, row_data FROM farm_reference_rows WHERE table_key = 'medicines' AND item_code = %s LIMIT 1",
                (body.noa_code.strip(),),
            )
            nr = cur.fetchone()
            if nr:
                rd = nr["row_data"] or {}
                noa_name = noa_name or nr["item_name"]
                noa_group = noa_group or rd.get("קבוצה")
                pkg_type = rd.get("מארז")
                pkg_vol = rd.get("גודל/נפח")
                unit = rd.get("יחמ\"ד")

        cur.execute(
            """
            INSERT INTO drug_catalog (
                farm_id, name, noa_code, noa_name, noa_group, package_type, package_volume, unit,
                dose, default_injections, per_day, milk_discard_days, meat_discard_days,
                allowed_pregnant, method, info_url, description, source_flags, is_active
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, '{"from_manage": true}'::jsonb, TRUE)
            ON CONFLICT (farm_id, name) DO UPDATE SET
                noa_code = EXCLUDED.noa_code,
                noa_name = COALESCE(EXCLUDED.noa_name, drug_catalog.noa_name),
                noa_group = COALESCE(EXCLUDED.noa_group, drug_catalog.noa_group),
                package_type = COALESCE(EXCLUDED.package_type, drug_catalog.package_type),
                package_volume = COALESCE(EXCLUDED.package_volume, drug_catalog.package_volume),
                unit = COALESCE(EXCLUDED.unit, drug_catalog.unit),
                dose = EXCLUDED.dose,
                default_injections = EXCLUDED.default_injections,
                per_day = EXCLUDED.per_day,
                milk_discard_days = EXCLUDED.milk_discard_days,
                meat_discard_days = EXCLUDED.meat_discard_days,
                allowed_pregnant = EXCLUDED.allowed_pregnant,
                method = EXCLUDED.method,
                info_url = EXCLUDED.info_url,
                description = EXCLUDED.description,
                is_active = TRUE,
                updated_at = NOW()
            RETURNING *
            """,
            (
                farm_id, name, body.noa_code or None, noa_name or None, noa_group or None,
                pkg_type, pkg_vol, unit,
                body.dose or None, body.default_injections or None, body.per_day or None,
                body.milk_discard_days, body.meat_discard_days,
                body.allowed_pregnant or None, body.method or None, body.info_url or None, body.description or None,
            ),
        )
        saved = cur.fetchone()
        if body.noa_code:
            cur.execute(
                """
                INSERT INTO drug_code_map (farm_id, app_drug, noa_code, noa_name, confidence, verified)
                VALUES (%s, %s, %s, %s, 'manual', TRUE)
                ON CONFLICT (farm_id, app_drug) DO UPDATE SET
                    noa_code = EXCLUDED.noa_code,
                    noa_name = EXCLUDED.noa_name,
                    verified = TRUE,
                    updated_at = NOW()
                """,
                (farm_id, name, body.noa_code, noa_name),
            )
        _bump_version(cur, farm_id)
        conn.commit()
        _invalidate_treat_cache(farm_id, include_catalogs=True)
        return _serialize_drug(saved)
    finally:
        conn.close()


@router.post("/manage/sync-protocols")
def add_sync_enrollment(farm_id: str, body: SyncEnrollReq, request: Request):
    user = require_farm_access(request, farm_id, allow_viewer=False, allow_worker=False)
    from backend.main import get_db_conn

    cow = body.cow_number.strip()
    start_str = _d10(body.start_date)
    if not cow or not start_str:
        raise HTTPException(status_code=400, detail="cow_number and start_date required")
    d0 = dt.date.fromisoformat(start_str)

    if body.protocol_type == "double_ovsynch":
        offsets = [
            (0, "GB-1CC", "הזרקה לשריר"),
            (7, "PG-2CC", "הזרקה לשריר"),
            (10, "GB-1CC", "הזרקה לשריר"),
            (17, "GB-1CC", "הזרקה לשריר"),
            (24, "PG-2CC", "הזרקה לשריר"),
            (25, "PG-2CC", "הזרקה לשריר"),
            (26, "GB-1CC (PM)", "הזרקה לשריר"),
            (27, "Doctor", "בדיקת רופא"),
        ]
    else:
        offsets = [
            (0, "GB-1CC", "הזרקה לשריר"),
            (7, "PG-2CC", "הזרקה לשריר"),
            (8, "PG-2CC", "הזרקה לשריר"),
            (9, "GB-1CC", "הזרקה לשריר"),
            (10, "Doctor", "בדיקת רופא"),
        ]

    steps = [{"step": sname, "date": (d0 + dt.timedelta(days=off)).isoformat()} for off, sname, _ in offsets]
    ext_key = f"manage:{body.protocol_type}:{cow}:{d0.isoformat()}"

    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO sync_protocols (farm_id, protocol_type, cow_number, group_num, start_date, note, steps_json, is_active, external_key)
            VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, TRUE, %s)
            ON CONFLICT (farm_id, external_key) DO UPDATE SET
                steps_json = EXCLUDED.steps_json,
                note = EXCLUDED.note,
                is_active = TRUE,
                updated_at = NOW()
            RETURNING protocol_id
            """,
            (farm_id, body.protocol_type, cow, body.group_num, d0, body.note, json.dumps(steps), ext_key),
        )
        pid = cur.fetchone()["protocol_id"]

        created_tasks = 0
        for idx, (off, sname, mname) in enumerate(offsets):
            sdate = d0 + dt.timedelta(days=off)
            cur.execute("SELECT info_url FROM drug_catalog WHERE farm_id = %s AND UPPER(name) = UPPER(%s) LIMIT 1", (farm_id, sname.split(" ")[0]))
            dr = cur.fetchone()
            cur.execute("SELECT info_url FROM method_catalog WHERE farm_id = %s AND name = %s LIMIT 1", (farm_id, mname))
            mr = cur.fetchone()
            t_ext = f"manage:{body.protocol_type}:{cow}:{sdate.isoformat()}:{sname}:{idx}"
            cur.execute(
                """
                INSERT INTO treatment_tasks (
                    farm_id, injection_date, section, cow_number, drug, treatment_type,
                    start_date, end_date, source, image_url, method_image_url, notes,
                    external_key, protocol_id, created_by
                )
                VALUES (%s, %s, 'sync', %s, %s, %s, %s, %s, 'sync', %s, %s, %s, %s, %s, %s)
                ON CONFLICT (farm_id, external_key) DO NOTHING
                """,
                (
                    farm_id, sdate, cow, sname, mname, d0, sdate,
                    dr["info_url"] if dr else None,
                    mr["info_url"] if mr else None,
                    body.note, t_ext, pid, user.get("label"),
                ),
            )
            created_tasks += cur.rowcount

        _bump_version(cur, farm_id)
        conn.commit()
        return {"protocol_id": str(pid), "tasks_created": created_tasks, "steps": steps}
    finally:
        conn.close()
