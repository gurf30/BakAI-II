"""Provision cloud infrastructure for a new BakAI-II farm (Neon DB + schema + Core registration + optional Render env sync).

Usage examples:
  # Dry run check for farm 155100 (no DB changes):
  python scripts/provision_farm_cloud.py --farm-id 155100 --farm-name "אבידן יובל – באר טוביה" --dry-run

  # Create DB on same Neon cluster, initialize 62+ tables, register farm & generate keys:
  python scripts/provision_farm_cloud.py --farm-id 155100 --farm-name "אבידן יובל – באר טוביה" --write-local-env

  # With external Neon DB URL and automatic Render env var update:
  python scripts/provision_farm_cloud.py --farm-id 155100 --farm-name "אבידן יובל – באר טוביה" \
      --farm-db-url "postgresql://..." --render-api-key "rnd_..." --render-service-id "srv-..."
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import httpx
import psycopg2
import psycopg2.extras
from psycopg2 import sql
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

load_dotenv(REPO_ROOT / ".env")
load_dotenv(REPO_ROOT / ".env.local", override=True)

from backend.auth import (
    create_access_code_record,
    ensure_auth_schema,
    ensure_farm_core_schema,
    generate_access_code,
    hash_code,
    invalidate_farm_cache,
)
from ingestion.ingest_afimilk_lactation import ensure_afimilk_lactation_schema


def _derive_db_url(base_url: str, new_db_name: str) -> str:
    p = urlparse(base_url)
    return urlunparse((p.scheme, p.netloc, f"/{new_db_name}", p.params, p.query, p.fragment))


def _set_local_env(env_path: Path, key: str, val: str) -> None:
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    esc = f"'{val}'" if "'" not in val else '"' + val.replace("\\", "\\\\").replace('"', '\\"') + '"'
    new_line = f"{key}={esc}"
    pat = re.compile(rf"^\s*{re.escape(key)}=")
    replaced = False
    for idx, ln in enumerate(lines):
        if pat.match(ln):
            lines[idx] = new_line
            replaced = True
    if not replaced:
        lines.append(new_line)
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _push_render_env_var(api_key: str, service_id: str, env_key: str, env_val: str) -> dict:
    headers = {"Authorization": f"Bearer {api_key.strip()}", "Accept": "application/json", "Content-Type": "application/json"}
    url = f"https://api.render.com/v1/services/{service_id.strip()}/env-vars/{env_key}"
    r = httpx.put(url, headers=headers, json={"value": env_val}, timeout=20.0)
    if r.status_code not in (200, 201):
        raise RuntimeError(f"Render API PUT failed HTTP {r.status_code}: {r.text[:200]}")
    return {"status": "ok", "http": r.status_code}


def main() -> int:
    ap = argparse.ArgumentParser(description="Provision BakAI-II cloud resources for a farm")
    ap.add_argument("--farm-id", required=True, help="Official farm ID (e.g. 155100)")
    ap.add_argument("--farm-name", required=True, help="Farm display name")
    ap.add_argument("--db-env-var", default="", help="Render DB env var name (default DATABASE_URL_<farm_id>)")
    ap.add_argument("--db-name", default="", help="Database name to create on Neon cluster (default bakai_farm_<farm_id>)")
    ap.add_argument("--farm-db-url", default="", help="Explicit Neon DB connection URL if created separately")
    ap.add_argument("--render-api-key", default=os.getenv("RENDER_API_KEY", ""), help="Optional Render API key to push env var automatically")
    ap.add_argument("--render-service-id", default=os.getenv("RENDER_SERVICE_ID", ""), help="Optional Render service ID (srv-...)")
    ap.add_argument("--rotate-agent-key", action="store_true", help="Force generating a new agent_api_key even if already set")
    ap.add_argument("--no-codes", action="store_true", help="Skip generating admin/viewer access codes")
    ap.add_argument("--write-local-env", action="store_true", help="Also write db_env_var into local .env.local")
    ap.add_argument("--dry-run", action="store_true", help="Check current state without creating DB or modifying farms")
    args = ap.parse_args()

    farm_id = re.sub(r"\s+", "", args.farm_id)
    if not re.fullmatch(r"[A-Za-z0-9_-]{3,20}", farm_id):
        raise SystemExit(f"Invalid farm_id: {farm_id!r}")

    core_url = os.getenv("DATABASE_URL") or os.getenv("NEON_DATABASE_URL")
    if not core_url:
        raise SystemExit("DATABASE_URL is missing in .env / .env.local")

    db_env_var = (args.db_env_var or f"DATABASE_URL_{farm_id}").strip()
    db_name = (args.db_name or f"bakai_farm_{farm_id.lower()}").strip()
    if not re.fullmatch(r"[a-z0-9_]+", db_name):
        raise SystemExit(f"Unsafe db_name: {db_name!r}")

    farm_db_url = args.farm_db_url.strip() or _derive_db_url(core_url, db_name)
    create_on_cluster = not bool(args.farm_db_url.strip())

    report: dict = {
        "dry_run": args.dry_run,
        "farm_id": farm_id,
        "farm_name": args.farm_name.strip(),
        "db_env_var": db_env_var,
        "db_name": db_name if create_on_cluster else urlparse(farm_db_url).path.lstrip("/"),
        "db_exists": False,
        "db_created": False,
        "schema_tables": 0,
        "farm_registered": False,
        "agent_api_key": None,
        "admin_code": None,
        "viewer_code": None,
        "render_env_synced": False,
    }

    # 1. Check / create database on Neon
    adm_conn = psycopg2.connect(core_url)
    adm_conn.autocommit = True
    try:
        with adm_conn.cursor() as cur:
            if create_on_cluster:
                cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,))
                exists = cur.fetchone() is not None
                report["db_exists"] = exists
                if not exists and not args.dry_run:
                    cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))
                    report["db_created"] = True
                    report["db_exists"] = True
    finally:
        adm_conn.close()

    # 2. Initialize schema on the farm DB
    if report["db_exists"] and not args.dry_run:
        fconn = psycopg2.connect(farm_db_url, cursor_factory=psycopg2.extras.RealDictCursor)
        try:
            res_sch = ensure_farm_core_schema(fconn, farm_id=farm_id, force=True)
            ensure_afimilk_lactation_schema(fconn)
            report["schema_tables"] = res_sch.get("tables_count", 0)
        finally:
            fconn.close()

    # 3. Register farm in Core DB & check/generate credentials
    core_conn = psycopg2.connect(core_url, cursor_factory=psycopg2.extras.RealDictCursor)
    try:
        ensure_auth_schema(core_conn)
        with core_conn.cursor() as cur:
            cur.execute("SELECT farm_id, farm_name, db_env_var, (agent_api_key_hash IS NOT NULL) AS has_key FROM farms WHERE farm_id = %s", (farm_id,))
            existing_farm = cur.fetchone()
            cur.execute("SELECT COUNT(*) AS cnt FROM access_codes WHERE farm_id = %s AND is_active = TRUE", (farm_id,))
            existing_codes_cnt = int((cur.fetchone() or {}).get("cnt") or 0)

        report["existing_farm"] = dict(existing_farm) if existing_farm else None
        report["existing_active_codes"] = existing_codes_cnt

        if not args.dry_run:
            need_agent_key = args.rotate_agent_key or not (existing_farm and existing_farm.get("has_key"))
            agent_key = generate_access_code(prefix=f"AG{farm_id}") if need_agent_key else None
            agent_hash = hash_code(agent_key) if agent_key else None
            with core_conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO farms (farm_id, farm_name, db_env_var, agent_api_key_hash, is_active)
                    VALUES (%s, %s, %s, %s, TRUE)
                    ON CONFLICT (farm_id) DO UPDATE SET
                        farm_name = EXCLUDED.farm_name,
                        db_env_var = EXCLUDED.db_env_var,
                        agent_api_key_hash = COALESCE(EXCLUDED.agent_api_key_hash, farms.agent_api_key_hash),
                        is_active = TRUE
                    """,
                    (farm_id, args.farm_name.strip(), db_env_var, agent_hash),
                )
            core_conn.commit()
            invalidate_farm_cache(farm_id)
            report["farm_registered"] = True
            report["agent_api_key"] = agent_key or "(already configured - unchanged)"

            if not args.no_codes and existing_codes_cnt == 0:
                adm = create_access_code_record(label=f"מנהל רפת - {args.farm_name.strip()}", role="farm_admin", farm_id=farm_id)
                vw = create_access_code_record(label=f"צפייה וצ'אט - {args.farm_name.strip()}", role="farm_viewer_ai", farm_id=farm_id)
                report["admin_code"] = adm["plain_code"]
                report["viewer_code"] = vw["plain_code"]
    finally:
        core_conn.close()

    # 4. Write local .env.local if requested
    if args.write_local_env and not args.dry_run:
        _set_local_env(REPO_ROOT / ".env.local", db_env_var, farm_db_url)
        report["wrote_local_env"] = True

    # 5. Push Render env var if Render credentials provided
    if args.render_api_key and args.render_service_id and not args.dry_run:
        report["render_result"] = _push_render_env_var(args.render_api_key, args.render_service_id, db_env_var, farm_db_url)
        report["render_env_synced"] = True
    else:
        report["render_manual_step"] = {
            "env_key": db_env_var,
            "env_value": farm_db_url if not args.dry_run else "<will_be_generated_on_run>",
        }

    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
