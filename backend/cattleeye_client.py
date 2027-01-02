"""Cloud & local CattleEye video/auth client (bundled inside backend/ for Render Docker)."""
from __future__ import annotations

import base64
import concurrent.futures
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import struct
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
from dotenv import load_dotenv

AUTH_BASE = "https://auth.cattleeye.com"
DEFAULT_CLIENT_ID = "Psj02OFwjDDBo6lxJuV5GOjXAl2Ahb6e"
APP_REDIRECT = "https://insights.cattleeye.app"
AUDIENCE = "https://api.cattleeye.com"
GQL_FARMS = "https://api.cattleeye.app/farms/graphql"
VIDEO_ENDPOINT = "https://api.cattleeye.app/media/video"

REPO_ROOT = Path(__file__).resolve().parents[1]
ENV_LOCAL = REPO_ROOT / ".env.local"
DEFAULT_CONFIG_PATH = Path(r"C:\BakAI2_Data\config\farm_identity.json")

_LOCK = threading.Lock()
_SCHEMA_DONE: set[str] = set()
_ACCESS_TOKEN_CACHE: dict[str, tuple[float, str, str]] = {}  # farm_id -> (exp_monotonic, token, ce_farm)


def _norm_farm_id(farm_id: str) -> str:
    s = str(farm_id or "").strip()
    return "0320013" if s == "320013" else s


def farm_has_cattleeye(farm_id: str, cur=None) -> bool:
    """Return True only if the farm has an active CattleEye integration or recorded observations."""
    fid = _norm_farm_id(farm_id)
    has_integ = False
    try:
        from backend.auth import get_core_conn

        with get_core_conn() as cconn:
            with cconn.cursor() as ccur:
                ccur.execute(
                    "SELECT to_regclass('public.cattleeye_farm_integrations') AS reg"
                )
                reg = (ccur.fetchone() or {}).get("reg")
                if reg:
                    ccur.execute(
                        """
                        SELECT 1
                        FROM cattleeye_farm_integrations
                        WHERE farm_id = %s
                          AND (
                              COALESCE(cattleeye_farm, '') <> ''
                              OR COALESCE(access_token, '') <> ''
                              OR COALESCE(refresh_token, '') <> ''
                          )
                        LIMIT 1
                        """,
                        (fid,),
                    )
                    has_integ = bool(ccur.fetchone())
    except Exception:
        has_integ = False

    if has_integ:
        return True

    if cur is not None:
        try:
            cur.execute("SELECT to_regclass('public.cattleeye_observations') AS reg")
            if (cur.fetchone() or {}).get("reg"):
                cur.execute("SELECT 1 FROM cattleeye_observations LIMIT 1")
                if cur.fetchone():
                    return True
        except Exception:
            pass
    return False


def _seal_secret(farm_id: str, plain: str) -> str:
    if not plain:
        return ""
    nonce = os.urandom(12)
    key = hashlib.sha256(f"bakai2-ce:{_norm_farm_id(farm_id)}".encode("utf-8")).digest()
    raw = plain.encode("utf-8")
    stream = b""
    blk = 0
    while len(stream) < len(raw):
        stream += hmac.new(key, nonce + blk.to_bytes(4, "big"), hashlib.sha256).digest()
        blk += 1
    cipher = bytes(a ^ b for a, b in zip(raw, stream[: len(raw)]))
    return "v1:" + base64.urlsafe_b64encode(nonce + cipher).decode("ascii")


def _unseal_secret(farm_id: str, token: str | None) -> str:
    if not token:
        return ""
    if not token.startswith("v1:"):
        return str(token)
    try:
        blob = base64.urlsafe_b64decode(token[3:].encode("ascii"))
        nonce, cipher = blob[:12], blob[12:]
        key = hashlib.sha256(f"bakai2-ce:{_norm_farm_id(farm_id)}".encode("utf-8")).digest()
        stream = b""
        blk = 0
        while len(stream) < len(cipher):
            stream += hmac.new(key, nonce + blk.to_bytes(4, "big"), hashlib.sha256).digest()
            blk += 1
        return bytes(a ^ b for a, b in zip(cipher, stream[: len(cipher)])).decode("utf-8")
    except Exception:
        return ""


def ensure_cattleeye_cloud_tables(cur, farm_id: str) -> None:
    fid = _norm_farm_id(farm_id)
    if fid in _SCHEMA_DONE:
        return
    cur.execute("""
        CREATE TABLE IF NOT EXISTS cattleeye_farm_integrations (
            farm_id TEXT PRIMARY KEY,
            cattleeye_farm TEXT,
            refresh_token TEXT,
            access_token TEXT,
            access_expires_at TIMESTAMPTZ,
            ce_user_enc TEXT,
            ce_pass_enc TEXT,
            totp_secret_enc TEXT,
            client_id TEXT,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        ALTER TABLE cattleeye_farm_integrations ADD COLUMN IF NOT EXISTS access_token TEXT;
        ALTER TABLE cattleeye_farm_integrations ADD COLUMN IF NOT EXISTS access_expires_at TIMESTAMPTZ;
        ALTER TABLE cattleeye_farm_integrations ADD COLUMN IF NOT EXISTS ce_user_enc TEXT;
        ALTER TABLE cattleeye_farm_integrations ADD COLUMN IF NOT EXISTS ce_pass_enc TEXT;
        ALTER TABLE cattleeye_farm_integrations ADD COLUMN IF NOT EXISTS totp_secret_enc TEXT;
        CREATE TABLE IF NOT EXISTS cattleeye_video_cache (
            farm_id TEXT NOT NULL,
            cow_number TEXT NOT NULL,
            cattleeye_farm TEXT,
            video_url TEXT NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (farm_id, cow_number)
        );
    """)
    _SCHEMA_DONE.add(fid)


def _load_local_env_defaults() -> tuple[str, str, str, str, str, str]:
    if ENV_LOCAL.exists():
        load_dotenv(ENV_LOCAL, override=False)
    load_dotenv(override=False)
    ident: dict[str, Any] = {}
    if DEFAULT_CONFIG_PATH.exists():
        try:
            ident = json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8-sig"))
        except Exception:
            ident = {}
    client_id = os.getenv("CATTLEEYE_CLIENT_ID", DEFAULT_CLIENT_ID).strip() or DEFAULT_CLIENT_ID
    rt = os.getenv("CATTLEEYE_REFRESH_TOKEN", "").strip()
    ce_farm = (os.getenv("CATTLEEYE_FARM", "") or str(ident.get("cattleeye_farm_id") or "")).strip()
    user = os.getenv("CATTLEEYE_USER", "").strip()
    pw = os.getenv("CATTLEEYE_PASSWORD", "").strip()
    totp_secret = os.getenv("CATTLEEYE_TOTP_SECRET", "").strip()
    return client_id, rt, ce_farm, user, pw, totp_secret


class CattleEyeMfaRequiredError(RuntimeError):
    """Raised when Auth0 requires OTP challenge/enrollment and no valid OTP/TOTP secret succeeded."""


def extract_totp_secret(raw: str) -> str:
    """Normalize a raw Base32 secret or otpauth:// URI into canonical uppercase Base32."""
    s = str(raw or "").strip()
    if not s:
        raise ValueError("Empty TOTP secret")
    if s.lower().startswith("otpauth://"):
        qs = parse_qs(urlparse(s).query)
        s = (qs.get("secret") or [""])[0].strip()
        if not s:
            raise ValueError("otpauth:// URI missing secret parameter")
    cleaned = re.sub(r"[\s\-]+", "", s).upper().rstrip("=")
    if not cleaned:
        raise ValueError("Empty TOTP secret")
    padded = cleaned + "=" * ((-len(cleaned)) % 8)
    base64.b32decode(padded, casefold=True)
    return cleaned


def generate_totp_code(
    secret_raw: str,
    *,
    for_time: float | None = None,
    step: int = 30,
    digits: int = 6,
) -> str:
    """Compute an RFC 6238 SHA-1 TOTP code using stdlib hmac."""
    cleaned = extract_totp_secret(secret_raw)
    padded = cleaned + "=" * ((-len(cleaned)) % 8)
    key = base64.b32decode(padded, casefold=True)
    now = time.time() if for_time is None else float(for_time)
    counter = int(now // step)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return f"{code_int:0{digits}d}"


def _persist_env_key(key: str, val: str | None) -> None:
    if not val or not ENV_LOCAL.exists():
        return
    try:
        txt = ENV_LOCAL.read_text(encoding="utf-8")
        line = f"{key}={val}"
        pattern = rf"^{re.escape(key)}=.*$"
        if re.search(pattern, txt, flags=re.MULTILINE):
            txt = re.sub(pattern, line, txt, flags=re.MULTILINE)
        else:
            txt = txt.rstrip("\r\n") + "\n" + line + "\n"
        ENV_LOCAL.write_text(txt, encoding="utf-8")
        os.environ[key] = val
    except Exception:
        pass


def _persist_refresh_token_env(new_token: str | None) -> None:
    _persist_env_key("CATTLEEYE_REFRESH_TOKEN", new_token)


def _pkce_login(
    user: str,
    pw: str,
    client_id: str,
    *,
    totp_secret: str = "",
    otp_code: str = "",
) -> tuple[str, str | None, int]:
    verifier = base64.urlsafe_b64encode(os.urandom(40)).decode().rstrip("=")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    with httpx.Client(timeout=30.0, headers={"User-Agent": "Mozilla/5.0"}, follow_redirects=False) as s:
        r = s.get(
            f"{AUTH_BASE}/authorize",
            params={
                "client_id": client_id,
                "response_type": "code",
                "redirect_uri": APP_REDIRECT,
                "scope": "openid profile email offline_access",
                "audience": AUDIENCE,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": "bakai2",
            },
        )
        loc = r.headers.get("location", "")
        if not loc:
            raise RuntimeError("Auth0 /authorize did not return redirect Location")
        login_url = loc if loc.startswith("http") else AUTH_BASE + loc
        r2 = s.get(login_url)
        m = re.search(r'name="state" value="([^"]*)"', r2.text)
        if not m:
            raise RuntimeError("Auth0 login page missing state field")
        r3 = s.post(login_url, data={"state": m.group(1), "username": user, "password": pw})
        url = r3.headers.get("location", "")
        code = None
        for _ in range(10):
            if not url:
                break
            if url.startswith(APP_REDIRECT):
                q = re.search(r"[?&]code=([^&]+)", url)
                if q:
                    code = q.group(1)
                break
            next_url = url if url.startswith("http") else AUTH_BASE + url
            if "/u/mfa-otp-enrollment" in next_url:
                raise CattleEyeMfaRequiredError(
                    "CattleEye requires completing MFA OTP enrollment in browser first, "
                    "then configuring CATTLEEYE_TOTP_SECRET or passing --otp."
                )
            rr = s.get(next_url)
            cur_url = str(rr.url)
            if "/u/mfa-otp-challenge" in cur_url or "/u/mfa-otp-challenge" in next_url or 'name="code"' in rr.text:
                m_state = re.search(r'name="state"\s+value="([^"]*)"', rr.text) or re.search(
                    r'value="([^"]*)"\s+name="state"', rr.text
                )
                if not m_state:
                    raise CattleEyeMfaRequiredError("CattleEye MFA challenge page missing state field")
                resolved_otp = otp_code.strip() or (
                    generate_totp_code(totp_secret) if totp_secret.strip() else ""
                )
                if not resolved_otp:
                    raise CattleEyeMfaRequiredError(
                        "CattleEye requires an MFA OTP code (/u/mfa-otp-challenge). "
                        "Configure CATTLEEYE_TOTP_SECRET in .env.local or pass --otp <code>."
                    )
                rr_post = s.post(
                    cur_url,
                    data={
                        "state": m_state.group(1),
                        "code": resolved_otp,
                        "rememberBrowser": "on",
                        "action": "default",
                    },
                )
                post_loc = rr_post.headers.get("location", "")
                if rr_post.status_code in (301, 302, 303, 307, 308) and post_loc:
                    url = post_loc
                    continue
                raise CattleEyeMfaRequiredError(
                    "CattleEye rejected the MFA OTP code (invalid or expired OTP). "
                    "Verify CATTLEEYE_TOTP_SECRET or retry with a fresh 6-digit code."
                )
            url = rr.headers.get("location", "")
        if not code:
            raise RuntimeError("CattleEye PKCE login failed")
        tk_resp = httpx.post(
            f"{AUTH_BASE}/oauth/token",
            json={
                "grant_type": "authorization_code",
                "client_id": client_id,
                "code": code,
                "redirect_uri": APP_REDIRECT,
                "code_verifier": verifier,
            },
            timeout=30.0,
        )
        tk = tk_resp.json()
        if "access_token" not in tk:
            raise RuntimeError("CattleEye token exchange failed")
        return tk["access_token"], tk.get("refresh_token"), int(tk.get("expires_in") or 3600)


def _resolve_active_ce_farm(token: str, desired: str) -> str:
    r = httpx.post(
        GQL_FARMS,
        json={"query": "query DefaultFarm { farms(first: 20) { nodes { id name decommissioned } } }"},
        headers={"authorization": f"Bearer {token}", "content-type": "application/json"},
        timeout=25.0,
    )
    r.raise_for_status()
    nodes = [n for n in (r.json().get("data", {}).get("farms", {}).get("nodes") or []) if not n.get("decommissioned")]
    if not nodes:
        raise RuntimeError("No active CattleEye farms found")
    if desired:
        for n in nodes:
            if str(n.get("id", "")).lower() == desired.lower() or str(n.get("name", "")).lower() == desired.lower():
                return str(n["id"])
    if len(nodes) == 1:
        return str(nodes[0]["id"])
    raise RuntimeError("Multiple CattleEye farms exist; configure cattleeye_farm in farm settings")


def get_token_and_ce_farm(
    cur,
    conn,
    farm_id: str,
    *,
    force_refresh: bool = False,
    otp_code: str = "",
    totp_secret: str = "",
) -> tuple[str, str]:
    fid = _norm_farm_id(farm_id)
    env_cid, env_rt, env_ce_farm, env_user, env_pw, env_totp = _load_local_env_defaults()

    with _LOCK:
        if not force_refresh:
            cached = _ACCESS_TOKEN_CACHE.get(fid)
            if cached and time.monotonic() < cached[0] and cached[2]:
                return cached[1], cached[2]

        ensure_cattleeye_cloud_tables(cur, fid)
        cur.execute("""
            SELECT cattleeye_farm, refresh_token, access_token, access_expires_at,
                   ce_user_enc, ce_pass_enc, totp_secret_enc, client_id
            FROM cattleeye_farm_integrations WHERE farm_id=%s;
        """, (fid,))
        db_row = cur.fetchone() or {}
        client_id = str(db_row.get("client_id") or env_cid or DEFAULT_CLIENT_ID).strip()
        ce_farm = str(db_row.get("cattleeye_farm") or env_ce_farm or "").strip()

        if not force_refresh:
            db_at = db_row.get("access_token")
            db_at_exp = db_row.get("access_expires_at")
            if db_at and db_at_exp and ce_farm:
                now_utc = dt.datetime.now(dt.timezone.utc)
                exp_dt = db_at_exp if db_at_exp.tzinfo else db_at_exp.replace(tzinfo=dt.timezone.utc)
                if exp_dt > now_utc + dt.timedelta(minutes=5):
                    rem = max(60, int((exp_dt - now_utc).total_seconds()) - 120)
                    _ACCESS_TOKEN_CACHE[fid] = (time.monotonic() + rem, db_at, ce_farm)
                    return db_at, ce_farm

        candidates_rt = [x for x in [db_row.get("refresh_token"), env_rt] if x and str(x).strip()]
        seen_rt: list[str] = []
        for x in candidates_rt:
            xs = str(x).strip()
            if xs not in seen_rt:
                seen_rt.append(xs)

        access_token = None
        new_rt = None
        exp_sec = 3600

        with httpx.Client(timeout=25.0) as client:
            for rt in seen_rt:
                r = client.post(
                    f"{AUTH_BASE}/oauth/token",
                    json={"grant_type": "refresh_token", "client_id": client_id, "refresh_token": rt},
                )
                if r.is_success:
                    tk = r.json()
                    if tk.get("access_token"):
                        access_token = tk["access_token"]
                        new_rt = tk.get("refresh_token") or rt
                        exp_sec = int(tk.get("expires_in") or 3600)
                        break

        use_user = env_user or _unseal_secret(fid, db_row.get("ce_user_enc"))
        use_pw = env_pw or _unseal_secret(fid, db_row.get("ce_pass_enc"))
        raw_totp_input = (totp_secret or env_totp).strip()
        use_totp = raw_totp_input or _unseal_secret(fid, db_row.get("totp_secret_enc"))
        use_otp = (otp_code or os.getenv("CATTLEEYE_OTP_ONCE", "")).strip()
        if not access_token and use_user and use_pw:
            access_token, new_rt, exp_sec = _pkce_login(
                use_user,
                use_pw,
                client_id,
                totp_secret=use_totp,
                otp_code=use_otp,
            )

        if not access_token:
            raise RuntimeError("CattleEye credentials/refresh token not configured for this farm")

        if not ce_farm:
            ce_farm = _resolve_active_ce_farm(access_token, ce_farm)

        if new_rt:
            _persist_refresh_token_env(new_rt)
        acc_exp_dt = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=max(300, exp_sec))
        u_enc = _seal_secret(fid, env_user) if env_user else db_row.get("ce_user_enc")
        p_enc = _seal_secret(fid, env_pw) if env_pw else db_row.get("ce_pass_enc")
        t_enc = db_row.get("totp_secret_enc")
        if raw_totp_input:
            t_enc = _seal_secret(fid, extract_totp_secret(raw_totp_input))
        cur.execute("""
            INSERT INTO cattleeye_farm_integrations (
                farm_id, cattleeye_farm, refresh_token, access_token, access_expires_at,
                ce_user_enc, ce_pass_enc, totp_secret_enc, client_id, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
            ON CONFLICT (farm_id) DO UPDATE SET
                cattleeye_farm = COALESCE(NULLIF(EXCLUDED.cattleeye_farm, ''), cattleeye_farm_integrations.cattleeye_farm),
                refresh_token = COALESCE(NULLIF(EXCLUDED.refresh_token, ''), cattleeye_farm_integrations.refresh_token),
                access_token = EXCLUDED.access_token,
                access_expires_at = EXCLUDED.access_expires_at,
                ce_user_enc = COALESCE(EXCLUDED.ce_user_enc, cattleeye_farm_integrations.ce_user_enc),
                ce_pass_enc = COALESCE(EXCLUDED.ce_pass_enc, cattleeye_farm_integrations.ce_pass_enc),
                totp_secret_enc = COALESCE(EXCLUDED.totp_secret_enc, cattleeye_farm_integrations.totp_secret_enc),
                client_id = EXCLUDED.client_id,
                updated_at = NOW();
        """, (fid, ce_farm, new_rt, access_token, acc_exp_dt, u_enc, p_enc, t_enc, client_id))
        conn.commit()

        _ACCESS_TOKEN_CACHE[fid] = (time.monotonic() + max(60, exp_sec - 120), access_token, ce_farm)
        return access_token, ce_farm


def _parse_url_expiry(video_url: str) -> dt.datetime:
    # CattleEye signs S3 URLs using temporary AWS STS tokens whose session expires well before
    # the 24h ?Expires= parameter, so cap cache TTL defensively to 2 hours.
    now_utc = dt.datetime.now(dt.timezone.utc)
    max_safe = now_utc + dt.timedelta(hours=2)
    try:
        qs = parse_qs(urlparse(video_url).query)
        exp_raw = (qs.get("Expires") or [None])[0]
        if exp_raw and str(exp_raw).isdigit():
            parsed = dt.datetime.fromtimestamp(int(exp_raw), tz=dt.timezone.utc)
            return parsed if parsed < max_safe else max_safe
    except Exception:
        pass
    return max_safe


def _is_signed_url_alive(video_url: str) -> bool:
    """Verify S3 presigned URL STS token is still valid via 1-byte range GET."""
    if not video_url:
        return False
    try:
        r = httpx.get(video_url, headers={"Range": "bytes=0-0"}, timeout=4.0)
        return r.status_code in (200, 206)
    except Exception:
        return False


def _fetch_single_video(token: str, ce_farm: str, cow: str) -> tuple[str, str | None, str | None]:
    try:
        resp = httpx.post(
            VIDEO_ENDPOINT,
            json={"farm": ce_farm, "cowId": cow},
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            timeout=30.0,
        )
        if resp.status_code == 401:
            return cow, None, "UNAUTHORIZED"
        if not resp.is_success:
            return cow, None, f"HTTP {resp.status_code}"
        v_url = (resp.json() or {}).get("videoUrl")
        if not v_url:
            return cow, None, "empty videoUrl"
        return cow, v_url, None
    except Exception as exc:
        return cow, None, str(exc)


def get_cow_video_url_for_farm(
    farm_id: str,
    cow_number: str,
    conn,
    *,
    force_refresh: bool = False,
) -> dict[str, Any]:
    fid = _norm_farm_id(farm_id)
    cow = str(cow_number or "").strip()
    if not cow:
        raise ValueError("Missing cow_number")

    with conn.cursor() as cur:
        ensure_cattleeye_cloud_tables(cur, fid)
        conn.commit()

        if not force_refresh:
            cur.execute("""
                SELECT cattleeye_farm, video_url
                FROM cattleeye_video_cache
                WHERE farm_id = %s AND cow_number = %s
                  AND expires_at > NOW() + INTERVAL '10 minutes';
            """, (fid, cow))
            cached = cur.fetchone()
            if cached and cached.get("video_url") and _is_signed_url_alive(cached["video_url"]):
                return {
                    "farm_id": farm_id,
                    "farm": cached.get("cattleeye_farm") or "",
                    "cow_id": cow,
                    "video_url": cached["video_url"],
                    "cached": True,
                }

        token, ce_farm = get_token_and_ce_farm(cur, conn, fid)
        _, v_url, err = _fetch_single_video(token, ce_farm, cow)
        if err == "UNAUTHORIZED":
            token, ce_farm = get_token_and_ce_farm(cur, conn, fid, force_refresh=True)
            _, v_url, err = _fetch_single_video(token, ce_farm, cow)
        if not v_url:
            raise RuntimeError(f"No video returned by CattleEye for cow {cow}: {err or ''}".strip())

        exp_at = _parse_url_expiry(v_url)
        cur.execute("""
            INSERT INTO cattleeye_video_cache (farm_id, cow_number, cattleeye_farm, video_url, expires_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, NOW())
            ON CONFLICT (farm_id, cow_number) DO UPDATE SET
                cattleeye_farm = EXCLUDED.cattleeye_farm,
                video_url = EXCLUDED.video_url,
                expires_at = EXCLUDED.expires_at,
                updated_at = NOW();
        """, (fid, cow, ce_farm, v_url, exp_at))
        conn.commit()
        return {
            "farm_id": farm_id,
            "farm": ce_farm,
            "cow_id": cow,
            "video_url": v_url,
            "cached": False,
        }


def refresh_farm_video_cache(
    farm_id: str,
    conn,
    *,
    days_lookback: int = 30,
    max_workers: int = 10,
) -> dict[str, Any]:
    """Refresh signed CattleEye video URLs (24h expiry) for active observed cows into Neon DB."""
    fid = _norm_farm_id(farm_id)
    with conn.cursor() as cur:
        ensure_cattleeye_cloud_tables(cur, fid)
        token, ce_farm = get_token_and_ce_farm(cur, conn, fid)
        cur.execute("""
            SELECT DISTINCT a.farm_tag
            FROM cattleeye_observations c
            JOIN animals a ON a.animal_uuid = c.animal_uuid
            JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
            WHERE cms.herd_status = 'ACTIVE'
              AND c.observed_date_il >= CURRENT_DATE - (%s * INTERVAL '1 day')
              AND a.farm_tag IS NOT NULL
            ORDER BY a.farm_tag;
        """, (days_lookback,))
        cows = [str(r["farm_tag"]).strip() for r in cur.fetchall() if str(r.get("farm_tag") or "").strip()]
        if not cows:
            return {"farm_id": fid, "total": 0, "refreshed": 0, "failed": 0}

        refreshed = 0
        failed = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
            results = list(pool.map(lambda c: _fetch_single_video(token, ce_farm, c), cows))

        for cow, v_url, _err in results:
            if not v_url:
                failed += 1
                continue
            exp_at = _parse_url_expiry(v_url)
            cur.execute("""
                INSERT INTO cattleeye_video_cache (farm_id, cow_number, cattleeye_farm, video_url, expires_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, NOW())
                ON CONFLICT (farm_id, cow_number) DO UPDATE SET
                    cattleeye_farm = EXCLUDED.cattleeye_farm,
                    video_url = EXCLUDED.video_url,
                    expires_at = EXCLUDED.expires_at,
                    updated_at = NOW();
            """, (fid, cow, ce_farm, v_url, exp_at))
            refreshed += 1
        # Prune expired stale entries (>2 days expired)
        cur.execute("DELETE FROM cattleeye_video_cache WHERE farm_id=%s AND expires_at < NOW() - INTERVAL '2 days';", (fid,))
        conn.commit()
        return {"farm_id": fid, "total": len(cows), "refreshed": refreshed, "failed": failed}
