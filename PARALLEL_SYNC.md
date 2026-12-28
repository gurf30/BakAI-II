# BakAI-II Parallel Agent Sync Board

> Shared coordination log so all parallel Antigravity chats working in `C:\Users\SagiGurfinkel\BakAI-II` operate as **one unified system** without colliding on files, schema changes, version bumps, or Git commits.

## Active Chats
- **Main Chat (`בקאי-II ראשי`)**: `7287238b-9d92-4b8e-bbe5-889aeaa3baab`
  - **Latest committed work:** `72e2908` (`v2.76` — Automated NOA Treatment Entry Infra + `v2.75` Optimistic NOA Outbox) + `NOA_RobotCore.ps1` mutual-exclusion lock with AfiFarm robots
- **Parallel Chat (`התחברות לבקאי 2 ראשי`)**: `c623d419-27be-43b9-a68a-b7b8213a2293`
  - **Currently active area:** Fixing AfiFarm heat-graph export robot (`Bakai2_AfimilkRumination.ps1`) & upgrading shared protective banner / instant human guard (`Bakai2_RobotGuard.ps1`)

## Coordination Rules (Same Directory Mode)
1. **Before editing:** Check `git status --short` and this file. Never touch files actively edited by the other chat.
2. **Shared hot files** (`backend/main.py`, `backend/version_info.py`, `database/farm_schema.sql`, `frontend/index.html`): Coordinate explicitly before editing; check if the other chat has uncommitted modifications first.
3. **Git commits:** Never use `git add -A` or `git add .` while another chat has uncommitted changes. Always stage only your own explicit file paths (`git add <file1> <file2>`).
4. **Handoff & Visibility:** After every completed task, append an entry under **Completed Work Log** below (date/time, chat, summary, files touched, DB/API impact, commit hash if committed) and update `PROJECT_STATE.md` when architecture/state changes.

## Active File Locks
| Chat | Files / Scope | Since | Status |
|---|---|---|---|
| Main Chat (`7287238b`) | *(v2.76 + `NOA_RobotCore.ps1` mutual-exclusion lock committed; desktop GUI calibration paused so AfiFarm parallel test never collides)* | 2026-12-28 19:58 | Idle / Committed |
| Parallel Chat (`c623d419`) | *(none — released after commit)* | 2026-12-28 20:05 | Idle / Committed |

## Completed Work Log
- **2026-12-28 21:13 | Parallel Chat (`c623d419`) — Mobile PWA Installation Support for Standalone Chat App (`/app/chat/`)**
  - **Files changed:** `backend/main.py` (`/app/chat/sw.js`, `/app/chat/manifest.json`), `frontend/bakai_pwa.js` (added `/app/chat` scope), `frontend/chat.html` (manifest, `apple-touch-icon`, `theme-color`, `bakai_pwa.js` guided install banner + one-tap install button).
  - **DB / API / Version impact:** Added PWA static endpoints `/app/chat/manifest.json` & `/app/chat/sw.js` only; no DB or `version_info.py` touched.

- **2026-12-28 19:58 | Main Chat (`7287238b`) — NOA Outbox Optimization (`v2.75`), Treatments Entry Robot Infrastructure (`v2.76`), and AfiFarm/NOA Desktop Mutual-Exclusion Guard**
  - **Files changed & committed:**
    - `backend/noa_outbox_api.py`, `backend/treatments_api.py`, `frontend/noa_outbox.html`, `backend/version_info.py` (`v2.75`, commit `bd84f98`): Optimistic UI (`0ms` status/delete/edit updates + background sync queue, `localStorage` boot hydration, `_TREAT_CAT_CACHE` 300s backend cache, full 334/118/817 NOA catalog search-by-name-or-code comboboxes + subject filter).
    - `database/farm_schema.sql`, `backend/robot_treatments_api.py`, `backend/main.py`, `backend/cloud_ops.py`, `backend/noa_outbox_api.py`, `frontend/noa_outbox.html`, `edge_agent/robot_runner/Bakai2_TreatmentEntry.ps1`, `backend/version_info.py` (`v2.76`, commit `72e2908`): Atomic `/api/farms/{farm_id}/robot/treatments/claim` & `/report` endpoints, `treatment_entry` remote action, UI launcher/checkboxes/confirm modal + live job monitor, and `Bakai2_TreatmentEntry.ps1` (`-DryRun`, `-DumpForm`, `-TestOne`, live `Ctrl+S` gated behind `$TreatFormCalibrated = $false`).
    - `edge_agent/robot_runner/NOA_RobotCore.ps1`: Updated `Enter-BakaiRobotLock` `$robotFile` pattern so ANY NOA robot (`Bakai2_TreatmentEntry`, `Bakai2_InsemEntry`, `Bakai2_Export`, etc.) yields with exit `10` if any AfiFarm robot (`Bakai2_AfimilkLactation`, `Bakai2_AfimilkRumination`, `Run-Afimilk*`) is running on the desktop.
  - **DB / API / Version impact:** Added `notes`, `claim_token`, `lease_until`, `attempt_count`, `write_stage` columns to `noa_treatment_outbox`; version bumped to `v2.76`.
  - **Desktop coordination note:** No live NOA/AfiFarm UI scripts will be launched from this chat while the parallel chat tests AfiFarm (`-DumpForm` on `Bakai2_TreatmentEntry.ps1` waits for explicit user go-ahead).

- **2026-12-28 20:03 | Parallel Chat (`c623d419`) — AfiFarm Rumination Robot Reliability, Speed, & Standard Multi-Monitor Protective Banner + Instant Human Guard**
  - **Files changed:**
    - `edge_agent/robot_runner/Bakai2_RobotGuard.ps1` (shared by both `Bakai2_AfimilkRumination.ps1` and `Bakai2_AfimilkLactation.ps1`)
    - `edge_agent/robot_runner/Bakai2_AfimilkRumination.ps1`
    - `edge_agent/robot_runner/Bakai2_AfimilkLactation.ps1`
  - **What changed:**
    1. **Standard Protective Banner (`Bakai2_RobotGuard.ps1`):** Upgraded from a 42px single-monitor bottom strip to a full-width 150px red protective banner (`Color.FromArgb(200,0,0)`, `Segoe UI 26pt Bold` + live stage & elapsed seconds) mirrored across **all monitors** (`screens=2`), forced topmost via `SetWindowPos`, click-through (`WS_EX_TRANSPARENT | WS_EX_NOACTIVATE`), and using `WDA_EXCLUDEFROMCAPTURE` (`0x11`) so AfiFarm `CopyFromScreen` pixel scans never see red pixels (with automatic bottom-dock fallback on legacy Windows).
    2. **Instant Keyboard & Mouse Human Guard (`Bakai2_RobotGuard.ps1` + `Click-At`):** Separate human-only atomic channels in `BkGuardHook` / `BkGuardMouse` so injected robot events never overwrite or mask real human input; real physical keypresses and mouse clicks/scroll stop immediately (exit 9) even during robot actions; `SetCursorPos` uses a tight target-verified window (`ExpectRobotMove(x,y,220ms)`); `Wait-BkGuard` polls every 25ms; `Click-At` re-verifies human guard & cursor position before `mouse_event`; `Write-BkGuardLog` logs to `Write-RumLog` as well as `Write-LactLog`.
    3. **Robot Bug Fixes & Speed (`Bakai2_AfimilkRumination.ps1` + `Bakai2_AfimilkLactation.ps1`):**
       - Clipboard crash (`GetDataObject: Requested Clipboard operation did not succeed`): added `Clear-ClipboardSafe` + retry/catch in `Get-ClipboardDifBytes` + 140ms post-copy settle in **both** `Bakai2_AfimilkRumination.ps1` and `Bakai2_AfimilkLactation.ps1`.
       - `Open-CowViaFind` (`find-animal dialog did not open`): 3 retry attempts, 2.4s dialog/direct-card polling, Win32 `BM_CLICK` OK fallback.
       - OCR failure (`System.WindowsRuntimeSystemExtensions`) & slow tab clicking: loads `System.Runtime.WindowsRuntime`, checks Hebrew OCR once per run (skipping cleanly when absent), and jumps straight to heat-graph tab `idx=8` (+ cached index).
       - `dif debug failed: Argument types do not match`: fixed PS 5.1 `@($ListOfArrays).Count` bug via `Get-RowCount`.
       - **Consecutive-cow fast path:** Legend (`מקרא`) verified once per run (skipping extra 5s settle when unchanged; automatic fallback if any cow misses a series); cow window stays open between consecutive cows (`reused open window` with 2.5s settle + DIF SHA-256 stale-graph guard; closing once at start, on error, and at end).
       - **Clean diagnostics & accurate ink check:** Diagnostic PNGs saved only on errors/`no_graph_data`/`-Diagnose`; `Get-HeatPlotInk` scans full plot canvas (`ink >= 0.004`).
  - **Verification:**
    - `ParseFile` = 0 errors on all 4 scripts; UTF-8 BOM verified.
    - STA self-test verified `screens=2`, `band=150`, `captureExcluded=True`, `behindRGB=255,255,255 (isRed=False)`, `hooks=True`.
    - Live instant-stop test (`-FromAlerts` 19:47): immediate clean stop (`STOPPED: mouse move x=1291 y=461`, `EXITCODE=9`).
    - Live 7-cow `-FromAlerts` test (19:52): `EXITCODE=0`, `Saved=7/7`, `Uploaded=7/7`.
    - Live 5-cow diverse test (19:57): `4/4` active cows saved + dry cow `2560` cleanly classified `no_graph_data` (screenshot verified capture-excluded).
    - Live final 4-cow speed test (20:02 — `185,1258,1488,1769`): **`EXITCODE=0`, `Saved=4/4`, `Failed=0`, `Uploaded=4/4`** — cow #1 in **12s**, cows #2–#4 in **6.5–7.5s/cow** (33s active total), `hasSeries=True` on 4/4, 0 junk PNGs, 0 errors.
  - **DB / API / Version impact:** None (no shared backend/schema/version files touched).
  - **Desktop coordination note:** Live AfiFarm tests complete; desktop is free for Main Chat whenever user approves NOA calibration.
  - **Git status:** Committed (`37f9da2`) and pushed to `origin/main` (`Bakai2_RobotGuard.ps1`, `Bakai2_AfimilkRumination.ps1`, `Bakai2_AfimilkLactation.ps1`, `PROJECT_STATE.md`, `PARALLEL_SYNC.md`, `.gemini/rules/parallel-sync.md`). Task closed and handed off cleanly to Main Chat.
