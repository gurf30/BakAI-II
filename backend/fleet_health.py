"""Cross-farm Fleet Health inspection & SLA evaluator for BakAI Main (super_admin)."""
from __future__ import annotations

import concurrent.futures
import ctypes
import datetime as dt
import importlib.util
import os
import platform
import time
from typing import Any
from zoneinfo import ZoneInfo

from backend.auth import ensure_auth_schema, get_core_conn, resolve_farm_db_conn

_PROCESS_STARTED_MONO = time.monotonic()

try:
    IL_TZ = ZoneInfo("Asia/Jerusalem")
except Exception:
    IL_TZ = dt.timezone(dt.timedelta(hours=2))


def _iso(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, dt.datetime):
        return v.isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    return str(v)


def _il_str(v: Any) -> str | None:
    if not isinstance(v, dt.datetime):
        return str(v) if v is not None else None
    d = v if v.tzinfo else v.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(IL_TZ).strftime("%Y-%m-%d %H:%M")


def _age_minutes(v: Any, now_utc: dt.datetime) -> int | None:
    if not isinstance(v, dt.datetime):
        return None
    d = v if v.tzinfo else v.replace(tzinfo=dt.timezone.utc)
    return max(0, int((now_utc - d).total_seconds() // 60))


def _inspect_single_farm(
    farm_row: dict[str, Any],
    heartbeat: dict[str, Any] | None,
    incidents_meta: dict[str, Any] | None,
) -> dict[str, Any]:
    fid = str(farm_row["farm_id"])
    fname = str(farm_row["farm_name"])
    db_env = farm_row.get("db_env_var")
    now_utc = dt.datetime.now(dt.timezone.utc)

    out: dict[str, Any] = {
        "farm_id": fid,
        "farm_name": fname,
        "db_env_var": db_env or "DATABASE_URL",
        "status": "green",
        "alerts": [],
        "herd": {},
        "feeds": {},
        "ingestions": {},
        "edge": {},
        "incidents": incidents_meta or {"open_count": 0, "open_occurrences": 0, "exhausted_count": 0},
    }

    if heartbeat:
        hb_age = _age_minutes(heartbeat.get("last_heartbeat_at"), now_utc)
        out["edge"] = {
            "machine_name": heartbeat.get("machine_name"),
            "repo_commit": heartbeat.get("repo_commit"),
            "pending_count": int(heartbeat.get("pending_count") or 0),
            "icba_age_hours": heartbeat.get("icba_age_hours"),
            "icba_status": heartbeat.get("icba_status"),
            "tasks": heartbeat.get("tasks_json") or [],
            "last_heartbeat_il": _il_str(heartbeat.get("last_heartbeat_at")),
            "age_minutes": hb_age,
        }
        if hb_age is not None and hb_age > 60:
            out["alerts"].append({"level": "red", "text": f"סוכן הקצה לא שידר דופק {hb_age} דק׳"})
        elif hb_age is not None and hb_age > 20:
            out["alerts"].append({"level": "yellow", "text": f"עיכוב בדופק סוכן הקצה ({hb_age} דק׳)"})
        pend = int(heartbeat.get("pending_count") or 0)
        if pend >= 50:
            out["alerts"].append({"level": "red", "text": f"{pend} קבצים תקועים בתור ההעלאה"})
        elif pend >= 10:
            out["alerts"].append({"level": "yellow", "text": f"{pend} קבצים ממתינים בתור"})

        tasks_list = heartbeat.get("tasks_json") or []
        task_states = {
            str(t.get("TaskName") or ""): str(t.get("State") or "")
            for t in tasks_list
            if isinstance(t, dict) and t.get("TaskName")
        }
        for crit_task in ("BakAI2-VetVisitWatch", "BakAI2-DailyExports", "BakAI2-EdgeAgent", "BakAI2-AutoUpdate"):
            st = task_states.get(crit_task)
            if st == "Disabled":
                out["alerts"].append({"level": "red", "text": f"משימת תחנה מושבתת (Disabled): {crit_task}"})
        if task_states and "BakAI2-VetVisitWatch" not in task_states:
            out["alerts"].append({"level": "yellow", "text": "משימת סנכרון ביקורי רופא (BakAI2-VetVisitWatch) אינה רשומה בתחנה"})
    else:
        out["edge"] = {"status": "no_heartbeat_yet"}

    if db_env and not os.getenv(str(db_env), "").strip():
        out["status"] = "yellow"
        out["db_accessible"] = False
        out["alerts"].append({"level": "yellow", "text": f"משתנה מסד הנתונים {db_env} אינו מוגדר בסביבה זו"})
        return out

    conn = None
    try:
        conn = resolve_farm_db_conn(fid)
        out["db_accessible"] = True
        with conn.cursor() as cur:
            cur.execute("""
                SELECT
                    COUNT(*) FILTER (WHERE herd_status = 'ACTIVE') AS active_cows,
                    COUNT(*) FILTER (WHERE herd_status = 'ACTIVE' AND last_daily_yield > 0 AND last_milk_date >= CURRENT_DATE - 2) AS milking_cows,
                    MAX(last_milk_date) AS max_milk_date
                FROM cattle_master_state
            """)
            cms = dict(cur.fetchone() or {})
            out["herd"] = {
                "active_cows": int(cms.get("active_cows") or 0),
                "milking_cows": int(cms.get("milking_cows") or 0),
                "max_milk_date": _iso(cms.get("max_milk_date")),
            }

            # Live AfiFarm feeds
            cur.execute("""
                SELECT EXISTS (
                    SELECT 1 FROM information_schema.tables
                    WHERE table_schema = 'public' AND table_name = 'afimilk_live_feed_status'
                ) AS ok
            """)
            if (cur.fetchone() or {}).get("ok"):
                cur.execute("SELECT feed_key, last_report_at, last_file_name, active_count, updated_at FROM afimilk_live_feed_status")
                for row in cur.fetchall():
                    fk = str(row["feed_key"])
                    ts = row.get("last_report_at") or row.get("updated_at")
                    if row.get("updated_at") and row.get("last_report_at"):
                        # Heartbeat refresh on unchanged snapshot keeps updated_at fresh
                        r_dt = row["last_report_at"]
                        u_dt = row["updated_at"]
                        r_d = r_dt if r_dt.tzinfo else r_dt.replace(tzinfo=dt.timezone.utc)
                        u_d = u_dt if u_dt.tzinfo else u_dt.replace(tzinfo=dt.timezone.utc)
                        ts = max(r_d, u_d)
                    age_m = _age_minutes(ts, now_utc)
                    out["feeds"][fk] = {
                        "last_report_il": _il_str(row.get("last_report_at")),
                        "last_seen_il": _il_str(ts),
                        "age_minutes": age_m,
                        "active_count": int(row.get("active_count") or 0),
                    }

            # Verified ingestions summary
            cur.execute("""
                SELECT file_type,
                       MAX(ingested_at) AS max_ingested_at,
                       COUNT(*) FILTER (WHERE ingested_at >= NOW() - INTERVAL '24 hours') AS cnt_24h
                FROM ingestions_log
                WHERE status = 'VERIFIED'
                  AND file_type IN (
                      'NOA_HERD', 'NOA_EVENTS', 'NOA_DIAGTREAT', 'NOA_INSEM',
                      'ICBA_MILK', 'AFIMILK_EAT_RUMIN', 'AFIMILK_READY_INSEM',
                      'AFIMILK_HEALTH_ANOMALIES', 'CATTLEEYE',
                      'NOA_VETVISITS_LIST', 'NOA_VETVISIT_DETAIL'
                  )
                GROUP BY file_type
            """)
            for row in cur.fetchall():
                ft = str(row["file_type"])
                ts = row.get("max_ingested_at")
                out["ingestions"][ft] = {
                    "last_il": _il_str(ts),
                    "age_minutes": _age_minutes(ts, now_utc),
                    "cnt_24h": int(row.get("cnt_24h") or 0),
                }

        # Evaluate SLA alerts across feeds & pipelines
        dist = out["feeds"].get("DISTRESS")
        if dist and dist.get("age_minutes") is not None:
            if dist["age_minutes"] > 240:
                out["alerts"].append({"level": "red", "text": f"דוח מצוקה (DISTRESS) לא עודכן {dist['age_minutes']} דק׳"})
            elif dist["age_minutes"] > 60:
                out["alerts"].append({"level": "yellow", "text": f"עיכוב בדוח מצוקה ({dist['age_minutes']} דק׳)"})
        else:
            out["alerts"].append({"level": "yellow", "text": "טרם נקלט פיד מצוקה חי (DISTRESS)"})

        ready = out["feeds"].get("READY_INSEM")
        if ready and ready.get("age_minutes") is not None:
            if ready["age_minutes"] > 180:
                out["alerts"].append({"level": "red", "text": f"דוח ייחום (READY_INSEM) לא עודכן {ready['age_minutes']} דק׳"})
            elif ready["age_minutes"] > 60:
                out["alerts"].append({"level": "yellow", "text": f"עיכוב בדוח ייחום ({ready['age_minutes']} דק׳)"})
        else:
            out["alerts"].append({"level": "yellow", "text": "טרם נקלט פיד ייחום חי (READY_INSEM)"})

        anom = out["feeds"].get("HEALTH_ANOMALIES")
        if anom and anom.get("age_minutes") is not None:
            if anom["age_minutes"] > 720:
                out["alerts"].append({"level": "yellow", "text": f"חריגות בריאות לא עודכנו {round(anom['age_minutes']/60, 1)} שע׳"})

        noa_h = out["ingestions"].get("NOA_HERD")
        if noa_h and noa_h.get("age_minutes") is not None:
            if noa_h["age_minutes"] > 48 * 60:
                out["alerts"].append({"level": "red", "text": f"דוח עדר נעה לא נקלט {round(noa_h['age_minutes']/60)} שע׳"})
            elif noa_h["age_minutes"] > 28 * 60:
                out["alerts"].append({"level": "yellow", "text": f"דוח עדר נעה לא עודכן היום ({round(noa_h['age_minutes']/60)} שע׳)"})
        else:
            out["alerts"].append({"level": "red", "text": "לא נקלט NOA_HERD עדיין"})

        icba_ing = out["ingestions"].get("ICBA_MILK")
        if icba_ing and icba_ing.get("age_minutes") is not None and icba_ing["age_minutes"] > 36 * 60:
            out["alerts"].append({"level": "yellow", "text": f"ICBA_MILK ישן ({round(icba_ing['age_minutes']/60)} שע׳)"})

        vet_list_ing = out["ingestions"].get("NOA_VETVISITS_LIST")
        if vet_list_ing and vet_list_ing.get("age_minutes") is not None:
            if vet_list_ing["age_minutes"] > 12 * 60:
                out["alerts"].append({"level": "red", "text": f"סנכרון רשימת ביקורי רופא מנועה לא רץ {round(vet_list_ing['age_minutes']/60, 1)} שע׳"})
            elif vet_list_ing["age_minutes"] > 6 * 60:
                out["alerts"].append({"level": "yellow", "text": f"עיכוב בסנכרון ביקורי רופא מנועה ({round(vet_list_ing['age_minutes']/60, 1)} שע׳)"})
        else:
            out["alerts"].append({"level": "yellow", "text": "טרם נקלטה רשימת ביקורי רופא (NOA_VETVISITS_LIST)"})

        ce_ing = out["ingestions"].get("CATTLEEYE")
        if ce_ing and ce_ing.get("age_minutes") is not None:
            if ce_ing["age_minutes"] > 72 * 60:
                out["alerts"].append({"level": "red", "text": f"נתוני CattleEye לא עודכנו {round(ce_ing['age_minutes']/60)} שע׳ (חשד לבעיית התחברות/MFA)"})
            elif ce_ing["age_minutes"] > 36 * 60:
                out["alerts"].append({"level": "yellow", "text": f"עיכוב בסנכרון CattleEye ({round(ce_ing['age_minutes']/60)} שע׳)"})

        try:
            cur.execute("""
                SELECT
                    (SELECT MAX(COALESCE(
                        NULLIF(SUBSTRING(payload->'fields'->>'תאריך ביקור' FROM 1 FOR 10), '')::date,
                        (event_date AT TIME ZONE 'Asia/Jerusalem')::date
                    )) FROM events_ledger WHERE event_category = 'VET_VISIT_DETAIL') AS max_ledger_vd,
                    (SELECT MAX(visit_date) FROM vet_visits WHERE farm_id = %s) AS max_vet_vd;
            """, (fid,))
            vchk = dict(cur.fetchone() or {})
            if vchk.get("max_ledger_vd") and (not vchk.get("max_vet_vd") or vchk["max_ledger_vd"] > vchk["max_vet_vd"]):
                out["alerts"].append({
                    "level": "red",
                    "text": f"ביקור רופא ({vchk['max_ledger_vd']}) נקלט מנועה אך טרם סונכרן לטבלת הווטרינר",
                })
        except Exception:
            pass

        inc = out["incidents"]
        if int(inc.get("exhausted_count") or 0) > 0:
            out["alerts"].append({"level": "red", "text": f"{inc['open_count']} תקלות פתוחות (כולל מיצוי Retry)"})
        elif int(inc.get("open_count") or 0) > 0:
            out["alerts"].append({"level": "yellow", "text": f"{inc['open_count']} תקלות מערכת פתוחות"})

    except Exception as exc:
        out["db_accessible"] = False
        out["alerts"].append({"level": "red", "text": f"שגיאת גישה ל־DB: {str(exc)[:180]}"})
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    if any(a["level"] == "red" for a in out["alerts"]):
        out["status"] = "red"
    elif any(a["level"] == "yellow" for a in out["alerts"]):
        out["status"] = "yellow"
    else:
        out["status"] = "green"
    return out


def get_server_runtime_stats() -> dict[str, Any]:
    """Return live process RSS memory, container RAM limit (cgroup v1/v2), uptime, and SDK readiness."""
    rss_mb: float | None = None
    peak_rss_mb: float | None = None
    limit_mb: float | None = None

    if os.name == "posix" and os.path.exists("/proc/self/status"):
        try:
            with open("/proc/self/status", "r", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if line.startswith("VmRSS:"):
                        rss_mb = round(int(line.split()[1]) / 1024.0, 1)
                    elif line.startswith("VmHWM:"):
                        peak_rss_mb = round(int(line.split()[1]) / 1024.0, 1)
        except Exception:
            pass
        for cg_path in (
            "/sys/fs/cgroup/memory.max",
            "/sys/fs/cgroup/memory/memory.limit_in_bytes",
        ):
            if os.path.exists(cg_path):
                try:
                    raw = open(cg_path, "r", encoding="utf-8").read().strip()
                    if raw.isdigit():
                        val = int(raw)
                        if 0 < val < 10 ** 15:
                            limit_mb = round(val / (1024.0 * 1024.0), 1)
                            break
                except Exception:
                    pass
    elif os.name == "nt":
        try:
            class _PMC(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_ulong),
                    ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]
            pmc = _PMC()
            pmc.cb = ctypes.sizeof(_PMC)
            k32 = ctypes.windll.kernel32
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            hproc = k32.GetCurrentProcess()
            k32.K32GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PMC), ctypes.c_ulong]
            k32.K32GetProcessMemoryInfo.restype = ctypes.c_bool
            if k32.K32GetProcessMemoryInfo(hproc, ctypes.byref(pmc), pmc.cb):
                rss_mb = round(pmc.WorkingSetSize / (1024.0 * 1024.0), 1)
                peak_rss_mb = round(pmc.PeakWorkingSetSize / (1024.0 * 1024.0), 1)
        except Exception:
            pass

    free_mb = round(limit_mb - rss_mb, 1) if (limit_mb is not None and rss_mb is not None) else None
    used_pct = round((rss_mb / limit_mb) * 100.0, 1) if (limit_mb and rss_mb is not None) else None
    mem_status = "ok"
    if used_pct is not None:
        if used_pct >= 85.0:
            mem_status = "critical"
        elif used_pct >= 70.0:
            mem_status = "warn"

    try:
        ag_installed = importlib.util.find_spec("google") is not None and importlib.util.find_spec("google.antigravity") is not None
    except Exception:
        ag_installed = False
    ag_ready = ag_installed and bool((os.getenv("GEMINI_API_KEY") or "").strip())
    return {
        "rss_mb": rss_mb,
        "peak_rss_mb": peak_rss_mb,
        "limit_mb": limit_mb,
        "free_mb": free_mb,
        "used_pct": used_pct,
        "memory_status": mem_status,
        "uptime_sec": int(max(0.0, time.monotonic() - _PROCESS_STARTED_MONO)),
        "platform": platform.system(),
        "python_version": platform.python_version(),
        "is_render": bool(os.getenv("RENDER") or os.getenv("RENDER_SERVICE_NAME")),
        "render_service": (os.getenv("RENDER_SERVICE_NAME") or "").strip() or None,
        "antigravity_sdk_installed": ag_installed,
        "antigravity_sdk_ready": ag_ready,
    }


def compute_fleet_health(farm_ids: list[str] | None = None) -> dict[str, Any]:
    """Inspect all active registered farms in parallel for BakAI Main."""
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            if farm_ids:
                cur.execute(
                    "SELECT farm_id, farm_name, db_env_var FROM farms WHERE is_active = TRUE AND farm_id = ANY(%s) ORDER BY farm_id",
                    (farm_ids,),
                )
            else:
                cur.execute("SELECT farm_id, farm_name, db_env_var FROM farms WHERE is_active = TRUE ORDER BY farm_id")
            farms = [dict(r) for r in cur.fetchall()]

            cur.execute("SELECT * FROM bakai_farm_heartbeats")
            hb_map = {str(r["farm_id"]): dict(r) for r in cur.fetchall()}

            cur.execute("""
                SELECT COALESCE(farm_id, '') AS farm_id,
                       COUNT(*) AS open_count,
                       COALESCE(SUM(occurrence_count), 0) AS open_occurrences,
                       COUNT(*) FILTER (WHERE retry_exhausted_count > 0) AS exhausted_count
                FROM bakai_system_incidents
                WHERE status = 'open'
                GROUP BY COALESCE(farm_id, '')
            """)
            inc_map = {str(r["farm_id"]): dict(r) for r in cur.fetchall()}
    finally:
        conn.close()

    results: list[dict[str, Any]] = []
    if farms:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(farms))) as pool:
            futs = [
                pool.submit(_inspect_single_farm, f, hb_map.get(str(f["farm_id"])), inc_map.get(str(f["farm_id"])))
                for f in farms
            ]
            for fut in futs:
                results.append(fut.result())

    global_inc = inc_map.get("", {"open_count": 0, "open_occurrences": 0, "exhausted_count": 0})
    totals = {
        "farms_count": len(results),
        "green": sum(1 for r in results if r["status"] == "green"),
        "yellow": sum(1 for r in results if r["status"] == "yellow"),
        "red": sum(1 for r in results if r["status"] == "red"),
        "global_open_incidents": int(global_inc.get("open_count") or 0),
        "total_open_incidents": sum(int(v.get("open_count") or 0) for v in inc_map.values()),
    }
    out_resp: dict[str, Any] = {
        "checked_at_il": dt.datetime.now(IL_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "totals": totals,
        "farms": results,
    }
    if farm_ids is None:
        try:
            out_resp["server_runtime"] = get_server_runtime_stats()
        except Exception:
            out_resp["server_runtime"] = None
    return out_resp
