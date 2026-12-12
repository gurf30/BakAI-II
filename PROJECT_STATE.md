# BakAI-II - Project State

## Active Architecture & Components
- **Database:** Neon (PostgreSQL) - Connected via `.env.local`
- **NOA Export Robots (`edge_agent/robot_runner/`):**
  - `Bakai2_HerdData.ps1` - Live-verified herd export (`WM_COMMAND` 10012 -> `noa_herd_*.xlsx`), supports `-AsLibrary`, `-ExportDir`, `-ConfigPath`.
  - `Bakai2_Export.ps1` - Live-verified daily NOA export runner for `AllEvents`, `DiagTreat`, `Insem`, `Calvings`, `Abortions`, `DryOff`, `Exits` (`WM_COMMAND` 10073 + dynamic `noa.exits_down` from `BakaiFarm.json` with default 14 + title gate), `MilkReviews` (`WM_COMMAND` 10128), and `VetVisits` (`WM_COMMAND` 10052). Supports optional `-FromDate`/`-ToDate` for historical backfills.
  - `Run-HistoricalBackfill.ps1` - Resumable 5-year historical NOA backfill runner (6-month chunks across `Exits`, `Calvings`, `Abortions`, `DryOff`, `Insem`, `DiagTreat`, `AllEvents`).
  - `Bakai2_Paths.ps1` - Resolves install-time paths from `farm_identity.json` (`-ConfigPath` or `BAKAI_CONFIG`), removing hardcoded repo/user paths.
  - `Run-DailyExports.ps1` - Orchestrates all 10 daily NOA exports sequentially.
  - `ref_tables/Bakai2_GenericExport.ps1` & `ref_tables/noa_tables_catalog.json` - Generic NOA reference/system table export robot covering 26 cataloged tables (9 direct `WM_COMMAND` + 17 from `10186` system tables) into `noa_ref_<table_key>_*.xlsx` (see `ref_tables/HANDOFF.md`).
  - `NOA_RobotCore.ps1` - Shared NOA window handling, keyboard/mouse safety hook, and config-aware paths.
  - Sheet validation: Saves only after header row and first data row pass two consecutive checks (no hardcoded row-count floor).
- **Edge Agent (`edge_agent/bakai_edge_agent.py` & Scheduling):**
  - Maps all 10 NOA export prefixes (`noa_herd_`, `noa_allevents_`, `noa_diagtreat_`, `noa_insem_`, `noa_calvings_`, `noa_abortions_`, `noa_dryoff_`, `noa_exits_`, `noa_milkreviews_`, `noa_vetvisits_`), AfiFarm feed-efficiency CSVs (`יעילות הזנה*.csv` -> `afimilk_feed_efficiency`), and `ICBA.DAT` (`ICBA_MILK`, including `C:\BakAI2_Data\exports\icba`) and uploads to `POST /api/farms/0320013/ingest` with SHA-256 verification.
  - Dual-Run mirror in `C:\AIShare\AutoCopy\AutoCopy_AIShare.ps1` (backup `AutoCopy_AIShare.ps1.bak_bakai2_afi`): non-blocking `try/catch` blocks mirror `יעילות הזנה*.csv` -> `C:\BakAI2_Data\exports\afimilk\` and timestamped `ICBA.DAT` -> `C:\BakAI2_Data\exports\icba\` without interrupting BakAI-1.
  - `edge_agent/setup_scheduled_tasks.ps1` - Registers interactive Windows Scheduled Tasks `BakAI2-DailyExports` (daily `06:00` -> `Run-DailyExports.ps1`), `BakAI2-EdgeAgent` (every 5 minutes -> `bakai_edge_agent.py`), and `BakAI2-Backend` (`AtLogOn` -> persistent `uvicorn backend.main:app --port 8000`).
- **Ingestion (Farm 0320013):**
  - `ingestion/ingest_noa_herd.py` - Deterministic, idempotent Polars + Pydantic parser for `noa_herd_*.xlsx` (verified: 228 active animals). Matches and merges 14-digit NOA `gov_id`s against 15-digit VS/ICBA `gov_id`s (`LEFT(gov_id, 14)`) and `NULL`-`gov_id` event stubs (`animal_identifiers` keeps 14-digit aliases), replacing legacy English groups with NOA Hebrew groups (`חולבות 1`, `חולבות 2`, `יבשות`, `יונקים`, `לול ישן`, `עגלות הרות`, `פיטום`), stores `"מסומנת ליציאה"` in dedicated `cattle_master_state.marked_for_exit` (`needs_review` reserved strictly for data-quality anomalies), stores `weekly_ecm` (חמ"מ שבועי), and clears stale milk values for dry/fattening/young-stock groups.
  - `ingestion/ingest_afimilk.py` - Deterministic, idempotent Polars + Pydantic parser for AfiFarm `יעילות הזנה כל הפרות 2 *.csv` (handles 4-line Hebrew header, Windows-1255/UTF-8, `--` nulls) into `afimilk_daily_metrics` (verified: 28 files / 5,110 rows across 189 cows from `2026-11-28` to `2026-12-11`, 100% matched to `animal_uuid`).
  - `ingestion/ingest_icba.py` - Multi-session `ICBA.DAT` parser and Israeli ECM (`חמ"מ`) calculator (`Milk * (0.327 + 0.1295 * Fat% + 0.0765 * Protein%)`), skipping non-milking groups.
  - `ingestion/ingest_noa_events.py` - Deterministic, idempotent Polars + Pydantic parser for all 9 daily NOA event/review/vet exports (verified live + `ALREADY_VERIFIED` on second pass); supports 5-year historical backfills with birth-date/exit-date tag disambiguation and automatic `EXITED` status for historical cows.
  - `ingestion/ingest_noa_ref.py` - Deterministic, idempotent Polars + Pydantic parser for `noa_ref_*.xlsx` system & reference tables into `farm_reference_tables` + `farm_reference_rows` (advisory-locked + deadlock-retry safe; verified all 26 catalog tables + `system_tables_index`).
  - `ingestion/ingest_noa_export.py` - Idempotent receipt logger for non-owned `.xlsx` exports.
  - `ingestion/ingest_noa.py` - Legacy/V2 idempotent ingestion (VS demographics/groups, Yezia events/exits, ICBA milkings), preferring `ACTIVE` animals on reused tags.
  - `ingestion/sync_operational_groups.py` - Preserves NOA Hebrew operational groups without overwriting them with English fallbacks.
  - `database/farm_schema.sql` - Includes `cattle_master_state.marked_for_exit BOOLEAN NOT NULL DEFAULT FALSE`.
- **Backend Core API & UI:**
  - `backend/main.py` - Deduplicated routes; `POST /api/farms/{farm_id}/ingest` automatically dispatches `BackgroundTasks` ingestion (`ingest_noa_herd`, `ingest_noa_events`, `ingest_noa_export`, `ingest_icba`, `ingest_afimilk`, `ingest_noa_ref`) into Neon after `VERIFIED_RECEIVED`. Serves Herd & Daily Tasks endpoints (`herd/summary`, `daily-tasks`, `animals`, `animals/{farm_tag}`), `reference-tables` endpoints, and persistent chat endpoints (`chat/sessions`, `chat/sessions/{session_id}`, `ask`).
  - `frontend/index.html` - Light-theme Hebrew RTL Herd & Daily Tasks dashboard at `GET /`, plus a persistent conversational AI assistant drawer with 14-day session history, quick starter chips, Markdown tables, and clickable `#tag` cow card links.
- **AI Agent:** `backend/ai_agent.py` - Conversational herd advisor with 9 Neon tools (including `list_reference_tables` and `lookup_reference_table`) and persistent PostgreSQL multi-turn memory (`chat_sessions` / `chat_messages`: 14-day retention, 60-message context window + rolling summary).

## Live Verification Summary (Farm 0320013, 2026-12-10 / 2026-12-11)
- All 10 daily NOA exports verified live on Gurfinkel PC (`DESKTOP-2M361MD`) into `C:\BakAI2_Data\exports\noa`:
  - `noa_herd` (228 animals), `noa_allevents` (429), `noa_diagtreat` (273), `noa_insem` (46), `noa_calvings` (9), `noa_abortions` (1), `noa_dryoff` (11), `noa_exits` (8), `noa_milkreviews` (63 reviews), `noa_vetvisits` (4).
- All 10 workbooks passed the header + first-row validator and idempotent Neon PostgreSQL ingest.
- End-to-end automated ingest verified on 2026-12-11: `POST /api/farms/0320013/ingest` returned `VERIFIED_RECEIVED` in ~0.12s and background ingestion automatically updated `noa_exits_20261210_224943.xlsx` in Neon (`PENDING` -> `VERIFIED`, 8 records).
- Windows Task Scheduler tasks `BakAI2-DailyExports` and `BakAI2-EdgeAgent` registered and verified in `Ready` state; `BakAI2-EdgeAgent` uploaded all pending exports to `http://127.0.0.1:8000/api/farms/0320013/ingest`.
- Identity merge & `marked_for_exit` migration verified in Neon: 227 duplicate 14/15-digit pairs merged (`animal_identifiers` NOA_HERD aliases: 227), 0 `Active Milking` duplicates remaining, 36 `marked_for_exit = TRUE`, `needs_review = 0`.

## Next Steps
- Add automated `ICBA.DAT` ingestion to the background pipeline if live milkings should flow automatically on upload.
- Continue Backend & Frontend feature development on top of the verified Neon ledger.
