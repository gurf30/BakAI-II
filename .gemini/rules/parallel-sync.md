# BakAI-II Parallel Chat Coordination Rule

Multiple Antigravity chats may work on `C:\Users\SagiGurfinkel\BakAI-II` in parallel. To keep BakAI-II a single unified system without file collisions or mixed commits:

1. **Check `PARALLEL_SYNC.md` & `git status --short` before editing** shared files (`backend/main.py`, `backend/version_info.py`, `database/farm_schema.sql`, `frontend/index.html`) or starting a new task.
2. **Respect active file locks** listed in `PARALLEL_SYNC.md` — do not edit files currently modified by another active chat until they are committed or released.
3. **Never run blind `git add -A` / `git add .`** when other uncommitted changes exist in the working tree; stage only the exact files belonging to your task.
4. **Log every completed task** in `PARALLEL_SYNC.md` (summary, files changed, API/DB changes, commit/version) so the other chat stays completely aware of everything done across the system.
