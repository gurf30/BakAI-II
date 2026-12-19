"""Live synchronization of Treatments & Injections from BakAI-1 (gurfimilk.base44.app) into BakAI-II Neon."""
from __future__ import annotations

import datetime as dt
import json
import re
import urllib.request
from typing import Any
from zoneinfo import ZoneInfo

try:
    IL_TZ = ZoneInfo("Asia/Jerusalem")
except Exception:
    IL_TZ = dt.timezone(dt.timedelta(hours=2))

BAKAI1_INJECTION_URL = "https://gurfimilk.base44.app/api/entities/InjectionTask"


def _d10(v: Any) -> str | None:
    if not v:
        return None
    s = v.isoformat() if hasattr(v, "isoformat") else str(v).strip()
    return s[:10] if len(s) >= 10 else None


def _norm_drug_key(s: str) -> str:
    txt = re.sub(r"\([^)]*\)", "", str(s or "")).lower()
    txt = re.sub(r"[\s-]*\d+(?:\.\d+)?\s*(?:cc|ml|l)\b", "", txt)
    txt = re.sub(r"[-_]*(?:בקבוק)\s*cc$", "", txt)
    return re.sub(r"[^a-z0-9\u0590-\u05ff]+", "", txt).strip()


def _parse_ts(v: Any) -> dt.datetime | None:
    if not v:
        return None
    if isinstance(v, dt.datetime):
        return v
    s = str(v).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        return dt.datetime.fromisoformat(s)
    except ValueError:
        return None


def fetch_bakai1_injection_tasks(farm_id: str, timeout: int = 20) -> list[dict[str, Any]]:
    """Fetch paginated InjectionTask records from BakAI-1 Base44 entity endpoint scoped strictly to farm_id."""
    norm_farm = str(farm_id or "").strip().lstrip("0") or "320013"
    if norm_farm != "320013":
        raise ValueError(f"BakAI-1 Gurfimilk sync supports farm 0320013 only (requested {farm_id})")

    rows: list[dict[str, Any]] = []
    for skip in range(0, 5000, 250):
        url = f"{BAKAI1_INJECTION_URL}?limit=250&skip={skip}&sort=-injection_date"
        req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "BakAI-II-Sync/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            batch = json.loads(resp.read().decode("utf-8"))
        if not isinstance(batch, list) or not batch:
            break
        rows.extend(batch)
        if len(batch) < 250:
            break

    return [
        r for r in rows
        if isinstance(r, dict) and str(r.get("farm_id") or "320013").strip().lstrip("0") in ("320013", "")
    ]


def sync_bakai1_treatments(farm_id: str = "0320013", reconcile_days: int = 7) -> dict[str, Any]:
    """Idempotently pull live BakAI-1 InjectionTask records into Neon, merge rich NOA fields, and reconcile NOA outbox."""
    from backend.auth import resolve_farm_db_conn
    from backend.noa_outbox_api import _reconcile_recent_unreported
    from backend.treatments_api import _bump_version, _invalidate_treat_cache

    raw_rows = fetch_bakai1_injection_tasks(farm_id)

    # Deduplicate same (cow, date, base drug, section) within BakAI-1 cleanly
    merged: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for rec in raw_rows:
        cow = str(rec.get("cow_number") or "").strip()
        inj = _d10(rec.get("injection_date"))
        drug = str(rec.get("drug") or "").strip()
        sec = str(rec.get("section") or "treatment").strip() or "treatment"
        if not cow or not inj or not drug:
            continue
        k = (cow, inj, _norm_drug_key(drug) or drug.upper(), sec)
        prev = merged.get(k)
        if not prev:
            merged[k] = rec
        else:
            score_rec = (2 if rec.get("done") else 0) + (1 if rec.get("reason") else 0) + (1 if rec.get("protocol_name") else 0)
            score_prev = (2 if prev.get("done") else 0) + (1 if prev.get("reason") else 0) + (1 if prev.get("protocol_name") else 0)
            merged[k] = {**prev, **rec} if score_rec >= score_prev else {**rec, **prev}

    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()

        cur.execute("SELECT name, info_url, allowed_pregnant FROM drug_catalog WHERE farm_id = %s", (farm_id,))
        drug_img_map: dict[str, str] = {}
        drug_forbid_preg: dict[str, bool] = {}
        for r in cur.fetchall():
            nk = _norm_drug_key(r["name"])
            if not nk:
                continue
            if r.get("info_url"):
                drug_img_map[nk] = r["info_url"]
            if str(r.get("allowed_pregnant") or "").strip().startswith("לא"):
                drug_forbid_preg[nk] = True

        cur.execute("SELECT name, icon_url, info_url FROM method_catalog WHERE farm_id = %s", (farm_id,))
        meth_img_map = {
            str(r["name"]).strip(): (r.get("icon_url") or r.get("info_url"))
            for r in cur.fetchall()
            if (r.get("icon_url") or r.get("info_url"))
        }

        cur.execute(
            """
            SELECT DISTINCT ON (a.farm_tag)
                   a.farm_tag AS cow_number,
                   COALESCE(NULLIF(e.payload->>'days_pregnant', '')::int, 0) AS dp
            FROM events_ledger e
            JOIN animals a ON a.animal_uuid = e.animal_uuid
            WHERE e.event_category = 'HERD_SNAPSHOT'
            ORDER BY a.farm_tag, e.event_date DESC
            """
        )
        preg_map = {
            str(r["cow_number"]).strip(): (int(r["dp"] or 0) > 0, (int(r["dp"]) if int(r["dp"] or 0) > 0 else None))
            for r in cur.fetchall()
        }

        cur.execute(
            """
            SELECT id::text AS id, external_key, cow_number, injection_date::text AS injection_date,
                   section, drug, done, done_at, done_by, reason
            FROM treatment_tasks
            WHERE farm_id = %s AND is_deleted = FALSE
            """,
            (farm_id,),
        )
        by_ext: dict[str, dict[str, Any]] = {}
        by_exact: dict[tuple[str, str, str, str], dict[str, Any]] = {}
        by_base: dict[tuple[str, str, str, str], dict[str, Any]] = {}
        for r in cur.fetchall():
            d = dict(r)
            if d.get("external_key"):
                by_ext[str(d["external_key"])] = d
            c = str(d["cow_number"]).strip()
            dt_s = str(d["injection_date"])[:10]
            dr = str(d["drug"] or "").strip()
            sc = str(d["section"] or "treatment").strip()
            by_exact[(c, dt_s, dr.upper(), sc)] = d
            by_base[(c, dt_s, _norm_drug_key(dr) or dr.upper(), sc)] = d

        inserted = 0
        updated = 0
        marked_done = 0
        added_samples: list[dict[str, Any]] = []
        done_samples: list[dict[str, Any]] = []

        for (cow, inj, nk, sec), rec in sorted(merged.items(), key=lambda kv: (kv[0][1], kv[0][0], kv[0][2])):
            drug = str(rec.get("drug") or "").strip()
            method = str(rec.get("treatment_type") or "").strip() or None
            dose = str(rec.get("dose") or "").strip() or None
            img_url = drug_img_map.get(nk) or rec.get("image_url")
            m_img_url = meth_img_map.get(method or "") or rec.get("method_image_url")
            b44_id = str(rec.get("id") or "").strip()
            ext_key = f"base44:{b44_id}" if b44_id else f"base44:{cow}:{inj}:{drug.upper()}:{sec}"
            done_flag = bool(rec.get("done", False))
            done_at = _parse_ts(rec.get("done_at"))
            if done_flag and not done_at:
                done_at = _parse_ts(rec.get("updated_date")) or dt.datetime.now(IL_TZ)
            done_by = str(rec.get("done_by") or "").strip() or ("ייבוא מבקאי1" if done_flag else None)

            is_preg, preg_days = preg_map.get(cow, (False, None))
            preg_warn = bool(rec.get("pregnant_warning", False)) or (is_preg and drug_forbid_preg.get(nk, False))

            hit = (
                by_ext.get(ext_key)
                or by_exact.get((cow, inj, drug.upper(), sec))
                or by_base.get((cow, inj, nk, sec))
            )
            if hit:
                flipped_done = done_flag and not bool(hit.get("done"))
                cur.execute(
                    """
                    UPDATE treatment_tasks SET
                        done = treatment_tasks.done OR %s,
                        done_at = COALESCE(treatment_tasks.done_at, %s),
                        done_by = COALESCE(treatment_tasks.done_by, %s),
                        dose = COALESCE(NULLIF(treatment_tasks.dose, ''), %s),
                        treatment_type = COALESCE(NULLIF(treatment_tasks.treatment_type, ''), %s),
                        protocol_name = COALESCE(%s, treatment_tasks.protocol_name),
                        protocol_steps = COALESCE(%s, treatment_tasks.protocol_steps),
                        reason = COALESCE(NULLIF(treatment_tasks.reason, ''), %s),
                        reason_noa_code = COALESCE(treatment_tasks.reason_noa_code, %s),
                        reason_noa_name = COALESCE(treatment_tasks.reason_noa_name, %s),
                        reason_leg = COALESCE(treatment_tasks.reason_leg, %s),
                        reason_note = COALESCE(treatment_tasks.reason_note, %s),
                        milk_discard_required = COALESCE(treatment_tasks.milk_discard_required, %s),
                        milk_discard_until = COALESCE(treatment_tasks.milk_discard_until, %s),
                        milk_ok_date = COALESCE(treatment_tasks.milk_ok_date, %s),
                        pregnant_warning = treatment_tasks.pregnant_warning OR %s,
                        pregnant_days = COALESCE(treatment_tasks.pregnant_days, %s),
                        pregnant_warning_text = COALESCE(treatment_tasks.pregnant_warning_text, %s),
                        image_url = COALESCE(treatment_tasks.image_url, %s),
                        method_image_url = COALESCE(treatment_tasks.method_image_url, %s),
                        updated_at = CASE WHEN (%s AND NOT treatment_tasks.done) THEN NOW() ELSE treatment_tasks.updated_at END
                    WHERE id = %s::uuid
                    """,
                    (
                        done_flag, done_at, done_by, dose, method,
                        rec.get("protocol_name"), rec.get("protocol_steps"),
                        rec.get("reason"), rec.get("reason_noa_code"), rec.get("reason_noa_name"),
                        rec.get("reason_leg"), rec.get("reason_note"),
                        bool(rec.get("milk_discard_required")) if rec.get("milk_discard_required") is not None else None,
                        _d10(rec.get("milk_discard_until")), _d10(rec.get("milk_ok_date")),
                        preg_warn, rec.get("pregnant_days") or preg_days, rec.get("pregnant_warning_text"),
                        img_url, m_img_url, done_flag, hit["id"],
                    ),
                )
                updated += 1
                if flipped_done:
                    marked_done += 1
                    done_samples.append({"date": inj, "cow": cow, "drug": hit["drug"], "section": sec})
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
                        %s, 'bakai1_sync'
                    )
                    ON CONFLICT (farm_id, external_key) DO UPDATE SET
                        done = treatment_tasks.done OR EXCLUDED.done,
                        done_at = COALESCE(treatment_tasks.done_at, EXCLUDED.done_at),
                        done_by = COALESCE(treatment_tasks.done_by, EXCLUDED.done_by),
                        updated_at = NOW()
                    """,
                    (
                        farm_id, inj, sec, cow, drug, method, dose,
                        str(rec.get("times_per_day")) if rec.get("times_per_day") not in (None, "") else "1",
                        _d10(rec.get("start_date")) or inj, _d10(rec.get("end_date")) or inj,
                        done_flag, done_at, done_by, str(rec.get("source") or "manual"),
                        rec.get("reason"), rec.get("reason_noa_code"), rec.get("reason_noa_name"),
                        rec.get("reason_leg"), rec.get("reason_note"),
                        preg_warn, rec.get("pregnant_days") or (preg_days if is_preg else None),
                        rec.get("pregnant_warning_text"),
                        bool(rec.get("milk_discard_required", False)),
                        _d10(rec.get("milk_discard_until")), _d10(rec.get("milk_ok_date")),
                        img_url, m_img_url, rec.get("protocol_name"), rec.get("protocol_steps"), rec.get("notes"),
                        ext_key,
                    ),
                )
                inserted += 1
                if inj >= (dt.datetime.now(IL_TZ).date() - dt.timedelta(days=14)).isoformat():
                    added_samples.append({"date": inj, "cow": cow, "drug": drug, "done": done_flag, "section": sec})

        reconciled = _reconcile_recent_unreported(cur, farm_id, days=reconcile_days)

        cur.execute(
            """
            INSERT INTO treatment_sync_meta (farm_id, synced_at, source_name, details)
            VALUES (%s, NOW(), 'bakai1-gurfimilk-live', %s::jsonb)
            ON CONFLICT (farm_id) DO UPDATE SET
                synced_at = NOW(),
                source_name = EXCLUDED.source_name,
                details = EXCLUDED.details
            """,
            (
                farm_id,
                json.dumps(
                    {"source_rows": len(raw_rows), "merged": len(merged), "inserted": inserted, "marked_done": marked_done},
                    ensure_ascii=False,
                ),
            ),
        )
        _bump_version(cur, farm_id)
        conn.commit()
        _invalidate_treat_cache(farm_id, include_catalogs=False)

        cur.execute(
            """
            SELECT injection_date::text AS dt,
                   COUNT(*) AS total,
                   COUNT(*) FILTER (WHERE done) AS done_cnt,
                   COUNT(*) FILTER (WHERE NOT done) AS open_cnt
            FROM treatment_tasks
            WHERE farm_id = %s AND is_deleted = FALSE
              AND injection_date >= %s
            GROUP BY 1
            ORDER BY 1
            """,
            (farm_id, (dt.datetime.now(IL_TZ).date() - dt.timedelta(days=4)).isoformat()),
        )
        recent_summary = [dict(r) for r in cur.fetchall()]
        return {
            "ok": True,
            "farm_id": farm_id,
            "source_rows": len(raw_rows),
            "merged_rows": len(merged),
            "inserted": inserted,
            "updated": updated,
            "marked_done": marked_done,
            "recent_added": added_samples,
            "marked_done_rows": done_samples,
            "noa_reconciled": reconciled,
            "recent_dates": recent_summary,
        }
    finally:
        conn.close()
