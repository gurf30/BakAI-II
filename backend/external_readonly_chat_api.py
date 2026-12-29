"""Dedicated External Read-Only Stateless Service Interface for BakAI-II Chat Engine.

Design & Security Guarantees:
- Generic for any active BakAI-II farm (pilot: Gurfinkel 0320013).
- Dedicated BakAI-II service keys stored hashed (SHA-256) in central `service_api_keys` table;
  each key maps server-side to exactly ONE `farm_id` and `scope='readonly_chat'`.
- Valid ONLY on `POST /api/external/v1/farms/{farm_id}/chat` (never accepted on `/ask`, portal, or admin APIs).
- Zero farm selection accepted from request body (`extra="forbid"`) or question text;
  path `{farm_id}` must strictly match the key's bound `farm_id` (mismatch -> HTTP 403).
- Runs `ask_bakai_chat_v2(..., stateless=True, allowed_tools=...)` with an explicit positive
  allowlist of read-only herd/operational tools only — no chat_sessions/chat_messages persistence,
  no memory/report/incident/app/insem side effects, and no access to private farmer chat memory.
- Per-key sliding-window minute rate limit + daily quota (HTTP 429 with Retry-After).
- Zero external vendor dependency (100% autonomous BakAI-II service interface).
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from backend.auth import get_core_conn, get_current_user
from backend.chat_engine_v2 import EXTERNAL_READONLY_TOOL_ALLOWLIST, ask_bakai_chat_v2
from backend.chat_vet_tools import check_farm_data_freshness

logger = logging.getLogger("bakai.external_readonly_chat")

router = APIRouter(tags=["external_readonly_chat"])

SERVICE_SCOPE_READONLY_CHAT = "readonly_chat"
DEFAULT_RATE_LIMIT_PER_MIN = 10
DEFAULT_DAILY_LIMIT = 200
DEFAULT_DEADLINE_SEC = 45.0

_SCHEMA_READY = False
_SCHEMA_LOCK = threading.Lock()
_RATE_LOCK = threading.Lock()
_MINUTE_WINDOWS: dict[str, deque[float]] = {}


def _hash_service_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def ensure_service_keys_schema(conn) -> None:
    global _SCHEMA_READY
    if _SCHEMA_READY:
        return
    with _SCHEMA_LOCK:
        if _SCHEMA_READY:
            return
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS service_api_keys (
                    key_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    farm_id VARCHAR(20) NOT NULL,
                    label VARCHAR(120) NOT NULL DEFAULT '',
                    key_hash CHAR(64) NOT NULL UNIQUE,
                    key_hint VARCHAR(32) NOT NULL DEFAULT '',
                    scope VARCHAR(40) NOT NULL DEFAULT 'readonly_chat',
                    rate_limit_per_min INTEGER NOT NULL DEFAULT 10,
                    daily_limit INTEGER NOT NULL DEFAULT 200,
                    is_active BOOLEAN NOT NULL DEFAULT TRUE,
                    expires_at TIMESTAMPTZ,
                    requests_count BIGINT NOT NULL DEFAULT 0,
                    daily_count INTEGER NOT NULL DEFAULT 0,
                    daily_window_date DATE,
                    last_used_at TIMESTAMPTZ,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_svc_keys_farm_active
                    ON service_api_keys (farm_id, is_active);
                """
            )
        conn.commit()
        _SCHEMA_READY = True


def create_service_api_key(
    farm_id: str,
    label: str = "External Read-Only Chat Key",
    *,
    rate_limit_per_min: int = DEFAULT_RATE_LIMIT_PER_MIN,
    daily_limit: int = DEFAULT_DAILY_LIMIT,
    expires_days: int | None = None,
) -> dict[str, Any]:
    """Create a farm-scoped read-only chat service key in central Neon DB (returns plain key once)."""
    fid = str(farm_id or "").strip()
    if not fid or fid.upper() == "MAIN":
        raise ValueError("Valid farm_id is required")
    rpm = max(1, min(int(rate_limit_per_min), 120))
    dlim = max(1, min(int(daily_limit), 10000))

    plain_key = f"bksvc_{fid}_{secrets.token_urlsafe(24)}"
    key_hash = _hash_service_key(plain_key)
    key_hint = f"{plain_key[:12]}...{plain_key[-4:]}"

    conn = get_core_conn()
    try:
        ensure_service_keys_schema(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT farm_id FROM farms WHERE farm_id = %s AND is_active = TRUE", (fid,))
            if not cur.fetchone():
                raise ValueError(f"Active farm '{fid}' not found")
            if expires_days is not None and int(expires_days) > 0:
                cur.execute(
                    """
                    INSERT INTO service_api_keys
                        (farm_id, label, key_hash, key_hint, scope, rate_limit_per_min, daily_limit, expires_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, NOW() + (%s || ' days')::interval)
                    RETURNING key_id::text AS key_id, farm_id, label, key_hint, scope, rate_limit_per_min, daily_limit, expires_at, created_at
                    """,
                    (fid, label[:120], key_hash, key_hint, SERVICE_SCOPE_READONLY_CHAT, rpm, dlim, int(expires_days)),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO service_api_keys
                        (farm_id, label, key_hash, key_hint, scope, rate_limit_per_min, daily_limit)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    RETURNING key_id::text AS key_id, farm_id, label, key_hint, scope, rate_limit_per_min, daily_limit, expires_at, created_at
                    """,
                    (fid, label[:120], key_hash, key_hint, SERVICE_SCOPE_READONLY_CHAT, rpm, dlim),
                )
            row = dict(cur.fetchone())
        conn.commit()
        row["plain_key"] = plain_key
        if row.get("expires_at"):
            row["expires_at"] = row["expires_at"].isoformat()
        if row.get("created_at"):
            row["created_at"] = row["created_at"].isoformat()
        return row
    finally:
        conn.close()


def revoke_service_api_key(key_id: str) -> bool:
    conn = get_core_conn()
    try:
        ensure_service_keys_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE service_api_keys SET is_active = FALSE WHERE key_id = %s::uuid",
                (key_id,),
            )
            ok = cur.rowcount > 0
        conn.commit()
        return ok
    finally:
        conn.close()


def _extract_service_key(request: Request) -> str:
    hdr = (request.headers.get("x-service-key") or "").strip()
    if hdr:
        return hdr
    auth = (request.headers.get("authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        cand = auth[7:].strip()
        if cand.startswith("bksvc_"):
            return cand
    return ""


def _check_minute_rate_limit(key_id: str, limit_per_min: int) -> int | None:
    """Return Retry-After seconds if per-minute limit is exceeded, else None."""
    now = time.monotonic()
    with _RATE_LOCK:
        dq = _MINUTE_WINDOWS.setdefault(key_id, deque())
        while dq and (now - dq[0]) >= 60.0:
            dq.popleft()
        if len(dq) >= limit_per_min:
            wait_sec = max(1, int(60.0 - (now - dq[0])) + 1)
            return wait_sec
        dq.append(now)
        return None


def _authenticate_and_meter_service_key(request: Request, requested_farm_id: str) -> dict[str, Any]:
    raw_key = _extract_service_key(request)
    if not raw_key:
        raise HTTPException(status_code=401, detail="Missing service key (provide X-Service-Key header)")

    path_farm = str(requested_farm_id or "").strip()
    if not path_farm or path_farm.upper() == "MAIN":
        raise HTTPException(status_code=403, detail="Invalid target farm_id")

    kh = _hash_service_key(raw_key)
    today_utc = datetime.now(timezone.utc).date()

    conn = get_core_conn()
    try:
        ensure_service_keys_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT key_id::text AS key_id, farm_id, label, key_hash, scope,
                       rate_limit_per_min, daily_limit, is_active, expires_at,
                       daily_count, daily_window_date
                FROM service_api_keys
                WHERE key_hash = %s
                LIMIT 1
                """,
                (kh,),
            )
            row = cur.fetchone()
            if not row or not hmac.compare_digest(str(row["key_hash"]), kh):
                raise HTTPException(status_code=401, detail="Invalid service key")
            if not row["is_active"]:
                raise HTTPException(status_code=401, detail="Service key is inactive or revoked")
            if row["scope"] != SERVICE_SCOPE_READONLY_CHAT:
                raise HTTPException(status_code=403, detail="Service key scope is not permitted for this endpoint")
            if row["expires_at"] is not None:
                cur.execute("SELECT NOW() > %s AS expired", (row["expires_at"],))
                if cur.fetchone()["expired"]:
                    raise HTTPException(status_code=401, detail="Service key expired")

            bound_farm = str(row["farm_id"]).strip()
            if bound_farm != path_farm:
                raise HTTPException(
                    status_code=403,
                    detail="Service key is strictly restricted to its assigned farm",
                )

            cur.execute("SELECT farm_id FROM farms WHERE farm_id = %s AND is_active = TRUE", (bound_farm,))
            if not cur.fetchone():
                raise HTTPException(status_code=403, detail="Target farm is inactive or unknown")

            key_id = str(row["key_id"])
            rpm = max(1, int(row["rate_limit_per_min"] or DEFAULT_RATE_LIMIT_PER_MIN))
            dlim = max(1, int(row["daily_limit"] or DEFAULT_DAILY_LIMIT))

            retry_after = _check_minute_rate_limit(key_id, rpm)
            if retry_after is not None:
                raise HTTPException(
                    status_code=429,
                    detail=f"Rate limit exceeded ({rpm} requests/min per service key)",
                    headers={"Retry-After": str(retry_after)},
                )

            cur_daily = int(row["daily_count"] or 0) if row["daily_window_date"] == today_utc else 0
            if cur_daily >= dlim:
                raise HTTPException(
                    status_code=429,
                    detail=f"Daily quota exceeded ({dlim} requests/day per service key)",
                    headers={"Retry-After": "3600"},
                )

            cur.execute(
                """
                UPDATE service_api_keys
                SET requests_count = requests_count + 1,
                    daily_count = CASE WHEN daily_window_date = %s THEN daily_count + 1 ELSE 1 END,
                    daily_window_date = %s,
                    last_used_at = NOW()
                WHERE key_id = %s::uuid
                """,
                (today_utc, today_utc, key_id),
            )
        conn.commit()
        return {
            "key_id": key_id,
            "farm_id": bound_farm,
            "label": str(row["label"] or ""),
            "rate_limit_per_min": rpm,
            "daily_limit": dlim,
        }
    finally:
        conn.close()


class ExternalReadOnlyChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(..., min_length=1, max_length=2000)
    provider: str | None = Field(default=None, max_length=40)


class CreateServiceKeyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    farm_id: str = Field(..., min_length=1, max_length=20)
    label: str = Field(default="External Read-Only Chat Key", max_length=120)
    rate_limit_per_min: int = Field(default=DEFAULT_RATE_LIMIT_PER_MIN, ge=1, le=120)
    daily_limit: int = Field(default=DEFAULT_DAILY_LIMIT, ge=1, le=10000)
    expires_days: int | None = Field(default=None, ge=1, le=3650)


def _extract_compact_freshness(farm_id: str) -> dict[str, Any]:
    try:
        raw = check_farm_data_freshness(farm_id=farm_id)
        if not isinstance(raw, dict):
            return {}
        feeds = raw.get("feeds") if isinstance(raw.get("feeds"), dict) else {}
        latest_dates: dict[str, str] = {}
        for k, v in feeds.items():
            if isinstance(v, dict) and v.get("latest_date"):
                latest_dates[k] = str(v["latest_date"])
            elif isinstance(v, str) and v:
                latest_dates[k] = v
        out: dict[str, Any] = {}
        if latest_dates:
            out["latest_dates"] = latest_dates
            out["as_of_date"] = max(latest_dates.values())
        if raw.get("checked_at"):
            out["checked_at"] = str(raw["checked_at"])
        return out
    except Exception as exc:
        logger.warning("Freshness lookup failed for external chat farm %s: %s", farm_id, exc)
        return {}


@router.post("/api/external/v1/farms/{farm_id}/chat")
def external_readonly_farm_chat(farm_id: str, req: ExternalReadOnlyChatRequest, request: Request):
    """Stateless, read-only, single-farm external chat endpoint authenticated strictly by BakAI-II service key."""
    key_info = _authenticate_and_meter_service_key(request, farm_id)
    bound_farm_id = key_info["farm_id"]

    q = (req.question or "").strip()
    if not q:
        raise HTTPException(status_code=400, detail="Question must not be empty")

    allowlist = set(EXTERNAL_READONLY_TOOL_ALLOWLIST)
    if bound_farm_id == "155100":
        allowlist.add("get_avidan_reports_data")

    freshness = _extract_compact_freshness(bound_farm_id)
    ro_directive = (
        f"=== ממשק שירות חיצוני לקריאה בלבד (Read-Only Stateless) — משק {bound_farm_id} בלבד ===\n"
        "1. יש לך גישה לקריאת נתוני משק זה בלבד. אם השאלה מבקשת נתונים על רפת אחרת — סרב בנימוס וציין שהמפתח מוגבל למשק זה בלבד.\n"
        "2. זהו ממשק קריאה בלבד ללא שמירת שיחה וללא פעולות כתיבה: אם מבקשים לשמור הערה, ליצור דוח, לשנות הגדרות, לפתוח תקלה או לעדכן נתונים — סרב בבירור והסבר שזהו ממשק קריאה בלבד ולא נשמרה שום רשומה.\n"
        "3. בכל תשובה על מצבת עדר או נתוני חליבה/בריאות, ציין במפורש את תאריך הנתונים העדכני (למשל מהכלים או מתאריך הנתונים האחרון)."
    )

    try:
        res = ask_bakai_chat_v2(
            question=q,
            farm_id=bound_farm_id,
            session_id=None,
            channel="api_readonly",
            attachments=None,
            user_role="farm_viewer_ai",
            studio_mode=False,
            on_event=None,
            provider=req.provider,
            app_context=None,
            stateless=True,
            allowed_tools=frozenset(allowlist),
            deadline_sec=DEFAULT_DEADLINE_SEC,
            extra_system_instruction=ro_directive,
        )
    except Exception as exc:
        logger.exception("External readonly chat failed for farm %s: %s", bound_farm_id, exc)
        return JSONResponse(
            status_code=503,
            content={
                "ok": False,
                "farm_id": bound_farm_id,
                "error": "Chat engine temporarily unavailable",
                "read_only": True,
                "stateless": True,
            },
        )

    return {
        "ok": not bool(res.get("recoverable")),
        "farm_id": bound_farm_id,
        "question": q,
        "answer": res.get("answer") or "",
        "data_as_of": freshness,
        "tools_used": res.get("tools_used") or [],
        "read_only": True,
        "stateless": True,
        "engine": res.get("engine") or "v2",
        "verified": bool(res.get("verified")),
    }


@router.get("/api/admin/service-keys")
def admin_list_service_keys(request: Request, farm_id: str | None = None):
    user = get_current_user(request)
    if user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super-admin access required")
    conn = get_core_conn()
    try:
        ensure_service_keys_schema(conn)
        with conn.cursor() as cur:
            if farm_id:
                cur.execute(
                    """
                    SELECT key_id::text AS key_id, farm_id, label, key_hint, scope,
                           rate_limit_per_min, daily_limit, is_active, expires_at,
                           requests_count, daily_count, daily_window_date, last_used_at, created_at
                    FROM service_api_keys WHERE farm_id = %s ORDER BY created_at DESC
                    """,
                    (str(farm_id).strip(),),
                )
            else:
                cur.execute(
                    """
                    SELECT key_id::text AS key_id, farm_id, label, key_hint, scope,
                           rate_limit_per_min, daily_limit, is_active, expires_at,
                           requests_count, daily_count, daily_window_date, last_used_at, created_at
                    FROM service_api_keys ORDER BY created_at DESC LIMIT 200
                    """
                )
            rows = [dict(r) for r in cur.fetchall()]
            for r in rows:
                for k in ("expires_at", "last_used_at", "created_at", "daily_window_date"):
                    if r.get(k) is not None:
                        r[k] = str(r[k])
            return {"keys": rows}
    finally:
        conn.close()


@router.post("/api/admin/service-keys")
def admin_create_service_key(body: CreateServiceKeyBody, request: Request):
    user = get_current_user(request)
    if user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super-admin access required")
    try:
        return create_service_api_key(
            farm_id=body.farm_id,
            label=body.label,
            rate_limit_per_min=body.rate_limit_per_min,
            daily_limit=body.daily_limit,
            expires_days=body.expires_days,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/api/admin/service-keys/{key_id}/revoke")
def admin_revoke_service_key(key_id: str, request: Request):
    user = get_current_user(request)
    if user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super-admin access required")
    ok = revoke_service_api_key(key_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Service key not found")
    return {"ok": True, "key_id": key_id, "is_active": False}
