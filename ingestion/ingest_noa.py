import os, glob, hashlib, csv, re, json
from datetime import datetime, timezone
import psycopg2
from psycopg2.extras import execute_values
from dotenv import load_dotenv

load_dotenv(".env.local")
conn = psycopg2.connect(os.getenv("DATABASE_URL"), connect_timeout=15)
cur = conn.cursor()

def extract_date_from_name(fn):
    m = re.search(r"(\d{2})(\d{2})(\d{4})", fn)
    if m:
        return datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    return datetime.min

# 1. ???? ????? ???? ??? ????? ????????? ?????
vs_files = sorted(glob.glob(r"C:\bkr_v1\files\vs0320013_*.csv"), key=lambda p: extract_date_from_name(os.path.basename(p)))
for fp in vs_files:
    fn = os.path.basename(fp)
    fh = hashlib.sha256(open(fp, "rb").read()).hexdigest()
    cur.execute("SELECT 1 FROM ingestions_log WHERE file_hash=%s AND status='VERIFIED'", (fh,))
    if cur.fetchone(): continue
    cur.execute("INSERT INTO ingestions_log (file_name,file_hash,file_type,status) VALUES (%s,%s,'VS_HERD','PROCESSING') RETURNING ingestion_id", (fn, fh))
    ing_id = cur.fetchone()[0]
    rows = {}
    with open(fp, "r", encoding="cp1255", errors="replace") as f:
        for r in csv.DictReader(f):
            gid = (r.get("\u05de\u05e1\u05e4\u05e8 \u05de\u05de\u05e9\u05dc\u05ea\u05d9") or "").strip()
            tag = (r.get("\u05de\u05e1' \u05db\u05d5\u05d5\u05d9\u05d4") or "").strip()
            if gid and tag:
                st = "EXITED" if "\u05d9\u05e6\u05d9\u05d0\u05d4" in (r.get("\u05ea\u05d0\u05d5\u05e8 \u05d0\u05d9\u05e8\u05d5\u05e2") or "") else "ACTIVE"
                rows[gid] = (gid, tag, st)
    if rows:
        execute_values(cur, "INSERT INTO animals (gov_id,farm_tag,herd_status) VALUES %s ON CONFLICT (gov_id) DO UPDATE SET farm_tag=EXCLUDED.farm_tag, herd_status=EXCLUDED.herd_status", list(rows.values()))
        cur.execute("INSERT INTO cattle_master_state (animal_uuid,farm_tag,herd_status) SELECT animal_uuid,farm_tag,herd_status FROM animals ON CONFLICT (animal_uuid) DO UPDATE SET farm_tag=EXCLUDED.farm_tag, herd_status=EXCLUDED.herd_status")
    cur.execute("UPDATE ingestions_log SET status='VERIFIED', records_processed=%s WHERE ingestion_id=%s", (len(rows), ing_id))
    conn.commit()
    print(f"[VERIFIED VS] {fn}: {len(rows)} rows")

# 2. ????? ????? ?????? ?????? ????? ????? ?????? (icba)
cur.execute("SELECT farm_tag, animal_uuid FROM animals")
tag_map = {r[0]: r[1] for r in cur.fetchall()}

icba_files = glob.glob(r"C:\bkr_v1\files\icba*.old") + glob.glob(r"C:\bkr_v1\files\filesold\icba0320013_*.dat")
milk_events = 0
for fp in sorted(icba_files):
    fn = os.path.basename(fp)
    fh = hashlib.sha256(open(fp, "rb").read()).hexdigest()
    cur.execute("SELECT 1 FROM ingestions_log WHERE file_hash=%s AND status='VERIFIED'", (fh,))
    if cur.fetchone(): continue
    lines = [l.rstrip("\r\n") for l in open(fp, "r", encoding="cp1255", errors="replace") if l.strip()]
    if not lines: continue
    try:
        dt = datetime.strptime(lines[0][:8].strip(), "%d/%m/%y").date()
    except ValueError: continue
    ev_ts = datetime(dt.year, dt.month, dt.day, tzinfo=timezone.utc)

    cur.execute("INSERT INTO ingestions_log (file_name,file_hash,file_type,status) VALUES (%s,%s,'ICBA_MILK','PROCESSING') RETURNING ingestion_id", (fn, fh))
    ing_id = cur.fetchone()[0]
    batch = {}
    for l in lines[1:]:
        if len(l) < 11: continue
        tag = l[:5].strip().lstrip("0") or "0"
        auid = tag_map.get(tag)
        if not auid: continue
        parts = l[5:].split()
        milks = [float(p) for p in parts[:3] if p.replace(".","",1).isdigit()]
        tot = round(sum(milks), 2)
        batch[auid] = (auid, "MILKING", ev_ts, "ICBA_DAT", ing_id, tot, json.dumps({"milkings": milks, "file": fn}))

    if batch:
        execute_values(cur, """
            INSERT INTO events_ledger (animal_uuid,event_category,event_date,source_system,ingestion_id,numeric_value,payload)
            VALUES %s ON CONFLICT (animal_uuid,event_category,event_date,source_system) DO UPDATE SET numeric_value=EXCLUDED.numeric_value, payload=EXCLUDED.payload
        """, list(batch.values()))
        milk_events += len(batch)

    cur.execute("UPDATE ingestions_log SET status='VERIFIED', records_processed=%s WHERE ingestion_id=%s", (len(batch), ing_id))
    conn.commit()
    print(f"[VERIFIED MILK] {fn} ({dt}): {len(batch)} cows")

cur.execute("""
    UPDATE cattle_master_state cms SET last_milk_date = sub.dt, last_daily_yield = sub.val, last_milk_source = 'ICBA_DAT'
    FROM (SELECT DISTINCT ON (animal_uuid) animal_uuid, event_date::date AS dt, numeric_value AS val FROM events_ledger WHERE event_category='MILKING' ORDER BY animal_uuid, event_date DESC) sub
    WHERE cms.animal_uuid = sub.animal_uuid
""")
conn.commit()
cur.execute("SELECT COUNT(*), MAX(last_milk_date), ROUND(AVG(last_daily_yield),1) FROM cattle_master_state WHERE last_milk_date IS NOT NULL")
print("Milk Summary (cows_with_milk, latest_date, avg_yield):", cur.fetchall()[0])
conn.close()
