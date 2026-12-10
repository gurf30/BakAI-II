import os
from fastapi import FastAPI, HTTPException, Header
import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

load_dotenv(".env.local")
DB_URL = os.getenv("DATABASE_URL")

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

from pydantic import BaseModel
from backend.ai_agent import ask_bakai

class AskRequest(BaseModel):
    question: str

@app.post("/api/farms/{farm_id}/ask")
def ask_farm_agent(farm_id: str, req: AskRequest):
    if farm_id != "0320013":
        raise HTTPException(status_code=403, detail="Unauthorized or unknown farm_id")
    answer = ask_bakai(req.question, farm_id=farm_id)
    return {"farm_id": farm_id, "question": req.question, "answer": answer}

from fastapi.responses import FileResponse

@app.get("/")
def serve_chat_ui():
    return FileResponse("frontend/index.html")
