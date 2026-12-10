import os, time, json, httpx, psycopg2
from urllib.parse import urlunparse
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

load_dotenv(".env.local")
DB_URL = os.getenv("DATABASE_URL")

def get_herd_summary(farm_id: str = "0320013") -> dict:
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

TOOLS_MAP = {
    "get_herd_summary": get_herd_summary,
    "get_cow_details": get_cow_details,
    "get_milk_drop_alerts": get_milk_drop_alerts,
    "get_group_breakdown": get_group_breakdown,
}

TOOL_DECLARATIONS = [{
    "functionDeclarations": [
        {
            "name": "get_herd_summary",
            "description": "Returns overall herd counts, latest milking date, and average daily yield.",
            "parameters": {"type": "OBJECT", "properties": {"farm_id": {"type": "STRING"}}}
        },
        {
            "name": "get_cow_details",
            "description": "Returns full profile, group, latest milk yield, and last 10 events for a specific cow tag.",
            "parameters": {
                "type": "OBJECT",
                "properties": {"farm_tag": {"type": "STRING"}, "farm_id": {"type": "STRING"}},
                "required": ["farm_tag"]
            }
        },
        {
            "name": "get_milk_drop_alerts",
            "description": "Finds active milking cows whose latest yield dropped by at least drop_percent.",
            "parameters": {
                "type": "OBJECT",
                "properties": {"drop_percent": {"type": "NUMBER"}, "farm_id": {"type": "STRING"}}
            }
        },
        {
            "name": "get_group_breakdown",
            "description": "Returns active cow counts and average daily yield grouped by pen/group.",
            "parameters": {"type": "OBJECT", "properties": {"farm_id": {"type": "STRING"}}}
        }
    ]
}]

SYSTEM_INSTRUCTION = (
    "You are BakAI, an expert Israeli dairy herd management AI assistant for farm 0320013. "
    "Answer strictly in clear, professional Hebrew suitable for a dairy farmer. "
    "Rely exclusively on data returned by the tools. Never invent or estimate numbers."
)

def _get_available_models(headers: dict) -> list:
    url = urlunparse(("https", "generativelanguage.googleapis.com", "/v1beta/models", "", "", ""))
    r = httpx.get(url, headers=headers, timeout=15)
    if r.status_code != 200:
        return ["models/gemini-flash-latest"]
    models = []
    for m in r.json().get("models", []):
        name = m.get("name", "")
        methods = m.get("supportedGenerationMethods", [])
        if "generateContent" in methods and ("flash" in name or "pro" in name) and "exp" not in name and "tts" not in name and "image" not in name:
            models.append(name)
    # Prioritize 2.5-flash, 2.0-flash, pro, then flash-latest
    models.sort(key=lambda x: (0 if "2.5-flash" in x else (1 if "2.0-flash" in x else (2 if "pro" in x else 3))))
    return models[:5] or ["models/gemini-flash-latest"]

def _call_model_with_fallback(headers: dict, payload: dict):
    models = _get_available_models(headers)
    last_err = ""
    for model_path in models:
        url = urlunparse(("https", "generativelanguage.googleapis.com", f"/v1beta/{model_path}:generateContent", "", "", ""))
        for attempt in range(2):
            r = httpx.post(url, headers=headers, json=payload, timeout=30)
            if r.status_code == 200:
                return r.json(), None
            last_err = f"API_HTTP_{r.status_code} ({model_path}): {r.text}"
            if r.status_code in (429, 503):
                time.sleep(1.5)
            else:
                break
    return None, last_err

def ask_bakai(question: str, farm_id: str = "0320013") -> str:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return "ERROR: GEMINI_API_KEY is missing in .env.local"

    headers = {
        "Content-Type": "application/json",
        "X-goog-api-key": api_key
    }
    contents = [{"role": "user", "parts": [{"text": question}]}]

    for _ in range(5):
        payload = {
            "systemInstruction": {"parts": [{"text": SYSTEM_INSTRUCTION}]},
            "contents": contents,
            "tools": TOOL_DECLARATIONS,
            "generationConfig": {"temperature": 0.1}
        }
        data, err = _call_model_with_fallback(headers, payload)
        if err:
            return err

        cand = data["candidates"][0]["content"]
        contents.append(cand)

        parts = cand.get("parts", [])
        fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]
        if not fn_calls:
            return "".join(p.get("text", "") for p in parts)

        fn_responses = []
        for fc in fn_calls:
            fn_name = fc["name"]
            fn_args = fc.get("args", {})
            fn_args["farm_id"] = farm_id
            result = TOOLS_MAP[fn_name](**fn_args)
            fn_responses.append({
                "functionResponse": {
                    "name": fn_name,
                    "response": {"result": result}
                }
            })
        contents.append({"role": "user", "parts": fn_responses})

    return "ERROR: Max tool iterations reached"
