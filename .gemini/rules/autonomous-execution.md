---
trigger: always_on
description: Execute requested tasks and fixes autonomously through full verified completion without stopping for intermediate approvals.
---

# Autonomous End-to-End Execution Rule

When the user asks to perform, develop, fix, build, or run a task:

1. **Do NOT pause to ask for permission or confirmation mid-task.** Execute from diagnosis -> implementation -> testing -> verification -> commit/push continuously until the task is completely finished and verified working.
2. **Treat any transient error, edge case, or UI obstacle as part of the task to solve automatically** (fix the root cause, re-run verification, and iterate until it passes 100% — never stop halfway and ask the user whether to continue).
3. **Only stop and ask the user when genuinely blocked on an external constraint you cannot resolve yourself** (e.g., missing secret/credentials, user explicitly cancelled an interactive run, or destructive/irreversible ambiguity that wasn't authorized).
4. **Always verify final state directly** (run tests, AST/compile checks, DB queries, screenshots/logs) before reporting completion.
