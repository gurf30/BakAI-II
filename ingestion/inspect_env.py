import os, glob, psycopg2
from dotenv import load_dotenv

load_dotenv(".env.local")

print("--- 1. Files in C:\\bkr_v1\\files ---")
files = sorted(glob.glob(r"C:\bkr_v1\files\*.*"))
for f in files[-30:]:
    print(os.path.basename(f))

print("\n--- 2. Database Schema Columns ---")
conn = psycopg2.connect(os.getenv("DATABASE_URL"))
cur = conn.cursor()
for tbl in ["animals", "cattle_master_state", "events_ledger"]:
    cur.execute("""
        SELECT column_name, data_type 
        FROM information_schema.columns 
        WHERE table_name = %s ORDER BY ordinal_position
    """, (tbl,))
    cols = [f"{r[0]} ({r[1]})" for r in cur.fetchall()]
    print(f"Table {tbl}: {', '.join(cols)}")
conn.close()
