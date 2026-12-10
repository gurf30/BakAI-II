import os, json, psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv(".env.local")
DB_URL = os.getenv("DATABASE_URL")

# --- Deterministic Herd Data Tools (Zero AI Hallucination) ---

def get_herd_summary(farm_id: str = "0320013") -> dict:
    """Returns overall herd counts, latest milking date, and average daily yield."""
    conn = psycopg2.connect(DB_URL, cursor_factory=RealDictCursor)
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
    res = dict(cur.fetchone())
    conn.close()
    return json.loads(json.dumps(res, default=str))

def get_cow_details(farm_tag: str, farm_id: str = "0320013") -> dict:
    """Returns full profile, group, latest milk yield, and last 10 events for a specific cow tag."""
    conn = psycopg2.connect(DB_URL, cursor_factory=RealDictCursor)
    cur = conn.cursor()
    cur.execute("""
        SELECT a.gov_id, a.farm_tag, a.birth_date, a.sex, a.breed,
               cms.herd_status, cms.current_group, cms.last_milk_date, cms.last_daily_yield
        FROM animals a
        JOIN cattle_master_state cms ON a.animal_uuid = cms.animal_uuid
        WHERE a.farm_tag = %s
    """, (str(farm_tag).strip(),))
    cow = cur.fetchone()
    if not cow:
        conn.close()
        return {"error": f"Cow tag {farm_tag} not found"}

    cur.execute("""
        SELECT event_category, event_date::date AS date, numeric_value, payload
        FROM events_ledger e
        JOIN animals a ON e.animal_uuid = a.animal_uuid
        WHERE a.farm_tag = %s
        ORDER BY event_date DESC
        LIMIT 10
    """, (str(farm_tag).strip(),))
    events = [dict(r) for r in cur.fetchall()]
    conn.close()
    return json.loads(json.dumps({"cow": dict(cow), "recent_events": events}, default=str))

def get_milk_drop_alerts(drop_percent: float = 20.0, farm_id: str = "0320013") -> list:
    """Finds active milking cows whose latest yield dropped by at least drop_percent compared to their previous milking."""
    conn = psycopg2.connect(DB_URL, cursor_factory=RealDictCursor)
    cur = conn.cursor()
    cur.execute("""
        WITH ranked_milk AS (
            SELECT a.farm_tag, cms.current_group, e.event_date::date AS dt, e.numeric_value AS yield,
                   ROW_NUMBER() OVER (PARTITION BY a.animal_uuid ORDER BY e.event_date DESC) AS rn
            FROM events_ledger e
            JOIN animals a ON e.animal_uuid = a.animal_uuid
            JOIN cattle_master_state cms ON a.animal_uuid = cms.animal_uuid
            WHERE e.event_category = 'MILKING' AND cms.herd_status = 'ACTIVE'
        )
        SELECT m1.farm_tag, m1.current_group, m1.dt AS latest_date,
               m2.yield AS prev_yield, m1.yield AS latest_yield,
               ROUND(((m2.yield - m1.yield) / NULLIF(m2.yield, 0)) * 100, 1) AS drop_pct
        FROM ranked_milk m1
        JOIN ranked_milk m2 ON m1.farm_tag = m2.farm_tag AND m1.rn = 1 AND m2.rn = 2
        WHERE m2.yield > 10 AND ((m2.yield - m1.yield) / m2.yield) * 100 >= %s
        ORDER BY drop_pct DESC
        LIMIT 15
    """, (drop_percent,))
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return json.loads(json.dumps(rows, default=str))

def get_group_breakdown(farm_id: str = "0320013") -> list:
    """Returns active cow counts and average daily yield grouped by pen/group."""
    conn = psycopg2.connect(DB_URL, cursor_factory=RealDictCursor)
    cur = conn.cursor()
    cur.execute("""
        SELECT COALESCE(current_group, 'UNASSIGNED') AS group_name,
               COUNT(*) AS total_cows,
               COUNT(*) FILTER (WHERE last_milk_date IS NOT NULL) AS milking_cows,
               ROUND(AVG(last_daily_yield), 2) AS avg_yield
        FROM cattle_master_state
        WHERE herd_status = 'ACTIVE'
        GROUP BY current_group
        ORDER BY total_cows DESC
    """)
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return json.loads(json.dumps(rows, default=str))

# --- AI Agent Entry Point ---

SYSTEM_INSTRUCTION = """
You are BakAI (בקאי), an expert Israeli dairy herd management AI assistant for farm 0320013.
Rules:
1. Answer strictly in clear, professional Hebrew suitable for a dairy farmer.
2. ALWAYS rely exclusively on data returned by the provided tools. Never invent or estimate numbers.
3. If a cow or data point is not found, state so clearly.
4. Highlight actionable insights (such as sudden milk drops or group anomalies) concisely.
"""

def ask_bakai(question: str, farm_id: str = "0320013") -> str:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return "ERROR: GEMINI_API_KEY is missing in .env.local"

    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=question,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            tools=[get_herd_summary, get_cow_details, get_milk_drop_alerts, get_group_breakdown],
            temperature=0.1,
        ),
    )
    return response.text

if __name__ == "__main__":
    print("--- Testing Deterministic Agent Tools ---")
    print("1. Summary:", get_herd_summary())
    print("2. Groups:", get_group_breakdown())
    print("3. Milk Drops (>=20%):", get_milk_drop_alerts(20.0))
