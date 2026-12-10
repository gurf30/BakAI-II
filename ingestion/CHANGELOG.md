# BakAI-II - יומן שלבים והרצות (Changelog)

## [2026-12-10 09:04:21] בדיקת הרצה ראשונה
- **סקריפט:** `ingest_noa.py`
- **סטטוס:** ❌ נכשל
- **קובץ לוג:** `run_20261210_090421_ingest_noa.log`

```text
Traceback (most recent call last):
  File "C:\Users\SagiGurfinkel\BakAI-II\ingestion\ingest_noa.py", line 8, in <module>
    conn = psycopg2.connect(os.getenv("DATABASE_URL"), connect_timeout=15)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "C:\Users\SagiGurfinkel\AppData\Local\Programs\Python\Python312\Lib\site-packages\psycopg2\__init__.py", line 135, in connect
    conn = _connect(dsn, connection_factory=connection_factory, **kwasync)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
psycopg2.OperationalError: connection to server at "localhost" (::1), port 5432 failed: Connection refused (0x0000274D/10061)
	Is the server running on that host and accepting TCP/IP connections?
connection to server at "localhost" (127.0.0.1), port 5432 failed: Connection refused (0x0000274D/10061)
	Is the server running on that host and accepting TCP/IP connections?
```

---

