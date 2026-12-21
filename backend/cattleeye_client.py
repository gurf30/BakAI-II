"""Cloud & local CattleEye video/auth client (bundled inside backend/ for Render Docker)."""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import re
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
_ACCESS_TOKEN_CACHE: dict[str, tuple[float, str, str]] = {}  # farm_id -> (exp_monotonic, token, client_id)


def _norm_farm_id(farm_id: str) -> str:
    s = str(farm_id or "").strip()
    return "0320013" if s == "320013" else s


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
            client_id TEXT,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        ALTER TABLE cattleeye_farm_integrations ADD COLUMN IF NOT EXISTS access_token TEXT;
        ALTER TABLE cattleeye_farm_integrations ADD COLUMN IF NOT EXISTS access_expires_at TIMESTAMPTZ;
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


def _load_local_env_defaults() -> tuple[str, str, str, str, str]:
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
    return client_id, rt, ce_farm, user, pw


def _persist_refresh_token_env(new_token: str | None) -> None:
    if not new_token or not ENV_LOCAL.exists():
        return
    try:
        txt = ENV_LOCAL.read_text(encoding="utf-8")
        line = f"CATTLEEYE_REFRESH_TOKEN={new_token}"
        if re.search(r"^CATTLEEYE_REFRESH_TOKEN=.*$", txt, flags=re.MULTILINE):
            txt = re.sub(r"^CATTLEEYE_REFRESH_TOKEN=.*$", line, txt, flags=re.MULTILINE)
        else:
            txt = txt.rstrip("\r\n") + "\n" + line + "\n"
        ENV_LOCAL.write_text(txt, encoding="utf-8")
        os.environ["CATTLEEYE_REFRESH_TOKEN"] = new_token
    except Exception:
        pass


def _pkce_login(user: str, pw: str, client_id: str) -> tuple[str, str | None, int]:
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
        for _ in range(8):
            if not url:
                break
            if url.startswith(APP_REDIRECT):
                q = re.search(r"[?&]code=([^&]+)", url)
                if q:
                    code = q.group(1)
                break
            rr = s.get(url if url.startswith("http") else AUTH_BASE + url)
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


def _get_token_and_ce_farm(cur, conn, farm_id: str) -> tuple[str, str]:
    fid = _norm_farm_id(farm_id)
    env_cid, env_rt, env_ce_farm, env_user, env_pw = _load_local_env_defaults()

    with _LOCK:
        cached = _ACCESS_TOKEN_CACHE.get(fid)
        if cached and time.monotonic() < cached[0] and cached[2]:
            return cached[1], cached[2]

        cur.execute("""
            SELECT cattleeye_farm, refresh_token, access_token, access_expires_at, client_id
            FROM cattleeye_farm_integrations WHERE farm_id=%s;
        """, (fid,))
        db_row = cur.fetchone() or {}
        client_id = str(db_row.get("client_id") or env_cid or DEFAULT_CLIENT_ID).strip()
        ce_farm = str(db_row.get("cattleeye_farm") or env_ce_farm or "").strip()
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

        if not access_token and env_user and env_pw:
            access_token, new_rt, exp_sec = _pkce_login(env_user, env_pw, client_id)

        if not access_token:
            raise RuntimeError("CattleEye credentials/refresh token not configured for this farm")

        if not ce_farm:
            ce_farm = _resolve_active_ce_farm(access_token, ce_farm)

        if new_rt or access_token:
            if new_rt:
                _persist_refresh_token_env(new_rt)
            acc_exp_dt = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=max(300, exp_sec))
            cur.execute("""
                INSERT INTO cattleeye_farm_integrations (farm_id, cattleeye_farm, refresh_token, access_token, access_expires_at, client_id, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, NOW())
                ON CONFLICT (farm_id) DO UPDATE SET
                    cattleeye_farm = COALESCE(NULLIF(EXCLUDED.cattleeye_farm, ''), cattleeye_farm_integrations.cattleeye_farm),
                    refresh_token = COALESCE(NULLIF(EXCLUDED.refresh_token, ''), cattleeye_farm_integrations.refresh_token),
                    access_token = EXCLUDED.access_token,
                    access_expires_at = EXCLUDED.access_expires_at,
                    client_id = EXCLUDED.client_id,
                    updated_at = NOW();
            """, (fid, ce_farm, new_rt, access_token, acc_exp_dt, client_id))
            conn.commit()

        _ACCESS_TOKEN_CACHE[fid] = (time.monotonic() + max(60, exp_sec - 120), access_token, ce_farm)
        return access_token, ce_farm


def _parse_url_expiry(video_url: str) -> dt.datetime:
    try:
        qs = parse_qs(urlparse(video_url).query)
        exp_raw = (qs.get("Expires") or [None])[0]
        if exp_raw and str(exp_raw).isdigit():
            return dt.datetime.fromtimestamp(int(exp_raw), tz=dt.timezone.utc)
    except Exception:
        pass
    return dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=18)


def get_cow_video_url_for_farm(farm_id: str, cow_number: str, conn) -> dict[str, Any]:
    fid = _norm_farm_id(farm_id)
    cow = str(cow_number or "").strip()
    if not cow:
        raise ValueError("Missing cow_number")

    with conn.cursor() as cur:
        ensure_cattleeye_cloud_tables(cur, fid)
        conn.commit()

        cur.execute("""
            SELECT cattleeye_farm, video_url
            FROM cattleeye_video_cache
            WHERE farm_id = %s AND cow_number = %s
              AND expires_at > NOW() + INTERVAL '45 minutes';
        """, (fid, cow))
        cached = cur.fetchone()
        if cached and cached.get("video_url"):
            return {
                "farm_id": farm_id,
                "farm": cached.get("cattleeye_farm") or "",
                "cow_id": cow,
                "video_url": cached["video_url"],
                "cached": True,
            }

        token, ce_farm = _get_token_and_ce_farm(cur, conn, fid)
        resp = httpx.post(
            VIDEO_ENDPOINT,
            json={"farm": ce_farm, "cowId": cow},
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            timeout=35.0,
        )
        if resp.status_code == 401:
            with _LOCK:
                _ACCESS_TOKEN_CACHE.pop(fid, None)
            token, ce_farm = _get_token_and_ce_farm(cur, conn, fid)
            resp = httpx.post(
                VIDEO_ENDPOINT,
                json={"farm": ce_farm, "cowId": cow},
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                timeout=35.0,
            )
        resp.raise_for_status()
        payload = resp.json()
        v_url = payload.get("videoUrl")
        if not v_url:
            raise RuntimeError(f"No video returned by CattleEye for cow {cow}")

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
