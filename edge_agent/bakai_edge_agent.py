import os
import sys
import json
import time
import shutil
import hashlib
import argparse
from datetime import datetime, timezone
from pathlib import Path
import httpx

ROOT_DIR = Path(os.getenv("BAKAI_DATA_ROOT") or r"C:\BakAI2_Data")
CONFIG_PATH = Path(os.getenv("BAKAI_CONFIG") or (ROOT_DIR / "config" / "farm_identity.json"))
PENDING_DIR = ROOT_DIR / "queue" / "pending"
VERIFIED_DIR = ROOT_DIR / "queue" / "verified"
STATE_PATH = ROOT_DIR / "config" / "edge_state.json"

def load_config() -> dict:
    if not CONFIG_PATH.exists():
        raise FileNotFoundError(f"Missing farm identity config at {CONFIG_PATH}")
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))

def load_state() -> dict:
    if STATE_PATH.exists():
        try:
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"sent_hashes": {}}

def save_state(state: dict):
    STATE_PATH.write_text(json.dumps(state, indent=2), encoding="utf-8")

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()

def check_icba_freshness(icba_path: Path, max_age_hours: float = 14.0) -> tuple[float | None, str]:
    if not icba_path.exists():
        print(f"[WARN] ICBA source missing at {icba_path}")
        return None, "MISSING"
    mtime = datetime.fromtimestamp(icba_path.stat().st_mtime, tz=timezone.utc)
    age_hours = (datetime.now(timezone.utc) - mtime).total_seconds() / 3600.0
    status = "FRESH" if age_hours <= max_age_hours else "STALE_ALERT"
    print(f"[ICBA CHECK] {icba_path.name} | Age: {age_hours:.1f}h | Status: {status}")
    return round(age_hours, 2), status

DATA_SUFFIXES = {".xlsx", ".xls", ".csv", ".dat", ".bri"}

def report_type_for(folder_rtype: str, filename: str) -> str:
    lower = filename.lower()
    prefixes = (
        ("noa_herd_all_", "noa_herd_all"),
        ("noa_herd_", "noa_herd"),
        ("noa_allevents_", "noa_allevents"),
        ("noa_diagtreat_", "noa_diagtreat"),
        ("noa_insem_", "noa_insem"),
        ("noa_calvings_", "noa_calvings"),
        ("noa_abortions_", "noa_abortions"),
        ("noa_dryoff_", "noa_dryoff"),
        ("noa_exits_", "noa_exits"),
        ("noa_milkreview_detail_", "noa_milkreview_detail"),
        ("noa_milkreviews_", "noa_milkreviews"),
        ("noa_milkdaily_", "noa_milkdaily"),
        ("noa_vetvisit_detail_", "noa_vetvisit_detail"),
        ("noa_vetvisits_list_", "noa_vetvisits_list"),
        ("noa_vetvisits_", "noa_vetvisits"),
        ("noa_cows_est_", "noa_cows_est"),
        ("noa_bulls_est_", "noa_bulls_est"),
    )
    for prefix, report_type in prefixes:
        if lower.startswith(prefix) and lower.endswith(".xlsx"):
            return report_type
    if lower.startswith("noa_ref_") and lower.endswith(".xlsx"):
        return "noa_ref"
    if lower.endswith(".csv") and ("יעילות הזנה" in filename or folder_rtype == "AFIMILK_EXPORT"):
        return "afimilk_feed_efficiency"
    if lower.endswith(".csv") and "מוכנות להזרעה" in filename:
        return "afimilk_ready_insem"
    if lower.endswith(".csv") and "בריאות-שתי חריגות" in filename:
        return "afimilk_health_anomalies"
    if lower.endswith(".csv") and "אכילה ורומינציה" in filename:
        return "afimilk_eat_rumin"
    if lower.endswith(".csv") and "במצוקה" in filename:
        return "afimilk_distress"
    if lower.endswith(".csv") and lower.startswith("ingestion_data"):
        return "afimilk_ingestion_data"
    if lower.endswith(".csv") and (
        lower.startswith("cattleeye_")
        or lower.startswith("score-history")
        or folder_rtype == "CATTLEEYE"
    ):
        return "cattleeye"
    if lower.endswith(".json") and lower.startswith("herdmgmt_cowmilk_"):
        return "afimilk_cowmilk_json"
    if (lower.startswith("icba") and lower.endswith(".dat")) or folder_rtype == "ICBA_MILK":
        return "ICBA_MILK"
    return folder_rtype


def _collect_afifarm_json_dirs(cfg: dict) -> list[Path]:
    candidates: list[Path] = []
    raw_dirs = cfg.get("afifarm_json_export_dirs")
    if isinstance(raw_dirs, list):
        candidates.extend(Path(str(d)) for d in raw_dirs if str(d).strip())
    elif isinstance(raw_dirs, str) and raw_dirs.strip():
        candidates.append(Path(raw_dirs.strip()))
    if cfg.get("afifarm_json_export_dir"):
        candidates.append(Path(str(cfg["afifarm_json_export_dir"])))
    candidates.append(Path(r"C:\AfiFarm Export"))
    seen: set[str] = set()
    out: list[Path] = []
    for p in candidates:
        try:
            key = str(p.resolve()).lower()
        except Exception:
            key = str(p).lower()
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out

def _collect_icba_sources(cfg: dict) -> list[Path]:
    candidates = []
    if cfg.get("icba_source_path"):
        candidates.append(Path(cfg["icba_source_path"]))
    candidates.extend([
        Path(r"C:\Afimilk\ICBA\ICBA.DAT"),
        Path(r"C:\AIShare\AFIShare\ICBA.DAT"),
        Path(r"C:\AIShare\ICBA.DAT"),
    ])
    seen: set[str] = set()
    out: list[Path] = []
    for p in candidates:
        key = str(p).lower()
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def _pick_latest_icba_source(cfg: dict) -> Path:
    candidates = _collect_icba_sources(cfg)
    existing = [p for p in candidates if p.exists() and p.stat().st_size > 0]
    if existing:
        return max(existing, key=lambda p: p.stat().st_mtime)
    return candidates[0]


def _collect_afishare_dirs(cfg: dict) -> list[Path]:
    candidates: list[Path] = []
    raw_dirs = cfg.get("afimilk_afishare_dirs")
    if isinstance(raw_dirs, list):
        candidates.extend(Path(str(d)) for d in raw_dirs if str(d).strip())
    elif isinstance(raw_dirs, str) and raw_dirs.strip():
        candidates.append(Path(raw_dirs.strip()))
    if cfg.get("afimilk_onedrive_afishare_dir"):
        candidates.append(Path(str(cfg["afimilk_onedrive_afishare_dir"])))
    if cfg.get("afimilk_ms_dir"):
        candidates.append(Path(str(cfg["afimilk_ms_dir"])))
    candidates.extend([
        Path(r"C:\AIShare\AFIShare"),
        Path(r"C:\AIShare"),
        Path.home() / "OneDrive" / "AIShare" / "AFIShare",
    ])
    seen: set[str] = set()
    out: list[Path] = []
    for p in candidates:
        try:
            key = str(p.resolve()).lower()
        except Exception:
            key = str(p).lower()
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def stage_exports(cfg: dict, state: dict):
    # 1. Stage ICBA.DAT (read-only from source, never delete source)
    icba_src = _pick_latest_icba_source(cfg)
    if icba_src.exists() and icba_src.stat().st_size > 0:
        digest = sha256_file(icba_src)
        if digest not in state["sent_hashes"]:
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            staged_name = f"ICBA_MILK__{ts}__{icba_src.name}"
            shutil.copy2(icba_src, PENDING_DIR / staged_name)
            print(f"[STAGED] Copied updated ICBA source ({icba_src}) -> {staged_name}")

    # 2. Stage new files from isolated NOA, Afimilk, and ICBA export folders
    sources = [
        (Path(cfg["noa_export_dir"]), "NOA_EXPORT"),
        (Path(cfg["afimilk_export_dir"]), "AFIMILK_EXPORT"),
        (Path(cfg.get("icba_export_dir", str(ROOT_DIR / "exports" / "icba"))), "ICBA_MILK"),
        (Path(cfg.get("cattleeye_export_dir", str(ROOT_DIR / "exports" / "cattleeye"))), "CATTLEEYE"),
    ]
    for folder, folder_rtype in sources:
        if not folder.exists():
            continue
        for item in sorted(folder.iterdir()):
            if not item.is_file() or item.stat().st_size == 0:
                continue
            if item.suffix.lower() not in DATA_SUFFIXES:
                continue
            rtype = report_type_for(folder_rtype, item.name)
            # Ensure file is not locked/being written
            try:
                digest = sha256_file(item)
            except PermissionError:
                print(f"[SKIP LOCKED] {item.name}")
                continue
            if digest in state["sent_hashes"]:
                item.unlink()
                continue
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            staged_name = f"{rtype}__{ts}__{item.name}"
            shutil.move(str(item), str(PENDING_DIR / staged_name))
            print(f"[STAGED] Moved export -> {staged_name}")

    # 3. Stage ONLY newly created SAVEFILE CSVs (copy read-only; never move or delete AfiFarm files)
    savefile_dir = Path(cfg.get("afimilk_savefile_dir", r"C:\AFIFARM\SAVEFILE"))
    if savefile_dir.exists():
        import time as _time
        watermark = float(state.get("savefile_watermark_ts") or _time.time())
        max_seen_ts = watermark
        scan_dirs = [savefile_dir, savefile_dir / "old"]
        for sdir in scan_dirs:
            if not sdir.exists():
                continue
            for entry in os.scandir(sdir):
                if not entry.is_file() or not entry.name.lower().endswith(".csv"):
                    continue
                if not (
                    "אכילה ורומינציה" in entry.name
                    or "במצוקה" in entry.name
                    or entry.name.lower().startswith("ingestion_data")
                ):
                    continue
                st = entry.stat()
                if st.st_size == 0 or st.st_mtime <= watermark:
                    continue
                item = Path(entry.path)
                try:
                    digest = sha256_file(item)
                except PermissionError:
                    continue
                if st.st_mtime > max_seen_ts:
                    max_seen_ts = st.st_mtime
                if digest in state["sent_hashes"]:
                    if rtype_pre := report_type_for("AFIMILK_SAVEFILE", item.name):
                        if rtype_pre == "afimilk_distress":
                            state["pending_distress_heartbeat"] = {
                                "file_name": item.name,
                                "mtime": st.st_mtime,
                            }
                    continue
                rtype = report_type_for("AFIMILK_SAVEFILE", item.name)
                if rtype == "afimilk_distress":
                    state.pop("pending_distress_heartbeat", None)
                ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                staged_name = f"{rtype}__{ts}__{item.name}"
                shutil.copy2(item, PENDING_DIR / staged_name)
                print(f"[STAGED SAVEFILE] Copied new AfiFarm CSV -> {staged_name}")
        state["savefile_watermark_ts"] = max_seen_ts
        save_state(state)

    # 4. Stage newly created AfiFarm CSVs from AFIShare (C:\AIShare\AFIShare, C:\AIShare, OneDrive fallback; read-only copy)
    import time as _time
    wm_map = state.setdefault("afishare_watermarks", {})
    legacy_od_wm = state.get("onedrive_afishare_watermark_ts")
    default_first_wm = _time.time() - 86400.0
    max_global_wm = float(legacy_od_wm or 0.0)
    staged_digests: set[str] = set()
    for afi_dir in _collect_afishare_dirs(cfg):
        if not afi_dir.exists() or not afi_dir.is_dir():
            continue
        dir_key = str(afi_dir).lower()
        if dir_key in wm_map:
            dir_wm = float(wm_map[dir_key])
        elif "onedrive" in dir_key and legacy_od_wm:
            dir_wm = float(legacy_od_wm)
        else:
            dir_wm = default_first_wm
        dir_max_ts = dir_wm
        for entry in os.scandir(afi_dir):
            if not entry.is_file() or not entry.name.lower().endswith(".csv"):
                continue
            if not (
                "יעילות הזנה" in entry.name
                or "מוכנות להזרעה" in entry.name
                or "בריאות-שתי חריגות" in entry.name
                or "אכילה ורומינציה" in entry.name
                or "במצוקה" in entry.name
                or entry.name.lower().startswith("ingestion_data")
            ):
                continue
            st = entry.stat()
            if st.st_size == 0 or st.st_mtime <= dir_wm:
                continue
            item = Path(entry.path)
            try:
                digest = sha256_file(item)
            except PermissionError:
                continue
            if st.st_mtime > dir_max_ts:
                dir_max_ts = st.st_mtime
            if digest in state["sent_hashes"] or digest in staged_digests:
                if "מוכנות להזרעה" in item.name:
                    state["pending_ready_heartbeat"] = {"file_name": item.name, "mtime": st.st_mtime}
                elif "במצוקה" in item.name:
                    state["pending_distress_heartbeat"] = {"file_name": item.name, "mtime": st.st_mtime}
                continue
            staged_digests.add(digest)
            rtype = report_type_for("AFIMILK_ONEDRIVE", item.name)
            if rtype == "afimilk_ready_insem":
                state.pop("pending_ready_heartbeat", None)
            elif rtype == "afimilk_distress":
                state.pop("pending_distress_heartbeat", None)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            staged_name = f"{rtype}__{ts}__{item.name}"
            shutil.copy2(item, PENDING_DIR / staged_name)
            print(f"[STAGED AFISHARE] Copied new AfiFarm CSV ({afi_dir}) -> {staged_name}")
        wm_map[dir_key] = dir_max_ts
        if dir_max_ts > max_global_wm:
            max_global_wm = dir_max_ts
    if max_global_wm > 0:
        state["onedrive_afishare_watermark_ts"] = max_global_wm

    # 5. Optional read-only scan of AfiFarm JSON exports (C:\AfiFarm Export -> HerdMgmt_CowMilk_*.json).
    # Farms without this folder/export silently skip with zero errors.
    json_wm_map = state.setdefault("afifarm_json_watermarks", {})
    for json_dir in _collect_afifarm_json_dirs(cfg):
        if not json_dir.exists() or not json_dir.is_dir():
            continue
        dir_key = str(json_dir).lower()
        dir_wm = float(json_wm_map.get(dir_key, default_first_wm))
        dir_max_ts = dir_wm
        newest_unsent: tuple[float, Path, str] | None = None
        for entry in os.scandir(json_dir):
            if not entry.is_file():
                continue
            ename = entry.name.lower()
            if not (ename.startswith("herdmgmt_cowmilk_") and ename.endswith(".json")):
                continue
            st = entry.stat()
            if st.st_size == 0 or st.st_mtime <= dir_wm:
                continue
            item = Path(entry.path)
            try:
                digest = sha256_file(item)
            except PermissionError:
                continue
            if st.st_mtime > dir_max_ts:
                dir_max_ts = st.st_mtime
            if digest in state["sent_hashes"] or digest in staged_digests:
                continue
            if newest_unsent is None or st.st_mtime > newest_unsent[0]:
                newest_unsent = (st.st_mtime, item, digest)
        if newest_unsent is not None:
            _, item, digest = newest_unsent
            staged_digests.add(digest)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            staged_name = f"afimilk_cowmilk_json__{ts}__{item.name}"
            shutil.copy2(item, PENDING_DIR / staged_name)
            print(f"[STAGED AFIFARM JSON] Copied CowMilk export ({json_dir}) -> {staged_name}")
        json_wm_map[dir_key] = dir_max_ts

    save_state(state)

def _report_edge_incident(cfg: dict, state: dict, endpoint: str, error_code: str, error_message: str, occurrences: int = 1):
    try:
        inc_url = f"{cfg['backend_url'].rstrip('/')}/api/client-errors"
        headers = {}
        api_key = str(cfg.get("agent_api_key") or os.getenv("AGENT_API_KEY") or os.getenv("BAKAI_AGENT_API_KEY") or "").strip()
        if api_key:
            headers["X-API-Key"] = api_key
        httpx.post(
            inc_url,
            headers=headers,
            json={
                "source": "edge_agent",
                "farm_id": cfg.get("farm_id"),
                "endpoint": endpoint,
                "error_code": str(error_code)[:64],
                "error_message": str(error_message)[:750],
                "occurrences": max(1, int(occurrences)),
                "retry_exhausted": True,
                "sample_details": {"farm_name": cfg.get("farm_name")},
            },
            timeout=10.0,
        )
    except Exception:
        pass


def flush_pending_queue(cfg: dict, state: dict):
    farm_id = cfg["farm_id"]
    url = f"{cfg['backend_url'].rstrip('/')}/api/farms/{farm_id}/ingest"
    fail_counts = state.setdefault("upload_fail_counts", {})
    for hb_key, feed_key in (("pending_distress_heartbeat", "DISTRESS"), ("pending_ready_heartbeat", "READY_INSEM")):
        hb = state.get(hb_key)
        if hb:
            hb_url = f"{cfg['backend_url'].rstrip('/')}/api/farms/{farm_id}/afimilk-live-heartbeat"
            hb_headers = {}
            api_key = str(cfg.get("agent_api_key") or os.getenv("AGENT_API_KEY") or os.getenv("BAKAI_AGENT_API_KEY") or "").strip()
            if api_key:
                hb_headers["X-API-Key"] = api_key
            try:
                r_hb = httpx.post(
                    hb_url,
                    headers=hb_headers,
                    json={"feed_key": feed_key, "file_name": hb["file_name"]},
                    timeout=10.0,
                )
                if r_hb.status_code == 200:
                    state.pop(hb_key, None)
                    save_state(state)
            except Exception:
                pass

    pending_files = sorted(PENDING_DIR.iterdir())
    if not pending_files:
        print("[QUEUE] No pending files to upload.")
        return

    for pfile in pending_files:
        if not pfile.is_file():
            continue
        parts = pfile.name.split("__", 2)
        report_type = parts[0] if len(parts) == 3 else "UNKNOWN"
        orig_name = parts[2] if len(parts) == 3 else pfile.name
        digest = sha256_file(pfile)

        headers = {}
        api_key = str(cfg.get("agent_api_key") or os.getenv("AGENT_API_KEY") or os.getenv("BAKAI_AGENT_API_KEY") or "").strip()
        if api_key:
            headers["X-API-Key"] = api_key

        uploaded = False
        last_err_code = ""
        last_err_msg = ""
        for attempt in range(3):
            try:
                with open(pfile, "rb") as f:
                    resp = httpx.post(
                        url,
                        headers=headers,
                        data={"report_type": report_type, "expected_sha256": digest},
                        files={"file": (orig_name, f, "application/octet-stream")},
                        timeout=30.0,
                    )
                if resp.status_code == 200:
                    ack = resp.json()
                    if ack.get("status") == "VERIFIED_RECEIVED" and ack.get("sha256") == digest:
                        shutil.move(str(pfile), str(VERIFIED_DIR / pfile.name))
                        state["sent_hashes"][digest] = {
                            "file": orig_name,
                            "report_type": report_type,
                            "verified_at": datetime.now(timezone.utc).isoformat(),
                        }
                        fail_counts.pop(pfile.name, None)
                        save_state(state)
                        print(f"[VERIFIED ACK] {orig_name} ({ack.get('bytes')} bytes) -> moved to verified archive")
                        uploaded = True
                        break
                    last_err_code = "BAD_ACK"
                    last_err_msg = f"Unexpected server receipt: {ack}"
                else:
                    last_err_code = f"HTTP_{resp.status_code}"
                    last_err_msg = f"{orig_name}: {resp.text[:200]}"
                    if resp.status_code in (400, 401, 403, 422):
                        break
            except Exception as e:
                last_err_code = type(e).__name__
                last_err_msg = f"{orig_name}: {e}"
            if attempt < 2:
                time.sleep(1.0 * (attempt + 1))

        if not uploaded:
            cnt = int(fail_counts.get(pfile.name, 0)) + 1
            fail_counts[pfile.name] = cnt
            save_state(state)
            print(f"[RETRY LATER #{cnt}] {last_err_code} for {last_err_msg}")
            if cnt >= 2:
                _report_edge_incident(
                    cfg,
                    state,
                    endpoint=f"POST /api/farms/{{farm_id}}/ingest ({report_type})",
                    error_code=last_err_code or "UPLOAD_FAIL",
                    error_message=last_err_msg,
                    occurrences=cnt,
                )

def _get_repo_commit() -> str | None:
    try:
        repo_root = Path(__file__).resolve().parent.parent
        head_p = repo_root / ".git" / "HEAD"
        if not head_p.exists():
            return None
        head_txt = head_p.read_text(encoding="utf-8", errors="replace").strip()
        if head_txt.startswith("ref: "):
            ref_p = repo_root / ".git" / head_txt[5:].strip()
            if ref_p.exists():
                return ref_p.read_text(encoding="utf-8", errors="replace").strip()[:7]
        return head_txt[:7]
    except Exception:
        return None


def _get_bakai_tasks_snapshot() -> list[dict]:
    try:
        import subprocess
        cmd = (
            "Get-ScheduledTask -TaskName 'BakAI2-*' -ErrorAction SilentlyContinue | "
            "Select-Object TaskName, @{N='State';E={$_.State.ToString()}} | ConvertTo-Json -Compress"
        )
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", cmd],
            capture_output=True, text=True, timeout=4.0, creationflags=0x08000000 if os.name == "nt" else 0,
        )
        if res.returncode == 0 and res.stdout.strip():
            data = json.loads(res.stdout.strip())
            return data if isinstance(data, list) else [data]
    except Exception:
        pass
    return []


def _send_agent_heartbeat(cfg: dict, icba_age_hours: float | None, icba_status: str | None):
    try:
        import socket
        farm_id = cfg["farm_id"]
        hb_url = f"{cfg['backend_url'].rstrip('/')}/api/farms/{farm_id}/agent-heartbeat"
        headers = {}
        api_key = str(cfg.get("agent_api_key") or os.getenv("AGENT_API_KEY") or os.getenv("BAKAI_AGENT_API_KEY") or "").strip()
        if api_key:
            headers["X-API-Key"] = api_key
        pend_cnt = sum(1 for p in PENDING_DIR.iterdir() if p.is_file()) if PENDING_DIR.exists() else 0
        payload = {
            "machine_name": cfg.get("machine_name") or socket.gethostname(),
            "repo_commit": _get_repo_commit(),
            "pending_count": pend_cnt,
            "icba_age_hours": icba_age_hours,
            "icba_status": icba_status,
            "tasks": _get_bakai_tasks_snapshot(),
        }
        httpx.post(hb_url, headers=headers, json=payload, timeout=8.0)
    except Exception:
        pass


def _ensure_job_runner_alive():
    """Self-healing watchdog: keep BakAI2-JobRunner enabled & running unless paused intentionally."""
    if os.name != "nt":
        return
    pause_flag = ROOT_DIR / "PAUSE_JOBRUNNER"
    if pause_flag.exists():
        print("[Watchdog] BakAI2-JobRunner paused via PAUSE_JOBRUNNER flag")
        return
    try:
        import subprocess
        ps = (
            "$t = Get-ScheduledTask -TaskName 'BakAI2-JobRunner' -ErrorAction SilentlyContinue; "
            "if (-not $t) { Write-Output 'MISSING'; exit 0 }; "
            "$act = @(); if ($t.State -eq 'Disabled') { Enable-ScheduledTask -TaskName 'BakAI2-JobRunner' | Out-Null; $act += 'ENABLED' }; "
            "$alive = Get-CimInstance Win32_Process -Filter \"Name='powershell.exe'\" -ErrorAction SilentlyContinue | "
            "  Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -like '*Edge_JobRunner.ps1*' }; "
            "if (-not $alive) { Start-ScheduledTask -TaskName 'BakAI2-JobRunner' -ErrorAction SilentlyContinue; $act += 'STARTED' }; "
            "if ($act.Count -gt 0) { Write-Output ($act -join ',') } else { Write-Output 'OK' }"
        )
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps],
            capture_output=True, text=True, timeout=8.0, creationflags=0x08000000,
        )
        out = (res.stdout or "").strip()
        if out and out != "OK":
            print(f"[Watchdog] BakAI2-JobRunner auto-healed: {out}")
    except Exception as exc:
        print(f"[Watchdog] BakAI2-JobRunner check error: {exc}")


_CRITICAL_WATCHDOG_TASKS = (
    "BakAI2-VetVisitWatch",
    "BakAI2-DailyExports",
    "BakAI2-AutoUpdate",
    "BakAI2-HerdAllWeekly",
    "BakAI2-MilkReviewSync",
    "BakAI2-CattleEyeSync",
    "BakAI2-EstimatesWeekly",
    "BakAI2-AfimilkRuminationHourly",
)


def _active_maintenance_paused_tasks() -> set[str]:
    """Read optional C:\\BakAI2_Data\\config\\maintenance_pause.json; ignore if expired (> now)."""
    pause_path = ROOT_DIR / "config" / "maintenance_pause.json"
    if not pause_path.exists():
        return set()
    try:
        raw = json.loads(pause_path.read_text(encoding="utf-8-sig"))
        until_s = str(raw.get("until") or "").strip()
        if not until_s:
            return set()
        until_dt = datetime.fromisoformat(until_s.replace("Z", "+00:00"))
        if until_dt.tzinfo is None:
            until_dt = until_dt.replace(tzinfo=datetime.now().astimezone().tzinfo)
        if datetime.now(until_dt.tzinfo) >= until_dt:
            try:
                pause_path.unlink()
            except Exception:
                pass
            return set()
        tasks = raw.get("tasks")
        if isinstance(tasks, list) and tasks:
            return {str(t) for t in tasks if str(t).strip()}
        return set(_CRITICAL_WATCHDOG_TASKS)
    except Exception:
        return set()


def _heal_critical_tasks(state: dict, grace_seconds: float = 3600.0):
    """Auto-heal critical BakAI2 scheduled tasks left Disabled >= 1h and catch up missed VetVisitWatch."""
    if os.name != "nt":
        return
    paused = _active_maintenance_paused_tasks()
    tasks_now = _get_bakai_tasks_snapshot()
    if not tasks_now:
        return
    task_map = {
        str(t.get("TaskName") or ""): str(t.get("State") or "")
        for t in tasks_now
        if isinstance(t, dict) and t.get("TaskName")
    }

    now_ts = time.time()
    first_seen = state.setdefault("disabled_first_seen", {})
    to_enable: list[str] = []
    state_dirty = False

    for name in _CRITICAL_WATCHDOG_TASKS:
        st = task_map.get(name)
        if st != "Disabled":
            if name in first_seen:
                first_seen.pop(name, None)
                state_dirty = True
            continue
        if name in paused:
            continue
        if name not in first_seen:
            first_seen[name] = now_ts
            state_dirty = True
            print(f"[Watchdog] Detected Disabled task '{name}'; will auto-enable after {int(grace_seconds/60)}m if not paused.")
        elif (now_ts - float(first_seen[name])) >= grace_seconds:
            to_enable.append(name)

    if to_enable:
        try:
            import subprocess
            names_ps = ",".join(f"'{n}'" for n in to_enable)
            ps = (
                f"foreach ($n in @({names_ps})) {{ "
                "Enable-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue | Out-Null; "
                "$st = (Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue).State; "
                "Write-Output \"$n=$st\" }"
            )
            res = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command", ps],
                capture_output=True, text=True, timeout=12.0, creationflags=0x08000000,
            )
            print(f"[Watchdog] Auto-enabled disabled tasks (>=1h): {(res.stdout or '').strip()}")
            for n in to_enable:
                first_seen.pop(n, None)
            state_dirty = True
        except Exception as exc:
            print(f"[Watchdog] Failed auto-enabling tasks {to_enable}: {exc}")

    # Missed VetVisitWatch catch-up: if vetvisit_sync.log hasn't updated in > 3.5h while task is Ready, trigger it
    vv_state = task_map.get("BakAI2-VetVisitWatch")
    if vv_state == "Ready" and "BakAI2-VetVisitWatch" not in paused:
        vv_log = ROOT_DIR / "logs" / "vetvisit_sync.log"
        last_catchup = float(state.get("last_vetvisit_catchup_ts") or 0.0)
        stale = (not vv_log.exists()) or ((now_ts - vv_log.stat().st_mtime) >= 3.5 * 3600.0)
        if stale and (now_ts - last_catchup) >= 3600.0:
            try:
                import subprocess
                subprocess.run(
                    ["powershell.exe", "-NoProfile", "-Command", "Start-ScheduledTask -TaskName 'BakAI2-VetVisitWatch'"],
                    capture_output=True, text=True, timeout=8.0, creationflags=0x08000000,
                )
                state["last_vetvisit_catchup_ts"] = now_ts
                state_dirty = True
                print("[Watchdog] BakAI2-VetVisitWatch was >3.5h stale; triggered catch-up run.")
            except Exception as exc:
                print(f"[Watchdog] VetVisitWatch catch-up trigger failed: {exc}")

    if state_dirty:
        save_state(state)


def run_cycle():
    cfg = load_config()
    state = load_state()
    print(f"=== BakAI-2 Edge Agent Cycle | Farm: {cfg['farm_id']} ({cfg['farm_name']}) ===")
    _ensure_job_runner_alive()
    _heal_critical_tasks(state)
    icba_age, icba_status = check_icba_freshness(_pick_latest_icba_source(cfg))
    stage_exports(cfg, state)
    flush_pending_queue(cfg, state)
    _send_agent_heartbeat(cfg, icba_age, icba_status)

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--log-file", default="")
    args, _ = parser.parse_known_args()
    log_target = args.log_file
    if not log_target and os.path.basename(sys.executable).lower() == "pythonw.exe":
        log_target = str(ROOT_DIR / "logs" / "edge_agent.log")
    if log_target:
        Path(log_target).parent.mkdir(parents=True, exist_ok=True)
        log_fh = open(log_target, "a", encoding="utf-8", buffering=1)
        sys.stdout = log_fh
        sys.stderr = log_fh
    run_cycle()
