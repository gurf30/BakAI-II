# BakAI-II Reliability, Retry & Central Escalation Rule

Whenever adding or modifying any BakAI-II API endpoint, UI widget, background script, or edge sync runner:

1. **Mandatory Automatic Retries on Transient Errors:**
   - Every read (`GET`/`HEAD`) and idempotent sync operation must perform multiple automatic retries with backoff (`3` retries in `BakaiResilience` in `frontend/bakai_pin_gate.js`, `3` attempts in `edge_agent/bakai_edge_agent.py`).
   - Do **not** retry auth rejections (`401`/`403`) or validation errors (`400`/`422`).
   - Never silently swallow errors with `.catch(() => null)` without preserving valid cached state and showing a retryable error state when all retries fail.

2. **Mandatory Escalation to BakAI Main (`bakai_system_incidents`):**
   - Any endpoint/place that exhausts all retries OR fails repeatedly (`>= 3` failures in 30 minutes in the frontend, `>= 2` consecutive upload failures in `edge_agent`, or HTTP `>= 500` in `backend/main.py`) MUST escalate automatically to `POST /api/client-errors` -> central Neon table `bakai_system_incidents`.
   - All open incidents surface in BakAI Main (`/app/security/?tab=incidents` and the `super_admin` alert pill in `/`) so recurring failures are diagnosed and resolved centrally.

3. **Naming & Spelling Convention:**
   - The owner's first name `Sagi` is always spelled in Hebrew as **שגיא** (never `סגי`) in UI text, user codes, labels, and documentation.

