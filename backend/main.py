import gc
import hashlib
import json
import logging
import os
import queue
import re
import subprocess
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import psycopg2
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, File, Form, Header, HTTPException, Request, Response, UploadFile
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from psycopg2.extras import RealDictCursor
from pydantic import BaseModel
from fastapi.staticfiles import StaticFiles
from backend.treatments_api import router as treatments_router
from backend.vet_api import router as vet_router
from backend.mating_api import router as mating_router
from backend.insem_api import router as insem_router
from backend.noa_outbox_api import router as noa_outbox_router
from backend.robot_insem_api import router as robot_insem_router
from backend.robot_treatments_api import router as robot_treatments_router, vet_robot_router as robot_vet_router
from backend.robot_bcs_api import router as robot_bcs_router
from backend.milk_tests_api import router as milk_tests_router
from backend.afimilk_lactation_api import router as afimilk_lactation_router
from backend.afimilk_rumination_api import router as afimilk_rumination_router
from backend.avidan_apps_api import router as avidan_apps_router
from backend.farm_studio_api import router as farm_studio_router
from backend.farm_schedules import router as farm_schedules_router, start_farm_scheduler_daemon
from backend.chat_did_you_know import router as chat_dyk_router
from backend.hoof_api import router as hoof_router
from backend.whatsapp_api import router as whatsapp_router
from backend.external_readonly_chat_api import router as external_readonly_chat_router
from backend.history_backfill import router as history_backfill_router, sync_farm_backfill_queue
from backend.production_plan_api import router as production_plan_router

from backend.ai_agent import (
    MEMORY_DAYS,
    ask_bakai_chat,
    chat_owner_from_user,
    chat_session_access,
    create_chat_session,
    delete_chat_session,
    get_chat_session_messages,
    list_chat_sessions,
)
from backend.reports import (
    get_report,
    parse_markdown_to_sections,
    render_report_csv,
    render_report_docx,
    render_report_html,
    save_report,
    verify_report_share_token_db,
)
from backend.auth import (
    COOKIE_NAME,
    IDLE_LOGOUT_SECONDS,
    MAIN_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    _get_farm_meta,
    create_access_code_record,
    decode_session_token,
    ensure_auth_schema,
    ensure_farm_core_schema,
    extract_token_from_request,
    generate_access_code,
    get_accessible_farms,
    get_core_conn,
    get_current_user,
    get_user_idle_policy,
    hash_code,
    invalidate_auth_cache,
    invalidate_farm_cache,
    is_trusted_local_or_agent_request,
    record_system_incident,
    require_farm_access,
    resolve_farm_db_conn,
    sign_session_token,
    upsert_farm_heartbeat,
    verify_plain_code,
)
from backend.fleet_health import compute_fleet_health, get_server_runtime_stats
from ingestion.ingest_afimilk import ingest_afimilk_csv
from ingestion.ingest_afimilk_lactation import (
    ensure_afimilk_lactation_schema,
    ingest_afimilk_lactation_xlsx,
)
from ingestion.ingest_afimilk_rumination import (
    ensure_afimilk_rumination_schema,
    ingest_afimilk_rumination_csv,
)
from ingestion.ingest_afimilk_alerts import (
    ingest_single_alert_file as ingest_afimilk_alert_csv,
    parse_report_dt_from_name as parse_afi_alert_dt,
)
from ingestion.ingest_afimilk_cowmilk import ingest_cowmilk_json_file
from ingestion.ingest_afimilk_savefile import ingest_single_savefile as ingest_afimilk_savefile_csv
from ingestion.ingest_cattleeye import ingest_csv as ingest_cattleeye_csv
from ingestion.ingest_icba import ingest_icba_file
from ingestion.ingest_noa_events import (
    LAYOUTS as NOA_EVENT_LAYOUTS,
    ingest_workbook as ingest_noa_events_workbook,
)
from ingestion.ingest_noa_export import ingest_file as ingest_noa_export_file
from ingestion.ingest_noa_herd import ingest_workbook as ingest_noa_herd_workbook
from ingestion.ingest_noa_milkdaily import ingest_workbook as ingest_noa_milkdaily_workbook
from ingestion.ingest_noa_milkreview_detail import (
    ingest_workbook as ingest_noa_milkreview_detail_workbook,
)
from ingestion.ingest_noa_production_plan import (
    ingest_noa_production_plan_workbook,
)
from ingestion.ingest_noa_ref import (
    ingest_workbook as ingest_noa_ref_workbook,
    load_catalog as load_ref_catalog,
)

load_dotenv(".env.local")
load_dotenv()
DB_URL = os.getenv("DATABASE_URL")

logger = logging.getLogger("bakai.ingest")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    logger.addHandler(_handler)
logger.setLevel(logging.INFO)
logger.propagate = False

app = FastAPI(title="BakAI 2 Core API", version="0.1.0")
app.add_middleware(GZipMiddleware, minimum_size=800)


def _report_backend_5xx_async(method_and_path: str, status_code: int, message: str):
    def _bg():
        try:
            m = re.match(r"^(?:([A-Z]+)\s+)?(/api/farms/([^/]+)(/.*))$", method_and_path)
            if m:
                method = (m.group(1) or "").strip()
                fid = m.group(3)
                sub = m.group(4)
                norm_ep = f"{method} /api/farms/{{farm_id}}{sub}".strip()
            else:
                fid = None
                norm_ep = method_and_path
            record_system_incident(
                source="backend",
                farm_id=fid,
                endpoint=norm_ep,
                error_code=str(status_code),
                error_message=message,
                retry_exhausted=False,
            )
        except Exception:
            pass
    threading.Thread(target=_bg, daemon=True).start()


@app.middleware("http")
async def _no_store_html_middleware(request: Request, call_next):
    path = request.url.path or ""
    skip_log = path.startswith("/api/client-errors") or path.startswith("/api/admin/incidents")
    try:
        resp = await call_next(request)
    except Exception as exc:
        if path.startswith("/api/") and not skip_log:
            _report_backend_5xx_async(f"{request.method} {path}", 500, f"{type(exc).__name__}: {exc}")
        raise
    if resp.status_code >= 500 and path.startswith("/api/") and not skip_log:
        _report_backend_5xx_async(f"{request.method} {path}", resp.status_code, f"HTTP {resp.status_code}")
    ct = (resp.headers.get("content-type") or "").lower()
    if "text/html" in ct and "cache-control" not in resp.headers:
        resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp


_DAILY_TASKS_CACHE: dict[tuple[str, int], tuple[float, dict]] = {}
_DAILY_TASKS_CACHE_LOCK = threading.Lock()
_MASTITIS_TRAFFIC_CACHE: dict[str, tuple[float, dict]] = {}
_MASTITIS_TRAFFIC_CACHE_LOCK = threading.Lock()
_LAMENESS_TRAFFIC_CACHE: dict[str, tuple[float, dict]] = {}
_LAMENESS_TRAFFIC_CACHE_LOCK = threading.Lock()
_LACT_SCHEMA_READY_FARMS: set[str] = set()
_MAX_ANIMAL_CARD_CACHE = 48


def _prune_cache_dict(cache: dict, now_m: float, max_entries: int, ttl_sec: float) -> None:
    expired = [k for k, v in cache.items() if (now_m - v[0]) >= ttl_sec]
    for k in expired:
        cache.pop(k, None)
    while len(cache) >= max_entries:
        oldest_k = min(cache.items(), key=lambda kv: kv[1][0])[0]
        cache.pop(oldest_k, None)


@app.on_event("startup")
def _prewarm_db_pool():
    def _warm():
        try:
            c = get_core_conn()
            with c.cursor() as cur:
                cur.execute("SELECT 1")
            c.close()
        except Exception:
            pass
    threading.Thread(target=_warm, daemon=True).start()
    start_farm_scheduler_daemon()
app.include_router(treatments_router)
app.include_router(vet_router)
app.include_router(mating_router)
app.include_router(insem_router)
app.include_router(noa_outbox_router)
app.include_router(robot_insem_router)
app.include_router(robot_treatments_router)
app.include_router(robot_vet_router)
app.include_router(robot_bcs_router)
app.include_router(milk_tests_router)
app.include_router(history_backfill_router)
app.include_router(afimilk_lactation_router)
app.include_router(afimilk_rumination_router)
app.include_router(avidan_apps_router)
app.include_router(farm_studio_router)
app.include_router(farm_schedules_router)
app.include_router(chat_dyk_router)
app.include_router(hoof_router)
app.include_router(whatsapp_router)
app.include_router(external_readonly_chat_router)
app.include_router(production_plan_router)


def get_db_conn(farm_id: str):
    return resolve_farm_db_conn(farm_id)


def _is_https_request(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", "").lower()
    return proto == "https" or request.url.scheme == "https"


class LoginRequest(BaseModel):
    code: str
    farm_id: str | None = None


class FarmIdleSecurityRequest(BaseModel):
    enabled: bool


class CreateFarmRequest(BaseModel):
    farm_id: str
    farm_name: str
    db_env_var: str | None = None
    create_viewer_code: bool = True
    create_admin_code: bool = False
    create_agent_key: bool = True
    init_schema: bool = True


class CreateAccessCodeRequest(BaseModel):
    label: str
    role: str = "farm_viewer_ai"
    farm_id: str | None = None
    plain_code: str | None = None
    expires_days: int | None = None
    named_worker: bool = False


class DeviceRegisterRequest(BaseModel):
    worker_name: str
    device_id: str | None = None
    farm_id: str | None = None


class DeviceRenameRequest(BaseModel):
    worker_name: str
    farm_id: str | None = None


@app.get("/health")
async def healthcheck():
    return {"status": "ok"}


@app.get("/manifest.json")
def pwa_manifest():
    return JSONResponse({
        "id": "/",
        "name": "BakAI-II | ניהול עדר חכם",
        "short_name": "BakAI-II",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#F7F5EF",
        "theme_color": "#1B365D",
        "dir": "rtl",
        "lang": "he",
        "icons": [
            {"src": "/logo-192.png?v=4", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/logo-512.png?v=4", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        ],
    }, headers={"Cache-Control": "no-cache"})


def _issue_session_cookie(
    response: Response,
    request: Request,
    cookie_name: str,
    user_info: dict,
    *,
    preserve_existing_exp: bool = False,
) -> tuple[str, dict]:
    """Issue signed session cookie/token honoring idle-logout TTL when enabled."""
    policy = get_user_idle_policy(user_info)
    max_age = IDLE_LOGOUT_SECONDS if policy["enabled"] else SESSION_TTL_SECONDS
    preserve_exp: int | None = None
    if preserve_existing_exp and policy["enabled"]:
        raw_tok = extract_token_from_request(request) or ""
        existing = decode_session_token(raw_tok)
        if existing and str(existing.get("cid") or "") == str(user_info.get("code_id") or "") and existing.get("exp"):
            now_ts = int(time.time())
            capped_exp = min(int(existing["exp"]), now_ts + IDLE_LOGOUT_SECONDS)
            preserve_exp = capped_exp
            max_age = max(1, capped_exp - now_ts)
    token = sign_session_token(user_info, preserve_exp=preserve_exp)
    response.set_cookie(
        key=cookie_name,
        value=token,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=_is_https_request(request),
        path="/",
    )
    return token, policy


def _perform_unlock(
    request: Request,
    response: Response,
    req: LoginRequest,
    *,
    cookie_name: str,
    require_super: bool = False,
) -> dict:
    """Verify current user's PIN after idle lock and refresh their sliding session token."""
    try:
        user = _require_super_admin(request) if require_super else get_current_user(request)
    except HTTPException as exc:
        if exc.status_code == 401:
            raise HTTPException(
                status_code=401,
                detail="פג תוקף החיבור עקב חוסר פעילות — יש להתחבר מחדש",
                headers={"X-Session-Expired": "1"},
            )
        raise
    info = verify_plain_code(req.code)
    if not info:
        raise HTTPException(status_code=401, detail="קוד גישה שגוי או לא פעיל")
    if str(info["code_id"]) != str(user["code_id"]):
        raise HTTPException(
            status_code=403,
            detail="הקוד שהוזן שייך למשתמש אחר. הזן את הקוד שלך לשחרור הנעילה או לחץ על 'התנתק והתחבר בחשבון אחר'.",
        )
    token, policy = _issue_session_cookie(response, request, cookie_name, user, preserve_existing_exp=False)
    return {
        "ok": True,
        "user": {
            "code_id": user["code_id"],
            "label": user["label"],
            "code_label": user.get("code_label") or user["label"],
            "role": user["role"],
            "farm_id": user.get("farm_id"),
            "allowed_apps": user.get("allowed_apps"),
        },
        "session_token": token,
        "idle_policy": policy,
    }


@app.post("/api/auth/login")
def auth_login(req: LoginRequest, request: Request, response: Response):
    info = verify_plain_code(req.code)
    if not info:
        raise HTTPException(status_code=401, detail="קוד גישה שגוי או לא פעיל")
    target_farm = (req.farm_id or "").strip()
    if target_farm == "320013":
        target_farm = "0320013"
    farms = get_accessible_farms(info)
    if target_farm:
        if info["role"] != "super_admin" and info.get("farm_id") != target_farm:
            cur_fid = info.get("farm_id") or "ללא שיוך"
            raise HTTPException(
                status_code=403,
                detail=f"קוד גישה זה משויך למשק {cur_fid} ואינו מורשה למשק {target_farm}. יש להזין קוד של משק {target_farm} או קוד מנהל-על.",
            )
        if info["role"] == "super_admin" and not any(f.get("farm_id") == target_farm for f in farms):
            raise HTTPException(status_code=404, detail=f"משק {target_farm} לא נמצא או אינו פעיל")
    from backend.auth import DEVICE_COOKIE_NAME, _get_device_record, extract_device_id_from_request, is_shared_multi_user_code, touch_or_register_device

    dev_id = extract_device_id_from_request(request)
    eff_farm = info.get("farm_id") or target_farm or (farms[0]["farm_id"] if farms else "0320013")
    eff_label = info["label"]
    code_label = info["label"]
    dev_worker_name = None
    meta = info.get("metadata") or {}
    is_named_worker = bool(isinstance(meta, dict) and meta.get("named_worker")) and info["role"] == "farm_worker"
    req_guest_name = is_shared_multi_user_code(info)
    if dev_id:
        dev_rec = _get_device_record(dev_id, str(eff_farm))
        if dev_rec and dev_rec.get("is_blocked"):
            raise HTTPException(status_code=403, detail="מכשיר זה נחסם על ידי מנהל הרפת")
        auto_name = code_label if (is_named_worker and (not dev_rec or dev_rec.get("code_id") != info["code_id"] or not dev_rec.get("worker_name"))) else None
        dev_rec = touch_or_register_device(
            dev_id,
            str(eff_farm),
            code_id=info["code_id"],
            worker_name=auto_name,
            user_agent=str(request.headers.get("user-agent") or ""),
            force_db=True,
        ) or dev_rec
        if dev_rec and dev_rec.get("worker_name"):
            dev_worker_name = dev_rec["worker_name"]
            if info["role"] == "farm_worker":
                eff_label = dev_worker_name
        elif is_named_worker:
            dev_worker_name = code_label

    token, policy = _issue_session_cookie(response, request, COOKIE_NAME, info, preserve_existing_exp=False)
    if dev_id:
        response.set_cookie(
            key=DEVICE_COOKIE_NAME,
            value=dev_id,
            max_age=365 * 24 * 3600,
            httponly=False,
            samesite="lax",
            secure=_is_https_request(request),
            path="/",
        )
    if target_farm and info["role"] == "super_admin" and any(f.get("farm_id") == target_farm for f in farms):
        default_farm_id = target_farm
    else:
        default_farm_id = info.get("farm_id") or (farms[0]["farm_id"] if farms else "0320013")
    return {
        "user": {
            "code_id": info["code_id"],
            "label": eff_label,
            "code_label": code_label,
            "role": info["role"],
            "farm_id": info.get("farm_id"),
            "allowed_apps": info.get("allowed_apps"),
            "device_id": dev_id or None,
            "device_worker_name": dev_worker_name,
            "require_guest_name": req_guest_name,
            "auto_worker_name": is_named_worker,
        },
        "farms": farms,
        "default_farm_id": default_farm_id,
        "session_token": token,
        "idle_policy": policy,
    }


@app.get("/api/auth/status")
def auth_status(request: Request):
    try:
        user = get_current_user(request)
        return {"authenticated": True, "user": user}
    except HTTPException:
        return {"authenticated": False, "user": None}


@app.post("/api/auth/logout")
def auth_logout(response: Response):
    response.delete_cookie(COOKIE_NAME, path="/")
    response.delete_cookie("bkW", path="/")
    return {"status": "logged_out"}


@app.get("/api/auth/me")
def auth_me(request: Request, response: Response):
    user = get_current_user(request)
    token, policy = _issue_session_cookie(response, request, COOKIE_NAME, user, preserve_existing_exp=True)
    farms = get_accessible_farms(user)
    default_farm_id = user.get("farm_id") or (farms[0]["farm_id"] if farms else "0320013")
    return {
        "user": {
            "code_id": user["code_id"],
            "label": user["label"],
            "code_label": user.get("code_label") or user["label"],
            "role": user["role"],
            "farm_id": user.get("farm_id"),
            "allowed_apps": user.get("allowed_apps"),
            "device_id": user.get("device_id"),
            "device_worker_name": user.get("device_worker_name"),
            "auto_worker_name": bool(user.get("auto_worker_name")),
            "require_guest_name": bool(user.get("require_guest_name")),
        },
        "farms": farms,
        "default_farm_id": default_farm_id,
        "session_token": token,
        "idle_policy": policy,
    }


@app.post("/api/auth/keepalive")
def auth_keepalive(request: Request, response: Response):
    user = get_current_user(request)
    token, policy = _issue_session_cookie(response, request, COOKIE_NAME, user, preserve_existing_exp=False)
    return {"ok": True, "session_token": token, "idle_policy": policy}


@app.post("/api/auth/unlock")
def auth_unlock(req: LoginRequest, request: Request, response: Response):
    return _perform_unlock(request, response, req, cookie_name=COOKIE_NAME, require_super=False)


@app.post("/api/auth/register-device")
def auth_register_device(req: DeviceRegisterRequest, request: Request, response: Response):
    """Bind a phone browser's device_id to a human worker name for generic worker access codes."""
    from backend.auth import DEVICE_COOKIE_NAME, extract_device_id_from_request, touch_or_register_device

    user = get_current_user(request)
    wname = " ".join(str(req.worker_name or "").split())[:100]
    if len(wname) < 2:
        raise HTTPException(status_code=400, detail="נא להזין שם (לפחות 2 תווים)")
    dev_id = (
        "".join(ch for ch in str(req.device_id or "").strip() if ch.isalnum() or ch in ("-", "_"))[:80]
        or extract_device_id_from_request(request)
        or user.get("device_id")
        or ""
    )
    if not dev_id:
        raise HTTPException(status_code=400, detail="מזהה מכשיר חסר")
    target_farm = str(user.get("farm_id") or req.farm_id or "0320013").strip()
    if target_farm == "320013":
        target_farm = "0320013"
    rec = touch_or_register_device(
        dev_id,
        target_farm,
        code_id=user.get("code_id"),
        worker_name=wname,
        user_agent=str(request.headers.get("user-agent") or ""),
        force_db=True,
    )
    if not rec:
        raise HTTPException(status_code=500, detail="שגיאה בשמירת פרטי המכשיר")
    if rec.get("is_blocked"):
        raise HTTPException(status_code=403, detail="מכשיר זה נחסם על ידי מנהל הרפת")
    invalidate_auth_cache(user.get("code_id"))
    response.set_cookie(
        key=DEVICE_COOKIE_NAME,
        value=dev_id,
        max_age=365 * 24 * 3600,
        httponly=False,
        samesite="lax",
        secure=_is_https_request(request),
        path="/",
    )
    return {"ok": True, "device": rec, "worker_name": wname}


@app.get("/api/auth/status")
def auth_status(request: Request):
    try:
        user = get_current_user(request)
        return {"authenticated": True, "user": user}
    except HTTPException:
        return {"authenticated": False, "user": None}


def _require_super_admin(request: Request) -> dict:
    user = get_current_user(request)
    if user["role"] != "super_admin":
        raise HTTPException(status_code=403, detail="אפליקציה זו מיועדת למנהל-על (BakAI Main) בלבד")
    return user


@app.post("/api/admin/main/login")
def admin_main_login(req: LoginRequest, request: Request, response: Response):
    """Isolated BakAI Main (super_admin-only) login that never overwrites farm portal cookies."""
    info = verify_plain_code(req.code)
    if not info:
        raise HTTPException(status_code=401, detail="קוד גישה שגוי או לא פעיל")
    if info["role"] != "super_admin":
        raise HTTPException(status_code=403, detail="אפליקציה זו מיועדת למנהל-על (BakAI Main) בלבד")
    token, policy = _issue_session_cookie(response, request, MAIN_COOKIE_NAME, info, preserve_existing_exp=False)
    farms = get_accessible_farms(info)
    return {
        "user": {
            "code_id": info["code_id"],
            "label": info["label"],
            "role": info["role"],
            "farm_id": None,
            "allowed_apps": None,
        },
        "farms": farms,
        "default_farm_id": farms[0]["farm_id"] if farms else "0320013",
        "session_token": token,
        "idle_policy": policy,
    }


@app.get("/api/admin/main/me")
def admin_main_me(request: Request, response: Response):
    user = _require_super_admin(request)
    token, policy = _issue_session_cookie(response, request, MAIN_COOKIE_NAME, user, preserve_existing_exp=True)
    farms = get_accessible_farms(user)
    return {
        "user": {
            "code_id": user["code_id"],
            "label": user["label"],
            "role": user["role"],
            "farm_id": None,
            "allowed_apps": None,
        },
        "farms": farms,
        "default_farm_id": farms[0]["farm_id"] if farms else "0320013",
        "session_token": token,
        "idle_policy": policy,
    }


@app.post("/api/admin/main/keepalive")
def admin_main_keepalive(request: Request, response: Response):
    user = _require_super_admin(request)
    token, policy = _issue_session_cookie(response, request, MAIN_COOKIE_NAME, user, preserve_existing_exp=False)
    return {"ok": True, "session_token": token, "idle_policy": policy}


@app.post("/api/admin/main/unlock")
def admin_main_unlock(req: LoginRequest, request: Request, response: Response):
    return _perform_unlock(request, response, req, cookie_name=MAIN_COOKIE_NAME, require_super=True)


@app.post("/api/admin/main/logout")
def admin_main_logout(response: Response):
    response.delete_cookie(MAIN_COOKIE_NAME, path="/")
    return {"status": "logged_out"}


def _require_security_admin(request: Request) -> dict:
    user = get_current_user(request)
    if user["role"] not in ("super_admin", "farm_admin"):
        raise HTTPException(status_code=403, detail="Admin access required for security management")
    return user


@app.get("/api/admin/farms")
def admin_list_farms(request: Request):
    user = _require_security_admin(request)
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            if user["role"] == "super_admin":
                cur.execute(
                    """
                    SELECT farm_id, farm_name, db_env_var, is_active, created_at,
                           (agent_api_key_hash IS NOT NULL) AS has_agent_key,
                           COALESCE(farm_admin_idle_security, FALSE) AS farm_admin_idle_security
                    FROM farms
                    ORDER BY farm_id
                    """
                )
            else:
                cur.execute(
                    """
                    SELECT farm_id, farm_name, db_env_var, is_active, created_at,
                           (agent_api_key_hash IS NOT NULL) AS has_agent_key,
                           COALESCE(farm_admin_idle_security, FALSE) AS farm_admin_idle_security
                    FROM farms
                    WHERE farm_id = %s
                    """,
                    (user["farm_id"],),
                )
            return {"farms": [dict(r) for r in cur.fetchall()]}
    finally:
        conn.close()


@app.post("/api/admin/farms/{farm_id}/idle-security")
def admin_set_farm_idle_security(farm_id: str, req: FarmIdleSecurityRequest, request: Request, response: Response):
    """Toggle optional 1h idle lock + 4h auto-logout policy for farm_admin on a specific farm."""
    user = _require_security_admin(request)
    fid = "0320013" if str(farm_id).strip() == "320013" else str(farm_id).strip()
    if user["role"] != "super_admin" and str(user.get("farm_id") or "") != fid:
        raise HTTPException(status_code=403, detail="ניתן לשנות הגדרה זו רק עבור הרפת שלך")
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE farms
                SET farm_admin_idle_security = %s
                WHERE farm_id = %s
                RETURNING farm_id, farm_name, COALESCE(farm_admin_idle_security, FALSE) AS farm_admin_idle_security
                """,
                (bool(req.enabled), fid),
            )
            row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"משק {fid} לא נמצא")
        conn.commit()
    finally:
        conn.close()
    invalidate_farm_cache(fid)
    out: dict = {"ok": True, "farm": dict(row)}
    if user["role"] == "farm_admin" and str(user.get("farm_id") or "") == fid:
        token, policy = _issue_session_cookie(response, request, COOKIE_NAME, user, preserve_existing_exp=False)
        out["session_token"] = token
        out["idle_policy"] = policy
    return out


@app.post("/api/admin/farms")
def admin_create_farm(req: CreateFarmRequest, request: Request):
    user = _require_security_admin(request)
    if user["role"] != "super_admin":
        raise HTTPException(status_code=403, detail="Only super_admin can register new farms")
    fid = req.farm_id.strip()
    fname = req.farm_name.strip()
    if not fid or not fname:
        raise HTTPException(status_code=400, detail="farm_id and farm_name are required")

    agent_key = generate_access_code(prefix=f"AG{fid}") if req.create_agent_key else None
    agent_hash = hash_code(agent_key) if agent_key else None
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO farms (farm_id, farm_name, db_env_var, agent_api_key_hash, is_active)
                VALUES (%s, %s, %s, %s, TRUE)
                ON CONFLICT (farm_id) DO UPDATE SET
                    farm_name = EXCLUDED.farm_name,
                    db_env_var = COALESCE(EXCLUDED.db_env_var, farms.db_env_var),
                    agent_api_key_hash = COALESCE(EXCLUDED.agent_api_key_hash, farms.agent_api_key_hash),
                    is_active = TRUE
                RETURNING farm_id, farm_name, db_env_var, is_active, created_at
                """,
                (fid, fname, (req.db_env_var or "").strip() or None, agent_hash),
            )
            farm = dict(cur.fetchone())
        conn.commit()
    finally:
        conn.close()
    invalidate_farm_cache(fid)

    viewer_code = None
    if req.create_viewer_code:
        viewer_code = create_access_code_record(label=f"צפייה וצ'אט - {fname}", role="farm_viewer_ai", farm_id=fid)

    admin_code = None
    if req.create_admin_code:
        admin_code = create_access_code_record(label=f"מנהל רפת - {fname}", role="farm_admin", farm_id=fid)

    schema_initialized = False
    schema_detail = ""
    if req.init_schema:
        try:
            fconn = resolve_farm_db_conn(fid)
            try:
                res_sch = ensure_farm_core_schema(fconn, farm_id=fid, force=True)
                ensure_afimilk_lactation_schema(fconn)
                schema_initialized = True
                schema_detail = f"סכמת DB אותחלה בהצלחה ({res_sch.get('tables_count', 0)} טבלאות)"
            finally:
                fconn.close()
        except Exception as e:
            schema_detail = f"הרפת נרשמה, אך אתחול הסכמה ממתין להוספת משתנה הסביבה בשרת: {getattr(e, 'detail', str(e))}"

    return {
        "farm": farm,
        "agent_api_key": agent_key,
        "viewer_code": viewer_code,
        "admin_code": admin_code,
        "schema_initialized": schema_initialized,
        "schema_detail": schema_detail,
    }


@app.post("/api/admin/farms/{farm_id}/init-schema")
def admin_init_farm_schema(farm_id: str, request: Request):
    user = _require_security_admin(request)
    if user["role"] == "farm_admin" and user.get("farm_id") != farm_id:
        raise HTTPException(status_code=403, detail="Access denied for this farm")
    invalidate_farm_cache(farm_id)
    fconn = resolve_farm_db_conn(farm_id)
    try:
        res_sch = ensure_farm_core_schema(fconn, farm_id=farm_id, force=True)
        ensure_afimilk_lactation_schema(fconn)
        return {
            "status": "ok",
            "farm_id": farm_id,
            "tables_count": res_sch.get("tables_count", 0),
        }
    finally:
        fconn.close()


@app.post("/api/admin/farms/{farm_id}/rotate-agent-key")
def admin_rotate_farm_agent_key(farm_id: str, request: Request):
    user = _require_security_admin(request)
    if user["role"] == "farm_admin" and user.get("farm_id") != farm_id:
        raise HTTPException(status_code=403, detail="Access denied for this farm")
    agent_key = generate_access_code(prefix=f"AG{farm_id}")
    agent_hash = hash_code(agent_key)
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE farms SET agent_api_key_hash = %s WHERE farm_id = %s AND is_active = TRUE RETURNING farm_id",
                (agent_hash, farm_id),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Active farm not found")
        conn.commit()
        return {"farm_id": farm_id, "agent_api_key": agent_key}
    finally:
        conn.close()


@app.get("/api/admin/farms/{farm_id}/install-diagnostics")
def admin_farm_install_diagnostics(farm_id: str, request: Request, x_api_key: str | None = Header(default=None)):
    """Comprehensive read-only verification of cloud, DB, ingestion, and sensor readiness for a farm."""
    if not is_trusted_local_or_agent_request(request, x_api_key, farm_id):
        user = _require_security_admin(request)
        if user["role"] == "farm_admin" and user.get("farm_id") != farm_id:
            raise HTTPException(status_code=403, detail="Access denied for this farm")

    core_conn = get_core_conn()
    try:
        ensure_auth_schema(core_conn)
        with core_conn.cursor() as cur:
            cur.execute(
                """
                SELECT farm_id, farm_name, db_env_var, is_active, created_at,
                       (agent_api_key_hash IS NOT NULL) AS has_agent_key
                FROM farms WHERE farm_id = %s
                """,
                (farm_id,),
            )
            farm_row = cur.fetchone()
            if not farm_row:
                raise HTTPException(status_code=404, detail=f"Farm '{farm_id}' is not registered")
            farm = dict(farm_row)
            cur.execute(
                "SELECT COUNT(*) AS cnt, COUNT(*) FILTER (WHERE is_active) AS active_cnt FROM access_codes WHERE farm_id = %s",
                (farm_id,),
            )
            ac_row = dict(cur.fetchone() or {})
    finally:
        core_conn.close()

    env_key = (farm.get("db_env_var") or "").strip()
    db_env_configured = bool(os.getenv(env_key, "").strip()) if env_key else bool(os.getenv("DATABASE_URL") or os.getenv("NEON_DATABASE_URL"))

    diag: dict = {
        "farm": farm,
        "access_codes_count": int(ac_row.get("active_cnt") or 0),
        "db_env_configured": db_env_configured,
        "db_connected": False,
        "db_error": None,
        "tables_count": 0,
        "herd": {},
        "ref_tables_count": 0,
        "sensors": {},
        "live_feeds": [],
        "ingestions": [],
        "checklist": [],
        "overall_ready": False,
    }

    try:
        fconn = resolve_farm_db_conn(farm_id)
        try:
            diag["db_connected"] = True
            with fconn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS cnt FROM information_schema.tables WHERE table_schema = 'public'")
                diag["tables_count"] = int((cur.fetchone() or {}).get("cnt") or 0)

                cur.execute(
                    """
                    SELECT
                        COUNT(*) FILTER (WHERE herd_status = 'ACTIVE') AS active_cows,
                        COUNT(*) FILTER (WHERE herd_status = 'EXITED') AS exited_cows,
                        COUNT(*) FILTER (WHERE herd_status = 'ACTIVE' AND last_daily_yield > 0) AS milking_cows,
                        MAX(last_milk_date) AS latest_milk_date
                    FROM cattle_master_state
                    """
                )
                diag["herd"] = dict(cur.fetchone() or {})

                cur.execute("SELECT MAX(event_date::date) AS dt FROM events_ledger WHERE event_category = 'HERD_SNAPSHOT'")
                diag["herd"]["latest_snapshot_date"] = (cur.fetchone() or {}).get("dt")

                cur.execute("SELECT COUNT(*) AS cnt FROM farm_reference_tables")
                diag["ref_tables_count"] = int((cur.fetchone() or {}).get("cnt") or 0)

                for tbl, dcol, extra in (
                    ("afimilk_daily_metrics", "report_date", ""),
                    ("afimilk_rumination_history", "report_date", ""),
                    ("afimilk_heat_graph_hourly", "hour_ts::date", ", COUNT(DISTINCT farm_tag) AS cows"),
                    ("afimilk_lactation_daily", "report_date", ", COUNT(DISTINCT farm_tag) AS cows, MIN(report_date) AS min_d"),
                    ("noa_daily_milk", "milk_date", ""),
                    ("cattleeye_observations", "observed_date_il", ""),
                ):
                    try:
                        cur.execute(f"SELECT COUNT(*) AS cnt, MAX({dcol}) AS max_d{extra} FROM {tbl}")
                        diag["sensors"][tbl] = dict(cur.fetchone() or {})
                    except Exception:
                        fconn.rollback()
                        diag["sensors"][tbl] = {"cnt": 0, "max_d": None}

                try:
                    cur.execute("SELECT feed_key, last_report_at, active_count FROM afimilk_live_feed_status ORDER BY feed_key")
                    diag["live_feeds"] = [dict(r) for r in cur.fetchall()]
                except Exception:
                    fconn.rollback()

                cur.execute(
                    """
                    SELECT file_type,
                           COUNT(*) AS cnt,
                           MAX(ingested_at) AS last_at,
                           MAX(file_name) FILTER (WHERE ingested_at IS NOT NULL) AS last_file,
                           COALESCE(SUM(records_processed), 0) AS total_records
                    FROM ingestions_log
                    WHERE status = 'VERIFIED'
                    GROUP BY file_type
                    ORDER BY MAX(ingested_at) DESC
                    """
                )
                diag["ingestions"] = [dict(r) for r in cur.fetchall()]
        finally:
            fconn.close()
    except Exception as e:
        diag["db_error"] = getattr(e, "detail", None) or str(e)

    ing_map = {r["file_type"]: r for r in diag["ingestions"]}
    herd_all_ok = ("NOA_HERD_ALL" in ing_map) or int(diag["herd"].get("active_cows") or 0) > 0
    ref_ok = diag["ref_tables_count"] > 0
    milk_ok = (
        int((diag["sensors"].get("afimilk_daily_metrics") or {}).get("cnt") or 0) > 0
        or int((diag["sensors"].get("noa_daily_milk") or {}).get("cnt") or 0) > 0
        or "ICBA_MILK" in ing_map
    )
    lact_ok = int((diag["sensors"].get("afimilk_lactation_daily") or {}).get("cnt") or 0) > 0

    has_global_key = bool(os.getenv("API_KEY") or os.getenv("AGENT_API_KEY") or os.getenv("BAKAI_API_KEY"))
    core_ok = bool(farm.get("has_agent_key") or has_global_key)
    checklist = [
        {"key": "core_registered", "title": "רישום הרפת ומפתח סוכן", "status": "ok" if farm.get("has_agent_key") else ("ok" if has_global_key else "warn"),
         "detail": f"משק {farm_id} פעיל · מפתח סוכן: {'ייעודי מוגדר' if farm.get('has_agent_key') else ('גישה גלובלית פעילה' if has_global_key else 'חסר')} · קודי גישה: {diag['access_codes_count']}"},
        {"key": "db_schema", "title": "חיבור מסד נתונים (Neon) וסכמה", "status": "ok" if (diag["db_connected"] and diag["tables_count"] >= 20) else "pending",
         "detail": f"{diag['tables_count']} טבלאות פעילות" if diag["db_connected"] else (diag["db_error"] or "ממתין להגדרת DB")},
        {"key": "herd_all", "title": "קליטת מצבת עדר מלאה (NOA_HERD_ALL)", "status": "ok" if herd_all_ok else "pending",
         "detail": f"פעילות: {diag['herd'].get('active_cows', 0)} · יציאות: {diag['herd'].get('exited_cows', 0)}" if herd_all_ok else "טרם נקלט ייצוא עדר מלא"},
        {"key": "ref_tables", "title": "טבלאות ייחוס מנעה (מזריעים/תרופות/קבוצות)", "status": "ok" if ref_ok else "warn",
         "detail": f"{diag['ref_tables_count']} טבלאות טעונות" if ref_ok else "מומלץ להריץ Bakai2_GenericExport.ps1 -All"},
        {"key": "daily_milk", "title": "נתוני חליבה והתנהגות יומיים (AfiFarm / ICBA / NOA)", "status": "ok" if milk_ok else "pending",
         "detail": f"חולבות: {diag['herd'].get('milking_cows', 0)} · תאריך אחרון: {diag['herd'].get('latest_milk_date') or '—'}" if milk_ok else "ממתין לסנכרון חליבה ראשון"},
        {"key": "lactation_hist", "title": "היסטוריית תחלובה ומרכיבים (AfiFarm Lactation)", "status": "ok" if lact_ok else "warn",
         "detail": f"{(diag['sensors'].get('afimilk_lactation_daily') or {}).get('cows', 0)} פרות ({(diag['sensors'].get('afimilk_lactation_daily') or {}).get('cnt', 0)} ימים)" if lact_ok else "לא חובה — הרץ Run-AfimilkLactation.ps1 -AllHerd"},
    ]
    diag["checklist"] = checklist
    diag["overall_ready"] = bool(core_ok and diag["db_connected"] and diag["tables_count"] >= 20 and herd_all_ok and milk_ok)
    return diag


@app.get("/api/admin/access-codes")
def admin_list_access_codes(request: Request, farm_id: str | None = None):
    user = _require_security_admin(request)
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            if user["role"] == "super_admin":
                if farm_id:
                    cur.execute(
                        """
                        SELECT code_id::text AS code_id, label, role, farm_id, code_hint, is_active, created_at, last_used_at, expires_at
                        FROM access_codes WHERE farm_id = %s ORDER BY is_active DESC, created_at DESC
                        """,
                        (farm_id,),
                    )
                else:
                    cur.execute(
                        """
                        SELECT code_id::text AS code_id, label, role, farm_id, code_hint, is_active, created_at, last_used_at, expires_at
                        FROM access_codes ORDER BY is_active DESC, created_at DESC
                        """
                    )
            else:
                cur.execute(
                    """
                    SELECT code_id::text AS code_id, label, role, farm_id, code_hint, is_active, created_at, last_used_at, expires_at
                    FROM access_codes WHERE farm_id = %s ORDER BY is_active DESC, created_at DESC
                    """,
                    (user["farm_id"],),
                )
            return {"codes": [dict(r) for r in cur.fetchall()]}
    finally:
        conn.close()


@app.post("/api/admin/access-codes")
def admin_create_access_code(req: CreateAccessCodeRequest, request: Request):
    user = _require_security_admin(request)
    target_farm = req.farm_id
    if user["role"] == "farm_admin":
        if req.role not in ("farm_worker", "farm_viewer_ai", "farm_admin"):
            raise HTTPException(status_code=403, detail="farm_admin cannot create super_admin codes")
        target_farm = user["farm_id"]
    rec = create_access_code_record(
        label=req.label,
        role=req.role,
        farm_id=target_farm,
        plain_code=req.plain_code,
        expires_days=req.expires_days,
        metadata={"named_worker": True} if (req.named_worker and req.role == "farm_worker") else None,
    )
    return {"code": rec}


@app.patch("/api/admin/access-codes/{code_id}/toggle")
def admin_toggle_access_code(code_id: str, request: Request):
    user = _require_security_admin(request)
    if code_id == user["code_id"]:
        raise HTTPException(status_code=400, detail="Cannot deactivate your own active code")
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            if user["role"] == "super_admin":
                cur.execute(
                    "UPDATE access_codes SET is_active = NOT is_active WHERE code_id = %s::uuid RETURNING code_id::text AS code_id, is_active",
                    (code_id,),
                )
            else:
                cur.execute(
                    """
                    UPDATE access_codes
                    SET is_active = NOT is_active
                    WHERE code_id = %s::uuid AND farm_id = %s AND role != 'super_admin'
                    RETURNING code_id::text AS code_id, is_active
                    """,
                    (code_id, user["farm_id"]),
                )
            row = cur.fetchone()
        conn.commit()
        if not row:
            raise HTTPException(status_code=404, detail="Access code not found or permission denied")
        invalidate_auth_cache(code_id)
        return dict(row)
    finally:
        conn.close()


@app.delete("/api/admin/access-codes/{code_id}")
def admin_revoke_access_code(code_id: str, request: Request):
    user = _require_security_admin(request)
    if code_id == user["code_id"]:
        raise HTTPException(status_code=400, detail="Cannot revoke your own active code")
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            if user["role"] == "super_admin":
                cur.execute("UPDATE access_codes SET is_active = FALSE WHERE code_id = %s::uuid RETURNING code_id::text", (code_id,))
            else:
                cur.execute(
                    "UPDATE access_codes SET is_active = FALSE WHERE code_id = %s::uuid AND farm_id = %s AND role != 'super_admin' RETURNING code_id::text",
                    (code_id, user["farm_id"]),
                )
            row = cur.fetchone()
        conn.commit()
        if not row:
            raise HTTPException(status_code=404, detail="Access code not found or permission denied")
        invalidate_auth_cache(code_id)
        return {"status": "revoked", "code_id": code_id}
    finally:
        conn.close()


@app.get("/api/admin/devices")
def admin_list_devices(request: Request, farm_id: str | None = None):
    from backend.auth import list_farm_devices

    user = _require_security_admin(request)
    eff_farm = farm_id if user["role"] == "super_admin" else user.get("farm_id")
    return {"devices": list_farm_devices(eff_farm)}


@app.patch("/api/admin/devices/{device_id}/toggle")
def admin_toggle_device(device_id: str, request: Request, farm_id: str | None = None):
    from backend.auth import toggle_farm_device_block

    user = _require_security_admin(request)
    eff_farm = (farm_id or user.get("farm_id") or "").strip() if user["role"] == "super_admin" else str(user.get("farm_id") or "").strip()
    if not eff_farm:
        raise HTTPException(status_code=400, detail="חובה לציין farm_id")
    rec = toggle_farm_device_block(device_id, eff_farm)
    if not rec:
        raise HTTPException(status_code=404, detail="המכשיר לא נמצא")
    return rec


@app.patch("/api/admin/devices/{device_id}/rename")
def admin_rename_device(device_id: str, req: DeviceRenameRequest, request: Request):
    from backend.auth import rename_farm_device

    user = _require_security_admin(request)
    eff_farm = (req.farm_id or user.get("farm_id") or "").strip() if user["role"] == "super_admin" else str(user.get("farm_id") or "").strip()
    if not eff_farm:
        raise HTTPException(status_code=400, detail="חובה לציין farm_id")
    rec = rename_farm_device(device_id, eff_farm, req.worker_name)
    if not rec:
        raise HTTPException(status_code=404, detail="המכשיר לא נמצא")
    return rec


class ClientErrorReportRequest(BaseModel):
    source: str = "frontend"
    farm_id: str | None = None
    endpoint: str
    error_code: str = ""
    error_message: str = ""
    page_url: str | None = None
    occurrences: int = 1
    retry_exhausted: bool = False
    sample_details: dict | None = None


class UpdateIncidentStatusRequest(BaseModel):
    status: str
    resolved_note: str | None = None


@app.post("/api/client-errors")
def report_client_error(req: ClientErrorReportRequest, request: Request, x_api_key: str | None = Header(default=None)):
    """Escalate repeated or retry-exhausted errors from any farm app or edge agent to BakAI Main."""
    user = get_current_user(request)
    trusted_agent = is_trusted_local_or_agent_request(request, x_api_key, req.farm_id)
    if not user and not trusted_agent:
        raise HTTPException(status_code=401, detail="Authentication required")
    ep = str(req.endpoint or "").strip()
    ec = str(req.error_code or "").strip()
    em = str(req.error_message or "").strip()
    if str(req.source or "").strip().lower() == "frontend":
        is_get = ep.upper().startswith("GET ") or " " not in ep
        is_bg_poll = "/state-version" in ep
        is_net_blip = ec in ("TypeError", "NETWORK_ERR", "AbortError") or em in ("Failed to fetch", "Load failed", "Network error")
        is_deploy_proxy = ec in ("HTTP_502", "HTTP_503", "HTTP_504") or em in ("HTTP 502", "HTTP 503", "HTTP 504")
        if (is_get and is_net_blip) or (is_bg_poll and (is_net_blip or is_deploy_proxy)):
            return {"ok": True, "ignored": "transient_frontend_network_or_poll"}
    farm_id = req.farm_id or (user.get("farm_id") if user else None)
    details = dict(req.sample_details or {})
    if user:
        details.setdefault("user_role", user.get("role"))
        details.setdefault("user_label", user.get("label"))
    inc = record_system_incident(
        source=req.source,
        farm_id=farm_id,
        endpoint=req.endpoint,
        error_code=req.error_code,
        error_message=req.error_message,
        page_url=req.page_url,
        occurrences=req.occurrences,
        retry_exhausted=req.retry_exhausted,
        sample_details=details,
    )
    return {"ok": True, "incident": inc}


@app.get("/api/admin/incidents")
def admin_list_incidents(
    request: Request,
    status: str = "open",
    limit: int = 100,
):
    """List escalated BakAI-II incidents for BakAI Main (super_admin sees all farms)."""
    user = _require_security_admin(request)
    lim = max(1, min(int(limit or 100), 300))
    st = (status or "open").strip().lower()
    if st not in ("open", "acknowledged", "resolved", "all"):
        raise HTTPException(status_code=400, detail="Invalid incident status filter")

    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            clauses = []
            params: list = []
            if user["role"] != "super_admin":
                clauses.append("i.farm_id = %s")
                params.append(user["farm_id"])
            if st != "all":
                clauses.append("i.status = %s")
                params.append(st)
            where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
            cur.execute(
                f"""
                SELECT i.incident_id::text AS incident_id, i.source, i.farm_id,
                       COALESCE(f.farm_name, i.farm_id, 'גלובלי') AS farm_name,
                       i.endpoint, i.error_code, i.error_message, i.page_url,
                       i.occurrence_count, i.retry_exhausted_count,
                       i.first_seen_at, i.last_seen_at, i.status,
                       i.resolved_at, i.resolved_note, i.sample_details
                FROM bakai_system_incidents i
                LEFT JOIN farms f ON f.farm_id = i.farm_id
                {where_sql}
                ORDER BY
                    CASE i.status WHEN 'open' THEN 0 WHEN 'acknowledged' THEN 1 ELSE 2 END,
                    i.retry_exhausted_count DESC,
                    i.occurrence_count DESC,
                    i.last_seen_at DESC
                LIMIT %s
                """,
                params + [lim],
            )
            rows = [dict(r) for r in cur.fetchall()]

            cnt_where = "" if user["role"] == "super_admin" else "WHERE farm_id = %s"
            cnt_params = [] if user["role"] == "super_admin" else [user["farm_id"]]
            cur.execute(
                f"""
                SELECT
                    COUNT(*) FILTER (WHERE status = 'open') AS open_count,
                    COUNT(*) FILTER (WHERE status = 'acknowledged') AS ack_count,
                    COUNT(*) FILTER (WHERE status = 'resolved') AS resolved_count,
                    COALESCE(SUM(occurrence_count) FILTER (WHERE status = 'open'), 0) AS open_occurrences
                FROM bakai_system_incidents
                {cnt_where}
                """,
                cnt_params,
            )
            summary = dict(cur.fetchone() or {})
        try:
            from backend.bug_triage import list_proposals_for_incidents
            props_map = list_proposals_for_incidents([r["incident_id"] for r in rows])
            for r in rows:
                r["latest_proposal"] = props_map.get(r["incident_id"])
        except Exception:
            pass
        return {"incidents": rows, "summary": summary}
    finally:
        conn.close()


@app.patch("/api/admin/incidents/{incident_id}")
def admin_update_incident_status(incident_id: str, req: UpdateIncidentStatusRequest, request: Request):
    user = _require_security_admin(request)
    st = (req.status or "").strip().lower()
    if st not in ("open", "acknowledged", "resolved"):
        raise HTTPException(status_code=400, detail="Status must be open, acknowledged, or resolved")
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            extra_where = "" if user["role"] == "super_admin" else "AND farm_id = %s"
            params: list = [st, st, req.resolved_note, incident_id]
            if user["role"] != "super_admin":
                params.append(user["farm_id"])
            cur.execute(
                f"""
                UPDATE bakai_system_incidents
                SET status = %s,
                    resolved_at = CASE WHEN %s = 'resolved' THEN NOW() ELSE NULL END,
                    resolved_note = COALESCE(%s, resolved_note)
                WHERE incident_id = %s::uuid {extra_where}
                RETURNING incident_id::text AS incident_id, status, resolved_at, resolved_note
                """,
                params,
            )
            row = cur.fetchone()
        conn.commit()
        if not row:
            raise HTTPException(status_code=404, detail="Incident not found or permission denied")
        return {"ok": True, "incident": dict(row)}
    finally:
        conn.close()


@app.post("/api/admin/incidents/{incident_id}/triage")
def admin_triage_incident(incident_id: str, request: Request, force: bool = True):
    user = _require_security_admin(request)
    if user["role"] != "super_admin":
        conn = get_core_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT farm_id FROM bakai_system_incidents WHERE incident_id = %s::uuid", (incident_id,))
                row = cur.fetchone()
                if not row or str(row.get("farm_id") or "") != str(user.get("farm_id") or ""):
                    raise HTTPException(status_code=403, detail="Access denied")
        finally:
            conn.close()
    from backend.bug_triage import triage_incident
    try:
        return {"ok": True, "proposal": triage_incident(incident_id, force=force)}
    except ValueError:
        raise HTTPException(status_code=404, detail="Incident not found")


@app.post("/api/admin/proposals/{proposal_id}/approve")
def admin_approve_proposal(proposal_id: str, request: Request):
    user = _require_super_admin(request)
    from backend.bug_triage import approve_and_apply_proposal
    try:
        return approve_and_apply_proposal(proposal_id, actor_label=user.get("label") or "שגיא (מנהל-על)")
    except ValueError:
        raise HTTPException(status_code=404, detail="Proposal not found")


@app.post("/api/admin/proposals/{proposal_id}/reject")
def admin_reject_proposal(proposal_id: str, request: Request):
    user = _require_super_admin(request)
    from backend.bug_triage import reject_proposal
    try:
        return reject_proposal(proposal_id, actor_label=user.get("label") or "שגיא")
    except ValueError:
        raise HTTPException(status_code=404, detail="Proposal not found")


class FarmAgentHeartbeatRequest(BaseModel):
    machine_name: str | None = None
    repo_commit: str | None = None
    pending_count: int = 0
    icba_age_hours: float | None = None
    icba_status: str | None = None
    tasks: list[dict] | None = None
    extra: dict | None = None


@app.post("/api/farms/{farm_id}/agent-heartbeat")
def post_farm_agent_heartbeat(
    farm_id: str,
    req: FarmAgentHeartbeatRequest,
    request: Request,
    x_api_key: str | None = Header(default=None),
):
    if not is_trusted_local_or_agent_request(request, x_api_key, farm_id):
        require_farm_access(request, farm_id, allow_viewer=False, allow_worker=False)
    row = upsert_farm_heartbeat(
        farm_id=farm_id,
        machine_name=req.machine_name,
        repo_commit=req.repo_commit,
        pending_count=req.pending_count,
        icba_age_hours=req.icba_age_hours,
        icba_status=req.icba_status,
        tasks_json=req.tasks,
        extra_json=req.extra,
    )
    return {"ok": True, "heartbeat": row}


@app.get("/api/admin/fleet-health")
def admin_fleet_health(request: Request):
    """Unified real-time monitoring across all registered farms (BakAI Main)."""
    user = _require_security_admin(request)
    farm_scope = None if user["role"] == "super_admin" else [user["farm_id"]]
    return compute_fleet_health(farm_ids=farm_scope)


@app.get("/api/admin/system-stats")
def admin_system_stats(request: Request):
    """Live server RAM, container limit, uptime, and in-memory cache stats (super_admin only)."""
    _require_super_admin(request)
    stats = get_server_runtime_stats()
    with _ANIMAL_CARD_LOCK:
        ac_cnt = len(_ANIMAL_CARD_CACHE)
    with _DAILY_TASKS_CACHE_LOCK:
        dt_cnt = len(_DAILY_TASKS_CACHE)
    with _MASTITIS_TRAFFIC_CACHE_LOCK:
        mt_cnt = len(_MASTITIS_TRAFFIC_CACHE)
    with _LAMENESS_TRAFFIC_CACHE_LOCK:
        lt_cnt = len(_LAMENESS_TRAFFIC_CACHE)
    stats["caches"] = {
        "animal_cards": ac_cnt,
        "daily_tasks": dt_cnt,
        "mastitis_traffic": mt_cnt,
        "lameness_traffic": lt_cnt,
    }
    return stats


class OpsDispatchRequest(BaseModel):
    farm_id: str
    action: str
    params: dict | None = None


@app.get("/api/admin/ops/coverage")
def admin_ops_coverage(request: Request, farm_id: str = "ALL", recent_days: int = 30):
    """Cross-farm coverage & date-gap audit (super_admin sees all farms, farm_admin sees own farm)."""
    user = _require_security_admin(request)
    target = farm_id if user["role"] == "super_admin" else user["farm_id"]
    from backend.cloud_ops import audit_farm_coverage
    return audit_farm_coverage(target_farm=target, recent_days=recent_days)


@app.post("/api/admin/ops/dispatch")
def admin_ops_dispatch(req: OpsDispatchRequest, request: Request):
    """Queue a remote operational job on any farm's BakAI2-JobRunner (super_admin)."""
    user = _require_security_admin(request)
    if user["role"] != "super_admin" and req.farm_id != user["farm_id"]:
        raise HTTPException(status_code=403, detail="Super admin access required for cross-farm dispatch")
    from backend.cloud_ops import dispatch_farm_remote_action
    try:
        return dispatch_farm_remote_action(target_farm=req.farm_id, action=req.action, params=req.params)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/admin/ops/jobs")
def admin_ops_jobs(request: Request, farm_id: str = "ALL", job_id: int | None = None, limit: int = 15):
    """Inspect remote robot_jobs status and logs across farms."""
    user = _require_security_admin(request)
    target = farm_id if user["role"] == "super_admin" else user["farm_id"]
    from backend.cloud_ops import get_farm_robot_jobs
    return get_farm_robot_jobs(target_farm=target, job_id=job_id, limit=limit)


@app.get("/api/farms/{farm_id}/summary")
def get_herd_summary(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=True)
    conn = get_db_conn(farm_id)
    cur = conn.cursor()
    cur.execute("""
        SELECT
            COUNT(*) FILTER (WHERE herd_status = 'ACTIVE') AS active_cows,
            COUNT(*) FILTER (WHERE herd_status = 'EXITED') AS exited_cows,
            COUNT(*) FILTER (WHERE last_daily_yield > 0 AND herd_status = 'ACTIVE') AS milking_cows,
            MAX(last_milk_date) AS latest_milk_date,
            ROUND(AVG(last_daily_yield) FILTER (WHERE herd_status = 'ACTIVE' AND last_daily_yield > 0), 2) AS avg_daily_yield,
            ROUND(AVG(weekly_ecm) FILTER (WHERE herd_status = 'ACTIVE' AND weekly_ecm > 0), 2) AS avg_weekly_ecm
        FROM cattle_master_state
    """)
    summary = cur.fetchone()
    conn.close()
    return {"farm_id": farm_id, "summary": summary}


@app.get("/api/farms/{farm_id}/cows/{farm_tag}")
def get_cow_card(farm_id: str, farm_tag: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=True)
    conn = get_db_conn(farm_id)
    cur = conn.cursor()
    cur.execute("""
        SELECT a.animal_uuid, a.gov_id, a.farm_tag, a.birth_date, a.sex, a.breed,
               cms.herd_status, cms.current_group, cms.last_milk_date,
               cms.last_daily_yield, cms.last_milk_source, cms.data_freshness, cms.updated_at
        FROM animals a
        JOIN cattle_master_state cms ON a.animal_uuid = cms.animal_uuid
        WHERE a.farm_tag = %s
    """, (farm_tag,))
    cow = cur.fetchone()
    if not cow:
        conn.close()
        raise HTTPException(status_code=404, detail=f"Cow {farm_tag} not found in farm {farm_id}")

    cur.execute("""
        SELECT event_category, event_date::date AS date, source_system, numeric_value, payload
        FROM events_ledger
        WHERE animal_uuid = %s
          AND event_category NOT IN ('MILKING', 'HERD_SNAPSHOT', 'HERD_ALL_SNAPSHOT')
        ORDER BY event_date DESC
        LIMIT 14
    """, (cow["animal_uuid"],))
    history = cur.fetchall()
    conn.close()
    return {"farm_id": farm_id, "cow": cow, "recent_events": history}


def _classify_group_type(group_name: str | None, row: dict | None = None) -> str:
    """Map farm-specific group name into canonical herd category."""
    s = " ".join(str(group_name or "").split()).strip()
    if not s or s == "ללא קבוצה":
        return "אחר"
    if "חולב" in s:
        return "חולבות"
    if "יבש" in s or "הכנה" in s:
        return "יבשות"
    if "יונק" in s:
        return "יונקים"
    if "פיטום" in s or "בשר" in s or "זכר" in s:
        return "פיטום"
    if "עגל" in s or "בכיר" in s or "גידול" in s or "הזרע" in s or "הרות" in s:
        return "עגלות הרות"
    if row:
        total_milk = float(row.get("total_milk") or 0)
        l0 = int(row.get("lactation_0") or 0)
        l1p = int(row.get("lactation_1") or 0) + int(row.get("lactation_2_plus") or 0)
        preg = int(row.get("pregnant_count") or 0)
        if total_milk > 0:
            return "חולבות"
        if l0 > 0 and l1p == 0 and preg > 0:
            return "עגלות הרות"
    return "אחר"


@app.get("/api/farms/{farm_id}/herd/summary")
def get_herd_group_summary(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=True)
    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT
                COUNT(*) FILTER (WHERE herd_status = 'ACTIVE') AS active_cows,
                COUNT(*) FILTER (WHERE herd_status = 'EXITED') AS exited_cows,
                COUNT(*) FILTER (WHERE herd_status = 'ACTIVE' AND last_daily_yield > 0) AS milking_cows,
                COALESCE(ROUND(SUM(last_daily_yield) FILTER (WHERE herd_status = 'ACTIVE' AND last_daily_yield IS NOT NULL), 1), 0) AS total_daily_milk,
                COALESCE(ROUND(AVG(last_daily_yield) FILTER (WHERE herd_status = 'ACTIVE' AND last_daily_yield > 0), 2), 0) AS avg_daily_yield,
                COUNT(*) FILTER (WHERE herd_status = 'ACTIVE' AND weekly_ecm > 0) AS weekly_ecm_cows,
                COALESCE(ROUND(SUM(weekly_ecm) FILTER (WHERE herd_status = 'ACTIVE' AND weekly_ecm IS NOT NULL), 1), 0) AS total_weekly_ecm,
                COALESCE(ROUND(AVG(weekly_ecm) FILTER (WHERE herd_status = 'ACTIVE' AND weekly_ecm > 0), 2), 0) AS avg_weekly_ecm,
                COUNT(*) FILTER (WHERE herd_status = 'ACTIVE' AND marked_for_exit = TRUE) AS marked_for_exit_count,
                COUNT(*) FILTER (WHERE herd_status = 'ACTIVE' AND needs_review = TRUE) AS needs_review_count,
                MAX(last_milk_date) AS latest_milk_date
            FROM cattle_master_state
        """)
        kpis = dict(cur.fetchone())

        cur.execute("SELECT MAX(event_date::date) AS latest_snapshot_date FROM events_ledger WHERE event_category = 'HERD_SNAPSHOT'")
        snap_row = cur.fetchone()
        kpis["latest_snapshot_date"] = snap_row["latest_snapshot_date"] if snap_row else None

        cur.execute("""
            WITH latest_snap AS (
                SELECT DISTINCT ON (animal_uuid)
                    animal_uuid,
                    NULLIF(payload->>'lactation', '')::int AS lactation,
                    NULLIF(payload->>'days_in_milk', '')::int AS days_in_milk,
                    NULLIF(payload->>'days_pregnant', '')::int AS days_pregnant,
                    NULLIF(payload->>'days_since_insemination', '')::int AS days_since_insemination,
                    COALESCE((payload->>'breeding_stopped')::boolean, FALSE) AS breeding_stopped,
                    NULLIF(payload->>'age_months', '')::numeric AS age_months
                FROM events_ledger
                WHERE event_category = 'HERD_SNAPSHOT'
                ORDER BY animal_uuid, event_date DESC
            )
            SELECT
                COALESCE(cms.current_group, 'ללא קבוצה') AS group_name,
                COUNT(*) AS head_count,
                COUNT(*) FILTER (WHERE COALESCE(ls.lactation, 0) = 0) AS lactation_0,
                COUNT(*) FILTER (WHERE ls.lactation = 1) AS lactation_1,
                COUNT(*) FILTER (WHERE ls.lactation = 2) AS lactation_2,
                COUNT(*) FILTER (WHERE ls.lactation >= 3) AS lactation_3_plus,
                COUNT(*) FILTER (WHERE ls.lactation >= 2) AS lactation_2_plus,
                COUNT(*) FILTER (WHERE COALESCE(ls.days_pregnant, 0) > 0) AS pregnant_count,
                COUNT(*) FILTER (WHERE COALESCE(ls.days_pregnant, 0) = 0 AND COALESCE(ls.days_since_insemination, 0) > 0) AS inseminated_count,
                COUNT(*) FILTER (
                    WHERE COALESCE(ls.days_pregnant, 0) = 0
                      AND COALESCE(ls.days_since_insemination, 0) = 0
                      AND NOT COALESCE(ls.breeding_stopped, FALSE)
                      AND COALESCE(cms.current_group, '') !~* 'פיטום|בשר|יונק'
                      AND (COALESCE(ls.lactation, 0) >= 1 OR COALESCE(cms.current_group, '') ~* 'עגל|בכיר|גידול|הזרע|הרות' OR COALESCE(ls.age_months, 0) >= 12)
                ) AS open_count,
                COUNT(*) FILTER (
                    WHERE COALESCE(ls.days_pregnant, 0) = 0
                      AND COALESCE(ls.days_since_insemination, 0) = 0
                      AND (
                          COALESCE(ls.breeding_stopped, FALSE)
                          OR COALESCE(cms.current_group, '') ~* 'פיטום|בשר|יונק'
                          OR NOT (COALESCE(ls.lactation, 0) >= 1 OR COALESCE(cms.current_group, '') ~* 'עגל|בכיר|גידול|הזרע|הרות' OR COALESCE(ls.age_months, 0) >= 12)
                      )
                ) AS not_breeding_count,
                ROUND(AVG(ls.days_pregnant) FILTER (WHERE COALESCE(ls.days_pregnant, 0) > 0), 0) AS avg_days_pregnant,
                ROUND(AVG(ls.days_since_insemination) FILTER (WHERE COALESCE(ls.days_pregnant, 0) = 0 AND COALESCE(ls.days_since_insemination, 0) > 0), 0) AS avg_days_since_insem,
                ROUND(AVG(ls.days_in_milk) FILTER (WHERE COALESCE(ls.days_in_milk, 0) > 0), 0) AS avg_days_in_milk,
                ROUND(AVG(cms.last_daily_yield) FILTER (WHERE cms.last_daily_yield > 0), 1) AS avg_milk,
                COALESCE(ROUND(SUM(cms.last_daily_yield) FILTER (WHERE cms.last_daily_yield IS NOT NULL), 1), 0) AS total_milk,
                ROUND(AVG(cms.weekly_ecm) FILTER (WHERE cms.weekly_ecm > 0), 1) AS avg_weekly_ecm,
                COALESCE(ROUND(SUM(cms.weekly_ecm) FILTER (WHERE cms.weekly_ecm IS NOT NULL), 1), 0) AS total_weekly_ecm,
                COUNT(*) FILTER (WHERE cms.marked_for_exit = TRUE) AS marked_for_exit_count
            FROM cattle_master_state cms
            LEFT JOIN latest_snap ls ON ls.animal_uuid = cms.animal_uuid
            WHERE cms.herd_status = 'ACTIVE'
            GROUP BY COALESCE(cms.current_group, 'ללא קבוצה')
            ORDER BY head_count DESC, group_name ASC
        """)
        groups = []
        type_buckets: dict[str, int] = {
            "חולבות": 0,
            "יבשות": 0,
            "עגלות הרות": 0,
            "יונקים": 0,
            "פיטום": 0,
            "אחר": 0,
        }
        for row in cur.fetchall():
            g = dict(row)
            gtype = _classify_group_type(g.get("group_name"), g)
            g["group_type"] = gtype
            elig = int(g.get("pregnant_count") or 0) + int(g.get("inseminated_count") or 0) + int(g.get("open_count") or 0)
            g["breeding_eligible_count"] = elig
            g["pregnant_pct_eligible"] = round((int(g.get("pregnant_count") or 0) / elig) * 100, 1) if elig > 0 else None
            type_buckets[gtype] = type_buckets.get(gtype, 0) + int(g.get("head_count") or 0)
            groups.append(g)

        total_active = int(kpis.get("active_cows") or 0) or sum(int(g.get("head_count") or 0) for g in groups)
        group_types_summary = [
            {
                "group_type": gt,
                "head_count": cnt,
                "pct": round((cnt / total_active) * 100, 1) if total_active > 0 else 0.0,
            }
            for gt, cnt in type_buckets.items()
            if cnt > 0
        ]

        kpis["pregnant_cows"] = sum(int(g.get("pregnant_count") or 0) for g in groups)
        kpis["inseminated_cows"] = sum(int(g.get("inseminated_count") or 0) for g in groups)
        kpis["open_cows"] = sum(int(g.get("open_count") or 0) for g in groups)
        kpis["not_breeding_cows"] = sum(int(g.get("not_breeding_count") or 0) for g in groups)
        kpis["lactation_0_cows"] = sum(int(g.get("lactation_0") or 0) for g in groups)
        kpis["lactation_1_cows"] = sum(int(g.get("lactation_1") or 0) for g in groups)
        kpis["lactation_2_plus_cows"] = sum(int(g.get("lactation_2_plus") or 0) for g in groups)

        elig_total = kpis["pregnant_cows"] + kpis["inseminated_cows"] + kpis["open_cows"]
        conception_summary = {
            "total_active": total_active,
            "breeding_eligible": elig_total,
            "pregnant": kpis["pregnant_cows"],
            "inseminated": kpis["inseminated_cows"],
            "open": kpis["open_cows"],
            "not_breeding": kpis["not_breeding_cows"],
            "pregnant_pct_eligible": round((kpis["pregnant_cows"] / elig_total) * 100, 1) if elig_total > 0 else 0.0,
            "pregnant_pct_active": round((kpis["pregnant_cows"] / total_active) * 100, 1) if total_active > 0 else 0.0,
        }

        # Last 7 days daily milk + daily ECM series across available farm sources
        cur.execute("""
            SELECT EXISTS (
                SELECT 1 FROM information_schema.tables
                WHERE table_schema = 'public' AND table_name = 'afimilk_lactation_daily'
            ) AS has_lact
        """)
        has_lact = bool((cur.fetchone() or {}).get("has_lact"))

        daily_by_date: dict[str, dict] = {}
        cur.execute("""
            SELECT
                milk_date,
                COUNT(*) FILTER (WHERE milk_kg > 0) AS cows,
                COALESCE(ROUND(SUM(milk_kg) FILTER (WHERE milk_kg > 0), 1), 0) AS total_milk,
                COALESCE(ROUND(AVG(milk_kg) FILTER (WHERE milk_kg > 0), 2), 0) AS avg_milk
            FROM noa_daily_milk
            WHERE milk_date >= (
                SELECT COALESCE(MAX(milk_date), CURRENT_DATE) - INTERVAL '14 days'
                FROM noa_daily_milk
            )
            GROUP BY milk_date
            ORDER BY milk_date DESC
            LIMIT 10
        """)
        for r in cur.fetchall():
            ds = str(r["milk_date"])
            daily_by_date[ds] = {
                "date": ds,
                "label": f"{ds[8:10]}/{ds[5:7]}",
                "cows": int(r["cows"] or 0),
                "total_milk": float(r["total_milk"] or 0),
                "avg_milk": float(r["avg_milk"] or 0),
                "ecm_cows": 0,
                "total_ecm": None,
                "avg_ecm": None,
            }

        cur.execute("""
            WITH latest_slot AS (
                SELECT DISTINCT ON (farm_tag, report_date)
                    farm_tag,
                    report_date,
                    daily_yield,
                    ecm_today
                FROM afimilk_daily_metrics
                WHERE report_date >= (
                    SELECT COALESCE(MAX(report_date), CURRENT_DATE) - INTERVAL '14 days'
                    FROM afimilk_daily_metrics
                )
                ORDER BY farm_tag, report_date, report_at DESC
            )
            SELECT
                report_date,
                COUNT(*) FILTER (WHERE daily_yield > 0) AS milk_cows,
                COALESCE(ROUND(SUM(daily_yield) FILTER (WHERE daily_yield > 0), 1), 0) AS total_milk,
                COALESCE(ROUND(AVG(daily_yield) FILTER (WHERE daily_yield > 0), 2), 0) AS avg_milk,
                COUNT(*) FILTER (WHERE ecm_today > 0) AS ecm_cows,
                ROUND(SUM(ecm_today) FILTER (WHERE ecm_today > 0), 1) AS total_ecm,
                ROUND(AVG(ecm_today) FILTER (WHERE ecm_today > 0), 2) AS avg_ecm
            FROM latest_slot
            GROUP BY report_date
            ORDER BY report_date DESC
            LIMIT 10
        """)
        for r in cur.fetchall():
            ds = str(r["report_date"])
            entry = daily_by_date.setdefault(ds, {
                "date": ds,
                "label": f"{ds[8:10]}/{ds[5:7]}",
                "cows": int(r["milk_cows"] or 0),
                "total_milk": float(r["total_milk"] or 0),
                "avg_milk": float(r["avg_milk"] or 0),
                "ecm_cows": 0,
                "total_ecm": None,
                "avg_ecm": None,
            })
            if entry["cows"] == 0 and int(r["milk_cows"] or 0) > 0:
                entry["cows"] = int(r["milk_cows"] or 0)
                entry["total_milk"] = float(r["total_milk"] or 0)
                entry["avg_milk"] = float(r["avg_milk"] or 0)
            if int(r["ecm_cows"] or 0) > 0:
                entry["ecm_cows"] = int(r["ecm_cows"] or 0)
                entry["total_ecm"] = float(r["total_ecm"]) if r["total_ecm"] is not None else None
                entry["avg_ecm"] = float(r["avg_ecm"]) if r["avg_ecm"] is not None else None

        if has_lact:
            cur.execute("""
                SELECT
                    report_date,
                    COUNT(*) FILTER (WHERE milk_kg > 0) AS milk_cows,
                    ROUND(SUM(milk_kg) FILTER (WHERE milk_kg > 0), 1) AS total_milk,
                    ROUND(AVG(milk_kg) FILTER (WHERE milk_kg > 0), 2) AS avg_milk,
                    COUNT(*) FILTER (WHERE COALESCE(ecm_kg, review_ecm_kg) > 0) AS ecm_cows,
                    ROUND(SUM(COALESCE(ecm_kg, review_ecm_kg)) FILTER (WHERE COALESCE(ecm_kg, review_ecm_kg) > 0), 1) AS total_ecm,
                    ROUND(AVG(COALESCE(ecm_kg, review_ecm_kg)) FILTER (WHERE COALESCE(ecm_kg, review_ecm_kg) > 0), 2) AS avg_ecm
                FROM afimilk_lactation_daily
                WHERE report_date >= (
                    SELECT COALESCE(MAX(report_date), CURRENT_DATE) - INTERVAL '14 days'
                    FROM afimilk_lactation_daily
                )
                GROUP BY report_date
                ORDER BY report_date DESC
                LIMIT 10
            """)
            for r in cur.fetchall():
                ds = str(r["report_date"])
                entry = daily_by_date.setdefault(ds, {
                    "date": ds,
                    "label": f"{ds[8:10]}/{ds[5:7]}",
                    "cows": 0,
                    "total_milk": 0.0,
                    "avg_milk": 0.0,
                    "ecm_cows": 0,
                    "total_ecm": None,
                    "avg_ecm": None,
                })
                if entry["cows"] == 0 and int(r["milk_cows"] or 0) > 0:
                    entry["cows"] = int(r["milk_cows"] or 0)
                    entry["total_milk"] = float(r["total_milk"] or 0)
                    entry["avg_milk"] = float(r["avg_milk"] or 0)
                if entry["ecm_cows"] == 0 and int(r["ecm_cows"] or 0) > 0:
                    entry["ecm_cows"] = int(r["ecm_cows"] or 0)
                    entry["total_ecm"] = float(r["total_ecm"]) if r["total_ecm"] is not None else None
                    entry["avg_ecm"] = float(r["avg_ecm"]) if r["avg_ecm"] is not None else None

        daily_sorted = sorted(
            [v for v in daily_by_date.values() if v["cows"] > 0 or (v["ecm_cows"] or 0) > 0],
            key=lambda x: x["date"],
        )
        if len(daily_sorted) >= 2:
            prev_m = float(daily_sorted[-2].get("total_milk") or 0)
            last_m = float(daily_sorted[-1].get("total_milk") or 0)
            if prev_m > 0 and last_m < prev_m * 0.65:
                daily_sorted.pop()
        daily_milk_series = daily_sorted[-7:]

        from backend.cattleeye_client import farm_has_cattleeye

        return {
            "farm_id": farm_id,
            "has_cattleeye": farm_has_cattleeye(farm_id, cur),
            "kpis": kpis,
            "groups": groups,
            "group_types_summary": group_types_summary,
            "conception_summary": conception_summary,
            "daily_milk_series": daily_milk_series,
        }
    finally:
        conn.close()


@app.get("/api/farms/{farm_id}/daily-tasks")
def get_daily_tasks(farm_id: str, request: Request, days: int = 7):
    require_farm_access(request, farm_id, allow_viewer=True)
    cache_key = (farm_id, days)
    now_m = time.monotonic()
    with _DAILY_TASKS_CACHE_LOCK:
        hit = _DAILY_TASKS_CACHE.get(cache_key)
        if hit and (now_m - hit[0]) < 45.0:
            return hit[1]
    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT
                a.animal_uuid::text AS animal_uuid,
                a.farm_tag,
                cms.current_group,
                cms.herd_status,
                e.event_date::date AS visit_date,
                COALESCE(e.payload->'fields'->>'סוג זימון', '') AS visit_type,
                COALESCE(e.payload->'fields'->>'תאור סיבה', '') AS reason,
                LEFT(COALESCE(e.payload->'fields'->>'תאריך האבחנה', ''), 10) AS diagnosis_date
            FROM events_ledger e
            JOIN animals a ON a.animal_uuid = e.animal_uuid
            LEFT JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
            WHERE e.event_category = 'VET_VISIT'
            ORDER BY e.event_date DESC, a.farm_tag ASC
        """)
        vet_visits = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            SELECT MAX(event_date::date) AS max_dt
            FROM events_ledger
            WHERE event_category = 'DIAG_TREAT'
              AND payload->>'event_type' = 'DIAG_TREAT'
        """)
        max_dt_row = cur.fetchone()
        as_of_date = max_dt_row["max_dt"] if max_dt_row and max_dt_row["max_dt"] else None

        recent_treatments = []
        if as_of_date is not None:
            cur.execute("""
                SELECT
                    a.animal_uuid::text AS animal_uuid,
                    a.farm_tag,
                    COALESCE(cms.current_group, e.payload->'fields'->>'שם קבוצה', '') AS current_group,
                    cms.herd_status,
                    e.event_date::date AS event_date,
                    COALESCE(NULLIF(e.payload->'fields'->>'אבחנה', ''), NULLIF(e.payload->'fields'->>'סיבת זימון', ''), '') AS diagnosis,
                    COALESCE(e.payload->'fields'->>'טיפול', '') AS treatment,
                    COALESCE(e.payload->'fields'->>'תרופה', '') AS medication,
                    COALESCE(e.payload->'fields'->>'סיבת זימון', '') AS reason,
                    COALESCE(e.payload->'fields'->>'רופא', '') AS vet_name
                FROM events_ledger e
                JOIN animals a ON a.animal_uuid = e.animal_uuid
                LEFT JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
                WHERE e.event_category = 'DIAG_TREAT'
                  AND e.payload->>'event_type' = 'DIAG_TREAT'
                  AND e.event_date::date >= (%s::date - (%s || ' days')::interval)::date
                ORDER BY e.event_date DESC, a.farm_tag ASC
            """, (as_of_date, days))
            recent_treatments = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            SELECT
                a.animal_uuid::text AS animal_uuid,
                a.farm_tag,
                cms.current_group,
                cms.herd_status,
                e.event_date::date AS visit_date,
                COALESCE(e.payload->'fields'->>'סיבת זימון', '') AS reason,
                COALESCE(e.payload->'fields'->>'סוג זימון', '') AS visit_type,
                COALESCE(e.payload->'fields'->>'בוצע ביקור', '') AS completed,
                COALESCE(dt.diagnosis, '') AS diagnosis,
                COALESCE(dt.treatment, '') AS treatment,
                COALESCE(dt.medication, '') AS medication,
                COALESCE(dt.vet_name, '') AS vet_name
            FROM events_ledger e
            JOIN animals a ON a.animal_uuid = e.animal_uuid
            LEFT JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
            LEFT JOIN LATERAL (
                SELECT
                    COALESCE(d.payload->'fields'->>'אבחנה', '') AS diagnosis,
                    COALESCE(d.payload->'fields'->>'טיפול', '') AS treatment,
                    COALESCE(d.payload->'fields'->>'תרופה', '') AS medication,
                    COALESCE(d.payload->'fields'->>'רופא', '') AS vet_name
                FROM v_canonical_events d
                WHERE d.animal_uuid = e.animal_uuid
                  AND d.event_category = 'DIAG_TREAT'
                  AND d.event_date::date BETWEEN e.event_date::date AND (e.event_date::date + INTERVAL '1 day')
                ORDER BY
                    (COALESCE(d.payload->'fields'->>'סיבת זימון', '') = COALESCE(e.payload->'fields'->>'סיבת זימון', '')) DESC,
                    d.event_date::date ASC,
                    d.event_date DESC
                LIMIT 1
            ) dt ON TRUE
            WHERE e.event_category = 'VET_VISIT_DETAIL'
              AND e.event_date::date = (
                  SELECT MAX(event_date::date) FROM events_ledger WHERE event_category = 'VET_VISIT_DETAIL'
              )
            ORDER BY a.farm_tag ASC
        """)
        vet_visit_details = [dict(r) for r in cur.fetchall()]

        res_obj = {
            "farm_id": farm_id,
            "window_days": days,
            "as_of_date": as_of_date,
            "vet_visits": vet_visits,
            "vet_visit_details": vet_visit_details,
            "recent_treatments": recent_treatments,
        }
        with _DAILY_TASKS_CACHE_LOCK:
            now_s = time.monotonic()
            _prune_cache_dict(_DAILY_TASKS_CACHE, now_s, max_entries=12, ttl_sec=45.0)
            _DAILY_TASKS_CACHE[cache_key] = (now_s, res_obj)
        return res_obj
    finally:
        conn.close()


@app.get("/api/farms/{farm_id}/animals")
def list_farm_animals(
    farm_id: str,
    request: Request,
    group: str | None = None,
    marked_for_exit: bool | None = None,
    needs_review: bool | None = None,
    milking_only: bool = False,
    recently_treated: bool = False,
    search: str | None = None,
    herd_status: str = "ACTIVE",
):
    require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        where_clauses = []
        params: list = []

        if herd_status and herd_status.upper() != "ALL":
            where_clauses.append("cms.herd_status = %s")
            params.append(herd_status.upper())

        if group:
            where_clauses.append("cms.current_group = %s")
            params.append(group)

        if marked_for_exit is not None:
            where_clauses.append("cms.marked_for_exit = %s")
            params.append(marked_for_exit)

        if needs_review is not None:
            where_clauses.append("cms.needs_review = %s")
            params.append(needs_review)

        if milking_only:
            where_clauses.append("(cms.last_daily_yield > 0 OR cms.weekly_ecm > 0 OR cms.current_group LIKE 'חולבות%%')")

        if recently_treated:
            where_clauses.append("""
                EXISTS (
                    SELECT 1 FROM events_ledger dt
                    WHERE dt.animal_uuid = a.animal_uuid
                      AND dt.event_category = 'DIAG_TREAT'
                      AND dt.payload->>'event_type' = 'DIAG_TREAT'
                      AND dt.event_date::date >= (
                          SELECT COALESCE(MAX(event_date::date), CURRENT_DATE) - INTERVAL '7 days'
                          FROM events_ledger
                          WHERE event_category = 'DIAG_TREAT'
                            AND payload->>'event_type' = 'DIAG_TREAT'
                      )
                )
            """)

        if search and search.strip():
            term = f"%{search.strip()}%"
            where_clauses.append("(a.farm_tag ILIKE %s OR COALESCE(a.gov_id, '') ILIKE %s)")
            params.extend([term, term])

        where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""

        cur.execute(f"""
            WITH latest_snap AS (
                SELECT DISTINCT ON (animal_uuid)
                    animal_uuid,
                    NULLIF(payload->>'lactation', '')::int AS lactation,
                    NULLIF(payload->>'days_in_milk', '')::int AS days_in_milk,
                    NULLIF(payload->>'days_pregnant', '')::int AS days_pregnant,
                    NULLIF(payload->>'days_since_insemination', '')::int AS days_since_insemination,
                    NULLIF(payload->>'last_insemination_no', '')::int AS last_insemination_no,
                    NULLIF(payload->>'avg_daily_milk', '')::numeric AS snap_avg_daily_milk,
                    NULLIF(payload->>'last_scc', '')::numeric AS last_scc,
                    NULLIF(payload->>'age_months', '')::numeric AS age_months
                FROM events_ledger
                WHERE event_category = 'HERD_SNAPSHOT'
                ORDER BY animal_uuid, event_date DESC
            ),
            milk_7d AS (
                SELECT
                    animal_uuid,
                    ROUND(AVG(milk_kg), 1) AS avg_milk_7d
                FROM (
                    SELECT
                        animal_uuid,
                        milk_kg,
                        ROW_NUMBER() OVER (PARTITION BY animal_uuid ORDER BY milk_date DESC) AS rn
                    FROM noa_daily_milk
                    WHERE milk_kg > 0
                ) t
                WHERE rn <= 7
                GROUP BY animal_uuid
            ),
            latest_rev AS (
                SELECT DISTINCT ON (animal_uuid)
                    animal_uuid,
                    scc AS review_scc
                FROM noa_milk_reviews
                WHERE scc IS NOT NULL
                ORDER BY animal_uuid, review_date DESC
            ),
            recent_diag AS (
                SELECT
                    animal_uuid,
                    COUNT(*) AS treatment_count_7d,
                    MAX(event_date::date) AS last_treatment_date
                FROM events_ledger
                WHERE event_category = 'DIAG_TREAT'
                  AND payload->>'event_type' = 'DIAG_TREAT'
                  AND event_date::date >= (
                      SELECT COALESCE(MAX(event_date::date), CURRENT_DATE) - INTERVAL '7 days'
                      FROM events_ledger
                      WHERE event_category = 'DIAG_TREAT'
                        AND payload->>'event_type' = 'DIAG_TREAT'
                  )
                GROUP BY animal_uuid
            )
            SELECT
                a.animal_uuid::text AS animal_uuid,
                a.farm_tag,
                a.gov_id,
                a.sex,
                a.birth_date,
                CASE
                    WHEN a.birth_date IS NOT NULL THEN (CURRENT_DATE - a.birth_date)::int
                    WHEN ls.age_months IS NOT NULL THEN ROUND(ls.age_months * 30.4375)::int
                    ELSE NULL
                END AS age_days,
                cms.herd_status,
                cms.current_group,
                cms.last_milk_date,
                cms.last_daily_yield,
                CASE
                    WHEN COALESCE(ls.snap_avg_daily_milk, 0) > 0 THEN ROUND(ls.snap_avg_daily_milk, 1)
                    WHEN COALESCE(cms.last_daily_yield, 0) > 0 AND COALESCE(m7.avg_milk_7d, 0) > 0 THEN m7.avg_milk_7d
                    ELSE NULL
                END AS weekly_avg_milk,
                CASE
                    WHEN COALESCE(cms.weekly_ecm, 0) > 0 THEN ROUND(cms.weekly_ecm, 1)
                    ELSE NULL
                END AS weekly_ecm,
                cms.marked_for_exit,
                cms.needs_review,
                cms.review_reason,
                ls.lactation,
                ls.days_in_milk,
                ls.days_pregnant,
                ls.days_since_insemination,
                ls.last_insemination_no,
                COALESCE(NULLIF(ls.last_scc, 0)::int, lr.review_scc) AS last_scc,
                ls.age_months,
                COALESCE(rd.treatment_count_7d, 0) AS treatment_count_7d,
                rd.last_treatment_date
            FROM animals a
            JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
            LEFT JOIN latest_snap ls ON ls.animal_uuid = a.animal_uuid
            LEFT JOIN milk_7d m7 ON m7.animal_uuid = a.animal_uuid
            LEFT JOIN latest_rev lr ON lr.animal_uuid = a.animal_uuid
            LEFT JOIN recent_diag rd ON rd.animal_uuid = a.animal_uuid
            {where_sql}
            ORDER BY
                CASE WHEN a.farm_tag ~ '^\\d+$' THEN a.farm_tag::bigint ELSE 999999999 END ASC,
                a.farm_tag ASC
        """, params)
        animals = [dict(r) for r in cur.fetchall()]
        return {"farm_id": farm_id, "count": len(animals), "animals": animals}
    finally:
        conn.close()


def _estimate_fat_prot_for_day(
    milk_dt,
    lac: int | None,
    reviews_asc: list[dict],
    reviews_by_lac: dict[int | None, list[dict]],
) -> tuple[float | None, float | None, str | None]:
    """Interpolate/extrapolate Fat% and Protein% for a NOA-only day from the cow's DHI milk reviews."""
    pool = [r for r in reviews_by_lac.get(lac, []) if r.get("fat_pct") is not None and r.get("protein_pct") is not None]
    same_lac = bool(pool)
    if not pool:
        pool = [r for r in reviews_asc if r.get("fat_pct") is not None and r.get("protein_pct") is not None]
    if not pool:
        return None, None, None

    prev_r = None
    next_r = None
    for r in pool:
        rd = r["review_date"]
        if rd == milk_dt:
            return float(r["fat_pct"]), float(r["protein_pct"]), "ביקורת חלב"
        if rd < milk_dt:
            prev_r = r
        elif next_r is None and rd > milk_dt:
            next_r = r
            break

    suffix = "" if same_lac else " (מתחלובה סמוכה)"
    if prev_r is not None and next_r is not None:
        span = (next_r["review_date"] - prev_r["review_date"]).days
        frac = ((milk_dt - prev_r["review_date"]).days / span) if span > 0 else 0.0
        fat = float(prev_r["fat_pct"]) + frac * (float(next_r["fat_pct"]) - float(prev_r["fat_pct"]))
        prot = float(prev_r["protein_pct"]) + frac * (float(next_r["protein_pct"]) - float(prev_r["protein_pct"]))
        return fat, prot, f"אינטרפולציה מביקורות חלב{suffix}"
    anchor = prev_r if prev_r is not None else next_r
    direction = "מביקורת קודמת" if prev_r is not None else "מביקורת עוקבת"
    return float(anchor["fat_pct"]), float(anchor["protein_pct"]), f"אקסטרפולציה {direction}{suffix}"


def _enrich_milk_history_and_lactations(
    milk_rows: list[dict],
    reviews: list[dict],
) -> list[dict]:
    """Fill missing daily ECM via DHI extrapolation and compute per-lactation Milk+ECM+Fat+Protein summary."""
    rev_by_date = {r["review_date"]: r for r in reviews if r.get("review_date") is not None}
    rev_asc = sorted(
        [r for r in reviews if r.get("review_date") is not None],
        key=lambda x: x["review_date"],
    )
    rev_by_lac: dict[int | None, list[dict]] = {}
    for r in rev_asc:
        rev_by_lac.setdefault(r.get("lactation"), []).append(r)

    for row in milk_rows:
        dt = row.get("milk_date")
        rev = rev_by_date.get(dt)
        if rev:
            if row.get("scc") is None and rev.get("scc") is not None:
                row["scc"] = rev["scc"]
            if row.get("lactose_pct") is None and rev.get("lactose_pct") is not None:
                row["lactose_pct"] = float(rev["lactose_pct"])
            if row.get("fat_pct") is None and rev.get("fat_pct") is not None:
                row["fat_pct"] = float(rev["fat_pct"])
            if row.get("protein_pct") is None and rev.get("protein_pct") is not None:
                row["protein_pct"] = float(rev["protein_pct"])

        if row.get("ecm_kg") is not None:
            row["ecm_is_extrapolated"] = False
            row["ecm_source"] = "ICBA/AfiFarm"
            continue

        if rev and rev.get("ecm_kg") is not None:
            row["ecm_kg"] = round(float(rev["ecm_kg"]), 2)
            row["ecm_is_extrapolated"] = False
            row["ecm_source"] = "ביקורת חלב"
            continue

        mkg = float(row["milk_kg"]) if row.get("milk_kg") is not None else 0.0
        if mkg > 0 and dt is not None and rev_asc:
            fat_est, prot_est, src = _estimate_fat_prot_for_day(dt, row.get("lactation"), rev_asc, rev_by_lac)
            if fat_est is not None and prot_est is not None:
                row["ecm_kg"] = round(mkg * (0.327 + 0.1295 * fat_est + 0.0765 * prot_est), 2)
                row["ecm_is_extrapolated"] = True
                row["ecm_source"] = f"{src} ({fat_est:.2f}% / {prot_est:.2f}%)"
                continue

        row["ecm_is_extrapolated"] = False
        row["ecm_source"] = None

    by_lac_rows: dict[int | None, list[dict]] = {}
    for row in milk_rows:
        by_lac_rows.setdefault(row.get("lactation"), []).append(row)

    summary: list[dict] = []
    for lac in sorted(by_lac_rows.keys(), key=lambda x: (x is not None, x or -1), reverse=True):
        grp = by_lac_rows[lac]
        dates = [r["milk_date"] for r in grp if r.get("milk_date") is not None]
        dims = [int(r["days_in_milk"]) for r in grp if r.get("days_in_milk") is not None]
        milks = [float(r["milk_kg"]) for r in grp if r.get("milk_kg") is not None and float(r["milk_kg"]) > 0]
        ecms = [float(r["ecm_kg"]) for r in grp if r.get("ecm_kg") is not None and float(r["ecm_kg"]) > 0]
        extrap_cnt = sum(1 for r in grp if r.get("ecm_is_extrapolated"))
        fats = [float(r["fat_pct"]) for r in grp if r.get("fat_pct") is not None and float(r["fat_pct"]) > 0]
        prots = [float(r["protein_pct"]) for r in grp if r.get("protein_pct") is not None and float(r["protein_pct"]) > 0]
        lac_revs = rev_by_lac.get(lac, [])
        if not fats:
            fats = [float(r["fat_pct"]) for r in lac_revs if r.get("fat_pct") is not None]
        if not prots:
            prots = [float(r["protein_pct"]) for r in lac_revs if r.get("protein_pct") is not None]
        sccs = [int(r["scc"]) for r in lac_revs if r.get("scc") is not None]

        summary.append({
            "lactation": lac,
            "days_recorded": len(grp),
            "from_date": min(dates) if dates else None,
            "to_date": max(dates) if dates else None,
            "max_dim": max(dims) if dims else None,
            "avg_milk": round(sum(milks) / len(milks), 1) if milks else None,
            "peak_milk": round(max(milks), 1) if milks else None,
            "total_milk": round(sum(milks), 0) if milks else 0,
            "ecm_days_recorded": len(ecms),
            "ecm_extrapolated_days": extrap_cnt,
            "avg_ecm": round(sum(ecms) / len(ecms), 1) if ecms else None,
            "peak_ecm": round(max(ecms), 1) if ecms else None,
            "total_ecm": round(sum(ecms), 0) if ecms else None,
            "avg_fat_pct": round(sum(fats) / len(fats), 2) if fats else None,
            "avg_protein_pct": round(sum(prots) / len(prots), 2) if prots else None,
            "avg_scc": round(sum(sccs) / len(sccs)) if sccs else None,
            "milk_reviews_count": len(lac_revs),
        })
    return summary


def _classify_cow_event_groups(category: str | None, payload: dict | None) -> list[str]:
    """Assign an event to one or both clinical/management groups: 'health' and/or 'gynecology'."""
    cat = (category or "").upper()
    p = payload or {}
    f = p.get("fields") if isinstance(p.get("fields"), dict) else p
    subtype = str(p.get("event_type") or "")
    parts = [subtype]
    if isinstance(f, dict):
        for k in ("אבחנה", "סיבת זימון", "סוג זימון", "טיפול", "תרופה", "תאור הארוע", "סוג ארוע"):
            v = f.get(k)
            if v:
                parts.append(str(v))
    blob = " ".join(parts)

    both_tokens = (
        "המלט", "הפל", "וולד", "דלקת רחם", "רחם", "שליה", "שלייה",
        "צניחת", "מוגלה", "עצירת", "ניתוח קיסרי",
    )
    if cat in ("CALVING", "ABORTION") or any(tok in blob for tok in both_tokens):
        return ["health", "gynecology"]

    gyno_tokens = (
        "הריון", "הזרע", "דריש", "דורשת", "זקיק", "ג.צ", "גוף צהוב",
        "שחל", "ציסטה", "ב.א. מין", "ב.ה.", "סנכרון", "פדומטר", "גינקול",
        "ייחום", "אין פעילות", "לא דורשת", "מין תקינה", "הפסקת הזרעה",
    )
    is_gyno = cat in ("INSEM", "INSEMINATION", "PREG_CHECK") or (
        cat == "NOA_EVENT" and subtype in ("דרישות", "הפסקת הזרעה")
    ) or any(tok in blob for tok in gyno_tokens)

    has_drug_or_tx = isinstance(f, dict) and bool(
        (str(f.get("תרופה") or "").strip() not in ("", "כללי", "ללא"))
        or (str(f.get("טיפול") or "").strip() not in ("", "בדיקת הריון", "כללי", "ללא"))
    )
    health_tokens = (
        "עטין", "ד.עטין", "צליעה", "טילוף", "טלוף", "טלף", "קטוזיס", "עיכול",
        "חיסון", "קדחת", "נשימה", "פציעה", "בריאות", "תרופה:", "שחין", "טמפרטורה",
        "יבוש", "מצב גופני", "מדידות", "מעבר קבוצות", "מצוקה", "דרמט", "כיב", "למניט",
    )
    is_health = cat in ("AFIMILK_DISTRESS", "DRY_OFF", "EXIT") or has_drug_or_tx or any(tok in blob for tok in health_tokens)

    groups: list[str] = []
    if is_health or (not is_gyno):
        groups.append("health")
    if is_gyno:
        groups.append("gynecology")
    return groups or ["health"]


_ANIMAL_CARD_CACHE: dict[tuple[str, str], tuple[float, dict]] = {}
_ANIMAL_CARD_LOCK = threading.Lock()


class BatchAnimalCardsBody(BaseModel):
    cow_tags: list[str] = []


def _build_animal_card_data(cur, farm_id: str, farm_tag: str, light: bool = False) -> dict | None:
    """Build or serve cached cow card payload for a single animal using an open cursor."""
    tag = str(farm_tag or "").strip()
    if not tag:
        return None
    ck_full = (farm_id, tag)
    ck = (farm_id, f"{tag}:light") if light else ck_full
    now_m = time.monotonic()
    with _ANIMAL_CARD_LOCK:
        hit = _ANIMAL_CARD_CACHE.get(ck_full)
        if hit and (now_m - hit[0]) < 120.0:
            return {**hit[1], "genetics_mating": None} if light else hit[1]
        if light:
            lhit = _ANIMAL_CARD_CACHE.get(ck)
            if lhit and (now_m - lhit[0]) < 120.0:
                return lhit[1]
    cur.execute("""
            SELECT
                a.animal_uuid::text AS animal_uuid,
                a.gov_id,
                a.farm_tag,
                a.rfid_chip,
                a.dam_gov_id,
                a.birth_date,
                a.sex,
                a.breed,
                a.genetic_ecm_bv,
                cms.herd_status,
                cms.current_group,
                cms.last_milk_date,
                cms.last_daily_yield,
                cms.weekly_ecm,
                cms.last_milk_source,
                cms.marked_for_exit,
                cms.needs_review,
                cms.review_reason,
                cms.updated_at
            FROM animals a
            JOIN cattle_master_state cms ON a.animal_uuid = cms.animal_uuid
            WHERE a.farm_tag = %s
            ORDER BY (cms.herd_status = 'ACTIVE') DESC, a.updated_at DESC
            LIMIT 1
        """, (tag,))
    cow = cur.fetchone()
    if not cow:
        return None

    if True:

        cow_dict = dict(cow)
        cur.execute("""
            SELECT payload, event_date::date AS snap_date
            FROM events_ledger
            WHERE animal_uuid = %s::uuid AND event_category = 'HERD_SNAPSHOT'
            ORDER BY event_date DESC
            LIMIT 1
        """, (cow_dict["animal_uuid"],))
        snap = cur.fetchone()
        cow_dict["snapshot"] = snap["payload"] if snap else {}
        last_snap_date = snap["snap_date"] if snap else None

        if not cow_dict.get("birth_date"):
            cur.execute("""
                SELECT e.event_date::date AS calv_dt, a_dam.gov_id AS dam_gov_id
                FROM events_ledger e
                JOIN animals a_dam ON a_dam.animal_uuid = e.animal_uuid
                WHERE e.event_category = 'CALVING'
                  AND (e.payload->'fields'->>'זיהוי ולד1' = %s OR e.payload->'fields'->>'זיהוי ולד 2' = %s)
                ORDER BY e.event_date DESC LIMIT 1
            """, (tag, tag))
            cb = cur.fetchone()
            if cb and cb.get("calv_dt"):
                cow_dict["birth_date"] = cb["calv_dt"]
                if not cow_dict.get("dam_gov_id") and cb.get("dam_gov_id"):
                    cow_dict["dam_gov_id"] = cb["dam_gov_id"]
            else:
                cur.execute("""
                    SELECT event_date::date AS exit_dt, payload->'fields'->>'גיל יציאה בימים' AS exit_days
                    FROM events_ledger
                    WHERE animal_uuid = %s::uuid AND event_category = 'EXIT'
                    ORDER BY event_date DESC LIMIT 1
                """, (cow_dict["animal_uuid"],))
                exr = cur.fetchone()
                if exr and exr.get("exit_dt") and str(exr.get("exit_days") or "").strip().isdigit():
                    cow_dict["birth_date"] = exr["exit_dt"] - timedelta(days=int(str(exr["exit_days"]).strip()))
                elif cow_dict["snapshot"].get("age_months") is not None and last_snap_date:
                    try:
                        age_d = round(float(cow_dict["snapshot"]["age_months"]) * 30.4375)
                        if age_d > 0:
                            cow_dict["birth_date"] = last_snap_date - timedelta(days=age_d)
                    except Exception:
                        pass

        cur.execute("""
            SELECT
                event_id::text AS event_id,
                event_category,
                event_date::date AS date,
                source_system,
                numeric_value,
                payload
            FROM v_canonical_events
            WHERE animal_uuid = %s::uuid
              AND event_category NOT IN ('MILKING', 'HERD_SNAPSHOT', 'HERD_ALL_SNAPSHOT')
            ORDER BY event_date DESC
            LIMIT 300
        """, (cow_dict["animal_uuid"],))
        raw_ev_rows = [dict(r) for r in cur.fetchall()]
        history = []
        seen_ev_sigs: set[tuple] = set()
        for d in raw_ev_rows[:120]:
            p = d.get("payload") or {}
            f = p.get("fields") if isinstance(p.get("fields"), dict) else p
            clean_f = tuple(sorted((str(k), str(v)) for k, v in (f or {}).items() if k not in ("#", "סמן")))
            sig = (str(d.get("date")), d.get("event_category"), str(p.get("event_type") or ""), clean_f)
            if sig in seen_ev_sigs:
                continue
            seen_ev_sigs.add(sig)
            d["event_groups"] = _classify_cow_event_groups(d.get("event_category"), p)
            history.append(d)

        # Merge/dedup same-date INSEM rows where one export omitted bull details and enrich with bull name & expected embryo ECM
        insem_events = [ev for ev in history if ev.get("event_category") in ("INSEM", "INSEMINATION")]
        if insem_events:
            # Drop blank-bull INSEM duplicates on the same date + insem_no when a richer INSEM row exists
            rich_insem_keys: set[tuple] = set()
            for ev in insem_events:
                f = (ev.get("payload") or {}).get("fields") or ev.get("payload") or {}
                b_name = str(f.get("שם פר") or "").strip()
                b_id = str(f.get("מספר פר") or "").strip()
                insem_no = str(f.get("מס הזר") or "").strip()
                if b_name or b_id:
                    rich_insem_keys.add((str(ev.get("date")), insem_no))
                    rich_insem_keys.add((str(ev.get("date")), "*"))

            filtered_history = []
            for ev in history:
                if ev.get("event_category") in ("INSEM", "INSEMINATION"):
                    f = (ev.get("payload") or {}).get("fields") or ev.get("payload") or {}
                    b_name = str(f.get("שם פר") or "").strip()
                    b_id = str(f.get("מספר פר") or "").strip()
                    insem_no = str(f.get("מס הזר") or "").strip()
                    dt_str = str(ev.get("date"))
                    if not (b_name or b_id) and ((dt_str, insem_no) in rich_insem_keys or (dt_str, "*") in rich_insem_keys):
                        continue
                filtered_history.append(ev)
            history = filtered_history

            bull_ids = {
                str(((ev.get("payload") or {}).get("fields") or ev.get("payload") or {}).get("מספר פר") or "").strip()
                for ev in history
                if ev.get("event_category") in ("INSEM", "INSEMINATION")
            }
            bull_ids.discard("")
            merit_map: dict[str, dict] = {}
            ref_bull_map: dict[str, dict] = {}
            if bull_ids:
                cur.execute(
                    """
                    SELECT bull_id, bull_name, breed, ecm_bv, ecm_pd20, source_name, proof_date
                    FROM bull_genetic_merits
                    WHERE bull_id = ANY(%s)
                    """,
                    (list(bull_ids),),
                )
                for bm in cur.fetchall():
                    merit_map[str(bm["bull_id"]).strip()] = dict(bm)
                cur.execute(
                    """
                    SELECT
                        COALESCE(row_data->>'זיהוי פר', '') AS bull_id,
                        row_data->>'שם פר' AS bull_name,
                        row_data->>'גזע הפר' AS breed
                    FROM farm_reference_rows
                    WHERE table_key = 'bulls' AND COALESCE(row_data->>'זיהוי פר', '') = ANY(%s)
                    """,
                    (list(bull_ids),),
                )
                for rb in cur.fetchall():
                    ref_bull_map[str(rb["bull_id"]).strip()] = dict(rb)

            dam_bv = float(cow_dict["genetic_ecm_bv"]) if cow_dict.get("genetic_ecm_bv") is not None else None
            beef_breeds = ("בלגי", "שרולה", "לימוזין", "אנגוס", "ווגיו", "סימנטל", "בשר")
            for ev in history:
                if ev.get("event_category") not in ("INSEM", "INSEMINATION"):
                    continue
                p = ev.get("payload") or {}
                f = p.get("fields") if isinstance(p.get("fields"), dict) else p
                b_id = str(f.get("מספר פר") or "").strip()
                bm = merit_map.get(b_id) or {}
                rb = ref_bull_map.get(b_id) or {}
                b_name = str(f.get("שם פר") or "").strip() or str(bm.get("bull_name") or "").strip() or str(rb.get("bull_name") or "").strip()
                breed = str(f.get("גזע") or "").strip() or str(bm.get("breed") or "").strip() or str(rb.get("breed") or "").strip()
                bull_ecm = float(bm["ecm_bv"]) if bm.get("ecm_bv") is not None else None
                is_beef = any(bk in breed for bk in beef_breeds)
                expected_ecm = None
                sire_half = None
                if is_beef:
                    embryo_label = f"פר בשר ({breed or 'בשר'}) — ללא חמ\"מ חלב"
                elif bull_ecm is not None and dam_bv is not None:
                    expected_ecm = round((dam_bv + bull_ecm) / 2.0, 1)
                    embryo_label = f"{expected_ecm:.0f} ק\"ג (ממוצע אם {dam_bv:.0f} + פר {bull_ecm:.0f})"
                elif bull_ecm is not None:
                    sire_half = round(bull_ecm / 2.0, 1)
                    embryo_label = f"+{sire_half:.0f} ק\"ג תרומת פר (מדד פר {bull_ecm:.0f} · חסר אומדן הורשה לפרה)"
                else:
                    embryo_label = "מדד פר טרם נטען מלוח פרים"

                ev["insem_meta"] = {
                    "bull_id": b_id or None,
                    "bull_name": b_name or None,
                    "breed": breed or None,
                    "bull_ecm_bv": bull_ecm,
                    "bull_ecm_source": bm.get("source_name"),
                    "dam_genetic_ecm_bv": dam_bv,
                    "expected_embryo_ecm": expected_ecm,
                    "sire_ecm_contribution": sire_half,
                    "is_beef_bull": is_beef,
                    "embryo_ecm_label": embryo_label,
                }

        # Link VET_VISIT / VET_VISIT_DETAIL events with matching DIAG_TREAT outcomes (diagnosis & treatment)
        diag_events = [ev for ev in history if ev.get("event_category") == "DIAG_TREAT"]
        for ev in history:
            if ev.get("event_category") not in ("VET_VISIT", "VET_VISIT_DETAIL"):
                continue
            p = ev.get("payload") or {}
            f = p.get("fields") if isinstance(p.get("fields"), dict) else p
            v_dt = ev.get("date")
            reason = str(f.get("סיבת זימון") or f.get("תאור סיבה") or "").strip()
            visit_type = str(f.get("סוג זימון") or "").strip()
            completed = str(f.get("בוצע ביקור") or "").strip()
            diag_ref = str(f.get("תאריך האבחנה") or "").strip()[:10]
            matched_results = []
            if v_dt is not None:
                cands = []
                for dt_ev in diag_events:
                    d_dt = dt_ev.get("date")
                    if d_dt is None:
                        continue
                    diff = (d_dt - v_dt).days
                    if 0 <= diff <= 1:
                        df = ((dt_ev.get("payload") or {}).get("fields") or dt_ev.get("payload") or {})
                        d_reason = str(df.get("סיבת זימון") or "").strip()
                        same_reason = bool(reason and d_reason and reason == d_reason)
                        cands.append((0 if same_reason else 1, diff, df, d_dt))
                cands.sort(key=lambda x: (x[0], x[1]))
                if cands:
                    best_same = cands[0][0]
                    for rank, _, df, d_dt in cands:
                        if rank != best_same:
                            break
                        matched_results.append({
                            "date": str(d_dt),
                            "diagnosis": str(df.get("אבחנה") or "").strip(),
                            "treatment": str(df.get("טיפול") or "").strip(),
                            "medication": str(df.get("תרופה") or "").strip(),
                            "vet_name": str(df.get("רופא") or "").strip(),
                            "notes": str(df.get("הערות") or "").strip(),
                        })
            ev["vet_meta"] = {
                "visit_type": visit_type,
                "reason": reason,
                "completed": completed,
                "diagnosis_date_ref": diag_ref or None,
                "results": matched_results,
            }

        if farm_id not in _LACT_SCHEMA_READY_FARMS:
            try:
                ensure_afimilk_lactation_schema(cur.connection)
                _LACT_SCHEMA_READY_FARMS.add(farm_id)
            except Exception:
                cur.connection.rollback()

        cur.execute("""
            SELECT
                report_at,
                report_date,
                report_slot,
                daily_yield,
                total_milk_yield,
                ecm_today,
                ecm_lactation,
                daily_fat,
                daily_protein,
                peak_milk_yield,
                persistency_pct,
                rumination_minutes,
                eating_minutes,
                iof_21_49,
                iof_21_70,
                dry_quarter
            FROM afimilk_daily_metrics
            WHERE animal_uuid = %s::uuid
            ORDER BY report_at DESC
            LIMIT 10
        """, (cow_dict["animal_uuid"],))
        afimilk_metrics = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            WITH hist AS (
                SELECT report_date, daily_rumination_min, daily_eating_min,
                       rumin_deviation_pct, eating_deviation_pct, source_name
                FROM afimilk_rumination_history
                WHERE animal_uuid = %s::uuid
                ORDER BY report_date DESC
                LIMIT 400
            ),
            daily_fallback AS (
                SELECT report_date,
                       MAX(rumination_minutes) AS daily_rumination_min,
                       MAX(eating_minutes) AS daily_eating_min,
                       NULL::numeric AS rumin_deviation_pct,
                       NULL::numeric AS eating_deviation_pct,
                       'Afimilk יומי'::text AS source_name
                FROM afimilk_daily_metrics
                WHERE animal_uuid = %s::uuid
                  AND (rumination_minutes IS NOT NULL OR eating_minutes IS NOT NULL)
                GROUP BY report_date
            )
            SELECT * FROM hist
            UNION ALL
            SELECT d.* FROM daily_fallback d
            WHERE NOT EXISTS (SELECT 1 FROM hist h WHERE h.report_date = d.report_date)
            ORDER BY report_date DESC
            LIMIT 420
        """, (cow_dict["animal_uuid"], cow_dict["animal_uuid"]))
        rumination_history = [dict(r) for r in cur.fetchall()]

        heat_graph_hourly = []
        try:
            cur.execute("""
                SELECT 1 FROM information_schema.tables
                WHERE table_schema = 'public' AND table_name = 'afimilk_heat_graph_hourly'
            """)
            if cur.fetchone():
                cur.execute("""
                    SELECT hour_ts, hour_index, heat_index, rumination_dev, eating_dev
                    FROM afimilk_heat_graph_hourly
                    WHERE animal_uuid = %s::uuid OR farm_tag = %s
                    ORDER BY hour_ts DESC
                    LIMIT 75
                """, (cow_dict["animal_uuid"], str(cow_dict.get("farm_tag") or farm_tag)))
                heat_graph_hourly = [
                    {
                        "hour_ts": r["hour_ts"].strftime("%Y-%m-%d %H:%M") if r.get("hour_ts") else None,
                        "hour_index": r.get("hour_index"),
                        "heat_index": r.get("heat_index"),
                        "rumination_dev": float(r["rumination_dev"]) if r.get("rumination_dev") is not None else None,
                        "eating_dev": float(r["eating_dev"]) if r.get("eating_dev") is not None else None,
                    }
                    for r in reversed(cur.fetchall())
                ]
        except Exception:
            cur.connection.rollback()

        cur.execute("""
            WITH icba_daily AS (
                SELECT
                    event_date::date AS event_day,
                    MAX(NULLIF(payload->>'milk_kg', '')::numeric) AS icba_milk,
                    MAX(NULLIF(payload->>'daily_ecm', '')::numeric) AS icba_ecm,
                    MAX(NULLIF(payload->>'fat_pct', '')::numeric) AS fat_pct,
                    MAX(NULLIF(payload->>'protein_pct', '')::numeric) AS protein_pct
                FROM events_ledger
                WHERE animal_uuid = %s::uuid AND event_category = 'MILKING'
                GROUP BY event_date::date
            ),
            afi_daily AS (
                SELECT
                    report_date,
                    MAX(ecm_today) FILTER (WHERE ecm_today IS NOT NULL AND ecm_today > 0) AS afi_ecm
                FROM afimilk_daily_metrics
                WHERE animal_uuid = %s::uuid
                GROUP BY report_date
            ),
            lact_daily AS (
                SELECT
                    report_date,
                    MAX(days_in_milk) AS lact_dim,
                    MAX(milk_kg) AS lact_milk,
                    MAX(COALESCE(ecm_kg, review_ecm_kg)) AS lact_ecm,
                    MAX(scm_kg) AS lact_scm,
                    MAX(fat_pct) AS lact_fat_pct,
                    MAX(protein_pct) AS lact_prot_pct,
                    MAX(lactose_pct) AS lact_lactose_pct,
                    MAX(fpr) AS lact_fpr,
                    MAX(conductivity) AS conductivity,
                    MAX(activity_index) AS activity_index,
                    MAX(blood_pct) AS blood_pct,
                    MAX(body_weight_kg) AS body_weight_kg,
                    MAX(milking_duration_min) AS milking_duration_min,
                    MAX(feed_intake_fe) AS feed_intake_fe
                FROM afimilk_lactation_daily
                WHERE animal_uuid = %s::uuid
                GROUP BY report_date
            ),
            ndm_recent AS (
                SELECT milk_date, lactation, days_in_milk, group_name, milk_kg, milkings_count
                FROM noa_daily_milk
                WHERE animal_uuid = %s::uuid
                ORDER BY milk_date DESC
                LIMIT 2000
            ),
            latest_lac AS (
                SELECT lactation, group_name
                FROM noa_daily_milk
                WHERE animal_uuid = %s::uuid
                ORDER BY milk_date DESC
                LIMIT 1
            )
            SELECT
                COALESCE(ndm.milk_date, ic.event_day, ld.report_date) AS milk_date,
                COALESCE(ndm.lactation, ll.lactation) AS lactation,
                COALESCE(ndm.days_in_milk, ld.lact_dim) AS days_in_milk,
                COALESCE(ndm.group_name, ll.group_name) AS group_name,
                COALESCE(ndm.milk_kg, ic.icba_milk, ld.lact_milk) AS milk_kg,
                COALESCE(ic.icba_ecm, af.afi_ecm, ld.lact_ecm) AS ecm_kg,
                ld.lact_scm AS scm_kg,
                COALESCE(ic.fat_pct, ld.lact_fat_pct) AS fat_pct,
                COALESCE(ic.protein_pct, ld.lact_prot_pct) AS protein_pct,
                ld.lact_lactose_pct AS lactose_pct,
                ld.lact_fpr AS fpr,
                ld.conductivity,
                ld.activity_index,
                ld.blood_pct,
                ld.body_weight_kg,
                ld.milking_duration_min,
                ld.feed_intake_fe,
                ndm.milkings_count
            FROM ndm_recent ndm
            FULL OUTER JOIN icba_daily ic ON ic.event_day = ndm.milk_date
            FULL OUTER JOIN lact_daily ld ON ld.report_date = COALESCE(ndm.milk_date, ic.event_day)
            LEFT JOIN afi_daily af ON af.report_date = COALESCE(ndm.milk_date, ic.event_day, ld.report_date)
            LEFT JOIN latest_lac ll ON TRUE
            ORDER BY 1 DESC
            LIMIT 2000
        """, (cow_dict["animal_uuid"], cow_dict["animal_uuid"], cow_dict["animal_uuid"], cow_dict["animal_uuid"], cow_dict["animal_uuid"]))
        noa_milk_history = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            SELECT review_date, lactation, days_in_milk, group_name,
                   milk_kg, fat_pct, protein_pct, lactose_pct, scc,
                   ecm_kg, ecm_change_pct, gyn_status
            FROM noa_milk_reviews
            WHERE animal_uuid = %s::uuid
            ORDER BY review_date DESC
        """, (cow_dict["animal_uuid"],))
        milk_reviews = [dict(r) for r in cur.fetchall()]

        lactation_milk_summary = _enrich_milk_history_and_lactations(noa_milk_history, milk_reviews)

        ev_by_date: dict[tuple[str, str], dict] = {}
        ev_meta = {
            "CALVING": ("המ", "#b3261e", "המלטה"),
            "INSEM": ("הז", "#1d4ed8", "הזרעה"),
            "PREG_CHECK": ("הר", "#2563EB", "בדיקת הריון"),
            "DIAG_TREAT": ("ט", "#d97706", "אבחנה וטיפול"),
            "DRY_OFF": ("יב", "#64748b", "ייבוש"),
            "ABORTION": ("הפ", "#991b1b", "הפלה"),
            "EXIT": ("יצ", "#475569", "יציאה"),
            "AFIMILK_DISTRESS": ("מצ", "#dc2626", "מצוקה"),
            "VET_VISIT": ("רו", "#1B365D", "זימון רופא"),
            "NOA_EVENT": ("א", "#7c3aed", "אירוע נעה"),
        }
        vet_bcs_by_date: dict[str, float] = {}
        for row in raw_ev_rows:
            cat = row["event_category"] or "NOA_EVENT"
            p = row["payload"] or {}
            f = p.get("fields") or p
            raw_bcs = (f.get("מצב גופני") if isinstance(f, dict) else None) or (p.get("מצב גופני") if isinstance(p, dict) else None)
            if raw_bcs is not None and row.get("date"):
                try:
                    bval = float(str(raw_bcs).strip().replace(",", "."))
                    if 1.0 <= bval <= 5.0:
                        vet_bcs_by_date[str(row["date"])] = round(bval, 2)
                except Exception:
                    pass
            if cat == "VET_VISIT_DETAIL":
                continue
            dt_str = str(row["date"])
            subtype = p.get("event_type") or cat
            code, color, default_lbl = ev_meta.get(cat, ("א", "#475569", cat))
            parts = []
            for k in ("אבחנה", "טיפול", "תרופה", "תאור הארוע", "סיבת זימון", "שם קבוצה", "מספר עגל"):
                val = f.get(k) if isinstance(f, dict) else None
                if val and str(val).strip():
                    parts.append(f"{k}: {str(val).strip()}")
            label = subtype if cat == "NOA_EVENT" and subtype else default_lbl
            detail = f"{label}" + (f" ({', '.join(parts[:3])})" if parts else "")
            bucket = ev_by_date.setdefault((dt_str, cat), {
                "date": dt_str,
                "category": cat,
                "code": code,
                "color": color,
                "label": label,
                "details": [],
            })
            if detail not in bucket["details"]:
                bucket["details"].append(detail)
        chart_events = [
            {
                "date": v["date"],
                "category": v["category"],
                "code": v["code"],
                "color": v["color"],
                "label": v["label"],
                "summary": " | ".join(v["details"][:5]),
                "count": len(v["details"]),
            }
            for v in sorted(ev_by_date.values(), key=lambda x: (x["date"], x["category"]))
        ]

        # Current-lactation KPIs (Afimilk-style summary box above lactation/milk graph)
        snap = cow_dict.get("snapshot") or {}
        try:
            cur_lac_num = int(str(snap.get("lactation")).strip()) if snap.get("lactation") is not None and str(snap.get("lactation")).strip().isdigit() else (lactation_milk_summary[0].get("lactation") if lactation_milk_summary else None)
        except Exception:
            cur_lac_num = None
        kpi_row = {}
        try:
            cur.execute("""
                WITH cur_calv AS (
                    SELECT MAX(event_date::date) AS dt
                    FROM events_ledger
                    WHERE animal_uuid = %s::uuid AND event_category = 'CALVING'
                ),
                ld_cur AS (
                    SELECT
                        SUM(milk_kg) AS ld_milk,
                        SUM(COALESCE(ecm_kg, review_ecm_kg)) AS ld_ecm,
                        SUM(scm_kg) AS ld_scm,
                        MAX(days_in_milk) AS ld_dim
                    FROM afimilk_lactation_daily, cur_calv
                    WHERE animal_uuid = %s::uuid
                      AND (cur_calv.dt IS NULL OR report_date >= cur_calv.dt)
                ),
                ld_peak AS (
                    SELECT report_date, milk_kg, days_in_milk
                    FROM afimilk_lactation_daily, cur_calv
                    WHERE animal_uuid = %s::uuid
                      AND milk_kg IS NOT NULL
                      AND (cur_calv.dt IS NULL OR report_date >= cur_calv.dt)
                    ORDER BY milk_kg DESC, report_date DESC
                    LIMIT 1
                )
                SELECT
                    (SELECT dt FROM cur_calv) AS calving_date,
                    (SELECT ld_milk FROM ld_cur) AS ld_milk,
                    (SELECT ld_ecm FROM ld_cur) AS ld_ecm,
                    (SELECT ld_scm FROM ld_cur) AS ld_scm,
                    (SELECT ld_dim FROM ld_cur) AS ld_dim,
                    (SELECT milk_kg FROM ld_peak) AS ld_peak_milk,
                    (SELECT days_in_milk FROM ld_peak) AS ld_peak_dim,
                    (SELECT report_date FROM ld_peak) AS ld_peak_date
            """, (cow_dict["animal_uuid"], cow_dict["animal_uuid"], cow_dict["animal_uuid"]))
            kpi_row = dict(cur.fetchone() or {})
        except Exception:
            cur.connection.rollback()
            kpi_row = {}

        calv_dt = kpi_row.get("calving_date")
        if calv_dt is None and snap.get("days_in_milk") is not None and last_snap_date is not None:
            try:
                calv_dt = last_snap_date - timedelta(days=max(0, int(float(snap["days_in_milk"])) - 1))
            except Exception:
                calv_dt = None
        if calv_dt is not None:
            cur_milk_rows = [r for r in noa_milk_history if r.get("milk_date") and r["milk_date"] >= calv_dt]
        elif cur_lac_num is not None:
            cur_milk_rows = [r for r in noa_milk_history if r.get("lactation") == cur_lac_num]
        else:
            cur_milk_rows = []
        afi0 = afimilk_metrics[0] if afimilk_metrics else {}
        ld_milk = float(kpi_row["ld_milk"]) if kpi_row.get("ld_milk") is not None else None
        rows_milk_vals = [float(r["milk_kg"]) for r in cur_milk_rows if r.get("milk_kg") is not None]
        rows_milk_sum = sum(rows_milk_vals) if rows_milk_vals else None
        current_milk = ld_milk if (ld_milk is not None and ld_milk > 0) else rows_milk_sum
        if current_milk is None and cur_lac_num == 1 and afi0.get("total_milk_yield") is not None:
            current_milk = float(afi0["total_milk_yield"])

        afi_peak = float(afi0["peak_milk_yield"]) if afi0.get("peak_milk_yield") is not None and float(afi0["peak_milk_yield"]) > 0 else None
        ld_peak_milk = float(kpi_row["ld_peak_milk"]) if kpi_row.get("ld_peak_milk") is not None and float(kpi_row["ld_peak_milk"]) > 0 else None
        cur_peak_row = max((r for r in cur_milk_rows if r.get("milk_kg") is not None), key=lambda r: float(r["milk_kg"]), default=None)
        peak_milk = afi_peak or ld_peak_milk or (float(cur_peak_row["milk_kg"]) if cur_peak_row else None)
        peak_dim = None
        peak_date = None
        if afi_peak is not None and ld_peak_milk is not None and abs(afi_peak - ld_peak_milk) <= 1.0:
            peak_date = kpi_row.get("ld_peak_date")
        elif afi_peak is not None and cur_peak_row and cur_peak_row.get("milk_kg") is not None and abs(afi_peak - float(cur_peak_row["milk_kg"])) <= 1.0:
            peak_date = cur_peak_row.get("milk_date")
        if peak_date is None:
            peak_date = kpi_row.get("ld_peak_date") or (cur_peak_row.get("milk_date") if cur_peak_row else None)
        if peak_date and calv_dt and peak_date >= calv_dt:
            peak_dim = max(1, (peak_date - calv_dt).days + 1)
        elif cur_peak_row and cur_peak_row.get("days_in_milk") is not None and 0 < int(cur_peak_row["days_in_milk"]) < 650:
            peak_dim = int(cur_peak_row["days_in_milk"])
        elif kpi_row.get("ld_peak_dim") is not None and 0 < int(kpi_row["ld_peak_dim"]) < 650:
            peak_dim = int(kpi_row["ld_peak_dim"])

        persistency_pct = float(afi0["persistency_pct"]) if afi0.get("persistency_pct") is not None and float(afi0["persistency_pct"]) > 0 else None
        current_ecm = float(afi0["ecm_lactation"]) if afi0.get("ecm_lactation") is not None and float(afi0["ecm_lactation"]) > 0 else None
        if current_ecm is None and kpi_row.get("ld_ecm") is not None and float(kpi_row["ld_ecm"]) > 0:
            current_ecm = float(kpi_row["ld_ecm"])
        elif current_ecm is None:
            ecm_vals = [float(r["ecm_kg"]) for r in cur_milk_rows if r.get("ecm_kg") is not None]
            if ecm_vals:
                current_ecm = sum(ecm_vals)

        current_scm = float(kpi_row["ld_scm"]) if kpi_row.get("ld_scm") is not None and float(kpi_row["ld_scm"]) > 0 else None
        if current_scm is None:
            scm_vals = [float(r["scm_kg"]) for r in cur_milk_rows if r.get("scm_kg") is not None]
            if scm_vals:
                current_scm = sum(scm_vals)

        dim_now = None
        if snap.get("days_in_milk") is not None:
            try:
                dim_now = int(float(snap["days_in_milk"]))
            except Exception:
                dim_now = None
        if dim_now is None and kpi_row.get("ld_dim") is not None:
            dim_now = int(kpi_row["ld_dim"])
        days_preg = None
        if snap.get("days_pregnant") is not None:
            try:
                days_preg = int(float(snap["days_pregnant"]))
            except Exception:
                days_preg = None

        expected_milk = None
        forecast_milk = None
        if current_milk is not None and dim_now is not None and (cur_lac_num is None or cur_lac_num > 0):
            recent_milk = [float(r["milk_kg"]) for r in cur_milk_rows[:10] if r.get("milk_kg") is not None and float(r["milk_kg"]) > 0][:7]
            recent_avg = (sum(recent_milk) / len(recent_milk)) if recent_milk else (
                float(afi0["daily_yield"]) if afi0.get("daily_yield") is not None else (
                    float(cow_dict["last_daily_yield"]) if cow_dict.get("last_daily_yield") is not None else None
                )
            )
            rem_days = max(0, 220 - days_preg) if (days_preg is not None and days_preg > 0) else max(0, 305 - dim_now)
            if rem_days == 0 or (recent_avg is not None and recent_avg <= 0):
                expected_milk = 0
            elif recent_avg is not None:
                m_taper = min(1.0, max(0.65, float(persistency_pct) / 100.0)) if persistency_pct is not None else 0.90
                expected_milk = round(sum(recent_avg * (m_taper ** (d / 30.5)) for d in range(1, rem_days + 1)))
            if expected_milk is not None:
                forecast_milk = round(current_milk + expected_milk)

        current_lactation_kpis = {
            "lactation": cur_lac_num,
            "calving_date": str(calv_dt) if calv_dt else None,
            "current_milk": round(current_milk) if current_milk is not None else None,
            "peak_milk": round(peak_milk, 1) if peak_milk is not None else None,
            "peak_dim": peak_dim,
            "persistency_pct": round(persistency_pct, 1) if persistency_pct is not None else None,
            "expected_milk": expected_milk,
            "forecast_milk": forecast_milk,
            "current_ecm": round(current_ecm) if current_ecm is not None else None,
            "current_scm": round(current_scm) if current_scm is not None else None,
        }

        cur.execute("""
            WITH daily AS (
                SELECT
                    observed_date_il,
                    (ARRAY_AGG(mobility_score ORDER BY observed_at_utc DESC) FILTER (WHERE mobility_score IS NOT NULL))[1] AS mobility_score,
                    (ARRAY_AGG(bcs ORDER BY observed_at_utc DESC) FILTER (WHERE bcs IS NOT NULL))[1] AS bcs,
                    MAX(observed_at_utc) AS observed_at_utc,
                    COUNT(*) AS obs_count
                FROM cattleeye_observations
                WHERE animal_uuid = %s::uuid
                GROUP BY observed_date_il
                ORDER BY observed_date_il DESC
                LIMIT 90
            )
            SELECT
                observed_date_il,
                ROUND(mobility_score, 1) AS mobility_score,
                ROUND(bcs, 2) AS bcs,
                observed_at_utc,
                obs_count
            FROM daily
            ORDER BY observed_date_il DESC
        """, (cow_dict["animal_uuid"],))
        cattleeye_history = [dict(r) for r in cur.fetchall()]
        cattleeye_summary = None
        if cattleeye_history:
            latest_ce = cattleeye_history[0]
            ref_dt = latest_ce["observed_date_il"]
            mob_pts = [(r["observed_date_il"], float(r["mobility_score"])) for r in cattleeye_history if r["mobility_score"] is not None]
            bcs_pts = [(r["observed_date_il"], float(r["bcs"])) for r in cattleeye_history if r["bcs"] is not None]
            cur_3d = [v for dt, v in mob_pts if (ref_dt - timedelta(days=2)) <= dt <= ref_dt]
            prev_3d = [v for dt, v in mob_pts if (ref_dt - timedelta(days=5)) <= dt <= (ref_dt - timedelta(days=3))]
            trend_3d = round((sum(cur_3d) / len(cur_3d)) - (sum(prev_3d) / len(prev_3d)), 1) if len(cur_3d) >= 2 and len(prev_3d) >= 2 else None
            rise_win = [v for dt, v in sorted(mob_pts) if (ref_dt - timedelta(days=4)) <= dt < ref_dt]
            rise_4d = round(float(latest_ce["mobility_score"]) - rise_win[0], 1) if (latest_ce["mobility_score"] is not None and rise_win) else None
            bcur_3d = [v for dt, v in bcs_pts if (ref_dt - timedelta(days=2)) <= dt <= ref_dt]
            bprev_3d = [v for dt, v in bcs_pts if (ref_dt - timedelta(days=5)) <= dt <= (ref_dt - timedelta(days=3))]
            bcs_delta_3d = round((sum(bcur_3d) / len(bcur_3d)) - (sum(bprev_3d) / len(bprev_3d)), 2) if len(bcur_3d) >= 2 and len(bprev_3d) >= 2 else None
            cattleeye_summary = {
                "latest_date": str(ref_dt),
                "latest_mobility": float(latest_ce["mobility_score"]) if latest_ce["mobility_score"] is not None else None,
                "latest_bcs": float(latest_ce["bcs"]) if latest_ce["bcs"] is not None else None,
                "trend_3d": trend_3d,
                "rise_4d": rise_4d,
                "bcs_delta_3d": bcs_delta_3d,
                "days_recorded": len(cattleeye_history),
            }

        try:
            cur.execute("""
                SELECT visit_date AS dt, vet_bcs
                FROM vet_visit_cows
                WHERE farm_id = %s AND cow_number = %s
                  AND vet_bcs IS NOT NULL AND COALESCE(is_deleted, FALSE) = FALSE
                ORDER BY visit_date ASC;
            """, (farm_id, str(cow_dict.get("farm_tag") or farm_tag)))
            for vr in cur.fetchall():
                try:
                    val = float(vr["vet_bcs"])
                    if 1.0 <= val <= 5.0 and vr.get("dt"):
                        vet_bcs_by_date[str(vr["dt"])] = round(val, 2)
                except Exception:
                    pass
        except Exception:
            pass
        vet_bcs_history = [{"date": d, "bcs": v} for d, v in sorted(vet_bcs_by_date.items())]

        cand_dates: list[date] = []
        max_ok = date.today() + timedelta(days=1)
        for cand in (
            raw_ev_rows[0].get("date") if raw_ev_rows else None,
            last_snap_date,
            noa_milk_history[0].get("milk_date") if noa_milk_history else None,
            afimilk_metrics[0].get("report_date") if afimilk_metrics else None,
            cattleeye_history[0].get("observed_date_il") if cattleeye_history else None,
            cow_dict.get("last_milk_date"),
        ):
            if cand is None:
                continue
            dt_v = cand if isinstance(cand, date) else date.fromisoformat(str(cand)[:10])
            if dt_v <= max_ok:
                cand_dates.append(dt_v)
        last_verified_date = max(cand_dates) if cand_dates else None
        days_since_update = (date.today() - last_verified_date).days if last_verified_date else None
        is_active = str(cow_dict.get("herd_status") or "").upper() == "ACTIVE"
        is_stale = bool(is_active and (last_verified_date is None or (days_since_update is not None and days_since_update >= 3)))
        stale_warning = None
        if is_stale:
            if days_since_update is not None:
                stale_warning = f"אזהרה: מידע הפרה לא עודכן ולא אומת {days_since_update} ימים (עדכון אחרון: {last_verified_date})"
            else:
                stale_warning = "אזהרה: לא נמצא תאריך עדכון או אימות לפרה זו במערכת"

        genetics_mating = None
        if not light:
            try:
                from backend.mating_engine import build_cow_genetics_mating
                snap = cow_dict.get("snapshot") or {}
                insem_cnt = snap.get("last_insemination_no")
                genetics_mating = build_cow_genetics_mating(
                    cur, farm_id, str(cow_dict.get("farm_tag") or farm_tag),
                    int(insem_cnt) if insem_cnt is not None else None,
                )
            except Exception:
                genetics_mating = None

        # Populate Sire Name, Dam Name/Tag, and Breed reliably for card header (works even for young calves & light=True)
        try:
            sire_id = None
            sire_name = None
            dam_gov_id = str(cow_dict.get("dam_gov_id") or "").strip() or None
            dam_farm_tag = None
            dam_name = None
            dam_breed = None
            calving_sire_breed = None

            if isinstance(genetics_mating, dict) and isinstance(genetics_mating.get("pedigree"), dict):
                gm_ped = genetics_mating["pedigree"]
                sire_id = str(gm_ped.get("sire_id") or "").strip() or None
                sire_name = str(gm_ped.get("sire_name") or "").strip() or None
                dam_gov_id = dam_gov_id or (str(gm_ped.get("dam_gov_id") or "").strip() or None)

            if not sire_name or not dam_gov_id:
                cur.execute("""
                    SELECT cow_name, sire_id, sire_name, dam_gov_id
                    FROM cow_pedigree_merits
                    WHERE (farm_id = %s OR farm_id IS NULL)
                      AND (farm_tag = %s OR (%s <> '' AND gov_id = %s))
                    ORDER BY (NULLIF(sire_name, '') IS NOT NULL) DESC, updated_at DESC
                    LIMIT 1
                """, (farm_id, tag, str(cow_dict.get("gov_id") or ""), str(cow_dict.get("gov_id") or "")))
                ped_r = cur.fetchone()
                if ped_r:
                    sire_id = sire_id or (str(ped_r.get("sire_id") or "").strip() or None)
                    sire_name = sire_name or (str(ped_r.get("sire_name") or "").strip() or None)
                    dam_gov_id = dam_gov_id or (str(ped_r.get("dam_gov_id") or "").strip() or None)

            if dam_gov_id:
                cur.execute("""
                    SELECT animal_uuid::text AS animal_uuid, farm_tag, gov_id, breed
                    FROM animals
                    WHERE gov_id = %s OR farm_tag = %s
                    ORDER BY (gov_id = %s) DESC, updated_at DESC
                    LIMIT 1
                """, (dam_gov_id, dam_gov_id, dam_gov_id))
                dm = cur.fetchone()
                if dm:
                    dam_farm_tag = str(dm.get("farm_tag") or "").strip() or None
                    dam_breed = str(dm.get("breed") or "").strip() or None
                    if not sire_name:
                        cur.execute("""
                            SELECT payload->'fields'->>'שם אב' AS s_name,
                                   payload->'fields'->>'מספר אב' AS s_id
                            FROM events_ledger
                            WHERE animal_uuid = %s::uuid AND event_category = 'CALVING'
                              AND (payload->'fields'->>'זיהוי ולד1' = %s OR payload->'fields'->>'זיהוי ולד 2' = %s)
                            ORDER BY (NULLIF(payload->'fields'->>'שם אב', '') IS NOT NULL) DESC, event_date DESC
                            LIMIT 1
                        """, (dm["animal_uuid"], tag, tag))
                        cev = cur.fetchone()
                        if cev:
                            sire_name = str(cev.get("s_name") or "").strip() or sire_name
                            sire_id = str(cev.get("s_id") or "").strip() or sire_id
                        if not sire_name and cow_dict.get("birth_date"):
                            cur.execute("""
                                SELECT payload->'fields'->>'שם פר' AS s_name,
                                       payload->'fields'->>'מספר פר' AS s_id,
                                       payload->'fields'->>'גזע' AS s_breed
                                FROM events_ledger
                                WHERE animal_uuid = %s::uuid AND event_category = 'INSEM'
                                  AND source_system = 'NOA_EVENTS'
                                  AND event_date::date BETWEEN (%s::date - INTERVAL '305 days') AND (%s::date - INTERVAL '255 days')
                                ORDER BY ABS((event_date::date - %s::date) + 280) ASC
                                LIMIT 1
                            """, (dm["animal_uuid"], cow_dict["birth_date"], cow_dict["birth_date"], cow_dict["birth_date"]))
                            iev = cur.fetchone()
                            if iev:
                                sire_name = str(iev.get("s_name") or "").strip() or sire_name
                                sire_id = str(iev.get("s_id") or "").strip() or sire_id
                                calving_sire_breed = str(iev.get("s_breed") or "").strip() or None

            if not dam_farm_tag:
                cur.execute("""
                    SELECT a_dam.farm_tag, a_dam.gov_id, a_dam.breed,
                           e.payload->'fields'->>'שם אב' AS s_name,
                           e.payload->'fields'->>'מספר אב' AS s_id
                    FROM events_ledger e
                    JOIN animals a_dam ON a_dam.animal_uuid = e.animal_uuid
                    WHERE e.event_category = 'CALVING'
                      AND (e.payload->'fields'->>'זיהוי ולד1' = %s OR e.payload->'fields'->>'זיהוי ולד 2' = %s)
                    ORDER BY e.event_date DESC
                    LIMIT 1
                """, (tag, tag))
                ce_dam = cur.fetchone()
                if ce_dam:
                    dam_farm_tag = str(ce_dam.get("farm_tag") or "").strip() or None
                    dam_gov_id = dam_gov_id or (str(ce_dam.get("gov_id") or "").strip() or None)
                    dam_breed = dam_breed or (str(ce_dam.get("breed") or "").strip() or None)
                    sire_name = sire_name or (str(ce_dam.get("s_name") or "").strip() or None)
                    sire_id = sire_id or (str(ce_dam.get("s_id") or "").strip() or None)

            if dam_farm_tag or dam_gov_id:
                cur.execute("""
                    SELECT NULLIF(TRIM(cow_name), '') AS dam_nm
                    FROM cow_pedigree_merits
                    WHERE (farm_id = %s OR farm_id IS NULL)
                      AND (farm_tag = %s OR (%s <> '' AND gov_id = %s))
                    LIMIT 1
                """, (farm_id, dam_farm_tag or "", dam_gov_id or "", dam_gov_id or ""))
                dm_ped = cur.fetchone()
                if dm_ped and dm_ped.get("dam_nm"):
                    dam_name = str(dm_ped["dam_nm"]).strip()

            if not calving_sire_breed and (sire_id or sire_name):
                cur.execute("""
                    SELECT is_beef, raw_payload->>'breed' AS bull_breed
                    FROM bull_catalog
                    WHERE (farm_id = %s OR farm_id IS NULL)
                      AND ((%s <> '' AND bull_id = %s) OR (%s <> '' AND TRIM(bull_name) = TRIM(%s)))
                    ORDER BY (farm_id = %s) DESC, updated_at DESC
                    LIMIT 1
                """, (farm_id, sire_id or "", sire_id or "", sire_name or "", sire_name or "", farm_id))
                bc = cur.fetchone()
                if bc:
                    calving_sire_breed = str(bc.get("bull_breed") or "").strip() or ("בשר" if bc.get("is_beef") else "הולשטיין")

            raw_breed = str(cow_dict.get("breed") or "").strip() or None
            if calving_sire_breed and (not raw_breed or raw_breed == "חלב"):
                breed_label = calving_sire_breed
            else:
                breed_label = raw_breed or dam_breed

            cow_dict["sire_id"] = sire_id
            cow_dict["sire_name"] = sire_name
            cow_dict["dam_gov_id"] = dam_gov_id
            cow_dict["dam_farm_tag"] = dam_farm_tag
            cow_dict["dam_name"] = dam_name or (f"#{dam_farm_tag}" if dam_farm_tag else dam_gov_id)
            cow_dict["breed_label"] = breed_label
        except Exception:
            cur.connection.rollback()
            cow_dict.setdefault("breed_label", cow_dict.get("breed"))

        card_resp = {
            "farm_id": farm_id,
            "cow": cow_dict,
            "genetics_mating": genetics_mating,
            "recent_events": history,
            "afimilk_metrics": afimilk_metrics,
            "rumination_history": rumination_history,
            "heat_graph_hourly": heat_graph_hourly,
            "noa_milk_history": noa_milk_history,
            "lactation_milk_summary": lactation_milk_summary,
            "milk_reviews": milk_reviews,
            "chart_events": chart_events,
            "current_lactation_kpis": current_lactation_kpis,
            "cattleeye_history": cattleeye_history,
            "cattleeye_summary": cattleeye_summary,
            "vet_bcs_history": vet_bcs_history,
            "freshness": {
                "last_verified_date": str(last_verified_date) if last_verified_date else None,
                "last_herd_snapshot_date": str(last_snap_date) if last_snap_date else None,
                "days_since_update": days_since_update,
                "is_stale": is_stale,
                "warning": stale_warning,
            },
        }
    with _ANIMAL_CARD_LOCK:
        now_s = time.monotonic()
        _prune_cache_dict(_ANIMAL_CARD_CACHE, now_s, max_entries=_MAX_ANIMAL_CARD_CACHE, ttl_sec=120.0)
        _ANIMAL_CARD_CACHE[ck] = (now_s, card_resp)
    return card_resp


@app.post("/api/farms/{farm_id}/animals/batch-cards")
def get_animal_cards_batch(farm_id: str, body: BatchAnimalCardsBody, request: Request):
    """Preload multiple cow cards in one DB connection for instant offline/mobile visit navigation."""
    require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    tags: list[str] = []
    seen: set[str] = set()
    for raw in body.cow_tags[:60]:
        s = str(raw or "").strip()
        if s and s not in seen:
            seen.add(s)
            tags.append(s)

    cards: dict[str, Any] = {}
    missing: list[str] = []
    now_m = time.monotonic()
    with _ANIMAL_CARD_LOCK:
        for s in tags:
            hit = _ANIMAL_CARD_CACHE.get((farm_id, s))
            if hit and (now_m - hit[0]) < 30.0:
                cards[s] = hit[1]
            else:
                missing.append(s)

    if missing:
        conn = get_db_conn(farm_id)
        try:
            cur = conn.cursor()
            for s in missing:
                card = _build_animal_card_data(cur, farm_id, s)
                if card is not None:
                    cards[s] = card
        finally:
            conn.close()
    return {"farm_id": farm_id, "cards": cards}


@app.get("/api/farms/{farm_id}/animals/{farm_tag}")
def get_animal_card(farm_id: str, farm_tag: str, request: Request, light: int = 0, fresh: bool = False):
    require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    tag = str(farm_tag).strip()
    is_light = bool(light)
    ck_full = (farm_id, tag)
    ck_light = (farm_id, f"{tag}:light")
    now_m = time.monotonic()
    if not fresh:
        with _ANIMAL_CARD_LOCK:
            hit = _ANIMAL_CARD_CACHE.get(ck_full)
            if hit and (now_m - hit[0]) < 120.0:
                return {**hit[1], "genetics_mating": None} if is_light else hit[1]
            if is_light:
                lhit = _ANIMAL_CARD_CACHE.get(ck_light)
                if lhit and (now_m - lhit[0]) < 120.0:
                    return lhit[1]
    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        card_resp = _build_animal_card_data(cur, farm_id, farm_tag, light=is_light)
        if card_resp is None:
            raise HTTPException(status_code=404, detail=f"Cow {farm_tag} not found in farm {farm_id}")
        return card_resp
    finally:
        conn.close()


@app.get("/api/farms/{farm_id}/reference-tables")
def get_reference_tables(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=True)
    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT EXISTS (
                SELECT 1 FROM information_schema.tables
                WHERE table_name = 'farm_reference_tables'
            ) AS has_tbl
        """)
        if not cur.fetchone()["has_tbl"]:
            loaded = []
        else:
            cur.execute("""
                SELECT table_key, catalog_name, title, hebrew_name, command_id,
                       headers, row_count, report_date, source_file, updated_at
                FROM farm_reference_tables
                ORDER BY table_key ASC
            """)
            loaded = [dict(r) for r in cur.fetchall()]
        catalog = load_ref_catalog()
        return {
            "farm_id": farm_id,
            "loaded_count": len(loaded),
            "catalog_total": len(catalog),
            "tables": loaded,
        }
    finally:
        conn.close()


@app.get("/api/farms/{farm_id}/reference-tables/{table_key}")
def get_reference_table_rows(farm_id: str, table_key: str, request: Request, search: str | None = None):
    require_farm_access(request, farm_id, allow_viewer=True)
    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT table_key, catalog_name, title, hebrew_name, command_id,
                   headers, row_count, report_date, source_file, updated_at
            FROM farm_reference_tables
            WHERE table_key = %s
        """, (table_key.strip().lower(),))
        meta = cur.fetchone()
        if not meta:
            raise HTTPException(status_code=404, detail=f"Reference table '{table_key}' not loaded yet")

        if search and search.strip():
            term = f"%{search.strip()}%"
            cur.execute("""
                SELECT row_index, item_code, item_name, is_active, row_data
                FROM farm_reference_rows
                WHERE table_key = %s
                  AND (COALESCE(item_code, '') ILIKE %s OR COALESCE(item_name, '') ILIKE %s OR row_data::text ILIKE %s)
                ORDER BY row_index ASC
            """, (meta["table_key"], term, term, term))
        else:
            cur.execute("""
                SELECT row_index, item_code, item_name, is_active, row_data
                FROM farm_reference_rows
                WHERE table_key = %s
                ORDER BY row_index ASC
            """, (meta["table_key"],))
        rows = [dict(r) for r in cur.fetchall()]
        return {"farm_id": farm_id, "table": dict(meta), "count": len(rows), "rows": rows}
    finally:
        conn.close()


@app.get("/api/farms/{farm_id}/history-coverage")
def get_history_coverage(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=True)
    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT
                COUNT(*) AS total_animals,
                COUNT(*) FILTER (WHERE herd_status = 'ACTIVE') AS active_animals,
                COUNT(*) FILTER (WHERE herd_status = 'EXITED') AS exited_animals,
                MIN(birth_date) AS earliest_birth_date
            FROM animals
        """)
        animal_stats = dict(cur.fetchone())

        cur.execute("""
            SELECT
                COUNT(*) AS total_events,
                MIN(event_date::date) AS earliest_event_date,
                MAX(event_date::date) AS latest_event_date,
                COUNT(DISTINCT animal_uuid) AS distinct_animals_with_events
            FROM events_ledger
        """)
        event_stats = dict(cur.fetchone())

        cur.execute("""
            SELECT
                EXTRACT(YEAR FROM event_date)::int AS year,
                COUNT(*) AS event_count,
                COUNT(DISTINCT animal_uuid) AS distinct_animals
            FROM events_ledger
            GROUP BY 1
            ORDER BY 1 DESC
        """)
        by_year = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            SELECT COUNT(*) AS rows, MIN(report_date) AS min_date, MAX(report_date) AS max_date
            FROM afimilk_daily_metrics
        """)
        afi_stats = dict(cur.fetchone())

        cur.execute("""
            SELECT COUNT(*) AS rows, MIN(report_date) AS min_date, MAX(report_date) AS max_date,
                   COUNT(DISTINCT animal_uuid) AS distinct_animals
            FROM afimilk_rumination_history
        """)
        rum_stats = dict(cur.fetchone())

        cur.execute("""
            SELECT COUNT(*) AS rows, MIN(milk_date) AS min_date, MAX(milk_date) AS max_date,
                   COUNT(DISTINCT animal_uuid) AS distinct_animals
            FROM noa_daily_milk
        """)
        milkdaily_stats = dict(cur.fetchone())

        cur.execute("""
            SELECT COUNT(*) AS rows, COUNT(DISTINCT review_date) AS distinct_reviews,
                   MIN(review_date) AS min_date, MAX(review_date) AS max_date,
                   COUNT(DISTINCT animal_uuid) AS distinct_animals
            FROM noa_milk_reviews
        """)
        milk_reviews_stats = dict(cur.fetchone())

        cur.execute("""
            SELECT COUNT(*) AS rows, MIN(observed_date_il) AS min_date, MAX(observed_date_il) AS max_date,
                   COUNT(DISTINCT COALESCE(animal_uuid::text, raw_cow_id)) AS distinct_cows
            FROM cattleeye_observations
        """)
        cattleeye_stats = dict(cur.fetchone())

        cur.execute("""
            SELECT COUNT(*) AS rows, MIN(report_date) AS min_date, MAX(report_date) AS max_date,
                   COUNT(DISTINCT farm_tag) AS distinct_cows
            FROM afimilk_ready_for_insem
        """)
        ready_stats = dict(cur.fetchone())

        cur.execute("""
            SELECT COUNT(*) AS rows, MIN(report_date) AS min_date, MAX(report_date) AS max_date,
                   COUNT(DISTINCT farm_tag) AS distinct_cows
            FROM afimilk_health_anomalies
        """)
        anom_stats = dict(cur.fetchone())

        return {
            "farm_id": farm_id,
            "retention_policy": "PERMANENT_APPEND_ONLY_MIN_5_YEARS",
            "target_years": 5,
            "animals": animal_stats,
            "events": event_stats,
            "events_by_year": by_year,
            "afimilk": afi_stats,
            "afimilk_rumination_history": rum_stats,
            "noa_daily_milk": milkdaily_stats,
            "noa_milk_reviews": milk_reviews_stats,
            "cattleeye": cattleeye_stats,
            "afimilk_ready_insem": ready_stats,
            "afimilk_health_anomalies": anom_stats,
        }
    finally:
        conn.close()


def _compute_cattleeye_analytics(
    cur,
    recent_trim_days: int = 10,
    rise_days: int = 4,
    urgent_score: float = 70.0,
    medium_min_score: float = 60.0,
    urgent_top_severe: int = 10,
    urgent_top_trend: int = 5,
    trend_min_rise: float = 10.0,
    medium_min_rise: float = 5.0,
    queue_min: int = 10,
) -> dict:
    """Compute CattleEye Mobility/BCS priorities and NOA hoof-trim cross-checks."""
    cur.execute("""
        SELECT
            MAX(observed_date_il) AS max_dt,
            COUNT(*) AS total_obs
        FROM cattleeye_observations
    """)
    meta = cur.fetchone()
    as_of = meta["max_dt"]
    total_obs = int(meta["total_obs"] or 0)
    if not as_of:
        return {
            "as_of_date": None,
            "total_observations": 0,
            "distinct_cows": 0,
            "stats": {"pct_ge_75": 0, "pct_bcs_lt_2": 0, "urgent_count": 0, "medium_count": 0, "vet_watch_count": 0},
            "urgent_queue": [],
            "medium_queue": [],
            "vet_watch": [],
            "excluded_recent_trims": [],
            "all_latest": [],
        }

    # Fetch daily aggregated measurements per cow within last 60 days of as_of
    cur.execute("""
        WITH daily AS (
            SELECT
                COALESCE(c.animal_uuid::text, c.raw_cow_id) AS cow_key,
                COALESCE(a.farm_tag, c.farm_tag, c.raw_cow_id) AS farm_tag,
                c.animal_uuid::text AS animal_uuid,
                cms.current_group,
                cms.herd_status,
                c.observed_date_il,
                (ARRAY_AGG(c.mobility_score ORDER BY c.observed_at_utc DESC) FILTER (WHERE c.mobility_score IS NOT NULL))[1] AS mobility_score,
                (ARRAY_AGG(c.bcs ORDER BY c.observed_at_utc DESC) FILTER (WHERE c.bcs IS NOT NULL))[1] AS bcs
            FROM cattleeye_observations c
            LEFT JOIN animals a ON a.animal_uuid = c.animal_uuid
            LEFT JOIN cattle_master_state cms ON cms.animal_uuid = c.animal_uuid
            WHERE c.observed_date_il >= (%s::date - INTERVAL '60 days')
              AND (cms.herd_status IS NULL OR cms.herd_status = 'ACTIVE')
            GROUP BY 1, 2, 3, 4, 5, 6
        )
        SELECT * FROM daily ORDER BY cow_key, observed_date_il ASC
    """, (as_of,))

    by_cow: dict[str, dict] = {}
    for row in cur.fetchall():
        key = row["cow_key"]
        entry = by_cow.setdefault(key, {
            "animal_uuid": row["animal_uuid"],
            "farm_tag": row["farm_tag"],
            "current_group": row["current_group"] or "—",
            "days": [],
        })
        entry["days"].append({
            "date": row["observed_date_il"],
            "mobility": float(row["mobility_score"]) if row["mobility_score"] is not None else None,
            "bcs": float(row["bcs"]) if row["bcs"] is not None else None,
        })

    # Recent NOA lameness / hoof trim treatments
    cur.execute("""
        SELECT DISTINCT ON (e.animal_uuid)
            e.animal_uuid::text AS animal_uuid,
            e.event_date::date AS trim_date,
            COALESCE(e.payload->'fields'->>'אבחנה', e.payload->'fields'->>'סיבת זימון', '') AS diagnosis,
            COALESCE(e.payload->'fields'->>'טיפול', '') AS treatment
        FROM v_canonical_events e
        WHERE e.event_category IN ('DIAG_TREAT', 'VET_VISIT_DETAIL', 'NOA_EVENT')
          AND e.payload::text ~ '(טילוף|טלוף|טלף|צליעה|כיב|דרמט|למניט)'
          AND e.event_date::date >= (%s::date - INTERVAL '45 days')
        ORDER BY e.animal_uuid, e.event_date DESC
    """, (as_of,))
    recent_trims: dict[str, dict] = {}
    for tr in cur.fetchall():
        if tr["animal_uuid"]:
            recent_trims[tr["animal_uuid"]] = {
                "trim_date": tr["trim_date"],
                "diagnosis": tr["diagnosis"],
                "treatment": tr["treatment"],
            }

    all_latest: list[dict] = []
    candidates: list[dict] = []
    excluded_recent: list[dict] = []
    vet_watch: list[dict] = []

    for entry in by_cow.values():
        days = entry["days"]
        mob_pts = [(d["date"], d["mobility"]) for d in days if d["mobility"] is not None]
        bcs_pts = [(d["date"], d["bcs"]) for d in days if d["bcs"] is not None]
        if not mob_pts and not bcs_pts:
            continue

        latest_mob_dt, latest_mob = mob_pts[-1] if mob_pts else (None, None)
        latest_bcs_dt, latest_bcs = bcs_pts[-1] if bcs_pts else (None, None)
        ref_dt = latest_mob_dt or latest_bcs_dt

        # 3-day vs prev 3-day trend (anchored on ref_dt)
        cur3 = [v for dt, v in mob_pts if (as_of - timedelta(days=2)) <= dt <= as_of]
        prev3 = [v for dt, v in mob_pts if (as_of - timedelta(days=5)) <= dt <= (as_of - timedelta(days=3))]
        trend_3d = round((sum(cur3) / len(cur3)) - (sum(prev3) / len(prev3)), 1) if len(cur3) >= 2 and len(prev3) >= 2 else None
        avg_3d = round(sum(cur3) / len(cur3), 1) if cur3 else None

        # 4-day rise from earliest measurement within rise_days window relative to file max date
        rise_win = [v for dt, v in mob_pts if (as_of - timedelta(days=rise_days)) <= dt < (latest_mob_dt or as_of)]
        rise_4d = round(latest_mob - rise_win[0], 1) if (latest_mob is not None and rise_win) else None

        bcur3 = [v for dt, v in bcs_pts if (as_of - timedelta(days=2)) <= dt <= as_of]
        bprev3 = [v for dt, v in bcs_pts if (as_of - timedelta(days=5)) <= dt <= (as_of - timedelta(days=3))]
        bcs_delta_3d = round((sum(bcur3) / len(bcur3)) - (sum(bprev3) / len(bprev3)), 2) if len(bcur3) >= 2 and len(bprev3) >= 2 else None

        uid = entry["animal_uuid"]
        trim_info = recent_trims.get(uid) if uid else None
        days_since_trim = (as_of - trim_info["trim_date"]).days if trim_info else None
        recently_trimmed = days_since_trim is not None and 0 <= days_since_trim <= recent_trim_days

        report_urgent = bool(
            (latest_mob is not None and latest_mob >= 75)
            or (avg_3d is not None and avg_3d >= 75)
            or (trend_3d is not None and trend_3d >= 5)
        )
        bcs_low = latest_bcs is not None and latest_bcs < 2.0
        is_improving = bool(
            (trend_3d is not None and trend_3d <= -3.0)
            or (rise_4d is not None and rise_4d <= -4.0)
            or (recently_trimmed and latest_mob is not None and latest_mob < 70 and (trend_3d is None or trend_3d <= 0))
        )
        history_series = [
            {"date": str(d["date"]), "mobility": d["mobility"], "bcs": d["bcs"]}
            for d in days[-60:]
            if d["mobility"] is not None or d["bcs"] is not None
        ]

        rec = {
            "farm_tag": entry["farm_tag"],
            "current_group": entry["current_group"],
            "observed_date": str(ref_dt),
            "mobility_score": latest_mob,
            "avg_3d": avg_3d,
            "trend_3d": trend_3d,
            "rise_4d": rise_4d,
            "bcs": latest_bcs,
            "bcs_delta_3d": bcs_delta_3d,
            "bcs_low": bcs_low,
            "report_urgent": report_urgent,
            "last_trim_date": str(trim_info["trim_date"]) if trim_info else None,
            "days_since_trim": days_since_trim,
            "recently_trimmed": recently_trimmed,
            "is_improving": is_improving,
            "history": history_series,
        }
        all_latest.append(rec)

        # Vet chronic watch rule: >=40 at >=30d ago & majority >=40 in last 30d, trimmed >=14d ago, worsened >=5 since trim
        if uid and trim_info and days_since_trim is not None and days_since_trim >= 14 and latest_mob is not None:
            old_pts = [v for dt, v in mob_pts if dt <= (as_of - timedelta(days=30))]
            rec30 = [v for dt, v in mob_pts if dt >= (as_of - timedelta(days=30))]
            at_trim = [v for dt, v in mob_pts if dt <= trim_info["trim_date"]]
            chronic_old = any(v >= 40 for v in old_pts)
            chronic_maj = bool(rec30) and (sum(1 for v in rec30 if v >= 40) > len(rec30) / 2.0)
            baseline_trim = at_trim[-1] if at_trim else None
            if chronic_old and chronic_maj and baseline_trim is not None and (latest_mob - baseline_trim) >= 5:
                vet_watch.append({
                    **rec,
                    "trim_baseline_score": baseline_trim,
                    "worsened_since_trim": round(latest_mob - baseline_trim, 1),
                    "reason": f"צליעה כרונית (מעל 40 ב-30 ימים) והחמרה ב-{round(latest_mob - baseline_trim, 1)} נק' מאז טילוף {trim_info['trim_date']}",
                })

        if latest_mob is None:
            continue
        if recently_trimmed:
            if latest_mob >= medium_min_score:
                excluded_recent.append({**rec, "reason": f"טופלה/טולפה ב-{trim_info['trim_date']} (לפני {days_since_trim} ימים)"})
            continue
        candidates.append(rec)

    # Queue prioritization (BakAI-1 owner rule):
    # 1) Top 10 severe (>= urgent_score), 2) Top 5 steepest 4d trend (>= trend_min_rise),
    # 3) Medium: score >= medium_min_score or rise_4d >= medium_min_rise, topping up up to queue_min.
    severe_pool = sorted(
        [c for c in candidates if (c["mobility_score"] or 0) >= urgent_score],
        key=lambda x: (x["mobility_score"] or 0, x["rise_4d"] or -999),
        reverse=True,
    )
    urgent_severe = severe_pool[:urgent_top_severe]
    urgent_tags = {c["farm_tag"] for c in urgent_severe}
    for c in urgent_severe:
        c["priority"] = "דחוף"
        c["priority_reason"] = f"ציון גבוה ({c['mobility_score']})"

    trend_pool = sorted(
        [c for c in candidates if c["farm_tag"] not in urgent_tags and (c["rise_4d"] or 0) >= trend_min_rise],
        key=lambda x: (x["rise_4d"] or 0, x["mobility_score"] or 0),
        reverse=True,
    )
    urgent_trend = trend_pool[:urgent_top_trend]
    for c in urgent_trend:
        c["priority"] = "דחוף"
        c["priority_reason"] = f"עלייה חדה של +{c['rise_4d']} נק' ב-{rise_days} ימים"
        urgent_tags.add(c["farm_tag"])

    urgent_queue = urgent_severe + urgent_trend
    medium_pool = sorted(
        [
            c for c in candidates
            if c["farm_tag"] not in urgent_tags
            and ((c["mobility_score"] or 0) >= medium_min_score or (c["rise_4d"] or 0) >= medium_min_rise)
        ],
        key=lambda x: (x["mobility_score"] or 0, x["rise_4d"] or -999),
        reverse=True,
    )
    for c in medium_pool:
        reasons = []
        if (c["mobility_score"] or 0) >= medium_min_score:
            reasons.append(f"ציון {c['mobility_score']}")
        if (c["rise_4d"] or 0) >= medium_min_rise:
            reasons.append(f"+{c['rise_4d']} ב-{rise_days}י׳")
        c["priority"] = "בינונית"
        c["priority_reason"] = " · ".join(reasons)

    # Top up to queue_min if fewer total
    medium_queue = medium_pool
    if len(urgent_queue) + len(medium_queue) < queue_min:
        used_tags = urgent_tags | {c["farm_tag"] for c in medium_queue}
        extras = sorted(
            [c for c in candidates if c["farm_tag"] not in used_tags and (c["mobility_score"] or 0) >= 40],
            key=lambda x: x["mobility_score"] or 0,
            reverse=True,
        )[: max(0, queue_min - len(urgent_queue) - len(medium_queue))]
        for c in extras:
            c["priority"] = "בינונית"
            c["priority_reason"] = f"השלמה לתור ({c['mobility_score']})"
        medium_queue.extend(extras)

    mob_rows = [r for r in all_latest if r["mobility_score"] is not None]
    bcs_rows = [r for r in all_latest if r["bcs"] is not None]
    pct_ge_75 = round(100.0 * sum(1 for r in mob_rows if r["mobility_score"] >= 75) / len(mob_rows), 1) if mob_rows else 0.0
    pct_bcs_lt_2 = round(100.0 * sum(1 for r in bcs_rows if r["bcs_low"]) / len(bcs_rows), 1) if bcs_rows else 0.0

    urgent_set = {c["farm_tag"] for c in urgent_queue}
    medium_set = {c["farm_tag"] for c in medium_queue}
    vet_by_tag = {v["farm_tag"]: v for v in vet_watch}

    for r in all_latest:
        tag = r["farm_tag"]
        mob = r["mobility_score"]
        r4 = r.get("rise_4d") or 0
        if tag in urgent_set:
            u_score = min(100, max(70, int(round((mob if mob is not None else 75) + max(0.0, r4) * 0.5))))
            u_label = "דחוף"
            sev_color = "#dc2626"
            needs_trim = True
            is_urgent = True
            is_healthy = False
        elif tag in medium_set:
            u_score = min(69, max(40, int(round((mob if mob is not None else 50) * 0.72 + max(0.0, r4) * 0.4))))
            u_label = "לטילוף"
            sev_color = "#d97706"
            needs_trim = True
            is_urgent = False
            is_healthy = False
        else:
            # Non-urgent cows explicitly receive urgency_score = 0 ("לא דחוף")
            u_score = 0
            u_label = "לא דחוף"
            needs_trim = False
            is_urgent = False
            if r.get("is_improving"):
                sev_color = "#0284c7"
                is_healthy = bool(mob is None or mob < 40)
            elif mob is not None and mob >= 40:
                sev_color = "#d97706"
                is_healthy = False
            else:
                sev_color = "#059669"
                is_healthy = True

        r["urgency_score"] = u_score
        r["urgency_label"] = u_label
        r["is_urgent"] = is_urgent
        r["needs_trim"] = needs_trim
        r["is_healthy"] = is_healthy
        r["severity_color"] = sev_color
        if tag in vet_by_tag:
            r["vet_watch_reason"] = vet_by_tag[tag]["reason"]
        if not r.get("priority_reason"):
            if r.get("recently_trimmed"):
                r["priority_reason"] = f"טופלה ב-{r['last_trim_date']} (לפני {r['days_since_trim']} י׳)"
            elif r.get("is_improving"):
                d_txt = f"{r['trend_3d']}" if r.get("trend_3d") is not None else f"{r['rise_4d']}"
                r["priority_reason"] = f"בשיפור ({d_txt} נק׳)"
            elif is_healthy:
                r["priority_reason"] = "בריאה · תקין"
            else:
                r["priority_reason"] = f"ניידות {mob} · לא דחוף"

    all_latest_sorted = sorted(
        all_latest,
        key=lambda x: (x["urgency_score"], x["mobility_score"] if x["mobility_score"] is not None else -1, x["rise_4d"] if x["rise_4d"] is not None else -999),
        reverse=True,
    )
    healthy_count = sum(1 for r in all_latest_sorted if r["is_healthy"])
    improving_count = sum(1 for r in all_latest_sorted if r["is_improving"])
    return {
        "as_of_date": str(as_of),
        "total_observations": total_obs,
        "distinct_cows": len(all_latest),
        "stats": {
            "pct_ge_75": pct_ge_75,
            "pct_bcs_lt_2": pct_bcs_lt_2,
            "urgent_count": len(urgent_queue),
            "medium_count": len(medium_queue),
            "trim_total_count": len(urgent_queue) + len(medium_queue),
            "vet_watch_count": len(vet_watch),
            "report_urgent_count": sum(1 for r in all_latest if r["report_urgent"]),
            "healthy_count": healthy_count,
            "improving_count": improving_count,
            "all_count": len(all_latest_sorted),
        },
        "urgent_queue": urgent_queue,
        "medium_queue": medium_queue,
        "vet_watch": sorted(vet_watch, key=lambda x: x["worsened_since_trim"], reverse=True),
        "excluded_recent_trims": sorted(excluded_recent, key=lambda x: x["mobility_score"] or 0, reverse=True),
        "all_latest": all_latest_sorted,
    }


@app.get("/api/farms/{farm_id}/cattleeye/lameness-queue")
def get_cattleeye_lameness_queue(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=True)
    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        return {"farm_id": farm_id, **_compute_cattleeye_analytics(cur)}
    finally:
        conn.close()


@app.get("/api/farms/{farm_id}/animals/{farm_tag}/cattleeye-video")
def get_cattleeye_cow_video(farm_id: str, farm_tag: str, request: Request, fresh: bool = False):
    require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    tag_clean = farm_tag.strip()
    conn = get_db_conn(farm_id)
    try:
        from backend.cattleeye_client import get_cow_video_url_for_farm
        return get_cow_video_url_for_farm(farm_id, tag_clean, conn, force_refresh=fresh)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"CattleEye video unavailable: {exc}")
    finally:
        conn.close()


@app.get("/api/farms/{farm_id}/animals/{farm_tag}/cattleeye-video/play")
def play_cattleeye_cow_video(farm_id: str, farm_tag: str, request: Request, t: str = ""):
    import hashlib
    import hmac
    from fastapi.responses import RedirectResponse
    from backend.auth import get_auth_secret

    fid_clean = "0320013" if str(farm_id).strip() == "320013" else str(farm_id).strip()
    tag_clean = str(farm_tag or "").lstrip("#").strip()
    expected_tok = hmac.new(
        get_auth_secret(),
        f"ce-vid::{fid_clean}::{tag_clean}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:18]
    if not (t and hmac.compare_digest(str(t).strip(), expected_tok)):
        require_farm_access(request, fid_clean, allow_viewer=True, allow_worker=True)

    conn = get_db_conn(fid_clean)
    try:
        from backend.cattleeye_client import get_cow_video_url_for_farm

        res = get_cow_video_url_for_farm(fid_clean, tag_clean, conn, force_refresh=False)
        v_url = str((res or {}).get("video_url") or "").strip()
        if not v_url:
            raise HTTPException(status_code=404, detail="לא נמצא סרטון CattleEye לפרה זו")
        return RedirectResponse(url=v_url, status_code=302, headers={"Cache-Control": "private, max-age=600"})
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"CattleEye video unavailable: {exc}")
    finally:
        conn.close()


class AfimilkHeartbeatRequest(BaseModel):
    feed_key: str
    file_name: str


@app.post("/api/farms/{farm_id}/afimilk-live-heartbeat")
def afimilk_live_heartbeat(
    farm_id: str,
    req: AfimilkHeartbeatRequest,
    request: Request,
    x_api_key: str | None = Header(default=None),
):
    if not is_trusted_local_or_agent_request(request, x_api_key, farm_id):
        raise HTTPException(status_code=403, detail="Trusted agent/local call required")
    fk = req.feed_key.strip().upper()
    if fk not in ("DISTRESS", "READY_INSEM", "HEALTH_ANOMALIES"):
        raise HTTPException(status_code=400, detail="Unsupported feed_key")
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    from ingestion.ingest_afimilk_alerts import sync_ready_insem_to_candidates

    rep_dt = parse_afi_alert_dt(req.file_name) or datetime.now(timezone.utc)
    conn = get_db_conn(farm_id)
    synced_cands = 0
    try:
        cur = conn.cursor()
        if fk == "DISTRESS":
            cur.execute(
                """
                INSERT INTO afimilk_live_feed_status (feed_key, last_report_at, last_file_name, active_count, active_cows, updated_at)
                VALUES ('DISTRESS', %s, %s, 0, '[]'::jsonb, NOW())
                ON CONFLICT (feed_key) DO UPDATE SET
                    last_report_at = EXCLUDED.last_report_at,
                    last_file_name = EXCLUDED.last_file_name,
                    active_count = 0,
                    active_cows = '[]'::jsonb,
                    updated_at = NOW()
                WHERE afimilk_live_feed_status.last_report_at <= EXCLUDED.last_report_at
                """,
                (rep_dt, req.file_name),
            )
        else:
            cur.execute(
                """
                UPDATE afimilk_live_feed_status
                SET last_report_at = %s, last_file_name = %s, updated_at = NOW()
                WHERE feed_key = %s AND last_report_at <= %s
                """,
                (rep_dt, req.file_name, fk, rep_dt),
            )
            if fk == "READY_INSEM":
                try:
                    il_date = rep_dt.astimezone(ZoneInfo("Asia/Jerusalem")).date()
                except Exception:
                    il_date = rep_dt.date()
                synced_cands = sync_ready_insem_to_candidates(cur, farm_id, il_date, include_live_feed=True)
                if synced_cands > 0:
                    cur.execute("SELECT to_regclass('public.app_state_versions') AS reg;")
                    reg_row = cur.fetchone()
                    if reg_row and reg_row.get("reg"):
                        cur.execute(
                            """
                            INSERT INTO app_state_versions (farm_id, app_key, version, updated_at)
                            VALUES (%s, 'insem', 1, NOW())
                            ON CONFLICT (farm_id, app_key) DO UPDATE SET
                                version = app_state_versions.version + 1,
                                updated_at = NOW();
                            """,
                            (farm_id,),
                        )
        conn.commit()
        if fk == "READY_INSEM" and synced_cands > 0:
            try:
                from backend.insem_api import invalidate_insem_cache
                invalidate_insem_cache(farm_id)
            except Exception:
                pass
        return {"status": "ok", "feed_key": fk, "report_at": rep_dt.isoformat(), "candidates_synced": synced_cands}
    finally:
        conn.close()


@app.get("/api/farms/{farm_id}/afimilk-alerts")
def get_afimilk_live_alerts(farm_id: str, request: Request):
    require_farm_access(request, farm_id, allow_viewer=True)
    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT feed_key, last_report_at, last_file_name, active_count, active_cows, updated_at
            FROM afimilk_live_feed_status
        """)
        feeds: dict[str, dict] = {}
        all_tags: set[str] = set()
        for r in cur.fetchall():
            d = dict(r)
            cows_list = d.get("active_cows") or []
            for item in cows_list:
                if item.get("farm_tag"):
                    all_tags.add(str(item["farm_tag"]))
            feeds[d["feed_key"]] = d

        group_map: dict[str, str] = {}
        if all_tags:
            cur.execute(
                """
                SELECT a.farm_tag, cms.current_group
                FROM animals a
                JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
                WHERE a.farm_tag = ANY(%s)
                ORDER BY a.farm_tag, (cms.herd_status = 'ACTIVE') DESC
                """,
                (sorted(all_tags),),
            )
            for row in cur.fetchall():
                if row["current_group"]:
                    group_map.setdefault(row["farm_tag"], row["current_group"])

        for fd in feeds.values():
            for item in fd.get("active_cows") or []:
                ft = str(item.get("farm_tag") or "")
                item["current_group"] = group_map.get(ft) or item.get("group_no") or "—"

        cur.execute("""
            SELECT
                a.farm_tag,
                cms.current_group,
                e.event_date AS started_at,
                e.numeric_value AS duration_hours,
                e.payload->'fields' AS fields
            FROM events_ledger e
            JOIN animals a ON a.animal_uuid = e.animal_uuid
            LEFT JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
            WHERE e.event_category = 'AFIMILK_DISTRESS'
            ORDER BY e.event_date DESC
            LIMIT 12
        """)
        recent_distress = [dict(r) for r in cur.fetchall()]

        cur.execute("SELECT COUNT(*) AS cnt, MIN(report_date) AS min_dt, MAX(report_date) AS max_dt FROM afimilk_ready_for_insem")
        ready_cov = dict(cur.fetchone())
        cur.execute("SELECT COUNT(*) AS cnt, MIN(report_date) AS min_dt, MAX(report_date) AS max_dt FROM afimilk_health_anomalies")
        anom_cov = dict(cur.fetchone())
        cur.execute("SELECT COUNT(*) AS cnt, MIN(event_date::date) AS min_dt, MAX(event_date::date) AS max_dt FROM events_ledger WHERE event_category = 'AFIMILK_DISTRESS'")
        dist_cov = dict(cur.fetchone())

        return {
            "farm_id": farm_id,
            "feeds": feeds,
            "recent_distress_events": recent_distress,
            "coverage": {
                "ready_insem": ready_cov,
                "health_anomalies": anom_cov,
                "distress": dist_cov,
            },
        }
    finally:
        conn.close()


@app.get("/api/farms/{farm_id}/mastitis-traffic-light")
def get_mastitis_traffic_light(farm_id: str, request: Request):
    """Live 3-tier mastitis traffic light (red/yellow/green) over active milking cows."""
    require_farm_access(request, farm_id, allow_viewer=True)
    now_m = time.monotonic()
    with _MASTITIS_TRAFFIC_CACHE_LOCK:
        hit = _MASTITIS_TRAFFIC_CACHE.get(farm_id)
        if hit and (now_m - hit[0]) < 45.0:
            return hit[1]

    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT
                EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='afimilk_lactation_daily') AS has_ld,
                EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='afimilk_rumination_history') AS has_rh,
                EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='afimilk_live_feed_status') AS has_feeds
            """
        )
        tbl_flags = dict(cur.fetchone() or {})
        has_ld = bool(tbl_flags.get("has_ld"))
        has_rh = bool(tbl_flags.get("has_rh"))
        has_feeds = bool(tbl_flags.get("has_feeds"))

        anoms_map: dict[str, dict] = {}
        if has_feeds:
            cur.execute("SELECT active_cows FROM afimilk_live_feed_status WHERE feed_key = 'HEALTH_ANOMALIES'")
            feed_row = cur.fetchone()
            for item in ((feed_row or {}).get("active_cows") or []):
                if item.get("farm_tag"):
                    anoms_map[str(item["farm_tag"])] = item

        cur.execute("""
            SELECT a.farm_tag,
                   MAX(e.event_date::date) AS last_dt,
                   MAX(TRIM(BOTH ' · ' FROM CONCAT_WS(' · ',
                       NULLIF(e.payload->'fields'->>'אבחנה', ''),
                       NULLIF(e.payload->'fields'->>'תרופה', '')
                   ))) AS label
            FROM events_ledger e
            JOIN animals a ON a.animal_uuid = e.animal_uuid
            WHERE e.event_date >= CURRENT_DATE - 7
              AND (
                COALESCE(e.payload->'fields'->>'אבחנה','') ~* 'עטין|mast|סומט|מסט'
                OR COALESCE(e.payload->'fields'->>'סיבת זימון','') ~* 'עטין|mast|סומט|מסט'
                OR COALESCE(e.payload->'fields'->>'תרופה','') ~* 'טרקסין|נורוצילין|מרבוסיל|סינולוקס|אורבנין|מאסטילק'
              )
            GROUP BY a.farm_tag
        """)
        recent_tx = {str(r["farm_tag"]): dict(r) for r in cur.fetchall()}

        ld_cte = (
            """
            SELECT animal_uuid, report_date, days_in_milk, milk_kg, fat_pct, protein_pct, lactose_pct, fpr, conductivity
            FROM afimilk_lactation_daily
            WHERE report_date >= CURRENT_DATE - 20
            """
            if has_ld
            else """
            SELECT NULL::uuid AS animal_uuid, NULL::date AS report_date, NULL::int AS days_in_milk,
                   NULL::numeric AS milk_kg, NULL::numeric AS fat_pct, NULL::numeric AS protein_pct,
                   NULL::numeric AS lactose_pct, NULL::numeric AS fpr, NULL::numeric AS conductivity
            WHERE FALSE
            """
        )
        rh_join = (
            "LEFT JOIN afimilk_rumination_history rh ON rh.animal_uuid = am.animal_uuid AND rh.report_date = d.report_date"
            if has_rh
            else "LEFT JOIN (SELECT NULL::uuid AS animal_uuid, NULL::date AS report_date, NULL::numeric AS daily_eating_min, NULL::numeric AS daily_rumination_min WHERE FALSE) rh ON FALSE"
        )

        cur.execute(f"""
            WITH latest_snap AS (
                SELECT DISTINCT ON (animal_uuid) animal_uuid,
                       event_date::date AS snap_dt,
                       NULLIF(payload->>'days_in_milk', '')::int AS snap_dim
                FROM events_ledger
                WHERE event_category = 'HERD_SNAPSHOT'
                  AND event_date >= CURRENT_DATE - 30
                ORDER BY animal_uuid, event_date DESC
            ),
            recent_dry AS (
                SELECT animal_uuid, MAX(event_date::date) AS last_dry_dt
                FROM events_ledger
                WHERE event_category = 'DRY_OFF'
                  AND event_date >= CURRENT_DATE - 14
                GROUP BY animal_uuid
            ),
            recent_calv AS (
                SELECT animal_uuid, MAX(event_date::date) AS last_calv_dt
                FROM events_ledger
                WHERE event_category = 'CALVING'
                  AND event_date >= CURRENT_DATE - 14
                GROUP BY animal_uuid
            ),
            active_milking AS (
                SELECT cms.animal_uuid, a.farm_tag, COALESCE(cms.current_group, 'ללא קבוצה') AS current_group,
                       cms.last_daily_yield, cms.last_milk_date, ls.snap_dim
                FROM cattle_master_state cms
                JOIN animals a ON a.animal_uuid = cms.animal_uuid
                LEFT JOIN latest_snap ls ON ls.animal_uuid = cms.animal_uuid
                LEFT JOIN recent_dry rd ON rd.animal_uuid = cms.animal_uuid
                LEFT JOIN recent_calv rc ON rc.animal_uuid = cms.animal_uuid
                WHERE cms.herd_status = 'ACTIVE'
                  AND cms.last_daily_yield > 0
                  AND cms.last_milk_date >= CURRENT_DATE - 2
                  AND COALESCE(cms.current_group, '') !~* 'יבש|עגלות|עגל|יונק|פיטום|לול|הכנה|חנאל|פריה'
                  AND (ls.animal_uuid IS NULL OR ls.snap_dim IS NOT NULL)
                  AND (
                      rd.last_dry_dt IS NULL
                      OR (ls.snap_dt IS NOT NULL AND rd.last_dry_dt < ls.snap_dt)
                      OR (rc.last_calv_dt IS NOT NULL AND rc.last_calv_dt >= rd.last_dry_dt)
                  )
            ),
            ld_recent AS ({ld_cte}),
            dm_daily AS (
                SELECT animal_uuid, report_date,
                       MAX(days_in_milk) AS days_in_milk,
                       SUM(daily_yield) FILTER (WHERE daily_yield IS NOT NULL) AS dm_milk_sum,
                       COUNT(daily_yield) FILTER (WHERE daily_yield IS NOT NULL) AS dm_slots,
                       AVG(CASE WHEN daily_protein > 0.05 AND daily_fat > 0.05 THEN daily_fat / daily_protein END) AS dm_fpr,
                       MAX(eating_minutes) AS eating_minutes,
                       MAX(rumination_minutes) AS rumination_minutes
                FROM afimilk_daily_metrics
                WHERE report_date >= CURRENT_DATE - 20
                GROUP BY animal_uuid, report_date
            ),
            combined_days AS (
                SELECT
                    am.animal_uuid,
                    d.report_date,
                    COALESCE(dm.days_in_milk, l.days_in_milk) AS days_in_milk,
                    CASE
                        WHEN dm.dm_milk_sum IS NOT NULL AND (
                            l.milk_kg IS NULL
                            OR (dm.dm_slots >= 2 AND dm.dm_milk_sum > l.milk_kg * 1.25)
                        ) THEN dm.dm_milk_sum
                        ELSE COALESCE(l.milk_kg, dm.dm_milk_sum)
                    END AS milk_kg,
                    l.fat_pct,
                    l.protein_pct,
                    l.lactose_pct,
                    COALESCE(
                        l.fpr,
                        CASE WHEN l.fat_pct > 0 AND l.protein_pct > 0 THEN l.fat_pct / l.protein_pct END,
                        dm.dm_fpr
                    ) AS fpr,
                    l.conductivity,
                    COALESCE(dm.eating_minutes, rh.daily_eating_min) AS eat_min,
                    COALESCE(dm.rumination_minutes, rh.daily_rumination_min) AS rum_min
                FROM active_milking am
                CROSS JOIN LATERAL (
                    SELECT report_date FROM ld_recent x WHERE x.animal_uuid = am.animal_uuid
                    UNION
                    SELECT report_date FROM dm_daily x WHERE x.animal_uuid = am.animal_uuid
                ) d
                LEFT JOIN ld_recent l ON l.animal_uuid = am.animal_uuid AND l.report_date = d.report_date
                LEFT JOIN dm_daily dm ON dm.animal_uuid = am.animal_uuid AND dm.report_date = d.report_date
                {rh_join}
            ),
            baseline AS (
                SELECT
                    animal_uuid,
                    AVG(milk_kg) FILTER (WHERE report_date BETWEEN CURRENT_DATE - 18 AND CURRENT_DATE - 4 AND milk_kg > 1) AS b_milk,
                    COUNT(milk_kg) FILTER (WHERE report_date BETWEEN CURRENT_DATE - 18 AND CURRENT_DATE - 4 AND milk_kg > 1) AS n_milk,
                    AVG(fat_pct) FILTER (WHERE report_date BETWEEN CURRENT_DATE - 18 AND CURRENT_DATE - 4 AND fat_pct > 0) AS b_fat,
                    COUNT(fat_pct) FILTER (WHERE report_date BETWEEN CURRENT_DATE - 18 AND CURRENT_DATE - 4 AND fat_pct > 0) AS n_fat,
                    AVG(protein_pct) FILTER (WHERE report_date BETWEEN CURRENT_DATE - 18 AND CURRENT_DATE - 4 AND protein_pct > 0) AS b_prot,
                    COUNT(protein_pct) FILTER (WHERE report_date BETWEEN CURRENT_DATE - 18 AND CURRENT_DATE - 4 AND protein_pct > 0) AS n_prot,
                    AVG(lactose_pct) FILTER (WHERE report_date BETWEEN CURRENT_DATE - 18 AND CURRENT_DATE - 4 AND lactose_pct > 0) AS b_lac,
                    COUNT(lactose_pct) FILTER (WHERE report_date BETWEEN CURRENT_DATE - 18 AND CURRENT_DATE - 4 AND lactose_pct > 0) AS n_lac,
                    AVG(fpr) FILTER (WHERE report_date BETWEEN CURRENT_DATE - 18 AND CURRENT_DATE - 4 AND fpr > 0) AS b_fpr,
                    COUNT(fpr) FILTER (WHERE report_date BETWEEN CURRENT_DATE - 18 AND CURRENT_DATE - 4 AND fpr > 0) AS n_fpr,
                    AVG(conductivity) FILTER (WHERE report_date BETWEEN CURRENT_DATE - 18 AND CURRENT_DATE - 4 AND conductivity > 0) AS b_cond,
                    COUNT(conductivity) FILTER (WHERE report_date BETWEEN CURRENT_DATE - 18 AND CURRENT_DATE - 4 AND conductivity > 0) AS n_cond,
                    AVG(eat_min) FILTER (WHERE report_date BETWEEN CURRENT_DATE - 18 AND CURRENT_DATE - 4 AND eat_min > 0) AS b_eat,
                    COUNT(eat_min) FILTER (WHERE report_date BETWEEN CURRENT_DATE - 18 AND CURRENT_DATE - 4 AND eat_min > 0) AS n_eat,
                    AVG(rum_min) FILTER (WHERE report_date BETWEEN CURRENT_DATE - 18 AND CURRENT_DATE - 4 AND rum_min > 0) AS b_rum,
                    COUNT(rum_min) FILTER (WHERE report_date BETWEEN CURRENT_DATE - 18 AND CURRENT_DATE - 4 AND rum_min > 0) AS n_rum
                FROM combined_days
                GROUP BY animal_uuid
            ),
            latest AS (
                SELECT
                    am.animal_uuid,
                    am.farm_tag,
                    am.current_group,
                    am.last_daily_yield,
                    am.last_milk_date,
                    (SELECT report_date FROM combined_days c WHERE c.animal_uuid = am.animal_uuid AND c.report_date >= CURRENT_DATE - 2 ORDER BY c.report_date DESC LIMIT 1) AS latest_date,
                    COALESCE(am.snap_dim, (SELECT days_in_milk FROM combined_days c WHERE c.animal_uuid = am.animal_uuid AND c.days_in_milk IS NOT NULL AND c.report_date >= CURRENT_DATE - 2 ORDER BY c.report_date DESC LIMIT 1)) AS dim,
                    (SELECT milk_kg FROM combined_days c WHERE c.animal_uuid = am.animal_uuid AND c.milk_kg > 0 AND c.report_date BETWEEN CURRENT_DATE - 2 AND CURRENT_DATE - 1 ORDER BY c.report_date DESC LIMIT 1) AS c_milk,
                    (SELECT fat_pct FROM combined_days c WHERE c.animal_uuid = am.animal_uuid AND c.fat_pct > 0 AND c.report_date >= CURRENT_DATE - 2 ORDER BY c.report_date DESC LIMIT 1) AS c_fat,
                    (SELECT protein_pct FROM combined_days c WHERE c.animal_uuid = am.animal_uuid AND c.protein_pct > 0 AND c.report_date >= CURRENT_DATE - 2 ORDER BY c.report_date DESC LIMIT 1) AS c_prot,
                    (SELECT lactose_pct FROM combined_days c WHERE c.animal_uuid = am.animal_uuid AND c.lactose_pct > 0 AND c.report_date >= CURRENT_DATE - 2 ORDER BY c.report_date DESC LIMIT 1) AS c_lac,
                    (SELECT fpr FROM combined_days c WHERE c.animal_uuid = am.animal_uuid AND c.fpr > 0 AND c.report_date >= CURRENT_DATE - 2 ORDER BY c.report_date DESC LIMIT 1) AS c_fpr,
                    (SELECT conductivity FROM combined_days c WHERE c.animal_uuid = am.animal_uuid AND c.conductivity > 0 AND c.report_date >= CURRENT_DATE - 2 ORDER BY c.report_date DESC LIMIT 1) AS c_cond,
                    (SELECT eat_min FROM combined_days c WHERE c.animal_uuid = am.animal_uuid AND c.eat_min > 0 AND c.report_date >= CURRENT_DATE - 2 ORDER BY c.report_date DESC LIMIT 1) AS c_eat,
                    (SELECT rum_min FROM combined_days c WHERE c.animal_uuid = am.animal_uuid AND c.rum_min > 0 AND c.report_date >= CURRENT_DATE - 2 ORDER BY c.report_date DESC LIMIT 1) AS c_rum
                FROM active_milking am
            )
            SELECT l.*, b.b_milk, b.n_milk, b.b_fat, b.n_fat, b.b_prot, b.n_prot,
                   b.b_lac, b.n_lac, b.b_fpr, b.n_fpr, b.b_cond, b.n_cond, b.b_eat, b.n_eat, b.b_rum, b.n_rum
            FROM latest l
            LEFT JOIN baseline b ON b.animal_uuid = l.animal_uuid
            WHERE l.latest_date IS NOT NULL
        """)
        rows = [dict(r) for r in cur.fetchall()]

        def _f(v):
            return float(v) if v is not None else None

        def _pct(c, b, n):
            if c is None or b is None or float(b) <= 0 or (n or 0) < 3:
                return None
            return round((float(c) - float(b)) / float(b) * 100.0, 1)

        def _diff(c, b, n):
            if c is None or b is None or (n or 0) < 3:
                return None
            return round(float(c) - float(b), 2)

        buckets: dict[str, list[dict]] = {"red": [], "yellow": [], "green": []}
        max_date = None

        for r in rows:
            tag = str(r["farm_tag"])
            ld = r.get("latest_date") or r.get("last_milk_date")
            if ld and (max_date is None or str(ld) > str(max_date)):
                max_date = str(ld)[:10]

            anom = anoms_map.get(tag)
            tx = recent_tx.get(tag)

            c_milk = _f(r.get("c_milk")) or _f(r.get("last_daily_yield"))
            c_fat = _f(r.get("c_fat"))
            c_prot = _f(r.get("c_prot"))
            c_lac = _f(r.get("c_lac"))
            c_fpr = _f(r.get("c_fpr"))
            c_cond = _f(r.get("c_cond"))
            c_eat = _f(r.get("c_eat"))
            c_rum = _f(r.get("c_rum"))

            d_milk = _pct(r.get("c_milk"), r.get("b_milk"), r.get("n_milk"))
            d_eat = _pct(c_eat, r.get("b_eat"), r.get("n_eat"))
            d_rum = _pct(c_rum, r.get("b_rum"), r.get("n_rum"))
            d_cond = _pct(c_cond, r.get("b_cond"), r.get("n_cond"))
            d_lac = _diff(c_lac, r.get("b_lac"), r.get("n_lac"))
            d_fat = _diff(c_fat, r.get("b_fat"), r.get("n_fat"))
            d_prot = _diff(c_prot, r.get("b_prot"), r.get("n_prot"))
            d_fpr = _diff(c_fpr, r.get("b_fpr"), r.get("n_fpr"))

            anom_cond = max(float(anom.get("cond_dev_1") or 0), float(anom.get("cond_dev_2") or 0)) if anom else 0.0
            anom_milk = float(anom.get("daily_yield_dev_pct") or 0) if anom else 0.0

            sig_eat = d_eat is not None and d_eat <= -15.0
            sig_lac = d_lac is not None and d_lac <= -0.15
            sig_lac_strong = d_lac is not None and d_lac <= -0.20
            sig_fpr = (d_fpr is not None and d_fpr >= 0.10) or (d_fat is not None and d_fat >= 0.25)
            sig_cond = (d_cond is not None and d_cond >= 8.0) or (anom_cond >= 8.0)
            sig_milk = (d_milk is not None and d_milk <= -15.0) or (anom_milk <= -20.0)
            sig_rum = d_rum is not None and d_rum <= -15.0

            eff_cond = max(d_cond if d_cond is not None else -999.0, anom_cond if anom else -999.0)
            eff_milk = min(d_milk if d_milk is not None else 999.0, anom_milk if anom else 999.0)

            reasons: list[str] = []
            if sig_eat:
                reasons.append(f"אכילה {d_eat:+.0f}%")
            if sig_lac:
                reasons.append(f"לקטוז {d_lac:+.2f}%")
            if sig_fpr:
                reasons.append(f"שומן/FPR {(d_fat or 0):+.2f}/{(d_fpr or 0):+.2f}")
            if sig_cond:
                reasons.append(f"מוליכות {eff_cond:+.0f}%")
            if sig_milk:
                reasons.append(f"חלב {eff_milk:+.0f}%")
            if sig_rum:
                reasons.append(f"הע״ג {d_rum:+.0f}%")
            if anom:
                reasons.append("חריגת AfiFarm")
            if tx:
                reasons.append(f"בטיפול ({tx['last_dt']})")

            n_bio = sum([sig_eat, sig_lac, sig_fpr, sig_cond, sig_milk, sig_rum])
            is_red = (
                (sig_eat and sig_lac and sig_fpr)
                or (sig_cond and (sig_lac or sig_milk or sig_eat))
                or (sig_lac_strong and sig_milk)
                or (n_bio >= 4)
            )
            is_yellow = (not is_red) and (
                (sig_lac and (sig_fpr or sig_eat or sig_rum or sig_milk))
                or (sig_eat and sig_fpr)
                or (sig_cond and sig_fpr)
                or (anom is not None and sig_milk)
                or (tx is not None)
            )
            tier = "red" if is_red else ("yellow" if is_yellow else "green")

            severity = round(
                n_bio * 20
                + (35 if is_red else (12 if is_yellow else 0))
                + (max(0.0, -(d_lac or 0.0)) * 40.0)
                + (max(0.0, -(d_eat or 0.0)) * 0.6)
                + (max(0.0, eff_cond if eff_cond > -100 else 0.0) * 1.2)
                + (max(0.0, -(eff_milk if eff_milk < 100 else 0.0)) * 0.5)
                + (15.0 if anom else 0.0),
                1,
            )

            buckets[tier].append(
                {
                    "farm_tag": tag,
                    "current_group": r.get("current_group") or "ללא קבוצה",
                    "dim": int(r["dim"]) if r.get("dim") is not None else None,
                    "tier": tier,
                    "severity_score": severity,
                    "reasons": reasons,
                    "treated_recently": bool(tx),
                    "has_afifarm_anom": bool(anom),
                    "milk_kg": round(c_milk, 1) if c_milk is not None else None,
                    "d_milk_pct": d_milk,
                    "eat_min": round(c_eat) if c_eat is not None else None,
                    "d_eat_pct": d_eat,
                    "rum_min": round(c_rum) if c_rum is not None else None,
                    "d_rum_pct": d_rum,
                    "fat_pct": round(c_fat, 2) if c_fat is not None else None,
                    "d_fat": d_fat,
                    "prot_pct": round(c_prot, 2) if c_prot is not None else None,
                    "d_prot": d_prot,
                    "lactose_pct": round(c_lac, 2) if c_lac is not None else None,
                    "d_lac": d_lac,
                    "fpr": round(c_fpr, 2) if c_fpr is not None else None,
                    "d_fpr": d_fpr,
                    "conductivity": round(c_cond, 2) if c_cond is not None else None,
                    "d_cond_pct": round(eff_cond, 1) if eff_cond > -100 else d_cond,
                    "latest_date": str(ld)[:10] if ld else None,
                }
            )

        total_milking = len(rows)

        def _avg(lst: list[dict], key: str, digits: int = 2):
            vals = [x[key] for x in lst if x.get(key) is not None]
            return round(sum(vals) / len(vals), digits) if vals else None

        tiers_out: dict[str, dict] = {}
        for k in ("red", "yellow", "green"):
            lst = buckets[k]
            lst.sort(key=lambda x: (-x["severity_score"], int(x["farm_tag"]) if x["farm_tag"].isdigit() else 999999, x["farm_tag"]))
            treated_cnt = sum(1 for x in lst if x["treated_recently"])
            cnt = len(lst)
            tiers_out[k] = {
                "count": cnt,
                "pct": round(cnt / total_milking * 100.0, 1) if total_milking > 0 else 0.0,
                "treated_count": treated_cnt,
                "untreated_count": cnt - treated_cnt,
                "stats": {
                    "avg_milk_kg": _avg(lst, "milk_kg", 1),
                    "avg_milk_delta_pct": _avg(lst, "d_milk_pct", 1),
                    "avg_eat_min": _avg(lst, "eat_min", 0),
                    "avg_eat_delta_pct": _avg(lst, "d_eat_pct", 1),
                    "avg_lac_pct": _avg(lst, "lactose_pct", 2),
                    "avg_lac_delta": _avg(lst, "d_lac", 2),
                    "avg_fat_delta": _avg(lst, "d_fat", 2),
                    "avg_fpr": _avg(lst, "fpr", 2),
                    "avg_cond_delta_pct": _avg(lst, "d_cond_pct", 1),
                },
                "cows": lst,
            }

        suspect_total = tiers_out["red"]["count"] + tiers_out["yellow"]["count"]
        untreated_suspect = tiers_out["red"]["untreated_count"] + tiers_out["yellow"]["untreated_count"]
        payload = {
            "farm_id": farm_id,
            "as_of_date": max_date,
            "total_milking": total_milking,
            "suspect_total": suspect_total,
            "suspect_pct": round(suspect_total / total_milking * 100.0, 1) if total_milking > 0 else 0.0,
            "untreated_suspect_count": untreated_suspect,
            "tiers": tiers_out,
        }
        with _MASTITIS_TRAFFIC_CACHE_LOCK:
            now_s = time.monotonic()
            _prune_cache_dict(_MASTITIS_TRAFFIC_CACHE, now_s, max_entries=8, ttl_sec=45.0)
            _MASTITIS_TRAFFIC_CACHE[farm_id] = (now_s, payload)
        return payload
    finally:
        conn.close()


@app.get("/api/farms/{farm_id}/lameness-traffic-light")
def get_lameness_traffic_light(farm_id: str, request: Request):
    """Lameness traffic-light dashboard from CattleEye mobility + NOA hoof-trim history.

    Red tier (mobility >= 70 or avg_3d >= 75) is split into two clinical sub-groups:
      - red_worsening: recent negative deterioration (trend_3d >= 5 or rise_4d >= 8)
      - red_stable: persistently high/chronic lameness without sharp recent spike
    """
    require_farm_access(request, farm_id, allow_viewer=True)
    now_mono = time.monotonic()
    with _LAMENESS_TRAFFIC_CACHE_LOCK:
        hit = _LAMENESS_TRAFFIC_CACHE.get(farm_id)
        if hit and (now_mono - hit[0]) < 45.0:
            return hit[1]

    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        analytics = _compute_cattleeye_analytics(cur)
        as_of_str = analytics.get("as_of_date")
        all_latest = analytics.get("all_latest") or []

        def _empty_tier() -> dict:
            return {
                "count": 0,
                "pct": 0.0,
                "trimmed_count": 0,
                "untrimmed_count": 0,
                "stats": {
                    "avg_mobility": None,
                    "avg_trend_3d": None,
                    "avg_rise_4d": None,
                    "avg_bcs": None,
                },
                "cows": [],
            }

        if not as_of_str:
            from backend.cattleeye_client import farm_has_cattleeye

            payload = {
                "farm_id": farm_id,
                "has_cattleeye": farm_has_cattleeye(farm_id, cur),
                "as_of_date": None,
                "total_observed": 0,
                "red_total": 0,
                "red_pct": 0.0,
                "worsening_count": 0,
                "stable_count": 0,
                "untrimmed_red_count": 0,
                "tiers": {k: _empty_tier() for k in ("red_worsening", "red_stable", "red", "yellow", "green")},
            }
            with _LAMENESS_TRAFFIC_CACHE_LOCK:
                now_s = time.monotonic()
                _prune_cache_dict(_LAMENESS_TRAFFIC_CACHE, now_s, max_entries=8, ttl_sec=45.0)
                _LAMENESS_TRAFFIC_CACHE[farm_id] = (now_s, payload)
            return payload

        as_of_dt = date.fromisoformat(as_of_str[:10])
        recent_rows: list[dict] = []
        for r in all_latest:
            obs_str = r.get("observed_date")
            mob = r.get("mobility_score")
            if not obs_str or mob is None:
                continue
            try:
                obs_dt = date.fromisoformat(obs_str[:10])
            except ValueError:
                continue
            if (as_of_dt - obs_dt).days <= 7:
                recent_rows.append(r)

        buckets: dict[str, list[dict]] = {
            "red_worsening": [],
            "red_stable": [],
            "red": [],
            "yellow": [],
            "green": [],
        }

        for r in recent_rows:
            mob = float(r["mobility_score"])
            avg3 = float(r["avg_3d"]) if r.get("avg_3d") is not None else None
            tr3 = float(r["trend_3d"]) if r.get("trend_3d") is not None else None
            r4 = float(r["rise_4d"]) if r.get("rise_4d") is not None else None
            is_worsening = bool((tr3 is not None and tr3 >= 5.0) or (r4 is not None and r4 >= 8.0))
            is_red = bool(mob >= 70.0 or (avg3 is not None and avg3 >= 75.0))
            is_yellow = bool(
                not is_red
                and (
                    mob >= 60.0
                    or (mob >= 40.0 and ((r4 is not None and r4 >= 10.0) or (tr3 is not None and tr3 >= 10.0)))
                )
            )

            reasons: list[str] = []
            if mob >= 75.0:
                reasons.append(f"צליעה חמורה ({int(round(mob))})")
            elif mob >= 70.0:
                reasons.append(f"צליעה גבוהה ({int(round(mob))})")
            elif mob >= 60.0:
                reasons.append(f"ניידות במעקב ({int(round(mob))})")
            elif mob >= 40.0 and ((r4 is not None and r4 >= 10.0) or (tr3 is not None and tr3 >= 10.0)):
                reasons.append(f"תשומת לב עם קפיצה ({int(round(mob))})")

            if tr3 is not None and tr3 >= 5.0:
                reasons.append(f"מגמה +{tr3:.1f} ב-3 ימים")
            if r4 is not None and r4 >= 8.0:
                reasons.append(f"עלייה +{r4:.0f} ב-4 ימים")
            if r.get("vet_watch_reason"):
                reasons.append("מעקב וטרינר כרוני")
            if r.get("recently_trimmed"):
                reasons.append(f"טולפה ב-{r.get('last_trim_date')}")

            red_subgroup = None
            if is_red:
                red_subgroup = "red_worsening" if is_worsening else "red_stable"
                tier = red_subgroup
            elif is_yellow:
                tier = "yellow"
            else:
                tier = "green"

            item = {
                "farm_tag": str(r.get("farm_tag") or ""),
                "current_group": r.get("current_group") or "—",
                "observed_date": r.get("observed_date"),
                "mobility_score": round(mob, 1),
                "avg_3d": round(avg3, 1) if avg3 is not None else None,
                "trend_3d": round(tr3, 1) if tr3 is not None else None,
                "rise_4d": round(r4, 1) if r4 is not None else None,
                "bcs": round(float(r["bcs"]), 2) if r.get("bcs") is not None else None,
                "bcs_delta_3d": r.get("bcs_delta_3d"),
                "last_trim_date": r.get("last_trim_date"),
                "days_since_trim": r.get("days_since_trim"),
                "recently_trimmed": bool(r.get("recently_trimmed")),
                "is_urgent": bool(r.get("is_urgent")),
                "is_improving": bool(r.get("is_improving")),
                "vet_watch_reason": r.get("vet_watch_reason"),
                "red_subgroup": red_subgroup,
                "tier": tier,
                "reasons": reasons,
            }

            if is_red:
                buckets[red_subgroup].append(item)
                buckets["red"].append(item)
            elif is_yellow:
                buckets["yellow"].append(item)
            else:
                buckets["green"].append(item)

        total_observed = len(recent_rows)

        def _avg(lst: list[dict], key: str, digits: int = 1):
            vals = [x[key] for x in lst if x.get(key) is not None]
            return round(sum(vals) / len(vals), digits) if vals else None

        tiers_out: dict[str, dict] = {}
        for k in ("red_worsening", "red_stable", "red", "yellow", "green"):
            lst = buckets[k]
            if k == "red_worsening":
                lst.sort(key=lambda x: (-(max(x.get("trend_3d") or -999, x.get("rise_4d") or -999)), -(x["mobility_score"] or 0), x["farm_tag"]))
            else:
                lst.sort(key=lambda x: (-(x["mobility_score"] or 0), -(x.get("trend_3d") or -999), x["farm_tag"]))
            trimmed_cnt = sum(1 for x in lst if x["recently_trimmed"])
            cnt = len(lst)
            tiers_out[k] = {
                "count": cnt,
                "pct": round(cnt / total_observed * 100.0, 1) if total_observed > 0 else 0.0,
                "trimmed_count": trimmed_cnt,
                "untrimmed_count": cnt - trimmed_cnt,
                "stats": {
                    "avg_mobility": _avg(lst, "mobility_score", 1),
                    "avg_trend_3d": _avg(lst, "trend_3d", 1),
                    "avg_rise_4d": _avg(lst, "rise_4d", 1),
                    "avg_bcs": _avg(lst, "bcs", 2),
                },
                "cows": lst,
            }

        red_total = tiers_out["red"]["count"]
        payload = {
            "farm_id": farm_id,
            "has_cattleeye": True,
            "as_of_date": as_of_str,
            "total_observed": total_observed,
            "red_total": red_total,
            "red_pct": round(red_total / total_observed * 100.0, 1) if total_observed > 0 else 0.0,
            "worsening_count": tiers_out["red_worsening"]["count"],
            "stable_count": tiers_out["red_stable"]["count"],
            "untrimmed_red_count": tiers_out["red"]["untrimmed_count"],
            "tiers": tiers_out,
        }
        with _LAMENESS_TRAFFIC_CACHE_LOCK:
            _LAMENESS_TRAFFIC_CACHE[farm_id] = (time.monotonic(), payload)
        return payload
    finally:
        conn.close()


@app.get("/api/farms/{farm_id}/onboarding-status")
def get_onboarding_status(farm_id: str, request: Request, x_api_key: str | None = Header(default=None)):
    if not is_trusted_local_or_agent_request(request, x_api_key, farm_id):
        require_farm_access(request, farm_id, allow_viewer=False)
    conn = get_db_conn(farm_id)
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT COUNT(*) AS cnt, MAX(ingested_at) AS last_at, MAX(file_name) AS last_file
            FROM ingestions_log
            WHERE file_type = 'NOA_HERD_ALL' AND status = 'VERIFIED'
        """)
        herd_all = dict(cur.fetchone())
        cur.execute("""
            SELECT COUNT(*) AS cnt
            FROM ingestions_log
            WHERE file_type = 'NOA_HERD' AND status = 'VERIFIED'
        """)
        herd_daily = dict(cur.fetchone())
        done = bool((herd_all.get("cnt") or 0) > 0)
        return {
            "farm_id": farm_id,
            "herd_all_bootstrap_done": done,
            "farm_ready": done,
            "herd_all_verified_count": herd_all.get("cnt") or 0,
            "herd_all_last_file": herd_all.get("last_file"),
            "herd_all_last_ingested_at": herd_all.get("last_at"),
            "herd_daily_verified_count": herd_daily.get("cnt") or 0,
        }
    finally:
        conn.close()


class ChatAttachment(BaseModel):
    mime_type: str = "image/jpeg"
    data_base64: str
    name: str | None = None


class AskRequest(BaseModel):
    question: str = ""
    session_id: str | None = None
    channel: str = "web"
    attachments: list[ChatAttachment] = []
    studio_mode: bool = False
    provider: str | None = None
    app_context: dict | None = None
    lang: str | None = None


@app.get("/api/chat/providers")
def get_chat_providers(request: Request):
    user = get_current_user(request)
    from backend.chat_engine_v2 import get_configured_providers, resolve_active_chat_engine

    role = str((user or {}).get("role") or "")
    can_select_model = role == "super_admin"
    return {
        "engine": resolve_active_chat_engine(),
        "can_select_model": can_select_model,
        "role": role,
        "providers": get_configured_providers() if can_select_model else [],
    }


class FarmBrandingBody(BaseModel):
    logo_data_url: str | None = None


_SAFE_BRAND_IMAGE_RE = re.compile(r"^data:image/(?:png|jpeg|jpg|webp|gif);base64,[A-Za-z0-9+/=]+$")


@app.get("/api/farms/{farm_id}/branding")
def get_farm_branding(farm_id: str, request: Request):
    fid = (farm_id or "").strip()
    if fid == "320013":
        fid = "0320013"
    if fid.upper() == "MAIN":
        _require_super_admin(request)
        return {
            "farm_id": "MAIN",
            "farm_name": "בקאי ראשי — כל הרפתות",
            "logo_data_url": None,
            "can_edit": False,
        }
    user = require_farm_access(request, fid, allow_viewer=True, allow_worker=True)
    fm = _get_farm_meta(fid) or {}
    return {
        "farm_id": fid,
        "farm_name": fm.get("farm_name") or f"משק {fid}",
        "logo_data_url": fm.get("logo_data_url"),
        "can_edit": isinstance(user, dict) and user.get("role") in ("super_admin", "farm_admin"),
    }


@app.post("/api/farms/{farm_id}/branding")
def update_farm_branding(farm_id: str, body: FarmBrandingBody, request: Request):
    fid = (farm_id or "").strip()
    if fid == "320013":
        fid = "0320013"
    if fid.upper() == "MAIN":
        raise HTTPException(status_code=400, detail="לא ניתן להעלות לוגו למצב MAIN")
    require_farm_access(request, fid, allow_viewer=False, allow_worker=False)
    logo = (body.logo_data_url or "").strip() or None
    if logo is not None:
        if len(logo) > 600_000 or not _SAFE_BRAND_IMAGE_RE.match(logo):
            raise HTTPException(status_code=400, detail="יש להעלות תמונה תקינה (PNG / JPG / WEBP / GIF) עד 450KB")
    conn = get_core_conn()
    try:
        ensure_auth_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE farms SET logo_data_url = %s WHERE farm_id = %s RETURNING farm_id, farm_name, logo_data_url",
                (logo, fid),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="משק לא נמצא")
        conn.commit()
    finally:
        conn.close()
    invalidate_farm_cache(fid)
    return {"ok": True, "farm_id": row["farm_id"], "farm_name": row["farm_name"], "logo_data_url": row["logo_data_url"], "can_edit": True}


class CreateSessionRequest(BaseModel):
    title: str | None = None


@app.get("/api/farms/{farm_id}/chat/sessions")
def get_farm_chat_sessions(farm_id: str, request: Request, days: int = 0, scope: str = "mine"):
    user = require_farm_access(request, farm_id, allow_viewer=True)
    own = chat_owner_from_user(user)
    if own["is_admin"] and str(scope or "").lower() == "all":
        sessions = list_chat_sessions(farm_id=farm_id, days=days, limit=200)
    else:
        sessions = list_chat_sessions(
            farm_id=farm_id,
            days=days,
            owner_key=own["owner_key"],
            include_legacy=own["is_admin"],
        )
    return {"farm_id": farm_id, "days": days, "scope": scope, "sessions": sessions}


@app.post("/api/farms/{farm_id}/chat/sessions")
def create_farm_chat_session(farm_id: str, request: Request, req: CreateSessionRequest | None = None):
    user = require_farm_access(request, farm_id, allow_viewer=True)
    own = chat_owner_from_user(user)
    sess = create_chat_session(
        farm_id=farm_id,
        title=(req.title if req else None),
        owner_key=own["owner_key"],
        owner_label=own["owner_label"],
    )
    return {"farm_id": farm_id, "session": sess}


def _resolve_owned_chat_session(farm_id: str, user: dict, session_id: str | None, question: str | None) -> str:
    """Return a session_id the current user may write to; otherwise create a fresh private session for them."""
    own = chat_owner_from_user(user)
    if session_id and chat_session_access(
        farm_id, session_id, own["owner_key"], include_legacy=own["is_admin"], all_owners=False
    ):
        return str(session_id)
    sess = create_chat_session(
        farm_id=farm_id,
        title=(str(question or "").strip()[:60] or "שיחה חדשה"),
        owner_key=own["owner_key"],
        owner_label=own["owner_label"],
    )
    return str(sess["session_id"])


@app.get("/api/farms/{farm_id}/chat/sessions/{session_id}")
def get_farm_chat_session_detail(
    farm_id: str,
    session_id: str,
    request: Request,
    days: int = 0,
    limit: int = 120,
    after_seq: int = 0,
    before_seq: int = 0,
):
    user = require_farm_access(request, farm_id, allow_viewer=True)
    own = chat_owner_from_user(user)
    if not chat_session_access(
        farm_id, session_id, own["owner_key"], include_legacy=own["is_admin"], all_owners=own["is_admin"]
    ):
        raise HTTPException(status_code=404, detail="Chat session not found")
    detail = get_chat_session_messages(
        farm_id=farm_id,
        session_id=session_id,
        days=days,
        limit=limit,
        after_seq=after_seq,
        before_seq=before_seq,
    )
    if not detail:
        raise HTTPException(status_code=404, detail="Chat session not found")
    return {"farm_id": farm_id, **detail}


@app.delete("/api/farms/{farm_id}/chat/sessions/{session_id}")
def delete_farm_chat_session(farm_id: str, session_id: str, request: Request):
    user = require_farm_access(request, farm_id, allow_viewer=False)
    own = chat_owner_from_user(user)
    if not chat_session_access(
        farm_id, session_id, own["owner_key"], include_legacy=own["is_admin"], all_owners=own["is_admin"]
    ):
        raise HTTPException(status_code=404, detail="Chat session not found")
    deleted = delete_chat_session(farm_id=farm_id, session_id=session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Chat session not found")
    return {"ok": True, "farm_id": farm_id, "session_id": session_id}


class ChatTranscribeBody(BaseModel):
    audio_base64: str
    mime_type: str | None = "audio/webm"
    lang: str | None = "he"


@app.post("/api/farms/{farm_id}/chat/transcribe")
def transcribe_farm_chat_audio(farm_id: str, body: ChatTranscribeBody, request: Request):
    require_farm_access(request, farm_id, allow_viewer=True, allow_worker=True)
    import httpx
    from urllib.parse import urlunparse
    from backend.vet_api import _clean_audio_mime, GEMINI_VET_MODELS, _SILENT_TRANSCRIPT_MARKERS

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise HTTPException(status_code=503, detail="GEMINI_API_KEY missing")
    b64_clean = body.audio_base64.split(",", 1)[-1].strip()
    if not b64_clean:
        raise HTTPException(status_code=400, detail="Empty audio payload")

    lang_hint = {"he": "עברית (Hebrew)", "en": "English", "th": "Thai", "ml": "Malayalam"}.get(
        (body.lang or "he").lower(), "עברית (Hebrew)"
    )
    prompt = (
        f"תמלל במדויק רק דיבור אנושי ברור בהקלטת האודיו של שיחה עם יועץ רפת חלב בשפה {lang_hint}. "
        "סנן רעשי רקע של רפת, מכון חליבה, טרקטור, מאווררים או רוח. "
        "זהה והאיית נכון מונחי רפת ובקאי נפוצים: בקאי (BakAI), נעה (NOA), אפימילק (Afimilk), קאטלאיי (CattleEye), "
        "חמ\"מ (ECM), תחלובה, מבכירה, מבכירות, ימ\"ח (DIM), סומטיים / רת\"ס (SCC), קטוזיס, חמצת, אצירת שליה, "
        "דלקת רחם, דלקת עטין, מוליכות, העלאת גרה, טילוף, נטלפה, יבשות, חולבות, יונקים, קולוסטרום, בריקס, "
        "הזרעה, זרמה ממוינת, שידוך, שארות, המלטה, ייבוש, פרומפט. "
        "אל תמציא ואל תנחש מילים שלא נשמעו בבירור. "
        "אם ההקלטה שקטה או מכילה רק רעש רקע — החזר בדיוק: [SILENT]. "
        "החזר אך ורק את הטקסט המדובר הנקי ללא חותמות זמן, ללא גרשיים וללא הסברים."
    )
    payload = {
        "contents": [{"role": "user", "parts": [
            {"inlineData": {"mimeType": _clean_audio_mime(body.mime_type), "data": b64_clean}},
            {"text": prompt},
        ]}],
        "generationConfig": {"temperature": 0.0},
    }
    headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}
    last_err = ""
    for mpath in GEMINI_VET_MODELS:
        url = urlunparse(("https", "generativelanguage.googleapis.com", f"/v1beta/{mpath}:generateContent", "", "", ""))
        try:
            r = httpx.post(url, headers=headers, json=payload, timeout=22)
            if r.status_code == 200:
                data = r.json()
                cands = data.get("candidates") or []
                parts_out = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
                txt = "".join(
                    str(p.get("text") or "")
                    for p in parts_out
                    if isinstance(p, dict) and p.get("text") and not p.get("thought")
                ).strip()
                txt = re.sub(r"\[?\b\d{1,2}:\d{2}(?::\d{2})?\]?", "", txt).strip()
                low = txt.lower()
                if (
                    low in _SILENT_TRANSCRIPT_MARKERS
                    or "[silent]" in low
                    or "the quick brown fox jumps over the lazy dog" in low
                ):
                    txt = ""
                return {"ok": True, "text": txt, "model": mpath}
            last_err = f"HTTP {r.status_code}: {r.text[:160]}"
        except Exception as exc:
            last_err = str(exc)
    raise HTTPException(status_code=503, detail=f"Transcription failed: {last_err}")


@app.post("/api/farms/{farm_id}/ask")
@app.post("/api/farms/{farm_id}/chat")
def ask_farm_agent(farm_id: str, req: AskRequest, request: Request):
    user = require_farm_access(request, farm_id, allow_viewer=True)
    atts = [a.model_dump() for a in (req.attachments or [])]
    if not (req.question or "").strip() and not atts:
        raise HTTPException(status_code=400, detail="נא להזין שאלה או לצרף תמונה.")
    try:
        eff_sid = _resolve_owned_chat_session(farm_id, user, req.session_id, req.question)
        own = chat_owner_from_user(user)
        user_role_str = user.get("role") if isinstance(user, dict) else None
        eff_provider = req.provider if user_role_str == "super_admin" else None
        result = ask_bakai_chat(
            question=req.question,
            farm_id=farm_id,
            session_id=eff_sid,
            channel=req.channel,
            attachments=atts,
            user_role=user_role_str,
            studio_mode=bool(req.studio_mode),
            provider=eff_provider,
            app_context=req.app_context,
            lang=req.lang,
            owner_key=own["owner_key"],
        )
        return {"farm_id": farm_id, "question": req.question, **result}
    except Exception as exc:
        logging.exception("Chat endpoint failed for farm %s: %s", farm_id, exc)
        return {
            "farm_id": farm_id,
            "question": req.question,
            "session_id": req.session_id,
            "answer": "מצטער, העיבוד נקטע זמנית לפני שהושלם. נא לשלוח את השאלה שוב ואשמח להשיב מיד.",
            "tools_used": [],
            "recoverable": True,
            "retry_question": req.question,
        }


@app.post("/api/farms/{farm_id}/chat/stream")
@app.post("/api/farms/{farm_id}/ask/stream")
def ask_farm_agent_stream(farm_id: str, req: AskRequest, request: Request):
    user = require_farm_access(request, farm_id, allow_viewer=True)
    atts = [a.model_dump() for a in (req.attachments or [])]
    if not (req.question or "").strip() and not atts:
        raise HTTPException(status_code=400, detail="נא להזין שאלה או לצרף תמונה.")

    ev_q: queue.Queue = queue.Queue()
    _SENTINEL = object()
    eff_sid = _resolve_owned_chat_session(farm_id, user, req.session_id, req.question)
    own = chat_owner_from_user(user)
    user_role_str = user.get("role") if isinstance(user, dict) else None
    eff_provider = req.provider if user_role_str == "super_admin" else None

    def _worker() -> None:
        try:
            res = ask_bakai_chat(
                question=req.question,
                farm_id=farm_id,
                session_id=eff_sid,
                channel=req.channel,
                attachments=atts,
                user_role=user_role_str,
                studio_mode=bool(req.studio_mode),
                on_event=lambda ev: ev_q.put(ev),
                provider=eff_provider,
                app_context=req.app_context,
                lang=req.lang,
                owner_key=own["owner_key"],
            )
            # Fallback done if ask_bakai_chat returned before emitting done
            if not isinstance(res, dict):
                ev_q.put({"type": "done", "payload": {"farm_id": farm_id, "question": req.question}})
        except Exception as exc:
            logging.exception("Streaming chat failed for farm %s: %s", farm_id, exc)
            ev_q.put({
                "type": "done",
                "payload": {
                    "farm_id": farm_id,
                    "question": req.question,
                    "session_id": eff_sid,
                    "answer": "מצטער, העיבוד נקטע זמנית לפני שהושלם. נא לשלוח את השאלה שוב ואשמח להשיב מיד.",
                    "tools_used": [],
                    "recoverable": True,
                    "retry_question": req.question,
                },
            })
        finally:
            ev_q.put(_SENTINEL)

    threading.Thread(target=_worker, daemon=True).start()

    def _sse_gen():
        yield f"data: {json.dumps({'type': 'status', 'text': 'מתחבר למוח בקאי...'}, ensure_ascii=False)}\n\n"
        while True:
            try:
                item = ev_q.get(timeout=8.0)
            except queue.Empty:
                yield ": keepalive\n\n"
                continue
            if item is _SENTINEL:
                break
            yield f"data: {json.dumps(item, ensure_ascii=False, default=str)}\n\n"
            if isinstance(item, dict) and item.get("type") == "chunk":
                time.sleep(0.015)

    return StreamingResponse(
        _sse_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


class ReportFromTextRequest(BaseModel):
    title: str = "דוח BakAI-II"
    markdown_content: str


@app.post("/api/farms/{farm_id}/reports/from-text")
def create_report_from_text(farm_id: str, req: ReportFromTextRequest, request: Request):
    require_farm_access(request, farm_id, allow_viewer=True)
    summary, sections = parse_markdown_to_sections(req.markdown_content)
    rec = save_report(
        farm_id=farm_id,
        title=req.title or "דוח BakAI-II",
        summary=summary,
        sections=sections,
        report_kind="chat_export",
    )
    rid = rec["report_id"]
    st = rec.get("share_token") or ""
    sq = f"share={quote(st, safe='')}" if st else ""
    base = f"/api/farms/{farm_id}/reports/{rid}"
    return {
        "report_id": rid,
        "view_url": f"{base}/view" + (f"?{sq}" if sq else ""),
        "docx_url": f"{base}/download?format=docx" + (f"&{sq}" if sq else ""),
        "html_url": f"{base}/download?format=html" + (f"&{sq}" if sq else ""),
        "csv_url": f"{base}/download?format=csv" + (f"&{sq}" if sq else ""),
    }


def _short_group(grp: object) -> str:
    """Shorten NOA group labels so per-cow table rows stay on a single compact line."""
    s = " ".join(str(grp or "").split()).strip()
    if not s:
        return "—"
    if s.startswith("חולבות"):
        tail = s[len("חולבות"):].strip()
        if tail.isdigit():
            return f"ח{tail}"
    fixed = {
        "חולבות": "חול׳",
        "יבשות": "יב׳",
        "עגלות הרות": "עג.הר",
        "לול ישן": "לול",
        "פיטום": "פיט׳",
        "יונקים": "יונק׳",
        "יונקים - ישן": "יונק.י",
        "EXITED": "יצאה",
    }
    return fixed.get(s, s)


@app.get("/api/farms/{farm_id}/reports/drilldown")
def drilldown_report_view(
    farm_id: str,
    request: Request,
    metric: str = "active_herd",
    group: str | None = None,
    farm_tag: str | None = None,
    search: str | None = None,
    herd_status: str = "ACTIVE",
    days: int = 7,
):
    """Generate and render a full-page detailed breakdown for any opening-screen metric or cow milk history."""
    require_farm_access(request, farm_id, allow_viewer=True)
    m = metric.strip().lower()
    conn = get_db_conn(farm_id)
    title = "פירוט נתונים"
    subtitle = ""
    summary = ""
    sections: list[dict] = []

    try:
        cur = conn.cursor()
        if m in ("active_herd", "milking", "exited", "milk_ranking", "marked_for_exit", "needs_review", "group_animals", "filtered_animals"):
            where = []
            params: list = []
            if m == "exited" or (herd_status and herd_status.upper() == "EXITED"):
                where.append("cms.herd_status = 'EXITED'")
            elif herd_status and herd_status.upper() != "ALL":
                where.append("cms.herd_status = 'ACTIVE'")

            if m in ("milking", "milk_ranking"):
                where.append("(cms.last_daily_yield > 0 OR cms.weekly_ecm > 0 OR cms.current_group LIKE 'חולבות%%')")
            if m == "marked_for_exit":
                where.append("cms.marked_for_exit = TRUE")
            if m == "needs_review":
                where.append("cms.needs_review = TRUE")
            if group:
                where.append("cms.current_group = %s")
                params.append(group)
            if search and search.strip():
                term = f"%{search.strip()}%"
                where.append("(a.farm_tag ILIKE %s OR COALESCE(a.gov_id, '') ILIKE %s)")
                params.extend([term, term])

            where_sql = ("WHERE " + " AND ".join(where)) if where else ""
            order_sql = (
                "COALESCE(cms.weekly_ecm, cms.last_daily_yield, -1) DESC, a.farm_tag ASC"
                if m in ("milk_ranking", "milking")
                else "cms.marked_for_exit DESC, COALESCE(cms.weekly_ecm, -1) DESC, a.farm_tag ASC"
            )
            cur.execute(f"""
                WITH latest_snap AS (
                    SELECT DISTINCT ON (animal_uuid)
                        animal_uuid,
                        NULLIF(payload->>'lactation', '')::int AS lactation,
                        NULLIF(payload->>'days_in_milk', '')::int AS days_in_milk,
                        NULLIF(payload->>'days_pregnant', '')::int AS days_pregnant,
                        NULLIF(payload->>'days_since_insemination', '')::int AS days_since_insemination,
                        NULLIF(payload->>'last_insemination_no', '')::int AS last_insemination_no
                    FROM events_ledger
                    WHERE event_category = 'HERD_SNAPSHOT'
                    ORDER BY animal_uuid, event_date DESC
                )
                SELECT
                    a.farm_tag,
                    COALESCE(a.gov_id, '—') AS gov_id,
                    cms.herd_status,
                    COALESCE(cms.current_group, '—') AS current_group,
                    COALESCE(ls.lactation::text, '—') AS lactation,
                    COALESCE(ls.days_in_milk::text, '—') AS days_in_milk,
                    COALESCE(ls.days_pregnant, 0) AS days_pregnant,
                    COALESCE(ls.days_since_insemination, 0) AS days_since_insemination,
                    COALESCE(ls.last_insemination_no, 0) AS last_insemination_no,
                    ROUND(cms.weekly_ecm, 1) AS weekly_ecm,
                    ROUND(cms.last_daily_yield, 1) AS last_daily_yield,
                    cms.last_milk_date,
                    cms.marked_for_exit,
                    cms.needs_review,
                    COALESCE(cms.review_reason, '') AS review_reason
                FROM animals a
                JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
                LEFT JOIN latest_snap ls ON ls.animal_uuid = a.animal_uuid
                {where_sql}
                ORDER BY {order_sql}
            """, params)
            rows = cur.fetchall()

            titles_map = {
                "active_herd": "פירוט סך מצבה חיה בעדר",
                "milking": "פירוט פרות חולבות ותנובה",
                "exited": "ארכיון פרות שעזבו / יצאו מהעדר",
                "milk_ranking": "דירוג תנובת חלב וחמ\"מ שבועי",
                "marked_for_exit": "רשימת פרות מועמדות ליציאה",
                "needs_review": "פרות המסומנות לדורש בדיקה (חריגות נתונים)",
                "group_animals": f"פירוט פרות בקבוצה: {group or ''}",
                "filtered_animals": "רשימת פרות מסוננת",
            }
            title = titles_map.get(m, "פירוט פרות")
            if group and m != "group_animals":
                subtitle = f"סינון קבוצה: {group}"
            summary = f"סה\"כ {len(rows)} בעלי חיים ברשימה המפורטת."
            avg_ecm_vals = [float(r["weekly_ecm"]) for r in rows if r["weekly_ecm"] is not None and float(r["weekly_ecm"]) > 0]
            avg_ecm = round(sum(avg_ecm_vals) / len(avg_ecm_vals), 1) if avg_ecm_vals else None
            tot_ecm = round(sum(avg_ecm_vals), 1) if avg_ecm_vals else 0

            kpis = [{"label": "מספר ראשים", "value": str(len(rows))}]
            if avg_ecm is not None:
                kpis.append({"label": "ממוצע חמ\"מ שבועי", "value": f"{avg_ecm} ק\"ג"})
                kpis.append({"label": "סה\"כ חמ\"מ שבועי", "value": f"{tot_ecm} ק\"ג"})
            def _fmt_repro_cell(r: dict) -> str:
                dp = int(r.get("days_pregnant") or 0)
                di = int(r.get("days_since_insemination") or 0)
                if dp > 0:
                    return f"{dp} הרה"
                if di > 0:
                    return f"{di} הז׳"
                return "0"

            sections.append({
                "heading": "טבלת פירוט מלאה",
                "kpis": kpis,
                "headers": ["#", "פרה", "ממשלתי", "קב.", "תח.", "ימים בתח.", "הז׳/הריון", "חמ\"מ שבוע", "חלב אחרון", "מסומנות ליציאה", "סטטוס"],
                "rows": [
                    [
                        str(idx),
                        f"#{r['farm_tag']}",
                        r["gov_id"],
                        _short_group(r["current_group"]),
                        r["lactation"],
                        r["days_in_milk"],
                        _fmt_repro_cell(r),
                        str(r["weekly_ecm"]) if r["weekly_ecm"] is not None else "—",
                        str(r["last_daily_yield"]) if r["last_daily_yield"] is not None else "—",
                        "V" if r["marked_for_exit"] else "—",
                        r["review_reason"] if r["needs_review"] else ("יצאה" if r["herd_status"] == "EXITED" else "פעילה"),
                    ]
                    for idx, r in enumerate(rows, start=1)
                ],
            })

        elif m == "groups_summary":
            data = get_herd_group_summary(farm_id, request)
            groups = data["groups"]
            k = data["kpis"]
            title = "דוח פירוט קבוצות נעה ותנובה"
            summary = f"מצבת עדר פעילה: {k.get('active_cows', 0)} ראשים | ממוצע חמ\"מ שבועי לחולבת: {k.get('avg_weekly_ecm', 0)} ק\"ג."
            if group:
                groups = [g for g in groups if g["group_name"] == group]
                subtitle = f"מיקוד בקבוצה: {group}"
            sections.append({
                "heading": "חלוקה לפי קבוצות",
                "headers": ["קבוצה", "ראשים", "תח' 0 (עגלות)", "תח' 1 (מבכירות)", "תח' 2+", "ממוצע חמ\"מ", "סה\"כ חמ\"מ", "סה\"כ חלב אחרון", "מועמדות ליציאה"],
                "rows": [
                    [
                        g["group_name"],
                        str(g["head_count"]),
                        str(g["lactation_0"]),
                        str(g["lactation_1"]),
                        str(g["lactation_2_plus"]),
                        str(g["avg_weekly_ecm"]) if g["avg_weekly_ecm"] is not None else "—",
                        str(g["total_weekly_ecm"]),
                        str(g["total_milk"]),
                        str(g["marked_for_exit_count"]),
                    ]
                    for g in groups
                ],
            })

        elif m == "vet_visits":
            tasks = get_daily_tasks(farm_id, request, days=days)
            visits = tasks["vet_visits"]
            details = tasks["vet_visit_details"]
            title = "דוח זימוני רופא ופירוט ביקור אחרון"
            summary = f"פתוחים {len(visits)} זימונים פעילים ו-{len(details)} פרות בביקור המתועד האחרון."
            sections.append({
                "heading": "זימוני רופא פתוחים / קרובים (VetVisits)",
                "headers": ["#", "פרה", "קב.", "תאריך זימון", "סוג זימון", "סיבה", "תאריך אבחנה"],
                "rows": [
                    [str(idx), f"#{v['farm_tag']}", _short_group(v["current_group"]), str(v["visit_date"] or "—"), v["visit_type"] or "—", v["reason"] or "—", v["diagnosis_date"] or "פתוח"]
                    for idx, v in enumerate(visits, start=1)
                ],
            })
            if details:
                def _fmt_vet_tx(d: dict) -> str:
                    tx = (d.get("treatment") or "").strip()
                    med = (d.get("medication") or "").strip()
                    if tx and med and med != "כללי":
                        return f"{tx} ({med})"
                    return tx or med or "—"

                sections.append({
                    "heading": "רשימת פרות בביקור רופא אחרון (VetVisitDetail)",
                    "headers": ["#", "פרה", "קב.", "תאריך ביקור", "סוג זימון", "סיבת זימון", "בוצע ביקור", "אבחנה", "טיפול / תרופה"],
                    "rows": [
                        [str(idx), f"#{d['farm_tag']}", _short_group(d["current_group"]), str(d["visit_date"] or "—"), d.get("visit_type") or "—", d["reason"] or "—", d.get("completed") or "—", d.get("diagnosis") or "—", _fmt_vet_tx(d)]
                        for idx, d in enumerate(details, start=1)
                    ],
                })

        elif m == "recent_treatments":
            tasks = get_daily_tasks(farm_id, request, days=days)
            txs = tasks["recent_treatments"]
            title = f"דוח פרות שטופלו ב-{days} הימים האחרונים"
            summary = f"נמצאו {len(txs)} אירועי אבחנה וטיפול עד תאריך {tasks.get('as_of_date') or '—'}."
            sections.append({
                "heading": "רשימת טיפולים ותרופות (DiagTreat)",
                "headers": ["#", "פרה", "קב.", "תאריך", "אבחנה / סיבה", "טיפול", "תרופה", "רופא"],
                "rows": [
                    [str(idx), f"#{t['farm_tag']}", _short_group(t["current_group"]), str(t["event_date"] or "—"), t["diagnosis"] or t["reason"] or "—", t["treatment"] or "—", t["medication"] or "—", t["vet_name"] or "—"]
                    for idx, t in enumerate(txs, start=1)
                ],
            })

        elif m == "history_coverage":
            cov = get_history_coverage(farm_id, request)
            title = "דוח כיסוי נתונים והיסטוריה במסד (Neon)"
            an = cov["animals"]
            ev = cov["events"]
            ndm = cov["noa_daily_milk"]
            nmr = cov.get("noa_milk_reviews") or {}
            afi = cov["afimilk"]
            rum = cov["afimilk_rumination_history"]
            ce = cov.get("cattleeye") or {}
            ri = cov.get("afimilk_ready_insem") or {}
            ha = cov.get("afimilk_health_anomalies") or {}
            summary = f"מצבה כוללת: {an['total_animals']} ראשים ({an['active_animals']} פעילות, {an['exited_animals']} יצאו). סה\"כ {ev['total_events']} אירועים ({ev['earliest_event_date']} עד {ev['latest_event_date']})."
            sections.append({
                "heading": "כיסוי מקורות הנתונים",
                "headers": ["מקור / טבלה", "שורות / אירועים", "תאריך התחלה", "תאריך עדכון אחרון", "הערות"],
                "rows": [
                    ["אירועי נעה (events_ledger)", str(ev["total_events"]), str(ev["earliest_event_date"]), str(ev["latest_event_date"]), f"{ev['distinct_animals_with_events']} פרות"],
                    ["חלב יומי מנעה (noa_daily_milk)", str(ndm["rows"]), str(ndm["min_date"]), str(ndm["max_date"]), f"{ndm['distinct_animals']} פרות"],
                    ["ביקורות חלב W234 (noa_milk_reviews)", str(nmr.get("rows", 0)), str(nmr.get("min_date", "—")), str(nmr.get("max_date", "—")), f"{nmr.get('distinct_reviews', 0)} ביקורות · {nmr.get('distinct_animals', 0)} פרות"],
                    ["יעילות הזנה אפימילק", str(afi["rows"]), str(afi["min_date"]), str(afi["max_date"]), "מ-AFIShare"],
                    ["מוכנות להזרעה / דורשות (אפיפארם)", str(ri.get("rows", 0)), str(ri.get("min_date") or "—"), str(ri.get("max_date") or "—"), f"{ri.get('distinct_cows', 0)} פרות"],
                    ["בריאות - שתי חריגות (אפיפארם)", str(ha.get("rows", 0)), str(ha.get("min_date") or "—"), str(ha.get("max_date") or "—"), f"{ha.get('distinct_cows', 0)} פרות"],
                    ["רומינציה ואכילה (SAVEFILE)", str(rum["rows"]), str(rum["min_date"]), str(rum["max_date"]), f"{rum['distinct_animals']} פרות"],
                    ["CattleEye צליעה ו-BCS", str(ce.get("rows", 0)), str(ce.get("min_date") or "—"), str(ce.get("max_date") or "—"), f"{ce.get('distinct_cows', 0)} פרות"],
                ],
            })
            sections.append({
                "heading": "פילוח אירועים לפי שנה",
                "headers": ["שנה", "מספר אירועים", "בעלי חיים מובחנים"],
                "rows": [[str(y["year"]), str(y["event_count"]), str(y["distinct_animals"])] for y in cov["events_by_year"]],
            })

        elif m == "animal_milk":
            if not farm_tag:
                raise HTTPException(status_code=400, detail="farm_tag is required for animal_milk")
            card = get_animal_card(farm_id, farm_tag, request)
            cow = card["cow"]
            lac_sum = card.get("lactation_milk_summary") or []
            milk_rows = card.get("noa_milk_history") or []
            reviews = card.get("milk_reviews") or []
            title = f"פירוט תנובת חלב, חמ\"מ וביקורות חלב — פרה #{cow['farm_tag']}"
            subtitle = f"קבוצה: {cow.get('current_group') or '—'} | חמ\"מ שבועי: {cow.get('weekly_ecm') or '—'} ק\"ג | חלב אחרון: {cow.get('last_daily_yield') or '—'} ק\"ג"
            summary = f"היסטוריית חלב וחמ\"מ מאוחדת ({len(milk_rows)} ימי חליבה, {len(reviews)} ביקורות חלב מתועדות על פני {len(lac_sum)} תחלובות; בימים ללא מדידת אפימילק/ICBA חמ\"מ חושב באקסטרפולציה מביקורות החלב)."
            if lac_sum:
                sections.append({
                    "heading": "סיכום תחלובות (חלב + חמ\"מ + רכיבים)",
                    "headers": ["תחלובה", "ימים", "מתאריך", "עד תאריך", "ימי חל׳", "ממוצע חלב", "ממוצע חמ\"מ", "שיא חלב", "שיא חמ\"מ", "סה\"כ חלב", "סה\"כ חמ\"מ", "שומן%", "חלבון%"],
                    "rows": [
                        [
                            str(l["lactation"]),
                            str(l["days_recorded"]),
                            str(l["from_date"]),
                            str(l["to_date"]),
                            str(l["max_dim"] or "—"),
                            str(l["avg_milk"] or "—"),
                            str(l["avg_ecm"] or "—"),
                            str(l["peak_milk"] or "—"),
                            str(l["peak_ecm"] or "—"),
                            str(l["total_milk"] or "—"),
                            str(l["total_ecm"] or "—"),
                            str(l["avg_fat_pct"] or "—"),
                            str(l["avg_protein_pct"] or "—"),
                        ]
                        for l in lac_sum
                    ],
                })
            if reviews:
                sections.append({
                    "heading": "תוצאות ביקורות חלב היסטוריות (נעה W234)",
                    "headers": ["תאריך ביקורת", "תחלובה", "ימי חל׳", "חלב (ק\"ג)", "חמ\"מ", "שומן %", "חלבון %", "לקטוז %", "תאים סומטיים"],
                    "rows": [
                        [
                            str(rv["review_date"]),
                            str(rv["lactation"] if rv["lactation"] is not None else "—"),
                            str(rv["days_in_milk"] if rv["days_in_milk"] is not None else "—"),
                            str(rv["milk_kg"] if rv["milk_kg"] is not None else "—"),
                            str(rv["ecm_kg"] if rv["ecm_kg"] is not None else "—"),
                            str(rv["fat_pct"] if rv["fat_pct"] is not None else "—"),
                            str(rv["protein_pct"] if rv["protein_pct"] is not None else "—"),
                            str(rv["lactose_pct"] if rv["lactose_pct"] is not None else "—"),
                            str(rv["scc"] if rv["scc"] is not None else "—"),
                        ]
                        for rv in reviews
                    ],
                })
            sections.append({
                "heading": "טבלת חליבות ורכיבים יומיות (נעה + ICBA + אפימילק + אקסטרפולציית חמ\"מ)",
                "headers": ["תאריך", "תחלובה", "ימי חל׳", "קבוצה", "חלב (ק\"ג)", "חמ\"מ (ק\"ג)", "שומן %", "חלבון %", "מקור חמ\"מ", "חליבות"],
                "rows": [
                    [
                        str(r["milk_date"]),
                        str(r["lactation"] if r["lactation"] is not None else "—"),
                        str(r["days_in_milk"] if r["days_in_milk"] is not None else "—"),
                        r["group_name"] or "—",
                        str(r["milk_kg"] if r["milk_kg"] is not None else "—"),
                        (f"{r['ecm_kg']}*" if r.get("ecm_is_extrapolated") and r.get("ecm_kg") is not None else str(r["ecm_kg"] if r["ecm_kg"] is not None else "—")),
                        str(r["fat_pct"] if r["fat_pct"] is not None else "—"),
                        str(r["protein_pct"] if r["protein_pct"] is not None else "—"),
                        r.get("ecm_source") or "—",
                        str(r["milkings_count"] if r["milkings_count"] is not None else "—"),
                    ]
                    for r in milk_rows
                ],
            })
        elif m == "cattleeye_lameness":
            ce = _compute_cattleeye_analytics(cur)
            st = ce["stats"]
            title = "דוח CattleEye — צליעות, טילוף ומצב גופני (BCS)"
            subtitle = f"תאריך מדידה אחרון: {ce.get('as_of_date') or '—'} | {ce['distinct_cows']} פרות נמדדו ({ce['total_observations']} תצפיות)"
            summary = "טבלה מאוחדת עם סינון פרות דחופות / צריכות טילוף / בשיפור / בריאות, דירוג דחיפות (0 = לא דחוף), גרף מגמה לחיץ וקישור לווידאו האחרון."
            kpis = [
                {"label": "סה״כ פרות", "value": str(st.get("all_count", 0))},
                {"label": "פרות דחופות", "value": str(st["urgent_count"])},
                {"label": "צריכות טילוף", "value": str(st.get("trim_total_count", st["urgent_count"] + st["medium_count"]))},
                {"label": "בשיפור", "value": str(st.get("improving_count", 0))},
                {"label": "בריאות (דחיפות 0)", "value": str(st.get("healthy_count", 0))},
                {"label": "מעקב וטרינר", "value": str(st["vet_watch_count"])},
                {"label": "ציון ≥75 (%)", "value": f"{st['pct_ge_75']}%"},
                {"label": "BCS < 2.0 (%)", "value": f"{st['pct_bcs_lt_2']}%"},
            ]
            sections.append({
                "heading": f"כל הפרות — CattleEye ({len(ce['all_latest'])} פרות)",
                "kpis": kpis,
                "headers": ["#", "דחיפות", "פרה", "קב.", "סטטוס", "ניידות", "עלייה 4י׳", "מגמה 3י׳", "BCS", "תאריך מדידה", "סיבה / הערה"],
                "rows": [
                    [
                        str(idx),
                        f"{r['urgency_score']} ({r['urgency_label']})",
                        f"#{r['farm_tag']}",
                        r["current_group"],
                        "בשיפור" if r.get("is_improving") else ("בריאה" if r.get("is_healthy") else r.get("urgency_label", "—")),
                        str(r["mobility_score"]) if r["mobility_score"] is not None else "—",
                        (f"+{r['rise_4d']}" if (r.get("rise_4d") or 0) > 0 else str(r["rise_4d"])) if r.get("rise_4d") is not None else "—",
                        str(r["trend_3d"]) if r.get("trend_3d") is not None else "—",
                        str(r["bcs"]) if r["bcs"] is not None else "—",
                        r["observed_date"],
                        r.get("priority_reason", "—"),
                    ]
                    for idx, r in enumerate(ce["all_latest"], start=1)
                ],
            })
            if ce["vet_watch"]:
                sections.append({
                    "heading": f"המלצות לבדיקת וטרינר — צליעה כרונית לאחר טילוף ({len(ce['vet_watch'])})",
                    "headers": ["#", "פרה", "קב.", "ניידות", "ציון בטילוף", "החמרה", "תאריך טילוף", "פירוט"],
                    "rows": [
                        [
                            str(idx),
                            f"#{v['farm_tag']}",
                            v["current_group"],
                            str(v["mobility_score"]),
                            str(v["trim_baseline_score"]),
                            f"+{v['worsened_since_trim']}",
                            v["last_trim_date"] or "—",
                            v["reason"],
                        ]
                        for idx, v in enumerate(ce["vet_watch"], start=1)
                    ],
                })
            report_rec = save_report(farm_id=farm_id, title=title, subtitle=subtitle, summary=summary, sections=sections)
            from backend.reports import render_cattleeye_report_html
            return HTMLResponse(content=render_cattleeye_report_html(
                farm_id=farm_id,
                report_id=report_rec["report_id"],
                title=title,
                subtitle=subtitle,
                summary=summary,
                ce_data=ce,
            ))
        elif m in ("afimilk_ready_insem", "afimilk_health_anomalies", "afimilk_distress"):
            alerts_data = get_afimilk_live_alerts(farm_id, request)
            feeds = alerts_data["feeds"]

            def _latest_hourly_map(tags_list: list[str]) -> dict[str, str]:
                clean_tags = sorted({str(t).strip() for t in tags_list if str(t).strip()})
                if not clean_tags:
                    return {}
                try:
                    cur.execute("SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='afimilk_heat_graph_hourly'")
                    if not cur.fetchone():
                        return {}
                    cur.execute("""
                        SELECT DISTINCT ON (farm_tag)
                            farm_tag, hour_ts, heat_index, rumination_dev, eating_dev
                        FROM afimilk_heat_graph_hourly
                        WHERE farm_tag = ANY(%s)
                        ORDER BY farm_tag, hour_ts DESC
                    """, (clean_tags,))
                    out_map: dict[str, str] = {}
                    for hr in cur.fetchall():
                        ht_str = hr["hour_ts"].strftime("%d/%m %H:%M") if hr.get("hour_ts") else "—"
                        h_v = str(hr["heat_index"]) if hr.get("heat_index") is not None else "—"
                        r_v = str(round(float(hr["rumination_dev"]), 1)) if hr.get("rumination_dev") is not None else "—"
                        e_v = str(round(float(hr["eating_dev"]), 1)) if hr.get("eating_dev") is not None else "—"
                        out_map[str(hr["farm_tag"])] = f"{ht_str} · י:{h_v} ג:{r_v} א:{e_v}"
                    return out_map
                except Exception:
                    conn.rollback()
                    return {}

            if m == "afimilk_ready_insem":
                fd = feeds.get("READY_INSEM") or {}
                cows = fd.get("active_cows") or []
                hourly_map = _latest_hourly_map([str(c.get("farm_tag") or "") for c in cows])
                title = "דוח אפיפארם חי — פרות דורשות / מוכנות להזרעה"
                subtitle = f"קובץ אחרון: {fd.get('last_file_name') or '—'}"
                raw_rep_at = fd.get("last_report_at")
                if isinstance(raw_rep_at, datetime):
                    rep_at_str = raw_rep_at.astimezone(ZoneInfo("Asia/Jerusalem")).strftime("%d/%m/%Y %H:%M")
                elif raw_rep_at:
                    rep_at_str = str(raw_rep_at)[:16]
                else:
                    rep_at_str = "—"
                summary = f"מוצגות {len(cows)} פרות בחלון הזרעה עדכני מתאריך {rep_at_str}."
                sections.append({
                    "heading": f"פרות דורשות כעת ({len(cows)})",
                    "headers": ["#", "פרה", "קב.", "מצב גינקולוגי", "תח.", "הז.", "ימי חל׳", "חלון הזרעה", "סיכוי התעברות", "התחלת ייחום", "חריגה פ.ז.1/2", "גרף שעתי (י/ג/א)"],
                    "rows": [
                        [
                            str(idx), f"#{c.get('farm_tag')}", _short_group(c.get("current_group")), c.get("gynecological_status") or "—",
                            str(c.get("lactation") or "—"), str(c.get("insem_count") or "—"), str(c.get("days_in_milk") or "—"),
                            c.get("insem_window") or "—", c.get("conception_chance") or "—", c.get("heat_onset") or "—",
                            f"{c.get('activity_dev_1') or '—'} / {c.get('activity_dev_2') or '—'}",
                            hourly_map.get(str(c.get("farm_tag") or ""), "—"),
                        ]
                        for idx, c in enumerate(cows, start=1)
                    ],
                })
                cur.execute("""
                    WITH ready AS (
                        SELECT animal_uuid, farm_tag, report_date, last_seen_at,
                               gynecological_status, insem_window, conception_chance, activity_dev_1, activity_dev_2
                        FROM afimilk_ready_for_insem
                        ORDER BY report_date DESC, last_seen_at DESC
                        LIMIT 60
                    )
                    SELECT
                        r.*,
                        ins.insem_date,
                        ins.bull_id,
                        COALESCE(
                            NULLIF(ins.bull_name, ''),
                            NULLIF(bgm.bull_name, ''),
                            NULLIF(rb.bull_name, '')
                        ) AS bull_name,
                        COALESCE(NULLIF(ins.bull_breed, ''), NULLIF(bgm.breed, ''), '') AS bull_breed
                    FROM ready r
                    LEFT JOIN LATERAL (
                        SELECT
                            e.event_date::date AS insem_date,
                            COALESCE(e.payload->'fields'->>'מספר פר', e.payload->>'מספר פר', '') AS bull_id,
                            COALESCE(e.payload->'fields'->>'שם פר', e.payload->>'שם פר', '') AS bull_name,
                            COALESCE(e.payload->'fields'->>'גזע', e.payload->>'גזע', '') AS bull_breed
                        FROM v_canonical_events e
                        JOIN animals a ON a.animal_uuid = e.animal_uuid
                        WHERE e.event_category IN ('INSEM', 'INSEMINATION')
                          AND (
                              (r.animal_uuid IS NOT NULL AND e.animal_uuid = r.animal_uuid)
                              OR a.farm_tag = r.farm_tag
                          )
                          AND e.event_date::date BETWEEN r.report_date AND (r.report_date + INTERVAL '2 days')
                        ORDER BY
                            e.event_date::date ASC,
                            (COALESCE(NULLIF(e.payload->'fields'->>'שם פר', ''), NULLIF(e.payload->'fields'->>'מספר פר', '')) IS NOT NULL) DESC,
                            e.event_date DESC
                        LIMIT 1
                    ) ins ON TRUE
                    LEFT JOIN bull_genetic_merits bgm
                      ON NULLIF(ins.bull_id, '') IS NOT NULL AND bgm.bull_id = ins.bull_id
                    LEFT JOIN LATERAL (
                        SELECT row_data->>'שם פר' AS bull_name
                        FROM farm_reference_rows
                        WHERE table_key = 'bulls' AND NULLIF(ins.bull_id, '') IS NOT NULL
                          AND row_data->>'זיהוי פר' = ins.bull_id
                        LIMIT 1
                    ) rb ON TRUE
                    ORDER BY r.report_date DESC, r.last_seen_at DESC
                """)
                hist = cur.fetchall()

                def _fmt_ready_insem_status(h: dict) -> str:
                    if not h.get("insem_date"):
                        return "לא"
                    return f"כן ({h['insem_date']})"

                def _fmt_ready_bull(h: dict) -> str:
                    if not h.get("insem_date"):
                        return "—"
                    bn = (h.get("bull_name") or "").strip()
                    bid = (h.get("bull_id") or "").strip()
                    br = (h.get("bull_breed") or "").strip()
                    if bn and bid:
                        return f"{bn} (#{bid})" + (f" · {br}" if br else "")
                    if bn:
                        return bn
                    if bid:
                        return f"פר #{bid}"
                    return "ללא שם פר"

                sections.append({
                    "heading": "היסטוריית פרות דורשות (60 אחרונות)",
                    "headers": ["#", "תאריך", "פרה", "מצב", "חלון הזרעה", "סיכוי", "חריגת פ.ז. 1/2", "בוצעה הזרעה", "שם הפר המזריע"],
                    "rows": [
                        [
                            str(idx),
                            str(h["report_date"]),
                            f"#{h['farm_tag']}",
                            h["gynecological_status"] or "—",
                            h["insem_window"] or "—",
                            h["conception_chance"] or "—",
                            f"{h['activity_dev_1'] or '—'} / {h['activity_dev_2'] or '—'}",
                            _fmt_ready_insem_status(h),
                            _fmt_ready_bull(h),
                        ]
                        for idx, h in enumerate(hist, start=1)
                    ],
                })
            elif m == "afimilk_health_anomalies":
                fd = feeds.get("HEALTH_ANOMALIES") or {}
                cows = fd.get("active_cows") or []
                title = "דוח אפיפארם חי — בריאות: שתי חריגות"
                subtitle = f"קובץ אחרון: {fd.get('last_file_name') or '—'}"
                summary = f"נמצאו {len(cows)} פרות עם שתי חריגות אפיפארם בעדכון האחרון ({fd.get('last_report_at') or '—'})."
                sections.append({
                    "heading": f"פרות בחריגת בריאות כעת ({len(cows)})",
                    "headers": ["#", "פרה", "קב.", "ימי חל׳", "ממוצע תנובה", "תנובה יומית", "% חריגה יומית", "קצב יצור 1/2", "מוליכות 1/2", "פעילות % 1/2"],
                    "rows": [
                        [
                            str(idx), f"#{c.get('farm_tag')}", _short_group(c.get("current_group")), str(c.get("days_in_milk") or "—"),
                            str(c.get("avg_daily_milk") or "—"), str(c.get("daily_yield") or "—"), str(c.get("daily_yield_dev_pct") or "—"),
                            f"{c.get('yield_rate_dev_1') or '—'} / {c.get('yield_rate_dev_2') or '—'}",
                            f"{c.get('cond_dev_1') or '—'} / {c.get('cond_dev_2') or '—'}",
                            f"{c.get('pct_dev_1') or '—'} / {c.get('pct_dev_2') or '—'}",
                        ]
                        for idx, c in enumerate(cows, start=1)
                    ],
                })
            else:
                fd = feeds.get("DISTRESS") or {}
                cows = fd.get("active_cows") or []
                rec = alerts_data.get("recent_distress_events") or []
                hourly_map = _latest_hourly_map([str(c.get("farm_tag") or "") for c in cows])
                title = "דוח אפיפארם חי — פרות במצוקה"
                subtitle = f"בדיקה אחרונה: {fd.get('last_report_at') or '—'} ({fd.get('last_file_name') or '—'})"
                summary = f"כעת במצוקה: {len(cows)} פרות. מוצגות גם {len(rec)} התראות מצוקה אחרונות מהעבר."
                if cows:
                    sections.append({
                        "heading": f"פרות במצוקה כרגע ({len(cows)})",
                        "headers": ["#", "פרה", "קב.", "מצב גניקולוגי", "משך", "זמן התחלה", "בריאות אחרונה", "גרף שעתי (י/ג/א)"],
                        "rows": [
                            [str(idx), f"#{c.get('farm_tag')}", _short_group(c.get("current_group")), c.get("gynecological_status") or "—", c.get("duration_text") or "—", str(c.get("start_at") or "—")[:16], c.get("recent_health_events") or "—", hourly_map.get(str(c.get("farm_tag") or ""), "—")]
                            for idx, c in enumerate(cows, start=1)
                        ],
                    })
                sections.append({
                    "heading": f"התראות מצוקה היסטוריות אחרונות ({len(rec)})",
                    "headers": ["#", "תאריך ושעה", "פרה", "קב.", "משך (ש׳)", "מצב גניקולוגי", "בריאות אחרונה"],
                    "rows": [
                        [str(idx), str(r["started_at"])[:16].replace("T", " "), f"#{r['farm_tag']}", _short_group(r.get("current_group")), str(r.get("duration_hours") or "—"), (r.get("fields") or {}).get("מצב גניקולוגי") or "—", (r.get("fields") or {}).get("אירועי בריאות אחרונים") or "—"]
                        for idx, r in enumerate(rec, start=1)
                    ],
                })
        else:
            raise HTTPException(status_code=400, detail=f"Unknown drilldown metric: {metric}")
    finally:
        conn.close()

    report = save_report(farm_id=farm_id, title=title, subtitle=subtitle, summary=summary, sections=sections)
    # Attach farm_name for render_report_html
    report["farm_name"] = title
    loaded = get_report(farm_id, report["report_id"]) or report
    return HTMLResponse(content=render_report_html(loaded, standalone_download=False))


@app.get("/api/farms/{farm_id}/reports/{report_id}")
@app.get("/api/farms/{farm_id}/reports/{report_id}/view")
def view_generated_report(farm_id: str, report_id: str, request: Request, share: str = ""):
    report = verify_report_share_token_db(farm_id, report_id, share) if share else None
    if not report:
        require_farm_access(request, farm_id, allow_viewer=True)
        report = get_report(farm_id, report_id)
    if not report:
        raise HTTPException(status_code=404, detail="Report not found")
    return HTMLResponse(content=render_report_html(report, standalone_download=False))


@app.get("/api/farms/{farm_id}/reports/{report_id}/download")
def download_generated_report(farm_id: str, report_id: str, request: Request, format: str = "docx", share: str = ""):
    report = verify_report_share_token_db(farm_id, report_id, share) if share else None
    if not report:
        require_farm_access(request, farm_id, allow_viewer=True)
        report = get_report(farm_id, report_id)
    if not report:
        raise HTTPException(status_code=404, detail="Report not found")
    fmt = format.strip().lower()
    safe_base = f"BakAI_Report_{farm_id}_{report_id[:8]}"
    heb_title = (report.get("title") or safe_base).replace('"', "").strip()

    if fmt == "docx":
        data = render_report_docx(report)
        media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        ext = "docx"
    elif fmt == "html":
        data = render_report_html(report, standalone_download=True).encode("utf-8")
        media = "text/html; charset=utf-8"
        ext = "html"
    elif fmt == "csv":
        data = render_report_csv(report)
        media = "text/csv; charset=utf-8"
        ext = "csv"
    else:
        raise HTTPException(status_code=400, detail="Unsupported format. Use docx, html, or csv.")

    encoded_name = quote(f"{heb_title}.{ext}")
    return Response(
        content=data,
        media_type=media,
        headers={
            "Content-Disposition": f"attachment; filename=\"{safe_base}.{ext}\"; filename*=UTF-8''{encoded_name}"
        },
    )


_PWA_SW_JS = """const CACHE_NAME = 'bakai2-shell-v61-noa-genetics';
self.addEventListener('install', (e) => { self.skipWaiting(); });
self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});
self.addEventListener('fetch', (e) => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin || url.pathname.startsWith('/api/')) {
    return; // Never cache live Neon API data
  }
  const isFreshFirst = req.mode === 'navigate' ||
    url.pathname.startsWith('/static/') ||
    url.pathname.endsWith('.js');
  if (isFreshFirst) {
    e.respondWith(
      fetch(new Request(req, { cache: 'no-store' })).then((res) => {
        if (res && res.ok) {
          const clone = res.clone();
          caches.open(CACHE_NAME).then((c) => c.put(req, clone));
        }
        return res;
      }).catch(() => caches.match(req))
    );
    return;
  }
  const isAsset = url.pathname.startsWith('/app/treatments/assets/') || url.pathname.endsWith('.png');
  if (!isAsset) return;
  e.respondWith(
    caches.open(CACHE_NAME).then((cache) =>
      cache.match(req).then((cached) => {
        const net = fetch(req).then((res) => {
          if (res && res.ok) cache.put(req, res.clone());
          return res;
        }).catch(() => cached);
        return cached || net;
      })
    )
  );
});
"""


def _sw_response(scope: str) -> Response:
    return Response(
        content=_PWA_SW_JS,
        media_type="application/javascript; charset=utf-8",
        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": scope},
    )


@app.get("/")
def serve_chat_ui():
    return FileResponse("frontend/index.html", headers={"Cache-Control": "no-cache"})


@app.get("/portal-advanced")
@app.get("/portal-advanced/")
def serve_portal_advanced():
    return FileResponse("frontend/portal_advanced.html", headers={"Cache-Control": "no-cache"})


@app.get("/app/chat")
@app.get("/app/chat/")
@app.get("/chat")
@app.get("/chat/")
def serve_standalone_chat():
    return FileResponse("frontend/chat.html", headers={"Cache-Control": "no-cache"})


@app.get("/app/chat/sw.js")
def sw_chat():
    return _sw_response("/app/chat/")


@app.get("/app/chat/manifest.json")
def chat_pwa_manifest():
    return _manifest_json({
        "id": "/app/chat/",
        "name": "BakAI-II | צ׳אט חכם",
        "short_name": "BakAI צ׳אט",
        "start_url": "/app/chat/",
        "scope": "/app/chat/",
        "display": "standalone",
        "background_color": "#F4F7FC",
        "theme_color": "#1B365D",
        "dir": "rtl",
        "lang": "he",
        "icons": [
            {"src": "/logo-192.png?v=4", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/logo-512.png?v=4", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        ],
    })


def _brand_png(filename: str) -> FileResponse:
    p = Path("frontend/brand/logos") / filename
    return FileResponse(
        p if p.exists() else Path("frontend/brand/logos/bakai2_logo_512.png"),
        media_type="image/png",
        headers={"Cache-Control": "no-cache"},
    )


def _app_manifest_icons(prefix: str) -> list[dict]:
    return [
        {"src": f"/app/{prefix}/icon-192.png?v=4", "sizes": "192x192", "type": "image/png", "purpose": "any"},
        {"src": f"/app/{prefix}/icon-512.png?v=4", "sizes": "512x512", "type": "image/png", "purpose": "any"},
    ]


def _manifest_json(payload: dict) -> JSONResponse:
    return JSONResponse(payload, headers={"Cache-Control": "no-cache"})


@app.get("/app/treatments/manage")
def serve_treatments_manage():
    return FileResponse("frontend/treatments_manage.html")


@app.get("/app/treatments/icon.png")
@app.get("/app/treatments/icon-512.png")
def serve_treatments_icon_512():
    return _brand_png("bakai2_injections_icon_512.png")


@app.get("/app/treatments/icon-192.png")
def serve_treatments_icon_192():
    return _brand_png("bakai2_injections_icon_192.png")


@app.get("/app/treatments/manage/sw.js")
def sw_treatments_manage():
    return _sw_response("/app/treatments/manage")


@app.get("/app/treatments/manage/manifest.json")
def treatments_manage_pwa_manifest():
    return _manifest_json({
        "id": "/app/treatments/manage",
        "name": "BakAI-II | ניהול טיפולים והזרקות",
        "short_name": "BakAI-II ניהול טיפולים",
        "start_url": "/app/treatments/manage",
        "scope": "/app/treatments/manage",
        "display": "standalone",
        "background_color": "#F7F5EF",
        "theme_color": "#1B365D",
        "dir": "rtl",
        "lang": "he",
        "icons": _app_manifest_icons("treatments"),
    })


@app.get("/app/treatments/sw.js")
def sw_treatments():
    return _sw_response("/app/treatments/")


@app.get("/app/treatments/manifest.json")
def treatments_pwa_manifest():
    return _manifest_json({
        "id": "/app/treatments/",
        "name": "BakAI-II | טיפולים והזרקות",
        "short_name": "BakAI-II טיפולים",
        "start_url": "/app/treatments/",
        "scope": "/app/treatments/",
        "display": "standalone",
        "background_color": "#F7F5EF",
        "theme_color": "#1B365D",
        "dir": "rtl",
        "lang": "he",
        "icons": _app_manifest_icons("treatments"),
    })


_TREATMENTS_DIST = Path("frontend/treatments_dist")
if (_TREATMENTS_DIST / "assets").exists():
    app.mount("/app/treatments/assets", StaticFiles(directory=str(_TREATMENTS_DIST / "assets")), name="treatments_assets")


@app.get("/app/treatments")
@app.get("/app/treatments/{full_path:path}")
def serve_treatments_spa(full_path: str = ""):
    dist_dir = Path("frontend/treatments_dist")
    if full_path:
        candidate = (dist_dir / full_path).resolve()
        if str(candidate).startswith(str(dist_dir.resolve())) and candidate.is_file():
            return FileResponse(candidate)
    idx = dist_dir / "index.html"
    if idx.exists():
        html_txt = idx.read_text(encoding="utf-8")
        if "bakai_app_chat.js" not in html_txt and "</body>" in html_txt:
            chat_inj = (
                '<script src="/static/bakai_app_chat.js?v=8"></script>'
                '<script>(function(){if(!window.initBakaiAppChat)return;'
                'function _fid(){try{var q=new URLSearchParams(location.search).get("farm")||"";if(q==="320013")q="0320013";return q||localStorage.getItem("bakai_active_farm")||"0320013";}catch(_){return "0320013";}}'
                'window.initBakaiAppChat({'
                'app:"treatments",title:"בקאי · טיפולים והזרקות",'
                'welcomeText:"שלום! אני בקאי בקונטקסט של טיפולים והזרקות יומיות — אפשר לשאול על משימות היום, זמני המתנה, פרוטוקולים או היסטוריית טיפולים של פרה.",'
                'getFarmId:_fid,'
                'getAppContext:function(){return {app:"treatments",screen:"daily_injections",path:location.pathname};},'
                'getContextLabel:function(){return "קונטקסט חי: טיפולים והזרקות יומיות · רפת "+_fid();},'
                'getQuickPrompts:function(){return ["אילו טיפולים והזרקות ממתינים להיום?","אילו פרות בימי המתנה לחלב כרגע?",{label:"💉 היסטוריית טיפולים לפרה...",prompt:"מה היסטוריית הטיפולים והאבחנות האחרונות של פרה ",fillOnly:true}];}'
                '});})();</script>'
            )
            html_txt = html_txt.replace("</body>", chat_inj + "</body>", 1)
        return HTMLResponse(html_txt, headers={"Cache-Control": "no-cache, no-store, must-revalidate"})
    raise HTTPException(status_code=503, detail="Treatments UI build missing (frontend/treatments_dist/index.html)")


@app.get("/logo.png")
def serve_logo():
    p = Path("frontend/brand/logos/bakai2_logo_official.png")
    return FileResponse(p if p.exists() else Path("frontend/brand/logos/bakai_logo_official.png"), media_type="image/png", headers={"Cache-Control": "no-cache"})


@app.get("/palette-preview")
@app.get("/palette-preview/")
def serve_palette_preview():
    return FileResponse("frontend/palette_preview.html")


@app.get("/logo-192.png")
def serve_logo_192():
    p = Path("frontend/brand/logos/bakai2_logo_192.png")
    return FileResponse(p if p.exists() else Path("frontend/brand/logos/bakai_logo_192.png"), media_type="image/png", headers={"Cache-Control": "no-cache"})


@app.get("/logo-64.png")
def serve_logo_64():
    p = Path("frontend/brand/logos/bakai2_logo_64.png")
    return FileResponse(p if p.exists() else Path("frontend/brand/logos/bakai_logo_64.png"), media_type="image/png", headers={"Cache-Control": "no-cache"})


@app.get("/logo-512.png")
def serve_logo_512():
    p = Path("frontend/brand/logos/bakai2_logo_512.png")
    return FileResponse(p if p.exists() else Path("frontend/brand/logos/bakai_logo_512.png"), media_type="image/png", headers={"Cache-Control": "no-cache"})


@app.get("/static/bakai_cowcard_modal.js")
def serve_cowcard_modal_js():
    return FileResponse("frontend/bakai_cowcard_modal.js", media_type="application/javascript; charset=utf-8", headers={"Cache-Control": "no-cache"})


@app.get("/static/bakai_app_fabs.js")
def serve_bakai_app_fabs_js():
    return FileResponse("frontend/bakai_app_fabs.js", media_type="application/javascript; charset=utf-8", headers={"Cache-Control": "no-cache"})


@app.get("/static/bakai_app_chat.js")
def serve_bakai_app_chat_js():
    return FileResponse("frontend/bakai_app_chat.js", media_type="application/javascript; charset=utf-8", headers={"Cache-Control": "no-cache"})


@app.get("/static/bakai_pin_gate.js")
def serve_bakai_pin_gate_js():
    return FileResponse("frontend/bakai_pin_gate.js", media_type="application/javascript; charset=utf-8", headers={"Cache-Control": "no-cache"})


@app.get("/static/bakai_lang_bar.js")
def serve_bakai_lang_bar_js():
    return FileResponse("frontend/bakai_lang_bar.js", media_type="application/javascript; charset=utf-8", headers={"Cache-Control": "no-cache"})


@app.get("/static/bakai_pwa.js")
def serve_bakai_pwa_js():
    return FileResponse("frontend/bakai_pwa.js", media_type="application/javascript; charset=utf-8", headers={"Cache-Control": "no-cache"})


@app.get("/static/bakai_herd_table.js")
def serve_bakai_herd_table_js():
    return FileResponse("frontend/bakai_herd_table.js", media_type="application/javascript; charset=utf-8", headers={"Cache-Control": "no-cache"})


@app.get("/static/bakai_cattleeye_card.js")
def serve_bakai_cattleeye_card_js():
    return FileResponse("frontend/bakai_cattleeye_card.js", media_type="application/javascript; charset=utf-8", headers={"Cache-Control": "no-cache"})


@app.get("/static/bakai_chart_kit.js")
def serve_bakai_chart_kit_js():
    return FileResponse("frontend/bakai_chart_kit.js", media_type="application/javascript; charset=utf-8", headers={"Cache-Control": "no-cache"})


@app.get("/static/bakai_print_kit.js")
def serve_bakai_print_kit_js():
    return FileResponse("frontend/bakai_print_kit.js", media_type="application/javascript; charset=utf-8", headers={"Cache-Control": "no-cache"})


@app.get("/static/bakai_agent_voice.js")
def serve_bakai_agent_voice_js():
    return FileResponse("frontend/bakai_agent_voice.js", media_type="application/javascript; charset=utf-8", headers={"Cache-Control": "no-cache"})


@app.get("/static/bakai_chat_kit.js")
def serve_bakai_chat_kit_js():
    return FileResponse("frontend/bakai_chat_kit.js", media_type="application/javascript; charset=utf-8", headers={"Cache-Control": "no-cache"})


from backend.version_info import (
    BAKAI_APP_VERSION,
    BAKAI_VERSION_DISPLAY,
    _BAKAI_GIT_SHA,
    resolve_bakai_git_sha as _resolve_bakai_git_sha,
)


@app.get("/api/version")
def get_bakai_version():
    return JSONResponse(
        {
            "version": BAKAI_APP_VERSION,
            "commit": _BAKAI_GIT_SHA,
            "display": BAKAI_VERSION_DISPLAY,
        },
        headers={"Cache-Control": "no-store, no-cache"},
    )


@app.get("/static/bakai_version.js")
def serve_bakai_version_js():
    payload = json.dumps(
        {"version": BAKAI_APP_VERSION, "commit": _BAKAI_GIT_SHA, "display": BAKAI_VERSION_DISPLAY},
        ensure_ascii=False,
    )
    js_body = f"""(function(){{
  var VER = {payload};
  window.__BAKAI_VERSION__ = VER;
  var _userCacheKey = 'bakai_top_user_info_v1';
  var _userState = null;
  var _fetchingUser = false;
  var _lastMeAt = 0;

  function ensureStyle(){{
    if(document.getElementById('bakaiVerPillStyle')) return;
    var st = document.createElement('style');
    st.id = 'bakaiVerPillStyle';
    st.textContent =
      '.bakai-ver-pill{{display:inline-flex;align-items:center;gap:4px;background:rgba(239,244,250,0.96);color:#1B365D;border:1px solid #93B4D8;border-radius:999px;font-size:10.5px;font-weight:800;padding:2px 8px;line-height:1.25;white-space:nowrap;flex-shrink:0;font-variant-numeric:tabular-nums;box-shadow:0 1px 3px rgba(15,27,24,0.1);letter-spacing:0.01em;z-index:96;}}' +
      '.bakai-ver-pill.bakai-ver-fixed{{position:fixed;top:6px;left:10px;opacity:0.94;}}' +
      '.bakai-user-pill{{display:inline-flex;align-items:center;gap:4px;background:rgba(236,246,255,0.98);color:#1B365D;border:1px solid #93C5FD;border-radius:999px;font-size:11.5px;font-weight:800;padding:2px 9px;line-height:1.3;white-space:nowrap;max-width:200px;overflow:hidden;text-overflow:ellipsis;flex-shrink:0;box-shadow:0 1px 3px rgba(15,27,24,0.08);z-index:96;font-family:inherit;cursor:pointer;transition:background-color 0.14s,border-color 0.14s;}}' +
      '.bakai-user-pill:hover{{background:#DBEAFE;border-color:#2563EB;}}' +
      '.bakai-user-pill.bakai-user-fixed{{position:fixed;top:6px;right:10px;opacity:0.96;}}' +
      '.bakai-user-pill .bakai-user-ico{{font-size:11px;line-height:1;flex-shrink:0;}}' +
      '.bakai-user-pill .bakai-user-txt{{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}}' +
      '.bakai-user-pill .bakai-user-car{{font-size:9px;opacity:0.75;flex-shrink:0;}}' +
      '.bakai-user-menu{{position:fixed;z-index:9999;min-width:215px;max-width:min(280px,92vw);background:#ffffff;color:#111C2D;border:1.5px solid #93C5FD;border-radius:14px;padding:10px;box-shadow:0 14px 36px rgba(15,23,42,0.22);font-family:Segoe UI,Arial,sans-serif;direction:rtl;text-align:right;display:none;}}' +
      '.bakai-user-menu.open{{display:block;}}' +
      '.bakai-user-menu-hdr{{padding:4px 6px 9px;border-bottom:1px solid #E2E8F0;margin-bottom:8px;}}' +
      '.bakai-user-menu-name{{font-weight:900;font-size:14px;color:#1B365D;}}' +
      '.bakai-user-menu-meta{{font-size:11.5px;color:#52627A;margin-top:2px;}}' +
      '.bakai-user-logout-btn{{width:100%;display:flex;align-items:center;justify-content:center;gap:6px;border:1px solid #FCA5A5;background:#FEF2F2;color:#B91C1C;border-radius:10px;padding:9px 12px;font-weight:800;font-size:13px;cursor:pointer;font-family:inherit;}}' +
      '.bakai-user-logout-btn:hover{{background:#FEE2E2;}}' +
      '.bakai-user-logout-btn:disabled{{opacity:0.6;cursor:wait;}}' +
      '@media (max-width:720px){{.topbar .brand,.topbar .brand-row,.topbar .topbar-left,.hdr .hdr-brand{{flex-wrap:wrap!important;max-width:100%!important;min-width:0!important;row-gap:6px!important;}}.topbar .brand>.brand-text,.topbar .brand-row>div,.topbar .topbar-left>div,.hdr .hdr-brand>div:not(.bakai-logo){{flex:1 1 calc(100% - 54px)!important;min-width:0!important;}}}}' +
      '@media (max-width:520px){{.bakai-user-pill{{max-width:148px;font-size:10.5px;padding:2px 7px;}}.bakai-ver-pill{{font-size:9.5px;padding:2px 6px;}}}}' +
      '@media print{{.bakai-ver-pill.bakai-ver-fixed,.bakai-user-pill.bakai-user-fixed,.bakai-user-menu{{display:none!important;}}}}';
    document.head.appendChild(st);
  }}
  function isHiddenCtx(){{
    try{{
      var q = new URLSearchParams(window.location.search);
      if(q.get('embed') === '1') return true;
    }}catch(_e){{}}
    return false;
  }}
  function roleHe(r){{
    if(r === 'super_admin') return 'מנהל-על';
    if(r === 'farm_admin') return 'מנהל רפת';
    if(r === 'farm_worker') return 'עובד רפת';
    if(r === 'farm_viewer_ai') return 'צפייה וצ׳אט';
    return '';
  }}
  function readCookie(name){{
    try{{
      var parts = (document.cookie || '').split(';');
      for(var i = 0; i < parts.length; i++){{
        var kv = parts[i].trim().split('=');
        if(kv[0] === name && kv.length > 1) return decodeURIComponent(kv.slice(1).join('='));
      }}
    }}catch(_e){{}}
    return '';
  }}
  function getHeaderTarget(){{
    return (
      document.querySelector('[data-bakai-header-pills]') ||
      document.querySelector('.sticky-header .brand-group') ||
      document.querySelector('header .bakai-hdr-brand') ||
      document.querySelector('.topbar .brand-row') ||
      document.querySelector('.topbar .topbar-left') ||
      document.querySelector('.topbar .brand') ||
      document.querySelector('.topbar .topbar-row > div:first-child') ||
      document.querySelector('.hdr .hdr-brand') ||
      document.querySelector('.top .brand') ||
      document.querySelector('header .brand') ||
      document.querySelector('header .brand-row') ||
      document.querySelector('.topbar')
    );
  }}
  function readCachedUser(){{
    if(_userState) return _userState;
    try{{
      var raw = sessionStorage.getItem(_userCacheKey);
      if(raw){{
        var parsed = JSON.parse(raw);
        if(parsed && parsed.name) return parsed;
      }}
    }}catch(_e){{}}
    return null;
  }}
  function applyWindowTitle(name){{
    if(!name) return;
    try{{
      var t = String(document.title || '').trim();
      if(t && t.indexOf(name) === -1){{
        document.title = t + ' · ' + name;
      }}
    }}catch(_e){{}}
  }}
  function closeUserMenu(){{
    var m = document.getElementById('bakaiUserMenu');
    if(m) m.classList.remove('open');
  }}
  function performLogout(){{
    var btn = document.getElementById('bakaiUserLogoutBtn');
    if(btn){{ btn.disabled = true; btn.textContent = '⏳ מתנתק...'; }}
    _userState = null;
    try{{ sessionStorage.removeItem(_userCacheKey); }}catch(_e){{}}
    try{{ sessionStorage.removeItem('bakai_tab_farm'); }}catch(_e){{}}
    try{{
      localStorage.removeItem('bakai_session_token');
      localStorage.removeItem('bakai_session_exp');
      localStorage.removeItem('bakai_worker_name');
      localStorage.removeItem('bakai_active_farm');
    }}catch(_e){{}}
    try{{ document.cookie = 'bkW=; path=/; max-age=0'; }}catch(_e){{}}
    var nextUrl = window.location.href;
    try{{
      var u = new URL(window.location.href);
      u.searchParams.delete('code');
      u.searchParams.delete('share');
      u.searchParams.delete('vet_share');
      u.searchParams.delete('hoof_share');
      nextUrl = u.toString();
    }}catch(_e){{}}
    var ctrl = (typeof AbortController === 'function') ? new AbortController() : null;
    var timer = ctrl ? setTimeout(function(){{ try{{ ctrl.abort(); }}catch(_e){{}} }}, 2500) : null;
    fetch('/api/auth/logout', {{
      method: 'POST',
      credentials: 'include',
      signal: ctrl ? ctrl.signal : undefined
    }}).catch(function(){{}}).finally(function(){{
      if(timer) clearTimeout(timer);
      if(nextUrl !== window.location.href) window.location.replace(nextUrl);
      else window.location.reload();
    }});
  }}
  window.bakaiSwitchOrLogoutUser = performLogout;
  function ensureUserMenu(){{
    var m = document.getElementById('bakaiUserMenu');
    if(!m){{
      m = document.createElement('div');
      m.id = 'bakaiUserMenu';
      m.className = 'bakai-user-menu notranslate no-print';
      m.setAttribute('translate', 'no');
      m.innerHTML =
        '<div class="bakai-user-menu-hdr">' +
          '<div class="bakai-user-menu-name" id="bakaiUserMenuName"></div>' +
          '<div class="bakai-user-menu-meta" id="bakaiUserMenuMeta"></div>' +
        '</div>' +
        '<button type="button" class="bakai-user-logout-btn" id="bakaiUserLogoutBtn">🚪 יציאה מהחשבון / החלף משתמש</button>';
      document.body.appendChild(m);
      m.querySelector('#bakaiUserLogoutBtn').addEventListener('click', performLogout);
      document.addEventListener('click', function(ev){{
        var pill = document.getElementById('bakaiTopUserPill');
        if(m.classList.contains('open') && !m.contains(ev.target) && (!pill || !pill.contains(ev.target))){{
          closeUserMenu();
        }}
      }});
      document.addEventListener('keydown', function(ev){{
        if(ev.key === 'Escape') closeUserMenu();
      }});
    }}
    return m;
  }}
  function toggleUserMenu(ev){{
    if(ev){{ ev.preventDefault(); ev.stopPropagation(); }}
    var pill = document.getElementById('bakaiTopUserPill');
    var info = readCachedUser() || {{}};
    var m = ensureUserMenu();
    if(m.classList.contains('open')){{
      closeUserMenu();
      return;
    }}
    var nm = String(info.name || '').trim() || 'משתמש';
    var rLbl = roleHe(info.role);
    var metaParts = [];
    if(rLbl) metaParts.push(rLbl);
    if(info.farm_id) metaParts.push('משק ' + info.farm_id);
    var nmEl = document.getElementById('bakaiUserMenuName');
    var mtEl = document.getElementById('bakaiUserMenuMeta');
    if(nmEl) nmEl.textContent = '👤 ' + nm;
    if(mtEl) mtEl.textContent = metaParts.join(' · ') || 'מחובר למערכת';
    m.classList.add('open');
    if(pill){{
      var rect = pill.getBoundingClientRect();
      var vw = document.documentElement.clientWidth || window.innerWidth || 360;
      var mw = m.offsetWidth || 225;
      var left = Math.max(8, Math.min(rect.right - mw, vw - mw - 8));
      m.style.left = Math.round(left) + 'px';
      m.style.top = Math.round(rect.bottom + 6) + 'px';
    }}
  }}
  function mountUserBadge(){{
    if(!document.body || isHiddenCtx()) return;
    ensureStyle();
    var info = readCachedUser();
    var name = info && info.name ? String(info.name).trim() : '';
    if(!name){{
      var bkw = readCookie('bkW').trim();
      if(bkw && (window.location.pathname || '').indexOf('/app/avidan') === 0){{
        name = bkw;
        info = {{ name: bkw, role: 'farm_worker' }};
      }}
    }}
    var uPill = document.getElementById('bakaiTopUserPill');
    if(!name){{
      if(uPill) uPill.style.display = 'none';
      closeUserMenu();
      return;
    }}
    if(!uPill){{
      uPill = document.createElement('button');
      uPill.type = 'button';
      uPill.id = 'bakaiTopUserPill';
      uPill.className = 'bakai-user-pill notranslate no-print';
      uPill.setAttribute('translate', 'no');
      uPill.dir = 'rtl';
      uPill.innerHTML = '<span class="bakai-user-ico" aria-hidden="true">👤</span><span class="bakai-user-txt"></span><span class="bakai-user-car" aria-hidden="true">▾</span>';
      uPill.addEventListener('click', toggleUserMenu);
    }}
    uPill.style.display = 'inline-flex';
    var txtEl = uPill.querySelector('.bakai-user-txt');
    if(txtEl) txtEl.textContent = name;
    var rLbl = roleHe(info && info.role);
    uPill.title = 'משתמש מחובר: ' + name + (rLbl ? ' (' + rLbl + ')' : '') + ' · לחץ ליציאה מהחשבון';
    var target = getHeaderTarget();
    var verPill = document.getElementById('bakaiTopVersionPill');
    if(target){{
      uPill.classList.remove('bakai-user-fixed');
      if(verPill && verPill.parentElement === target){{
        if(uPill.parentElement !== target || uPill.nextSibling !== verPill){{
          target.insertBefore(uPill, verPill);
        }}
      }} else if(uPill.parentElement !== target){{
        target.appendChild(uPill);
      }}
    }} else {{
      uPill.classList.add('bakai-user-fixed');
      if(uPill.parentElement !== document.body) document.body.appendChild(uPill);
    }}
    applyWindowTitle(name);
  }}
  function applyUserPayload(d){{
    if(d && d.user){{
      _lastMeAt = Date.now();
      var nm = String(d.user.device_worker_name || d.user.label || '').trim();
      _userState = nm ? {{ name: nm, role: d.user.role || '', farm_id: d.user.farm_id || '' }} : null;
      try{{
        if(_userState) sessionStorage.setItem(_userCacheKey, JSON.stringify(_userState));
        else sessionStorage.removeItem(_userCacheKey);
      }}catch(_e){{}}
      window.__BAKAI_CURRENT_USER__ = _userState;
      mountUserBadge();
    }}
  }}
  function fetchUser(force){{
    if(!force && (Date.now() - _lastMeAt) < 3000) return;
    if(_fetchingUser && !force) return;
    _fetchingUser = true;
    try{{
      var headers = {{}};
      var tok = '';
      try{{ tok = localStorage.getItem('bakai_session_token') || ''; }}catch(_e){{}}
      if(tok) headers['Authorization'] = 'Bearer ' + tok;
      fetch('/api/auth/me', {{ credentials: 'include', headers: headers }}).then(function(r){{
        if(!r.ok){{
          _userState = null;
          try{{ sessionStorage.removeItem(_userCacheKey); }}catch(_e){{}}
          mountUserBadge();
          return null;
        }}
        return r.json().catch(function(){{ return null; }});
      }}).then(function(d){{
        if(d) applyUserPayload(d);
      }}).catch(function(){{}}).finally(function(){{ _fetchingUser = false; }});
    }}catch(_e){{ _fetchingUser = false; }}
  }}
  function mountBadge(){{
    if(!document.body || isHiddenCtx()) return;
    ensureStyle();
    var pill = document.getElementById('bakaiTopVersionPill');
    if(!pill){{
      pill = document.createElement('span');
      pill.id = 'bakaiTopVersionPill';
      pill.className = 'bakai-ver-pill notranslate no-print';
      pill.setAttribute('translate', 'no');
      pill.dir = 'ltr';
    }}
    pill.textContent = VER.display;
    pill.title = 'גרסת מערכת BakAI-II: ' + VER.display;
    var target = getHeaderTarget();
    if(target){{
      pill.classList.remove('bakai-ver-fixed');
      if(pill.parentElement !== target) target.appendChild(pill);
    }} else {{
      pill.classList.add('bakai-ver-fixed');
      if(pill.parentElement !== document.body) document.body.appendChild(pill);
    }}
    mountUserBadge();
  }}
  if(!window.__bakaiUserFetchHooked && typeof window.fetch === 'function'){{
    window.__bakaiUserFetchHooked = true;
    var _origFetch = window.fetch;
    window.fetch = function(){{
      var req = arguments[0];
      var url = typeof req === 'string' ? req : (req && req.url ? req.url : '');
      var p = _origFetch.apply(this, arguments);
      if(url && url.indexOf('/api/auth/me') !== -1){{
        p.then(function(res){{
          if(res && res.ok){{
            res.clone().json().then(applyUserPayload).catch(function(){{}});
          }}
        }}).catch(function(){{}});
      }} else if(url && (url.indexOf('/api/auth/login') !== -1 || url.indexOf('/api/auth/logout') !== -1 || url.indexOf('/api/auth/claim-device') !== -1)){{
        p.then(function(){{ setTimeout(function(){{ fetchUser(true); }}, 200); }}).catch(function(){{}});
      }}
      return p;
    }};
  }}
  window.renderBakaiVersionBadge = mountBadge;
  window.refreshBakaiUserBadge = function(){{ fetchUser(true); }};
  window.addEventListener('focus', function(){{ fetchUser(false); }});
  if(document.readyState === 'loading'){{
    document.addEventListener('DOMContentLoaded', function(){{ mountBadge(); setTimeout(function(){{ fetchUser(false); }}, 450); }});
  }} else {{
    mountBadge();
    setTimeout(function(){{ fetchUser(false); }}, 450);
  }}
  setTimeout(mountBadge, 450);
  setTimeout(function(){{ mountBadge(); if(!_userState) fetchUser(false); }}, 1500);
}})();
"""
    return Response(
        content=js_body,
        media_type="application/javascript; charset=utf-8",
        headers={"Cache-Control": "no-store, no-cache"},
    )


@app.get("/sw.js")
def sw_root():
    return _sw_response("/")


@app.get("/app/cowcard/sw.js")
def sw_cowcard():
    return _sw_response("/app/cowcard/")


@app.get("/app/vet/sw.js")
def sw_vet():
    return _sw_response("/app/vet/")


@app.get("/app/mating/sw.js")
def sw_mating():
    return _sw_response("/app/mating/")


@app.get("/app/insem/sw.js")
def sw_insem():
    return _sw_response("/app/insem/")


@app.get("/app/noa-outbox/sw.js")
def sw_noa_outbox():
    return _sw_response("/app/noa-outbox/")


@app.get("/app/milk-tests/sw.js")
def sw_milk_tests():
    return _sw_response("/app/milk-tests/")


@app.get("/app/hoof/sw.js")
def sw_hoof():
    return _sw_response("/app/hoof/")


@app.get("/app/worker/sw.js")
def sw_worker():
    return _sw_response("/app/worker/")


@app.get("/app/worker")
@app.get("/app/worker/")
def serve_worker_app():
    return FileResponse("frontend/worker.html", headers={"Cache-Control": "no-cache"})


@app.get("/app/worker/manifest.json")
def worker_pwa_manifest():
    return _manifest_json({
        "id": "/app/worker/",
        "name": "BakAI-II | פורטל עובדים",
        "short_name": "BakAI עובדים",
        "start_url": "/app/worker/",
        "scope": "/app/worker/",
        "display": "standalone",
        "background_color": "#F4F7FC",
        "theme_color": "#1B365D",
        "dir": "rtl",
        "lang": "he",
        "icons": [
            {"src": "/logo-192.png?v=4", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/logo-512.png?v=4", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        ],
    })


@app.get("/app/hoof")
@app.get("/app/hoof/")
def serve_hoof_app():
    return FileResponse("frontend/hoof.html", headers={"Cache-Control": "no-cache"})


@app.get("/app/hoof/icon.png")
@app.get("/app/hoof/icon-512.png")
@app.get("/app/hoof/icon-192.png")
def serve_hoof_icon():
    target = Path("frontend/brand/app-icons/final_hoof_v3_1024.png")
    if target.exists():
        return FileResponse(target, media_type="image/png", headers={"Cache-Control": "no-cache"})
    return _brand_png("bakai2_vet_icon.png")


@app.get("/app/hoof/manifest.json")
def hoof_pwa_manifest():
    return _manifest_json({
        "id": "/app/hoof/",
        "name": "BakAI-II | טילוף ומעקב",
        "short_name": "BakAI-II טילוף",
        "start_url": "/app/hoof/",
        "scope": "/app/hoof/",
        "display": "standalone",
        "background_color": "#F7F5EF",
        "theme_color": "#1B365D",
        "dir": "rtl",
        "lang": "he",
        "icons": [
            {"src": "/app/hoof/icon-192.png?v=4", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/app/hoof/icon-512.png?v=4", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        ],
    })


@app.get("/app/cowcard")
@app.get("/app/cowcard/")
def serve_cowcard_app():
    return FileResponse("frontend/cowcard.html", headers={"Cache-Control": "no-cache"})


@app.get("/app/cowcard/icon.png")
@app.get("/app/cowcard/icon-512.png")
def serve_cowcard_icon():
    return _brand_png("bakai2_cowcard_icon.png")


@app.get("/app/cowcard/icon-192.png")
def serve_cowcard_icon_192():
    return _brand_png("bakai2_cowcard_icon_192.png")


@app.get("/app/cowcard/manifest.json")
def cowcard_pwa_manifest():
    return _manifest_json({
        "id": "/app/cowcard/",
        "name": "BakAI-II | כרטיס פרה רשמי",
        "short_name": "BakAI-II פרה",
        "start_url": "/app/cowcard/",
        "scope": "/app/cowcard/",
        "display": "standalone",
        "background_color": "#F7F5EF",
        "theme_color": "#1B365D",
        "dir": "rtl",
        "lang": "he",
        "icons": _app_manifest_icons("cowcard"),
    })


@app.get("/app/vet/icon.png")
@app.get("/app/vet/icon-512.png")
def serve_vet_icon():
    return _brand_png("bakai2_vet_icon.png")


@app.get("/app/vet/icon-192.png")
def serve_vet_icon_192():
    return _brand_png("bakai2_vet_icon_192.png")


@app.get("/app/mating/icon.png")
@app.get("/app/mating/icon-512.png")
def serve_mating_icon():
    return _brand_png("bakai2_mating_icon.png")


@app.get("/app/mating/icon-192.png")
def serve_mating_icon_192():
    return _brand_png("bakai2_mating_icon_192.png")


@app.get("/app/insem/icon.png")
@app.get("/app/insem/icon-512.png")
def serve_insem_icon():
    return _brand_png("bakai2_insem_icon.png")


@app.get("/app/insem/icon-192.png")
def serve_insem_icon_192():
    return _brand_png("bakai2_insem_icon_192.png")


@app.get("/app/noa-outbox/icon.png")
@app.get("/app/noa-outbox/icon-512.png")
def serve_noa_outbox_icon():
    return _brand_png("bakai2_noa_outbox_icon.png")


@app.get("/app/noa-outbox/icon-192.png")
def serve_noa_outbox_icon_192():
    return _brand_png("bakai2_noa_outbox_icon_192.png")


@app.get("/app/milk-tests/icon.png")
@app.get("/app/milk-tests/icon-512.png")
def serve_milk_tests_icon():
    return _brand_png("bakai2_milk_tests_icon.png")


@app.get("/app/milk-tests/icon-192.png")
def serve_milk_tests_icon_192():
    return _brand_png("bakai2_milk_tests_icon_192.png")


@app.get("/app/milk-tests/milk-board-barcode.jpg")
def serve_milk_board_barcode():
    return FileResponse(
        Path("frontend/brand/milk_board/milk_board_barcode.jpg"),
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.get("/app/milk-tests/milk-board-logo.jpg")
def serve_milk_board_logo():
    return FileResponse(
        Path("frontend/brand/milk_board/milk_board_logo.jpg"),
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.get("/app/vet")
@app.get("/app/vet/")
def serve_vet_app():
    return FileResponse("frontend/vet.html", headers={"Cache-Control": "no-cache"})


@app.get("/app/vet/manifest.json")
def vet_pwa_manifest():
    return _manifest_json({
        "id": "/app/vet/",
        "name": "BakAI-II | ביקור וטרינר",
        "short_name": "BakAI-II וטרינר",
        "start_url": "/app/vet/",
        "scope": "/app/vet/",
        "display": "standalone",
        "background_color": "#F7F5EF",
        "theme_color": "#1B365D",
        "dir": "rtl",
        "lang": "he",
        "icons": _app_manifest_icons("vet"),
    })


@app.get("/app/mating")
@app.get("/app/mating/")
def serve_mating_app():
    return FileResponse("frontend/mating.html", headers={"Cache-Control": "no-cache"})


@app.get("/app/mating/manifest.json")
def mating_pwa_manifest():
    return _manifest_json({
        "id": "/app/mating/",
        "name": "BakAI-II | מערכת שידוכים",
        "short_name": "BakAI-II שידוכים",
        "start_url": "/app/mating/",
        "scope": "/app/mating/",
        "display": "standalone",
        "background_color": "#F7F5EF",
        "theme_color": "#1B365D",
        "dir": "rtl",
        "lang": "he",
        "icons": _app_manifest_icons("mating"),
    })


@app.get("/app/insem")
@app.get("/app/insem/")
def serve_insem_app():
    return FileResponse("frontend/insem.html", headers={"Cache-Control": "no-cache"})


@app.get("/app/noa-outbox")
@app.get("/app/noa-outbox/")
def serve_noa_outbox_app():
    return FileResponse("frontend/noa_outbox.html", headers={"Cache-Control": "no-cache"})


@app.get("/app/milk-tests")
@app.get("/app/milk-tests/")
def serve_milk_tests_app():
    return FileResponse("frontend/milk_tests.html", headers={"Cache-Control": "no-cache"})


@app.get("/app/milk-tests/manifest.json")
def milk_tests_pwa_manifest():
    return _manifest_json({
        "id": "/app/milk-tests/",
        "name": "BakAI-II | בדיקות היריון בחלב",
        "short_name": "BakAI-II חלב",
        "start_url": "/app/milk-tests/",
        "scope": "/app/milk-tests/",
        "display": "standalone",
        "background_color": "#F7F5EF",
        "theme_color": "#1B365D",
        "dir": "rtl",
        "lang": "he",
        "icons": [
            {"src": "/app/milk-tests/icon-192.png?v=5", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/app/milk-tests/icon-512.png?v=5", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        ],
    })


@app.get("/app/production-plan")
@app.get("/app/production-plan/")
def serve_production_plan_app():
    return FileResponse("frontend/production_plan.html", headers={"Cache-Control": "no-cache"})


@app.get("/app/production-plan/sw.js")
def sw_production_plan():
    return _sw_response("/app/production-plan/")


@app.get("/app/production-plan/manifest.json")
def production_plan_pwa_manifest():
    return _manifest_json({
        "id": "/app/production-plan/",
        "name": "BakAI-II | תוכנית ייצור ומכסה",
        "short_name": "BakAI-II תוכנית ייצור",
        "start_url": "/app/production-plan/",
        "scope": "/app/production-plan/",
        "display": "standalone",
        "background_color": "#F7F5EF",
        "theme_color": "#1B365D",
        "dir": "rtl",
        "lang": "he",
        "icons": [
            {"src": "/logo-192.png?v=4", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/logo-512.png?v=4", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        ],
    })


@app.get("/app/bakai-main")
@app.get("/app/bakai-main/")
def serve_bakai_main_app():
    return FileResponse("frontend/bakai_main.html", headers={"Cache-Control": "no-cache"})


@app.get("/app/bakai-main/sw.js")
def sw_bakai_main():
    return _sw_response("/app/bakai-main/")


@app.get("/app/bakai-main/manifest.json")
def bakai_main_manifest():
    return _manifest_json({
        "id": "/app/bakai-main/",
        "name": "BakAI Main | ניהול על",
        "short_name": "BakAI Main",
        "start_url": "/app/bakai-main/",
        "scope": "/app/bakai-main/",
        "display": "standalone",
        "background_color": "#0F172A",
        "theme_color": "#0F172A",
        "dir": "rtl",
        "lang": "he",
        "icons": [
            {"src": "/logo-192.png?v=4", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/logo-512.png?v=4", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        ],
    })


@app.get("/app/security")
@app.get("/app/security/")
def serve_security_app():
    return FileResponse("frontend/security.html")


@app.get("/app/install")
@app.get("/app/install/")
def serve_install_wizard_app():
    return FileResponse("frontend/install_wizard.html")


@app.get("/app/install/sw.js")
def sw_install():
    return _sw_response("/app/install/")


@app.get("/app/install/manifest.json")
def install_pwa_manifest():
    return _manifest_json({
        "id": "/app/install/",
        "name": "BakAI-II | אשף התקנת רפת חדשה",
        "short_name": "התקנת רפת BakAI",
        "start_url": "/app/install/",
        "scope": "/app/install/",
        "display": "standalone",
        "background_color": "#F7F5EF",
        "theme_color": "#1B365D",
        "dir": "rtl",
        "lang": "he",
        "icons": [
            {"src": "/logo-192.png?v=4", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/logo-512.png?v=4", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        ],
    })


@app.get("/app/security/sw.js")
def sw_security():
    return _sw_response("/app/security/")


@app.get("/app/security/manifest.json")
def security_pwa_manifest():
    return _manifest_json({
        "id": "/app/security/",
        "name": "BakAI-II | אבטחה וניהול גישה",
        "short_name": "BakAI-II אבטחה",
        "start_url": "/app/security/",
        "scope": "/app/security/",
        "display": "standalone",
        "background_color": "#F7F5EF",
        "theme_color": "#1B365D",
        "dir": "rtl",
        "lang": "he",
        "icons": [
            {"src": "/logo-192.png?v=4", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/logo-512.png?v=4", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        ],
    })


@app.get("/app/noa-outbox/manifest.json")
def noa_outbox_pwa_manifest():
    return _manifest_json({
        "id": "/app/noa-outbox/",
        "name": "BakAI-II | הזנה לנעה (NOA)",
        "short_name": "BakAI-II נעה",
        "start_url": "/app/noa-outbox/",
        "scope": "/app/noa-outbox/",
        "display": "standalone",
        "background_color": "#F7F5EF",
        "theme_color": "#1B365D",
        "dir": "rtl",
        "lang": "he",
        "icons": _app_manifest_icons("noa-outbox"),
    })


@app.get("/app/insem/manifest.json")
def insem_pwa_manifest():
    return _manifest_json({
        "id": "/app/insem/",
        "name": "BakAI-II | מזריע שטח",
        "short_name": "BakAI-II מזריע",
        "start_url": "/app/insem/",
        "scope": "/app/insem/",
        "display": "standalone",
        "background_color": "#F7F5EF",
        "theme_color": "#1B365D",
        "dir": "rtl",
        "lang": "he",
        "icons": _app_manifest_icons("insem"),
    })


@app.get("/logo-en.png")
def serve_logo_en():
    return FileResponse("frontend/brand/logos/bakai_logo_en.png", media_type="image/png")


@app.get("/brand/app-icons/{icon_name}")
def serve_brand_app_icon(icon_name: str):
    safe_name = Path(icon_name).name
    target = Path("frontend/brand/app-icons") / safe_name
    if safe_name != icon_name or not target.exists() or target.suffix.lower() != ".png":
        raise HTTPException(status_code=404, detail="Brand icon not found")
    return FileResponse(target, media_type="image/png", headers={"Cache-Control": "no-cache"})


INBOX_DIR = Path("backend/received_files")
INBOX_DIR.mkdir(parents=True, exist_ok=True)
NOA_EVENT_REPORT_TYPES = {layout.prefix.rstrip("_").lower() for layout in NOA_EVENT_LAYOUTS}
_BG_INGEST_LOCK = threading.Lock()


def _maybe_sync_vet_visit_detail(farm_id: str, rtype: str, filename: str) -> None:
    """Sync NOA vet visit detail/list uploads immediately into live vet tables and clear cache."""
    with _DAILY_TASKS_CACHE_LOCK:
        _DAILY_TASKS_CACHE.clear()
    with _MASTITIS_TRAFFIC_CACHE_LOCK:
        _MASTITIS_TRAFFIC_CACHE.pop(farm_id, None)
    with _LAMENESS_TRAFFIC_CACHE_LOCK:
        _LAMENESS_TRAFFIC_CACHE.pop(farm_id, None)
    with _ANIMAL_CARD_LOCK:
        for k in [k for k in _ANIMAL_CARD_CACHE if k[0] == farm_id]:
            _ANIMAL_CARD_CACHE.pop(k, None)
    try:
        from backend.mating_engine import invalidate_mating_catalog_cache
        invalidate_mating_catalog_cache(farm_id)
    except Exception:
        pass
    fname_l = filename.lower()
    if (
        rtype not in ("noa_vetvisit_detail", "noa_vetvisits_list")
        and not fname_l.startswith("noa_vetvisit_detail_")
        and not fname_l.startswith("noa_vetvisits_list_")
    ):
        return
    try:
        from ingestion.sync_vet_history_and_followups import sync_vet_history
        from backend.vet_api import _invalidate_vet_cache
        sync_vet_history(farm_id, limit_dates=10, ensure_schema=True)
        _invalidate_vet_cache(farm_id)
    except Exception:
        logger.exception("[INGEST_BG] Vet follow-up auto-sync failed for %s", filename)


def _reconcile_outboxes_after_ingest(farm_id: str) -> None:
    try:
        from backend.noa_outbox_api import _reconcile_recent_unreported, invalidate_outbox_verify_cache
        conn = resolve_farm_db_conn(farm_id)
        try:
            with conn.cursor() as cur:
                rec = _reconcile_recent_unreported(cur, farm_id, days=14)
            conn.commit()
            invalidate_outbox_verify_cache(farm_id)
            logger.info("[INGEST_BG] Outbox reconcile after NOA ingest farm_id=%s res=%s", farm_id, rec)
        finally:
            conn.close()
    except Exception:
        logger.exception("[INGEST_BG] Outbox reconcile failed farm_id=%s", farm_id)


def _ingest_noa_estimates_workbook(saved_path: Path, farm_id: str, kind: str) -> dict:
    """Ingest NOA genetic breeding estimates (cows or bulls) into farm DB and refresh matings."""
    from backend.mating_engine import (
        import_noa_excel_bytes,
        invalidate_mating_catalog_cache,
        recompute_all_matings,
    )

    conn = get_db_conn(farm_id)
    try:
        res = import_noa_excel_bytes(conn, farm_id, kind, saved_path.read_bytes())
        invalidate_mating_catalog_cache(farm_id)
        try:
            recompute_stats = recompute_all_matings(conn, farm_id)
            res["recomputed"] = recompute_stats
        except Exception:
            logger.exception("[INGEST_BG] recompute_all_matings failed after %s estimates upload", kind)
        return res
    finally:
        conn.close()


def _run_background_ingestion(saved_path: Path, farm_id: str, report_type: str) -> None:
    """Dispatch a verified upload to the appropriate ingestion module in a serialized worker queue."""
    rtype = report_type.strip().lower()
    logger.info(
        "[INGEST_BG] Queued/starting background ingestion farm_id=%s report_type=%s file=%s",
        farm_id,
        report_type,
        saved_path.name,
    )
    try:
        from ingestion.db_conn import farm_db_context

        with farm_db_context(farm_id):
            with _BG_INGEST_LOCK:
                if rtype in ("noa_herd_all", "noa_herd"):
                    result = ingest_noa_herd_workbook(saved_path, farm_id=farm_id)
                    logger.info("[INGEST_BG] Completed ingest_noa_herd (%s) file=%s result=%s", rtype, saved_path.name, result)
                    _reconcile_outboxes_after_ingest(farm_id)
                    bf_res = sync_farm_backfill_queue(farm_id)
                    if bf_res.get("queued_or_updated"):
                        logger.info("[INGEST_BG] Queued history backfill farm_id=%s count=%s", farm_id, bf_res["queued_or_updated"])
                elif rtype in NOA_EVENT_REPORT_TYPES:
                    result = ingest_noa_events_workbook(saved_path, farm_id=farm_id)
                    logger.info("[INGEST_BG] Completed ingest_noa_events file=%s result=%s", saved_path.name, result)
                    _maybe_sync_vet_visit_detail(farm_id, rtype, saved_path.name)
                    _reconcile_outboxes_after_ingest(farm_id)
                    bf_res = sync_farm_backfill_queue(farm_id)
                    if bf_res.get("queued_or_updated"):
                        logger.info("[INGEST_BG] Queued history backfill farm_id=%s count=%s", farm_id, bf_res["queued_or_updated"])
                elif rtype == "icba_milk":
                    result = ingest_icba_file(saved_path, farm_id=farm_id)
                    logger.info("[INGEST_BG] Completed ingest_icba file=%s result=%s", saved_path.name, result)
                elif rtype == "afimilk_lactation":
                    result = ingest_afimilk_lactation_xlsx(saved_path, farm_id=farm_id)
                    logger.info("[INGEST_BG] Completed ingest_afimilk_lactation file=%s result=%s", saved_path.name, result)
                elif rtype == "afimilk_cowmilk_json" or (
                    saved_path.suffix.lower() == ".json"
                    and saved_path.name.lower().startswith("herdmgmt_cowmilk_")
                ):
                    result = ingest_cowmilk_json_file(saved_path, farm_id=farm_id)
                    logger.info("[INGEST_BG] Completed ingest_afimilk_cowmilk file=%s result=%s", saved_path.name, result)
                    with _ANIMAL_CARD_LOCK:
                        for k in [k for k in _ANIMAL_CARD_CACHE if k[0] == farm_id]:
                            _ANIMAL_CARD_CACHE.pop(k, None)
                elif rtype == "afimilk_rumination" or (
                    saved_path.suffix.lower() == ".csv"
                    and saved_path.name.lower() != "manifest.csv"
                    and (
                        "rumination" in saved_path.name.lower()
                        or f"rumination_{farm_id}_".lower() in str(saved_path.parent).lower()
                        or "rumination_" in str(saved_path.parent).lower()
                    )
                ):
                    result = ingest_afimilk_rumination_csv(saved_path, farm_id=farm_id)
                    logger.info("[INGEST_BG] Completed ingest_afimilk_rumination file=%s result=%s", saved_path.name, result)
                    with _ANIMAL_CARD_LOCK:
                        for k in [k for k in _ANIMAL_CARD_CACHE if k[0] == farm_id]:
                            _ANIMAL_CARD_CACHE.pop(k, None)
                elif rtype in ("afimilk_feed_efficiency", "afimilk_feed") or (
                    saved_path.suffix.lower() == ".csv" and "יעילות הזנה" in saved_path.name
                ):
                    result = ingest_afimilk_csv(saved_path, farm_id=farm_id)
                    logger.info("[INGEST_BG] Completed ingest_afimilk file=%s result=%s", saved_path.name, result)
                elif rtype in ("afimilk_ready_insem", "afimilk_health_anomalies") or (
                    saved_path.suffix.lower() == ".csv"
                    and ("מוכנות להזרעה" in saved_path.name or "בריאות-שתי חריגות" in saved_path.name)
                ):
                    result = ingest_afimilk_alert_csv(saved_path, farm_id=farm_id)
                    logger.info("[INGEST_BG] Completed ingest_afimilk_alerts file=%s result=%s", saved_path.name, result)
                elif rtype == "afimilk_distress" or (
                    saved_path.suffix.lower() == ".csv" and "במצוקה" in saved_path.name
                ):
                    result = ingest_afimilk_alert_csv(saved_path, farm_id=farm_id)
                    logger.info("[INGEST_BG] Completed ingest_afimilk_distress file=%s result=%s", saved_path.name, result)
                elif rtype in ("afimilk_eat_rumin", "afimilk_ingestion_data") or (
                    saved_path.suffix.lower() == ".csv"
                    and (
                        "אכילה ורומינציה" in saved_path.name
                        or saved_path.name.lower().startswith("ingestion_data")
                    )
                ):
                    result = ingest_afimilk_savefile_csv(saved_path, farm_id=farm_id)
                    logger.info("[INGEST_BG] Completed ingest_afimilk_savefile file=%s result=%s", saved_path.name, result)
                elif rtype == "noa_milkdaily":
                    result = ingest_noa_milkdaily_workbook(saved_path, farm_id=farm_id)
                    logger.info("[INGEST_BG] Completed ingest_noa_milkdaily file=%s result=%s", saved_path.name, result)
                elif rtype == "noa_milkreview_detail":
                    try:
                        result = ingest_noa_milkreview_detail_workbook(saved_path, farm_id=farm_id)
                        logger.info("[INGEST_BG] Completed ingest_noa_milkreview_detail file=%s result=%s", saved_path.name, result)
                    except ValueError as ve:
                        logger.warning("[INGEST_BG] Skipping non-W234 milkreview_detail file=%s: %s", saved_path.name, ve)
                elif rtype == "cattleeye" or (
                    saved_path.suffix.lower() == ".csv"
                    and (saved_path.name.lower().startswith("cattleeye_") or saved_path.name.lower().startswith("score-history"))
                ):
                    result = ingest_cattleeye_csv(saved_path, farm_id=farm_id)
                    logger.info("[INGEST_BG] Completed ingest_cattleeye file=%s result=%s", saved_path.name, result)
                elif rtype == "noa_ref" or (saved_path.suffix.lower() == ".xlsx" and saved_path.name.lower().startswith("noa_ref_")):
                    result = ingest_noa_ref_workbook(saved_path, farm_id=farm_id)
                    logger.info("[INGEST_BG] Completed ingest_noa_ref file=%s result=%s", saved_path.name, result)
                elif rtype in ("noa_cows_est", "noa_bulls_est") or (
                    saved_path.suffix.lower() == ".xlsx"
                    and (
                        saved_path.name.lower().startswith("noa_cows_est_")
                        or saved_path.name.lower().startswith("noa_bulls_est_")
                    )
                ):
                    est_kind = (
                        "bulls"
                        if (rtype == "noa_bulls_est" or saved_path.name.lower().startswith("noa_bulls_est_"))
                        else "cows"
                    )
                    result = _ingest_noa_estimates_workbook(saved_path, farm_id=farm_id, kind=est_kind)
                    logger.info(
                        "[INGEST_BG] Completed ingest_noa_%s_est file=%s result=%s",
                        est_kind,
                        saved_path.name,
                        result,
                    )
                elif saved_path.suffix.lower() == ".xlsx":
                    lower_name = saved_path.name.lower()
                    if lower_name.startswith("noa_herd_all_"):
                        result = ingest_noa_herd_workbook(saved_path, farm_id=farm_id)
                        logger.info(
                            "[INGEST_BG] Completed ingest_noa_herd (noa_herd_all filename match) file=%s result=%s",
                            saved_path.name,
                            result,
                        )
                        sync_farm_backfill_queue(farm_id)
                    elif lower_name.startswith("noa_herd_"):
                        result = ingest_noa_herd_workbook(saved_path, farm_id=farm_id)
                        logger.info(
                            "[INGEST_BG] Completed ingest_noa_herd (filename match) file=%s result=%s",
                            saved_path.name,
                            result,
                        )
                        sync_farm_backfill_queue(farm_id)
                    elif lower_name.startswith("noa_milkdaily_"):
                        result = ingest_noa_milkdaily_workbook(saved_path, farm_id=farm_id)
                        logger.info(
                            "[INGEST_BG] Completed ingest_noa_milkdaily (filename match) file=%s result=%s",
                            saved_path.name,
                            result,
                        )
                    elif lower_name.startswith("noa_milkreview_detail_"):
                        try:
                            result = ingest_noa_milkreview_detail_workbook(saved_path, farm_id=farm_id)
                            logger.info(
                                "[INGEST_BG] Completed ingest_noa_milkreview_detail (filename match) file=%s result=%s",
                                saved_path.name,
                                result,
                            )
                        except ValueError as ve:
                            logger.warning("[INGEST_BG] Skipping non-W234 file=%s: %s", saved_path.name, ve)
                    elif rtype == "noa_production_plan" or lower_name.startswith("noa_production_plan_"):
                        result = ingest_noa_production_plan_workbook(saved_path, farm_id=farm_id)
                        logger.info(
                            "[INGEST_BG] Completed ingest_noa_production_plan file=%s result=%s",
                            saved_path.name,
                            result,
                        )
                    elif any(lower_name.startswith(layout.prefix) for layout in NOA_EVENT_LAYOUTS):
                        result = ingest_noa_events_workbook(saved_path, farm_id=farm_id)
                        logger.info(
                            "[INGEST_BG] Completed ingest_noa_events (filename match) file=%s result=%s",
                            saved_path.name,
                            result,
                        )
                        _maybe_sync_vet_visit_detail(farm_id, rtype, saved_path.name)
                        _reconcile_outboxes_after_ingest(farm_id)
                        sync_farm_backfill_queue(farm_id)
                    else:
                        status = ingest_noa_export_file(saved_path, report_type, farm_id=farm_id)
                        logger.info(
                            "[INGEST_BG] Completed ingest_noa_export file=%s report_type=%s status=%s",
                            saved_path.name,
                            report_type,
                            status,
                        )
                        _reconcile_outboxes_after_ingest(farm_id)
                else:
                    logger.info(
                        "[INGEST_BG] Skipping automatic ingestion for report_type=%s file=%s",
                        report_type,
                        saved_path.name,
                    )
    except Exception:
        logger.exception(
            "[INGEST_BG] Failed background ingestion farm_id=%s report_type=%s file=%s",
            farm_id,
            report_type,
            saved_path.name,
        )
    finally:
        gc.collect()


@app.post("/api/farms/{farm_id}/ingest")
async def ingest_farm_file(
    farm_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    report_type: str = Form(...),
    expected_sha256: str = Form(...),
    file: UploadFile = File(...),
    x_api_key: str | None = Header(default=None),
):
    if not is_trusted_local_or_agent_request(request, x_api_key, farm_id):
        require_farm_access(request, farm_id, allow_viewer=False)
    conn = get_db_conn(farm_id)
    conn.close()

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Empty file rejected")

    actual_sha256 = hashlib.sha256(content).hexdigest()
    if actual_sha256.lower() != expected_sha256.lower():
        raise HTTPException(status_code=422, detail="SHA-256 checksum mismatch")

    safe_filename = Path(file.filename or "upload.bin").name
    farm_dir = INBOX_DIR / farm_id / report_type
    farm_dir.mkdir(parents=True, exist_ok=True)
    saved_path = farm_dir / safe_filename
    saved_path.write_bytes(content)

    background_tasks.add_task(_run_background_ingestion, saved_path, farm_id, report_type)
    logger.info(
        "[INGEST] Verified file and queued background ingestion: farm_id=%s report_type=%s file=%s sha256=%s",
        farm_id,
        report_type,
        safe_filename,
        actual_sha256[:12],
    )

    return {
        "status": "VERIFIED_RECEIVED",
        "farm_id": farm_id,
        "report_type": report_type,
        "filename": safe_filename,
        "bytes": len(content),
        "sha256": actual_sha256,
    }


# === BakAI-II Remote Robot Control & Job Queue ===
def _get_robot_db():
    db_url = os.getenv("DATABASE_URL") or os.getenv("NEON_DATABASE_URL")
    if not db_url:
        raise HTTPException(status_code=500, detail="Database URL not configured")
    conn = psycopg2.connect(db_url)
    with conn.cursor() as cur:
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
    conn.commit()
    return conn


def _verify_robot_or_admin(request: Request, farm_id: str | None = None, x_api_key: str | None = None):
    if is_trusted_local_or_agent_request(request, x_api_key, farm_id):
        return
    if farm_id:
        require_farm_access(request, farm_id, allow_viewer=False)
        return
    user = get_current_user(request)
    if user["role"] == "farm_viewer_ai":
        raise HTTPException(status_code=403, detail="Viewer access code cannot access robot jobs")


class RobotJobCreate(BaseModel):
    farm_id: str = "0320013"
    script_name: str
    script_content: str


class RobotJobResult(BaseModel):
    status: str
    log_output: str


@app.post("/api/robot/jobs")
def create_robot_job(job: RobotJobCreate, request: Request, x_api_key: str = Header(default=None)):
    _verify_robot_or_admin(request, job.farm_id, x_api_key)
    conn = _get_robot_db()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "INSERT INTO robot_jobs (farm_id, script_name, script_content, status) VALUES (%s, %s, %s, 'pending') RETURNING id, farm_id, script_name, status, created_at;",
                (job.farm_id, job.script_name, job.script_content),
            )
            row = cur.fetchone()
        conn.commit()
        return dict(row)
    finally:
        conn.close()


@app.get("/api/robot/jobs/next")
def get_next_robot_job(request: Request, farm_id: str = "0320013", x_api_key: str = Header(default=None)):
    _verify_robot_or_admin(request, farm_id, x_api_key)
    conn = _get_robot_db()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT id, farm_id, script_name, script_content FROM robot_jobs WHERE farm_id = %s AND status = 'pending' ORDER BY id ASC LIMIT 1;",
                (farm_id,),
            )
            row = cur.fetchone()
            if not row:
                return {"job": None}
            cur.execute("UPDATE robot_jobs SET status = 'running' WHERE id = %s;", (row["id"],))
        conn.commit()
        return {"job": dict(row)}
    finally:
        conn.close()


@app.post("/api/robot/jobs/{job_id}/result")
def submit_robot_job_result(job_id: int, res: RobotJobResult, request: Request, x_api_key: str = Header(default=None)):
    conn = _get_robot_db()
    try:
        clean_status = (res.status or "failed").replace("\x00", "").strip()[:40] or "failed"
        clean_log = (res.log_output or "").replace("\x00", "")
        if len(clean_log) > 200000:
            clean_log = "...[TRUNCATED HEADER]...\n" + clean_log[-195000:]
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT farm_id FROM robot_jobs WHERE id = %s;", (job_id,))
            existing = cur.fetchone()
            if not existing:
                raise HTTPException(status_code=404, detail="Job not found")
            _verify_robot_or_admin(request, existing["farm_id"], x_api_key)
            cur.execute(
                "UPDATE robot_jobs SET status = %s, log_output = %s, completed_at = NOW() WHERE id = %s RETURNING id, farm_id, status, completed_at;",
                (clean_status, clean_log, job_id),
            )
            row = cur.fetchone()
        conn.commit()
        return dict(row)
    finally:
        conn.close()


@app.get("/api/robot/jobs/latest-log")
def get_latest_robot_log(request: Request, farm_id: str = "0320013", x_api_key: str = Header(default=None)):
    _verify_robot_or_admin(request, farm_id, x_api_key)
    conn = _get_robot_db()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT id, farm_id, script_name, status, log_output, created_at, completed_at FROM robot_jobs WHERE farm_id = %s ORDER BY id DESC LIMIT 1;",
                (farm_id,),
            )
            row = cur.fetchone()
        return dict(row) if row else {"message": "No jobs found"}
    finally:
        conn.close()


@app.get("/api/robot/jobs/{job_id}")
def get_robot_job_by_id(job_id: int, request: Request, x_api_key: str = Header(default=None)):
    conn = _get_robot_db()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT id, farm_id, script_name, status, log_output, created_at, completed_at FROM robot_jobs WHERE id = %s;",
                (job_id,),
            )
            row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        _verify_robot_or_admin(request, row["farm_id"], x_api_key)
        return dict(row)
    finally:
        conn.close()


@app.get("/api/robot/jobs")
def list_robot_jobs(request: Request, farm_id: str = "0320013", limit: int = 20, x_api_key: str = Header(default=None)):
    _verify_robot_or_admin(request, farm_id, x_api_key)
    lim = max(1, min(int(limit), 100))
    conn = _get_robot_db()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT id, farm_id, script_name, status, LEFT(COALESCE(log_output, ''), 500) AS log_preview, created_at, completed_at FROM robot_jobs WHERE farm_id = %s ORDER BY id DESC LIMIT %s;",
                (farm_id, lim),
            )
            rows = [dict(r) for r in cur.fetchall()]
        return {"farm_id": farm_id, "jobs": rows}
    finally:
        conn.close()
