import hashlib
import logging
import os
from pathlib import Path

import psycopg2
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from psycopg2.extras import RealDictCursor
from pydantic import BaseModel

from backend.ai_agent import ask_bakai
from ingestion.ingest_noa_events import (
    LAYOUTS as NOA_EVENT_LAYOUTS,
    ingest_workbook as ingest_noa_events_workbook,
)
from ingestion.ingest_noa_export import ingest_file as ingest_noa_export_file
from ingestion.ingest_noa_herd import ingest_workbook as ingest_noa_herd_workbook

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


def get_db_conn(farm_id: str):
    # ???? 1 ???? ???? ??????? ?? ????; ????? ???? ?????? ??? ???? bakai_central
    if farm_id != "0320013":
        raise HTTPException(status_code=403, detail="Unauthorized or unknown farm_id")
    return psycopg2.connect(DB_URL, cursor_factory=RealDictCursor)


@app.get("/api/farms/{farm_id}/summary")
def get_herd_summary(farm_id: str):
    conn = get_db_conn(farm_id)
    cur = conn.cursor()
    cur.execute("""
        SELECT
            COUNT(*) FILTER (WHERE herd_status = 'ACTIVE') AS active_cows,
            COUNT(*) FILTER (WHERE herd_status = 'EXITED') AS exited_cows,
            COUNT(*) FILTER (WHERE last_milk_date IS NOT NULL AND herd_status = 'ACTIVE') AS milking_cows,
            MAX(last_milk_date) AS latest_milk_date,
            ROUND(AVG(last_daily_yield) FILTER (WHERE herd_status = 'ACTIVE'), 2) AS avg_daily_yield
        FROM cattle_master_state
    """)
    summary = cur.fetchone()
    conn.close()
    return {"farm_id": farm_id, "summary": summary}


@app.get("/api/farms/{farm_id}/cows/{farm_tag}")
def get_cow_card(farm_id: str, farm_tag: str):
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
        ORDER BY event_date DESC
        LIMIT 14
    """, (cow["animal_uuid"],))
    history = cur.fetchall()
    conn.close()
    return {"farm_id": farm_id, "cow": cow, "recent_events": history}


class AskRequest(BaseModel):
    question: str


@app.post("/api/farms/{farm_id}/ask")
def ask_farm_agent(farm_id: str, req: AskRequest):
    if farm_id != "0320013":
        raise HTTPException(status_code=403, detail="Unauthorized or unknown farm_id")
    answer = ask_bakai(req.question, farm_id=farm_id)
    return {"farm_id": farm_id, "question": req.question, "answer": answer}


@app.get("/")
def serve_chat_ui():
    return FileResponse("frontend/index.html")


INBOX_DIR = Path("backend/received_files")
INBOX_DIR.mkdir(parents=True, exist_ok=True)
NOA_EVENT_REPORT_TYPES = {layout.prefix.rstrip("_").lower() for layout in NOA_EVENT_LAYOUTS}


def _run_background_ingestion(saved_path: Path, farm_id: str, report_type: str) -> None:
    """Dispatch a verified upload to the appropriate ingestion module in a background worker."""
    rtype = report_type.strip().lower()
    logger.info(
        "[INGEST_BG] Starting background ingestion farm_id=%s report_type=%s file=%s",
        farm_id,
        report_type,
        saved_path.name,
    )
    try:
        if rtype == "noa_herd":
            result = ingest_noa_herd_workbook(saved_path)
            logger.info("[INGEST_BG] Completed ingest_noa_herd file=%s result=%s", saved_path.name, result)
        elif rtype in NOA_EVENT_REPORT_TYPES:
            result = ingest_noa_events_workbook(saved_path)
            logger.info("[INGEST_BG] Completed ingest_noa_events file=%s result=%s", saved_path.name, result)
        elif saved_path.suffix.lower() == ".xlsx" and rtype != "icba_milk":
            lower_name = saved_path.name.lower()
            if lower_name.startswith("noa_herd_"):
                result = ingest_noa_herd_workbook(saved_path)
                logger.info(
                    "[INGEST_BG] Completed ingest_noa_herd (filename match) file=%s result=%s",
                    saved_path.name,
                    result,
                )
            elif any(lower_name.startswith(layout.prefix) for layout in NOA_EVENT_LAYOUTS):
                result = ingest_noa_events_workbook(saved_path)
                logger.info(
                    "[INGEST_BG] Completed ingest_noa_events (filename match) file=%s result=%s",
                    saved_path.name,
                    result,
                )
            else:
                status = ingest_noa_export_file(saved_path, report_type)
                logger.info(
                    "[INGEST_BG] Completed ingest_noa_export file=%s report_type=%s status=%s",
                    saved_path.name,
                    report_type,
                    status,
                )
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


@app.post("/api/farms/{farm_id}/ingest")
async def ingest_farm_file(
    farm_id: str,
    background_tasks: BackgroundTasks,
    report_type: str = Form(...),
    expected_sha256: str = Form(...),
    file: UploadFile = File(...),
):
    if farm_id != "0320013":
        raise HTTPException(status_code=403, detail="Unauthorized or unknown farm_id")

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


def _verify_robot_token(x_api_key: str = Header(default=None)):
    expected = os.getenv("API_KEY") or os.getenv("AGENT_API_KEY") or os.getenv("BAKAI_API_KEY")
    if expected and x_api_key != expected:
        raise HTTPException(status_code=401, detail="Invalid API Key")


class RobotJobCreate(BaseModel):
    farm_id: str = "0320013"
    script_name: str
    script_content: str


class RobotJobResult(BaseModel):
    status: str
    log_output: str


@app.post("/api/robot/jobs")
def create_robot_job(job: RobotJobCreate, x_api_key: str = Header(default=None)):
    _verify_robot_token(x_api_key)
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
def get_next_robot_job(farm_id: str = "0320013", x_api_key: str = Header(default=None)):
    _verify_robot_token(x_api_key)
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
def submit_robot_job_result(job_id: int, res: RobotJobResult, x_api_key: str = Header(default=None)):
    _verify_robot_token(x_api_key)
    conn = _get_robot_db()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "UPDATE robot_jobs SET status = %s, log_output = %s, completed_at = NOW() WHERE id = %s RETURNING id, status, completed_at;",
                (res.status, res.log_output, job_id),
            )
            row = cur.fetchone()
        conn.commit()
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        return dict(row)
    finally:
        conn.close()


@app.get("/api/robot/jobs/latest-log")
def get_latest_robot_log(farm_id: str = "0320013"):
    conn = _get_robot_db()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT id, script_name, status, log_output, created_at, completed_at FROM robot_jobs WHERE farm_id = %s ORDER BY id DESC LIMIT 1;",
                (farm_id,),
            )
            row = cur.fetchone()
        return dict(row) if row else {"message": "No jobs found"}
    finally:
        conn.close()
