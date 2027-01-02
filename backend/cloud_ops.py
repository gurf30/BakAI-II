"""Cross-farm Cloud Operations, Audit & Remote Fleet Dispatch for BakAI Main (super_admin)."""
from __future__ import annotations

import concurrent.futures
import datetime as dt
import re
from typing import Any
from zoneinfo import ZoneInfo

from psycopg2.extras import RealDictCursor

from backend.auth import (
    ensure_auth_schema,
    get_core_conn,
    resolve_farm_db_conn,
)
from backend.history_backfill import sync_farm_backfill_queue

try:
    IL_TZ = ZoneInfo("Asia/Jerusalem")
except Exception:
    IL_TZ = dt.timezone(dt.timedelta(hours=2))

ALLOWED_REMOTE_ACTIONS = (
    "inspect_logs",
    "task_status",
    "auto_update",
    "edge_agent_sync",
    "daily_exports",
    "auto_history_backfill",
    "historical_backfill",
    "milk_review_sync",
    "vet_visit_sync",
    "cattleeye_sync",
    "insem_entry",
    "treatment_entry",
    "vet_entry",
    "bcs_entry",
)

_FORBIDDEN_SQL_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|GRANT|REVOKE|COPY|EXECUTE|CALL|VACUUM|COMMENT|SECURITY|MERGE|REPLACE|DO|SET\s+ROLE|RESET\s+ROLE|LISTEN|NOTIFY|PREPARE|DEALLOCATE)\b",
    re.IGNORECASE,
)

_SAFE_REPORT_NAMES = {
    "Exits", "Calvings", "Abortions", "DryOff", "Insem", "DiagTreat", "AllEvents", "MilkDaily"
}

_REPORT_ALIASES = {
    "exits": "Exits", "exit": "Exits",
    "calvings": "Calvings", "calving": "Calvings",
    "abortions": "Abortions", "abortion": "Abortions",
    "dryoff": "DryOff", "dry_off": "DryOff",
    "insem": "Insem", "insem_visits": "Insem",
    "diagtreat": "DiagTreat", "diag_treat": "DiagTreat",
    "allevents": "AllEvents", "all_events": "AllEvents", "noa_event": "AllEvents", "noa_events": "AllEvents",
    "milkdaily": "MilkDaily", "milk_daily": "MilkDaily", "noa_daily_milk": "MilkDaily",
}


def _iso(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, dt.datetime):
        d = v if v.tzinfo else v.replace(tzinfo=dt.timezone.utc)
        return d.astimezone(IL_TZ).strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, dt.date):
        return v.isoformat()
    return str(v)


def _list_active_farms() -> list[dict[str, Any]]:
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT farm_id, farm_name, db_env_var FROM farms WHERE is_active = TRUE ORDER BY farm_id"
            )
            return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def resolve_target_farm(
    target_farm: str | None,
    default_farm_id: str = "0320013",
    *,
    allow_all: bool = False,
    allow_core: bool = False,
) -> str:
    """Resolve a farm_id, Hebrew/Latin farm name, 'core', or 'ALL' against active registered farms."""
    raw = str(target_farm or "").strip()
    if not raw:
        return default_farm_id
    low = raw.lower()
    if allow_all and low in ("all", "כל הרפתות", "הכל", "*"):
        return "ALL"
    if allow_core and low in ("core", "central", "ליבה", "בקאי ראשי"):
        return "core"
    if raw == "320013":
        raw = "0320013"

    farms = _list_active_farms()
    for f in farms:
        if str(f["farm_id"]) == raw:
            return str(f["farm_id"])
    for f in farms:
        if raw in str(f.get("farm_name") or "") or low in str(f.get("farm_name") or "").lower():
            return str(f["farm_id"])
    raise ValueError(f"לא נמצאה רפת פעילה התואמת ל־'{target_farm}'")


def _audit_single_farm_coverage(farm_row: dict[str, Any], recent_days: int = 30) -> dict[str, Any]:
    fid = str(farm_row["farm_id"])
    fname = str(farm_row.get("farm_name") or fid)
    out: dict[str, Any] = {
        "farm_id": fid,
        "farm_name": fname,
        "db_accessible": False,
        "tables": {},
        "monthly_gaps": {},
        "recent_daily_missing": [],
        "recent_ingestions": [],
    }
    conn = None
    try:
        conn = resolve_farm_db_conn(fid)
        out["db_accessible"] = True
        with conn.cursor() as cur:
            table_queries = [
                ("DIAG_TREAT", "SELECT COUNT(*) AS c, MIN(event_date::date) AS mn, MAX(event_date::date) AS mx, COUNT(DISTINCT DATE_TRUNC('month', event_date)) AS mc FROM events_ledger WHERE event_category='DIAG_TREAT'"),
                ("NOA_EVENT_AllEvents", "SELECT COUNT(*) AS c, MIN(event_date::date) AS mn, MAX(event_date::date) AS mx, COUNT(DISTINCT DATE_TRUNC('month', event_date)) AS mc FROM events_ledger WHERE event_category='NOA_EVENT'"),
                ("NOA_ENTRIES_כניסות", "SELECT COUNT(*) AS c, MIN(event_date::date) AS mn, MAX(event_date::date) AS mx, COUNT(DISTINCT DATE_TRUNC('month', event_date)) AS mc FROM events_ledger WHERE payload->>'event_type'='כניסות'"),
                ("INSEM", "SELECT COUNT(*) AS c, MIN(event_date::date) AS mn, MAX(event_date::date) AS mx, COUNT(DISTINCT DATE_TRUNC('month', event_date)) AS mc FROM events_ledger WHERE event_category IN ('INSEM','INSEMINATION')"),
                ("CALVING", "SELECT COUNT(*) AS c, MIN(event_date::date) AS mn, MAX(event_date::date) AS mx, COUNT(DISTINCT DATE_TRUNC('month', event_date)) AS mc FROM events_ledger WHERE event_category='CALVING'"),
                ("ABORTION", "SELECT COUNT(*) AS c, MIN(event_date::date) AS mn, MAX(event_date::date) AS mx, COUNT(DISTINCT DATE_TRUNC('month', event_date)) AS mc FROM events_ledger WHERE event_category='ABORTION'"),
                ("DRY_OFF", "SELECT COUNT(*) AS c, MIN(event_date::date) AS mn, MAX(event_date::date) AS mx, COUNT(DISTINCT DATE_TRUNC('month', event_date)) AS mc FROM events_ledger WHERE event_category='DRY_OFF'"),
                ("EXIT", "SELECT COUNT(*) AS c, MIN(event_date::date) AS mn, MAX(event_date::date) AS mx, COUNT(DISTINCT DATE_TRUNC('month', event_date)) AS mc FROM events_ledger WHERE event_category='EXIT'"),
                ("HERD_SNAPSHOT", "SELECT COUNT(*) AS c, MIN(event_date::date) AS mn, MAX(event_date::date) AS mx, COUNT(DISTINCT DATE_TRUNC('month', event_date)) AS mc FROM events_ledger WHERE event_category='HERD_SNAPSHOT'"),
                ("noa_daily_milk", "SELECT COUNT(*) AS c, MIN(milk_date) AS mn, MAX(milk_date) AS mx, COUNT(DISTINCT DATE_TRUNC('month', milk_date)) AS mc FROM noa_daily_milk"),
                ("noa_milk_reviews", "SELECT COUNT(*) AS c, MIN(review_date) AS mn, MAX(review_date) AS mx, COUNT(DISTINCT DATE_TRUNC('month', review_date)) AS mc FROM noa_milk_reviews"),
                ("afimilk_lactation_daily", "SELECT COUNT(*) AS c, MIN(report_date) AS mn, MAX(report_date) AS mx, COUNT(DISTINCT DATE_TRUNC('month', report_date)) AS mc FROM afimilk_lactation_daily"),
                ("afimilk_rumination_history", "SELECT COUNT(*) AS c, MIN(report_date) AS mn, MAX(report_date) AS mx, COUNT(DISTINCT DATE_TRUNC('month', report_date)) AS mc FROM afimilk_rumination_history"),
                ("afimilk_daily_metrics", "SELECT COUNT(*) AS c, MIN(report_at::date) AS mn, MAX(report_at::date) AS mx, COUNT(DISTINCT DATE_TRUNC('month', report_at)) AS mc FROM afimilk_daily_metrics"),
                ("cattleeye_observations", "SELECT COUNT(*) AS c, MIN(observed_date_il) AS mn, MAX(observed_date_il) AS mx, COUNT(DISTINCT DATE_TRUNC('month', observed_date_il)) AS mc FROM cattleeye_observations"),
                ("vet_visits", "SELECT COUNT(*) AS c, MIN(visit_date) AS mn, MAX(visit_date) AS mx, COUNT(DISTINCT DATE_TRUNC('month', visit_date)) AS mc FROM vet_visits"),
                ("trim_tasks", "SELECT COUNT(*) AS c, MIN(created_at::date) AS mn, MAX(created_at::date) AS mx, COUNT(DISTINCT DATE_TRUNC('month', created_at)) AS mc FROM trim_tasks"),
            ]
            for name, sql in table_queries:
                try:
                    cur.execute(sql)
                    r = cur.fetchone()
                    out["tables"][name] = {
                        "rows": int(r["c"] or 0),
                        "min_date": _iso(r["mn"]),
                        "max_date": _iso(r["mx"]),
                        "months_covered": int(r["mc"] or 0),
                    }
                except Exception as exc:
                    conn.rollback()
                    out["tables"][name] = {"error": str(exc)[:120]}

            # Monthly zero-row gap detection from earliest meaningful 2021+ date (or 2021-01) up to current month
            cur.execute("""
                WITH bounds AS (
                    SELECT
                        GREATEST(
                            '2021-01-01'::date,
                            COALESCE(DATE_TRUNC('month', MIN(event_date))::date, DATE_TRUNC('month', CURRENT_DATE)::date)
                        ) AS start_m,
                        DATE_TRUNC('month', CURRENT_DATE)::date AS end_m
                    FROM events_ledger
                    WHERE event_category IN ('DIAG_TREAT','INSEM','INSEMINATION','CALVING','EXIT','NOA_EVENT')
                      AND event_date >= '2021-01-01'
                ),
                months AS (
                    SELECT generate_series((SELECT start_m FROM bounds), (SELECT end_m FROM bounds), '1 month')::date AS m
                ),
                ev AS (
                    SELECT DATE_TRUNC('month', event_date)::date AS m,
                           COUNT(*) FILTER (WHERE event_category='DIAG_TREAT') AS dt_cnt,
                           COUNT(*) FILTER (WHERE payload->>'event_type'='DIAG_TREAT') AS dt_det_cnt,
                           COUNT(DISTINCT event_date::date) FILTER (WHERE payload->>'event_type'='DIAG_TREAT') AS dt_det_days,
                           COUNT(*) FILTER (WHERE event_category='NOA_EVENT') AS noa_ev_cnt,
                           COUNT(DISTINCT event_date::date) FILTER (WHERE event_category='NOA_EVENT') AS noa_ev_days,
                           COUNT(*) FILTER (WHERE payload->>'event_type'='כניסות') AS entry_cnt,
                           COUNT(*) FILTER (WHERE event_category IN ('INSEM','INSEMINATION')) AS insem_cnt,
                           COUNT(*) FILTER (WHERE payload->>'event_type'='INSEM') AS insem_det_cnt,
                           COUNT(DISTINCT event_date::date) FILTER (WHERE payload->>'event_type'='INSEM') AS insem_det_days,
                           COUNT(*) FILTER (WHERE event_category='CALVING') AS calv_cnt,
                           COUNT(*) FILTER (WHERE event_category='ABORTION') AS abort_cnt,
                           COUNT(*) FILTER (WHERE payload->>'event_type'='DRY_OFF') AS dry_det_cnt,
                           COUNT(*) FILTER (WHERE payload->>'event_type'='יבושים') AS dry_all_cnt,
                           COUNT(*) FILTER (WHERE event_category='DRY_OFF') AS dry_cnt,
                           COUNT(*) FILTER (WHERE event_category='EXIT') AS exit_cnt
                    FROM events_ledger
                    GROUP BY 1
                ),
                mk AS (
                    SELECT DATE_TRUNC('month', milk_date)::date AS m, COUNT(DISTINCT milk_date) AS milk_days
                    FROM noa_daily_milk GROUP BY 1
                ),
                mr AS (
                    SELECT DATE_TRUNC('month', review_date)::date AS m, COUNT(*) AS rev_cnt
                    FROM noa_milk_reviews GROUP BY 1
                ),
                af AS (
                    SELECT DATE_TRUNC('month', report_date)::date AS m, COUNT(DISTINCT report_date) AS afi_days
                    FROM afimilk_lactation_daily GROUP BY 1
                )
                SELECT to_char(months.m, 'YYYY-MM') AS ym,
                       COALESCE(ev.dt_cnt, 0) AS dt,
                       COALESCE(ev.dt_det_cnt, 0) AS dt_det,
                       COALESCE(ev.dt_det_days, 0) AS dt_det_days,
                       COALESCE(ev.noa_ev_cnt, 0) AS noa_ev,
                       COALESCE(ev.noa_ev_days, 0) AS noa_ev_days,
                       COALESCE(ev.entry_cnt, 0) AS entries,
                       COALESCE(ev.insem_cnt, 0) AS insem,
                       COALESCE(ev.insem_det_cnt, 0) AS insem_det,
                       COALESCE(ev.insem_det_days, 0) AS insem_det_days,
                       COALESCE(ev.calv_cnt, 0) AS calv,
                       COALESCE(ev.abort_cnt, 0) AS abort_c,
                       COALESCE(ev.dry_det_cnt, 0) AS dry_det,
                       COALESCE(ev.dry_all_cnt, 0) AS dry_all,
                       COALESCE(ev.dry_cnt, 0) AS dry_c,
                       COALESCE(ev.exit_cnt, 0) AS exit_c,
                       COALESCE(mk.milk_days, 0) AS milk_d,
                       COALESCE(mr.rev_cnt, 0) AS rev_c,
                       COALESCE(af.afi_days, 0) AS afi_d
                FROM months
                LEFT JOIN ev ON ev.m = months.m
                LEFT JOIN mk ON mk.m = months.m
                LEFT JOIN mr ON mr.m = months.m
                LEFT JOIN af ON af.m = months.m
                ORDER BY months.m
            """)
            monthly_rows = [dict(r) for r in cur.fetchall()]
            out["monthly_span"] = {
                "total_months_checked": len(monthly_rows),
                "start_ym": monthly_rows[0]["ym"] if monthly_rows else None,
                "end_ym": monthly_rows[-1]["ym"] if monthly_rows else None,
            }
            cur_ym = dt.datetime.now(IL_TZ).strftime("%Y-%m")
            completed_months = [r for r in monthly_rows if r["ym"] < cur_ym]
            cur.execute("""
                SELECT EXTRACT(YEAR FROM event_date)::int AS yr,
                       COUNT(*) FILTER (WHERE payload->>'event_type'='CALVING') AS calv,
                       COUNT(*) FILTER (WHERE payload->>'event_type'='EXIT') AS ex,
                       COUNT(*) FILTER (WHERE event_category='NOA_EVENT') AS noa_ev
                FROM events_ledger
                WHERE event_date < '2021-01-01' AND event_date >= '2016-01-01'
                GROUP BY 1 ORDER BY 1
            """)
            pre2021_rows = [dict(r) for r in cur.fetchall()]
            out["monthly_gaps"] = {
                "DIAG_TREAT_zero_months": [r["ym"] for r in monthly_rows if r["dt"] == 0],
                "DIAG_TREAT_detail_missing_months": [r["ym"] for r in completed_months if r["dt_det"] == 0],
                "DIAG_TREAT_detail_thin_months": [r["ym"] for r in completed_months if 0 < r["dt_det_days"] < 8],
                "NOA_EVENT_AllEvents_zero_months": [r["ym"] for r in monthly_rows if r["noa_ev"] == 0],
                "NOA_EVENT_AllEvents_thin_months": [r["ym"] for r in completed_months if 0 < r["noa_ev_days"] < 8],
                "INSEM_zero_months": [r["ym"] for r in monthly_rows if r["insem"] == 0],
                "INSEM_detail_missing_months": [r["ym"] for r in completed_months if r["insem_det"] == 0],
                "INSEM_detail_thin_months": [r["ym"] for r in completed_months if 0 < r["insem_det_days"] < 8],
                "DRY_OFF_detail_missing_months": [r["ym"] for r in completed_months if r["dry_det"] == 0 and r["dry_all"] > 0],
                "DRY_OFF_zero_months": [r["ym"] for r in completed_months if r["dry_c"] == 0],
                "ABORTION_zero_months": [r["ym"] for r in completed_months if r["abort_c"] == 0],
                "CALVING_zero_months": [r["ym"] for r in monthly_rows if r["calv"] == 0],
                "EXIT_zero_months": [r["ym"] for r in monthly_rows if r["exit_c"] == 0],
                "noa_daily_milk_zero_months": [r["ym"] for r in monthly_rows if r["milk_d"] == 0],
                "noa_milk_reviews_zero_months": [r["ym"] for r in completed_months if r["rev_c"] == 0],
                "afimilk_lactation_zero_months": [r["ym"] for r in monthly_rows if r["afi_d"] == 0],
                "pre_2021_yearly": pre2021_rows,
                "recent_6_months": monthly_rows[-6:],
            }

            # Missing daily days in recent_days
            rd = max(7, min(int(recent_days or 30), 60))
            cur.execute("""
                WITH days AS (
                    SELECT generate_series(CURRENT_DATE - %s, CURRENT_DATE - 1, '1 day')::date AS d
                )
                SELECT d,
                       EXISTS(SELECT 1 FROM noa_daily_milk m WHERE m.milk_date = d) AS has_milk,
                       EXISTS(SELECT 1 FROM events_ledger e WHERE e.event_category='HERD_SNAPSHOT' AND e.event_date::date = d) AS has_snap,
                       EXISTS(SELECT 1 FROM afimilk_rumination_history r WHERE r.report_date = d) AS has_rum,
                       EXISTS(SELECT 1 FROM cattleeye_observations c WHERE c.observed_date_il = d) AS has_ce
                FROM days
                ORDER BY d
            """, (rd,))
            missing_days = []
            for r in cur.fetchall():
                miss = []
                if not r["has_milk"]:
                    miss.append("noa_daily_milk")
                if not r["has_snap"]:
                    miss.append("herd_snapshot")
                if not r["has_rum"]:
                    miss.append("afimilk_rumination")
                if not r["has_ce"]:
                    miss.append("cattleeye")
                if miss:
                    missing_days.append({"date": str(r["d"]), "missing": miss})
            out["recent_daily_missing"] = missing_days[-20:]

            out["backfill_note"] = "כל השלמת נתוני עבר מנעה מתבצעת בייצוא רוחבי לפי טווח תאריכים (historical_backfill) — אין תור ייצוא פרטני פרה-פרה."

            cur.execute("""
                SELECT file_type, file_name, status, records_processed, ingested_at
                FROM ingestions_log
                ORDER BY ingested_at DESC
                LIMIT 10
            """)
            out["recent_ingestions"] = [
                {
                    "file_type": r["file_type"],
                    "file_name": r["file_name"],
                    "status": r["status"],
                    "rows": r["records_processed"],
                    "ingested_il": _iso(r["ingested_at"]),
                }
                for r in cur.fetchall()
            ]
    except Exception as exc:
        out["error"] = str(exc)[:240]
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return out


def audit_farm_coverage(target_farm: str = "ALL", recent_days: int = 30) -> dict[str, Any]:
    """Audit historical & daily data coverage and date gaps across one farm or ALL registered farms."""
    resolved = resolve_target_farm(target_farm, allow_all=True)
    farms = _list_active_farms()
    if resolved != "ALL":
        farms = [f for f in farms if str(f["farm_id"]) == resolved]

    results: list[dict[str, Any]] = []
    if farms:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(farms))) as pool:
            futs = [pool.submit(_audit_single_farm_coverage, f, recent_days) for f in farms]
            for fut in futs:
                results.append(fut.result())
    return {
        "checked_at_il": dt.datetime.now(IL_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "target": resolved,
        "farms": results,
    }


def _strip_sql_comments(sql: str) -> str:
    s = re.sub(r"/\*.*?\*/", " ", sql or "", flags=re.S)
    s = re.sub(r"--[^\r\n]*", " ", s)
    return s.strip()


def run_cross_farm_readonly_sql(
    target_farm: str,
    sql: str,
    limit: int = 80,
) -> dict[str, Any]:
    """Run a strictly read-only SELECT/WITH SQL query against 'core' DB or any active farm DB (super_admin)."""
    resolved = resolve_target_farm(target_farm, allow_core=True)
    cleaned = _strip_sql_comments(sql)
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].strip()
    if not cleaned:
        raise ValueError("שאילתת SQL ריקה")
    if ";" in cleaned:
        raise ValueError("מותר להריץ פקודת SELECT אחת בלבד בכל קריאה")
    low = cleaned.lstrip().lower()
    if not (low.startswith("select ") or low.startswith("with ")):
        raise ValueError("מותרות אך ורק שאילתות קריאה (SELECT / WITH)")
    bad = _FORBIDDEN_SQL_RE.search(cleaned)
    if bad:
        raise ValueError(f"פקודה אסורה בשאילתת קריאה: {bad.group(1)}")

    lim = max(1, min(int(limit or 80), 120))
    conn = get_core_conn() if resolved == "core" else resolve_farm_db_conn(resolved)
    try:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute("SET LOCAL statement_timeout = '8000ms'")
            cur.execute(cleaned)
            cols = [d.name for d in (cur.description or [])]
            fetched = cur.fetchmany(lim + 1)
            truncated = len(fetched) > lim
            rows = [
                {k: _iso(v) if isinstance(v, (dt.date, dt.datetime)) else v for k, v in dict(r).items()}
                for r in fetched[:lim]
            ]
        conn.rollback()
        return {
            "target": resolved,
            "columns": cols,
            "row_count": len(rows),
            "truncated": truncated,
            "rows": rows,
        }
    finally:
        try:
            conn.rollback()
        except Exception:
            pass
        conn.close()


def _ps_repo_discovery_header() -> str:
    return (
        "$ErrorActionPreference = 'Continue'\r\n"
        "$DataRoot = if ($env:BAKAI_DATA_ROOT) { $env:BAKAI_DATA_ROOT } else { 'C:\\BakAI2_Data' }\r\n"
        "$RepoRoot = if ($env:BAKAI_REPO_ROOT) { $env:BAKAI_REPO_ROOT } else { '' }\r\n"
        "if (-not $RepoRoot -or -not (Test-Path -LiteralPath $RepoRoot)) {\r\n"
        "    foreach ($cand in @('C:\\BakAI-II', 'C:\\Users\\SagiGurfinkel\\BakAI-II')) {\r\n"
        "        if (Test-Path -LiteralPath (Join-Path $cand 'edge_agent\\bakai_edge_agent.py')) { $RepoRoot = $cand; break }\r\n"
        "    }\r\n"
        "}\r\n"
        "if (-not $RepoRoot -or -not (Test-Path -LiteralPath $RepoRoot)) {\r\n"
        "    $found = Get-ChildItem 'C:\\Users' -Directory -ErrorAction SilentlyContinue | ForEach-Object { Join-Path $_.FullName 'BakAI-II' } | Where-Object { Test-Path -LiteralPath (Join-Path $_ 'edge_agent\\bakai_edge_agent.py') } | Select-Object -First 1\r\n"
        "    if ($found) { $RepoRoot = $found }\r\n"
        "}\r\n"
        "$CfgPath = Join-Path $DataRoot 'config\\farm_identity.json'\r\n"
    )


def _build_remote_action_script(action: str, params: dict[str, Any] | None = None) -> tuple[str, str]:
    act = (action or "").strip().lower()
    if act not in ALLOWED_REMOTE_ACTIONS:
        raise ValueError(f"Unsupported remote action '{action}'. Allowed: {', '.join(ALLOWED_REMOTE_ACTIONS)}")
    p = params or {}
    hdr = _ps_repo_discovery_header()

    if act == "inspect_logs":
        tail_lines = max(15, min(int(p.get("tail_lines") or 55), 150))
        script = hdr + (
            f"Write-Output \"=== TASKS ($env:COMPUTERNAME) ===\"\r\n"
            "Get-ScheduledTask -TaskName 'BakAI2-*' -ErrorAction SilentlyContinue | ForEach-Object {\r\n"
            "    $info = Get-ScheduledTaskInfo $_ -ErrorAction SilentlyContinue\r\n"
            "    Write-Output (\"{0} | State={1} | LastRun={2} | LastRes={3} | NextRun={4}\" -f $_.TaskName, $_.State, $info.LastRunTime, $info.LastTaskResult, $info.NextRunTime)\r\n"
            "}\r\n"
            "$pendDir = Join-Path $DataRoot 'queue\\pending'\r\n"
            "$pendFiles = @(Get-ChildItem -LiteralPath $pendDir -File -ErrorAction SilentlyContinue)\r\n"
            "Write-Output (\"=== QUEUE PENDING ({0}) ===\" -f $pendFiles.Count)\r\n"
            "$pendFiles | Select-Object -First 20 | ForEach-Object { Write-Output (\"{0} ({1}b)\" -f $_.Name, $_.Length) }\r\n"
            "$logDir = Join-Path $DataRoot 'logs'\r\n"
            "foreach ($ln in @('edge_agent.log','daily_exports.log','job_runner.log','auto_history_backfill.log','autoupdate.log','historical_backfill.log','cattleeye_sync.log','milk_review_sync.log','vetvisit_sync.log','vet_visit_sync.log')) {\r\n"
            "    $lp = Join-Path $logDir $ln\r\n"
            "    if (Test-Path -LiteralPath $lp) {\r\n"
            f"        Write-Output \"=== LOG: $ln (tail {tail_lines}) ===\"\r\n"
            f"        Get-Content -LiteralPath $lp -Tail {tail_lines} -Encoding UTF8 -ErrorAction SilentlyContinue\r\n"
            "    }\r\n"
            "}\r\n"
            "exit 0\r\n"
        )
        return "cloud_inspect_logs.ps1", script

    if act == "task_status":
        script = hdr + (
            "Write-Output \"=== SCHEDULED TASKS ===\"\r\n"
            "Get-ScheduledTask -TaskName 'BakAI2-*' -ErrorAction SilentlyContinue | ForEach-Object {\r\n"
            "    $info = Get-ScheduledTaskInfo $_ -ErrorAction SilentlyContinue\r\n"
            "    Write-Output (\"{0} | State={1} | LastRun={2} | LastRes={3} | NextRun={4}\" -f $_.TaskName, $_.State, $info.LastRunTime, $info.LastTaskResult, $info.NextRunTime)\r\n"
            "}\r\n"
            "$pendDir = Join-Path $DataRoot 'queue\\pending'\r\n"
            "$verDir = Join-Path $DataRoot 'queue\\verified'\r\n"
            "$pCnt = @(Get-ChildItem -LiteralPath $pendDir -File -ErrorAction SilentlyContinue).Count\r\n"
            "Write-Output \"Pending files: $pCnt\"\r\n"
            "Write-Output \"=== RECENT VERIFIED (5) ===\"\r\n"
            "Get-ChildItem -LiteralPath $verDir -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 5 | ForEach-Object { Write-Output (\"{0} | {1} | {2}b\" -f $_.LastWriteTime, $_.Name, $_.Length) }\r\n"
            "exit 0\r\n"
        )
        return "cloud_task_status.ps1", script

    if act == "auto_update":
        script = hdr + (
            "$s = Join-Path $RepoRoot 'edge_agent\\AutoUpdate-BakAI2.ps1'\r\n"
            "if (-not (Test-Path -LiteralPath $s)) { Write-Error \"Missing $s\"; exit 1 }\r\n"
            "& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $s -RepoRoot $RepoRoot -ConfigPath $CfgPath\r\n"
            "exit $LASTEXITCODE\r\n"
        )
        return "cloud_auto_update.ps1", script

    if act == "edge_agent_sync":
        script = hdr + (
            "$py = Join-Path $RepoRoot 'edge_agent\\bakai_edge_agent.py'\r\n"
            "if (-not (Test-Path -LiteralPath $py)) { Write-Error \"Missing $py\"; exit 1 }\r\n"
            "& python $py --config $CfgPath\r\n"
            "if ($LASTEXITCODE -ne 0) { & python $py }\r\n"
            "exit $LASTEXITCODE\r\n"
        )
        return "cloud_edge_agent_sync.ps1", script

    if act == "cattleeye_sync":
        script = hdr + (
            "$py = Join-Path $RepoRoot 'edge_agent\\cattleeye_fetcher.py'\r\n"
            "if (-not (Test-Path -LiteralPath $py)) { Write-Error \"Missing $py\"; exit 1 }\r\n"
            "& python $py\r\n"
            "exit $LASTEXITCODE\r\n"
        )
        return "cloud_cattleeye_sync.ps1", script

    if act == "insem_entry":
        wd = str(p.get("work_date") or "").strip()
        if wd and not re.match(r"^\d{4}-\d{2}-\d{2}$", wd):
            raise ValueError("work_date must be YYYY-MM-DD")
        raw_ids = p.get("outbox_ids") or []
        if isinstance(raw_ids, str):
            raw_ids = [x.strip() for x in raw_ids.split(",") if x.strip()]
        clean_ids: list[str] = []
        for oid in raw_ids:
            s_oid = str(oid).strip()
            if not re.match(r"^[0-9a-fA-F-]{16,40}$", s_oid):
                raise ValueError(f"Invalid outbox_id: {s_oid}")
            clean_ids.append(s_oid)
        args_list = ["-ConfigPath $CfgPath"]
        if wd:
            args_list.append(f"-WorkDate '{wd}'")
        if clean_ids:
            args_list.append(f"-OutboxIds '{','.join(clean_ids)}'")
        if bool(p.get("test_one", False)):
            args_list.append("-TestOne")
        args_str = " ".join(args_list)
        script = hdr + (
            "$s = Join-Path $RepoRoot 'edge_agent\\robot_runner\\Bakai2_InsemEntry.ps1'\r\n"
            "if (-not (Test-Path -LiteralPath $s)) { Write-Error \"Missing $s\"; exit 1 }\r\n"
            f"& powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File $s {args_str}\r\n"
            "exit $LASTEXITCODE\r\n"
        )
        return "cloud_insem_entry.ps1", script

    if act in ("treatment_entry", "vet_entry"):
        td = str(p.get("treatment_date") or p.get("visit_date") or "").strip()
        if td and not re.match(r"^\d{4}-\d{2}-\d{2}$", td):
            raise ValueError("treatment_date must be YYYY-MM-DD")
        raw_ids = p.get("outbox_ids") or []
        if isinstance(raw_ids, str):
            raw_ids = [x.strip() for x in raw_ids.split(",") if x.strip()]
        clean_ids = []
        for oid in raw_ids:
            s_oid = str(oid).strip()
            if not re.match(r"^[0-9a-fA-F-]{16,40}$", s_oid):
                raise ValueError(f"Invalid outbox_id: {s_oid}")
            clean_ids.append(s_oid)
        args_list = ["-ConfigPath $CfgPath"]
        if act == "vet_entry":
            args_list.append("-ApiPrefix '/robot/vet'")
        if td:
            args_list.append(f"-TreatmentDate '{td}'")
        if clean_ids:
            args_list.append(f"-OutboxIds '{','.join(clean_ids)}'")
        if bool(p.get("test_one", False)):
            args_list.append("-TestOne")
        if bool(p.get("dump_form", False)):
            args_list.append("-DumpForm")
        args_str = " ".join(args_list)
        script = hdr + (
            "$s = Join-Path $RepoRoot 'edge_agent\\robot_runner\\Bakai2_TreatmentEntry.ps1'\r\n"
            "if (-not (Test-Path -LiteralPath $s)) { Write-Error \"Missing $s\"; exit 1 }\r\n"
            f"& powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File $s {args_str}\r\n"
            "exit $LASTEXITCODE\r\n"
        )
        script_file = "cloud_vet_entry.ps1" if act == "vet_entry" else "cloud_treatment_entry.ps1"
        return script_file, script

    if act == "bcs_entry":
        ed = str(p.get("eval_date") or p.get("visit_date") or "").strip()
        if ed and not re.match(r"^\d{4}-\d{2}-\d{2}$", ed):
            raise ValueError("eval_date must be YYYY-MM-DD")
        sk = str(p.get("source_kind") or "").strip()
        if sk and sk not in ("vet", "cattleeye", "manual"):
            raise ValueError("source_kind must be vet, cattleeye, or manual")
        raw_ids = p.get("outbox_ids") or []
        if isinstance(raw_ids, str):
            raw_ids = [x.strip() for x in raw_ids.split(",") if x.strip()]
        clean_ids = []
        for oid in raw_ids:
            s_oid = str(oid).strip()
            if not re.match(r"^[0-9a-fA-F-]{16,40}$", s_oid):
                raise ValueError(f"Invalid outbox_id: {s_oid}")
            clean_ids.append(s_oid)
        args_list = ["-ConfigPath $CfgPath"]
        if ed:
            args_list.append(f"-EvalDate '{ed}'")
        if sk:
            args_list.append(f"-SourceKind '{sk}'")
        if clean_ids:
            args_list.append(f"-OutboxIds '{','.join(clean_ids)}'")
        if bool(p.get("auto_sync", False)):
            args_list.append("-AutoSync")
        if bool(p.get("test_one", False)):
            args_list.append("-TestOne")
        if bool(p.get("dump_form", False)):
            args_list.append("-DumpForm")
        args_str = " ".join(args_list)
        script = hdr + (
            "$s = Join-Path $RepoRoot 'edge_agent\\robot_runner\\Bakai2_BcsEntry.ps1'\r\n"
            "if (-not (Test-Path -LiteralPath $s)) { Write-Error \"Missing $s\"; exit 1 }\r\n"
            f"& powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File $s {args_str}\r\n"
            "exit $LASTEXITCODE\r\n"
        )
        return "cloud_bcs_entry.ps1", script

    runner_map = {
        "daily_exports": ("cloud_daily_exports.ps1", "edge_agent\\robot_runner\\Run-DailyExports.ps1"),
        "auto_history_backfill": ("cloud_auto_history_backfill.ps1", "edge_agent\\robot_runner\\Run-AutoHistoryBackfill.ps1"),
        "milk_review_sync": ("cloud_milk_review_sync.ps1", "edge_agent\\robot_runner\\Run-MilkReviewSync.ps1"),
        "vet_visit_sync": ("cloud_vet_visit_sync.ps1", "edge_agent\\robot_runner\\Run-VetVisitSync.ps1"),
    }
    if act in runner_map:
        fname, rel = runner_map[act]
        script = hdr + (
            f"$s = Join-Path $RepoRoot '{rel}'\r\n"
            "if (-not (Test-Path -LiteralPath $s)) { Write-Error \"Missing $s\"; exit 1 }\r\n"
            "& powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File $s -ConfigPath $CfgPath\r\n"
            "exit $LASTEXITCODE\r\n"
        )
        return fname, script

    # historical_backfill
    import calendar
    raw_months = p.get("months") or []
    if isinstance(raw_months, str):
        raw_months = [x.strip() for x in raw_months.split(",") if x.strip()]
    months_clean = [str(m).strip() for m in raw_months if re.match(r"^\d{4}-\d{2}$", str(m).strip())]

    sd = str(p.get("start_date") or "").strip()
    if not sd and months_clean:
        sd = f"{sorted(months_clean)[0]}-01"
    if re.match(r"^\d{4}-\d{2}$", sd):
        sd = f"{sd}-01"
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", sd):
        raise ValueError(
            "historical_backfill requires params={'start_date': 'YYYY-MM-DD', 'end_date': 'YYYY-MM-DD', "
            "'chunk_months': 1, 'reports': ['DiagTreat', 'AllEvents']} (or 'months': ['YYYY-MM', ...])"
        )
    ed = str(p.get("end_date") or "").strip()
    if re.match(r"^\d{4}-\d{2}$", ed):
        _y, _m = int(ed[:4]), int(ed[5:7])
        ed = f"{ed}-{calendar.monthrange(_y, _m)[1]:02d}"
    if ed and not re.match(r"^\d{4}-\d{2}-\d{2}$", ed):
        raise ValueError("end_date must be YYYY-MM-DD (or YYYY-MM)")
    chunk_m = max(1, min(int(p.get("chunk_months") or 1), 6))
    raw_reps = p.get("reports") or ["DiagTreat", "AllEvents"]
    if isinstance(raw_reps, str):
        raw_reps = [x.strip() for x in raw_reps.split(",") if x.strip()]
    reps: list[str] = []
    for r in raw_reps:
        canon = _REPORT_ALIASES.get(str(r).strip().lower())
        if canon and canon in _SAFE_REPORT_NAMES and canon not in reps:
            reps.append(canon)
    if not reps:
        raise ValueError(f"reports must map to subset of {sorted(_SAFE_REPORT_NAMES)}")
    reset_flag = " -ResetState" if bool(p.get("reset_state", True)) else ""
    ed_arg = f" -EndDate '{ed}'" if ed else ""
    months_arg = f" -Months '{','.join(months_clean)}'" if months_clean else ""
    reps_arg = ",".join(reps)
    script = hdr + (
        "$s = Join-Path $RepoRoot 'edge_agent\\robot_runner\\Run-HistoricalBackfill.ps1'\r\n"
        "if (-not (Test-Path -LiteralPath $s)) { Write-Error \"Missing $s\"; exit 1 }\r\n"
        f"& powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File $s -StartDate '{sd}'{ed_arg} -ChunkMonths {chunk_m} -Reports '{reps_arg}'{months_arg} -ConfigPath $CfgPath{reset_flag}\r\n"
        "exit $LASTEXITCODE\r\n"
    )
    return "cloud_historical_backfill.ps1", script


def dispatch_farm_remote_action(
    target_farm: str,
    action: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Queue a pre-vetted remote operational job on any active farm's BakAI2-JobRunner."""
    fid = resolve_target_farm(target_farm)
    script_name, script_content = _build_remote_action_script(action, params)

    conn = get_core_conn()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("""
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
            """)
            cur.execute(
                """
                INSERT INTO robot_jobs (farm_id, script_name, script_content, status)
                VALUES (%s, %s, %s, 'pending')
                RETURNING id, farm_id, script_name, status, created_at
                """,
                (fid, script_name, script_content),
            )
            row = dict(cur.fetchone())
        conn.commit()
        return {
            "ok": True,
            "job": {
                "id": row["id"],
                "farm_id": row["farm_id"],
                "action": action,
                "script_name": row["script_name"],
                "status": row["status"],
                "created_at_il": _iso(row["created_at"]),
            },
            "note": (
                f"המשימה #{row['id']} ({action}) נכנסה לתור robot_jobs במצב pending עבור רפת {fid}. "
                "BakAI2-JobRunner בתחנה דוגם כל ~10 שניות ללא תלות בפעילות עכבר/מקלדת. "
                "אם לאחר 30 שניות הסטטוס נשאר pending — שירות BakAI2-JobRunner אינו רץ/אינו מחובר בתחנה זו (אין פקודת 'Force Run' מרחוק)."
            ),
        }
    finally:
        conn.close()


def get_farm_robot_jobs(
    target_farm: str = "ALL",
    job_id: int | None = None,
    limit: int = 12,
) -> dict[str, Any]:
    """Fetch recent robot_jobs or a single job's complete execution log across farms."""
    conn = get_core_conn()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            if job_id is not None:
                cur.execute(
                    "SELECT id, farm_id, script_name, status, log_output, created_at, completed_at FROM robot_jobs WHERE id = %s",
                    (int(job_id),),
                )
                r = cur.fetchone()
                if not r:
                    return {"error": f"Job {job_id} not found"}
                d = dict(r)
                log_txt = str(d.pop("log_output", "") or "")
                d["created_at_il"] = _iso(d.pop("created_at", None))
                d["completed_at_il"] = _iso(d.pop("completed_at", None))
                d["log_tail"] = log_txt[-6000:] if len(log_txt) > 6000 else log_txt
                return {"job": d}

            resolved = resolve_target_farm(target_farm, allow_all=True)
            lim = max(1, min(int(limit or 12), 40))
            if resolved == "ALL":
                cur.execute(
                    """
                    SELECT id, farm_id, script_name, status,
                           RIGHT(COALESCE(log_output, ''), 600) AS log_tail,
                           created_at, completed_at
                    FROM robot_jobs
                    ORDER BY id DESC
                    LIMIT %s
                    """,
                    (lim,),
                )
            else:
                cur.execute(
                    """
                    SELECT id, farm_id, script_name, status,
                           RIGHT(COALESCE(log_output, ''), 600) AS log_tail,
                           created_at, completed_at
                    FROM robot_jobs
                    WHERE farm_id = %s
                    ORDER BY id DESC
                    LIMIT %s
                    """,
                    (resolved, lim),
                )
            jobs = []
            now_utc = dt.datetime.now(dt.timezone.utc)
            for r in cur.fetchall():
                d = dict(r)
                created_raw = d.pop("created_at", None)
                d["created_at_il"] = _iso(created_raw)
                d["completed_at_il"] = _iso(d.pop("completed_at", None))
                if d.get("status") == "pending" and isinstance(created_raw, dt.datetime):
                    c_utc = created_raw.replace(tzinfo=dt.timezone.utc) if created_raw.tzinfo is None else created_raw.astimezone(dt.timezone.utc)
                    d["pending_age_sec"] = max(0, int((now_utc - c_utc).total_seconds()))
                jobs.append(d)

            stations: list[dict[str, Any]] = []
            try:
                if resolved == "ALL":
                    cur.execute("SELECT farm_id, machine_name, repo_commit, pending_count, tasks_json, last_heartbeat_at FROM bakai_farm_heartbeats ORDER BY farm_id")
                else:
                    cur.execute("SELECT farm_id, machine_name, repo_commit, pending_count, tasks_json, last_heartbeat_at FROM bakai_farm_heartbeats WHERE farm_id = %s", (resolved,))
                for hb in cur.fetchall():
                    tasks = hb.get("tasks_json") or []
                    jr_state = "unknown (tasks_json empty in heartbeat)"
                    active_resume_tasks: list[str] = []
                    for t in (tasks if isinstance(tasks, list) else []):
                        if isinstance(t, dict):
                            tname = str(t.get("TaskName") or "")
                            if tname == "BakAI2-JobRunner":
                                jr_state = str(t.get("State") or "unknown")
                            elif tname.startswith("BakAI2-Resume"):
                                active_resume_tasks.append(f"{tname}:{t.get('State') or 'Ready'}")
                    hb_at = hb.get("last_heartbeat_at")
                    age_min = None
                    if isinstance(hb_at, dt.datetime):
                        hb_utc = hb_at.replace(tzinfo=dt.timezone.utc) if hb_at.tzinfo is None else hb_at.astimezone(dt.timezone.utc)
                        age_min = round(max(0.0, (now_utc - hb_utc).total_seconds() / 60.0), 1)
                    farm_pending = [j for j in jobs if j.get("farm_id") == hb["farm_id"] and j.get("status") == "pending"]
                    max_pend_sec = max((j.get("pending_age_sec") or 0) for j in farm_pending) if farm_pending else 0
                    diag = None
                    if max_pend_sec > 30:
                        diag = (
                            f"יש משימה שממתינה {max_pend_sec} שניות (מעל 30 שנ'). "
                            f"BakAI2-JobRunner דוגם כל 10 שניות ואינו ממתין לחוסר פעילות עכבר לפני משיכת משימה — "
                            f"לכן המתנה ממושכת מעידה ש־BakAI2-JobRunner אינו רץ כרגע בתחנה (מצב מדווח: {jr_state}), ויש לוודא שהמשימה המתוזמנת BakAI2-JobRunner פעילה במחשב הרפת."
                        )
                    stations.append({
                        "farm_id": hb["farm_id"],
                        "machine_name": hb.get("machine_name"),
                        "repo_commit": hb.get("repo_commit"),
                        "last_heartbeat_at_il": _iso(hb_at),
                        "heartbeat_age_min": age_min,
                        "jobrunner_task_state": jr_state,
                        "active_resume_tasks": active_resume_tasks,
                        "pending_jobs_count": len(farm_pending),
                        "pending_diagnosis": diag,
                    })
            except Exception:
                pass
            return {"target": resolved, "jobs": jobs, "stations": stations}
    finally:
        conn.close()


def manage_system_incident_cloud(
    incident_id: str,
    status: str,
    resolved_note: str = "",
) -> dict[str, Any]:
    """Update a central system incident's status (open | acknowledged | resolved)."""
    st = (status or "").strip().lower()
    if st not in ("open", "acknowledged", "resolved"):
        raise ValueError("status must be open, acknowledged, or resolved")
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            if st == "resolved":
                cur.execute(
                    """
                    UPDATE bakai_system_incidents
                    SET status = 'resolved', resolved_at = NOW(), resolved_note = COALESCE(NULLIF(%s,''), resolved_note)
                    WHERE incident_id = %s::uuid
                    RETURNING incident_id::text, farm_id, endpoint, status, resolved_at
                    """,
                    ((resolved_note or "").strip(), incident_id.strip()),
                )
            else:
                cur.execute(
                    """
                    UPDATE bakai_system_incidents
                    SET status = %s, resolved_note = COALESCE(NULLIF(%s,''), resolved_note)
                    WHERE incident_id = %s::uuid
                    RETURNING incident_id::text, farm_id, endpoint, status, resolved_at
                    """,
                    (st, (resolved_note or "").strip(), incident_id.strip()),
                )
            row = cur.fetchone()
        conn.commit()
        if not row:
            return {"ok": False, "error": f"Incident {incident_id} not found"}
        res = dict(row)
        res["resolved_at"] = _iso(res.get("resolved_at"))
        return {"ok": True, "incident": res}
    finally:
        conn.close()


def trigger_farm_backfill_queue(target_farm: str) -> dict[str, Any]:
    """Scan a farm DB and enqueue pending newcomer/pension/gap history backfills."""
    fid = resolve_target_farm(target_farm)
    res = sync_farm_backfill_queue(fid)
    return {"ok": True, "farm_id": fid, **res}
