import os
import psycopg2
from dotenv import load_dotenv

load_dotenv(".env.local")
db_url = os.getenv("DATABASE_URL")

with open("database/farm_schema.sql", "r", encoding="utf-8-sig") as f:
    sql_script = f.read()

conn = psycopg2.connect(db_url)
cur = conn.cursor()
cur.execute(sql_script)
conn.commit()

cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' ORDER BY table_name;")
tables = [r[0] for r in cur.fetchall()]
print("SUCCESS! Created tables in Neon:", tables)

cur.close()
conn.close()
