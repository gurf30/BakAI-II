"""BakAI-II API router for AfiFarm hourly heat-graph/rumination export, live alert cow lists, and run tracking."""
from __future__ import annotations

import json
import logging
import os
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request
from psycopg2.extras import Json
from pydantic import BaseModel

from backend.auth import (
    is_trusted_local_or_agent_request,
    require_farm_access,
    resolve_farm_db_conn,
)
from ingestion.ingest_afimilk_rumination import (
    ensure_afimilk_rumination_schema,
    ingest_rumination_folder,
)

logger = logging.getLogger("bakai.afimilk_rumination")

router = APIRouter(prefix="/api/farms/{farm_id}/afimilk-rumination", tags=["afimilk-rumination"])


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
            CREATE TABLE IF NOT EXISTS afimilk_rumination_runs (
                run_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                farm_id VARCHAR(20) NOT NULL,
                mode VARCHAR(30) NOT NULL DEFAULT 'queue',
                source_mode VARCHAR(30) NOT NULL DEFAULT 'manual',
                requested_cows JSONB NOT NULL DEFAULT '[]'::jsonb,
                skip_existing BOOLEAN NOT NULL DEFAULT FALSE,
                status VARCHAR(30) NOT NULL DEFAULT 'pending',
                exit_code INT,
                cow_list_file TEXT,
                output_dir TEXT,
                manifest_path TEXT,
                log_path TEXT,
                saved_count INT NOT NULL DEFAULT 0,
                skipped_count INT NOT NULL DEFAULT 0,
                no_graph_count INT NOT NULL DEFAULT 0,
                failed_cows JSONB NOT NULL DEFAULT '[]'::jsonb,
                uploaded_count INT NOT NULL DEFAULT 0,
                upload_errors JSONB NOT NULL DEFAULT '[]'::jsonb,
                manifest_rows JSONB NOT NULL DEFAULT '[]'::jsonb,
                log_tail TEXT,
                job_id INT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                completed_at TIMESTAMPTZ
            );
            ALTER TABLE afimilk_rumination_runs
                ADD COLUMN IF NOT EXISTS source_mode VARCHAR(30) NOT NULL DEFAULT 'manual',
                ADD COLUMN IF NOT EXISTS no_graph_count INT NOT NULL DEFAULT 0;
            CREATE INDEX IF NOT EXISTS idx_afi_rum_runs_farm
                ON afimilk_rumination_runs (farm_id, created_at DESC);
            """
        )
    conn.commit()


class RuminationRunRequest(BaseModel):
    cows: list[str] = []
    from_alerts: bool = False
    limit: int = 0
    skip_existing: bool = False
    no_upload: bool = False
    settle_ms: int = 5000
    graph_timeout_sec: int = 22


class RuminationReportPayload(BaseModel):
    run_id: str = ""
    mode: str = "agent_report"
    source_mode: str = "manual"
    requested_cows: list[str] = []
    exit_code: int = 0
    cow_list_file: str = ""
    output_dir: str = ""
    manifest_path: str = ""
    log_path: str = ""
    saved_count: int = 0
    skipped_count: int = 0
    no_graph_count: int = 0
    failed_cows: list[dict[str, Any]] = []
    uploaded_count: int = 0
    upload_errors: list[str] = []
    manifest_rows: list[dict[str, Any]] = []
    log_tail: str = ""
    status_override: str = ""


class RuminationFolderImportRequest(BaseModel):
    folder_path: str
    force: bool = False


def _clean_cows(cows: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in cows or []:
        for tok in str(raw or "").replace(",", " ").replace(";", " ").split():
            t = tok.strip().lstrip("#")
            if t.isdigit() and t not in seen:
                seen.add(t)
                out.append(t)
    return out


def get_active_distress_heat_cows(conn) -> dict[str, Any]:
    """Build a deduplicated numeric cow-tag list from live AfiFarm DISTRESS + READY_INSEM feeds."""
    distress_cows: list[str] = []
    ready_cows: list[str] = []
    feed_meta: dict[str, Any] = {}
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT feed_key, last_report_at, last_file_name, active_count, active_cows
            FROM afimilk_live_feed_status
            WHERE feed_key IN ('DISTRESS', 'READY_INSEM')
            """
        )
        for row in cur.fetchall():
            fk = str(row["feed_key"])
            raw_list = row.get("active_cows") or []
            tags = _clean_cows([str(item.get("farm_tag") or "") for item in raw_list if isinstance(item, dict)])
            feed_meta[fk] = {
                "last_report_at": row["last_report_at"].isoformat() if row.get("last_report_at") else None,
                "last_file_name": row.get("last_file_name"),
                "active_count": int(row.get("active_count") or 0),
                "tags": tags,
            }
            if fk == "DISTRESS":
                distress_cows = tags
            elif fk == "READY_INSEM":
                ready_cows = tags

    combined = _clean_cows(distress_cows + ready_cows)
    return {
        "cows": combined,
        "count": len(combined),
        "distress_cows": distress_cows,
        "ready_insem_cows": ready_cows,
        "feeds": feed_meta,
    }


def _status_from_exit(
    exit_code: int,
    saved_count: int,
    skipped_count: int,
    no_graph_count: int = 0,
    failed_count: int = 0,
    override: str = "",
) -> str:
    if override.strip():
        return override.strip()[:30]
    if exit_code == 0:
        return "completed"
    if exit_code == 2:
        if saved_count > 0 or skipped_count > 0:
            return "partial"
        if no_graph_count > 0 and failed_count == no_graph_count:
            return "no_graph_data"
        return "failed"
    if exit_code == 9:
        return "stopped_by_user"
    if exit_code == 10:
        return "skipped_busy"
    return "failed"


def _build_ps_wrapper_script(
    run_id: str,
    cows: list[str],
    limit: int,
    skip_existing: bool,
    no_upload: bool,
    settle_ms: int,
    graph_timeout_sec: int,
) -> str:
    """Build an Edge_JobRunner wrapper script invoking installed Run-AfimilkRumination.ps1 (never overwrites robot files)."""
    cow_lines = "`r`n".join(cows)
    lines = [
        "# Dynamic job wrapper for Run-AfimilkRumination.ps1 (never overwrites Bakai2_AfimilkRumination.ps1)",
        "$repoRoot = $env:BAKAI_REPO_ROOT",
        'if ([string]::IsNullOrWhiteSpace($repoRoot)) {',
        '    $cand = Split-Path -Parent $PSScriptRoot',
        '    if (Test-Path -LiteralPath (Join-Path $cand "edge_agent\\robot_runner\\Run-AfimilkRumination.ps1")) { $repoRoot = $cand }',
        '}',
        'if ([string]::IsNullOrWhiteSpace($repoRoot)) {',
        '    $cfgFile = "C:\\BakAI2_Data\\config\\farm_identity.json"',
        '    if (Test-Path -LiteralPath $cfgFile) {',
        '        try { $cfg = Get-Content -LiteralPath $cfgFile -Raw | ConvertFrom-Json; if ($cfg.repo_root) { $repoRoot = [string]$cfg.repo_root } } catch {}',
        '    }',
        '}',
        'if ([string]::IsNullOrWhiteSpace($repoRoot)) { $repoRoot = "C:\\Users\\SagiGurfinkel\\BakAI-II" }',
        '$runnerDir = if (Test-Path -LiteralPath (Join-Path $PSScriptRoot "Run-AfimilkRumination.ps1")) { $PSScriptRoot } else { Join-Path $repoRoot "edge_agent\\robot_runner" }',
        '$launcher = Join-Path $runnerDir "Run-AfimilkRumination.ps1"',
        'if (-not (Test-Path -LiteralPath $launcher)) { Write-Error "Run-AfimilkRumination.ps1 missing at $launcher"; exit 1 }',
        '. (Join-Path $runnerDir "Bakai2_Paths.ps1")',
        "$null = Resolve-BakaiPaths",
        '$expDir = [string]$script:BakaiAfimilkExport',
        'if ([string]::IsNullOrWhiteSpace($expDir)) { $expDir = Join-Path $script:BakaiDataRoot "exports\\afimilk" }',
        'if (-not (Test-Path -LiteralPath $expDir)) { New-Item -ItemType Directory -Path $expDir -Force | Out-Null }',
        f'$cowFile = Join-Path $expDir "rumination_job_{run_id[:8]}.txt"',
        f'[System.IO.File]::WriteAllText($cowFile, "{cow_lines}", [System.Text.UTF8Encoding]::new($false))',
        f'$argList = @("-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", $launcher, "-RunId", "{run_id}", "-CowList", $cowFile)',
    ]
    if limit > 0:
        lines.append(f'$argList += @("-Limit", "{int(limit)}")')
    if skip_existing:
        lines.append('$argList += "-SkipExisting"')
    if no_upload:
        lines.append('$argList += "-NoUpload"')
    if settle_ms > 0:
        lines.append(f'$argList += @("-SettleMs", "{int(settle_ms)}")')
    if graph_timeout_sec > 0:
        lines.append(f'$argList += @("-GraphTimeoutSec", "{int(graph_timeout_sec)}")')
    lines.extend([
        "& powershell.exe @argList",
        "exit $LASTEXITCODE",
    ])
    return "\r\n".join(lines) + "\r\n"


@router.get("/alert-cows")
def get_rumination_alert_cows(
    farm_id: str,
    request: Request,
    x_api_key: str | None = Header(default=None),
):
    """Return deduplicated numeric farm_tags currently in live DISTRESS or READY_INSEM feeds."""
    if not is_trusted_local_or_agent_request(request, x_api_key, farm_id):
        require_farm_access(request, farm_id, allow_viewer=True)

    conn = resolve_farm_db_conn(farm_id)
    try:
        res = get_active_distress_heat_cows(conn)
        return {"farm_id": farm_id, **res}
    finally:
        conn.close()


@router.post("/run")
def queue_rumination_export(
    farm_id: str,
    req: RuminationRunRequest,
    request: Request,
    x_api_key: str | None = Header(default=None),
):
    """Queue an AfiFarm hourly heat-graph/rumination export job for Edge_JobRunner (explicit cow list required)."""
    if not is_trusted_local_or_agent_request(request, x_api_key, farm_id):
        require_farm_access(request, farm_id, allow_viewer=False)

    cows = _clean_cows(req.cows)
    source_mode = "manual"

    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_runs_schema(conn)
        if not cows:
            if not req.from_alerts:
                raise HTTPException(
                    status_code=400,
                    detail="Explicit non-empty cows list is required (or pass from_alerts=true)",
                )
            source_mode = "alerts"
            alert_info = get_active_distress_heat_cows(conn)
            cows = alert_info["cows"]
            if not cows:
                return {
                    "ok": False,
                    "skipped": True,
                    "reason": "no_active_distress_or_heat_cows",
                    "farm_id": farm_id,
                    "cows": [],
                    "cows_count": 0,
                }

        run_id = str(uuid.uuid4())
        wrapper = _build_ps_wrapper_script(
            run_id=run_id,
            cows=cows,
            limit=req.limit,
            skip_existing=req.skip_existing,
            no_upload=req.no_upload,
            settle_ms=req.settle_ms,
            graph_timeout_sec=req.graph_timeout_sec,
        )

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
                VALUES (%s, 'Job_AfimilkRumination.ps1', %s, 'pending')
                RETURNING id;
                """,
                (farm_id, wrapper),
            )
            job_id = cur.fetchone()["id"]
            cur.execute(
                """
                INSERT INTO afimilk_rumination_runs (
                    run_id, farm_id, mode, source_mode, requested_cows, skip_existing, status, job_id
                )
                VALUES (%s::uuid, %s, 'queue', %s, %s, %s, 'queued', %s)
                RETURNING run_id::text, farm_id, mode, source_mode, status, job_id, created_at;
                """,
                (run_id, farm_id, source_mode, Json(cows), req.skip_existing, job_id),
            )
            rec = dict(cur.fetchone())
        conn.commit()
        return {"ok": True, **rec, "cows": cows, "cows_count": len(cows)}
    finally:
        conn.close()


@router.post("/report")
def report_rumination_run(
    farm_id: str,
    payload: RuminationReportPayload,
    request: Request,
    x_api_key: str | None = Header(default=None),
):
    """Receive structured exit code, manifest.csv rows, and log tail from Run-AfimilkRumination.ps1."""
    if not is_trusted_local_or_agent_request(request, x_api_key, farm_id):
        require_farm_access(request, farm_id, allow_viewer=False)

    manifest_rows = payload.manifest_rows or []
    saved_count = int(payload.saved_count or 0)
    skipped_count = int(payload.skipped_count or 0)
    no_graph_count = int(payload.no_graph_count or 0)
    failed_cows = list(payload.failed_cows or [])

    if manifest_rows:
        saved_count = sum(1 for m in manifest_rows if str(m.get("status") or "").strip() == "saved")
        skipped_count = sum(1 for m in manifest_rows if str(m.get("status") or "").strip() == "skipped_existing")
        no_graph_count = sum(1 for m in manifest_rows if str(m.get("status") or "").strip() == "no_graph_data")
        failed_cows = [
            {
                "cow": str(m.get("cow") or ""),
                "status": str(m.get("status") or ""),
                "error": str(m.get("error") or ""),
            }
            for m in manifest_rows
            if str(m.get("status") or "").strip() not in ("saved", "skipped_existing")
        ]

    st = _status_from_exit(
        payload.exit_code,
        saved_count,
        skipped_count,
        no_graph_count=no_graph_count,
        failed_count=len(failed_cows),
        override=payload.status_override,
    )
    rid = payload.run_id.strip() if payload.run_id and len(payload.run_id.strip()) == 36 else str(uuid.uuid4())
    req_cows = _clean_cows(payload.requested_cows)

    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_runs_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO afimilk_rumination_runs (
                    run_id, farm_id, mode, source_mode, requested_cows, status, exit_code, cow_list_file,
                    output_dir, manifest_path, log_path, saved_count, skipped_count, no_graph_count,
                    failed_cows, uploaded_count, upload_errors, manifest_rows, log_tail, completed_at
                )
                VALUES (%s::uuid, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
                ON CONFLICT (run_id) DO UPDATE SET
                    status = EXCLUDED.status,
                    exit_code = EXCLUDED.exit_code,
                    requested_cows = CASE
                        WHEN jsonb_array_length(afimilk_rumination_runs.requested_cows) > 0
                        THEN afimilk_rumination_runs.requested_cows
                        ELSE EXCLUDED.requested_cows
                    END,
                    cow_list_file = COALESCE(NULLIF(EXCLUDED.cow_list_file, ''), afimilk_rumination_runs.cow_list_file),
                    output_dir = EXCLUDED.output_dir,
                    manifest_path = EXCLUDED.manifest_path,
                    log_path = EXCLUDED.log_path,
                    saved_count = EXCLUDED.saved_count,
                    skipped_count = EXCLUDED.skipped_count,
                    no_graph_count = EXCLUDED.no_graph_count,
                    failed_cows = EXCLUDED.failed_cows,
                    uploaded_count = EXCLUDED.uploaded_count,
                    upload_errors = EXCLUDED.upload_errors,
                    manifest_rows = EXCLUDED.manifest_rows,
                    log_tail = EXCLUDED.log_tail,
                    completed_at = NOW()
                RETURNING run_id::text, status, exit_code, saved_count, skipped_count, no_graph_count, uploaded_count, output_dir;
                """,
                (
                    rid,
                    farm_id,
                    (payload.mode or "agent_report")[:30],
                    (payload.source_mode or "manual")[:30],
                    Json(req_cows),
                    st,
                    payload.exit_code,
                    payload.cow_list_file,
                    payload.output_dir,
                    payload.manifest_path,
                    payload.log_path,
                    saved_count,
                    skipped_count,
                    no_graph_count,
                    Json(failed_cows),
                    payload.uploaded_count,
                    Json(payload.upload_errors),
                    Json(manifest_rows),
                    payload.log_tail,
                ),
            )
            row = dict(cur.fetchone())
        conn.commit()
        return {"ok": True, **row}
    finally:
        conn.close()


@router.post("/import-folder")
def import_rumination_folder_endpoint(
    farm_id: str,
    req: RuminationFolderImportRequest,
    request: Request,
    x_api_key: str | None = Header(default=None),
):
    """Ingest Status=saved CSV files from an already-exported rumination folder (never executes UI robot)."""
    if not is_trusted_local_or_agent_request(request, x_api_key, farm_id):
        require_farm_access(request, farm_id, allow_viewer=False)

    target = Path(req.folder_path.strip())
    if not req.folder_path.strip() or not target.exists():
        raise HTTPException(status_code=404, detail=f"Export folder not found: {target}")
    return ingest_rumination_folder(target, farm_id=farm_id, force=req.force)


@router.get("/runs")
def list_rumination_runs(
    farm_id: str,
    request: Request,
    limit: int = 20,
    x_api_key: str | None = Header(default=None),
):
    """Return recent hourly heat-graph runs, live alert candidate counts, and DB coverage in afimilk_heat_graph_hourly."""
    if not is_trusted_local_or_agent_request(request, x_api_key, farm_id):
        require_farm_access(request, farm_id, allow_viewer=True)

    lim = max(1, min(int(limit), 100))
    conn = resolve_farm_db_conn(farm_id)
    try:
        _ensure_runs_schema(conn)
        ensure_afimilk_rumination_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT run_id::text, mode, source_mode, requested_cows, status, exit_code,
                       cow_list_file, output_dir, manifest_path, log_path,
                       saved_count, skipped_count, no_graph_count, failed_cows,
                       uploaded_count, upload_errors, manifest_rows, log_tail, job_id,
                       created_at, completed_at
                FROM afimilk_rumination_runs
                WHERE farm_id = %s
                ORDER BY created_at DESC
                LIMIT %s;
                """,
                (farm_id, lim),
            )
            runs = [dict(r) for r in cur.fetchall()]
            cur.execute(
                """
                SELECT COUNT(*) AS total_rows,
                       COUNT(DISTINCT farm_tag) AS cows_covered,
                       MIN(hour_ts) AS min_hour_ts,
                       MAX(hour_ts) AS max_hour_ts,
                       COUNT(*) FILTER (WHERE heat_index IS NOT NULL) AS non_null_heat,
                       COUNT(*) FILTER (WHERE rumination_dev IS NOT NULL) AS non_null_rumination,
                       COUNT(*) FILTER (WHERE eating_dev IS NOT NULL) AS non_null_eating
                FROM afimilk_heat_graph_hourly;
                """
            )
            db_cov = dict(cur.fetchone() or {})
        alerts = get_active_distress_heat_cows(conn)
        return {
            "farm_id": farm_id,
            "db_coverage": db_cov,
            "current_alert_cows": alerts,
            "runs": runs,
        }
    finally:
        conn.close()
