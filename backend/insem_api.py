"""BakAI-II Operational Inseminator API (/api/farms/{farm_id}/insem/*).

Company-scoped ('שיאון' / 'פריון') field execution app backed by Neon PostgreSQL:
- Fetches saved 3 company bulls per cow from mating_recommendations
- Verifies live criteria gates and recommends 'פר בשר' when criteria fail
- Supports atomic cow_work_claims (409 conflict prevention across workers)
- Records immediate INSEM write-through to events_ledger (supporting multiple bulls/day),
  insem_executions, and noa_insem_outbox. No straw/tank inventory management.
"""
from __future__ import annotations

import datetime as dt
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from psycopg2.extras import Json
from pydantic import BaseModel

from backend.auth import require_farm_access, resolve_farm_db_conn
from backend.mating_engine import PedigreeEngine, evaluate_pairing, load_farm_criteria

try:
    IL_TZ = ZoneInfo("Asia/Jerusalem")
except Exception:
    IL_TZ = dt.timezone(dt.timedelta(hours=2))

router = APIRouter(prefix="/api/farms/{farm_id}/insem", tags=["insem"])

COMPANIES = ("שיאון", "פריון")


def _today_il() -> dt.date:
    return dt.datetime.now(IL_TZ).date()


def _parse_date(s: str | None) -> dt.date:
    if not s:
        return _today_il()
    try:
        return dt.date.fromisoformat(str(s).strip()[:10])
    except ValueError:
        return _today_il()


def _clean(v: Any) -> str:
    return " ".join(str(v or "").split()).strip()


def _bump(cur, farm_id: str) -> int:
    cur.execute("""
        INSERT INTO app_state_versions (farm_id, app_key, version, updated_at)
        VALUES (%s, 'insem', 1, NOW())
        ON CONFLICT (farm_id, app_key) DO UPDATE SET
            version = app_state_versions.version + 1,
            updated_at = NOW()
        RETURNING version;
    """, (farm_id,))
    return int(cur.fetchone()["version"])


def _infer_inseminator_company(name: str) -> str:
    s = name.strip()
    if s.endswith("- פ") or s.endswith("-פ") or "פריון" in s:
        return "פריון"
    return "שיאון"


def _normalize_company(raw: str | None) -> str | None:
    s = (raw or "").strip().lower()
    if s in ("שיאון", "sion"):
        return "שיאון"
    if s in ("פריון", "פרויון", "prion", "perion", "fertility"):
        return "פריון"
    return None


@router.get("/state-version")
def insem_state_version(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT version, updated_at FROM app_state_versions WHERE farm_id=%s AND app_key='insem';", (farm_id,))
            r = cur.fetchone()
            return {
                "farm_id": farm_id,
                "version": int(r["version"]) if r else 1,
                "updated_at": r["updated_at"].isoformat() if r and r.get("updated_at") else None,
            }
    finally:
        conn.close()


@router.get("/context")
def insem_context(farm_id: str, request: Request):
    """Return inseminator names by company, NOA insem codes, beef bulls, and available work dates."""
    sess = require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        # Check if worker/session label maps cleanly to a company profile
        locked_company = None
        if sess.get("code_id"):
            try:
                cur.execute("SELECT metadata FROM access_codes WHERE code_id=%s::uuid;", (sess["code_id"],))
                acr = cur.fetchone()
                if acr and isinstance(acr.get("metadata"), dict):
                    locked_company = _normalize_company(acr["metadata"].get("company"))
            except Exception:
                locked_company = None

        cur.execute("""
            SELECT DISTINCT payload->'fields'->>'שם מזריע' AS nm
            FROM events_ledger
            WHERE event_category='INSEM'
              AND payload->'fields'->>'שם מזריע' IS NOT NULL
              AND event_date >= NOW() - INTERVAL '180 days'
            ORDER BY nm;
        """)
        recent_names = [_clean(r["nm"]) for r in cur.fetchall() if _clean(r.get("nm"))]

        cur.execute("""
            SELECT item_code, item_name
            FROM farm_reference_rows
            WHERE table_key = 'inseminators' AND is_active = TRUE
            ORDER BY item_name
            LIMIT 120;
        """)
        ref_insem = [{"code": r["item_code"], "name": r["item_name"], "company": _infer_inseminator_company(r["item_name"])} for r in cur.fetchall() if r.get("item_name")]
        known_names = {x["name"] for x in ref_insem}
        for nm in recent_names:
            if nm not in known_names:
                ref_insem.insert(0, {"code": "", "name": nm, "company": _infer_inseminator_company(nm)})

        cur.execute("""
            SELECT item_code, item_name
            FROM farm_reference_rows
            WHERE table_key = 'insem_codes' AND is_active = TRUE
            ORDER BY item_code;
        """)
        insem_codes = [{"code": r["item_code"], "name": r["item_name"]} for r in cur.fetchall() if r.get("item_name")]

        cur.execute("""
            SELECT bull_id, bull_name
            FROM bull_catalog
            WHERE farm_id = %s AND (is_beef = TRUE OR bull_id = '66667') AND is_active = TRUE
            ORDER BY CASE WHEN bull_id='66667' THEN 0 ELSE 1 END, bull_name
            LIMIT 30;
        """, (farm_id,))
        beef_bulls = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            SELECT DISTINCT work_date
            FROM insem_candidates
            WHERE farm_id=%s AND COALESCE(is_deleted, FALSE)=FALSE
            ORDER BY work_date DESC
            LIMIT 14;
        """, (farm_id,))
        dates = [r["work_date"].isoformat() for r in cur.fetchall()]
        today_str = _today_il().isoformat()
        if today_str not in dates:
            dates.insert(0, today_str)

        return {
            "farm_id": farm_id,
            "companies": list(COMPANIES),
            "locked_company": locked_company,
            "inseminators": ref_insem,
            "insem_codes": insem_codes,
            "beef_bulls": beef_bulls,
            "dates": dates,
            "today": today_str,
        }
    finally:
        conn.close()


@router.get("/candidates")
def list_insem_candidates(
    farm_id: str,
    request: Request,
    work_date: str | None = None,
    company: str = "שיאון",
):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    comp = _normalize_company(company) or "שיאון"
    wdate = _parse_date(work_date)

    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        criteria, _, _ = load_farm_criteria(cur, farm_id)

        # Pull candidates + active work claims + mating recommendations
        cur.execute("""
            SELECT
                c.candidate_id::text AS id,
                c.work_date,
                c.cow_number,
                c.group_num,
                c.lactation,
                c.insem_count,
                c.days_in_milk,
                c.gynec_status,
                c.source,
                c.heat_onset,
                c.insem_window,
                c.conception_chance,
                c.is_heifer,
                c.status,
                c.chosen_bull_id,
                c.chosen_bull_name,
                c.is_beef,
                c.recorded_by,
                c.recorded_at,
                c.notes,
                cl.claimed_by,
                cl.device_id AS claim_device_id,
                mr.sion_bulls,
                mr.fertility_bulls,
                mr.beef_recommended AS mating_beef_flag,
                mr.beef_reasons,
                mr.cow_pi,
                mr.cow_ecm_bv
            FROM insem_candidates c
            LEFT JOIN cow_work_claims cl
              ON cl.farm_id = c.farm_id
             AND cl.app_key = 'insem'
             AND cl.work_date = c.work_date
             AND cl.cow_number = c.cow_number
             AND cl.expires_at > NOW()
            LEFT JOIN mating_recommendations mr
              ON mr.farm_id = c.farm_id
             AND mr.farm_tag = c.cow_number
            WHERE c.farm_id = %s
              AND c.work_date = %s
              AND COALESCE(c.is_deleted, FALSE) = FALSE
            ORDER BY
                CASE c.status WHEN 'in_progress' THEN 0 WHEN 'pending' THEN 1 ELSE 2 END,
                CASE WHEN c.cow_number ~ '^[0-9]+$' THEN c.cow_number::bigint ELSE 999999 END,
                c.cow_number;
        """, (farm_id, wdate))
        rows = [dict(r) for r in cur.fetchall()]

        # Fetch today's executions per cow (supporting multiple bulls/day cleanly)
        cur.execute("""
            SELECT cow_number, bull_id, bull_name, company, is_beef, is_sexed,
                   inseminator_name, embryo_ecm_bv, inbreeding_pct, insem_time::text AS insem_time, notes
            FROM insem_executions
            WHERE farm_id = %s AND work_date = %s
            ORDER BY created_at ASC;
        """, (farm_id, wdate))
        execs_by_cow: dict[str, list[dict[str, Any]]] = {}
        for er in cur.fetchall():
            ed = dict(er)
            for k in ("embryo_ecm_bv", "inbreeding_pct"):
                if ed.get(k) is not None:
                    ed[k] = float(ed[k])
            execs_by_cow.setdefault(er["cow_number"], []).append(ed)

        # Fetch live company bull lookup to re-validate current criteria on saved bulls
        cur.execute("""
            SELECT * FROM bull_catalog
            WHERE farm_id=%s AND company=%s AND is_active=TRUE AND on_board=TRUE AND in_stock=TRUE;
        """, (farm_id, comp))
        comp_bull_map = {str(b["bull_id"]): dict(b) for b in cur.fetchall()}

        cheap_thresh = int(criteria.get("cheap_pool_insem_threshold") or 3)
        price_limit = float(criteria.get("cheap_pool_price_limit") or 50.0)

        out = []
        for r in rows:
            cow_num = r["cow_number"]
            r["work_date"] = r["work_date"].isoformat()
            r["recorded_at"] = r["recorded_at"].isoformat() if r.get("recorded_at") else None
            r["cow_pi"] = float(r["cow_pi"]) if r.get("cow_pi") is not None else None
            r["cow_ecm_bv"] = float(r["cow_ecm_bv"]) if r.get("cow_ecm_bv") is not None else None

            raw_list = r["sion_bulls"] if comp == "שיאון" else r["fertility_bulls"]
            insem_cnt = int(r.get("insem_count") or 0)
            needs_cheap = insem_cnt >= cheap_thresh

            valid_bulls = []
            rejected_notes = []
            for item in (raw_list or []):
                bid = str(item.get("bull_id") or "")
                live_b = comp_bull_map.get(bid)
                if not live_b:
                    rejected_notes.append(f"{item.get('bull_name', bid)}: ירד מלוח/מלאי {comp}")
                    continue
                if needs_cheap:
                    rp = live_b.get("raw_payload") or {}
                    if comp == "פריון":
                        price = rp.get("price")
                        if price is None or float(price) >= price_limit:
                            rejected_notes.append(f"{live_b['bull_name']}: מעל תקרת מחיר לפר זול ({price}₪)")
                            continue
                    else:
                        if rp.get("sion_pool") != "cheap" and "יבוא" in str(rp.get("noa_status") or ""):
                            rejected_notes.append(f"{live_b['bull_name']}: אינו בפול ישראלי להזרעה {insem_cnt + 1}")
                            continue
                ev = evaluate_pairing(
                    {"pi_score": r["cow_pi"], "ecm_bv": r["cow_ecm_bv"]},
                    live_b,
                    criteria,
                    float(item.get("inbreeding_pct") or 0.0),
                )
                if ev["passed"]:
                    valid_bulls.append(ev)
                else:
                    rejected_notes.append(f"{live_b['bull_name']}: {', '.join(ev['fail_reasons'])}")

            offer_beef = len(valid_bulls) == 0
            r["company"] = comp
            r["recommended_bulls"] = valid_bulls[:3]
            r["offer_beef"] = offer_beef
            r["beef_notes"] = rejected_notes or (r.get("beef_reasons") if offer_beef else [])
            r["executions_today"] = execs_by_cow.get(cow_num, [])
            r.pop("sion_bulls", None)
            r.pop("fertility_bulls", None)
            out.append(r)

        cur.execute("""
            SELECT bull_id, bull_name, pi_score, ecm_bv, is_sexed
            FROM bull_catalog
            WHERE farm_id=%s AND company=%s AND is_active=TRUE AND on_board=TRUE AND in_stock=TRUE
            ORDER BY pi_score DESC NULLS LAST, bull_name;
        """, (farm_id, comp))
        company_bulls = [
            {
                "bull_id": b["bull_id"],
                "bull_name": b["bull_name"],
                "pi_score": float(b["pi_score"]) if b.get("pi_score") is not None else None,
                "ecm_bv": float(b["ecm_bv"]) if b.get("ecm_bv") is not None else None,
                "is_sexed": bool(b.get("is_sexed")),
            }
            for b in cur.fetchall()
        ]

        return {
            "farm_id": farm_id,
            "work_date": wdate.isoformat(),
            "company": comp,
            "candidates": out,
            "company_bulls": company_bulls,
        }
    finally:
        conn.close()


class AddCandidateBody(BaseModel):
    work_date: str | None = None
    cow_number: str
    notes: str | None = None


@router.post("/candidates")
def add_insem_candidate(farm_id: str, body: AddCandidateBody, request: Request):
    require_farm_access(request, farm_id, allow_worker=True)
    wdate = _parse_date(body.work_date)
    cow = _clean(body.cow_number)
    if not cow:
        raise HTTPException(status_code=400, detail="נא להזין מספר פרה")
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT m.group_no, m.lactation, m.insem_count, m.days_in_milk, m.gynecological_status
            FROM afimilk_daily_metrics m
            WHERE m.farm_tag = %s
            ORDER BY m.report_date DESC, m.report_at DESC
            LIMIT 1;
        """, (cow,))
        m = cur.fetchone() or {}
        if not m:
            cur.execute("SELECT current_group FROM animals WHERE farm_tag=%s ORDER BY updated_at DESC LIMIT 1;", (cow,))
            ar = cur.fetchone()
            if ar:
                m = {"group_no": ar["current_group"]}
        grp = m.get("group_no") or ""
        is_h = (m.get("lactation") == 0) or ("עגל" in str(grp))
        cur.execute("""
            INSERT INTO insem_candidates (
                farm_id, work_date, cow_number, group_num, lactation, insem_count,
                days_in_milk, gynec_status, source, is_heifer, status, notes
            ) VALUES (%s, %s, %s, NULLIF(%s,''), %s, %s, %s, %s, 'manual', %s, 'pending', NULLIF(%s,''))
            ON CONFLICT (farm_id, work_date, cow_number) DO UPDATE SET
                is_deleted = FALSE,
                notes = COALESCE(EXCLUDED.notes, insem_candidates.notes),
                updated_at = NOW()
            RETURNING candidate_id::text AS id;
        """, (
            farm_id, wdate, cow, grp, m.get("lactation"), m.get("insem_count"),
            m.get("days_in_milk"), m.get("gynecological_status"), is_h, _clean(body.notes),
        ))
        cid = cur.fetchone()["id"]
        ver = _bump(cur, farm_id)
        conn.commit()
        return {"id": cid, "cow_number": cow, "work_date": wdate.isoformat(), "version": ver}
    finally:
        conn.close()


class ClaimBody(BaseModel):
    work_date: str | None = None
    device_id: str | None = None
    worker_name: str | None = None
    force: bool = False


@router.post("/cows/{cow_number}/claim")
def claim_insem_cow(farm_id: str, cow_number: str, body: ClaimBody, request: Request):
    sess = require_farm_access(request, farm_id, allow_worker=True)
    wdate = _parse_date(body.work_date)
    cow = _clean(cow_number)
    actor = _clean(body.worker_name) or sess.get("label") or "מזריע"
    dev = _clean(body.device_id) or actor
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM cow_work_claims WHERE expires_at <= NOW();")
        cur.execute("""
            SELECT claimed_by, device_id
            FROM cow_work_claims
            WHERE farm_id=%s AND app_key='insem' AND work_date=%s AND cow_number=%s;
        """, (farm_id, wdate, cow))
        ex = cur.fetchone()
        if ex and ex["device_id"] != dev and not body.force:
            raise HTTPException(status_code=409, detail=f"פרה {cow} נתפסה כעת על ידי {ex['claimed_by']}")
        cur.execute("""
            INSERT INTO cow_work_claims (farm_id, app_key, work_date, cow_number, claimed_by, device_id, claimed_at, expires_at)
            VALUES (%s, 'insem', %s, %s, %s, %s, NOW(), NOW() + INTERVAL '30 minutes')
            ON CONFLICT (farm_id, app_key, work_date, cow_number) DO UPDATE SET
                claimed_by = EXCLUDED.claimed_by,
                device_id = EXCLUDED.device_id,
                claimed_at = NOW(),
                expires_at = NOW() + INTERVAL '30 minutes';
        """, (farm_id, wdate, cow, actor, dev))
        cur.execute("""
            UPDATE insem_candidates
            SET status = CASE WHEN status='pending' THEN 'in_progress' ELSE status END, updated_at=NOW()
            WHERE farm_id=%s AND work_date=%s AND cow_number=%s;
        """, (farm_id, wdate, cow))
        ver = _bump(cur, farm_id)
        conn.commit()
        return {"ok": True, "cow_number": cow, "claimed_by": actor, "version": ver}
    finally:
        conn.close()


@router.post("/cows/{cow_number}/release")
def release_insem_cow(farm_id: str, cow_number: str, body: ClaimBody, request: Request):
    require_farm_access(request, farm_id, allow_worker=True)
    wdate = _parse_date(body.work_date)
    cow = _clean(cow_number)
    dev = _clean(body.device_id)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        if dev and not body.force:
            cur.execute("DELETE FROM cow_work_claims WHERE farm_id=%s AND app_key='insem' AND work_date=%s AND cow_number=%s AND device_id=%s;", (farm_id, wdate, cow, dev))
        else:
            cur.execute("DELETE FROM cow_work_claims WHERE farm_id=%s AND app_key='insem' AND work_date=%s AND cow_number=%s;", (farm_id, wdate, cow))
        cur.execute("UPDATE insem_candidates SET status=CASE WHEN status='in_progress' THEN 'pending' ELSE status END, updated_at=NOW() WHERE farm_id=%s AND work_date=%s AND cow_number=%s;", (farm_id, wdate, cow))
        ver = _bump(cur, farm_id)
        conn.commit()
        return {"ok": True, "version": ver}
    finally:
        conn.close()


class RecordInsemBody(BaseModel):
    work_date: str | None = None
    company: str
    bull_id: str
    bull_name: str | None = None
    is_beef: bool = False
    is_sexed: bool = False
    inseminator_name: str | None = None
    insem_code: str | None = None
    notes: str | None = None
    keep_open_for_second_bull: bool = False


@router.post("/cows/{cow_number}/record")
def record_insemination(farm_id: str, cow_number: str, body: RecordInsemBody, request: Request):
    sess = require_farm_access(request, farm_id, allow_worker=True)
    wdate = _parse_date(body.work_date)
    cow = _clean(cow_number)
    comp = _normalize_company(body.company) or ("בשר" if body.is_beef else "שיאון")
    bid = _clean(body.bull_id)
    if not bid:
        raise HTTPException(status_code=400, detail="נא לבחור פר")
    actor = _clean(body.inseminator_name) or sess.get("label") or "מזריע"

    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        criteria, _, _ = load_farm_criteria(cur, farm_id)

        cur.execute("SELECT * FROM bull_catalog WHERE farm_id=%s AND bull_id=%s LIMIT 1;", (farm_id, bid))
        bull = cur.fetchone()
        bname = _clean(body.bull_name) or (bull["bull_name"] if bull else bid)
        is_beef = body.is_beef or bool(bull and bull.get("is_beef")) or bid == "66667"

        # Compute live embryo ECM + inbreeding
        embryo_ecm = None
        inb_pct = None
        crit_passed = True
        crit_note = ""
        if bull and not is_beef:
            cur.execute("SELECT * FROM cow_pedigree_merits WHERE farm_id=%s AND farm_tag=%s;", (farm_id, cow))
            cow_m = cur.fetchone() or {"farm_tag": cow}
            if cow_m.get("ecm_bv") is not None and bull.get("ecm_bv") is not None:
                embryo_ecm = round((float(cow_m["ecm_bv"]) + float(bull["ecm_bv"])) / 2.0, 1)
            cur.execute("SELECT bull_id, bull_name, sire_id, sire_name, mgs_id, mgs_name FROM bull_catalog WHERE farm_id=%s;", (farm_id,))
            all_b = [dict(x) for x in cur.fetchall()]
            cur.execute("SELECT farm_tag, gov_id, dam_gov_id, sire_id, sire_name, mgs_id, mgs_name FROM cow_pedigree_merits WHERE farm_id=%s;", (farm_id,))
            all_c = [dict(x) for x in cur.fetchall()]
            ped = PedigreeEngine(all_b, all_c)
            inb_pct = ped.pair_pct(cow, bid, bname)
            ev = evaluate_pairing(cow_m, bull, criteria, inb_pct)
            crit_passed = ev["passed"]
            crit_note = "; ".join(ev["fail_reasons"])

        cur.execute("SELECT candidate_id, insem_count, source, group_num, lactation FROM insem_candidates WHERE farm_id=%s AND work_date=%s AND cow_number=%s;", (farm_id, wdate, cow))
        cand = cur.fetchone()
        cand_id = cand["candidate_id"] if cand else None
        now_time = dt.datetime.now(IL_TZ).time().replace(microsecond=0)

        cur.execute("""
            INSERT INTO insem_executions (
                farm_id, candidate_id, work_date, insem_time, cow_number, company,
                bull_id, bull_name, is_beef, is_sexed, inseminator_name,
                embryo_ecm_bv, inbreeding_pct, criteria_passed, criteria_note, notes, created_by
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NULLIF(%s,''), NULLIF(%s,''), %s)
            RETURNING exec_id::text AS exec_id;
        """, (
            farm_id, cand_id, wdate, now_time, cow, comp, bid, bname, is_beef,
            bool(body.is_sexed), actor, embryo_ecm, inb_pct, crit_passed, crit_note,
            _clean(body.notes), actor,
        ))
        exec_id = cur.fetchone()["exec_id"]

        # Write immediately to events_ledger (using current UTC timestamp so multi-bull/day never collides)
        cur.execute("SELECT animal_uuid FROM animals WHERE farm_tag=%s ORDER BY updated_at DESC LIMIT 1;", (cow,))
        ar = cur.fetchone()
        if ar:
            next_insem_num = str((cand.get("insem_count") or 0) + 1) if cand and cand.get("insem_count") is not None else ""
            ev_payload = {
                "event_type": "הזרעות",
                "fields": {
                    "תאריך הזרעה": wdate.isoformat(),
                    "שעת הזרעה": now_time.strftime("%H:%M:%S"),
                    "זיהוי בן בקר": cow,
                    "מספר פר": bid,
                    "שם פר": bname,
                    "מס הזר": next_insem_num,
                    "שם מזריע": actor,
                    "חברה": comp,
                    "זרמה ממוינת": "כן" if body.is_sexed else "לא",
                    "סיבת הגשה": (cand.get("source") if cand else "אפליקציית מזריע"),
                    "קוד מזריע": _clean(body.insem_code),
                    "הערות": _clean(body.notes),
                },
                "source_app": "BakAI-II Inseminator",
            }
            cur.execute("""
                INSERT INTO events_ledger (animal_uuid, event_category, event_date, source_system, payload)
                VALUES (%s, 'INSEM', %s, 'APP_INSEM', %s);
            """, (ar["animal_uuid"], dt.datetime.now(dt.timezone.utc), Json(ev_payload)))

        # Queue NOA outbox
        cur.execute("""
            INSERT INTO noa_insem_outbox (
                farm_id, exec_id, cow_number, work_date, company, bull_id, bull_name, inseminator_name, status
            ) VALUES (%s, %s::uuid, %s, %s, %s, %s, %s, %s, 'pending');
        """, (farm_id, exec_id, cow, wdate, comp, bid, bname, actor))

        if not body.keep_open_for_second_bull:
            cur.execute("""
                UPDATE insem_candidates
                SET status = 'completed',
                    insem_company = %s,
                    chosen_bull_id = %s,
                    chosen_bull_name = %s,
                    is_beef = %s,
                    recorded_by = %s,
                    recorded_at = NOW(),
                    updated_at = NOW()
                WHERE farm_id=%s AND work_date=%s AND cow_number=%s;
            """, (comp, bid, bname, is_beef, actor, farm_id, wdate, cow))
            cur.execute("DELETE FROM cow_work_claims WHERE farm_id=%s AND app_key='insem' AND work_date=%s AND cow_number=%s;", (farm_id, wdate, cow))

        ver = _bump(cur, farm_id)
        conn.commit()
        return {
            "ok": True,
            "exec_id": exec_id,
            "cow_number": cow,
            "bull_id": bid,
            "bull_name": bname,
            "embryo_ecm_bv": embryo_ecm,
            "inbreeding_pct": inb_pct,
            "version": ver,
        }
    finally:
        conn.close()
