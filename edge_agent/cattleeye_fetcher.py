#!/usr/bin/env python3
"""CattleEye API fetcher for BakAI-II (Auth0 PKCE + GraphQL export & media URL).

Reads CATTLEEYE_USER, CATTLEEYE_PASSWORD, optional CATTLEEYE_REFRESH_TOKEN, and
optional CATTLEEYE_FARM (default: 'galonfarm') from BakAI-II .env.local or environment.
Saves exported score-history CSVs into C:\\BakAI2_Data\\exports\\cattleeye\\ for
bakai_edge_agent.py to stage, verify, and upload to BakAI-II.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
from dotenv import load_dotenv

GQL_FARMS = "https://api.cattleeye.app/farms/graphql"
GQL_INSIGHTS = "https://api.cattleeye.app/insights/graphql"
VIDEO_ENDPOINT = "https://api.cattleeye.app/media/video"

REPO_ROOT = Path(__file__).resolve().parents[1]
ENV_LOCAL = REPO_ROOT / ".env.local"
DEFAULT_CONFIG_PATH = Path(r"C:\BakAI2_Data\config\farm_identity.json")
DEFAULT_EXPORT_DIR = Path(r"C:\BakAI2_Data\exports\cattleeye")


def _ensure_repo_on_path() -> None:
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))


def _load_farm_identity(config_path: Path = DEFAULT_CONFIG_PATH) -> dict:
    if config_path.exists():
        try:
            return json.loads(config_path.read_text(encoding="utf-8-sig"))
        except Exception:
            return {}
    return {}


def _resolve_export_dir(config_path: Path = DEFAULT_CONFIG_PATH, explicit_dir: Path | None = None) -> Path:
    if explicit_dir is not None:
        return explicit_dir
    ident = _load_farm_identity(config_path)
    if ident.get("cattleeye_export_dir"):
        return Path(ident["cattleeye_export_dir"])
    if ident.get("noa_export_dir"):
        return Path(ident["noa_export_dir"]).parent / "cattleeye"
    return DEFAULT_EXPORT_DIR


def _has_credentials() -> bool:
    _load_env()
    if os.getenv("CATTLEEYE_REFRESH_TOKEN", "").strip():
        return True
    return bool(os.getenv("CATTLEEYE_USER", "").strip() and os.getenv("CATTLEEYE_PASSWORD", "").strip())


def _load_env() -> None:
    if ENV_LOCAL.exists():
        load_dotenv(ENV_LOCAL, override=False)
    load_dotenv(override=False)


def get_access_token(*, otp_code: str = "", totp_secret: str = "") -> str:
    """Authenticate to CattleEye Auth0 via shared backend.cattleeye_client (keeps Neon DB & .env.local synced)."""
    _load_env()
    _ensure_repo_on_path()
    from backend.cattleeye_client import (
        AUTH_BASE,
        DEFAULT_CLIENT_ID,
        CattleEyeMfaRequiredError,
        _persist_refresh_token_env,
        _pkce_login,
        get_token_and_ce_farm,
    )

    use_otp = (otp_code or os.getenv("CATTLEEYE_OTP_ONCE", "")).strip()
    use_totp = (totp_secret or os.getenv("CATTLEEYE_TOTP_SECRET", "")).strip()
    try:
        from backend.auth import resolve_farm_db_conn

        ident = _load_farm_identity()
        fid = str(ident.get("farm_id") or os.getenv("FARM_ID") or "").strip()
        if not fid:
            raise RuntimeError("Missing farm_id in farm_identity.json / FARM_ID")
        conn = resolve_farm_db_conn(fid)
        try:
            with conn.cursor() as cur:
                tok, _ = get_token_and_ce_farm(
                    cur,
                    conn,
                    fid,
                    force_refresh=bool(use_otp or use_totp),
                    otp_code=use_otp,
                    totp_secret=use_totp,
                )
                os.environ.pop("CATTLEEYE_OTP_ONCE", None)
                return tok
        finally:
            conn.close()
    except CattleEyeMfaRequiredError:
        raise
    except Exception:
        pass

    client_id = os.getenv("CATTLEEYE_CLIENT_ID", DEFAULT_CLIENT_ID).strip() or DEFAULT_CLIENT_ID
    rt = os.getenv("CATTLEEYE_REFRESH_TOKEN", "").strip()
    if rt and not (use_otp or use_totp):
        with httpx.Client(timeout=30.0) as client:
            r = client.post(
                f"{AUTH_BASE}/oauth/token",
                json={"grant_type": "refresh_token", "client_id": client_id, "refresh_token": rt},
            )
            if r.is_success:
                tk = r.json()
                if "access_token" in tk:
                    _persist_refresh_token_env(tk.get("refresh_token") or rt)
                    return tk["access_token"]

    user = os.getenv("CATTLEEYE_USER", "").strip()
    pw = os.getenv("CATTLEEYE_PASSWORD", "").strip()
    if not user or not pw:
        raise RuntimeError("Missing CATTLEEYE_USER / CATTLEEYE_PASSWORD (or valid CATTLEEYE_REFRESH_TOKEN) in .env.local")

    access_token, new_rt, _ = _pkce_login(user, pw, client_id, totp_secret=use_totp, otp_code=use_otp)
    os.environ.pop("CATTLEEYE_OTP_ONCE", None)
    _persist_refresh_token_env(new_rt)
    return access_token


def _gql(token: str, query: str, variables: dict | None = None, *, insights: bool = False) -> dict:
    r = httpx.post(
        GQL_INSIGHTS if insights else GQL_FARMS,
        json={"query": query, "variables": variables or {}},
        headers={"authorization": f"Bearer {token}", "content-type": "application/json"},
        timeout=30.0,
    )
    r.raise_for_status()
    data = r.json()
    if data.get("errors"):
        raise RuntimeError("GraphQL error: " + json.dumps(data["errors"], ensure_ascii=False)[:500])
    return data["data"]


def list_active_farms(token: str) -> list[dict]:
    nodes = _gql(
        token,
        """query DefaultFarm { farms(first: 20) { nodes { id orgId name edge timezone decommissioned } } }""",
    )["farms"]["nodes"]
    return [n for n in nodes if not n.get("decommissioned")]


def resolve_farm(token: str, desired_farm_id: str | None = None, config_path: Path = DEFAULT_CONFIG_PATH) -> dict:
    ident = _load_farm_identity(config_path)
    desired = (
        desired_farm_id
        or os.getenv("CATTLEEYE_FARM", "")
        or str(ident.get("cattleeye_farm_id") or "")
    ).strip()
    active = list_active_farms(token)
    if not active:
        raise RuntimeError("No active CattleEye farms found for this account")
    if desired:
        for n in active:
            if str(n.get("id", "")).lower() == desired.lower() or str(n.get("name", "")).lower() == desired.lower():
                return n
        available = [f"{n.get('id')} ({n.get('name')})" for n in active]
        raise RuntimeError(f"Active CattleEye farm '{desired}' not found in {available}")
    if len(active) == 1:
        return active[0]
    available = [f"{n.get('id')} ({n.get('name')})" for n in active]
    raise RuntimeError(
        f"Multiple CattleEye farms exist; set CATTLEEYE_FARM in .env.local or cattleeye_farm_id in farm_identity.json. Available: {available}"
    )


def export_score_history_csv(
    from_date: date,
    to_date: date,
    out_dir: Path | None = None,
    farm_id: str | None = None,
    config_path: Path = DEFAULT_CONFIG_PATH,
) -> Path:
    token = get_access_token()
    farm = resolve_farm(token, farm_id, config_path=config_path)
    resolved_dir = _resolve_export_dir(config_path=config_path, explicit_dir=out_dir)
    frm = from_date.isoformat()
    to = to_date.isoformat()
    res = _gql(
        token,
        """mutation Request($input: RequestScoreHistoryExportInput!) {
            requestScoreHistoryExport(input: $input) { requestId }
        }""",
        {
            "input": {
                "farm": farm["id"],
                "org": farm["orgId"],
                "from": frm,
                "to": to,
                "language": "en-GB",
                "useHighPrecisionBCS": True,
            }
        },
        insights=True,
    )
    req_id = res["requestScoreHistoryExport"]["requestId"]
    signed_url = None
    last_status = None
    for _ in range(60):
        time.sleep(5)
        node = _gql(
            token,
            """query Export($id: String!) {
                scoreHistoryExport(id: $id) { id status signedURL fromDate toDate }
            }""",
            {"id": req_id},
            insights=True,
        )["scoreHistoryExport"]
        last_status = node.get("status")
        if node.get("signedURL"):
            signed_url = node["signedURL"]
            break
        if str(last_status or "").upper() in ("FAILED", "ERROR", "CANCELLED"):
            raise RuntimeError(f"CattleEye export failed with status={last_status}")
    if not signed_url:
        raise RuntimeError(f"CattleEye export timed out (last status={last_status})")

    csv_bytes = httpx.get(signed_url, timeout=60.0).content
    resolved_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = resolved_dir / f"cattleeye_score_history_{frm}_{to}_{ts}.csv"
    out_path.write_bytes(csv_bytes)
    return out_path


def get_cow_video_url(cow_id: str, farm_id: str | None = None) -> dict:
    token = get_access_token()
    farm = resolve_farm(token, farm_id)
    resp = httpx.post(
        VIDEO_ENDPOINT,
        json={"farm": farm["id"], "cowId": str(cow_id).strip()},
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        timeout=60.0,
    )
    resp.raise_for_status()
    data = resp.json()
    if not data.get("videoUrl"):
        raise RuntimeError(f"No videoUrl returned for cow {cow_id}")
    return {"farm": farm["id"], "cow_id": str(cow_id).strip(), "video_url": data["videoUrl"]}


def _write_log(log_file: Path | None, message: str) -> None:
    line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {message}"
    print(line)
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        with log_file.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def _has_data_rows(csv_path: Path) -> bool:
    try:
        lines = [ln for ln in csv_path.read_text(encoding="utf-8-sig", errors="replace").splitlines() if ln.strip()]
        return len(lines) > 1
    except Exception:
        return csv_path.exists() and csv_path.stat().st_size > 200


def export_range_resilient(
    from_dt: date,
    to_dt: date,
    *,
    out_dir: Path | None = None,
    farm_id: str | None = None,
    config_path: Path = DEFAULT_CONFIG_PATH,
    chunk_days: int = 180,
    log_file: Path | None = None,
) -> list[Path]:
    """Try full range first; if wide multi-year export fails, fall back cleanly to 180d chunks."""
    try:
        p = export_score_history_csv(from_dt, to_dt, out_dir=out_dir, farm_id=farm_id, config_path=config_path)
        return [p]
    except Exception as exc:
        if (to_dt - from_dt).days <= chunk_days:
            raise
        _write_log(log_file, f"Full range {from_dt}..{to_dt} failed ({exc}); retrying in {chunk_days}d chunks backwards...")

    paths: list[Path] = []
    cur_to = to_dt
    consecutive_empty = 0
    while cur_to >= from_dt:
        cur_from = max(from_dt, cur_to - timedelta(days=chunk_days - 1))
        try:
            p = export_score_history_csv(cur_from, cur_to, out_dir=out_dir, farm_id=farm_id, config_path=config_path)
            if _has_data_rows(p):
                paths.append(p)
                consecutive_empty = 0
                _write_log(log_file, f"Chunk {cur_from}..{cur_to} -> {p.name}")
            else:
                p.unlink(missing_ok=True)
                consecutive_empty += 1
                _write_log(log_file, f"Chunk {cur_from}..{cur_to} empty ({consecutive_empty}/2)")
                if consecutive_empty >= 2 and paths:
                    break
        except Exception as chunk_exc:
            consecutive_empty += 1
            _write_log(log_file, f"Chunk {cur_from}..{cur_to} skipped ({chunk_exc})")
            if consecutive_empty >= 2 and paths:
                break
        cur_to = cur_from - timedelta(days=1)

    if not paths:
        raise RuntimeError(f"CattleEye chunked export failed for {from_dt}..{to_dt}")
    return paths


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch CattleEye score-history CSV via GraphQL.")
    parser.add_argument("--days", type=int, default=30, help="Trailing days when --from/--to omitted")
    parser.add_argument("--max-history", action="store_true", help="Restore maximum available history (from 2020-01-01 to today)")
    parser.add_argument("--from-date", dest="from_date", help="YYYY-MM-DD")
    parser.add_argument("--to-date", dest="to_date", help="YYYY-MM-DD")
    parser.add_argument("--farm", default=None, help="Explicit CattleEye farm id or name")
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--list-farms", action="store_true", help="List active CattleEye farms for current credentials")
    parser.add_argument("--if-configured", action="store_true", help="Exit 0 cleanly when credentials are not set")
    parser.add_argument("--auto-sync", action="store_true", help="Use max history on first sync, then 14d rolling sync")
    parser.add_argument("--refresh-videos", action="store_true", help="Refresh 24h signed CattleEye video URLs into Neon cache")
    parser.add_argument("--mark-synced", action="store_true", help="Persist initial_backfill_done=true in cattleeye_sync_state.json")
    parser.add_argument("--otp", default="", help="One-time 6-digit MFA OTP code for Auth0 login")
    parser.add_argument("--totp-secret", dest="totp_secret", default="", help="Base32 TOTP secret or otpauth:// URI to persist into .env.local/DB")
    parser.add_argument("--log-file", type=Path, default=None)
    args = parser.parse_args()

    try:
        _load_env()
        _ensure_repo_on_path()
        from backend.cattleeye_client import _persist_env_key, extract_totp_secret

        if args.totp_secret.strip():
            norm_totp = extract_totp_secret(args.totp_secret.strip())
            _persist_env_key("CATTLEEYE_TOTP_SECRET", norm_totp)
            os.environ["CATTLEEYE_TOTP_SECRET"] = norm_totp
        if args.otp.strip():
            os.environ["CATTLEEYE_OTP_ONCE"] = args.otp.strip()

        if args.if_configured and not _has_credentials():
            _write_log(args.log_file, "[SKIP] CattleEye credentials not configured in .env.local")
            return

        if args.list_farms:
            token = get_access_token(otp_code=args.otp, totp_secret=args.totp_secret)
            farms = list_active_farms(token)
            for f in farms:
                _write_log(args.log_file, f"FARM id={f.get('id')} name={f.get('name')} orgId={f.get('orgId')} tz={f.get('timezone')}")
            return

        sync_state_path = args.config.parent / "cattleeye_sync_state.json"
        to_dt = date.fromisoformat(args.to_date) if args.to_date else date.today()

        if args.from_date:
            from_dt = date.fromisoformat(args.from_date)
        elif args.max_history:
            from_dt = date(2020, 1, 1)
        elif args.auto_sync:
            state = {}
            if sync_state_path.exists():
                try:
                    state = json.loads(sync_state_path.read_text(encoding="utf-8-sig"))
                except Exception:
                    state = {}
            from_dt = (to_dt - timedelta(days=14)) if state.get("initial_backfill_done") else date(2020, 1, 1)
        else:
            from_dt = to_dt - timedelta(days=args.days)

        if args.refresh_videos:
            import sys
            if str(REPO_ROOT) not in sys.path:
                sys.path.insert(0, str(REPO_ROOT))
            from backend.auth import resolve_farm_db_conn
            from backend.cattleeye_client import refresh_farm_video_cache
            ident = _load_farm_identity(args.config)
            fid = str(ident.get("farm_id") or os.getenv("FARM_ID") or "").strip()
            if not fid:
                raise RuntimeError("Missing farm_id in farm_identity.json / FARM_ID")
            conn = resolve_farm_db_conn(fid)
            try:
                vstats = refresh_farm_video_cache(fid, conn)
                _write_log(args.log_file, f"CattleEye video cache refreshed: {vstats}")
            finally:
                conn.close()
            return

        paths = export_range_resilient(
            from_dt,
            to_dt,
            out_dir=args.out_dir,
            farm_id=args.farm,
            config_path=args.config,
            log_file=args.log_file,
        )
        if args.auto_sync or args.mark_synced:
            sync_state_path.parent.mkdir(parents=True, exist_ok=True)
            sync_state_path.write_text(
                json.dumps(
                    {
                        "initial_backfill_done": True,
                        "last_sync_at": datetime.now().isoformat(),
                        "last_from": from_dt.isoformat(),
                        "last_to": to_dt.isoformat(),
                        "last_file": paths[0].name,
                        "files_count": len(paths),
                    },
                    indent=2,
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        for p in paths:
            _write_log(args.log_file, f"Downloaded CattleEye CSV -> {p}")
        if args.auto_sync:
            try:
                import sys
                if str(REPO_ROOT) not in sys.path:
                    sys.path.insert(0, str(REPO_ROOT))
                from backend.auth import resolve_farm_db_conn
                from backend.cattleeye_client import refresh_farm_video_cache
                ident = _load_farm_identity(args.config)
                fid = str(ident.get("farm_id") or os.getenv("FARM_ID") or "0320013").strip() or "0320013"
                conn = resolve_farm_db_conn(fid)
                try:
                    vstats = refresh_farm_video_cache(fid, conn)
                    _write_log(args.log_file, f"CattleEye 24h video cache refreshed: {vstats}")
                finally:
                    conn.close()
            except Exception as vexc:
                _write_log(args.log_file, f"WARN video cache refresh failed: {vexc}")
    except Exception as exc:
        _write_log(args.log_file, f"ERROR: {exc}")
        raise


if __name__ == "__main__":
    main()
