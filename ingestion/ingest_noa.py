import os, glob, hashlib, csv, re, json
from datetime import datetime, timezone
import psycopg2
from psycopg2.extras import execute_values
from dotenv import load_dotenv

load_dotenv("../.env.local")
load_dotenv(".env.local")

conn = psycopg2.connect(os.getenv("DATABASE_URL"), connect_timeout=15)
cur = conn.cursor()

# Ensure unique index on events_ledger for idempotent event upserts
cur.execute("""
    CREATE UNIQUE INDEX IF NOT EXISTS idx_events_ledger_unique 
    ON events_ledger (animal_uuid, event_category, event_date, source_system)
""")
conn.commit()

def extract_date_from_name(fn):
    m = re.search(r"(\d{2})(\d{2})(\d{4})", fn)
    if m:
        return datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    return datetime.min

def parse_dmy(val):
    val = (val or "").strip()
    for fmt in ("%d/%m/%Y", "%Y/%m/%d", "%d/%m/%y"):
        try:
            return datetime.strptime(val, fmt).date()
        except ValueError:
            pass
    return None

# 1. Ingest VS Herd Files (Full demographics, lineage & group)
vs_files = sorted(glob.glob(r"C:\bkr_v1\files\vs0320013_*.csv"), key=lambda p: extract_date_from_name(os.path.basename(p)))
for fp in vs_files:
    fn = os.path.basename(fp)
    fh = hashlib.sha256(open(fp, "rb").read()).hexdigest()
    cur.execute("SELECT 1 FROM ingestions_log WHERE file_hash=%s AND status='VERIFIED_V2'", (fh,))
    if cur.fetchone():
        continue
    cur.execute("INSERT INTO ingestions_log (file_name,file_hash,file_type,status) VALUES (%s,%s,'VS_HERD_V2','PROCESSING') ON CONFLICT (file_hash) DO UPDATE SET status='PROCESSING', file_type='VS_HERD_V2' RETURNING ingestion_id", (fn, fh))
    ing_id = cur.fetchone()[0]
    rows = {}
    with open(fp, "r", encoding="cp1255", errors="replace") as f:
        for r in csv.reader(f):
            if not r or len(r) < 5 or r[0].strip() == "\u05de\u05e1\u05e4\u05e8 \u05de\u05de\u05e9\u05dc\u05ea\u05d9":
                continue
            gid = r[0].strip()
            bdate = parse_dmy(r[1]) if len(r) > 1 else None
            sex_raw = r[2].strip() if len(r) > 2 else ""
            sex = "F" if "\u05e0" in sex_raw else ("M" if "\u05d6" in sex_raw else None)
            breed = (r[3].strip() or None) if len(r) > 3 else None
            tag = r[4].strip() if len(r) > 4 else ""
            group = (r[7].strip() or None) if len(r) > 7 else None
            dam_gid = (r[11].strip() or None) if len(r) > 11 else None
            ev_desc = r[12].strip() if len(r) > 12 else ""
            chip = (r[13].strip() or None) if len(r) > 13 else None
            if gid and tag:
                st = "EXITED" if "\u05d9\u05e6\u05d9\u05d0\u05d4" in ev_desc else "ACTIVE"
                rows[gid] = (gid, tag, chip, dam_gid, bdate, sex, breed, st, group)
    if rows:
        execute_values(cur, """
            INSERT INTO animals (gov_id,farm_tag,rfid_chip,dam_gov_id,birth_date,sex,breed,herd_status,current_group)
            VALUES %s ON CONFLICT (gov_id) DO UPDATE SET
                farm_tag=EXCLUDED.farm_tag,
                rfid_chip=COALESCE(EXCLUDED.rfid_chip, animals.rfid_chip),
                dam_gov_id=COALESCE(EXCLUDED.dam_gov_id, animals.dam_gov_id),
                birth_date=COALESCE(EXCLUDED.birth_date, animals.birth_date),
                sex=COALESCE(EXCLUDED.sex, animals.sex),
                breed=COALESCE(EXCLUDED.breed, animals.breed),
                herd_status=EXCLUDED.herd_status,
                current_group=COALESCE(EXCLUDED.current_group, animals.current_group),
                updated_at=NOW()
        """, list(rows.values()))
        cur.execute("""
            INSERT INTO cattle_master_state (animal_uuid,farm_tag,herd_status,current_group)
            SELECT animal_uuid,farm_tag,herd_status,current_group FROM animals
            ON CONFLICT (animal_uuid) DO UPDATE SET
                farm_tag=EXCLUDED.farm_tag,
                herd_status=EXCLUDED.herd_status,
                current_group=COALESCE(EXCLUDED.current_group, cattle_master_state.current_group),
                updated_at=NOW()
        """)
    cur.execute("UPDATE ingestions_log SET status='VERIFIED_V2', records_processed=%s WHERE ingestion_id=%s", (len(rows), ing_id))
    conn.commit()
    print(f"[VERIFIED VS_V2] {fn}: {len(rows)} rows")

# Build tag -> animal_uuid map (prefer ACTIVE, most recently updated animal on reused tags)
cur.execute("SELECT farm_tag, animal_uuid FROM animals ORDER BY (herd_status = 'ACTIVE') ASC, updated_at ASC")
tag_map = {r[0]: r[1] for r in cur.fetchall()}

# 2. Ingest Yezia Events & Exits (Farm 0320013 ONLY)
yezia_files = sorted(glob.glob(r"C:\bkr_v1\files\yezia_me0320013_*.csv"))
yezia_events_total = 0
for fp in yezia_files:
    fn = os.path.basename(fp)
    fh = hashlib.sha256(open(fp, "rb").read()).hexdigest()
    cur.execute("SELECT 1 FROM ingestions_log WHERE file_hash=%s AND status='VERIFIED'", (fh,))
    if cur.fetchone():
        continue
    cur.execute("INSERT INTO ingestions_log (file_name,file_hash,file_type,status) VALUES (%s,%s,'YEZIA_EVENTS','PROCESSING') RETURNING ingestion_id", (fn, fh))
    ing_id = cur.fetchone()[0]
    ev_batch = {}
    exited_uuids = set()
    file_date = None

    with open(fp, "r", encoding="cp1255", errors="replace") as f:
        for r in csv.reader(f):
            if not r or len(r) < 2:
                continue
            code = r[0].strip()
            if code == "00" and len(r) > 2:
                file_date = parse_dmy(r[2])
                continue
            tag = r[1].strip().lstrip("0") or "0"
            auid = tag_map.get(tag)
            if not auid:
                continue

            cat = None
            dt = None
            num_val = None
            if code == "01" and len(r) > 3:
                cat = "CALVING"
                dt = parse_dmy(r[3])
            elif code == "02" and len(r) > 3:
                cat = "INSEMINATION"
                dt = parse_dmy(r[3])
            elif code == "13" and len(r) > 2:
                cat = "PREG_CHECK"
                dt = parse_dmy(r[2])
            elif code == "15":
                cat = "EXIT"
                dt = (parse_dmy(r[2]) if len(r) > 2 else None) or file_date
                exited_uuids.add(auid)

            if cat and dt:
                ev_ts = datetime(dt.year, dt.month, dt.day, tzinfo=timezone.utc)
                ev_batch[(auid, cat, ev_ts)] = (auid, cat, ev_ts, "NOA_YEZIA", ing_id, num_val, json.dumps({"code": code, "raw": r[:10], "file": fn}))

    if ev_batch:
        execute_values(cur, """
            INSERT INTO events_ledger (animal_uuid,event_category,event_date,source_system,ingestion_id,numeric_value,payload)
            VALUES %s ON CONFLICT (animal_uuid,event_category,event_date,source_system)
            DO UPDATE SET payload=EXCLUDED.payload, ingestion_id=EXCLUDED.ingestion_id
        """, list(ev_batch.values()))
        yezia_events_total += len(ev_batch)

    if exited_uuids:
        cur.execute("UPDATE animals SET herd_status='EXITED', updated_at=NOW() WHERE animal_uuid = ANY(%s::uuid[])", (list(exited_uuids),))
        cur.execute("UPDATE cattle_master_state SET herd_status='EXITED', updated_at=NOW() WHERE animal_uuid = ANY(%s::uuid[])", (list(exited_uuids),))

    cur.execute("UPDATE ingestions_log SET status='VERIFIED', records_processed=%s WHERE ingestion_id=%s", (len(ev_batch), ing_id))
    conn.commit()

if yezia_events_total:
    print(f"[VERIFIED YEZIA] Processed {len(yezia_files)} files -> {yezia_events_total} herd events ingested")

# 3. Ingest ICBA Daily Milkings
icba_files = glob.glob(r"C:\bkr_v1\files\icba*.old") + glob.glob(r"C:\bkr_v1\files\filesold\icba0320013_*.dat")
for fp in sorted(icba_files):
    fn = os.path.basename(fp)
    fh = hashlib.sha256(open(fp, "rb").read()).hexdigest()
    cur.execute("SELECT 1 FROM ingestions_log WHERE file_hash=%s AND status='VERIFIED'", (fh,))
    if cur.fetchone():
        continue
    lines = [l.rstrip("\r\n") for l in open(fp, "r", encoding="cp1255", errors="replace") if l.strip()]
    if not lines:
        continue
    try:
        dt = datetime.strptime(lines[0][:8].strip(), "%d/%m/%y").date()
    except ValueError:
        continue
    ev_ts = datetime(dt.year, dt.month, dt.day, tzinfo=timezone.utc)

    cur.execute("INSERT INTO ingestions_log (file_name,file_hash,file_type,status) VALUES (%s,%s,'ICBA_MILK','PROCESSING') RETURNING ingestion_id", (fn, fh))
    ing_id = cur.fetchone()[0]
    batch = {}
    for l in lines[1:]:
        if len(l) < 11:
            continue
        tag = l[:5].strip().lstrip("0") or "0"
        auid = tag_map.get(tag)
        if not auid:
            continue
        parts = l[5:].split()
        milks = [float(p) for p in parts[:3] if p.replace(".","",1).isdigit()]
        tot = round(sum(milks), 2)
        batch[auid] = (auid, "MILKING", ev_ts, "ICBA_DAT", ing_id, tot, json.dumps({"milkings": milks, "file": fn}))

    if batch:
        execute_values(cur, """
            INSERT INTO events_ledger (animal_uuid,event_category,event_date,source_system,ingestion_id,numeric_value,payload)
            VALUES %s ON CONFLICT (animal_uuid,event_category,event_date,source_system) DO UPDATE SET numeric_value=EXCLUDED.numeric_value, payload=EXCLUDED.payload
        """, list(batch.values()))

    cur.execute("UPDATE ingestions_log SET status='VERIFIED', records_processed=%s WHERE ingestion_id=%s", (len(batch), ing_id))
    conn.commit()
    print(f"[VERIFIED MILK] {fn} ({dt}): {len(batch)} cows")

cur.execute("""
    UPDATE cattle_master_state cms SET last_milk_date = sub.dt, last_daily_yield = sub.val, last_milk_source = 'ICBA_DAT'
    FROM (SELECT DISTINCT ON (animal_uuid) animal_uuid, event_date::date AS dt, numeric_value AS val FROM events_ledger WHERE event_category='MILKING' ORDER BY animal_uuid, event_date DESC) sub
    WHERE cms.animal_uuid = sub.animal_uuid
""")
conn.commit()

cur.execute("SELECT event_category, COUNT(*) FROM events_ledger GROUP BY event_category ORDER BY COUNT(*) DESC")
print("Events Summary:", cur.fetchall())
conn.close()



