# BakAI-II - Project State

## Active Architecture & Components
- **Database:** Neon (PostgreSQL) - Connected via .env.local
- **Ingestion (Farm 0320013):** ingestion/ingest_noa.py - Verified V2 idempotent (VS demographics/groups, Yezia events/exits, ICBA milkings)
- **Backend Core API:** backend/main.py - Verified GET /summary and GET /cows/{farm_tag}
- **Automation & Docs:** run_step.py, CHANGELOG.md, PROJECT_STATE.md - Active & synced to GitHub

## Current Herd Metrics & Ledger (Farm 0320013)
- **Events Ledger Total:** 6,591 events (6,082 Milking | 356 Preg Check | 131 Exit | 21 Calving | 1 Insemination)
- **Latest Milk Date:** 2026-12-07 (Avg Daily Yield: 25.41 L)

## Next Step
- Build AI Agent layer (natural language queries over Core API) OR expand frontend UI / additional data sources (B*.csv, *.bri).
