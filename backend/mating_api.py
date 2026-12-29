"""BakAI-II Mating Management API (/api/farms/{farm_id}/mating/*)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from psycopg2.extras import Json
from pydantic import BaseModel

from backend.auth import require_farm_access, resolve_farm_db_conn
from backend.mating_engine import (
    PedigreeEngine,
    evaluate_pairing,
    import_noa_excel_bytes,
    invalidate_mating_catalog_cache,
    load_farm_criteria,
    parse_and_sync_prion_html,
    recompute_all_matings,
    sync_sion_board_live,
)

router = APIRouter(prefix="/api/farms/{farm_id}/mating", tags=["mating"])


def _bump(cur, farm_id: str) -> int:
    cur.execute("""
        INSERT INTO app_state_versions (farm_id, app_key, version, updated_at)
        VALUES (%s, 'mating', 1, NOW())
        ON CONFLICT (farm_id, app_key) DO UPDATE SET
            version = app_state_versions.version + 1,
            updated_at = NOW()
        RETURNING version;
    """, (farm_id,))
    return int(cur.fetchone()["version"])


@router.get("/recommendations")
def list_mating_recommendations(
    farm_id: str,
    request: Request,
    search: str | None = None,
    beef_only: bool = False,
):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT r.farm_tag, r.gov_id, r.group_num, r.lactation,
                   r.cow_pi, r.cow_milk_bv, r.cow_ecm_bv,
                   r.sion_bulls, r.fertility_bulls, r.beef_recommended, r.beef_reasons,
                   r.best_sion_bull_id, r.best_sion_bull_name,
                   r.best_fertility_bull_id, r.best_fertility_bull_name,
                   r.computed_at,
                   cpm.sire_name, cpm.mgs_name, cpm.dam_gov_id,
                   COALESCE(ls.last_insemination_no, la.insem_count, 0) AS insem_no,
                   COALESCE(ls.days_pregnant, 0) AS days_pregnant,
                   COALESCE(ls.days_since_insemination, 0) AS days_since_insemination,
                   la.gynecological_status
            FROM mating_recommendations r
            LEFT JOIN cow_pedigree_merits cpm
              ON cpm.farm_id = r.farm_id AND cpm.farm_tag = r.farm_tag
            LEFT JOIN animals a
              ON a.farm_tag = r.farm_tag AND a.herd_status = 'ACTIVE'
            LEFT JOIN LATERAL (
                SELECT
                    NULLIF(e.payload->>'last_insemination_no', '')::int AS last_insemination_no,
                    NULLIF(e.payload->>'days_pregnant', '')::int AS days_pregnant,
                    NULLIF(e.payload->>'days_since_insemination', '')::int AS days_since_insemination
                FROM events_ledger e
                WHERE e.animal_uuid = a.animal_uuid AND e.event_category = 'HERD_SNAPSHOT'
                ORDER BY e.event_date DESC
                LIMIT 1
            ) ls ON TRUE
            LEFT JOIN LATERAL (
                SELECT m.insem_count, m.gynecological_status
                FROM afimilk_daily_metrics m
                WHERE m.farm_tag = r.farm_tag
                ORDER BY m.report_date DESC, m.report_at DESC
                LIMIT 1
            ) la ON TRUE
            WHERE r.farm_id = %s
            ORDER BY CASE WHEN r.farm_tag ~ '^[0-9]+$' THEN r.farm_tag::bigint ELSE 999999 END, r.farm_tag;
        """, (farm_id,))
        rows = []
        for row in cur.fetchall():
            d = dict(row)
            d["computed_at"] = d["computed_at"].isoformat() if d.get("computed_at") else None
            for nf in ("cow_pi", "cow_milk_bv", "cow_ecm_bv"):
                if d.get(nf) is not None:
                    d[nf] = float(d[nf])
            dp = int(d.get("days_pregnant") or 0)
            di = int(d.get("days_since_insemination") or 0)
            ins = int(d.get("insem_no") or 0)
            gyn = str(d.get("gynecological_status") or "").strip()
            d["insem_no"] = ins
            d["days_pregnant"] = dp
            d["days_since_insemination"] = di
            if dp > 0:
                d["repro_status"] = f"הרה {dp}י׳"
            elif gyn:
                short_gyn = (
                    gyn.replace("לאחר המלטה", "א. המל׳")
                    .replace("אחר המלטה", "א. המל׳")
                    .replace("אבחון הריון", "הרה")
                    .replace("בהמתנה להזרעה", "פתוחה")
                )
                d["repro_status"] = f"{short_gyn} ({di}י׳)" if (di > 0 and "הוז" in short_gyn) else short_gyn
            elif di > 0:
                d["repro_status"] = f"הוז׳ ({di}י׳)"
            elif ins == 0:
                d["repro_status"] = "פתוחה"
            else:
                d["repro_status"] = "—"
            if beef_only and not d.get("beef_recommended"):
                continue
            if search:
                q = search.strip().lower()
                if q not in str(d.get("farm_tag") or "").lower() and q not in str(d.get("group_num") or "").lower():
                    continue
            rows.append(d)
        return {"farm_id": farm_id, "count": len(rows), "recommendations": rows}
    finally:
        conn.close()


@router.get("/pair-check")
def check_single_pair(farm_id: str, cow: str, bull: str, request: Request):
    """Evaluate any custom (cow, bull) pairing on the fly with exact inbreeding% and criteria check."""
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        criteria, _, _ = load_farm_criteria(cur, farm_id)
        cur.execute("SELECT * FROM bull_catalog WHERE farm_id=%s;", (farm_id,))
        all_bulls = [dict(r) for r in cur.fetchall()]
        cur.execute("SELECT * FROM cow_pedigree_merits WHERE farm_id=%s;", (farm_id,))
        all_cows = [dict(r) for r in cur.fetchall()]

        target_cow = next((c for c in all_cows if str(c["farm_tag"]) == cow.strip()), None)
        if not target_cow:
            target_cow = {"farm_tag": cow.strip(), "pi_score": None, "ecm_bv": None, "milk_bv": None}

        bq = bull.strip().lower()
        target_bull = next((b for b in all_bulls if str(b["bull_id"]) == bull.strip() or str(b["bull_name"]).lower() == bq), None)
        if not target_bull:
            raise HTTPException(status_code=404, detail=f"פר {bull} לא נמצא בקטלוג")

        ped = PedigreeEngine(all_bulls, all_cows)
        inb = ped.pair_pct(cow.strip(), str(target_bull["bull_id"]), target_bull.get("bull_name"))
        ev = evaluate_pairing(target_cow, target_bull, criteria, inb)
        return {"cow": cow.strip(), "pairing": ev}
    finally:
        conn.close()


@router.get("/bulls")
def list_mating_bulls(farm_id: str, request: Request, company: str | None = None, on_board_only: bool = False):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        clauses = ["farm_id = %s"]
        params: list[Any] = [farm_id]
        if company and company != "all":
            clauses.append("company = %s")
            params.append(company)
        if on_board_only:
            clauses.append("on_board = TRUE")
        cur.execute(f"""
            SELECT bull_id, bull_name, company, is_dairy, is_beef, is_active, on_board, is_sexed,
                   sire_name, mgs_name, milk_bv, fat_pct_bv, protein_pct_bv, ecm_bv, pi_score,
                   fertility_index, scs_score, calving_ease, in_stock, source, raw_payload, updated_at
            FROM bull_catalog
            WHERE {' AND '.join(clauses)}
            ORDER BY on_board DESC, is_beef ASC, pi_score DESC NULLS LAST, bull_name
            LIMIT 400;
        """, params)
        rows = []
        for r in cur.fetchall():
            d = dict(r)
            for k in ("milk_bv", "fat_pct_bv", "protein_pct_bv", "ecm_bv", "pi_score", "fertility_index", "scs_score", "calving_ease"):
                if d.get(k) is not None:
                    d[k] = float(d[k])
            d["updated_at"] = d["updated_at"].isoformat() if d.get("updated_at") else None
            rp = d.get("raw_payload") or {}
            d["price"] = rp.get("price")
            d["sion_pool"] = rp.get("sion_pool")
            d["naab"] = rp.get("naab")
            rows.append(d)
        return {"farm_id": farm_id, "bulls": rows}
    finally:
        conn.close()


class UpdateBullBody(BaseModel):
    on_board: bool | None = None
    in_stock: bool | None = None
    is_sexed: bool | None = None
    company: str | None = None
    price: float | None = None


@router.put("/bulls/{bull_id}")
def update_bull_flags(farm_id: str, bull_id: str, body: UpdateBullBody, request: Request):
    require_farm_access(request, farm_id, allow_worker=False)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute("SELECT raw_payload FROM bull_catalog WHERE farm_id=%s AND bull_id=%s;", (farm_id, bull_id))
        r = cur.fetchone()
        if not r:
            raise HTTPException(status_code=404, detail="פר לא נמצא")
        rp = dict(r.get("raw_payload") or {})
        if body.price is not None:
            rp["price"] = body.price
        cur.execute("""
            UPDATE bull_catalog
            SET on_board = COALESCE(%s, on_board),
                in_stock = COALESCE(%s, in_stock),
                is_sexed = COALESCE(%s, is_sexed),
                company = COALESCE(%s, company),
                raw_payload = %s,
                updated_at = NOW()
            WHERE farm_id=%s AND bull_id=%s;
        """, (body.on_board, body.in_stock, body.is_sexed, body.company, Json(rp), farm_id, bull_id))
        _bump(cur, farm_id)
        conn.commit()
        invalidate_mating_catalog_cache(farm_id)
        return {"ok": True, "bull_id": bull_id}
    finally:
        conn.close()


@router.get("/criteria")
def get_mating_criteria(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_worker=True, allow_viewer=True)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        crit, perion_url, sion_url = load_farm_criteria(cur, farm_id)
        return {"farm_id": farm_id, "criteria": crit, "perion_board_url": perion_url, "sion_board_url": sion_url}
    finally:
        conn.close()


class CriteriaBody(BaseModel):
    criteria: dict[str, Any]
    perion_board_url: str | None = None
    sion_board_url: str | None = None
    recalculate_now: bool = True


@router.put("/criteria")
def update_mating_criteria(farm_id: str, body: CriteriaBody, request: Request):
    sess = require_farm_access(request, farm_id, allow_worker=False)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO mating_criteria (farm_id, criteria_json, perion_board_url, sion_board_url, updated_by)
            VALUES (%s, %s, NULLIF(%s,''), COALESCE(NULLIF(%s,''), 'https://akol.co.il/SionFin/Bulls/Read'), %s)
            ON CONFLICT (farm_id) DO UPDATE SET
                criteria_json = EXCLUDED.criteria_json,
                perion_board_url = COALESCE(EXCLUDED.perion_board_url, mating_criteria.perion_board_url),
                sion_board_url = COALESCE(EXCLUDED.sion_board_url, mating_criteria.sion_board_url),
                updated_by = EXCLUDED.updated_by,
                updated_at = NOW();
        """, (farm_id, Json(body.criteria), (body.perion_board_url or "").strip(), (body.sion_board_url or "").strip(), sess.get("label") or "admin"))
        _bump(cur, farm_id)
        conn.commit()
        stats = recompute_all_matings(conn, farm_id) if body.recalculate_now else None
        return {"ok": True, "recomputed": stats}
    finally:
        conn.close()


@router.post("/recalculate")
def trigger_recalculate_matings(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_worker=False)
    conn = resolve_farm_db_conn(farm_id)
    try:
        stats = recompute_all_matings(conn, farm_id)
        cur = conn.cursor()
        _bump(cur, farm_id)
        conn.commit()
        return {"ok": True, "stats": stats}
    finally:
        conn.close()


@router.post("/sync-sion")
def trigger_sync_sion(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_worker=False)
    conn = resolve_farm_db_conn(farm_id)
    try:
        cur = conn.cursor()
        _, _, sion_url = load_farm_criteria(cur, farm_id)
        res = sync_sion_board_live(conn, farm_id, sion_url)
        stats = recompute_all_matings(conn, farm_id)
        _bump(cur, farm_id)
        conn.commit()
        invalidate_mating_catalog_cache(farm_id)
        return {"ok": True, **res, "recomputed": stats}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"שגיאה במשיכת לוח שיאון: {exc}")
    finally:
        conn.close()


@router.post("/sync-prion")
async def trigger_sync_prion(
    farm_id: str,
    request: Request,
    share_url: str | None = Form(default=None),
    board_file: UploadFile | None = File(default=None),
):
    require_farm_access(request, farm_id, allow_worker=False)
    conn = resolve_farm_db_conn(farm_id)
    try:
        payload_txt = ""
        if board_file is not None:
            payload_txt = (await board_file.read()).decode("utf-8", errors="ignore")
        elif share_url and share_url.strip():
            payload_txt = share_url.strip()
        else:
            cur = conn.cursor()
            _, saved_url, _ = load_farm_criteria(cur, farm_id)
            if not saved_url:
                raise HTTPException(status_code=400, detail="נא להזין קישור שיתוף של פריון או להעלות קובץ HTML")
            payload_txt = saved_url
        res = parse_and_sync_prion_html(conn, farm_id, payload_txt)
        stats = recompute_all_matings(conn, farm_id)
        return {"ok": True, **res, "recomputed": stats}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"שגיאה בעדכון לוח פריון: {exc}")
    finally:
        conn.close()


@router.post("/upload-estimates")
async def upload_noa_estimates(
    farm_id: str,
    request: Request,
    kind: str = Form(...),
    excel_file: UploadFile = File(...),
):
    require_farm_access(request, farm_id, allow_worker=False)
    if kind not in ("bulls", "cows"):
        raise HTTPException(status_code=400, detail="kind חייב להיות bulls או cows")
    raw = await excel_file.read()
    conn = resolve_farm_db_conn(farm_id)
    try:
        res = import_noa_excel_bytes(conn, farm_id, kind, raw)
        stats = recompute_all_matings(conn, farm_id)
        return {"ok": True, **res, "recomputed": stats}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"שגיאה בקליטת האקסל: {exc}")
    finally:
        conn.close()
