from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any

import psycopg2
from psycopg2 import pool as pg_pool
from dotenv import load_dotenv
from fastapi import HTTPException, Request
from psycopg2.extras import RealDictCursor

load_dotenv(".env.local")
load_dotenv()

COOKIE_NAME = "bakai_session"
MAIN_COOKIE_NAME = "bakai_main_session"
DEVICE_COOKIE_NAME = "bakai_device_id"
SESSION_TTL_SECONDS = 30 * 24 * 3600  # 30 days
IDLE_LOCK_SECONDS = 3600              # 1 hour inactivity -> screen lock
IDLE_LOGOUT_SECONDS = 4 * 3600        # 4 hours inactivity -> auto logout
ALLOWED_ROLES = ("super_admin", "farm_admin", "farm_worker", "farm_viewer_ai")
SAFE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"

_AUTH_SCHEMA_READY = False
_USER_ACTIVE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_USER_CACHE_LOCK = threading.Lock()
_DEVICE_CACHE: dict[tuple[str, str], tuple[float, dict[str, Any] | None]] = {}
_DEVICE_TOUCHED_AT: dict[tuple[str, str], float] = {}
_DEVICE_CACHE_LOCK = threading.Lock()
_FARM_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_FARM_CACHE_LOCK = threading.Lock()
_FARM_SCHEMA_READY: set[str] = set()
_FARM_SCHEMA_LOCK = threading.Lock()
_POOLS: dict[str, pg_pool.ThreadedConnectionPool] = {}
_POOL_LOCK = threading.Lock()
_CONN_LAST_USED: dict[int, float] = {}


def invalidate_auth_cache(code_id: str | None = None) -> None:
    with _USER_CACHE_LOCK:
        if code_id:
            _USER_ACTIVE_CACHE.pop(str(code_id), None)
        else:
            _USER_ACTIVE_CACHE.clear()


def invalidate_farm_cache(farm_id: str | None = None) -> None:
    with _FARM_CACHE_LOCK:
        if farm_id:
            _FARM_CACHE.pop(str(farm_id), None)
        else:
            _FARM_CACHE.clear()


def ensure_farm_core_schema(conn, farm_id: str | None = None, force: bool = False) -> dict[str, Any]:
    """Idempotently initialize core BakAI-II farm tables from database/farm_schema.sql."""
    fid = (farm_id or "").strip()
    if not force and fid:
        with _FARM_SCHEMA_LOCK:
            if fid in _FARM_SCHEMA_READY:
                return {"initialized": True, "applied_sql": False}
    applied = False
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        needs_apply = bool(force)
        if not needs_apply:
            cur.execute("SELECT to_regclass('public.cattle_master_state') AS core_tbl, to_regclass('public.animals') AS animals_tbl")
            row = cur.fetchone() or {}
            needs_apply = (row.get("core_tbl") is None) or (row.get("animals_tbl") is None)
        if needs_apply:
            schema_path = Path(__file__).resolve().parent.parent / "database" / "farm_schema.sql"
            if not schema_path.exists():
                raise HTTPException(status_code=500, detail=f"Missing schema file: {schema_path}")
            sql_script = schema_path.read_text(encoding="utf-8-sig")
            cur.execute(sql_script)
            conn.commit()
            applied = True
        cur.execute("SELECT COUNT(*) AS cnt FROM information_schema.tables WHERE table_schema = 'public'")
        tables_count = int((cur.fetchone() or {}).get("cnt") or 0)
    if fid:
        with _FARM_SCHEMA_LOCK:
            _FARM_SCHEMA_READY.add(fid)
    return {"initialized": True, "applied_sql": applied, "tables_count": tables_count}


def _default_db_url() -> str:
    url = os.getenv("DATABASE_URL") or os.getenv("NEON_DATABASE_URL")
    if not url:
        raise HTTPException(status_code=500, detail="DATABASE_URL is not configured")
    return url


def get_auth_secret() -> bytes:
    """Return signing key for session cookies from BAKAI_AUTH_SECRET or stable fallback."""
    raw = os.getenv("BAKAI_AUTH_SECRET", "").strip()
    if raw:
        return raw.encode("utf-8")
    # Deterministic fallback across restarts when BAKAI_AUTH_SECRET is not explicitly set
    seed = os.getenv("DATABASE_URL") or "bakai-local-dev-secret"
    return hashlib.sha256(f"bakai-auth::{seed}".encode("utf-8")).digest()


class _PooledConn:
    """Proxy around a psycopg2 pooled connection so conn.close() returns it cleanly to the pool."""

    def __init__(self, pool_obj: pg_pool.ThreadedConnectionPool | None, raw_conn: Any):
        self._pool = pool_obj
        self._conn = raw_conn
        self._returned = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    def cursor(self, *args: Any, **kwargs: Any) -> Any:
        return self._conn.cursor(*args, **kwargs)

    def commit(self) -> Any:
        return self._conn.commit()

    def rollback(self) -> Any:
        return self._conn.rollback()

    def close(self) -> None:
        if self._returned:
            return
        self._returned = True
        if self._pool is None:
            _CONN_LAST_USED.pop(id(self._conn), None)
            try:
                if not self._conn.closed:
                    if not self._conn.autocommit:
                        try:
                            self._conn.rollback()
                        except Exception:
                            pass
                    self._conn.close()
            except Exception:
                pass
            return
        try:
            if not self._conn.closed:
                try:
                    if not self._conn.autocommit:
                        self._conn.rollback()
                except Exception:
                    pass
                _CONN_LAST_USED[id(self._conn)] = time.monotonic()
                self._pool.putconn(self._conn)
            else:
                _CONN_LAST_USED.pop(id(self._conn), None)
                self._pool.putconn(self._conn, close=True)
        except Exception:
            try:
                _CONN_LAST_USED.pop(id(self._conn), None)
                self._pool.putconn(self._conn, close=True)
            except Exception:
                pass

    def __enter__(self) -> "_PooledConn":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        if exc_type is not None:
            try:
                if not self._conn.closed and not self._conn.autocommit:
                    self._conn.rollback()
            except Exception:
                pass
        else:
            try:
                if not self._conn.closed and not self._conn.autocommit:
                    self._conn.commit()
            except Exception:
                pass


def _get_pool(dsn: str) -> pg_pool.ThreadedConnectionPool:
    with _POOL_LOCK:
        p = _POOLS.get(dsn)
        if p is None:
            p = pg_pool.ThreadedConnectionPool(
                minconn=1,
                maxconn=32,
                dsn=dsn,
                cursor_factory=RealDictCursor,
                connect_timeout=10,
                keepalives=1,
                keepalives_idle=25,
                keepalives_interval=10,
                keepalives_count=5,
            )
            _POOLS[dsn] = p
        return p


def _borrow_conn(dsn: str) -> _PooledConn:
    pool_obj = _get_pool(dsn)
    for attempt in range(4):
        try:
            raw = pool_obj.getconn()
        except pg_pool.PoolError:
            if attempt < 3:
                time.sleep(0.12)
                continue
            break
        if raw.closed:
            try:
                pool_obj.putconn(raw, close=True)
            except Exception:
                pass
            continue
        last_used = _CONN_LAST_USED.get(id(raw), 0.0)
        if last_used and (time.monotonic() - last_used) > 45.0:
            try:
                with raw.cursor() as cur:
                    cur.execute("SELECT 1")
                raw.rollback()
            except Exception:
                try:
                    _CONN_LAST_USED.pop(id(raw), None)
                    pool_obj.putconn(raw, close=True)
                except Exception:
                    pass
                continue
        _CONN_LAST_USED[id(raw)] = time.monotonic()
        return _PooledConn(pool_obj, raw)
    raw = psycopg2.connect(dsn, cursor_factory=RealDictCursor, connect_timeout=10)
    return _PooledConn(None, raw)


def get_core_conn():
    return _borrow_conn(_default_db_url())


def ensure_auth_schema(conn=None) -> None:
    """Idempotently create farms and access_codes tables and seed Farm 0320013."""
    global _AUTH_SCHEMA_READY
    if _AUTH_SCHEMA_READY:
        return
    own = conn is None
    if own:
        conn = get_core_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS farms (
                    farm_id VARCHAR(20) PRIMARY KEY,
                    farm_name TEXT NOT NULL,
                    db_env_var VARCHAR(64),
                    agent_api_key_hash CHAR(64),
                    logo_data_url TEXT,
                    is_active BOOLEAN NOT NULL DEFAULT TRUE,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );
                ALTER TABLE farms ADD COLUMN IF NOT EXISTS logo_data_url TEXT;
                ALTER TABLE farms ADD COLUMN IF NOT EXISTS farm_admin_idle_security BOOLEAN NOT NULL DEFAULT FALSE;

                INSERT INTO farms (farm_id, farm_name, is_active)
                VALUES ('0320013', 'רפת גורפינקל', TRUE)
                ON CONFLICT (farm_id) DO NOTHING;

                CREATE TABLE IF NOT EXISTS access_codes (
                    code_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    label TEXT NOT NULL,
                    role VARCHAR(32) NOT NULL CHECK (role IN ('super_admin', 'farm_admin', 'farm_worker', 'farm_viewer_ai')),
                    farm_id VARCHAR(20) REFERENCES farms(farm_id) ON DELETE CASCADE,
                    code_hash CHAR(64) NOT NULL UNIQUE,
                    code_hint VARCHAR(16),
                    is_active BOOLEAN NOT NULL DEFAULT TRUE,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
                    last_used_at TIMESTAMP WITH TIME ZONE,
                    expires_at TIMESTAMP WITH TIME ZONE,
                    allowed_apps JSONB
                );
                ALTER TABLE access_codes ADD COLUMN IF NOT EXISTS allowed_apps JSONB;

                CREATE INDEX IF NOT EXISTS idx_access_codes_farm_role
                    ON access_codes (farm_id, role, is_active);

                CREATE TABLE IF NOT EXISTS farm_devices (
                    device_id VARCHAR(80) NOT NULL,
                    farm_id VARCHAR(20) NOT NULL,
                    code_id UUID,
                    worker_name VARCHAR(120) NOT NULL DEFAULT '',
                    user_agent TEXT NOT NULL DEFAULT '',
                    is_blocked BOOLEAN NOT NULL DEFAULT FALSE,
                    first_seen_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
                    last_seen_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
                    PRIMARY KEY (device_id, farm_id)
                );
                CREATE INDEX IF NOT EXISTS idx_farm_devices_farm
                    ON farm_devices (farm_id, last_seen_at DESC);

                CREATE TABLE IF NOT EXISTS bakai_system_incidents (
                    incident_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    source VARCHAR(32) NOT NULL DEFAULT 'frontend',
                    farm_id VARCHAR(20),
                    endpoint TEXT NOT NULL,
                    error_code VARCHAR(64) NOT NULL DEFAULT '',
                    error_message TEXT NOT NULL DEFAULT '',
                    page_url TEXT,
                    occurrence_count INTEGER NOT NULL DEFAULT 1,
                    retry_exhausted_count INTEGER NOT NULL DEFAULT 0,
                    first_seen_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
                    last_seen_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
                    status VARCHAR(24) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'acknowledged', 'resolved')),
                    resolved_at TIMESTAMP WITH TIME ZONE,
                    resolved_note TEXT,
                    sample_details JSONB
                );

                CREATE UNIQUE INDEX IF NOT EXISTS idx_bakai_incidents_open_key
                    ON bakai_system_incidents (source, COALESCE(farm_id, ''), endpoint, error_code)
                    WHERE status = 'open';

                CREATE INDEX IF NOT EXISTS idx_bakai_incidents_status_seen
                    ON bakai_system_incidents (status, last_seen_at DESC);

                CREATE TABLE IF NOT EXISTS bakai_farm_heartbeats (
                    farm_id VARCHAR(20) PRIMARY KEY REFERENCES farms(farm_id) ON DELETE CASCADE,
                    machine_name TEXT,
                    repo_commit VARCHAR(64),
                    pending_count INTEGER NOT NULL DEFAULT 0,
                    icba_age_hours DOUBLE PRECISION,
                    icba_status VARCHAR(32),
                    tasks_json JSONB,
                    extra_json JSONB,
                    last_heartbeat_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
                );
            """)
        conn.commit()
        _AUTH_SCHEMA_READY = True
    finally:
        if own:
            conn.close()


def upsert_farm_heartbeat(
    *,
    farm_id: str,
    machine_name: str | None = None,
    repo_commit: str | None = None,
    pending_count: int = 0,
    icba_age_hours: float | None = None,
    icba_status: str | None = None,
    tasks_json: list[dict[str, Any]] | dict[str, Any] | None = None,
    extra_json: dict[str, Any] | None = None,
) -> dict[str, Any]:
    fid = "0320013" if str(farm_id or "").strip() == "320013" else str(farm_id or "").strip()
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO bakai_farm_heartbeats (
                    farm_id, machine_name, repo_commit, pending_count,
                    icba_age_hours, icba_status, tasks_json, extra_json, last_heartbeat_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, NOW())
                ON CONFLICT (farm_id) DO UPDATE SET
                    machine_name = COALESCE(NULLIF(EXCLUDED.machine_name, ''), bakai_farm_heartbeats.machine_name),
                    repo_commit = COALESCE(NULLIF(EXCLUDED.repo_commit, ''), bakai_farm_heartbeats.repo_commit),
                    pending_count = EXCLUDED.pending_count,
                    icba_age_hours = COALESCE(EXCLUDED.icba_age_hours, bakai_farm_heartbeats.icba_age_hours),
                    icba_status = COALESCE(NULLIF(EXCLUDED.icba_status, ''), bakai_farm_heartbeats.icba_status),
                    tasks_json = COALESCE(EXCLUDED.tasks_json, bakai_farm_heartbeats.tasks_json),
                    extra_json = COALESCE(EXCLUDED.extra_json, bakai_farm_heartbeats.extra_json),
                    last_heartbeat_at = NOW()
                RETURNING farm_id, machine_name, repo_commit, pending_count, icba_age_hours, icba_status, last_heartbeat_at
                """,
                (
                    fid,
                    (machine_name or "").strip()[:120] or None,
                    (repo_commit or "").strip()[:64] or None,
                    max(0, int(pending_count or 0)),
                    float(icba_age_hours) if icba_age_hours is not None else None,
                    (icba_status or "").strip()[:32] or None,
                    json.dumps(tasks_json, ensure_ascii=False, default=str) if tasks_json is not None else None,
                    json.dumps(extra_json, ensure_ascii=False, default=str) if extra_json is not None else None,
                ),
            )
            row = cur.fetchone()
        conn.commit()
        return dict(row) if row else {}
    finally:
        conn.close()


def record_system_incident(
    *,
    source: str,
    endpoint: str,
    error_code: str = "",
    error_message: str = "",
    farm_id: str | None = None,
    page_url: str | None = None,
    occurrences: int = 1,
    retry_exhausted: bool = False,
    sample_details: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Atomically record or increment an open system incident in central Neon DB."""
    src = (source or "frontend").strip()[:32] or "frontend"
    ep = (endpoint or "unknown").strip()[:300] or "unknown"
    ec = str(error_code or "")[:64]
    msg = str(error_message or "")[:800]
    fid = (str(farm_id).strip()[:20] if farm_id else None) or None
    if fid == "320013":
        fid = "0320013"
    pg = (str(page_url).strip()[:500] if page_url else None) or None
    occ = max(1, min(int(occurrences or 1), 500))
    exh = 1 if retry_exhausted else 0
    details_json = json.dumps(sample_details, ensure_ascii=False, default=str) if sample_details else None

    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO bakai_system_incidents (
                    source, farm_id, endpoint, error_code, error_message, page_url,
                    occurrence_count, retry_exhausted_count, sample_details
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (source, COALESCE(farm_id, ''), endpoint, error_code) WHERE status = 'open'
                DO UPDATE SET
                    error_message = COALESCE(NULLIF(EXCLUDED.error_message, ''), bakai_system_incidents.error_message),
                    page_url = COALESCE(EXCLUDED.page_url, bakai_system_incidents.page_url),
                    occurrence_count = bakai_system_incidents.occurrence_count + EXCLUDED.occurrence_count,
                    retry_exhausted_count = bakai_system_incidents.retry_exhausted_count + EXCLUDED.retry_exhausted_count,
                    last_seen_at = NOW(),
                    sample_details = COALESCE(EXCLUDED.sample_details, bakai_system_incidents.sample_details)
                RETURNING incident_id::text AS incident_id, source, farm_id, endpoint, error_code,
                          occurrence_count, retry_exhausted_count, status, first_seen_at, last_seen_at
                """,
                (src, fid, ep, ec, msg, pg, occ, exh, details_json),
            )
            row = cur.fetchone()
        conn.commit()
        return dict(row) if row else None
    finally:
        conn.close()


def normalize_code(code: str) -> str:
    return (code or "").strip()


def hash_code(code: str) -> str:
    return hashlib.sha256(normalize_code(code).encode("utf-8")).hexdigest()


def generate_access_code(prefix: str = "BAK") -> str:
    """Generate an easy-to-type code without ambiguous characters (0/O/1/I)."""
    part1 = "".join(secrets.choice(SAFE_ALPHABET) for _ in range(4))
    part2 = "".join(secrets.choice(SAFE_ALPHABET) for _ in range(4))
    part3 = "".join(secrets.choice(SAFE_ALPHABET) for _ in range(4))
    clean_prefix = "".join(ch for ch in prefix.upper() if ch.isalnum())[:8] or "BAK"
    return f"{clean_prefix}-{part1}-{part2}-{part3}"


def create_access_code_record(
    label: str,
    role: str,
    farm_id: str | None = None,
    plain_code: str | None = None,
    expires_days: int | None = None,
    allowed_apps: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if role not in ALLOWED_ROLES:
        raise HTTPException(status_code=400, detail=f"Invalid role: {role}")
    if role == "super_admin":
        farm_id = None
    elif not farm_id:
        raise HTTPException(status_code=400, detail="farm_id is required for farm_admin, farm_worker, and farm_viewer_ai")

    code_val = normalize_code(plain_code or "")
    if not code_val:
        prefix = "SUP" if role == "super_admin" else (farm_id or "BAK")
        code_val = generate_access_code(prefix=prefix)
    if len(code_val) < 6:
        raise HTTPException(status_code=400, detail="Access code must be at least 6 characters")

    digest = hash_code(code_val)
    hint = f"{code_val[:2]}••••{code_val[-1:]}" if len(code_val) <= 8 else f"{code_val[:4]}...{code_val[-3:]}"

    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            if farm_id:
                cur.execute("SELECT farm_id FROM farms WHERE farm_id = %s AND is_active = TRUE", (farm_id,))
                if not cur.fetchone():
                    raise HTTPException(status_code=404, detail=f"Active farm '{farm_id}' not found")
            cur.execute(
                """
                INSERT INTO access_codes (label, role, farm_id, code_hash, code_hint, expires_at, allowed_apps, metadata)
                VALUES (
                    %s, %s, %s, %s, %s,
                    CASE WHEN %s::int IS NOT NULL THEN NOW() + (%s || ' days')::interval ELSE NULL END,
                    %s::jsonb,
                    %s::jsonb
                )
                RETURNING code_id::text AS code_id, label, role, farm_id, code_hint, is_active, created_at, expires_at, allowed_apps, metadata
                """,
                (label.strip(), role, farm_id, digest, hint, expires_days, expires_days, json.dumps(allowed_apps) if allowed_apps else None, json.dumps(metadata or {})),
            )
            row = dict(cur.fetchone())
        conn.commit()
        row["plain_code"] = code_val
        return row
    finally:
        conn.close()


def verify_plain_code(code: str) -> dict[str, Any] | None:
    norm = normalize_code(code)
    if not norm:
        return None
    digest = hash_code(norm)
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT ac.code_id::text AS code_id, ac.label, ac.role, ac.farm_id,
                       f.farm_name, ac.is_active, ac.expires_at, ac.allowed_apps, ac.metadata
                FROM access_codes ac
                LEFT JOIN farms f ON f.farm_id = ac.farm_id
                WHERE ac.code_hash = %s
                """,
                (digest,),
            )
            row = cur.fetchone()
            if not row or not row["is_active"]:
                return None
            if row["expires_at"] is not None:
                cur.execute("SELECT NOW() > %s AS expired", (row["expires_at"],))
                if cur.fetchone()["expired"]:
                    return None
            if row["role"] != "super_admin":
                cur.execute("SELECT is_active FROM farms WHERE farm_id = %s", (row["farm_id"],))
                frow = cur.fetchone()
                if not frow or not frow["is_active"]:
                    return None
            cur.execute("UPDATE access_codes SET last_used_at = NOW() WHERE code_id = %s::uuid", (row["code_id"],))
        conn.commit()
        return dict(row)
    finally:
        conn.close()


def get_user_idle_policy(user_info: dict[str, Any] | None) -> dict[str, Any]:
    """Return server/client idle lock & logout policy for the authenticated user."""
    u = user_info or {}
    role = str(u.get("role") or "").strip()
    fid = str(u.get("farm_id") or "").strip()
    if fid == "320013":
        fid = "0320013"
    farm_flag = False
    if fid:
        fm = _get_farm_meta(fid)
        farm_flag = bool(fm and fm.get("farm_admin_idle_security"))
    if role == "super_admin":
        enabled = True
    elif role == "farm_admin":
        enabled = farm_flag
    else:
        enabled = False
    return {
        "enabled": enabled,
        "lock_after_seconds": IDLE_LOCK_SECONDS if enabled else 0,
        "logout_after_seconds": IDLE_LOGOUT_SECONDS if enabled else 0,
        "farm_admin_idle_security": farm_flag,
    }


def sign_session_token(
    user_info: dict[str, Any],
    ttl_seconds: int | None = None,
    *,
    preserve_exp: int | None = None,
) -> str:
    if preserve_exp is not None:
        exp = int(preserve_exp)
    elif ttl_seconds is not None:
        exp = int(time.time()) + int(ttl_seconds)
    else:
        pol = get_user_idle_policy(user_info)
        eff_ttl = IDLE_LOGOUT_SECONDS if pol["enabled"] else SESSION_TTL_SECONDS
        exp = int(time.time()) + eff_ttl
    payload = {
        "cid": user_info["code_id"],
        "role": user_info["role"],
        "fid": user_info.get("farm_id"),
        "lbl": user_info.get("label", ""),
        "exp": exp,
    }
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(get_auth_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def decode_session_token(token: str) -> dict[str, Any] | None:
    if not token or "." not in token:
        return None
    b64, sig = token.rsplit(".", 1)
    expected = hmac.new(get_auth_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    pad = "=" * (-len(b64) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(b64 + pad).decode("utf-8"))
    except Exception:
        return None
    if int(payload.get("exp", 0)) < int(time.time()):
        return None
    return payload


def _encode_signed_payload(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(get_auth_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def create_insem_share_token(
    farm_id: str,
    visit_date: str,
    company: str = "שיאון",
    ttl_seconds: int = 6 * 3600,
) -> tuple[str, int]:
    """Create a 6-hour HMAC-signed token scoped strictly to one farm & visit date insem work view."""
    exp = int(time.time()) + int(ttl_seconds)
    payload = {
        "typ": "insem_share",
        "fid": str(farm_id),
        "vd": str(visit_date),
        "cmp": str(company or "שיאון"),
        "exp": exp,
    }
    return _encode_signed_payload(payload), exp


def verify_insem_share_token(token: str) -> dict[str, Any] | None:
    payload = decode_session_token(token)
    if not payload or payload.get("typ") != "insem_share":
        return None
    return payload


def create_vet_share_token(
    farm_id: str,
    visit_date: str,
    ttl_seconds: int = 72 * 3600,
) -> tuple[str, int]:
    """Create a 72-hour HMAC-signed token with full Vet visit + cow-card permissions for one visit."""
    exp = int(time.time()) + int(ttl_seconds)
    payload = {
        "typ": "vet_share",
        "fid": str(farm_id),
        "vd": str(visit_date),
        "exp": exp,
    }
    return _encode_signed_payload(payload), exp


def verify_vet_share_token(token: str) -> dict[str, Any] | None:
    payload = decode_session_token(token)
    if not payload or payload.get("typ") != "vet_share":
        return None
    return payload


def create_hoof_share_token(
    farm_id: str,
    round_id: str = "",
    ttl_seconds: int = 7 * 24 * 3600,
) -> tuple[str, int]:
    """Create a 7-day HMAC-signed token for an external hoof trimmer (/app/hoof/?share=...)."""
    exp = int(time.time()) + int(ttl_seconds)
    payload = {
        "typ": "hoof_share",
        "fid": str(farm_id),
        "rid": str(round_id or ""),
        "exp": exp,
    }
    return _encode_signed_payload(payload), exp


def verify_hoof_share_token(token: str) -> dict[str, Any] | None:
    payload = decode_session_token(token)
    if not payload or payload.get("typ") != "hoof_share":
        return None
    return payload


def extract_token_from_request(request: Request) -> str | None:
    auth_hdr = request.headers.get("authorization", "")
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    path = str(request.url.path or "")
    if path.startswith("/api/admin/main"):
        return request.cookies.get(MAIN_COOKIE_NAME)
    return request.cookies.get(COOKIE_NAME)


def extract_device_id_from_request(request: Request) -> str:
    raw = (request.headers.get("x-bakai-device-id") or request.cookies.get(DEVICE_COOKIE_NAME) or "").strip()
    clean = "".join(ch for ch in raw if ch.isalnum() or ch in ("-", "_"))
    return clean[:80]


def invalidate_device_cache(device_id: str | None = None, farm_id: str | None = None) -> None:
    with _DEVICE_CACHE_LOCK:
        if device_id and farm_id:
            _DEVICE_CACHE.pop((device_id, farm_id), None)
            _DEVICE_TOUCHED_AT.pop((device_id, farm_id), None)
        elif device_id:
            for k in [k for k in _DEVICE_CACHE if k[0] == device_id]:
                _DEVICE_CACHE.pop(k, None)
                _DEVICE_TOUCHED_AT.pop(k, None)
        else:
            _DEVICE_CACHE.clear()
            _DEVICE_TOUCHED_AT.clear()


def _normalize_device_farm(farm_id: str | None, request: Request | None = None) -> str:
    fid = str(farm_id or "").strip()
    if not fid and request is not None:
        fid = str(request.query_params.get("farm") or "").strip()
    if fid == "320013":
        fid = "0320013"
    return fid or "GLOBAL"


def _get_device_record(device_id: str, farm_id: str) -> dict[str, Any] | None:
    if not device_id or not farm_id:
        return None
    key = (device_id, farm_id)
    now_m = time.monotonic()
    with _DEVICE_CACHE_LOCK:
        hit = _DEVICE_CACHE.get(key)
        if hit and (now_m - hit[0]) < 15.0:
            return dict(hit[1]) if hit[1] else None
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT device_id, farm_id, code_id::text AS code_id, worker_name, user_agent, is_blocked, first_seen_at, last_seen_at
                FROM farm_devices
                WHERE device_id = %s AND farm_id = %s
                """,
                (device_id, farm_id),
            )
            row = cur.fetchone()
        rec = dict(row) if row else None
        with _DEVICE_CACHE_LOCK:
            if len(_DEVICE_CACHE) > 500:
                _DEVICE_CACHE.clear()
            _DEVICE_CACHE[key] = (now_m, rec)
        return dict(rec) if rec else None
    finally:
        conn.close()


def touch_or_register_device(
    device_id: str,
    farm_id: str,
    code_id: str | None = None,
    worker_name: str | None = None,
    user_agent: str = "",
    force_db: bool = False,
) -> dict[str, Any] | None:
    """Record/update phone device presence and optional worker name for shared/generic worker codes."""
    clean_dev = "".join(ch for ch in str(device_id or "").strip() if ch.isalnum() or ch in ("-", "_"))[:80]
    clean_farm = "0320013" if str(farm_id or "").strip() == "320013" else (str(farm_id or "").strip() or "GLOBAL")
    if not clean_dev:
        return None
    key = (clean_dev, clean_farm)
    now_m = time.monotonic()
    if not force_db and worker_name is None:
        with _DEVICE_CACHE_LOCK:
            last_t = _DEVICE_TOUCHED_AT.get(key, 0.0)
            if (now_m - last_t) < 300.0:
                return None

    clean_name = " ".join(str(worker_name or "").split())[:100] if worker_name is not None else None
    clean_ua = str(user_agent or "").strip()[:300]
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO farm_devices (device_id, farm_id, code_id, worker_name, user_agent, last_seen_at)
                VALUES (%s, %s, %s::uuid, COALESCE(%s, ''), %s, NOW())
                ON CONFLICT (device_id, farm_id) DO UPDATE SET
                    code_id = COALESCE(EXCLUDED.code_id, farm_devices.code_id),
                    worker_name = CASE
                        WHEN %s IS NOT NULL THEN %s
                        ELSE farm_devices.worker_name
                    END,
                    user_agent = COALESCE(NULLIF(EXCLUDED.user_agent, ''), farm_devices.user_agent),
                    last_seen_at = NOW()
                RETURNING device_id, farm_id, code_id::text AS code_id, worker_name, user_agent, is_blocked, first_seen_at, last_seen_at
                """,
                (clean_dev, clean_farm, code_id or None, clean_name, clean_ua, clean_name, clean_name or ""),
            )
            row = cur.fetchone()
        conn.commit()
        rec = dict(row) if row else None
        with _DEVICE_CACHE_LOCK:
            _DEVICE_TOUCHED_AT[key] = now_m
            _DEVICE_CACHE[key] = (now_m, rec)
        return dict(rec) if rec else None
    except Exception:
        return None
    finally:
        conn.close()


_SHARED_CODE_KEYWORDS = (
    "אורח", "אורחים", "משפחה", "חברים", "שיתוף לצ'אט", "שיתוף לצ׳אט",
    "כללי", "qr", "פועלים", "פועל ", "נותן שירות", "shared", "guest", "public",
)


def is_shared_multi_user_code(user_dict: dict[str, Any] | None) -> bool:
    """Return True when an access code is shared by multiple people and MUST prompt for the user's name on a new device."""
    u = user_dict if isinstance(user_dict, dict) else {}
    role = str(u.get("role") or "")
    if role in ("super_admin", "farm_admin"):
        return False
    meta = u.get("metadata") or {}
    if isinstance(meta, dict):
        if meta.get("require_guest_name") or meta.get("shared_guest_link") or meta.get("shared_code"):
            return True
        if meta.get("named_worker") or meta.get("personal_code"):
            return False
    lbl = str(u.get("code_label") or u.get("label") or "").strip().lower()
    if any(k in lbl for k in _SHARED_CODE_KEYWORDS):
        return True
    return False


def _apply_device_identity(user_dict: dict[str, Any], request: Request) -> dict[str, Any]:
    meta = user_dict.get("metadata") or {}
    is_named = bool(isinstance(meta, dict) and meta.get("named_worker")) and user_dict.get("role") == "farm_worker"
    req_guest_name = is_shared_multi_user_code(user_dict)
    user_dict["auto_worker_name"] = is_named
    user_dict["require_guest_name"] = req_guest_name
    dev_id = extract_device_id_from_request(request)
    if not dev_id:
        return user_dict
    dev_farm = _normalize_device_farm(user_dict.get("farm_id"), request)
    dev = _get_device_record(dev_id, dev_farm)
    if dev and dev.get("is_blocked"):
        raise HTTPException(status_code=403, detail="מכשיר זה נחסם על ידי מנהל הרפת")
    user_dict["device_id"] = dev_id
    wname = str((dev or {}).get("worker_name") or "").strip()
    if is_named and (not wname or dev.get("code_id") != user_dict.get("code_id")):
        wname = str(user_dict.get("label") or "").strip()
    if wname:
        user_dict["device_worker_name"] = wname
        if user_dict.get("role") == "farm_worker":
            user_dict["code_label"] = user_dict.get("label")
            user_dict["label"] = wname
    if not dev or dev.get("code_id") != user_dict.get("code_id") or (is_named and not (dev or {}).get("worker_name")):
        ua = str(request.headers.get("user-agent") or "")
        touch_or_register_device(
            dev_id,
            dev_farm,
            code_id=user_dict.get("code_id"),
            worker_name=(wname if is_named else None),
            user_agent=ua,
            force_db=(dev is None or is_named),
        )
    else:
        touch_or_register_device(dev_id, dev_farm, code_id=user_dict.get("code_id"), user_agent=str(request.headers.get("user-agent") or ""))
    return user_dict


def list_farm_devices(farm_id: str | None = None) -> list[dict[str, Any]]:
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            if farm_id:
                fid = "0320013" if str(farm_id).strip() == "320013" else str(farm_id).strip()
                cur.execute(
                    """
                    SELECT fd.device_id, fd.farm_id, fd.code_id::text AS code_id,
                           COALESCE(ac.label, '') AS code_label, COALESCE(ac.role, '') AS code_role,
                           fd.worker_name, fd.user_agent, fd.is_blocked, fd.first_seen_at, fd.last_seen_at
                    FROM farm_devices fd
                    LEFT JOIN access_codes ac ON ac.code_id = fd.code_id
                    WHERE fd.farm_id = %s
                    ORDER BY fd.is_blocked ASC, fd.last_seen_at DESC
                    """,
                    (fid,),
                )
            else:
                cur.execute(
                    """
                    SELECT fd.device_id, fd.farm_id, fd.code_id::text AS code_id,
                           COALESCE(ac.label, '') AS code_label, COALESCE(ac.role, '') AS code_role,
                           fd.worker_name, fd.user_agent, fd.is_blocked, fd.first_seen_at, fd.last_seen_at
                    FROM farm_devices fd
                    LEFT JOIN access_codes ac ON ac.code_id = fd.code_id
                    ORDER BY fd.is_blocked ASC, fd.last_seen_at DESC
                    LIMIT 300
                    """
                )
            return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def toggle_farm_device_block(device_id: str, farm_id: str) -> dict[str, Any] | None:
    fid = "0320013" if str(farm_id).strip() == "320013" else str(farm_id).strip()
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE farm_devices
                SET is_blocked = NOT is_blocked
                WHERE device_id = %s AND farm_id = %s
                RETURNING device_id, farm_id, worker_name, is_blocked
                """,
                (device_id, fid),
            )
            row = cur.fetchone()
        conn.commit()
        invalidate_device_cache(device_id, fid)
        return dict(row) if row else None
    finally:
        conn.close()


def rename_farm_device(device_id: str, farm_id: str, worker_name: str) -> dict[str, Any] | None:
    fid = "0320013" if str(farm_id).strip() == "320013" else str(farm_id).strip()
    clean_name = " ".join(str(worker_name or "").split())[:100]
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE farm_devices
                SET worker_name = %s
                WHERE device_id = %s AND farm_id = %s
                RETURNING device_id, farm_id, worker_name, is_blocked
                """,
                (clean_name, device_id, fid),
            )
            row = cur.fetchone()
        conn.commit()
        invalidate_device_cache(device_id, fid)
        return dict(row) if row else None
    finally:
        conn.close()


def get_current_user(request: Request) -> dict[str, Any]:
    """Authenticate cookie/Bearer session or X-Access-Code header and verify code is active in Neon."""
    access_hdr = (request.headers.get("x-access-code") or "").strip()
    if access_hdr:
        info = verify_plain_code(access_hdr)
        if not info:
            raise HTTPException(status_code=401, detail="Invalid or inactive X-Access-Code")
        return _apply_device_identity(dict(info), request)

    tok = extract_token_from_request(request)
    payload = decode_session_token(tok or "")
    if not payload:
        raise HTTPException(status_code=401, detail="Authentication required")

    cid = str(payload["cid"])
    now_m = time.monotonic()
    with _USER_CACHE_LOCK:
        hit = _USER_ACTIVE_CACHE.get(cid)
        if hit and (now_m - hit[0]) < 15.0:
            return _apply_device_identity(dict(hit[1]), request)

    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT code_id::text AS code_id, label, role, farm_id, is_active, expires_at, allowed_apps, metadata
                FROM access_codes
                WHERE code_id = %s::uuid
                """,
                (cid,),
            )
            row = cur.fetchone()
            if not row or not row["is_active"]:
                raise HTTPException(status_code=401, detail="Access code revoked or inactive")
            if row["expires_at"] is not None:
                cur.execute("SELECT NOW() > %s AS expired", (row["expires_at"],))
                if cur.fetchone()["expired"]:
                    raise HTTPException(status_code=401, detail="Access code expired")
            user_dict = dict(row)
            with _USER_CACHE_LOCK:
                if len(_USER_ACTIVE_CACHE) > 200:
                    _USER_ACTIVE_CACHE.clear()
                _USER_ACTIVE_CACHE[cid] = (time.monotonic(), user_dict)
            return _apply_device_identity(dict(user_dict), request)
    finally:
        conn.close()


def _get_farm_meta(farm_id: str) -> dict[str, Any] | None:
    now_m = time.monotonic()
    with _FARM_CACHE_LOCK:
        hit = _FARM_CACHE.get(farm_id)
        if hit and (now_m - hit[0]) < 60.0:
            return dict(hit[1])
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT farm_id, farm_name, db_env_var, is_active, logo_data_url, COALESCE(farm_admin_idle_security, FALSE) AS farm_admin_idle_security FROM farms WHERE farm_id = %s",
                (farm_id,),
            )
            farm = cur.fetchone()
            if not farm:
                return None
            fd = dict(farm)
            with _FARM_CACHE_LOCK:
                _FARM_CACHE[farm_id] = (time.monotonic(), fd)
            return dict(fd)
    finally:
        conn.close()


def get_accessible_farms(user: dict[str, Any]) -> list[dict[str, Any]]:
    if user["role"] != "super_admin" and user.get("farm_id"):
        fm = _get_farm_meta(str(user["farm_id"]))
        if fm and fm.get("is_active"):
            return [{
                "farm_id": fm["farm_id"],
                "farm_name": fm["farm_name"],
                "logo_data_url": fm.get("logo_data_url"),
            }]
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            if user["role"] == "super_admin":
                cur.execute("SELECT farm_id, farm_name, logo_data_url FROM farms WHERE is_active = TRUE ORDER BY farm_id")
            else:
                cur.execute(
                    "SELECT farm_id, farm_name, logo_data_url FROM farms WHERE farm_id = %s AND is_active = TRUE",
                    (user["farm_id"],),
                )
            return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def _is_allowed_insem_share_request(request: Request, farm_id: str, visit_date: str) -> bool:
    path = request.url.path or ""
    prefix = f"/api/farms/{farm_id}/insem"
    if not path.startswith(prefix + "/"):
        return False
    sub = path[len(prefix):]
    if sub in ("/context", "/state-version", "/bulls/lookup"):
        return True
    if sub == "/overview":
        qdate = (request.query_params.get("work_date") or "").strip()
        return (not qdate) or (qdate == visit_date)
    if sub == f"/visits/{visit_date}/assign-inseminator":
        return True
    if sub.startswith("/cows/") and any(sub.endswith(sfx) for sfx in ("/record", "/undo", "/claim", "/release")):
        return True
    return False


def _is_allowed_vet_share_request(request: Request, farm_id: str, visit_date: str) -> bool:
    """Allow full Vet operations for this visit + individual Cow Cards / CattleEye data."""
    path = request.url.path or ""
    farm_prefix = f"/api/farms/{farm_id}"
    vet_prefix = f"{farm_prefix}/vet"
    if path.startswith(vet_prefix + "/"):
        sub = path[len(vet_prefix):]
        if sub.endswith("/share-link"):
            return False
        if sub.startswith("/visits/"):
            rest = sub[len("/visits/"):]
            vseg = rest.split("/", 1)[0]
            if vseg != visit_date:
                return False
        if sub == "/visits" and request.method.upper() != "GET":
            return False
        return True
    if path == f"{farm_prefix}/animals/batch-cards":
        return True
    if path.startswith(f"{farm_prefix}/animals/") and len(path) > len(f"{farm_prefix}/animals/"):
        return True
    if path == f"{farm_prefix}/reports/drilldown":
        metric = (request.query_params.get("metric") or "").strip().lower()
        return metric in ("cattleeye_lameness", "animal_milk")
    return False


def _is_allowed_hoof_share_request(request: Request, farm_id: str) -> bool:
    """Restrict hoof trimmer share tokens to hoof endpoints, cow cards, and CattleEye media."""
    path = str(request.url.path or "")
    farm_prefix = f"/api/farms/{farm_id}"
    hoof_prefix = f"{farm_prefix}/hoof"
    if path.startswith(hoof_prefix + "/") or path == hoof_prefix:
        sub = path[len(hoof_prefix):]
        if sub.endswith("/share-link"):
            return False
        if sub == "/rules" and request.method.upper() != "GET":
            return False
        return True
    if path == f"{farm_prefix}/animals/batch-cards":
        return True
    if path.startswith(f"{farm_prefix}/animals/") and len(path) > len(f"{farm_prefix}/animals/"):
        return True
    if path == f"{farm_prefix}/reports/drilldown":
        metric = (request.query_params.get("metric") or "").strip().lower()
        return metric in ("cattleeye_lameness", "animal_milk")
    return False


def require_farm_access(
    request: Request,
    farm_id: str,
    allow_viewer: bool = True,
    allow_worker: bool = False,
) -> dict[str, Any]:
    """Ensure current user can access farm_id and meets role requirement (or valid vet/insem/hoof share link)."""
    share_hdr = (
        request.headers.get("x-vet-share")
        or request.headers.get("x-insem-share")
        or request.headers.get("x-hoof-share")
        or request.query_params.get("share")
        or request.query_params.get("vet_share")
        or ""
    ).strip()
    if share_hdr:
        vt = verify_vet_share_token(share_hdr)
        if vt:
            if vt.get("fid") != str(farm_id):
                raise HTTPException(status_code=403, detail="גישת קישור וטרינר מוגבלת לרפת זו בלבד")
            vd = str(vt.get("vd") or "")
            if not _is_allowed_vet_share_request(request, str(farm_id), vd):
                raise HTTPException(status_code=403, detail="גישת קישור וטרינר מוגבלת לביקור זה ולכרטיסי הפרות שלו")
            return {
                "code_id": None,
                "role": "vet_share",
                "farm_id": str(farm_id),
                "label": "וטרינר (קישור זמני 72ש׳)",
                "share_visit_date": vd,
                "share_exp": vt.get("exp"),
            }
        st = verify_insem_share_token(share_hdr)
        if st:
            if st.get("fid") != str(farm_id):
                raise HTTPException(status_code=403, detail="גישת קישור מזריע מוגבלת לרפת זו בלבד")
            vd = str(st.get("vd") or "")
            if not _is_allowed_insem_share_request(request, str(farm_id), vd):
                raise HTTPException(status_code=403, detail="גישת קישור מזריע מוגבלת לדף המזריע של ביקור זה בלבד")
            return {
                "code_id": None,
                "role": "insem_share",
                "farm_id": str(farm_id),
                "label": "מזריע חיצוני (קישור זמני)",
                "share_visit_date": vd,
                "share_company": st.get("cmp"),
                "share_exp": st.get("exp"),
            }
        ht = verify_hoof_share_token(share_hdr)
        if ht:
            if ht.get("fid") != str(farm_id):
                raise HTTPException(status_code=403, detail="גישת קישור מטלף מוגבלת לרפת זו בלבד")
            if not _is_allowed_hoof_share_request(request, str(farm_id)):
                raise HTTPException(status_code=403, detail="גישת קישור מטלף מוגבלת לאפליקציית הטילוף בלבד")
            return {
                "code_id": None,
                "role": "hoof_share",
                "farm_id": str(farm_id),
                "label": "מטלף חיצוני (קישור שיתוף)",
                "share_round_id": str(ht.get("rid") or ""),
                "share_exp": ht.get("exp"),
            }
        if not extract_token_from_request(request) and not request.headers.get("x-access-code"):
            raise HTTPException(status_code=401, detail="תוקף הקישור פג או אינו תקין")

    user = get_current_user(request)
    if user["role"] == "super_admin":
        return user
    if user.get("farm_id") != farm_id:
        raise HTTPException(status_code=403, detail="Access denied for this farm")
    if not allow_viewer and user["role"] == "farm_viewer_ai":
        raise HTTPException(status_code=403, detail="Viewer access code is read & AI-chat only")
    if not allow_worker and not allow_viewer and user["role"] == "farm_worker":
        raise HTTPException(status_code=403, detail="Worker access code cannot perform admin actions")

    allowed = user.get("allowed_apps")
    if isinstance(allowed, list) and len(allowed) > 0:
        path = str(request.url.path or "")
        prefix = f"/api/farms/{farm_id}"
        rel = path[len(prefix):] if path.startswith(prefix) else path
        ok_scope = False
        if "milk-tests" in allowed and rel.startswith("/milk-tests"):
            ok_scope = True
        if "cowcard" in allowed and rel.startswith("/animals/") and len(rel) > len("/animals/"):
            ok_scope = True
        if not ok_scope:
            raise HTTPException(status_code=403, detail="Access limited to permitted demo application only")
    return user


def resolve_farm_db_dsn(farm_id: str) -> str:
    """Resolve and validate the PostgreSQL DSN for an active farm."""
    farm = _get_farm_meta(farm_id)
    if not farm or not farm["is_active"]:
        raise HTTPException(status_code=403, detail="Unauthorized or unknown farm_id")
    env_key = (farm.get("db_env_var") or "").strip()
    target_url = os.getenv(env_key, "").strip() if env_key else _default_db_url()
    if not target_url:
        raise HTTPException(status_code=500, detail=f"Database env '{env_key}' is not configured")
    return target_url


def resolve_farm_db_conn(farm_id: str):
    """Verify farm exists and return a pooled psycopg2 RealDictCursor connection for that farm."""
    target_url = resolve_farm_db_dsn(farm_id)
    conn = _borrow_conn(target_url)
    try:
        ensure_farm_core_schema(conn, farm_id=farm_id)
    except Exception:
        conn.close()
        raise
    return conn


def is_trusted_local_or_agent_request(
    request: Request,
    x_api_key: str | None = None,
    farm_id: str | None = None,
) -> bool:
    """Allow agent uploads via global/per-farm API key everywhere, or unproxied localhost loopback."""
    expected = (
        os.getenv("API_KEY")
        or os.getenv("AGENT_API_KEY")
        or os.getenv("BAKAI_API_KEY")
        or ""
    ).strip()
    if expected and x_api_key and hmac.compare_digest(x_api_key.strip(), expected):
        return True

    if farm_id and x_api_key:
        key_hash = hash_code(x_api_key)
        conn = get_core_conn()
        try:
            ensure_auth_schema(conn)
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT agent_api_key_hash FROM farms WHERE farm_id = %s AND is_active = TRUE",
                    (farm_id,),
                )
                row = cur.fetchone()
                if row and row["agent_api_key_hash"] and hmac.compare_digest(row["agent_api_key_hash"], key_hash):
                    return True
        finally:
            conn.close()

    # Loopback allowance ONLY when not forwarded by a cloud/tunnel reverse proxy
    has_proxy_hdr = any(
        request.headers.get(h)
        for h in ("x-forwarded-for", "cf-connecting-ip", "forwarded", "x-real-ip")
    )
    client_host = request.client.host if request.client else ""
    if not has_proxy_hdr and client_host in ("127.0.0.1", "::1", "localhost"):
        return True
    return False
