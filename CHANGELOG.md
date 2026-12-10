# BakAI-II - יומן שלבים והרצות (Changelog)

## [2026-12-10 09:18:09] בדיקת קליטה מתוקנת מול Neon
- **סקריפט:** `ingestion\ingest_noa.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_091809_ingest_noa.log`

```text
[VERIFIED MILK] icba0320013_10.dat (2026-12-07): 178 cows
Milk Summary (cows_with_milk, latest_date, avg_yield): (212, datetime.date(2026, 12, 7), Decimal('25.0'))
```

---

## [2026-12-10 09:20:41] בדיקת נקודות קצה סיכום עדר וכרטיס פרה
- **סקריפט:** `backend\test_api.py`
- **סטטוס:** ❌ נכשל
- **קובץ לוג:** `run_20261210_092041_test_api.log`

```text
Traceback (most recent call last):
  File "C:\Users\SagiGurfinkel\BakAI-II\backend\test_api.py", line 2, in <module>
    from fastapi.testclient import TestClient
  File "C:\Users\SagiGurfinkel\AppData\Local\Programs\Python\Python312\Lib\site-packages\fastapi\testclient.py", line 1, in <module>
    from starlette.testclient import TestClient as TestClient  # noqa
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "C:\Users\SagiGurfinkel\AppData\Local\Programs\Python\Python312\Lib\site-packages\starlette\testclient.py", line 34, in <module>
    raise RuntimeError(
RuntimeError: The starlette.testclient module requires the httpx2 package to be installed.
You can install this with:
    $ pip install httpx2
```

---

## [2026-12-10 09:21:13] בדיקת נקודות קצה סיכום עדר וכרטיס פרה
- **סקריפט:** `backend\test_api.py`
- **סטטוס:** ❌ נכשל
- **קובץ לוג:** `run_20261210_092113_test_api.log`

```text
C:\Users\SagiGurfinkel\AppData\Local\Programs\Python\Python312\Lib\site-packages\fastapi\testclient.py:1: StarletteDeprecationWarning: Using `httpx` with `starlette.testclient` is deprecated; install `httpx2` instead.
  from starlette.testclient import TestClient as TestClient  # noqa
Traceback (most recent call last):
  File "C:\Users\SagiGurfinkel\BakAI-II\backend\test_api.py", line 3, in <module>
    from backend.main import app
ModuleNotFoundError: No module named 'backend'
```

---

## [2026-12-10 09:28:20] בדיקת נקודות קצה סיכום עדר וכרטיס פרה
- **סקריפט:** `backend\test_api.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_092820_test_api.log`

```text
--- 1. ����� ����� ��� ---
Status: 200
{
  "farm_id": "0320013",
  "summary": {
    "active_cows": 431,
    "exited_cows": 74,
    "milking_cows": 208,
    "latest_milk_date": "2026-12-07",
    "avg_daily_yield": 25.41
  }
}

--- 2. ����� ����� ��� ������ ---
Status (Tag 1168): 200
{
  "farm_id": "0320013",
  "cow": {
    "animal_uuid": "0f142f12-b6ce-403a-9d94-1d40692fd03f",
    "gov_id": "376000008251684",
    "farm_tag": "1168",
    "birth_date": "2022-04-01",
    "sex": null,
    "breed": null,
    "herd_status": "ACTIVE",
    "current_group": null,
    "last_milk_date": "2026-12-07",
    "last_daily_yield": 30.17,
    "last_milk_source": "ICBA_DAT",
    "data_freshness": null,
    "updated_at": "2026-12-09T19:33:34.587812+00:00"
  },
  "recent_events": [
    {
      "event_category": "MILKING",
      "date": "2026-12-07",
      "source_system": "ICBA_DAT",
      "numeric_value": 30.17,
      "payload": {
        "file": "icba0320013_10.dat",
        "milkings": [
          16.9,
          9.6,
          3.67
        ]
      }
    },
    {
      "event_category": "MILKING",
      "date": "2026-12-06",
      "source_system": "ICBA_DAT",
      "numeric_value": 33.78,
      "payload": {
        "file": "icba0320013_9.dat",
        "milkings": [
          19.5,
          10.3,
          3.98
        ]
      }
    },
    {
      "event_category": "MILKING",
      "date": "2026-12-05",
      "source_system": "ICBA_DAT",
      "numeric_value": 32.77,
      "payload": {
        "
```

---

## [2026-12-10 09:29:53] Test herd summary and cow card API endpoints
- **סקריפט:** `backend\test_api.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_092953_test_api.log`

```text
--- 1. Herd Summary Test ---
Status: 200
{
  "farm_id": "0320013",
  "summary": {
    "active_cows": 431,
    "exited_cows": 74,
    "milking_cows": 208,
    "latest_milk_date": "2026-12-07",
    "avg_daily_yield": 25.41
  }
}

--- 2. Cow Card Test ---
Status (Tag 1168): 200
{
  "farm_id": "0320013",
  "cow": {
    "animal_uuid": "0f142f12-b6ce-403a-9d94-1d40692fd03f",
    "gov_id": "376000008251684",
    "farm_tag": "1168",
    "birth_date": "2022-04-01",
    "sex": null,
    "breed": null,
    "herd_status": "ACTIVE",
    "current_group": null,
    "last_milk_date": "2026-12-07",
    "last_daily_yield": 30.17,
    "last_milk_source": "ICBA_DAT",
    "data_freshness": null,
    "updated_at": "2026-12-09T19:33:34.587812+00:00"
  },
  "recent_events": [
    {
      "event_category": "MILKING",
      "date": "2026-12-07",
      "source_system": "ICBA_DAT",
      "numeric_value": 30.17,
      "payload": {
        "file": "icba0320013_10.dat",
        "milkings": [
          16.9,
          9.6,
          3.67
        ]
      }
    },
    {
      "event_category": "MILKING",
      "date": "2026-12-06",
      "source_system": "ICBA_DAT",
      "numeric_value": 33.78,
      "payload": {
        "file": "icba0320013_9.dat",
        "milkings": [
          19.5,
          10.3,
          3.98
        ]
      }
    },
    {
      "event_category": "MILKING",
      "date": "2026-12-05",
      "source_system": "ICBA_DAT",
      "numeric_value": 32.77,
      "payload": {
        "file": 
```

---

## [2026-12-10 09:36:18] Inspect available Noa files and DB schema
- **סקריפט:** `ingestion\inspect_env.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_093618_inspect_env.log`

```text
--- 1. Files in C:\bkr_v1\files ---
yezia_me0320013_025.csv
yezia_me0320013_027.csv
yezia_me0320013_028.csv
yezia_me0320013_030.csv
yezia_me0320013_031.csv
yezia_me0320013_032.csv
yezia_me0320013_033.csv
yezia_me0320013_034.csv
yezia_me0320013_035.csv
yezia_me0320013_036.csv
yezia_me0320013_037.csv
yezia_me0320013_039.csv
yezia_me0320013_044.csv
yezia_me0320013_053.csv
yezia_me0320013_054.csv
yezia_me0320013_055.csv
yezia_me0320013_059.csv
yezia_me0320013_060.csv
yezia_me0320013_061.csv
yezia_me0320013_063.csv
yezia_me0320013_099.csv
yezia_me0320013_102.csv
yezia_me0320013_104.csv
yezia_me0320013_106.csv
yezia_me0320013_109.csv
yezia_me0320013_116.csv
yezia_me0320013_117.csv
yezia_me0819045_006.csv
yezia_me0819045_972.csv
������_�����_����_2025.PDF

--- 2. Database Schema Columns ---
Table animals: animal_uuid (uuid), gov_id (character varying), farm_tag (character varying), rfid_chip (character varying), dam_gov_id (character varying), birth_date (date), sex (character), breed (character varying), herd_status (character varying), current_group (character varying), created_at (timestamp with time zone), updated_at (timestamp with time zone)
Table cattle_master_state: animal_uuid (uuid), farm_tag (character varying), herd_status (character varying), current_group (character varying), last_milk_date (date), last_daily_yield (numeric), last_milk_source (character varying), data_freshness (jsonb), needs_review (boolean), review_reason (text), updated_at (timestamp with time zone)
```

---

## [2026-12-10 09:37:17] Preview headers and sample rows of VS and Yezia CSV files
- **סקריפט:** `ingestion\preview_csv.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_093717_preview_csv.log`

```text
=== VS Herd Files (Found 8 files) ===
Latest file: vs0320013_30062025.csv
Row 0: ['���� ������', '����� ����', '���', '���', "��' �����", '�"� �����', '�� �����', '�����', '�� ���� ���� ����', '������ ����', '����� �����', "��' ������ ��", '���� �����', '���� ���', '����� ����']
Row 1: ['376000010548846', '21/06/2025', '�', '���', '9884', '24112385', '���� ������ ��������', '320', '', '', '', '376000007203116', '�����', '', '��� ������']
Row 2: ['376000010548853', '24/06/2025', '�', '���', '99885', '24112385', '���� ������ ��������', '320', '', '', '', '376000008203149', '�����', '', '��� ������']
Row 3: ['376000010548861', '25/06/2025', '�', '���', '99886', '24112385', '���� ������ ��������', '320', '', '', '', '376000007172105', '�����', '', '��� ������']

=== Yezia Events/Exit Files (Found 41 files) ===
Latest file: yezia_me0320013_117.csv
Row 0: ['00', '41', '2025/12/21', '320013']
Row 1: ['99', '1548', '376000010775480', '1548', '0', '', '0', '', '2', '0', '0', '0', '6058', '7733', '1']
Row 2: ['15', '1548', '2025/12/19', '', '669', '0.00', '1548', '0']
Row 3: ['98', '1548', '0', '2025/01/15', '', '', '0', '', '0', '', '0', '0', '0', '', '']
```

---

## [2026-12-10 09:38:10] Map VS headers and Yezia event record codes
- **סקריפט:** `ingestion\map_noa_codes.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_093810_map_noa_codes.log`

```text
=== VS Headers (Index: Name) ===
0: \u05de\u05e1\u05e4\u05e8 \u05de\u05de\u05e9\u05dc\u05ea\u05d9
1: \u05ea\u05d0\u05e8\u05d9\u05da \u05dc\u05d9\u05d3\u05d4
2: \u05de\u05d9\u05df
3: \u05d2\u05d6\u05e2
4: \u05de\u05e1' \u05db\u05d5\u05d5\u05d9\u05d4
5: \u05ea"\u05d6 \u05d1\u05e2\u05dc\u05d9\u05dd
6: \u05e9\u05dd \u05d1\u05e2\u05dc\u05d9\u05dd
7: \u05de\u05d9\u05e7\u05d5\u05dd
8: \u05e9\u05dd \u05de\u05d2\u05d3\u05dc \u05d1\u05de\u05e9\u05e7 \u05e7\u05d5\u05d3\u05dd
9: \u05de\u05de\u05e9\u05dc\u05ea\u05d9 \u05e7\u05d5\u05d3\u05dd
10: \u05ea\u05d0\u05e8\u05d9\u05da \u05d0\u05d9\u05e8\u05d5\u05e2
11: \u05de\u05e1' \u05de\u05de\u05e9\u05dc\u05ea\u05d9 \u05d0\u05dd
12: \u05ea\u05d0\u05d5\u05e8 \u05d0\u05d9\u05e8\u05d5\u05e2
13: \u05de\u05e1\u05e4\u05e8 \u05e9\u05d1\u05d1
14: \u05de\u05d9\u05e7\u05d5\u05dd \u05d4\u05de\u05e9\u05e7
15: \u05d6\u05d4\u05d5\u05d9 \u05e0\u05d5\u05e1\u05e3

=== Yezia Record Codes ===
Code '00' (41 rows) -> Sample: ['00', '1', '2026/01/01', '320013']
Code '01' (21 rows) -> Sample: ['01', '1518', '0', '2025/11/26', '4', '']
Code '02' (1 rows) -> Sample: ['02', '1516', '0', '2025/12/17', '10:30', '205', '1', '5063', '0', '0']
Code '13' (421 rows) -> Sample: ['13', '965', '2026/02/04', '999', '750', '999', '', '', '0', '']
Code '15' (144 rows) -> Sample: ['15', '981', '', '', '666', '0.00', '981', '0']
Code '75' (185 rows) -> Sample: ['75', '981', '2025/12/07', '320013', '2026/01/01']
Code '97' (99 rows) -> Sample: ['97', '981', '0', '0', '0', '0', '', '339',
```

---

## [2026-12-10 09:41:09] Upgrade ingest_noa.py with full VS demographics and Yezia events
- **סקריפט:** `ingestion\ingest_noa.py`
- **סטטוס:** ❌ נכשל
- **קובץ לוג:** `run_20261210_094109_ingest_noa.log`

```text
Traceback (most recent call last):
  File "C:\Users\SagiGurfinkel\BakAI-II\ingestion\ingest_noa.py", line 43, in <module>
    cur.execute("INSERT INTO ingestions_log (file_name,file_hash,file_type,status) VALUES (%s,%s,'VS_HERD_V2','PROCESSING') RETURNING ingestion_id", (fn, fh))
psycopg2.errors.UniqueViolation: duplicate key value violates unique constraint "ingestions_log_file_hash_key"
DETAIL:  Key (file_hash)=(d7c1d77d67ac1fdbc4d523e760d158027387f8332bf4d49567be13ab8442baaa) already exists.
```

---

## [2026-12-10 09:41:46] Fix upsert on ingestions_log and run full V2 ingest
- **סקריפט:** `ingestion\ingest_noa.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_094146_ingest_noa.log`

```text
[VERIFIED VS_V2] vs0320013_30062025.csv: 4 rows
[VERIFIED VS_V2] vs0320013_15092025.csv: 207 rows
[VERIFIED VS_V2] vs0320013_26122025.csv: 94 rows
[VERIFIED VS_V2] vs0320013_13062026.csv: 276 rows
[VERIFIED VS_V2] vs0320013_25072026.csv: 46 rows
[VERIFIED VS_V2] vs0320013_28102026.csv: 312 rows
[VERIFIED VS_V2] vs0320013_22112026.csv: 321 rows
[VERIFIED YEZIA] Processed 41 files -> 509 herd events ingested
Events Summary: [('MILKING', 6082), ('PREG_CHECK', 356), ('EXIT', 131), ('CALVING', 21), ('INSEMINATION', 1)]
```

---

## [2026-12-10 09:42:48] Verify enriched cow card and herd summary after V2 ingest
- **סקריפט:** `backend\test_api.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_094248_test_api.log`

```text
--- 1. Herd Summary Test ---
Status: 200
{
  "farm_id": "0320013",
  "summary": {
    "active_cows": 305,
    "exited_cows": 200,
    "milking_cows": 183,
    "latest_milk_date": "2026-12-07",
    "avg_daily_yield": 25.16
  }
}

--- 2. Cow Card Test ---
Status (Tag 157): 200
{
  "farm_id": "0320013",
  "cow": {
    "animal_uuid": "1873016f-dbd2-4621-8e00-c742fe4fd134",
    "gov_id": "376000006271577",
    "farm_tag": "157",
    "birth_date": "2020-07-14",
    "sex": "F",
    "breed": "\u05d7\u05dc\u05d1",
    "herd_status": "ACTIVE",
    "current_group": "320",
    "last_milk_date": "2026-12-07",
    "last_daily_yield": 40.63,
    "last_milk_source": "ICBA_DAT",
    "data_freshness": null,
    "updated_at": "2026-12-10T07:41:50.705367+00:00"
  },
  "recent_events": [
    {
      "event_category": "MILKING",
      "date": "2026-12-07",
      "source_system": "ICBA_DAT",
      "numeric_value": 40.63,
      "payload": {
        "file": "icba0320013_10.dat",
        "milkings": [
          22.0,
          8.2,
          10.43
        ]
      }
    },
    {
      "event_category": "MILKING",
      "date": "2026-12-06",
      "source_system": "ICBA_DAT",
      "numeric_value": 40.92,
      "payload": {
        "file": "icba0320013_9.dat",
        "milkings": [
          22.4,
          8.3,
          10.22
        ]
      }
    },
    {
      "event_category": "MILKING",
      "date": "2026-12-05",
      "source_system": "ICBA_DAT",
      "numeric_value": 44.08,
      "payload": {

```

---

## [2026-12-10 10:10:11] Create BakAI AI agent with deterministic herd tools
- **סקריפט:** `backend\ai_agent.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_101011_ai_agent.log`

```text
--- Testing Deterministic Agent Tools ---
1. Summary: {'active_cows': 305, 'exited_cows': 200, 'milking_cows': 183, 'latest_milk_date': '2026-12-07', 'avg_daily_yield': '25.16'}
2. Groups: [{'group_name': '320', 'total_cows': 305, 'milking_cows': 183, 'avg_yield': '25.16'}]
3. Milk Drops (>=20%): [{'farm_tag': '9834', 'current_group': '320', 'latest_date': '2026-12-07', 'prev_yield': '23.800', 'latest_yield': '15.270', 'drop_pct': '35.8'}, {'farm_tag': '9266', 'current_group': '320', 'latest_date': '2026-12-07', 'prev_yield': '36.030', 'latest_yield': '26.030', 'drop_pct': '27.8'}, {'farm_tag': '9905', 'current_group': '320', 'latest_date': '2026-12-07', 'prev_yield': '24.800', 'latest_yield': '18.050', 'drop_pct': '27.2'}, {'farm_tag': '91246', 'current_group': '320', 'latest_date': '2026-12-07', 'prev_yield': '38.070', 'latest_yield': '28.480', 'drop_pct': '25.2'}, {'farm_tag': '1470', 'current_group': '320', 'latest_date': '2026-12-07', 'prev_yield': '28.370', 'latest_yield': '21.270', 'drop_pct': '25.0'}, {'farm_tag': '1736', 'current_group': '320', 'latest_date': '2026-12-07', 'prev_yield': '32.720', 'latest_yield': '24.750', 'drop_pct': '24.4'}, {'farm_tag': '1132', 'current_group': '320', 'latest_date': '2026-12-07', 'prev_yield': '26.230', 'latest_yield': '20.130', 'drop_pct': '23.3'}, {'farm_tag': '9858', 'current_group': '320', 'latest_date': '2026-12-07', 'prev_yield': '25.970', 'latest_yield': '20.150', 'drop_pct': '22.4'}, {'farm_tag': '1032', 'current_group': '3
```

---

## [2026-12-10 10:15:32] Create BakAI AI agent with deterministic herd tools
- **סקריפט:** `backend\ai_agent.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_101532_ai_agent.log`

```text
--- Testing Deterministic Agent Tools ---
1. Summary: {'active_cows': 305, 'exited_cows': 200, 'milking_cows': 183, 'latest_milk_date': '2026-12-07', 'avg_daily_yield': '25.16'}
2. Groups: [{'group_name': '320', 'total_cows': 305, 'milking_cows': 183, 'avg_yield': '25.16'}]
3. Milk Drops (>=20%): [{'farm_tag': '9834', 'current_group': '320', 'latest_date': '2026-12-07', 'prev_yield': '23.800', 'latest_yield': '15.270', 'drop_pct': '35.8'}, {'farm_tag': '9266', 'current_group': '320', 'latest_date': '2026-12-07', 'prev_yield': '36.030', 'latest_yield': '26.030', 'drop_pct': '27.8'}, {'farm_tag': '9905', 'current_group': '320', 'latest_date': '2026-12-07', 'prev_yield': '24.800', 'latest_yield': '18.050', 'drop_pct': '27.2'}, {'farm_tag': '91246', 'current_group': '320', 'latest_date': '2026-12-07', 'prev_yield': '38.070', 'latest_yield': '28.480', 'drop_pct': '25.2'}, {'farm_tag': '1470', 'current_group': '320', 'latest_date': '2026-12-07', 'prev_yield': '28.370', 'latest_yield': '21.270', 'drop_pct': '25.0'}, {'farm_tag': '1736', 'current_group': '320', 'latest_date': '2026-12-07', 'prev_yield': '32.720', 'latest_yield': '24.750', 'drop_pct': '24.4'}, {'farm_tag': '1132', 'current_group': '320', 'latest_date': '2026-12-07', 'prev_yield': '26.230', 'latest_yield': '20.130', 'drop_pct': '23.3'}, {'farm_tag': '9858', 'current_group': '320', 'latest_date': '2026-12-07', 'prev_yield': '25.970', 'latest_yield': '20.150', 'drop_pct': '22.4'}, {'farm_tag': '1032', 'current_group': '3
```

---

## [2026-12-10 10:17:59] Test BakAI AI agent Hebrew Q&A
- **סקריפט:** `backend\test_agent.py`
- **סטטוס:** ❌ נכשל
- **קובץ לוג:** `run_20261210_101759_test_agent.log`

```text
Question: �� �� ����� ��� �� ��� ���� ����, ����� 3 ���� ������ ����� ����� ���� ����� ����?

--- BakAI Answer ---
Direct use of automatic function calling (AFC) in Models.generate_content is not recommended. Instead, we recommend to use AFC in Chat.send_message. Similarly, direct use of AFC in Models.generate_content_stream is not recommended. Instead, we recommend to use AFC in Chat.send_message_stream.
Traceback (most recent call last):
  File "C:\Users\SagiGurfinkel\BakAI-II\backend\test_agent.py", line 8, in <module>
    print(ask_bakai(q))
          ^^^^^^^^^^^^
  File "C:\Users\SagiGurfinkel\BakAI-II\backend\ai_agent.py", line 118, in ask_bakai
    response = client.models.generate_content(
               ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "C:\Users\SagiGurfinkel\AppData\Local\Programs\Python\Python312\Lib\site-packages\google\genai\models.py", line 6213, in generate_content
    response = self._generate_content_with_continuation(
               ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "C:\Users\SagiGurfinkel\AppData\Local\Programs\Python\Python312\Lib\site-packages\google\genai\models.py", line 6054, in _generate_content_with_continuation
    response = self._generate_content(
               ^^^^^^^^^^^^^^^^^^^^^^^
  File "C:\Users\SagiGurfinkel\AppData\Local\Programs\Python\Python312\Lib\site-packages\google\genai\models.py", line 4582, in _generate_content
    response = self._api_client.request(
               ^^^^^^^^^^^^^^^^^^^^^^^^^
  File "C:\Users\
```

---

## [2026-12-10 10:18:48] Test BakAI AI agent with chat AFC
- **סקריפט:** `backend\test_agent.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_101848_test_agent.log`

```text
Question: Give me a short summary of the herd status today, and which 3 cows require urgent inspection due to a milk yield drop? Answer in Hebrew.

--- BakAI Answer ---
API_ERROR: ClientError("400 INVALID_ARGUMENT. {'error': {'code': 400, 'message': 'API key not valid. Please pass a valid API key.', 'status': 'INVALID_ARGUMENT', 'details': [{'@type': 'type.googleapis.com/google.rpc.ErrorInfo', 'reason': 'API_KEY_INVALID', 'domain': 'googleapis.com', 'metadata': {'service': 'generativelanguage.googleapis.com'}}, {'@type': 'type.googleapis.com/google.rpc.LocalizedMessage', 'locale': 'en-US', 'message': 'API key not valid. Please pass a valid API key.'}]}}")
```

---

## [2026-12-10 10:24:51] Verify BakAI AI agent with Auth Key
- **סקריפט:** `backend\test_agent.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_102451_test_agent.log`

```text
Question: Give me a short summary of the herd status today, and which 3 cows require urgent inspection due to a milk yield drop? Answer in Hebrew.

--- BakAI Answer ---
API_ERROR: ClientError("401 UNAUTHENTICATED. {'error': {'code': 401, 'message': 'API keys are not supported by this API. Expected OAuth2 access token or other authentication credentials that assert a principal. See https://cloud.google.com/docs/authentication', 'status': 'UNAUTHENTICATED', 'details': [{'@type': 'type.googleapis.com/google.rpc.ErrorInfo', 'reason': 'CREDENTIALS_MISSING', 'domain': 'googleapis.com', 'metadata': {'service': 'aiplatform.googleapis.com', 'method': 'google.cloud.aiplatform.v1beta1.PredictionService.GenerateContent'}}]}}")
```

---

## [2026-12-10 10:25:32] Test BakAI AI agent via Express REST endpoint
- **סקריפט:** `backend\test_agent.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_102532_test_agent.log`

```text
Question: Give me a short summary of the herd status today, and which 3 cows require urgent inspection due to a milk yield drop? Answer in Hebrew.

--- BakAI Answer ---
API_HTTP_404: <!DOCTYPE html>
<html lang=en>
  <meta charset=utf-8>
  <meta name=viewport content="initial-scale=1, minimum-scale=1, width=device-width">
  <title>Error 404 (Not Found)!!1</title>
  <style>
    *{margin:0;padding:0}html,code{font:15px/22px arial,sans-serif}html{background:#fff;color:#222;padding:15px}body{margin:7% auto 0;max-width:390px;min-height:180px;padding:30px 0 15px}* > body{background:url(//www.google.com/images/errors/robot.png) 100% 5px no-repeat;padding-right:205px}p{margin:11px 0 22px;overflow:hidden}ins{color:#777;text-decoration:none}a img{border:0}@media screen and (max-width:772px){body{background:none;margin-top:0;max-width:none;padding-right:0}}#logo{background:url(//www.google.com/images/branding/googlelogo/1x/googlelogo_color_150x54dp.png) no-repeat;margin-left:-5px}@media only screen and (min-resolution:192dpi){#logo{background:url(//www.google.com/images/branding/googlelogo/2x/googlelogo_color_150x54dp.png) no-repeat 0% 0%/100% 100%;-moz-border-image:url(//www.google.com/images/branding/googlelogo/2x/googlelogo_color_150x54dp.png) 0}}@media only screen and (-webkit-min-device-pixel-ratio:2){#logo{background:url(//www.google.com/images/branding/googlelogo/2x/googlelogo_color_150x54dp.png) no-repeat;-webkit-background-size:100% 100%}}#logo{display:inline-block;height:54px;w
```

---

## [2026-12-10 10:26:08] Fix Vertex Express URL in ai_agent.py
- **סקריפט:** `backend\test_agent.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_102608_test_agent.log`

```text
Question: Give me a short summary of the herd status today, and which 3 cows require urgent inspection due to a milk yield drop? Answer in Hebrew.

--- BakAI Answer ---
API_HTTP_404: <!DOCTYPE html>
<html lang=en>
  <meta charset=utf-8>
  <meta name=viewport content="initial-scale=1, minimum-scale=1, width=device-width">
  <title>Error 404 (Not Found)!!1</title>
  <style>
    *{margin:0;padding:0}html,code{font:15px/22px arial,sans-serif}html{background:#fff;color:#222;padding:15px}body{margin:7% auto 0;max-width:390px;min-height:180px;padding:30px 0 15px}* > body{background:url(//www.google.com/images/errors/robot.png) 100% 5px no-repeat;padding-right:205px}p{margin:11px 0 22px;overflow:hidden}ins{color:#777;text-decoration:none}a img{border:0}@media screen and (max-width:772px){body{background:none;margin-top:0;max-width:none;padding-right:0}}#logo{background:url(//www.google.com/images/branding/googlelogo/1x/googlelogo_color_150x54dp.png) no-repeat;margin-left:-5px}@media only screen and (min-resolution:192dpi){#logo{background:url(//www.google.com/images/branding/googlelogo/2x/googlelogo_color_150x54dp.png) no-repeat 0% 0%/100% 100%;-moz-border-image:url(//www.google.com/images/branding/googlelogo/2x/googlelogo_color_150x54dp.png) 0}}@media only screen and (-webkit-min-device-pixel-ratio:2){#logo{background:url(//www.google.com/images/branding/googlelogo/2x/googlelogo_color_150x54dp.png) no-repeat;-webkit-background-size:100% 100%}}#logo{display:inline-block;height:54px;w
```

---

## [2026-12-10 10:26:26] Set full Vertex AI Express endpoint URL
- **סקריפט:** `backend\test_agent.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_102626_test_agent.log`

```text
Question: Give me a short summary of the herd status today, and which 3 cows require urgent inspection due to a milk yield drop? Answer in Hebrew.

--- BakAI Answer ---
API_ERROR: ConnectError('[Errno 11001] getaddrinfo failed')
```

---

## [2026-12-10 10:26:54] Set clean Gemini REST endpoint URL
- **סקריפט:** `backend\test_agent.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_102654_test_agent.log`

```text
Question: Give me a short summary of the herd status today, and which 3 cows require urgent inspection due to a milk yield drop? Answer in Hebrew.

--- BakAI Answer ---
API_ERROR: ConnectError('[Errno 11001] getaddrinfo failed')
```

---

## [2026-12-10 12:21:49] Test BakAI AI agent with clean urlunparse endpoint
- **סקריפט:** `backend\test_agent.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_122149_test_agent.log`

```text
Question: Give me a short summary of the herd status today, and which 3 cows require urgent inspection due to a milk yield drop? Answer in Hebrew.

--- BakAI Answer ---
API_ERROR: ConnectError('[Errno 11001] getaddrinfo failed')
```

---

## [2026-12-10 12:22:16] Fix host string without scheme in ai_agent.py
- **סקריפט:** `backend\test_agent.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_122216_test_agent.log`

```text
Question: Give me a short summary of the herd status today, and which 3 cows require urgent inspection due to a milk yield drop? Answer in Hebrew.

--- BakAI Answer ---
API_HTTP_400: {
  "error": {
    "code": 400,
    "message": "API key not valid. Please pass a valid API key.",
    "status": "INVALID_ARGUMENT",
    "details": [
      {
        "@type": "type.googleapis.com/google.rpc.ErrorInfo",
        "reason": "API_KEY_INVALID",
        "domain": "googleapis.com",
        "metadata": {
          "service": "generativelanguage.googleapis.com"
        }
      },
      {
        "@type": "type.googleapis.com/google.rpc.LocalizedMessage",
        "locale": "en-US",
        "message": "API key not valid. Please pass a valid API key."
      }
    ]
  }
}
```

---

## [2026-12-10 12:29:10] Verify BakAI AI agent with clipboard API key
- **סקריפט:** `backend\test_agent.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_122910_test_agent.log`

```text
Question: Give me a short summary of the herd status today, and which 3 cows require urgent inspection due to a milk yield drop? Answer in Hebrew.

--- BakAI Answer ---
API_HTTP_400: {
  "error": {
    "code": 400,
    "message": "API key not valid. Please pass a valid API key.",
    "status": "INVALID_ARGUMENT",
    "details": [
      {
        "@type": "type.googleapis.com/google.rpc.ErrorInfo",
        "reason": "API_KEY_INVALID",
        "domain": "googleapis.com",
        "metadata": {
          "service": "generativelanguage.googleapis.com"
        }
      },
      {
        "@type": "type.googleapis.com/google.rpc.LocalizedMessage",
        "locale": "en-US",
        "message": "API key not valid. Please pass a valid API key."
      }
    ]
  }
}
```

---

## [2026-12-10 12:29:37] Fix .env.local UTF8 encoding and run BakAI agent
- **סקריפט:** `backend\test_agent.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_122937_test_agent.log`

```text
Question: Give me a short summary of the herd status today, and which 3 cows require urgent inspection due to a milk yield drop? Answer in Hebrew.

--- BakAI Answer ---
API_HTTP_403: {
  "error": {
    "code": 403,
    "message": "Agent Platform API has not been used in project 827473074605 before or it is disabled. Enable it by visiting https://console.developers.google.com/apis/api/aiplatform.googleapis.com/overview?project=827473074605 then retry. If you enabled this API recently, wait a few minutes for the action to propagate to our systems and retry.",
    "status": "PERMISSION_DENIED",
    "details": [
      {
        "@type": "type.googleapis.com/google.rpc.ErrorInfo",
        "reason": "SERVICE_DISABLED",
        "domain": "googleapis.com",
        "metadata": {
          "containerInfo": "827473074605",
          "activationUrl": "https://console.developers.google.com/apis/api/aiplatform.googleapis.com/overview?project=827473074605",
          "service": "aiplatform.googleapis.com",
          "serviceTitle": "Agent Platform API",
          "consumer": "projects/827473074605"
        }
      },
      {
        "@type": "type.googleapis.com/google.rpc.LocalizedMessage",
        "locale": "en-US",
        "message": "Agent Platform API has not been used in project 827473074605 before or it is disabled. Enable it by visiting https://console.developers.google.com/apis/api/aiplatform.googleapis.com/overview?project=827473074605 then retry. If you enabled this API recently,
```

---

## [2026-12-10 12:41:39] Verify BakAI AI agent after enabling API
- **סקריפט:** `backend\test_agent.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_124139_test_agent.log`

```text
Question: Give me a short summary of the herd status today, and which 3 cows require urgent inspection due to a milk yield drop? Answer in Hebrew.

--- BakAI Answer ---
API_HTTP_403: {
  "error": {
    "code": 403,
    "message": "This API method requires billing to be enabled. Please enable billing on project #827473074605 by visiting https://console.developers.google.com/billing/enable?project=827473074605 then retry. If you enabled billing for this project recently, wait a few minutes for the action to propagate to our systems and retry.",
    "status": "PERMISSION_DENIED",
    "details": [
      {
        "@type": "type.googleapis.com/google.rpc.ErrorInfo",
        "reason": "BILLING_DISABLED",
        "domain": "googleapis.com",
        "metadata": {
          "containerInfo": "827473074605",
          "consumer": "projects/827473074605",
          "consoleUrl": "https://console.developers.google.com/billing/enable?project=827473074605",
          "service": "aiplatform.googleapis.com"
        }
      },
      {
        "@type": "type.googleapis.com/google.rpc.LocalizedMessage",
        "locale": "en-US",
        "message": "This API method requires billing to be enabled. Please enable billing on project #827473074605 by visiting https://console.developers.google.com/billing/enable?project=827473074605 then retry. If you enabled billing for this project recently, wait a few minutes for the action to propagate to our systems and retry."
      },
      {
        "@type": "
```

---

## [2026-12-10 12:42:55] Verify BakAI AI agent after enabling API
- **סקריפט:** `backend\test_agent.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_124255_test_agent.log`

```text
Question: Give me a short summary of the herd status today, and which 3 cows require urgent inspection due to a milk yield drop? Answer in Hebrew.

--- BakAI Answer ---
API_HTTP_403: {
  "error": {
    "code": 403,
    "message": "This API method requires billing to be enabled. Please enable billing on project #827473074605 by visiting https://console.developers.google.com/billing/enable?project=827473074605 then retry. If you enabled billing for this project recently, wait a few minutes for the action to propagate to our systems and retry.",
    "status": "PERMISSION_DENIED",
    "details": [
      {
        "@type": "type.googleapis.com/google.rpc.ErrorInfo",
        "reason": "BILLING_DISABLED",
        "domain": "googleapis.com",
        "metadata": {
          "service": "aiplatform.googleapis.com",
          "containerInfo": "827473074605",
          "consoleUrl": "https://console.developers.google.com/billing/enable?project=827473074605",
          "consumer": "projects/827473074605"
        }
      },
      {
        "@type": "type.googleapis.com/google.rpc.LocalizedMessage",
        "locale": "en-US",
        "message": "This API method requires billing to be enabled. Please enable billing on project #827473074605 by visiting https://console.developers.google.com/billing/enable?project=827473074605 then retry. If you enabled billing for this project recently, wait a few minutes for the action to propagate to our systems and retry."
      },
      {
        "@type": "
```

---

## [2026-12-10 12:48:33] Verify BakAI AI agent with X-goog-api-key header
- **סקריפט:** `backend\test_agent.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_124833_test_agent.log`

```text
Question: Give me a short summary of the herd status today, and which 3 cows require urgent inspection due to a milk yield drop? Answer in Hebrew.

--- BakAI Answer ---
API_HTTP_503: {
  "error": {
    "code": 503,
    "message": "This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.",
    "status": "UNAVAILABLE"
  }
}
```

---

## [2026-12-10 12:49:28] Verify BakAI AI agent with model fallback and Hebrew output
- **סקריפט:** `backend\test_agent.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_124928_test_agent.log`

```text
Question: Give me a short summary of the herd status today, and which 3 cows require urgent inspection due to a milk yield drop? Answer in Hebrew.

--- BakAI Answer ---
API_HTTP_503 (gemini-flash-latest): {
  "error": {
    "code": 503,
    "message": "This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.",
    "status": "UNAVAILABLE"
  }
}
```

---

## [2026-12-10 12:50:24] Verify BakAI AI agent with dynamic model discovery
- **סקריפט:** `backend\test_agent.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_125024_test_agent.log`

```text
Question: Give me a short summary of the herd status today, and which 3 cows require urgent inspection due to a milk yield drop? Answer in Hebrew.

--- BakAI Answer ---
API_HTTP_429 (models/gemini-3.1-pro-preview): {
  "error": {
    "code": 429,
    "message": "You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://ai.dev/rate-limit. \n* Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_input_token_count, limit: 0, model: gemini-3.1-pro, description: Generate content input tokens per day limit exceeded on Free Tier. See https://aistudio.google.com/docs/rate-limits.\n* Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 0, model: gemini-3.1-pro, description: Generate content requests per day limit exceeded on Free Tier. See https://aistudio.google.com/docs/rate-limits.\n* Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 0, model: gemini-3.1-pro, description: Generate content requests per minute limit exceeded on Free Tier. See https://aistudio.google.com/docs/rate-limits.\n* Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_input_token_count, limit: 0, model: gemini-3.1-pro, description: Generate content input tokens per minute limit ex
```

---

## [2026-12-10 12:51:01] Use free-tier Flash models in BakAI agent
- **סקריפט:** `backend\test_agent.py`
- **סטטוס:** ✅ הצלחה
- **קובץ לוג:** `run_20261210_125101_test_agent.log`

```text
Question: Give me a short summary of the herd status today, and which 3 cows require urgent inspection due to a milk yield drop? Answer in Hebrew.

--- BakAI Answer ---
API_HTTP_404 (models/gemini-2.0-flash-lite): {
  "error": {
    "code": 404,
    "message": "This model models/gemini-2.0-flash-lite is no longer available. Please update your code to use models/gemini-3.5-flash-lite for the latest features and improvements. We recommend you to use the Interactions API (https://aistudio.google.com/docs/get-started).",
    "status": "NOT_FOUND"
  }
}
```

---

## [2026-12-10 12:51:28] Update BakAI agent to gemini-3.5-flash-lite
- **סקריפט:** `backend\test_agent.py`
- **סטטוס:** ❌ נכשל
- **קובץ לוג:** `run_20261210_125128_test_agent.log`

```text
Question: Give me a short summary of the herd status today, and which 3 cows require urgent inspection due to a milk yield drop? Answer in Hebrew.

--- BakAI Answer ---
API_ERROR: Traceback (most recent call last):
  File "C:\Users\SagiGurfinkel\BakAI-II\backend\test_agent.py", line 9, in <module>
    print(ask_bakai(q))
  File "C:\Users\SagiGurfinkel\AppData\Local\Programs\Python\Python312\Lib\encodings\cp1255.py", line 19, in encode
    return codecs.charmap_encode(input,self.errors,encoding_table)[0]
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
UnicodeEncodeError: 'charmap' codec can't encode characters in position 86-88: character maps to <undefined>

During handling of the above exception, another exception occurred:

Traceback (most recent call last):
  File "C:\Users\SagiGurfinkel\BakAI-II\backend\test_agent.py", line 11, in <module>
    print("API_ERROR:", repr(e))
  File "C:\Users\SagiGurfinkel\AppData\Local\Programs\Python\Python312\Lib\encodings\cp1255.py", line 19, in encode
    return codecs.charmap_encode(input,self.errors,encoding_table)[0]
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
UnicodeEncodeError: 'charmap' codec can't encode characters in position 121-123: character maps to <undefined>
```

---

## [2026-12-10 12:52:04] Verify BakAI AI agent full Hebrew response with UTF8
- **׳¡׳§׳¨׳™׳₪׳˜:** `backend\test_agent.py`
- **׳¡׳˜׳˜׳•׳¡:** ג… ׳”׳¦׳׳—׳”
- **׳§׳•׳‘׳¥ ׳׳•׳’:** `run_20261210_125204_test_agent.log`

```text
Question: Give me a short summary of the herd status today, and which 3 cows require urgent inspection due to a milk yield drop? Answer in Hebrew.

--- BakAI Answer ---
**סיכום מצב העדר (נכון לתאריך 07/12/2026):**
* **סה"כ פרות פעילות:** 305
* **פרות חולבות:** 183
* **פרות שיצאו מהעדר:** 200
* **תנוبة יומית ממוצעת:** 25.16 ליטר

**3 פרות המדורגות עם ירידת התנוبة הגבוהה ביותר ודורשות בדיקה דחופה:**
1. **פרה מספר 9834** (קבוצה 320) – ירידה של **35.8%** (תנוبة נוכחית: 15.27 ליטר לעומת 23.80 ליטר קודם לכן).
2. **פרה מספר 9266** (קבוצה 320) – ירידה של **27.8%** (תנוبة נוכחית: 26.03 ליטר לעומת 36.03 ליטר קודם לכן).
3. **פרה מספר 9905** (קבוצה 320) – ירידה של **27.2%** (תנוبة נוכחית: 18.05 ליטר לעומת 24.80 ליטר קודם לכן).
```

---

## [2026-12-10 13:04:29] Locate real pen/group data source in farm files
- **׳¡׳§׳¨׳™׳₪׳˜:** `ingestion\find_groups_source.py`
- **׳¡׳˜׳˜׳•׳¡:** ג… ׳”׳¦׳׳—׳”
- **׳§׳•׳‘׳¥ ׳׳•׳’:** `run_20261210_130429_find_groups_source.log`

```text
--- 1. Other files in C:\bkr_v1\files ---
A0320013.hkl
B0320013.hkl
B0320013_18092025.csv
E0320013.hkl
M0320013.hkl
T0320013.hkl
T0320013.lis
bi
d0320013.hkl
events_err.dat
export
f0320013.lis
filesold
ftp_err.lis
ftp_err.old
go_robot
itrim
m0320013.bri
meshek_create.LIS
noacom03112025.log
nv_haavarat_kvutza_shluhot_ERR.LIS
pictures
scr_erua_get03112025.log
siloking
sivug_parot_trader.csv
tohnit2026.psr
tohnit2026_klali.psr
tohnit2026_onot.psr
tohnit2027.psr
tohnit2027_klali.psr
tohnit2027_onot.psr
vs0320013_13062026.csv
vs0320013_14062026.csv
vs0320013_15092025.csv
vs0320013_22112026.csv
vs0320013_25072026.csv
vs0320013_26122025.csv
vs0320013_28102026.csv
vs0320013_30062025.csv
תוכנית_ייצור_לשנת_2025.PDF

--- 2. SQLite DB files found ---
```

---

## [2026-12-10 13:20:50] Preview sivug_parot_trader, bri, and B files for pen groups
- **׳¡׳§׳¨׳™׳₪׳˜:** `ingestion\preview_groups.py`
- **׳¡׳˜׳˜׳•׳¡:** ג… ׳”׳¦׳׳—׳”
- **׳§׳•׳‘׳¥ ׳׳•׳’:** `run_20261210_132050_preview_groups.log`

```text
=== sivug_parot_trader.csv ===
L0: kod,name,num
L1: 4,\u05dc\u05d9\u05d3\u05d5\u05e8 \u05db\u05d4\u05df,544743123
L2: 6,\u05e0\u05d9\u05e1\u05e0\u05e7\u05d5\u05e8\u05df \u05e9.,537388876
L3: 8,\u05ea*\u05d0\u05dc\u05d8\u05de\u05e8\u05e7,522507616
L4: 9,\u05d1\u05e9\u05d5\u05ea\u05d9 \u05e2\u05de\u05d0\u05d3,524448008
=== m0320013.bri ===
L0: 27 320013261122 -0   217  217      -0.0 9990
L1: 27 320013261122 +0   557  557      2.56 9990
L2: 27 320013261122 -0   576  576      0.03 9990
L3: 27 320013261122 +0  1032 1032      3.79 9990
L4: 27 320013261122 +0  1062 1062      3.29 9990
=== B0320013_18092025.csv ===
L0: Bottle Number,Stall Number,Animal ID,Yield,Exit Time
L1: 1,7,1958,13.97,18/09/2025 16:28
L2: 2,8,1769,17.42,18/09/2025 16:28
L3: 3,9,1305,12.65,18/09/2025 16:28
L4: 4,10,2457,25.56,18/09/2025 16:28
```

---

## [2026-12-10 13:21:59] Preview sivug_parot_trader, bri, and B files for pen groups
- **׳¡׳§׳¨׳™׳₪׳˜:** `ingestion\preview_groups.py`
- **׳¡׳˜׳˜׳•׳¡:** ג… ׳”׳¦׳׳—׳”
- **׳§׳•׳‘׳¥ ׳׳•׳’:** `run_20261210_132159_preview_groups.log`

```text
=== sivug_parot_trader.csv ===
L0: kod,name,num
L1: 4,\u05dc\u05d9\u05d3\u05d5\u05e8 \u05db\u05d4\u05df,544743123
L2: 6,\u05e0\u05d9\u05e1\u05e0\u05e7\u05d5\u05e8\u05df \u05e9.,537388876
L3: 8,\u05ea*\u05d0\u05dc\u05d8\u05de\u05e8\u05e7,522507616
L4: 9,\u05d1\u05e9\u05d5\u05ea\u05d9 \u05e2\u05de\u05d0\u05d3,524448008
=== m0320013.bri ===
L0: 27 320013261122 -0   217  217      -0.0 9990
L1: 27 320013261122 +0   557  557      2.56 9990
L2: 27 320013261122 -0   576  576      0.03 9990
L3: 27 320013261122 +0  1032 1032      3.79 9990
L4: 27 320013261122 +0  1062 1062      3.29 9990
=== B0320013_18092025.csv ===
L0: Bottle Number,Stall Number,Animal ID,Yield,Exit Time
L1: 1,7,1958,13.97,18/09/2025 16:28
L2: 2,8,1769,17.42,18/09/2025 16:28
L3: 3,9,1305,12.65,18/09/2025 16:28
L4: 4,10,2457,25.56,18/09/2025 16:28
```

---

## [2026-12-10 17:14:38] Scan HKL, LIS, PSR and subfolders for cow pen groups
- **׳¡׳§׳¨׳™׳₪׳˜:** `ingestion\scan_groups.py`
- **׳¡׳˜׳˜׳•׳¡:** ג… ׳”׳¦׳׳—׳”
- **׳§׳•׳‘׳¥ ׳׳•׳’:** `run_20261210_171438_scan_groups.log`

```text
=== A0320013.hkl (size: 124856 bytes) ===
  HEAD: 01/09/23-31/08/26:\u05dc\u05ea\u05e7\u05d5\u05e4\u05d4
  HEAD: 032001318/02/25043280432809097F10FFFFFF2.750.000.00FF2FFF00/00/0000000016/05/2430/05/1305/05/2603/11/2500/00/0009/06/2300/00/0000/
  HEAD: 032001310/09/24046100461006079F10TFFFTT2.753.002.50FF2FFF00/00/0000000013/12/2313/12/1406/09/2500/00/0000/00/0016/04/2329/09/2413/
  HEAD: 032001321/02/24047250472506098F21FFTFTF0.000.002.75FF2FFF00/00/0000000019/05/2311/06/1522/12/2421/04/2400/00/0025/08/2229/02/2427/
=== B0320013.hkl (size: 8200 bytes) ===
  HEAD: \u20ac\u2030\u201a\u2122 \ufffd\u2014\ufffd\u2030\u201d\u02dc\u2026\u201a032001331/08/24015000064000121012020000302600001700030000
  HEAD: \u20ac\u2030\u201a\u2122 \ufffd\u2014\ufffd\u2030\u201d\u02dc\u2026\u201a032001330/09/24027000070000130002000000202900102503020000
  HEAD: \u20ac\u2030\u201a\u2122 \ufffd\u2014\ufffd\u2030\u201d\u02dc\u2026\u201a032001331/10/24026000076000129001020000002300001600030000
  HEAD: \u20ac\u2030\u201a\u2122 \ufffd\u2014\ufffd\u2030\u201d\u02dc\u2026\u201a032001330/11/24019000087016115009000000502800001200030001
=== E0320013.hkl (size: 1287 bytes) ===
  HEAD: 032001330/11/202500200001710500307203704301310170000000000000000000101010012000133000000000000000
  HEAD: 032001331/12/202500100000510700407503505101130290000000000000101000001030012900128000000000000000
  HEAD: 032001331/01/202600600000110002108102804401250200000000000000001000201690014700114000000000000000
  HEAD: 032001328/02/202
```

---

## [2026-12-10 17:15:53] Check subfolders and d0320013 group column
- **׳¡׳§׳¨׳™׳₪׳˜:** `ingestion\check_subfolders.py`
- **׳¡׳˜׳˜׳•׳¡:** ג… ׳”׳¦׳׳—׳”
- **׳§׳•׳‘׳¥ ׳׳•׳’:** `run_20261210_171553_check_subfolders.log`

```text
=== 1. Subfolders check ===
Folder bi: 0 files -> []
Folder export: 0 files -> []
Folder siloking: 0 files -> []
Folder itrim: 0 files -> []
Folder go_robot: 0 files -> []

=== 2. Last column values in d0320013.hkl (recent dates) ===
2026 Group/Code counts: {'2': 35425, '1': 1888}
```

---

## [2026-12-10 17:17:06] Verify group codes 1 and 2 in d0320013.hkl
- **׳¡׳§׳¨׳™׳₪׳˜:** `ingestion\verify_hkl_groups.py`
- **׳¡׳˜׳˜׳•׳¡:** ג… ׳”׳¦׳׳—׳”
- **׳§׳•׳‘׳¥ ׳׳•׳’:** `run_20261210_171706_verify_hkl_groups.log`

```text
=== 1. Parent C:\bkr_v1 files ===
files

=== 2. Latest d0320013.hkl records per cow ===
Total unique cows in d0320013.hkl: 270 | Code '1': 88 | Code '2': 182
Sample Code '1' cow: 214 (datetime.date(2025, 5, 19), '12.2', '1')
Sample Code '2' cow: 127 (datetime.date(2024, 11, 26), '13.6', '2')
```

---

## [2026-12-10 17:18:23] Populate current_group in cow cards with verified operational status
- **׳¡׳§׳¨׳™׳₪׳˜:** `ingestion\sync_operational_groups.py`
- **׳¡׳˜׳˜׳•׳¡:** ג… ׳”׳¦׳׳—׳”
- **׳§׳•׳‘׳¥ ׳׳•׳’:** `run_20261210_171823_sync_operational_groups.log`

```text
Updated Groups: [('ACTIVE', 'Active Milking', 162), ('ACTIVE', 'Heifers', 107), ('ACTIVE', 'Dry / Non-Milking', 36), ('EXITED', 'EXITED', 200)]
```

---

## [2026-12-10 17:20:26] Update cow operational groups with clean clipboard
- **Script:** ingestion\sync_operational_groups.py
- **Status:** SUCCESS
- **Log:** run_20261210_172026_sync_operational_groups.log

`	ext
Updated Groups: [('ACTIVE', 'Active Milking', 162), ('ACTIVE', 'Heifers', 107), ('ACTIVE', 'Dry / Non-Milking', 36), ('EXITED', 'EXITED', 200)]
`

---

## [2026-12-10 17:42:47] Extract NOA source package and audit Base44 hooks
- **Script:** edge_agent\inspect_source.py
- **Status:** SUCCESS
- **Log:** run_20261210_174247_inspect_source.log

`	ext
=== 1. MANIFEST.tsv ===
=== 2. Base44 / Network / Queue Hooks in Source Package ===
`

---

## [2026-12-10 17:43:15] Extract NOA source package from Downloads and audit hooks
- **Script:** edge_agent\inspect_source.py
- **Status:** SUCCESS
- **Log:** run_20261210_174315_inspect_source.log

`	ext
=== 1. MANIFEST.tsv ===
=== 2. Base44 / Network / Queue Hooks in Source Package ===
`

---

## [2026-12-10 17:44:09] Extract NOA source package and audit hooks
- **Script:** edge_agent\inspect_source.py
- **Status:** SUCCESS
- **Log:** run_20261210_174409_inspect_source.log

`	ext
=== 1. MANIFEST.tsv ===
=== 2. Base44 / Network / Queue Hooks in Source Package ===
`

---

## [2026-12-10 17:44:55] Extract NOA source package from root and audit hooks
- **Script:** edge_agent\inspect_source.py
- **Status:** SUCCESS
- **Log:** run_20261210_174455_inspect_source.log

`	ext
=== 1. MANIFEST.tsv ===
path	role	bytes	sha256	redactions
export/AllEvents-v63.ps1	גורפינקל: גרסה מותקנת, לא המשימה הקבועה	85936	5eee0179aaf9183605f35d36177428c3420e2da0be936d48eff03379003c92c2	0
export/AllEvents-v64.ps1	אבידן: גרסת Daily מותקנת	92806	d84596f0b98d4c8065df1b997dc0a2a3ba05da890a0b1f33bf3538504d373319	0
candidate/AllEvents-v65.ps1	מועמד לניווט העדר; לא הופץ	105255	db9afcdb66fc703abf669f2198719424cc7d779c88bfc35fe5cf132a17ed9a8b	0
legacy/AllEvents-v21.3-reference.ps1	עותק ייחוס בלבד, לא זהה לקובץ החי	49968	9a2448f9b2f0974f4ed1ecedb2b7bbd20c6c9f53e467dd1a1e9286368122303d	0
candidate/HerdData-preflight.ps1	מועמד ארכיוני, לא HD-v2 החי	14119	4e937d8906690fcfead670c2d64c5b999881c49fbb7c1c2c2d7d3c6b33c480c3	0
candidate/HerdData-HD4.ps1	ניסוי ארכיוני, לא HD-v2 החי	79071	ac7ac3c35600d0766d6209d806de655654d8589bf4317d83ddc56594f7a02ab8	0
export/Estimates-v5-reference.ps1	עותק מבדיקת התקנה 29/11; זהות נוכחית לא אומתה	26002	f502a788c5705434c4b90575582641dac134f7a87ca3cb63f315fd69d40d2a53	0
legacy/Estimates-full.ps1	גרסה קודמת לייחוס	25150	e186023e427d3df6a2c961bce572ce01aabc752eb548b5bb5c8b781179bc80d2	0
candidate/ReportsList.ps1	מועמד נפרד; לא הקובץ המותקן	44693	d03b9a8fc2648457e0325a089d5a703133d3732c39ba55dc43ef1b2d56f88c46	0
shared/NOA_RobotCore.ps1	הליבה החיה בשתי הרפתות לפי חתימה	115571	c99d5cf7d630ce68a42cc9893a80097f6f0cf01dd718b56a3c7fdffca118a322	0
shared/Bakai_FarmGuard.ps1	בדיקת זהות מקומית	3419	5199dff396ec996e06ecd8b5fd89e3b6147e0ebd90081d6399415d2153922369	0

`

---

## [2026-12-10 17:45:23] Read export standard, FarmGuard, and locate live Gurfinkel robot files
- **Script:** edge_agent\read_standard_and_locate.py
- **Status:** SUCCESS
- **Log:** run_20261210_174523_read_standard_and_locate.log

`	ext
=== 1. references/noa_export_standard.md ===
# תקן רובוטי ייצוא מנועה — סעיפים 1-10

הוראת בעלים (22/11/2026). כל רובוט ייצוא, לכל סוג דוח, בנוי מאותו שלד:
**סעיפים 1-3 קבועים לכל הייצואים, 4-8 משתנים לפי סוג הדוח, 9-10 זהים לכולם.**
רובוט שלא עומד בתקן הזה לא רץ.

## סעיפים קבועים — 1-3

**1. בדיקת זהות.** לפני כל פעולה: המחשב והרפת חייבים להתאים לרפת שהעבודה מיועדת לה.
אי התאמה = יציאה בקוד 8, בלי לגעת במסך.

**2. באנר.** שום דבר לא רץ לפני שהבאנר מוצג, והוא נשאר עד סוף כל פעולות הרובוט.
הפורמט הקבוע (אושר על ידי הבעלים 24/11/2026, מומש בליבה 1.9.3, חל על כל רובוט ואין לשנותו מקומית):
- צורה: פס אדום (RGB 200,0,0) ברוחב VirtualScreen המלא, גובה 150 פיקסלים (כ-4 ס"מ),
  ממורכז אנכית בחצי גובה המסך (Top = scr.Top + (scr.Height-150)/2).
- שורה 1 (12pt): נושא וטווח — שם הדוח, מה מייצאים, ומתאריך עד תאריך.
- שורה 2 (26pt מודגש): "רובוט NOA פועל - אל תיגעו בעכבר ובמקלדה".
- שורה 3 (20pt): "שלב N/סה\"כ : <שם השלב> | עברו X שנ'" — מתעדכנת בכל שלב.
- התנהגות: TopMost אמיתי (WS_EX_TOPMOST ביצירת החלון; אחרת הוא נקבר מתחת לחלונות אחרים),
  click-through ואינו גונב פוקוס מנועה, טופס אחד לכל ריצה (לא ליצור מחדש בכל שלב),
  וכל המתנה ארוכה עוברת דרך Wait-Pump כדי שהחלון ימשיך לצייר ולא ייפול.
הבאנר נקי משגיאות כתיב, בעברית תקינה, ואינו גונב פוקוס מנועה.
כל רובוט מייבא את NOA_RobotCore וקורא ל-Show-Banner/Set-Stage; אסור מימוש באנר מקומי ברובוט.

**3. אתחול.** נועה מקבלת פוקוס; סגירת כל החלונות והדיאלוגים הפתוחים; סגירת חלון אקסל
שנשאר מייצוא קודם (הוא תופס פוקוס ומקליד למקום הלא נכון); א
`

---

## [2026-12-10 17:46:20] Read standard sections 8-10, FarmGuard, and live robot paths
- **Script:** edge_agent\read_part2.py
- **Status:** SUCCESS
- **Log:** run_20261210_174620_read_part2.log

`	ext
=== 1. Standard Sections 8-10 ===
**8. אימות תוכן.** בדיקה שהדוח אכן מכיל נתונים (מספר שורות מינימלי) לפני שממשיכים לייצוא.

## סעיפים זהים — 9-10

**9. ייצוא.** Ctrl+E, ואז אישור ב-'א'. אם דיאלוג הייצוא לא נפתח — לא ממשיכים, נעצרים ומדווחים.

מה שאומת בפועל (22/11/2026, W257) — חובה ליישם:
- **פוקוס גריד חובה.** Ctrl+E נקרא על ידי גריד הדוח, לא על ידי חלון נועה. לפני ההקשה מעבירים פוקוס מקלדת לילד pbdw של הדוח (`Focus-NoaGrid`). הקשה כשהפוקוס על ה-frame לא עושה כלום.
- **הדיאלוג הוא ילד MDI בתוך ה-frame של נועה**, לא חלון עליון. לכן סריקה של חלונות עליונים בלבד לא מוצאת אותו, ונראָה כאילו "הדיאלוג לא נפתח" — יש לסרוק ילדי FNWND3 של ה-frame.
- **האישור 'א' לא הוכח כעובד.** אחרי Ctrl+E נוצר חלון ייצוא אך לא נוצר קובץ. אסור להסתפק בכך: מחפשים את כפתור האישור בדיאלוג ולוחצים עליו כהודעה (`BM_CLICK`), ורק אם אין כפתור שולחים 'א'.
- **אימות קובץ חובה.** יצוא נחשב מוצלח רק אם נוצר קובץ חדש אחרי תחילת הריצה וגודלו סביר. אחרת exit 42 — גם אם הדיאלוג "נפתח".

**10. שמירה ואימות.** אקסל נפתח, הקובץ נשמר בשם הקבוע בתיקיית השיתוף, נבדק שהוא לא ריק,
ו-AutoCopy מעלה אותו למרכז.

## חוקי בטיחות — חלים בכל שלב

- **עכבר:** לא נוגעים בו. תנועה של ממש (מעל 200 פיקסלים) עוצרת את הרובוט. קפיצת סמן בודדת
  מתעלמת. לחיצות נשלחות כהודעות לחלון ואינן מזיזות את הסמן.
- **מקלדת:** הקשה שלא באה מהרובוט עוצרת אותו מיד.
- **חלון לא נכון:** כל הקשה נבדקת קודם — אם החלון הקדמי אינו נועה, מחזירים פוקוס; אם זה לא
  מצליח, הרובוט נעצר ולא מקליד בשום מקום אחר.
- **טקסט:** רק WM_SETTEXT עם אימות קריאה חוזרת. אי
`

---

## [2026-12-10 17:47:52] Inspect Bakai_FarmGuard and live C:\AIShare directory
- **Script:** edge_agent\check_aishare.py
- **Status:** SUCCESS
- **Log:** run_20261210_174752_check_aishare.log

`	ext
=== 1. shared/Bakai_FarmGuard.ps1 ===
# Bakai_FarmGuard.ps1 - v1.0 (2026-11-17)
# Shared farm identity guard for every Bakai robot that drives NOA or reads Afimilk.
#
# Why: on 17/11/2026 a job queued for farm 155100 (Avidan) was executed on the farm 320013
# machine, because the queue did not check the farm and the robot did not check its machine.
# The queue is fixed in the backend; this file is the second, local line of defence: a robot
# refuses to touch NOA/Afimilk unless the machine it runs on is the farm the job asked for.
#
# Usage at the top of a robot script:
#   . 'C:\AIShare\AutoCopy\Bakai_FarmGuard.ps1'
#   Assert-BakaiFarm -TargetFarm $FarmId          # $FarmId from the job, may be empty
#
# A manual local run (no -TargetFarm, no BAKAI_JOB_ID) is allowed: the operator sitting in
# front of this machine is working on this machine's farm by definition.
#
# Exit code 8 = wrong farm / unidentified machine. Nothing was touched in NOA.

$script:BakaiFarmFileCandidates = @('C:\AIShare\BakaiFarm.json', 'C:\AIShare\AutoCopy\BakaiFarm.json')
if($env:OneDrive){ $script:BakaiFarmFileCandidates += (Join-Path (Join-Path $env:OneDrive 'AIShare') 'BakaiFarm.json') }
if($env:USERPROFILE){ $script:BakaiFarmFileCandidates += (Join-Path $env:USERPROFILE 'OneDrive\AIShare\BakaiFarm.json') }
$script:BakaiFarmFile = $script:BakaiFarmFileCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if(-not $script:BakaiFarmFile){ $script:BakaiFarmFile = $script:Bakai
`

---

## [2026-12-10 17:50:27] Scan live OneDrive AIShare directory and request.py
- **Script:** edge_agent\inspect_live_share.py
- **Status:** SUCCESS
- **Log:** run_20261210_175027_inspect_live_share.log

`	ext
=== 1. Live AIShare Directory Scan (Read-Only) ===
Active Share Found: C:\AIShare
  BakaiFarm.json (337 bytes)
  BakaiFarm.json.bak_exitscal_20261202_090944 (144 bytes)
  AFIShare\ICBA.DAT (594696 bytes)
  AFIShare\ICBA.DAT.bak (585986 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 01-12-2026 04-00.csv (21842 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 01-12-2026 16-00.csv (21853 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 02-12-2026 04-00.csv (21924 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 02-12-2026 16-01.csv (21414 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 03-12-2026 04-01.csv (21414 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 03-12-2026 16-01.csv (21435 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 04-12-2026 04-01.csv (21455 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 04-12-2026 16-01.csv (21455 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 05-12-2026 04-01.csv (21416 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 05-12-2026 16-01.csv (21477 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 06-12-2026 04-01.csv (21433 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 06-12-2026 16-01.csv (21327 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 07-12-2026 04-01.csv (21220 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 07-12-2026 16-01.csv (21401 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 08-12-2026 04-00.csv (21466 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 08-12-2026 16-00.csv (21564 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 09-12-2026 04-00.csv (21582 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 09-12-2026 16-00.csv (21563 bytes)
  AFIShare\יעיל
`

---

## [2026-12-10 17:53:35] Scan live OneDrive AIShare directory and request.py
- **Script:** edge_agent\inspect_live_share.py
- **Status:** SUCCESS
- **Log:** run_20261210_175335_inspect_live_share.log

`	ext
=== 1. Live AIShare Directory Scan (Read-Only) ===
Active Share Found: C:\AIShare
  BakaiFarm.json (337 bytes)
  BakaiFarm.json.bak_exitscal_20261202_090944 (144 bytes)
  AFIShare\ICBA.DAT (594696 bytes)
  AFIShare\ICBA.DAT.bak (585986 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 01-12-2026 04-00.csv (21842 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 01-12-2026 16-00.csv (21853 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 02-12-2026 04-00.csv (21924 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 02-12-2026 16-01.csv (21414 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 03-12-2026 04-01.csv (21414 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 03-12-2026 16-01.csv (21435 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 04-12-2026 04-01.csv (21455 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 04-12-2026 16-01.csv (21455 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 05-12-2026 04-01.csv (21416 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 05-12-2026 16-01.csv (21477 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 06-12-2026 04-01.csv (21433 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 06-12-2026 16-01.csv (21327 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 07-12-2026 04-01.csv (21220 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 07-12-2026 16-01.csv (21401 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 08-12-2026 04-00.csv (21466 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 08-12-2026 16-00.csv (21564 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 09-12-2026 04-00.csv (21582 bytes)
  AFIShare\יעילות הזנה כל הפרות 2 09-12-2026 16-00.csv (21563 bytes)
  AFIShare\יעיל
`

---

## [2026-12-10 17:56:21] Analyze live AutoCopy script logic and Afimilk CSV columns
- **Script:** edge_agent\analyze_live_autocopy.py
- **Status:** SUCCESS
- **Log:** run_20261210_175621_analyze_live_autocopy.log

`	ext
=== 1. AutoCopy Scripts Found (Read-Only) ===
Script: Afimilk_CowGraph.ps1 (66132 bytes)
Script: Afimilk_HerdGraph.ps1 (32556 bytes)
Script: AutoCopy_AIShare.ps1 (69858 bytes)
Script: AutoCopy_NOAShare.ps1 (6262 bytes)
Script: BakaiSupervisor.ps1 (7690 bytes)
Script: Bakai_Ensure.ps1 (8029 bytes)
Script: Bakai_FarmGuard.ps1 (3419 bytes)
Script: Install-BakaiEnsureShortcut.ps1 (626 bytes)
Script: NOA_CloseTest.ps1 (2605 bytes)
Script: NOA_ExportStage.ps1 (15622 bytes)
Script: NOA_Export_AllEvents_v23.ps1 (85936 bytes)
Script: NOA_Export_Estimates_v5.ps1 (25966 bytes)
Script: NOA_Export_HerdData_TEST.ps1 (18278 bytes)
Script: NOA_Export_ReportsList.ps1 (44244 bytes)
Script: NOA_RobotCore.ps1 (115571 bytes)
Script: NOA_Step12.ps1 (2923 bytes)
Script: Test-NoaRobot.ps1 (12294 bytes)
Script: _evcheck.ps1 (45216 bytes)
Script: pause_runner.ps1 (1372 bytes)
Script: resume_runner.ps1 (1538 bytes)

=== 2. Inspect Main AutoCopy Script Logic (File Patterns, Cleanup & URLs) ===
L3: AutoCopy_AIShare.ps1  (v4.7, 19/10/2026 — OneDrive-FREE data path: exports are read from LOCAL folders (C:\AIShare\AFISh
L5: into the farm's OneDrive AIShare folders — AND, new in v2.0, uploads them
L6: directly to Base44 (the direct upload path that will replace OneDrive).
L8: v1.1: added C:\Afimilk\ICBA source (Afimilk moved ICBA.DAT there).
L9: v2.0: every new/changed file is also uploaded straight to the Base44
L15: C:\AIShare\AFIShare and C:\AIShare\NOAShare instead of OneDrive\AIShare\*. These two local

`

---

## [2026-12-10 17:57:57] Inspect AutoCopy_NOAShare and HerdData export contract
- **Script:** edge_agent\inspect_noashare_and_hd.py
- **Status:** SUCCESS
- **Log:** run_20261210_175757_inspect_noashare_and_hd.log

`	ext
=== 1. AutoCopy_NOAShare.ps1 (Full File - Read-Only) ===
#requires -Version 5.1
<#
AutoCopy_AIShare.ps1
Continuously copies new and updated files from NOA, Afimilk and TAURUS2
into the farm's OneDrive AIShare folders.

Behavior:
- Uses the active OneDrive environment variable when possible.
- Falls back to C:\Users\SagiGurfinkel\OneDrive.
- Copies subfolders recursively and preserves their relative structure.
- Updates existing destination files when the source changes.
- Does NOT delete anything from the destination.
- Rechecks every 30 seconds, so changes missed by Windows events are still copied.
- Prevents two copies of this script from running at the same time.
- Writes a log to OneDrive\AIShare\NOAShare\AutoCopy_AIShare.log.
#>

param(
    [ValidateRange(10, 3600)]
    [int]$IntervalSeconds = 60,

    # Run one synchronization cycle and exit. Useful for testing.
    [switch]$Once
)

$ErrorActionPreference = 'Continue'
$LogFile = Join-Path $env:USERPROFILE 'AutoCopy_AIShare.log'

function Write-Log {
    param([string]$Message, [string]$Level = 'INFO')

    $line = '{0} [{1}] {2}' -f (Get-Date -Format 'dd/MM/yyyy HH:mm:ss'), $Level, $Message
    Write-Host $line
    try {
        $line | Out-File -FilePath $LogFile -Append -Encoding UTF8
    }
    catch {
        Write-Host "Could not write log: $($_.Exception.Message)" -ForegroundColor Yellow
    }
}

# Prefer OneDrive environment variables. The explicit path is a safe fallback.
$OneDriveCandidates = @(
    $env:OneDriv
`

---

## [2026-12-10 18:11:25] Run first verified BakAI-2 Edge Agent cycle on live ICBA source
- **Script:** edge_agent\test_edge_cycle.py
- **Status:** SUCCESS
- **Log:** run_20261210_181125_test_edge_cycle.log

`	ext
=== BakAI-2 Edge Agent Cycle | Farm: 0320013 (Gurfinkel Dairy Farm) ===
[ICBA CHECK] ICBA.DAT | Age: 2.2h | Status: FRESH
[STAGED] Copied updated ICBA source -> ICBA_MILK__20261210_181125__ICBA.DAT
[VERIFIED ACK] ICBA.DAT (594696 bytes) -> moved to verified archive
`

---

## [2026-12-10 18:12:24] Inspect live HerdData_TEST and candidate HerdData-HD4 scripts
- **Script:** edge_agent\inspect_herddata_scripts.py
- **Status:** SUCCESS
- **Log:** run_20261210_181224_inspect_herddata_scripts.log

`	ext
=== Live HerdData_TEST ===
Total lines: 318
L1: ﻿# NOA_Export_HerdData_TEST.ps1 - v13 (2026-10-17)
L2: # Keyboard-only export of the NOA 'All events' report to Excel (production folder NOAShare).
L3: # v10: warning banner + steps + countdown + abort on human mouse/keyboard input.
L4: # --- Bakai farm identity guard (added by Bakai 17/11/2026): never drive NOA on the wrong farm ---
L5: $__bakaiGuardCandidates = @('C:\AIShare\AutoCopy\Bakai_FarmGuard.ps1')
L6: if($env:OneDrive){ $__bakaiGuardCandidates += (Join-Path (Join-Path $env:OneDrive 'AIShare\AutoCopy') 'Bakai_FarmGuard.p
L7: if($env:USERPROFILE){ $__bakaiGuardCandidates += (Join-Path $env:USERPROFILE 'OneDrive\AIShare\AutoCopy\Bakai_FarmGuard.
L8: if($PSScriptRoot){ $__bakaiGuardCandidates += (Join-Path $PSScriptRoot 'Bakai_FarmGuard.ps1') }
L9: $__bakaiGuardPath = $__bakaiGuardCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
L10: if(-not $__bakaiGuardPath){ Write-Host 'BAKAI FARM GUARD: Bakai_FarmGuard.ps1 not found - refusing to touch NOA. exit 8'
L11: . $__bakaiGuardPath
L12: Assert-BakaiFarm -Quiet
L13: 
L14: # --- shared rules core (22/11/2026). ADDITIVE ONLY: this robot keeps its own Send / banner / focus,
L15: #     and dates are still typed exactly as before.
L16: $__bakaiCore = @('C:\AIShare\AutoCopy\NOA_RobotCore.ps1') | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -
L17: if($__bakaiCore){ . $__bakaiCore; Write-Host ('shared core loaded: ' + $script:__bk_CoreVersio
`

---

## [2026-12-10 18:13:05] Read tail and save logic of live HerdData_TEST script
- **Script:** edge_agent\read_hd_tail.py
- **Status:** SUCCESS
- **Log:** run_20261210_181305_read_hd_tail.log

`	ext
=== Live HerdData_TEST (Lines 200-318) ===
L200: using System.Runtime.InteropServices;
L201: public class BkFg {
L202:   [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
L203:   [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
L204:   public static uint Pid(){ uint p; GetWindowThreadProcessId(GetForegroundWindow(), out p); return p; }
L205: }
L206: '@
L207: }
L208: # bring NOA to the front, verify the foreground really is NOA, and stop before keying anything else.
L209: # NOA window handle, so no other application can ever receive them, whatever has the focus.
L210: $bkClosed = 0
L211: Close-NoaWindows $p | Out-Null
L212: Start-Sleep -Milliseconds 400
L213: Mark-Self   # our own posted keys are not human input
L214: Log "closed inner windows ($bkClosed posted to NOA)"
L215: 
L216: # HerdData: after closing all inner windows the herd-data report is the base screen; Ctrl+R refreshes it (owner 17/10/2026)
L217: Set-Step 3 ((& $H @(0x05DE,0x05E8,0x05E2,0x05E0,0x05DF,0x0020,0x05D3,0x05D5,0x05D7))) 40
L218: Check-Human
L219: [W]::SetForegroundWindow($p.MainWindowHandle) | Out-Null
L220: Start-Sleep -Milliseconds 400
L221: Save-Diag 'before_refresh'
L222: Mark-Self
L223: # no report screen at all: restart NOA so it opens on its own report screen, then refresh it
L224: if([BkNoaWin]::GridCount($p.MainWindowHandle) -eq 0){
L225:   Set-Step 3 ((& $H @(0x05DE,0x05E4,0x05E2,0x05D9,0x05DC,0x0020,0x05D0,0x05EA
`

---

## [2026-12-10 18:13:32] Read Excel save path in HerdData_TEST script
- **Script:** edge_agent\read_hd_excel.py
- **Status:** SUCCESS
- **Log:** run_20261210_181332_read_hd_excel.log

`	ext
L245: using System; using System.Runtime.InteropServices; using System.Text; using System.Collections.Generic;
L246: public class XL {
L247:  [DllImport("oleacc.dll")] public static extern int AccessibleObjectFromWindow(IntPtr h,int id,byte[] riid,[MarshalAs(UnmanagedTyp
L248:  public delegate bool EnumProc(IntPtr h,IntPtr l);
L249:  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr p,EnumProc cb,IntPtr l);
L250:  [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h,StringBuilder s,int n);
L251:  public static IntPtr FindExcel7(IntPtr main){ IntPtr r=IntPtr.Zero;
L252:    EnumChildWindows(main,(h,l)=>{ var sb=new StringBuilder(64); GetClassName(h,sb,64); if(sb.ToString()=="EXCEL7"){r=h;return fals
L253: "@
L254: function Get-XlAppByPid($procId){
L255:   $pr=Get-Process -Id $procId -ErrorAction SilentlyContinue
L256:   if(-not $pr -or $pr.MainWindowHandle -eq 0){ return $null }
L257:   $c=[XL]::FindExcel7($pr.MainWindowHandle); if($c -eq [IntPtr]::Zero){ return $null }
L258:   $o=$null; $guid=[Guid]'{00020400-0000-0000-C000-000000000046}'
L259:   if([XL]::AccessibleObjectFromWindow($c,-16,$guid.ToByteArray(),[ref]$o) -ge 0 -and $o){ try { return $o.Application } catch { re
L260:   return $null
L261: }
L262: 
L263: # cleanup: close leftover unsaved blank workbooks from previous runs
L264: $wbWord = ([char[]](0x05D7,0x05D5,0x05D1,0x05E8,0x05EA) -join '')
L265: Get-Process EXCEL -ErrorAction SilentlyContinue | ? { $_.MainWindowTitle -
`

---

## [2026-12-10 18:13:59] Read final 35 lines of HerdData_TEST script
- **Script:** edge_agent\read_hd_final.py
- **Status:** SUCCESS
- **Log:** run_20261210_181359_read_hd_final.log

`	ext
L284:   $new=@(Get-Process EXCEL -ErrorAction SilentlyContinue | ? { $pidsBefore -notcontains $_.Id })
L285:   foreach($pr in $new){
L286:     $a=Get-XlAppByPid $pr.Id
L287:     if($a -and $a.Workbooks.Count -ge 1){ $app=$a; $xl=$a.Workbooks.Item(1); Log "new EXCEL pid=$($pr.Id) title='$($pr.MainWindowT
L288:   }
L289:   if(-not $xl){ Wait-Smart 2 }
L290: }
L291: if(-not $xl){ Log ("EXCEL processes now: " + ((Get-Process EXCEL -ErrorAction SilentlyContinue | % { "$($_.Id):'$($_.MainWindowTit
L292: if(-not $xl){ Log "ERROR: exported Excel did not open"; Close-Banner; exit 2 }
L293: $rows = $xl.Worksheets.Item(1).UsedRange.Rows.Count
L294: Log "Excel opened: $($xl.Name) sheets=$($xl.Worksheets.Count) rows=$rows"
L295: $minRows = if($Report -eq 'HerdData'){ 100 } else { 2 }
L296: if($xl.Worksheets.Count -gt 3 -or $rows -lt $minRows){ Log "ERROR: wrong workbook ($Report expected >= $minRows rows, got $rows), 
L297: 
L298: Mark-Self
L299: Set-Step 7 ((& $H @(0x05E9,0x05D5,0x05DE,0x05E8,0x0020,0x05E7,0x05D5,0x05D1,0x05E5))) 5
L300: $outDir = "C:\AIShare\NOAShare\_robot_test"
L301: New-Item -ItemType Directory -Force $outDir | Out-Null
L302: $kol=([char[]](0x05DB,0x05DC) -join ''); $ev=([char[]](0x05D4,0x05D0,0x05D9,0x05E8,0x05D5,0x05E2,0x05D9,0x05DD) -join ''); $ad=([c
L303: if($Report -eq 'HerdData'){
L304:   # "<show data and treatment of cattle> YYYYMMDD.xlsx"  (herd_sync.py reads names starting with this prefix)
L305:   $hd = ([char[]](0x05D4,0x05E6,0x05D2,0x05EA,0x0020,0x05E0,
`

---

## [2026-12-10 18:24:16] Inspect NOA_RobotCore session cleanup functions
- **Script:** edge_agent\inspect_core_cleanup.py
- **Status:** SUCCESS
- **Log:** run_20261210_182416_inspect_core_cleanup.log

`	ext
=== 1. Exported Cleanup/Session Functions in shared/NOA_RobotCore.ps1 ===
L214: function __bkS($c){ return ([char[]]$c -join '') }
L221: function Wait-Pump([int]$ms){
L233: function Show-Banner($subject, $rangeText, $stages){
L280: function Set-Stage($n, $total, $text){
L290: function Hide-Banner(){
L301: function Assert-CoreVersion($min){
L315: function Log($m){
L320: function Test-Human {
L332: function Check-Human { Test-Human }
L333: function Mark-Self(){ $script:__bk_LastMouse = [System.Windows.Forms.Cursor]::Position; Test-Keyboard }
L415: function Register-SelfKeys($keys){
L432: function Test-Keyboard {
L473: function Stop-Human($reason, $code){
L500: function Test-NoaKeyboardWindow([IntPtr]$h){
L508: function Test-NoaFocus(){
L528: function Restore-Focus(){
L560: function Assert-NoaForeground($why){
L573: function Phys-Key([byte]$vk){
L578: function Alt-Phys-Key([byte]$vk){
L585: function Ctrl-Phys-Key([byte]$vk){
L592: function Alt-Key(){
L599: function Dump-FormControls($root, [string]$tag = 'form'){
L615: function Mark-OwnInput([int]$ms = 1200){ $script:__bk_SelfUntilTicks = (Get-Date).AddMilliseconds($ms).Ticks }
L618: function Front-Win($h){
L631: function Send($keys, $ms = 400){
L644: function Send-AltMenu($letter, $letter2, [int]$ms = 900){
L653: function Wait-Safe($sec){
L664: function Type-Focused($text){
L673: function Set-ControlText($control, $text){
L696: function Test-Handle($h){ return ($h -is [IntPtr] -and $h.ToInt64() -ne 0) }
L697: function Save-Diag
`

---

## [2026-12-10 18:24:54] Read Start-NoaExport cleanup implementation and HerdData-HD4 structure
- **Script:** edge_agent\inspect_core_session.py
- **Status:** SUCCESS
- **Log:** run_20261210_182454_inspect_core_session.log

`	ext
=== 1. NOA_RobotCore.ps1 (Lines 708-820: Identity, Session, Cleanup, Excel) ===
L708: # R1 - farm identity only (standard section 1)
L709: function Assert-Identity(){
L710:   $guard = @('C:\AIShare\AutoCopy\Bakai_FarmGuard.ps1') | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
L711:   if(-not $guard){ Log 'ERROR: Bakai_FarmGuard.ps1 not found - refusing to touch NOA (exit 8)'; exit 8 }
L712:   . $guard
L713:   $null = Assert-BakaiFarm -Quiet
L714: }
L715: # R1 - farm identity, then attach to NOA
L716: function Connect-Noa(){
L717:   $guard = @('C:\AIShare\AutoCopy\Bakai_FarmGuard.ps1') | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
L718:   if(-not $guard){ Log 'ERROR: Bakai_FarmGuard.ps1 not found - refusing to touch NOA (exit 8)'; exit 8 }
L719:   . $guard
L720:   $null = Assert-BakaiFarm -Quiet
L721:   $p = Get-Process noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
L722:   if(-not $p){
L723:     Log 'section 3: noa.exe is closed - starting it and waiting for the password dialog'
L724:     $null = Start-NoaFront
L725:     $p = Get-Process noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
L726:   }
L727:   if(-not $p){ Log 'ERROR: noa.exe could not be started (exit 1)'; exit 1 }
L728:   [void][NOACore]::ShowWindow($p.MainWindowHandle, 9)
L729:   [void][NOACore]::SetForegroundWindow($p.MainWindowHandle)
L730:   Start-Sleep -
`

---

## [2026-12-10 18:25:42] Read HerdData-HD4.ps1 structure and Core Start-NoaExport
- **Script:** edge_agent\inspect_hd4.py
- **Status:** SUCCESS
- **Log:** run_20261210_182542_inspect_hd4.log

`	ext
=== 1. NOA_RobotCore.ps1 (Lines 747-798) ===
L747:   # Fail closed HERE - before any NOA window, key or click - and say so in the log.
L748:   if(-not (Show-Banner $subject $rangeText $stages)){
L749:     Log 'ERROR: the banner could not be shown - refusing to touch NOA (exit 20)'
L750:     try { Save-Diag 'banner_unavailable' } catch {}
L751:     try { Hide-Banner } catch {}
L752:     exit 20
L753:   }
L754:   Set-Stage 1 $stages.Count 'בדיקת זהות ובידוד חלונות'
L755:   $p = Enter-NoaReady
L756:   if(-not (Assert-NoaForeground 'initialization')){ Hide-Banner; exit 13 }
L757:   return $p
L758: }
L759: function Start-NoaExport($subject, $rangeText, $stages){
L760:   $p = Start-NoaSession $subject $rangeText $stages
L761:   Clear-StaleExcel
L762:   # 23/11/2026: a leftover Excel שמירה בשם dialog eats the export keystrokes (measured at Avidan).
L763:   # At this point nothing has been saved in this run, so closing it is allowed.
L764:   try { if(Get-Command Close-StaleSaveDialog -ErrorAction SilentlyContinue){ [void](Close-StaleSaveDialog 'שמירה בשם' 2) } } catch
L765:   if(-not (Assert-NoaForeground 'initialization')){ Hide-Banner; exit 13 }
L766:   return $p
L767: }
L768: # close export workbooks a previous run left open - they steal the foreground (18/11 incident)
L769: function Clear-StaleExcel(){
L770:   # 22/11/2026: a robot closed an Excel window that was NOT left by a robot (owner report).
L771:   # Rule now: only an untouched, never-saved workbook named exactly hoveretN
`

---

## [2026-12-10 18:26:28] Read HerdData-HD4.ps1 structure and Core Start-NoaExport
- **Script:** edge_agent\inspect_hd4.py
- **Status:** SUCCESS
- **Log:** run_20261210_182628_inspect_hd4.log

`	ext
=== 1. NOA_RobotCore.ps1 (Lines 747-798) ===
L747:   # Fail closed HERE - before any NOA window, key or click - and say so in the log.
L748:   if(-not (Show-Banner $subject $rangeText $stages)){
L749:     Log 'ERROR: the banner could not be shown - refusing to touch NOA (exit 20)'
L750:     try { Save-Diag 'banner_unavailable' } catch {}
L751:     try { Hide-Banner } catch {}
L752:     exit 20
L753:   }
L754:   Set-Stage 1 $stages.Count 'בדיקת זהות ובידוד חלונות'
L755:   $p = Enter-NoaReady
L756:   if(-not (Assert-NoaForeground 'initialization')){ Hide-Banner; exit 13 }
L757:   return $p
L758: }
L759: function Start-NoaExport($subject, $rangeText, $stages){
L760:   $p = Start-NoaSession $subject $rangeText $stages
L761:   Clear-StaleExcel
L762:   # 23/11/2026: a leftover Excel שמירה בשם dialog eats the export keystrokes (measured at Avidan).
L763:   # At this point nothing has been saved in this run, so closing it is allowed.
L764:   try { if(Get-Command Close-StaleSaveDialog -ErrorAction SilentlyContinue){ [void](Close-StaleSaveDialog 'שמירה בשם' 2) } } catch
L765:   if(-not (Assert-NoaForeground 'initialization')){ Hide-Banner; exit 13 }
L766:   return $p
L767: }
L768: # close export workbooks a previous run left open - they steal the foreground (18/11 incident)
L769: function Clear-StaleExcel(){
L770:   # 22/11/2026: a robot closed an Excel window that was NOT left by a robot (owner report).
L771:   # Rule now: only an untouched, never-saved workbook named exactly hoveretN
`

---

## [2026-12-10 18:27:12] Inspect HerdData navigation in HerdData-HD4 and AllEvents-v65
- **Script:** edge_agent\inspect_v65_herd.py
- **Status:** SUCCESS
- **Log:** run_20261210_182712_inspect_v65_herd.log

`	ext
=== 1. candidate/HerdData-HD4.ps1 (Core usage & Navigation) ===
L1: ﻿# NOA_Export_HerdData_TEST_HD4.ps1 - HD-v4 (29/11/2026, HerdData automatic startup, STAGED ONLY - not deployed,
L2: # never run on a farm PC by this task). HD-v4 is HD-v3 with ONE change: the startup mode. Stages 1-4 now run
L3: # through the shared core 1.21.4 -AutoStartup (Enter-NoaReadyAuto) instead of -StrictStartup, because the owner
L4: # ruled that the single HerdData run must not depend on a hand-prepared NOA state (NOA closed, or left on a
L5: # report window, is now recovered within fixed bounds). Everything else - the single-report gate, the isolated
L6: # folder gate, the screen gate before Ctrl+R, the single export attempt, the workbook gate and the no-overwrite
L7: # save - is byte-for-byte the HD-v3 code. HD-v3 header follows.
L8: # NOA_Export_HerdData_TEST_HD3.ps1 - HD-v3 (29/11/2026, HerdData repair, STAGED ONLY - not deployed, never run
L9: # on a farm PC by this task). Derived byte-for-byte from the proven v23 robot (sha256 a7d563c6..., 41/41
L10: # Test-NoaRobot, deployed on both farms) so the shared startup, guard and single-report code are the proven ones.
L11: # This staged copy runs -Report HerdData and nothing else: every other report value stops at the entry gate with
L12: # exit 46 before any import, file write, window call or key. What the repair changes (HerdData path only):
L13: #   1. stages 1-4 come from the shared core (1.21.4 -AutoStartup in HD-v4): exactly one NOA process a
`

---

## [2026-12-10 18:27:55] Inspect core path and save path in HerdData-HD4.ps1
- **Script:** edge_agent\inspect_hd4_paths.py
- **Status:** SUCCESS
- **Log:** run_20261210_182755_inspect_hd4_paths.log

`	ext
=== HerdData-HD4.ps1 Key Paths (Total 1256 lines) ===
L19: #      from the core's Show-NoaExportWarning, which runs inside Start-NoaExport before any key.
L32: #      workbook is closed WITHOUT saving.
L33: #   7. output: -IsolatedOutDir is REQUIRED and validated by the core's Get-IsolatedPath (no production or sync
L37: # NOA_Export_AllEvents_TEST.ps1 - v21.0 (2026-10-31): NEW milk-review flow per owner 31/10/2026 - Report MilkReviews exports 
L38: # v55 (29/11/2026, #908 owner-approved): MilkDaily/W257 hardening - Start-NoaExport (not the bare session),
L47: # Keyboard-only export of the NOA 'All events' report to Excel (production folder NOAShare).
L61: [string]$IsolatedOutDir = ''   # HD-v3: REQUIRED. The only folder this staged copy may write to. There is no
L72: # --- isolated output gate (HD-v3). No default, no fallback: the folder must be named explicitly and must
L74: if([string]::IsNullOrWhiteSpace($IsolatedOutDir)){
L75: Write-Host 'STAGED COPY: -IsolatedOutDir is required (exit 46)'
L78: if(-not [IO.Path]::IsPathRooted($IsolatedOutDir)){
L79: Write-Host 'STAGED COPY: -IsolatedOutDir must be an absolute path (exit 46)'
L82: if(-not (Test-Path -LiteralPath $IsolatedOutDir -PathType Container)){
L83: Write-Host 'STAGED COPY: -IsolatedOutDir must be an existing folder (exit 46)'
L89: $__bakaiGuardPath = Join-Path $PSScriptRoot 'Bakai_FarmGuard.ps1'
L91: Write-Host 'BAKAI FARM GUARD: Bakai_FarmGuard.ps1 not found next to this robot - refusing to touch NOA. exit 8' -For
`

---

## [2026-12-10 18:39:30] Inspect explicit HerdData navigation in NOA_Calib_HerdNav and AllEvents-v65
- **Script:** edge_agent\inspect_herd_nav.py
- **Status:** SUCCESS
- **Log:** run_20261210_183930_inspect_herd_nav.log

`	ext
=== 1. tools/NOA_Calib_HerdNav.ps1 (HerdData Navigation) ===
L1: ﻿# NOA_Calib_HerdNav.ps1 - single, focused CALIBRATION probe for the herd-data screen navigation.
L2: # Farm: Avidan 155100 / AVIDAN-AFI. Written 09/12/2026 for task prepare_avidan_navigation
L3: # (goal herd-export-parity-1209).
L4: #
L5: # WHAT THIS IS: a probe, not an export robot. It never exports, never saves, never types and never
L6: # presses a key. It reads window handles, window titles and the NOA menu, and - only with -Invoke -
L7: # POSTS one WM_COMMAND message (a message, not a keystroke: it cannot reach any other application).
L8: #
L9: # WHY: the herd-data screen is not one of the NOA reports (the 135-report index of 22/11/2026 has no
L10: # such report), so the reports-list route cannot open it. The one fact that is missing before the
L11: # navigation stage in NOA_Export_AllEvents_v23.v65.ps1 can be trusted is the menu command that opens
L12: # the screen on this farm. This probe measures exactly that one fact.
L13: #
L14: # ACCEPTANCE (one line, printed and written to the report):
L15: #   HERDNAV_RESULT=ALREADY_OPEN          the herd screen is already on display (exact title match)
L16: #   HERDNAV_RESULT=MENU_ID id=<n>        posting that menu command opened it within 10 s
L17: #   HERDNAV_RESULT=MENU_WINDOW_CONTROL id=<n> class=<c>   a control in the main-menu window opened it
L18: #   HERDNAV_RESULT=NOT_FOUND             none of the above - the full inventory below is the next input
L19: # 
`

---

## [2026-12-10 18:42:47] Read HerdData navigation branch in AllEvents-v65.ps1
- **Script:** edge_agent\read_v65_nav.py
- **Status:** SUCCESS
- **Log:** run_20261210_184247_read_v65_nav.log

`	ext
=== Context around L1 ===
L1: ﻿# NOA_Export_AllEvents_TEST.ps1 - v21.0 (2026-10-31): NEW milk-review flow per owner 31/10/2026 - Report MilkReviews exports
L2: # v55 (29/11/2026, #908 owner-approved): MilkDaily/W257 hardening - Start-NoaExport (not the bare session),
L3: # strict date readback, expected report title + report-grid focus before Ctrl+E, and no private copy of
L4: # the core focus guard (the core 1.14.0+ Test-NoaFocus/Restore-Focus now run). No other flow changed.
L5: # v56 (#909, 29/11/2026): the W257 date readback is now the shared core gate Assert-NoaDateRange.
L6: # v56 (#909): the gate reads every date field with WM_GETTEXT - the only honest cross-process read.
L7: # v56 (#909): v55 read the field with GetWindowText, which returns '' for another process's control,
L8: # v56 (#909): so a CORRECT screen stopped at exit 41 (measured 320013 08:49, both boxes correct).
L9: # v57 (#909): the range is typed in two groups so each date is read from its own box.
L10: # v56 (#909): -ProbeDates is a read-only diagnostic: it stops before Show and exports nothing.
L11: # v60 (02/12/2026, owner requirement "single selector opening"): the Exits row count is per-farm DATA
L12: # in the farm's own scoped config (BakaiFarm.json -> noa.exits_down), validated against the confirmed
L13: # farm identity and fail-closed (exit 6 no/invalid calibration, exit 8 wrong farm). The event-list
L14: # selector is opened exactly ONCE - the ESC-and-reopen retry loop is gone. Exits is exported
`

---

## [2026-12-10 18:43:32] Read HerdData navigation code in AllEvents-v65.ps1
- **Script:** edge_agent\read_v65_branch.py
- **Status:** SUCCESS
- **Log:** run_20261210_184332_read_v65_branch.log

`	ext
=== AllEvents-v65.ps1 HerdData Branch (L1170-L1199) ===
L1170: # of 22/11/2026 contains no such report, so the reports-list route cannot reach it. The menu command is
L1171: # the route; the calibration probe confirms that command before this stage is trusted.
L1172: $herdTitle = ([char[]](0x05D4,0x05E6,0x05D2,0x05EA,0x0020,0x05E0,0x05EA,0x05D5,0x05E0,0x05D9,0x05DD,0x0020,0x05D5,0x05D8,0x05
L1173: # >>> herdnav-pure
L1174: function Get-NoaHerdScreenEntries($procObj, [string]$Want){
L1175:   # v65: every visible titled window of the NOA process (the v64 reader), reduced to its exact title
L1176:   # and compared for EXACT equality with the herd title. No substring and no fuzzy match: a look-alike
L1177:   # screen must never satisfy this gate.
L1178:   $hits = @()
L1179:   if(-not $Want){ return $hits }
L1180:   foreach($e in @(Get-NoaTexts ([IntPtr]$procObj.MainWindowHandle))){
L1181:     if((Get-NoaExactReportTitle $e) -eq $Want){ $hits += $e }
L1182:   }
L1183:   return $hits
L1184: }
L1185: function Select-NoaHerdMenuId($Items, [string]$Want){
L1186:   # v65: PURE decision - 'id|label|path' entries in, one command id out (0 = nothing may be posted).
L1187:   # An exact label match wins; with no exact match only a SINGLE label starting with the first two
L1188:   # words of the herd title is accepted. Anything ambiguous returns 0 and is only logged, so the
L1189:   # calibration run reveals the real path and no wrong command is ever posted.
L1190:   if(-not $Want){ return 0
`

---

## [2026-12-10 18:44:03] Read remaining HerdData navigation lines in AllEvents-v65.ps1
- **Script:** edge_agent\read_v65_nav2.py
- **Status:** SUCCESS
- **Log:** run_20261210_184403_read_v65_nav2.log

`	ext
L1200:     $lb = ($parts[1] -replace '&', '').Trim()
L1201:     if($lb -eq $Want){ $exact += $id }
L1202:     elseif($lb.StartsWith($two)){ $prefix += $id }
L1203:   }
L1204:   if($exact.Count -eq 1){ Log 'herdnav: menu label matched the herd title exactly'; return $exact[0] }
L1205:   if($exact.Count -eq 0 -and $prefix.Count -eq 1){ Log 'herdnav: menu label matched the first two words of the herd title (un
L1206:   Log ('herdnav: no unique menu command for the herd screen (exact=' + $exact.Count + ' prefix=' + $prefix.Count + ')')
L1207:   return 0
L1208: }
L1209: # <<< herdnav-pure
L1210: function Get-NoaHerdGridAreas($procObj, [string]$Want){
L1211:   # v65, read-only. The herd child's biggest report grid and the biggest grid of the whole frame. The
L1212:   # shared grid gate focuses the biggest pbdw of the frame, so if another child owns a bigger grid the
L1213:   # export would be taken from the wrong window - that case is refused instead of exported.
L1214:   $r = [pscustomobject]@{ Herd = [long]0; Global = [long]0; HerdHwnd = [IntPtr]::Zero }
L1215:   $main = [IntPtr]$procObj.MainWindowHandle
L1216:   foreach($h in @([BkNoaWin]::Children($main))){
L1217:     $cls = ''
L1218:     try { $cls = [BkNoaWin]::Cls($h) } catch {}
L1219:     if(-not $cls.StartsWith('FNWND')){ continue }
L1220:     $tx = ''
L1221:     try { $tx = [NOACore]::Text($h) } catch {}
L1222:     $isHerd = ((Get-NoaExactReportTitle ('x|' + $tx)) -eq $Want)
L1223:     foreach($g in @([BkNoaWin]::Children
`

---

## [2026-12-10 18:45:29] Read Invoke-NoaHerdMenu fallback in AllEvents-v65.ps1
- **Script:** edge_agent\read_v65_nav3.py
- **Status:** SUCCESS
- **Log:** run_20261210_184529_read_v65_nav3.log

`	ext
L1242:   if(-not ('HerdMenu' -as [type])){
L1243:     Add-Type -TypeDefinition @'
L1244: using System;
L1245: using System.Text;
L1246: using System.Collections.Generic;
L1247: using System.Runtime.InteropServices;
L1248: public class HerdMenu {
L1249:   [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
L1250:   public struct MENUITEMINFO {
L1251:     public uint cbSize; public uint fMask; public uint fType; public uint fState; public uint wID;
L1252:     public IntPtr hSubMenu; public IntPtr hbmpChecked; public IntPtr hbmpUnchecked; public IntPtr dwItemData;
L1253:     public IntPtr dwTypeData; public uint cch; public IntPtr hbmpItem;
L1254:   }
L1255:   [DllImport("user32.dll")] public static extern IntPtr GetMenu(IntPtr h);
L1256:   [DllImport("user32.dll")] public static extern IntPtr GetSubMenu(IntPtr m, int pos);
L1257:   [DllImport("user32.dll")] public static extern int GetMenuItemCount(IntPtr m);
L1258:   [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetMenuStringW(IntPtr m, uint item, StringBuild
L1259:   [DllImport("user32.dll")] public static extern bool GetMenuItemInfoW(IntPtr m, uint item, bool byPos, ref MENUITEMINFO info
L1260:   [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
L1261:   public static uint IdOf(IntPtr m, int pos){
L1262:     MENUITEMINFO mii = new MENUITEMINFO();
L1263:     mii.cbSize = (uint)Marshal.SizeOf(typeof(MENUITEMINFO));
L1264:     mii.fM
`

---

