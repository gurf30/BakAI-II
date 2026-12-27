"""Human-in-the-Loop Automated Bug Triage & Safe-Fix Pipeline for BakAI-II.

Triggered automatically in background when a farm chat logs an incident via
`report_farm_issue_to_main` (or manually from BakAI Main):
1. Gathers factual DB state scoped strictly to the incident's farm/topic.
2. Produces a structured Gemini Pro root-cause analysis & fix proposal:
   - `tier1_safe_data`: whitelisted, deterministic operational/mapping repairs
     (only applied after explicit super_admin approval!).
   - `tier2_code_pr`: structured engineering fix brief + optional GitHub Issue /
     workflow_dispatch when `GITHUB_TOKEN` is configured.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Any
from urllib.parse import urlunparse

import httpx

from backend.auth import ensure_auth_schema, get_core_conn, invalidate_farm_cache, resolve_farm_db_conn

logger = logging.getLogger("bakai.triage")

_TRIAGE_LOCK = threading.Lock()
_TRIAGE_SCHEMA_READY = False
GITHUB_REPO = (os.getenv("GITHUB_REPO") or "gurf30/BakAI-II").strip()


def ensure_triage_schema(conn=None) -> None:
    global _TRIAGE_SCHEMA_READY
    if _TRIAGE_SCHEMA_READY:
        return
    with _TRIAGE_LOCK:
        if _TRIAGE_SCHEMA_READY:
            return
        own = conn is None
        if own:
            conn = get_core_conn()
        try:
            ensure_auth_schema(conn)
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS bakai_incident_proposals (
                        proposal_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        incident_id UUID NOT NULL REFERENCES bakai_system_incidents(incident_id) ON DELETE CASCADE,
                        tier VARCHAR(32) NOT NULL DEFAULT 'tier2_code_pr'
                            CHECK (tier IN ('tier1_safe_data', 'tier2_code_pr')),
                        root_cause TEXT NOT NULL DEFAULT '',
                        proposed_summary TEXT NOT NULL DEFAULT '',
                        target_files JSONB NOT NULL DEFAULT '[]'::jsonb,
                        safe_action VARCHAR(64),
                        action_params JSONB NOT NULL DEFAULT '{}'::jsonb,
                        antigravity_prompt TEXT NOT NULL DEFAULT '',
                        github_issue_url TEXT,
                        status VARCHAR(32) NOT NULL DEFAULT 'pending_approval'
                            CHECK (status IN ('pending_approval', 'approved_applied', 'github_dispatched', 'rejected', 'failed')),
                        approved_by TEXT,
                        apply_log TEXT,
                        created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
                        updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
                    );

                    CREATE INDEX IF NOT EXISTS idx_triage_incident
                        ON bakai_incident_proposals (incident_id, created_at DESC);
                    """
                )
            conn.commit()
            _TRIAGE_SCHEMA_READY = True
        finally:
            if own:
                conn.close()


def _collect_incident_diagnostics(inc: dict[str, Any]) -> dict[str, Any]:
    """Read-only diagnostic context from Neon strictly matching the incident category."""
    diag: dict[str, Any] = {"incident_id": inc["incident_id"], "farm_id": inc.get("farm_id")}
    fid = str(inc.get("farm_id") or "").strip()
    txt = f"{inc.get('endpoint') or ''} {inc.get('error_message') or ''} {json.dumps(inc.get('sample_details') or {}, ensure_ascii=False)}".lower()

    if not fid:
        return diag

    try:
        conn = resolve_farm_db_conn(fid)
    except Exception as exc:
        diag["db_error"] = str(exc)
        return diag

    try:
        with conn.cursor() as cur:
            if any(w in txt for w in ("מזריע", "הזרעה", "insem", "noa_insem")):
                cur.execute(
                    """
                    SELECT ex.work_date::text, ex.cow_number, ex.inseminator_name,
                           ex.inseminator_noa_code, r.item_name AS code_owner_name
                    FROM insem_executions ex
                    LEFT JOIN farm_reference_rows r
                      ON r.table_key = 'inseminators' AND TRIM(r.item_code) = TRIM(ex.inseminator_noa_code)
                    WHERE ex.farm_id = %s
                      AND ex.inseminator_noa_code IS NOT NULL
                      AND TRIM(COALESCE(ex.inseminator_name, '')) <> ''
                      AND TRIM(COALESCE(r.item_name, '')) <> TRIM(COALESCE(ex.inseminator_name, ''))
                    ORDER BY ex.work_date DESC
                    LIMIT 15
                    """,
                    (fid,),
                )
                diag["insem_code_mismatches"] = [dict(r) for r in cur.fetchall()]
    except Exception as exc:
        diag["diag_query_note"] = str(exc)
    finally:
        conn.close()
    return diag


def _ask_gemini_triage(inc: dict[str, Any], diag: dict[str, Any]) -> dict[str, Any]:
    """Use Gemini to classify root cause, safe Tier-1 action (if applicable), and Tier-2 engineering brief."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    mismatches = diag.get("insem_code_mismatches") or []

    # Deterministic fast path when known safe Tier-1 mismatch is clearly observed
    if mismatches:
        cows = ", ".join(f"#{m['cow_number']} ({m['work_date']})" for m in mismatches[:8])
        return {
            "tier": "tier1_safe_data",
            "root_cause": f"נמצאו {len(mismatches)} רשומות הזרעה עם אי־התאמה בין שם המזריע לקוד המזריע לנעה: {cows}.",
            "proposed_summary": f"סנכרון בטוח של עמודת קוד המזריע לנעה (`inseminator_noa_code`) בטבלאות ההזרעה עבור משק {inc.get('farm_id')} בהתאם לשם המזריע המוגדר ברשומה.",
            "target_files": ["backend/insem_api.py", "frontend/insem.html"],
            "safe_action": "sync_insem_noa_codes",
            "action_params": {"farm_id": inc.get("farm_id")},
            "antigravity_prompt": (
                f"תקן ובדוק את פענוח קוד המזריע ב-backend/insem_api.py וב-frontend/insem.html "
                f"עבור משק {inc.get('farm_id')} בעקבות תקלה {inc['incident_id']}: {inc.get('error_message')}"
            ),
        }

    if not api_key:
        return {
            "tier": "tier2_code_pr",
            "root_cause": str(inc.get("error_message") or "תקלת מערכת פתוחה"),
            "proposed_summary": "בדיקת קוד האפליקציה והכנת תיקון מבוקר (PR) בפריסה.",
            "target_files": [],
            "safe_action": None,
            "action_params": {},
            "antigravity_prompt": f"בדוק ותקן את התקלה ב-BakAI-II: {inc.get('error_message')} ({inc.get('endpoint')})",
        }

    prompt = (
        "אתה ארכיטקט בקאי-2 (FastAPI + PostgreSQL + HTML/JS). נתח את התקלה הבאה והפק הצעת טיפול קצרה ומובנית ב־JSON בלבד:\n"
        f"תקלה: {json.dumps(inc, ensure_ascii=False, default=str)[:2500]}\n"
        f"ממצאי דיאגנוסטיקה חיים: {json.dumps(diag, ensure_ascii=False, default=str)[:1500]}\n\n"
        "פעולות אוטומטיות מאושרות ל־Tier 1 בלבד (`safe_action`): "
        "['sync_insem_noa_codes', 'invalidate_farm_cache', null].\n"
        "החזר אובייקט JSON תקין בדיוק עם המפתחות:\n"
        "{\n"
        '  "tier": "tier1_safe_data" או "tier2_code_pr",\n'
        '  "root_cause": "הסבר תמציתי בעברית של מה שנראה בנתונים (בלי לנחש עובדות לא קיימות)",\n'
        '  "proposed_summary": "תיאור ברור ומעשי בעברית של התיקון המוצע לאישור שגיא",\n'
        '  "target_files": ["נתיבי קבצים רלוונטיים ב־BakAI-II אם ידועים"],\n'
        '  "safe_action": "אחד מהערכים ברשימה או null",\n'
        '  "antigravity_prompt": "פרומפט מדויק ומוכן להדבקה עבור Antigravity לתיקון הקוד"\n'
        "}"
    )
    headers = {"Content-Type": "application/json", "X-goog-api-key": api_key}
    for model_path in ("models/gemini-3.1-pro-preview", "models/gemini-3-flash-preview"):
        url = urlunparse(("https", "generativelanguage.googleapis.com", f"/v1beta/{model_path}:generateContent", "", "", ""))
        try:
            r = httpx.post(
                url,
                headers=headers,
                json={
                    "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
                },
                timeout=20.0,
            )
            if r.status_code == 200:
                cands = r.json().get("candidates") or []
                parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
                raw_txt = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
                parsed = json.loads(raw_txt)
                if isinstance(parsed, dict):
                    sa = parsed.get("safe_action")
                    if sa not in ("sync_insem_noa_codes", "invalidate_farm_cache", None):
                        sa = None
                    tier = "tier1_safe_data" if sa else "tier2_code_pr"
                    return {
                        "tier": tier,
                        "root_cause": str(parsed.get("root_cause") or inc.get("error_message") or "")[:1200],
                        "proposed_summary": str(parsed.get("proposed_summary") or "")[:1200],
                        "target_files": [str(x)[:120] for x in (parsed.get("target_files") or [])[:8]],
                        "safe_action": sa,
                        "action_params": {"farm_id": inc.get("farm_id")} if inc.get("farm_id") else {},
                        "antigravity_prompt": str(parsed.get("antigravity_prompt") or "")[:2000],
                    }
        except Exception as exc:
            logger.warning("Gemini triage parse failed on %s: %s", model_path, exc)
            continue

    return {
        "tier": "tier2_code_pr",
        "root_cause": str(inc.get("error_message") or "תקלה פתוחה"),
        "proposed_summary": "יש לבדוק את הקוד סביב נקודת הקצה שדווחה ולהכין תיקון.",
        "target_files": [],
        "safe_action": None,
        "action_params": {},
        "antigravity_prompt": f"בדוק ותקן את התקלה ב-BakAI-II: {inc.get('error_message')} ({inc.get('endpoint')})",
    }


def triage_incident(incident_id: str, force: bool = False) -> dict[str, Any]:
    """Run or fetch structured triage + repair proposal for one incident."""
    conn = get_core_conn()
    try:
        ensure_triage_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT incident_id::text AS incident_id, source, farm_id, endpoint,
                       error_code, error_message, page_url, occurrence_count, status, sample_details
                FROM bakai_system_incidents
                WHERE incident_id = %s::uuid
                """,
                (incident_id,),
            )
            inc = cur.fetchone()
            if not inc:
                raise ValueError("Incident not found")
            inc_d = dict(inc)
            if not force:
                cur.execute(
                    """
                    SELECT proposal_id::text AS proposal_id, incident_id::text AS incident_id,
                           tier, root_cause, proposed_summary, target_files, safe_action,
                           action_params, antigravity_prompt, github_issue_url, status,
                           approved_by, apply_log, created_at, updated_at
                    FROM bakai_incident_proposals
                    WHERE incident_id = %s::uuid
                    ORDER BY created_at DESC
                    LIMIT 1
                    """,
                    (incident_id,),
                )
                existing = cur.fetchone()
                if existing:
                    return dict(existing)
    finally:
        conn.close()

    diag = _collect_incident_diagnostics(inc_d)
    prop = _ask_gemini_triage(inc_d, diag)

    conn2 = get_core_conn()
    try:
        with conn2.cursor() as cur:
            cur.execute(
                """
                INSERT INTO bakai_incident_proposals (
                    incident_id, tier, root_cause, proposed_summary, target_files,
                    safe_action, action_params, antigravity_prompt, status
                )
                VALUES (%s::uuid, %s, %s, %s, %s::jsonb, %s, %s::jsonb, %s, 'pending_approval')
                RETURNING proposal_id::text AS proposal_id, incident_id::text AS incident_id,
                          tier, root_cause, proposed_summary, target_files, safe_action,
                          action_params, antigravity_prompt, github_issue_url, status,
                          approved_by, apply_log, created_at, updated_at
                """,
                (
                    incident_id,
                    prop["tier"],
                    prop["root_cause"],
                    prop["proposed_summary"],
                    json.dumps(prop.get("target_files") or [], ensure_ascii=False),
                    prop.get("safe_action"),
                    json.dumps(prop.get("action_params") or {}, ensure_ascii=False),
                    prop.get("antigravity_prompt") or "",
                ),
            )
            saved = dict(cur.fetchone())
            cur.execute(
                "UPDATE bakai_system_incidents SET status = 'acknowledged' WHERE incident_id = %s::uuid AND status = 'open'",
                (incident_id,),
            )
        conn2.commit()
        return saved
    finally:
        conn2.close()


def schedule_background_triage(incident_id: str) -> None:
    """Kick off non-blocking triage whenever a farm chat logs a new incident."""
    def _worker() -> None:
        try:
            triage_incident(incident_id, force=False)
        except Exception as exc:
            logger.debug("Background triage skipped/failed for %s: %s", incident_id, exc)
    threading.Thread(target=_worker, daemon=True).start()


def _exec_sync_insem_noa_codes(farm_id: str) -> str:
    """Safe whitelisted Tier-1 repair: sync mismatched inseminator_noa_code to match inseminator_name."""
    from backend.insem_api import resolve_inseminator_noa_code

    conn = resolve_farm_db_conn(farm_id)
    updated = []
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT ex.exec_id::text AS exec_id, ex.cow_number, ex.work_date::text,
                       ex.inseminator_name, ex.inseminator_noa_code, r.item_name AS code_owner
                FROM insem_executions ex
                LEFT JOIN farm_reference_rows r
                  ON r.table_key = 'inseminators' AND TRIM(r.item_code) = TRIM(ex.inseminator_noa_code)
                WHERE ex.farm_id = %s
                  AND TRIM(COALESCE(ex.inseminator_name, '')) <> ''
                  AND TRIM(COALESCE(r.item_name, '')) <> TRIM(COALESCE(ex.inseminator_name, ''))
                """,
                (farm_id,),
            )
            rows = cur.fetchall()
            for row in rows:
                code, _ = resolve_inseminator_noa_code(cur, farm_id, row["inseminator_name"])
                if code and code != str(row.get("inseminator_noa_code") or "").strip():
                    cur.execute(
                        "UPDATE insem_executions SET inseminator_noa_code = %s WHERE exec_id = %s::uuid",
                        (code, row["exec_id"]),
                    )
                    cur.execute(
                        "UPDATE noa_insem_outbox SET inseminator_noa_code = %s, updated_at = NOW() WHERE exec_id = %s::uuid",
                        (code, row["exec_id"]),
                    )
                    updated.append(f"#{row['cow_number']} ({row['work_date']}: {row.get('inseminator_noa_code')} -> {code})")
        conn.commit()
    finally:
        conn.close()
    return f"סונכרנו {len(updated)} רשומות: {', '.join(updated)}" if updated else "לא נמצאו רשומות הזרעה פתוחות לסנכרון."


def _dispatch_github_issue_and_workflow(inc: dict[str, Any], prop: dict[str, Any]) -> tuple[str | None, str]:
    """Create a real GitHub tracking issue + optionally dispatch bakai-auto-fix workflow if GITHUB_TOKEN exists."""
    gh_tok = (os.getenv("GITHUB_TOKEN") or "").strip()
    if not gh_tok:
        return None, "לא הוגדר GITHUB_TOKEN בענן; הפרומפט המוכן נשמר להפעלה מיידית מול Antigravity."

    headers = {
        "Authorization": f"Bearer {gh_tok}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    title = f"[BakAI Auto-Triage] {str(inc.get('farm_id') or 'Core')}: {str(inc.get('error_message') or '')[:90]}"
    body = (
        f"### תקלה ממוקד BakAI-II\n"
        f"- **מזהה:** `{inc['incident_id']}`\n"
        f"- **רפת:** `{inc.get('farm_id') or 'כללי'}`\n"
        f"- **נקודת קצה:** `{inc.get('endpoint')}`\n\n"
        f"### אבחון:\n{prop.get('root_cause') or ''}\n\n"
        f"### הצעת תיקון:\n{prop.get('proposed_summary') or ''}\n\n"
        f"### פרומפט לתיקון:\n```\n{prop.get('antigravity_prompt') or ''}\n```\n"
    )
    issue_url = None
    notes = []
    try:
        r = httpx.post(
            f"https://api.github.com/repos/{GITHUB_REPO}/issues",
            headers=headers,
            json={"title": title, "body": body, "labels": ["bakai-auto-fix"]},
            timeout=15.0,
        )
        if 200 <= r.status_code < 300:
            issue_url = r.json().get("html_url")
            notes.append(f"נפתחה פניית GitHub: {issue_url}")
        else:
            notes.append(f"שגיאת GitHub Issue HTTP {r.status_code}: {r.text[:160]}")
    except Exception as exc:
        notes.append(f"שגיאה בפתיחת GitHub Issue: {exc}")

    try:
        w = httpx.post(
            f"https://api.github.com/repos/{GITHUB_REPO}/actions/workflows/bakai-auto-fix.yml/dispatches",
            headers=headers,
            json={
                "ref": "main",
                "inputs": {
                    "incident_id": str(inc["incident_id"]),
                    "farm_id": str(inc.get("farm_id") or ""),
                    "issue_url": str(issue_url or ""),
                },
            },
            timeout=12.0,
        )
        if 200 <= w.status_code < 300:
            notes.append("הופעל GitHub Workflow (bakai-auto-fix)")
    except Exception:
        pass
    return issue_url, " · ".join(notes)


def approve_and_apply_proposal(proposal_id: str, actor_label: str = "שגיא (מנהל-על)") -> dict[str, Any]:
    """Execute an approved Tier-1 safe repair OR dispatch Tier-2 GitHub PR/Issue workflow."""
    conn = get_core_conn()
    try:
        ensure_triage_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT p.*, i.farm_id, i.endpoint, i.error_message, i.sample_details
                FROM bakai_incident_proposals p
                JOIN bakai_system_incidents i ON i.incident_id = p.incident_id
                WHERE p.proposal_id = %s::uuid
                """,
                (proposal_id,),
            )
            row = cur.fetchone()
            if not row:
                raise ValueError("Proposal not found")
            prop = dict(row)
    finally:
        conn.close()

    sa = prop.get("safe_action")
    params = prop.get("action_params") or {}
    farm_id = str(params.get("farm_id") or prop.get("farm_id") or "").strip()
    new_status = "approved_applied"
    apply_log = ""
    gh_url = prop.get("github_issue_url")

    if prop["tier"] == "tier1_safe_data" and sa:
        if sa == "sync_insem_noa_codes" and farm_id:
            apply_log = _exec_sync_insem_noa_codes(farm_id)
        elif sa == "invalidate_farm_cache":
            invalidate_farm_cache(farm_id or None)
            apply_log = f"נוקה מטמון מערכת לרפת {farm_id or 'כלל הרפתות'}."
        else:
            apply_log = f"בוצעה פעולה מאושרת ({sa})."
    else:
        gh_url, apply_log = _dispatch_github_issue_and_workflow(prop, prop)
        new_status = "github_dispatched" if gh_url else "approved_applied"

    conn2 = get_core_conn()
    try:
        with conn2.cursor() as cur:
            cur.execute(
                """
                UPDATE bakai_incident_proposals
                SET status = %s, approved_by = %s, apply_log = %s, github_issue_url = COALESCE(%s, github_issue_url), updated_at = NOW()
                WHERE proposal_id = %s::uuid
                RETURNING proposal_id::text AS proposal_id, incident_id::text AS incident_id, status, apply_log, github_issue_url
                """,
                (new_status, actor_label, apply_log, gh_url, proposal_id),
            )
            upd = dict(cur.fetchone())
            if prop["tier"] == "tier1_safe_data":
                cur.execute(
                    """
                    UPDATE bakai_system_incidents
                    SET status = 'resolved', resolved_at = NOW(), resolved_note = %s
                    WHERE incident_id = %s::uuid
                    """,
                    (f"Auto-Fix Approved ({actor_label}): {apply_log}"[:500], str(prop["incident_id"])),
                )
        conn2.commit()
        return {"ok": True, **upd}
    finally:
        conn2.close()


def reject_proposal(proposal_id: str, actor_label: str = "שגיא") -> dict[str, Any]:
    conn = get_core_conn()
    try:
        ensure_triage_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE bakai_incident_proposals SET status = 'rejected', approved_by = %s, updated_at = NOW() WHERE proposal_id = %s::uuid RETURNING proposal_id::text AS proposal_id, status",
                (actor_label, proposal_id),
            )
            row = cur.fetchone()
        conn.commit()
        if not row:
            raise ValueError("Proposal not found")
        return {"ok": True, **dict(row)}
    finally:
        conn.close()


def list_proposals_for_incidents(incident_ids: list[str]) -> dict[str, dict[str, Any]]:
    if not incident_ids:
        return {}
    conn = get_core_conn()
    try:
        ensure_triage_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT DISTINCT ON (incident_id)
                       proposal_id::text AS proposal_id, incident_id::text AS incident_id,
                       tier, root_cause, proposed_summary, target_files, safe_action,
                       antigravity_prompt, github_issue_url, status, approved_by, apply_log, created_at
                FROM bakai_incident_proposals
                WHERE incident_id = ANY(%s::uuid[])
                ORDER BY incident_id, created_at DESC
                """,
                (incident_ids,),
            )
            return {r["incident_id"]: dict(r) for r in cur.fetchall()}
    finally:
        conn.close()
