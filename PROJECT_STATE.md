# BakAI-II - Project State

## Active Architecture & Components
- **Database:** Neon (PostgreSQL) - Connected via .env.local
- **Ingestion (Farm 0320013):** ingestion/ingest_noa.py - Verified idempotent (VS & ICBA files)
- **Backend Core API:** backend/main.py - Verified GET /summary and GET /cows/{farm_tag} (Status 200)
- **Automation & Docs:** run_step.py, CHANGELOG.md, PROJECT_STATE.md - Active & synced to GitHub

## Current Herd Metrics (Farm 0320013 as of 2026-12-07)
- **Active Cows:** 431 (Milking: 208 | Exited: 74)
- **Average Daily Yield:** 25.41 L
- **Sample Verified Cow:** Tag 1168 (Gov ID 376000008251684, Latest Yield 30.17 L)

## Next Step
- Expand ingestion to additional Noa files (yezia, events, groups) OR build the AI Agent / Frontend UI layer.
