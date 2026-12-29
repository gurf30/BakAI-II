# BakAI-II — Start Here (קריאה ראשונה לכל שיחה חדשה)

קובץ קצר במכוון. לא לקרוא את `PROJECT_STATE.md` כולו (ארוך); לחפש בו רק את הנושא הרלוונטי.

## מה המערכת
- **Backend:** FastAPI ב-`backend/` (`main.py`, `ai_agent.py`, `chat_engine_v2.py`, `auth.py`). DB: Neon PostgreSQL. פריסה: Render (`https://bakai-ii-cloud.onrender.com`), נפרס אוטומטית מ-`main`.
- **Frontend:** `frontend/*.html` + `bakai_*.js` (PWA לכל אפליקציה: `/app/<name>/`).
- **Edge (תחנת הרפת):** `edge_agent/` (סוכן העלאה, `Edge_JobRunner.ps1`) ורובוטי GUI ב-`edge_agent/robot_runner/` (NOA ו-AfiFarm).
- **רפתות:** `0320013` גורפינקל, `155100` אבידן.
- גרסה: `backend/version_info.py`. בדיקת גרסה חיה: `/api/version`.

## כללי עבודה
1. **שיחה אחת = משימה אחת.** סיימת? מעדכנים `PARALLEL_SYNC.md` (יומן) ופותחים שיחה חדשה למשימה הבאה.
2. **לפני עריכה:** `git status --short` + `PARALLEL_SYNC.md` (נעילות קבצים). לא `git add -A`. מוסיפים קבצים בשמם בלבד.
3. **רובוטי GUI:** באנר + עצירה בנגיעה (`Bakai2_RobotGuard.ps1`, `NOA_RobotCore.ps1`). רובוט NOA ורובוט AfiFarm לא רצים במקביל. לא מריצים רובוט חי בלי אישור המשתמש.
4. **אימות לפני דחיפה:** `python -m py_compile`, `node --check`, `ParseFile` ו-UTF-8 BOM ל-PowerShell.
5. **עברית:** `שגיא` (לא `סגי`).
6. פירוט תהליכים/רובוטים: חפשו בשם הקובץ ב-`PROJECT_STATE.md`; יומן שינויים: `PARALLEL_SYNC.md`; תקן אפליקציות: `docs/BAKAI2_APP_STANDARD.md`.

## חיסכון בטוקנים/קרדיטים
ראו `.gemini/rules/token-economy.md`.
