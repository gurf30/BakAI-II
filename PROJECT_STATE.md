# BakAI-II - Project State

## Active Architecture & Components
- **Database:** Neon (PostgreSQL) - Connected via .env.local
- **Ingestion (Farm 0320013):** ingestion/ingest_noa.py - Verified V2 idempotent (VS demographics/groups, Yezia events/exits, ICBA milkings)
- **Backend Core API:** backend/main.py - Verified GET /summary, GET /cows/{farm_tag}, POST /ask
- **AI Agent:** backend/ai_agent.py - Verified deterministic tool-calling with Gemini Flash models
- **Automation & Docs:** run_step.py, CHANGELOG.md, PROJECT_STATE.md - Active & synced to GitHub

## Current Herd Metrics (Farm 0320013 as of 2026-12-07)
- **Active Cows:** 305 (Milking: 183 | Exited: 200 | Avg Yield: 25.16 L)
- **Events Ledger:** 6,591 verified events

## Next Step
- Build Multi-Tenant Farm Provisioning & Lightweight Edge Agent for fast onboarding of new farms.
