import os, psycopg2
from dotenv import load_dotenv

load_dotenv(".env.local")
conn = psycopg2.connect(os.getenv("DATABASE_URL"))
cur = conn.cursor()

cur.execute("""
    WITH latest_dt AS (SELECT MAX(last_milk_date) AS mx FROM cattle_master_state)
    UPDATE cattle_master_state cms
    SET current_group = CASE
        WHEN cms.herd_status = 'EXITED' THEN 'EXITED'
        WHEN cms.last_milk_date >= (SELECT mx - INTERVAL '7 days' FROM latest_dt) THEN 'Active Milking'
        WHEN a.birth_date > CURRENT_DATE - INTERVAL '22 months' THEN 'Heifers'
        ELSE 'Dry / Non-Milking'
    END,
    updated_at = NOW()
    FROM animals a
    WHERE cms.animal_uuid = a.animal_uuid
      AND (cms.current_group IS NULL OR cms.current_group IN ('Active Milking', 'Heifers', 'Dry / Non-Milking'))
""")
cur.execute("""
    UPDATE animals a
    SET current_group = cms.current_group
    FROM cattle_master_state cms
    WHERE a.animal_uuid = cms.animal_uuid
      AND (a.current_group IS NULL OR a.current_group IN ('Active Milking', 'Heifers', 'Dry / Non-Milking'))
""")
conn.commit()

cur.execute("SELECT herd_status, current_group, COUNT(*) FROM cattle_master_state GROUP BY 1, 2 ORDER BY 1, 3 DESC")
print("Updated Groups:", cur.fetchall())
conn.close()
