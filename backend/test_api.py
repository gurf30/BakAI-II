import json
from fastapi.testclient import TestClient
from backend.main import app

client = TestClient(app)

print("--- 1. בדיקת סיכום עדר ---")
res_summary = client.get("/api/farms/0320013/summary")
print("Status:", res_summary.status_code)
print(json.dumps(res_summary.json(), indent=2, default=str))

print("\n--- 2. בדיקת כרטיס פרה ראשונה ---")
# שליפת מספר כוויה קיים לבדיקה
import os, psycopg2
from dotenv import load_dotenv
load_dotenv(".env.local")
conn = psycopg2.connect(os.getenv("DATABASE_URL"))
cur = conn.cursor()
cur.execute("SELECT farm_tag FROM cattle_master_state WHERE last_milk_date IS NOT NULL LIMIT 1")
sample_tag = cur.fetchone()[0]
conn.close()

res_cow = client.get(f"/api/farms/0320013/cows/{sample_tag}")
print(f"Status (Tag {sample_tag}):", res_cow.status_code)
print(json.dumps(res_cow.json(), indent=2, default=str))
