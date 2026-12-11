# BakAI-II - Project State

## Active Architecture & Components
- **Database:** Neon (PostgreSQL) - Connected via `.env.local`
- **NOA Export Robots (`edge_agent/robot_runner/`):**
  - `Bakai2_HerdData.ps1` - Live-verified herd export (`WM_COMMAND` 10012 -> `noa_herd_*.xlsx`), supports `-AsLibrary`, `-ExportDir`, `-ConfigPath`.
  - `Bakai2_Export.ps1` - Live-verified daily NOA export runner for `AllEvents`, `DiagTreat`, `Insem`, `Calvings`, `Abortions`, `DryOff`, `Exits` (`WM_COMMAND` 10073 + calibrated DOWN counts + title gate), `MilkReviews` (`WM_COMMAND` 10128), and `VetVisits` (`WM_COMMAND` 10052).
  - `Bakai2_Paths.ps1` - Resolves install-time paths from `farm_identity.json` (`-ConfigPath` or `BAKAI_CONFIG`), removing hardcoded repo/user paths.
  - `Run-DailyExports.ps1` - Orchestrates all 10 daily NOA exports sequentially.
  - `NOA_RobotCore.ps1` - Shared NOA window handling, keyboard/mouse safety hook, and config-aware paths.
  - Sheet validation: Saves only after header row and first data row pass two consecutive checks (no hardcoded row-count floor).
- **Edge Agent (`edge_agent/bakai_edge_agent.py`):**
  - Maps all 10 NOA export prefixes (`noa_herd_`, `noa_allevents_`, `noa_diagtreat_`, `noa_insem_`, `noa_calvings_`, `noa_abortions_`, `noa_dryoff_`, `noa_exits_`, `noa_milkreviews_`, `noa_vetvisits_`) plus `ICBA.DAT` and uploads to `POST /api/farms/0320013/ingest` with SHA-256 verification.
- **Ingestion (Farm 0320013):**
  - `ingestion/ingest_noa_herd.py` - Deterministic, idempotent Polars + Pydantic parser for `noa_herd_*.xlsx` (verified: 228 active animals).
  - `ingestion/ingest_noa_events.py` - Deterministic, idempotent Polars + Pydantic parser for all 9 daily NOA event/review/vet exports (verified live + `ALREADY_VERIFIED` on second pass).
  - `ingestion/ingest_noa_export.py` - Idempotent receipt logger for non-owned `.xlsx` exports.
  - `ingestion/ingest_noa.py` - Legacy/V2 idempotent ingestion (VS demographics/groups, Yezia events/exits, ICBA milkings).
- **Backend Core API:** `backend/main.py` - Verified `GET /api/farms/0320013/summary`, `GET /cows/{farm_tag}`, `POST /ask`, `POST /api/farms/0320013/ingest`, and `/api/robot/jobs/*`.
- **AI Agent:** `backend/ai_agent.py` - Verified deterministic tool-calling with Gemini Flash models.

## Live Verification Summary (Farm 0320013, 2026-12-10 / 2026-12-11)
- All 10 daily NOA exports verified live on Gurfinkel PC (`DESKTOP-2M361MD`) into `C:\BakAI2_Data\exports\noa`:
  - `noa_herd` (228 animals), `noa_allevents` (429), `noa_diagtreat` (273), `noa_insem` (46), `noa_calvings` (9), `noa_abortions` (1), `noa_dryoff` (11), `noa_exits` (8), `noa_milkreviews` (63 reviews), `noa_vetvisits` (4).
- All 10 workbooks passed the header + first-row validator and idempotent Neon PostgreSQL ingest.

## Next Steps
- Trigger `ingest_noa_herd.py` and `ingest_noa_events.py` automatically after `POST /api/farms/0320013/ingest` (or via a worker) so uploaded files flow into Neon without manual CLI execution.
- Connect the thin launcher to the original `RobotJob` queue (`edge_agent/noa_source/tools/request.py`) or schedule `Run-DailyExports.ps1` + `bakai_edge_agent.py`.
- Continue Backend & Frontend development on top of the verified Neon ledger.
