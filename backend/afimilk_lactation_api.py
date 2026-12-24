"""BakAI-II API router for AfiFarm cow lactation history export, manifest tracking, and Excel ingestion."""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import subprocess
import threading
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request
from psycopg2.extras import Json
from pydantic import BaseModel

from backend.auth import (
    is_trusted_local_or_agent_request,
    require_farm_access,
    resolve_farm_db_conn,
)
from ingestion.ingest_afimilk_lactation import (
    ensure_afimilk_lactation_schema,
    ingest_lactation_folder,
    read_lactation_manifest,
)

logger = logging.getLogger("bakai.afimilk_lactation")

router = APIRouter(prefix="/api/farms/{farm_id}/afimilk-lactation", tags=["afimilk-lactation"])

REPO_ROOT = Path(__file__).resolve().parents[1]
LAUNCHER_PATH = REPO_ROOT / "edge_agent" / "robot_runner" / "Run-AfimilkLactation.ps1"


def _resolve_afimilk_export_dir(config_path: str = r"C:\BakAI2_Data\config\farm_identity.json") -> Path:
    env_dir = os.getenv("BAKAI_AFIMILK_EXPORT_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    p = Path(config_path)
    if p.exists():
        try:
            cfg = json.loads(p.read_text(encoding="utf-8-sig"))
            if cfg.get("afimilk_export_dir"):
                return Path(cfg["afimilk_export_dir"])
        except Exception:
            pass
    return Path(r"C:\BakAI2_Data\exports\afimilk")


def _ensure_runs_schema(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS afimilk_lactation_runs (
                run_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                farm_id VARCHAR(20) NOT NULL,
                mode VARCHAR(30) NOT NULL DEFAULT 'queue',
                requested_cows JSONB NOT NULL DEFAULT '[]'::jsonb,
                all_herd BOOLEAN NOT NULL DEFAULT FALSE,
                skip_existing BOOLEAN NOT NULL DEFAULT TRUE,
                status VARCHAR(30) NOT NULL DEFAULT 'pending',
                exit_code INT,
                cow_list_file TEXT,
                output_dir TEXT,
                manifest_path TEXT,
                log_path TEXT,
                saved_count INT NOT NULL DEFAULT 0,
                skipped_count INT NOT NULL DEFAULT 0,
                failed_cows JSONB NOT NULL DEFAULT '[]'::jsonb,
                uploaded_count INT NOT NULL DEFAULT 0,
                upload_errors JSONB NOT NULL DEFAULT '[]'::jsonb,
                manifest_rows JSONB NOT NULL DEFAULT '[]'::jsonb,
                log_tail TEXT,
                job_id INT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                completed_at TIMESTAMPTZ
            );
            CREATE INDEX IF NOT EXISTS idx_afimilk_lact_runs_farm
                ON afimilk_lactation_runs (farm_id, created_at DESC);
            """
        )
    conn.commit()


class LactationRunRequest(BaseModel):
    cows: list[str] = []
    all_herd: bool = False
    limit: int = 0
    skip_existing: bool = True
    no_upload: bool = False
    wait: bool = False


class LactationReportPayload(BaseModel):
    run_id: str = ""
    exit_code: int = 0
    cow_list_file: str = ""
    output_dir: str = ""
    manifest_path: str = ""
    log_path: str = ""
    saved_count: int = 0
    skipped_count: int = 0
    failed_cows: list[dict[str, Any]] = []
    uploaded_count: int = 0
    upload_errors: list[str] = []
    manifest_rows: list[dict[str, Any]] = []
    log_tail: str = ""


class LactationFolderImportRequest(BaseModel):
    folder_path: str = ""
    force: bool = False


def _clean_cows(cows: list[str]) -> list[str]:
    out: list[str] = []
    for raw in cows or []:
        for tok in str(raw or "").replace(",", " ").replace(";", " ").split():
            t = tok.strip().lstrip("#")
            if t.isdigit() and t not in out:
                out.append(t)
    return out


def _status_from_exit(exit_code: int, saved_count: int, skipped_count: int) -> str:
    if exit_code == 0:
        return "completed"
    if exit_code == 2 and (saved_count > 0 or skipped_count > 0):
        return "partial"
    if exit_code == 9:
        return "stopped_by_user"
    return "failed"


def _build_ps_wrapper_script(
    run_id: str,
    cows: list[str],
    all_herd: bool,
    limit: int,
    skip_existing: bool,
    no_upload: bool,
) -> str:
    """Build a small Edge_JobRunner wrapper script that invokes installed Run-AfimilkLactation.ps1 (never overwriting robot files)."""
    lines = [
        "# Dynamic job wrapper for Run-AfimilkLactation.ps1 (never overwrites Bakai2_AfimilkLactation.ps1)",
        "$here = $PSScriptRoot",
        '$launcher = Join-Path $here "Run-AfimilkLactation.ps1"',
        'if (-not (Test-Path -LiteralPath $launcher)) { Write-Error "Run-AfimilkLactation.ps1 missing"; exit 1 }',
        '. (Join-Path $here "Bakai2_Paths.ps1")',
        "$null = Resolve-BakaiPaths",
        '$expDir = [string]$script:BakaiAfimilkExport',
        'if ([string]::IsNullOrWhiteSpace($expDir)) { $expDir = Join-Path $script:BakaiDataRoot "exports\afimilk" }',
        'if (-not (Test-Path -LiteralPath $expDir)) { New-Item -ItemType Directory -Path $expDir -Force | Out-Null }',
        f'$params = @{{ RunId = "{run_id}" }}',
    ]
    if cows:
        cow_lines = "`r`n".join(cows)
        lines.extend([
            f'$cowFile = Join-Path $expDir "lactation_job_{run_id[:8]}.txt"',
            f'[System.IO.File]::WriteAllText($cowFile, "{cow_lines}", [System.Text.UTF8Encoding]::new($false))',
            '$params["CowList"] = $cowFile',
        ])
    elif all_herd:
        lines.append('$params["AllHerd"] = $true')
    if limit > 0:
        lines.append(f'$params["Limit"] = {int(limit)}')
    if skip_existing:
        lines.append('$params["SkipExisting"] = $true')
    if no_upload:
        lines.append('$params["NoUpload"] = $true')
    lines.extend([
        "& powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File $launcher @params",
        "exit $LASTEXITCODE",
    ])
    return "\r\n".join(lines) + "\r\n"


@router.post("/run")
def queue_lactation_export(
    farm_id: str,
    req: LactationRunRequest,
    request: Request,
    x_api_key: str | None = Header(default=None),
):
    """Queue an AfiFarm cow lactation export job for the edge agent (uses wrapper Job_AfimilkLactation.ps1)."""
    if not is_trusted_local_or_agent_request(request, x_api_key, farm_id):
        require_farm_access(request, farm_id, allow_viewer=False)

    cows = _clean_cows(req.cows)
    if not cows and not req.all_herd:
        raise HTTPException(status_code=400, detail="Provide explicit cows list or set all_herd=true")

    run_id = str(uuid.uuid4())
    wrapper = _build_ps_wrapper_script(
        run_id=run_id,
        cows=cows,
        all_herd=req.all_herd,
        limit=req.limit,
        skip_existing=req.skip_existing,
        no_upload=req.no_upload,
    )

    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_runs_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS robot_jobs (
                    id SERIAL PRIMARY KEY,
                    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
                    script_name VARCHAR(100) NOT NULL,
                    script_content TEXT NOT NULL,
                    status VARCHAR(20) NOT NULL DEFAULT 'pending',
                    log_output TEXT,
                    created_at TIMESTAMP DEFAULT NOW(),
                    completed_at TIMESTAMP
                );
                """
            )
            cur.execute(
                """
                INSERT INTO robot_jobs (farm_id, script_name, script_content, status)
                VALUES (%s, 'Job_AfimilkLactation.ps1', %s, 'pending')
                RETURNING id;
                """,
                (farm_id, wrapper),
            )
            job_id = cur.fetchone()["id"]
            cur.execute(
                """
                INSERT INTO afimilk_lactation_runs (
                    run_id, farm_id, mode, requested_cows, all_herd, skip_existing, status, job_id
                )
                VALUES (%s::uuid, %s, 'queue', %s, %s, %s, 'queued', %s)
                RETURNING run_id::text, farm_id, status, job_id, created_at;
                """,
                (run_id, farm_id, Json(cows), req.all_herd, req.skip_existing, job_id),
            )
            rec = dict(cur.fetchone())
        conn.commit()
        return {"ok": True, **rec, "cows_count": len(cows)}
    finally:
        conn.close()


def _execute_local_run(
    farm_id: str,
    run_id: str,
    cow_list_file: str,
    all_herd: bool,
    limit: int,
    skip_existing: bool,
    no_upload: bool,
) -> dict[str, Any]:
    cmd = [
        "powershell.exe",
        "-NoProfile",
        "-STA",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(LAUNCHER_PATH),
        "-RunId",
        run_id,
    ]
    if cow_list_file:
        cmd.extend(["-CowList", cow_list_file])
    elif all_herd:
        cmd.append("-AllHerd")
    if limit > 0:
        cmd.extend(["-Limit", str(limit)])
    if skip_existing:
        cmd.append("-SkipExisting")
    if no_upload:
        cmd.append("-NoUpload")

    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600)
    today_tag = dt.date.today().strftime("%Y%m%d")
    out_dir = _resolve_afimilk_export_dir() / f"lactation_{farm_id}_{today_tag}"
    manifest_rows = read_lactation_manifest(out_dir / "manifest.csv")
    saved_cnt = sum(1 for m in manifest_rows if m["status"] == "saved")
    skip_cnt = sum(1 for m in manifest_rows if m["status"] == "skipped_existing")
    failed = [m for m in manifest_rows if m["status"] not in ("saved", "skipped_existing")]

    st = _status_from_exit(proc.returncode, saved_cnt, skip_cnt)
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_runs_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE afimilk_lactation_runs
                SET status = %s,
                    exit_code = %s,
                    output_dir = COALESCE(NULLIF(output_dir, ''), %s),
                    manifest_path = COALESCE(NULLIF(manifest_path, ''), %s),
                    saved_count = CASE WHEN saved_count > 0 THEN saved_count ELSE %s END,
                    skipped_count = CASE WHEN skipped_count > 0 THEN skipped_count ELSE %s END,
                    failed_cows = CASE WHEN jsonb_array_length(failed_cows) > 0 THEN failed_cows ELSE %s END,
                    manifest_rows = CASE WHEN jsonb_array_length(manifest_rows) > 0 THEN manifest_rows ELSE %s END,
                    log_tail = COALESCE(NULLIF(log_tail, ''), %s),
                    completed_at = COALESCE(completed_at, NOW())
                WHERE run_id = %s::uuid
                RETURNING run_id::text, farm_id, status, exit_code, output_dir, manifest_path,
                          saved_count, skipped_count, failed_cows, uploaded_count, upload_errors, manifest_rows, completed_at;
                """,
                (
                    st,
                    proc.returncode,
                    str(out_dir),
                    str(out_dir / "manifest.csv"),
                    saved_cnt,
                    skip_cnt,
                    Json(failed),
                    Json(manifest_rows),
                    (proc.stdout + "\n" + proc.stderr).strip()[-4000:] if (proc.stdout or proc.stderr) else "",
                    run_id,
                ),
            )
            row = cur.fetchone()
        conn.commit()
        return dict(row) if row else {"run_id": run_id, "exit_code": proc.returncode, "status": st}
    finally:
        conn.close()


@router.post("/run-local")
def run_local_lactation_export(
    farm_id: str,
    req: LactationRunRequest,
    request: Request,
    x_api_key: str | None = Header(default=None),
):
    """Trigger Bakai2_AfimilkLactation.ps1 directly on this farm PC (with explicit -CowList under C:\\BakAI2_Data\\exports\\afimilk)."""
    if not is_trusted_local_or_agent_request(request, x_api_key, farm_id):
        require_farm_access(request, farm_id, allow_viewer=False)

    if not LAUNCHER_PATH.exists():
        raise HTTPException(status_code=500, detail=f"Launcher missing: {LAUNCHER_PATH}")

    cows = _clean_cows(req.cows)
    if not cows and not req.all_herd:
        raise HTTPException(status_code=400, detail="Provide explicit cows list or set all_herd=true")

    exp_dir = _resolve_afimilk_export_dir()
    exp_dir.mkdir(parents=True, exist_ok=True)
    cow_list_file = ""
    if cows:
        ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        cf = exp_dir / f"lactation_api_{farm_id}_{ts}.txt"
        cf.write_text("\n".join(cows) + "\n", encoding="utf-8")
        cow_list_file = str(cf)

    run_id = str(uuid.uuid4())
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_runs_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO afimilk_lactation_runs (
                    run_id, farm_id, mode, requested_cows, all_herd, skip_existing, status, cow_list_file
                )
                VALUES (%s::uuid, %s, 'local', %s, %s, %s, 'running', %s)
                """,
                (run_id, farm_id, Json(cows), req.all_herd, req.skip_existing, cow_list_file),
            )
        conn.commit()
    finally:
        conn.close()

    if req.wait:
        return _execute_local_run(
            farm_id, run_id, cow_list_file, req.all_herd, req.limit, req.skip_existing, req.no_upload
        )

    t = threading.Thread(
        target=_execute_local_run,
        args=(farm_id, run_id, cow_list_file, req.all_herd, req.limit, req.skip_existing, req.no_upload),
        daemon=True,
    )
    t.start()
    return {
        "ok": True,
        "run_id": run_id,
        "farm_id": farm_id,
        "status": "running",
        "cow_list_file": cow_list_file,
        "cows_count": len(cows),
    }


@router.post("/report")
def report_lactation_run(
    farm_id: str,
    payload: LactationReportPayload,
    request: Request,
    x_api_key: str | None = Header(default=None),
):
    """Receive structured exit code, manifest.csv rows, and log tail from Run-AfimilkLactation.ps1."""
    if not is_trusted_local_or_agent_request(request, x_api_key, farm_id):
        require_farm_access(request, farm_id, allow_viewer=False)

    st = _status_from_exit(payload.exit_code, payload.saved_count, payload.skipped_count)
    rid = payload.run_id.strip() if payload.run_id and len(payload.run_id.strip()) == 36 else str(uuid.uuid4())
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_runs_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO afimilk_lactation_runs (
                    run_id, farm_id, mode, status, exit_code, cow_list_file, output_dir, manifest_path,
                    log_path, saved_count, skipped_count, failed_cows, uploaded_count, upload_errors,
                    manifest_rows, log_tail, completed_at
                )
                VALUES (%s::uuid, %s, 'agent_report', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
                ON CONFLICT (run_id) DO UPDATE SET
                    status = EXCLUDED.status,
                    exit_code = EXCLUDED.exit_code,
                    cow_list_file = COALESCE(NULLIF(EXCLUDED.cow_list_file, ''), afimilk_lactation_runs.cow_list_file),
                    output_dir = EXCLUDED.output_dir,
                    manifest_path = EXCLUDED.manifest_path,
                    log_path = EXCLUDED.log_path,
                    saved_count = EXCLUDED.saved_count,
                    skipped_count = EXCLUDED.skipped_count,
                    failed_cows = EXCLUDED.failed_cows,
                    uploaded_count = EXCLUDED.uploaded_count,
                    upload_errors = EXCLUDED.upload_errors,
                    manifest_rows = EXCLUDED.manifest_rows,
                    log_tail = EXCLUDED.log_tail,
                    completed_at = NOW()
                RETURNING run_id::text, status, exit_code, saved_count, skipped_count, uploaded_count, output_dir;
                """,
                (
                    rid,
                    farm_id,
                    st,
                    payload.exit_code,
                    payload.cow_list_file,
                    payload.output_dir,
                    payload.manifest_path,
                    payload.log_path,
                    payload.saved_count,
                    payload.skipped_count,
                    Json(payload.failed_cows),
                    payload.uploaded_count,
                    Json(payload.upload_errors),
                    Json(payload.manifest_rows),
                    payload.log_tail,
                ),
            )
            row = dict(cur.fetchone())
        conn.commit()
        return {"ok": True, **row}
    finally:
        conn.close()


@router.post("/import-folder")
def import_lactation_folder_endpoint(
    farm_id: str,
    req: LactationFolderImportRequest,
    request: Request,
    x_api_key: str | None = Header(default=None),
):
    """Verify manifest.csv and ingest already-exported <cow>.xlsx files into Postgres (no UI automation run)."""
    if not is_trusted_local_or_agent_request(request, x_api_key, farm_id):
        require_farm_access(request, farm_id, allow_viewer=False)

    target = Path(req.folder_path) if req.folder_path.strip() else (
        _resolve_afimilk_export_dir() / f"lactation_{farm_id}_{dt.date.today().strftime('%Y%m%d')}"
    )
    if not target.exists():
        raise HTTPException(status_code=404, detail=f"Export folder not found: {target}")
    return ingest_lactation_folder(target, farm_id=farm_id, force=req.force)


@router.get("/latest")
def get_latest_lactation_status(
    farm_id: str,
    request: Request,
    x_api_key: str | None = Header(default=None),
):
    """Return latest recorded run, live today manifest.csv truth, and DB coverage in afimilk_lactation_daily."""
    if not is_trusted_local_or_agent_request(request, x_api_key, farm_id):
        require_farm_access(request, farm_id, allow_viewer=True)

    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_runs_schema(conn)
        ensure_afimilk_lactation_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT run_id::text, mode, status, exit_code, cow_list_file, output_dir, manifest_path,
                       log_path, saved_count, skipped_count, failed_cows, uploaded_count, upload_errors,
                       manifest_rows, created_at, completed_at
                FROM afimilk_lactation_runs
                WHERE farm_id = %s
                ORDER BY created_at DESC
                LIMIT 5;
                """,
                (farm_id,),
            )
            recent_runs = [dict(r) for r in cur.fetchall()]
            cur.execute(
                """
                SELECT COUNT(*) AS total_rows,
                       COUNT(DISTINCT farm_tag) AS cows_covered,
                       MIN(report_date) AS min_date,
                       MAX(report_date) AS max_date
                FROM afimilk_lactation_daily;
                """
            )
            db_cov = dict(cur.fetchone() or {})

        # Also read local today's manifest.csv directly as ground truth if present on edge PC
        today_dir = _resolve_afimilk_export_dir() / f"lactation_{farm_id}_{dt.date.today().strftime('%Y%m%d')}"
        live_manifest = read_lactation_manifest(today_dir / "manifest.csv")
        return {
            "farm_id": farm_id,
            "db_coverage": db_cov,
            "recent_runs": recent_runs,
            "today_output_dir": str(today_dir),
            "today_manifest": {
                "total": len(live_manifest),
                "saved": sum(1 for m in live_manifest if m["status"] == "saved"),
                "skipped_existing": sum(1 for m in live_manifest if m["status"] == "skipped_existing"),
                "failed": [m for m in live_manifest if m["status"] not in ("saved", "skipped_existing")],
                "rows": live_manifest,
            },
        }
    finally:
        conn.close()
