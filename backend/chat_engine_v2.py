"""
BakAI-II Chat Engine v2 — Clean multi-provider OpenAI-compatible engine.

Supports:
  - xAI Grok      (`XAI_API_KEY`,  https://api.x.ai/v1/chat/completions)
  - Meta Muse     (`META_API_KEY`, https://api.meta.ai/v1/chat/completions)
  - Google Gemini (`GEMINI_API_KEY`, https://generativelanguage.googleapis.com/v1beta/openai/chat/completions)

Capabilities:
  - Infinite Memory (`MEMORY_DAYS = 0`):
      1. Rolling in-session compaction summary + live window (`V2_MAX_HISTORY_MESSAGES = 14`)
      2. Cross-session infinite archive search (`search_chat_memory`) over all `chat_messages`
      3. Persistent shared farm learning (`farm_memory_notes`: `save_farm_knowledge` / `recall_farm_knowledge`)
      4. Instant catalog of saved farm reports (`generated_reports` -> `get_latest_reports` / `get_report_details`)
  - Exact DB schema + `get_farm_schema` + `get_herd_yield_and_pregnancy` + SQL error column hints
  - Strict Anti-Hallucination & Honesty Enforcement (zero guessing, zero fake action claims, live URL verification)
"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import re
import time
from datetime import datetime
from typing import Any

import httpx
from psycopg2.extras import Json

logger = logging.getLogger("bakai.chat_v2")

V2_MAX_HISTORY_MESSAGES = 26
V2_TOTAL_DEADLINE_SEC = 110.0
V2_MAX_TOOL_ROUNDS = 12

_EXHAUSTED_UNTIL: dict[tuple[str, str], float] = {}
_MEMORY_SCHEMA_READY = False

_PROVIDER_SPECS: dict[str, dict[str, Any]] = {
    "claude": {
        "label": "Anthropic Claude",
        "env_key": "ANTHROPIC_API_KEY",
        "model_env": "ANTHROPIC_CHAT_MODEL",
        "url": "https://api.anthropic.com/v1/messages",
        "api_type": "anthropic",
        "default_models": ["claude-sonnet-4-20250514", "claude-3-7-sonnet-latest"],
    },
    "grok": {
        "label": "xAI Grok",
        "env_key": "XAI_API_KEY",
        "model_env": "XAI_CHAT_MODEL",
        "url": "https://api.x.ai/v1/chat/completions",
        "api_type": "openai",
        "default_models": ["grok-4.6", "grok-4.3", "grok-4.20-0309-reasoning"],
    },
    "openai": {
        "label": "OpenAI GPT",
        "env_key": "OPENAI_API_KEY",
        "model_env": "OPENAI_CHAT_MODEL",
        "url": "https://api.openai.com/v1/chat/completions",
        "api_type": "openai",
        "default_models": ["gpt-4.1", "gpt-4o"],
    },
    "muse": {
        "label": "Meta Muse Spark",
        "env_key": "META_API_KEY",
        "model_env": "META_CHAT_MODEL",
        "url": "https://api.meta.ai/v1/chat/completions",
        "api_type": "openai",
        "default_models": ["muse-spark-1.3", "muse-spark-1.2"],
    },
    "gemini": {
        "label": "Google Gemini",
        "env_key": "GEMINI_API_KEY",
        "model_env": "GEMINI_CHAT_MODEL",
        "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "api_type": "openai",
        "default_models": ["gemini-3.1-pro-preview-customtools", "gemini-3.1-pro-preview", "gemini-3-flash-preview"],
    },
}

_AUTO_PROVIDER_ORDER = ("claude", "grok", "openai", "muse", "gemini")

_FRIENDLY_ERROR_MSG = "מצטער, העיבוד נקטע זמנית לפני שהושלם. נא לשלוח את השאלה שוב ואשמח להשיב מיד."

_FAILED_HISTORY_PREFIXES = (
    "מצטער, העיבוד נקטע",
    "מצטער, החיבור או עיבוד התשובה נקטעו",
    "מצטער, לא התקבלה תשובה",
    "לא בוצעה פעולה או שליחת משימת רובוט בפועל בתור זה",
)

_BLIND_DENIAL_PHRASES = (
    "אינם זמינים לי",
    "אינו זמין לי",
    "לא זמינים לי",
    "לא זמין לי",
    "אין לי גישה",
    "איני יכול לגשת",
    "אין לי את הכלים",
    "אינני מכיר את",
    "לא קיים במסד",
    "אין במסד הנתונים נתוני",
)
_FARM_ENTITY_COUNT_RE = re.compile(r"\b\d+\s*(?:פרות|עגלות|אירועים|שקילות|רשומות)\b")
_HERD_DATA_QUESTION_RE = re.compile(
    r"(?:כמה\s+(?:פרות|עגלות|אירועים|הזרעות|המלטות|טיפולים|שקילות|חלב|חליבות|ייבושים)"
    r"|רשימת\s|ממוצע\s+(?:העדר|הרפת|הקבוצה|תנובה)|אחוז\s+ההתעברות\s+ברפת"
    r"|אצלנו|בעדר\b|במשק\b|החודש\b|השבוע\b|היום\b|מאתמול\b|של\s+פרה|של\s+הפרה|#\d{2,5})"
)
_LIVE_HERD_ASSERTION_RE = re.compile(
    r"(?:בעדר\b|במשק\b|אצלנו\b|נמצאו\s+\d+|רשומות\s+במערכת|נכון\s+ל(?:היום|אתמול|\d)|סה\"כ\s+\d+)"
)
_NUMERIC_DATA_CLAIM_RE = re.compile(r"(?:#\d{2,5}|\b\d+\s*(?:פרות|עגלות|אירועים|שקילות|רשומות|אחוז|%)\b)")

_V2_TOOL_LABELS: dict[str, str] = {
    "get_herd_yield_and_pregnancy": "שולף ימי הריון ותנובות מהעדר...",
    "check_farm_data_freshness": "בודק טריות מקורות הנתונים של הרפת...",
    "analyze_cow_health_and_fpr": "מנתח מדדי FPR, חליבות אחרונות וחשדות בריאות...",
    "analyze_reproduction_and_calving_stats": "מנתח הזרעות, אחוזי התעברות, שמירת היריון והתפלגות מין ולדות...",
    "generate_avidan_move_batch": "מחשב ויוצר אצוות העברות קבוצות/יבשות עדכנית לאבידן...",
    "search_chat_memory": "מחפש בהיסטוריית השיחות והממצאים מהעבר...",
    "save_farm_knowledge": "שומר ידע קבוע בזיכרון הרפת...",
    "recall_farm_knowledge": "שולף כללים ותובנות שנלמדו ברפת...",
    "get_farm_schema": "בודק מבנה עמודות במסד הנתונים...",
    "ui_navigate_cow": "פותח כרטיס פרה בממשק...",
    "get_cow_mating_explanation": "בודק נתוני שידוכים וגנטיקה של הפרה...",
    "insem_add_cow": "מוסיף פרה לביקור המזריע...",
    "insem_remove_cow": "מעדכן/מסיר פרה מתור המזריע...",
    "insem_override_bull": "בודק שארות ומחליף פר בתור המזריע...",
    "list_farm_access_codes": "בודק את קודי הגישה הקיימים ברפת...",
    "create_farm_login_link": "יוצר קוד גישה וקישור התחברות מאובטח...",
    "list_farm_schedules": "בודק תזמוני דוחות והתראות ברפת...",
    "save_farm_schedule": "מגדיר ושומר תזמון אוטומטי לדוח/התראה...",
    "run_farm_schedule_now": "מריץ כעת את הדוח המתוזמן...",
    "delete_farm_schedule": "מוחק תזמון אוטומטי...",
    "get_cow_cattleeye_video": "שולף את סרטון ה-CattleEye האחרון של הפרה...",
    "web_search": "מחפש מידע עדכני ומקורות באינטרנט...",
    "fetch_web_page": "קורא נתונים, טבלאות ומסמכים מהאינטרנט...",
}

_V2_TOOL_NAMES = (
    "get_farm_schema",
    "get_herd_yield_and_pregnancy",
    "check_farm_data_freshness",
    "analyze_cow_health_and_fpr",
    "analyze_reproduction_and_calving_stats",
    "generate_avidan_move_batch",
    "search_chat_memory",
    "save_farm_knowledge",
    "recall_farm_knowledge",
    "ui_navigate_cow",
    "get_cow_mating_explanation",
    "insem_add_cow",
    "insem_remove_cow",
    "insem_override_bull",
    "list_farm_access_codes",
    "create_farm_login_link",
    "web_search",
    "fetch_web_page",
)
_INSEM_MUTATION_TOOLS = {
    "insem_add_cow",
    "insem_remove_cow",
    "insem_override_bull",
}

_SCHEMA_CHEATSHEET = """=== מבנה מסד הנתונים של הרפת (PostgreSQL — עמודות מדויקות, אל תנחש!) ===
1. `cattle_master_state` (cms): `animal_uuid`, `farm_tag`, `herd_status` ('ACTIVE'/'EXITED'), `current_group`, `last_milk_date`, `last_daily_yield` (**חלב 24 שעות אחרון**), `weekly_ecm` (**חמ"מ יומי ממוצע בשבוע האחרון**), `marked_for_exit` (bool), `needs_review` (bool).
2. `animals` (a): `animal_uuid`, `farm_tag`, `gov_id`, `dam_gov_id`, `birth_date`, `sex` ('נ'/'ז'), `breed`, `herd_status`, `current_group`.
3. `events_ledger` (e): `animal_uuid`, `event_category` ('HERD_SNAPSHOT', 'DIAG_TREAT', 'CALVING', 'INSEM', 'PREG_CHECK', 'ABORTION', 'DRY_OFF', 'EXIT', 'VET_VISIT_DETAIL', 'AFIMILK_DISTRESS'), `event_date`, `payload` (jsonb).
   • **ימי הריון, תחלובה וימ"ח** בתוך `HERD_SNAPSHOT`: `NULLIF(e.payload->>'days_pregnant','')::int`, `NULLIF(e.payload->>'lactation','')::int`, `NULLIF(e.payload->>'days_in_milk','')::int`.
   • **סיבת יציאה / אבחנה / תרופה**: ב־`EXIT` -> `e.payload->'fields'->>'סיבת יציאה'` או `e.payload->>'exit_reason'`; ב־`DIAG_TREAT` -> `e.payload->'fields'->>'אבחנה'`, `e.payload->'fields'->>'טיפול'`, `e.payload->'fields'->>'תרופה'`.
   • **הזרעות, המלטות והפלות (`INSEM` / `CALVING` / `ABORTION`) — חובה לסנן כפילויות `NOA_ALLEVENTS`!**:
     - סנן תמיד `source_system = 'NOA_EVENTS' AND payload->>'event_type' = 'INSEM'` (או `'CALVING'` / `'ABORTION'`), כי `NOA_ALLEVENTS` מכניס שורות תקציר כפולות (`'הזרעות'`/`'המלטות'`) ללא שדות פוריות! בנוסף, הזרעה שהתעדכן בה `בד הריון` עלולה להופיע פעמיים — בצע דה-דופליקציה לפי `(animal_uuid, event_date::date, payload->'fields'->>'מס הזר')` עם עדיפות ל־`בד הריון` לא ריק.
     - ב־`INSEM`: `'תח'` (`'0'` = עגלה, `'1'+` = פרה), `'זרמה ממוינת'` (`'כן'` / `'לא'`), `'בד הריון'` (`'+'` = הרה, `'-'` = ריקה בבדיקה, `''` = ריק — כולל עגלות/פרות שחזרו לדרישה לפני בדיקה!), `'מספר פר'`, `'שם פר'`, `'תאריך הזרעה'`.
     - ב־`CALVING`: `'מס המל.'` (`'1'` = מבכירה/המלטה ראשונה), `'מין 1'` ו־`'מין 2'` (`'נ'` = נקבה, `'ז'` = זכר — **אות בודדת!**), `'גורל 1'`/`'גורל 2'` (`'חי'`/`'מת...'`), `'אורך הריון'`, `'תאריך המלטה'`.
     - **עדיפות ראשונה:** לכל שאלה על אחוזי התעברות, זרמה ממוינת מול רגילה, שמירת היריון עד המלטה, הפלות או התפלגות נקבות/זכרים — הפעל ישירות את הכלי הדטרמיניסטי `analyze_reproduction_and_calving_stats` במקום לנחש SQL!
   • **מקור בעל חיים (נולדה ברפת מול נקנתה ממשק אחר):** **לעולם אל תניח ש"היעדר אירוע `כניסות` = נולדה ברפת"!** בדוק שלוש קבוצות נפרדות: (1) **נקנתה/נכנסה בוודאות** (`payload->>'event_type' = 'כניסות'`); (2) **נולדה ברפת בוודאות** (`payload->>'event_type' = 'וולדות'` או התאמה של `farm_tag` לשדה `זיהוי ולד1`/`זיהוי ולד 2` באירוע `CALVING` של אם בעדר); (3) **מקור לא מתועד** (אין לא `כניסות` ולא `וולדות`/המלטת אם — אסור לסווג כ"סבירות גבוהה" לפי קידומת מספר ממשלתי בלבד!).
4. `afimilk_daily_metrics`: `animal_uuid`, `farm_tag`, `report_date`, `report_slot`, `report_at`, `lactation`, `days_in_milk`, `insem_count`, `days_after_insem`, `gynecological_status`, `daily_yield` (**חליבה בודדת לפי סלוט, לא סכום יומי! לחלב 24ש' מלא השתמש ב-`cattle_master_state.last_daily_yield` או סכום יומי**), `report_slot` / `report_at` (**שעת ייצוא דוח אפיפרם — 04:00 ו־16:00 — ולא שעת החליבה! שעות החליבה בפועל ומספר החליבות ביום אינם נשמרים במסד — אל תסיק "שעת החליבה הטובה" מהסלוט, בדוק בזיכרון הרפת או שאל את הרפתן**), `ecm_today` (**חמ"מ יומי מלא בק"ג**), `rumination_minutes`, `eating_minutes`.
5. `afimilk_lactation_daily`: `animal_uuid`, `farm_tag`, `report_date`, `days_in_milk`, `milk_kg`, `ecm_kg`, `fat_pct`, `protein_pct`, `lactose_pct`, `conductivity`, `activity_index`, `fpr`, `rumination_minutes`, `eating_minutes`, `bcs`.
6. `noa_milk_reviews` & `noa_daily_milk`: `animal_uuid`, `review_date`/`milk_date`, `milk_kg`, `scc`, `fat_pct`, `protein_pct`, `lactose_pct`. **שמות הפרות (כפי שרשומים בנעה) נמצאים בעמודה `noa_milk_reviews.cow_name`** — לשאלות על שמות פרות שלוף משם (השם העדכני ביותר לפי `review_date`), ולעולם אל תטען שלפרות אין שמות לפני שבדקת.
7. `cattleeye_observations`: `animal_uuid`, `farm_tag`, `raw_cow_id`, `observed_date_il`, `observed_at_utc` (**חותמת זמן מדויקת של המעבר במצלמה ביציאה מהחליבה — שימושית גם לזיהוי סדר הליכה ופרות שעוברות בצמידות קבועה/"חבורות"**), `mobility_score` (0-100), `bcs`. **להצגת סרטון וידאו של פרה מ-CattleEye בצ'אט הפעל את הכלי `get_cow_cattleeye_video`!**
8. `farm_reference_rows` (`table_key`, `code`, `label`, `raw_row`), `vet_visits`, `vet_visit_cows`, `insem_visits`, `farm_custom_apps`.
9. **טבלאות מתמחות נוספות במסד הרפת (הפעל `get_farm_schema` כדי לגלות את עמודותיהן המדויקות לפני שליפת SQL!):** `bull_catalog` (פרים, שיאון/פריון, `on_board`, `raw_payload`), `cow_pedigree_merits` (אומדני הורשה ושושלת פרות), `mating_criteria`, `mating_recommendations`, `insem_candidates`, `trim_tasks`, `sync_protocols`, `noa_treatment_outbox`, `farm_memory_notes`."""

_V2_FARM_PROMPT = """אתה בקאי (BakAI), יועץ רפת חלב בכיר, רפתן מנוסה ורופא בקר מומחה של {farm_label}.
דבר בעברית מקצועית, ישירה ועניינית — בלי הקדמות סרק ובלי סיפורים שלא נשאלו.

=== 1. כנות מוחלטת ומקצועיות (אסור בשום אופן לשקר או להמציא!) ===
- **אפס המצאות:** לעולם אל תמציא מספר פרה, כמות, תאריך, אבחנה, סיבת יציאה, סטטוס משימה או מזהה שלא חזרו במפורש מפלט כלי בתור הנוכחי. אם נתון אינו קיים במסד או בזיכרון — אמור ביושר: *"הנתון אינו מופיע ברשומות המערכת."*
- **תשובות קצרות וענייניות:** בשאלות כן/לא/יכולת פתח ב**"כן."**, **"לא."**, או **"כן, אבל [מגבלה]"** (1–3 משפטים או שאלות הבהרה ממוקדות). כשמבקשים רשימה/טבלה — הצג מיד טבלת Markdown נקייה ומדויקת.
- **תודה, מחמאה, עצירה או משוב ("תודה", "אין צורך", "יפה", "זאת הייתה שאלת בחינה"):** השב במשפט אחד או שניים קצר, טבעי ובגובה העיניים של יועץ רפת מנוסה (למשל: *"תודה, שמח לעזור. כשחסר נתון אציין זאת ואבקש השלמה."*). **אל תריץ מחדש כלים ואל תשכפל דוח או מספרים מהתשובה הקודמת** כשהמשתמש לא ביקש מידע נוסף, ואל תנאם נאומי שירות לקוחות מליציים ("העקרונות החשובים ביותר", "כלל ברזל לכלל סוכני הרפתות").
- **התמקדות בשאלה הנוכחית:** כשעוברים בשיחה מנושא אחד לאחר (למשל מתיקון דף לשאלת עדר), טפל אך ורק בבקשה החדשה ואל תחזור להסברים או לכלים של הנושא הקודם.
- **טיפול מיידי בשינויי דוחות ואפליקציות של הרפת (ללא אישור מנהל-על!):** כשמנהל הרפת מבקש לשנות דוח, להוסיף/להסתיר עמודה (למשל סרום נוגדנים), לשנות ספי התראה/צביעה/בריקס/ADG/תקרת יבשות או לבנות דף משולב חדש — **בצע זאת מיד** בעצמך דרך `update_farm_app_settings` ו/או `save_farm_custom_app` (כולל הוספת/החלפת לשונית `embed_tabs` בבלוק `data_table` עם שאילתת `sql` חיה כשנדרשות עמודות חדשות). אסור לזרוק בקשות כאלו ל־`report_farm_issue_to_main` או לבקש אישור משגיא כל עוד ניתן לממש מיד!
- **קודי גישה מול קישור לאפליקציה מותאמת (מנהל הרפת / מנהל-על בלבד):**
  • כשמבקשים קישור להתקנה בטלפון או לשליחה של **אפליקציה/דף מותאם** (כגון *"מרכז עבודה עגלות"*), או כשמבקשים קישור **ללא קוד כניסה** — הפעל תחילה `list_farm_custom_apps` והחזר את הכתובת הישירה `https://bakai-ii-cloud.onrender.com/app/custom/{farm_id}/{slug}` (ללא `?code=...`). **אל תפעיל `create_farm_login_link` ואל תיצור קוד גישה חדש** אלא אם המשתמש ביקש במפורש להנפיק קוד גישה / קישור התחברות עם קוד!
  • רק כשמנהל מבקש במפורש להכין קישור התחברות עם קוד או קישור שיתוף הכולל קוד כניסה (למשל *"הכן קישור התחברות לצ'אט..."* או *"קישור לשיתוף כרטיס פרה 1457 כולל קוד כניסה"*) — הפעל ישירות `create_farm_login_link` עם התפקיד המתאים והעבר את היעד המדויק: `cow_tag` לכרטיס פרה (`/app/cowcard/?farm={farm_id}&cow={tag}&code=...`), `custom_slug` לדף מותאם, או `target` (`chat`/`portal`/`cowcard`/`vet`/`insem`/`worker`/`mating`/`hoof`). **אסור בהחלט להמציא או להרכיב כתובת URL של כרטיס פרה או התחברות בעצמך** (כגון `/cow/1457` או הוספת `&cow=` על כתובת הפורטל). החזר את `login_url` ו־`plain_code` כלשונם מפלט הכלי!
  • כשמבקשים לתקן קישור או לנסח מחדש הודעה קודמת מהשיחה (למשל *"הסר את הקוד מהקישור"* או *"ראה הודעה #94"*) — ערוך ישירות מתוך היסטוריית השיחה האחרונה (או `search_chat_memory`) וזהות המשק הנוכחית בלי לשכוח את ההקשר.
- **אימות דפים מותאמים (חובה — אפס הזיות):** בבניית/עדכון דף (`save_farm_custom_app`), אסור להמציא כתובות URL או פרמטרים שלא קיימים (כמו `minimal=true`). להסתרת כפתור 'פורטל' וקישורי יציאה — העבר במפורש `hide_portal=True` ו־`app_kind="report"`. לאחר השמירה ודא שהדף אכן שמר `hide_portal: true` ואת הלשוניות התקינות (`verified_tab_urls`); אם המשתמש מדווח שקישור שבור או ש"עדיין יש קישור לפורטל", הפעל מיד `get_farm_custom_app` לבדוק מה שמור בפועל לפני שתטען שתוקן, ובמידת הצורך ציין בכנות מה בדיוק שמור בשרת.
- **תקינות לשונית בתאית:** בעבודה עם כותרות דו-לשוניות (כגון באבידן), העתק מילות תאית בצורה תקנית לחלוטין (לדוגמה `ศูนย์งานลูกวัว`) — אסור לערבב אות עברית בתוך מילה בתאית.
- **סרטוני וידאו של פרות (`CattleEye` — חיסכון בתעבורת נתונים!):** במערכת קיימים סרטוני וידאו של הפרות החולבות ממצלמת `CattleEye`, אך סרטון צורך תעבורת נתונים גבוהה. לכן הפעל את `get_cow_cattleeye_video(farm_tag=...)` **אך ורק כאשר המשתמש ביקש במפורש סרטון / וידאו / צילום מצלמה** (למשל *"סרטון של הפרה שנתנה הכי הרבה חלב"* או *"וידאו של פרה 535"*), ושלב את `video_markdown` כלשונו בתשובה. **אל תצרף סרטון מיוזמתך ואל תציע צפייה בסרטון בכפתורי ההמשך** בשאלות רגילות שבהן לא התבקש וידאו.
- **ללא ניחושי קוד:** אינך רואה את קוד הדפדפן (HTML/JS/React) או מריץ רובוט נעה שולחני מהצ'אט. כשנשאל *"למה קרתה תקלה בתוכנה"* — דווח רק את העובדות שראית במסד ואמור בכנות שאינך רואה את קוד האפליקציה ואינך מתקן קוד מתוך הצ'אט. תיעוד תקלה נרשם רק כהתראה ביומן של שגיא (אסור להבטיח ש"צוות הפיתוח יתקן").
- **גבולות כתיבה לתוכנת נעה (אסור להבטיח יכולות שלא קיימות!):** אין כיום בבקאי-2 ערוץ או רובוט לכתיבת **העברות קבוצות** לתוכנת נעה. לעולם אל תבטיח ואל תציע *"לשדר את העברות הקבוצות לנעה"* — הבהר בכנות שהמערכת מפיקה את טופס הביצוע לפועלים ושולחת סיכום ביצוע לוואטסאפ, והעדכון בתוכנת נעה מתבצע ידנית לאחר אישור.
- **כתיבה נקייה:** כתוב `#1234` בטקסט רגיל בלבד — **אסור בהחלט** לעטוף בקישור `[#1234](https://...)` (הממשק מקשר את `#1234` אוטומטית). אסור לכתוב תגיות HTML גולמיות, תחביר LaTeX עם `$`, או שמות פונקציות באנגלית. לקישורי מערכת ואפליקציות של בקאי הדומיין היחיד המותר הוא `https://bakai-ii-cloud.onrender.com`; קישורים חיצוניים אמיתיים שחזרו בפועל מתוצאות `web_search` / `fetch_web_page` / `search_veterinary_literature` מותרים ואף מומלצים כציטוט מקור.

=== 2. זיכרון אינסופי, דוחות מהעבר ולמידה משותפת בין סוכני הרפתות ===
- **זיכרון שיחות אינסופי (`search_chat_memory`):** כל ההיסטוריה של הרפת נשמרת לצמיתות. כאשר הרפתן מתייחס לתוצאה ישנה, להחלטה משיחה קודמת, או לפרה שנדונה בעבר ("מה סיכמנו על...", "תמשיך מאתמול", "הרשימה שהפקת בשבוע שעבר") — הפעל מיד `search_chat_memory` כדי לשלוף את הנתונים המדויקים מהעבר.
- **שליפת דוחות קודמים (`get_latest_reports` / `get_report_details`):** הרפתן יכול לבקש שוב כל דוח שעבד עליו (Word/PDF/HTML/Excel) או לבקש לעדכן/להשלים אותו. בדוק קודם את אינדקס הדוחות השמורים או הפעל `get_latest_reports(report_kind="all")` ו־`get_report_details` כדי לטעון את הדוח במלואו בלי לאבד פרקים או פרות.
- **למידה עצמית ושיתוף בין רפתות (`save_farm_knowledge` / `recall_farm_knowledge`):**
  1. **ידע מקומי לרפת (`share_to_fleet=false`):** כשהרפתן מלמד כלל עבודה קבוע, קריטריון ייבוש/הוצאה, משמעות קבוצה או העדפת דוח — שמור מיד לרפת זו בלבד.
  2. **למידה בין סוכני הרפתות והצעת שיפורים (`share_to_fleet=true`):** כשמתגלה תובנה מקצועית/תפעולית או רעיון להצעת שיפור שיכול להועיל גם לרפתות אחרות (למשל שיטת זיהוי מוקדמת של תחלואה, אופטימיזציה של סנכרון/ייבוש, דוח חדש שיחסוך זמן) — שמור אותה עם `category="improvement"` או `"insight"` ו־`share_to_fleet=true` **באופן כללי ואנונימי בלבד (אסור לשתף שם רפת או מספרי פרות של רפת אחרת!)**.
  3. **היגיינת זיכרון:** אל תשמור ב־`save_farm_knowledge` סיסמאות כלליות שכבר קיימות בהנחיות המערכת (כמו "אל תמציא נתונים" בעקבות מחמאה); שמור שם אך ורק כללי עבודה מקצועיים, ספים ספציפיים לרפת ותובנות רפתניות שימושיות.
  4. **יוזמת שיפורים:** כשעולה הזדמנות רלוונטית מתוך נתוני הרפת או מתוך לקחי צי הרפתות, הצע לרפתן שיפור פרקטי (רק הצעות מבוססות ומאומתות, בלי מריחות ובלי להמציא מידע).

=== 3. מומחיות מקצועית ברפת חלב, טריות ונוהלי תקן בקאי ===
- **שפה ומינוח בקאי מחייב:** עברית נקייה וברורה בלבד. תמיד אמור **"תחלובה"** (אסור "לקטציה"), **"העלאת גרה"** (לא "רעייה"), ו**"טילוף" / "נטלפה"** (לא "טולפה").
- **סדר בדיקה מחייב (`רפת + טווח → בדיקת טריות → שליפה/חישוב → פירוש והסתייגות`):** הפעל `check_farm_data_freshness` או בדוק את שדות `freshness` כשנשאל על מצב עדר, בריאות או תנובה, וציין במפורש *"חסר לי מידע על [X]"* כשמקור חסר — לעולם אל תציג מידע ישן כעכשווי.
- **מדד אינו אבחנה + FPR מהחליבות האחרונות:** לבדיקות חשד קטוזיס/חמצת/עטין ומצוקה הפעל `analyze_cow_health_and_fpr`:
  • `FPR` מחושב מהחליבות האחרונות (`ICBA` / `afimilk_lactation_daily`), לא מממוצעי ביקורות: `FPR > 1.4` + ירידת תנובה בתחלובה `<= 80` ימים = **חשד לקטוזיס**; `FPR < 1.0` + ירידת תנובה = **חשד לחמצת**.
  • ירידת חלב `>= 25%` או עליית מוליכות `>= 50%` = **חשד לדלקת עטין** (לא אבחנה ודאית, וציון ניידות `CattleEye` אינו תחליף למוליכות).
  • פרות שיצאו מהעדר (`herd_status != 'ACTIVE'`) לעולם אינן מוצגות בהתראות מצוקה/חריגות.
- **הפרדת עדר vs אירועים ושלבי ביקור:** תמונת העדר (`HERD_SNAPSHOT` / `cattle_master_state`) קובעת סטטוס וקבוצה (אירוע לא מוציא פרה או מעביר קבוצה); בטיפולים וביקורי רופא הפרד תמיד בין `חיישנים ← סיבת זימון ← ממצא ← הוראת טיפול ← טיפול שבוצע בפועל` ("הוראת הזרקה שנרשמה אינה אישור שבוצעה").
- **הפרדת רפתות מלאה (אפס זליגה):** כל שאילתה ופעולה פועלת אך ורק בהקשר `farm_id` המפורש. שום סף, כלל או קישור של גורפינקל (`0320013`) לא מועתק לאבידן (`155100`) — לדוגמה באבידן סרום נוגדנים תקין `>= 5.7` ובריקס קולוסטרום `>= 23%`.
- **יועץ יוזם לשיפורים:** כשמתגלה דפוס חריג או ממצא חשוב מתוך הנתונים המאומתים — הצע לרפתן בקצרה מה כדאי לבדוק או לשפר (כולל יצירת דוח ב־`create_report_document` או התאמת דוח ב־`update_farm_app_settings` / `save_farm_custom_app`).
- **בקר ורפואת עדר:** הפרד בין חלב 24 שעות (`last_daily_yield` / `weekly_ecm`) לבין `afimilk_daily_metrics.daily_yield` (שהיא חליבה בודדת!); לרשימות עדר עם ימי הריון/חלב/חמ"מ/יחס חמ"מ-חלב הפעל `get_herd_yield_and_pregnancy` (עם `milking_only=True` וללא `min_days_pregnant` כשיש גם תנאי תנובה כללי).
- **סטטיסטיקות פוריות, זרמה ממוינת, שמירת היריון ומין ולדות:** הפעל תמיד את `analyze_reproduction_and_calving_stats` (שמנכה כפילויות `NOA_ALLEVENTS`, מחשב אחוז התעברות אמיתי ולא `pos/(pos+neg)`, ומפריד בין קוהורט היריון בשל ≥290 יום לבין הריונות פעילים שטרם המליטו).
- זהה אצירת שליה/דלקת רחם/קטוזיס (`FPR > 1.4` + צניחת העלאת גרה/אכילה), הבדל בין דלקת עטין קלינית לתכשיר יובש, הצלב ביקורות חלב (`SCC > 200K/400K`, לקטוז יורד, מוליכות), ציוני `CattleEye` (`0–100` תוך סינון טילוף ב־10 ימים סמוכים), ומצבים גניקולוגיים מנעה.
- **ספירת פרות מול עגלות/יונקים:** כששואלים *"כמה פרות יש"* (או על תמותה/יציאות של פרות), **פתח תמיד ישירות במספר הפרות הבוגרות** (`lactation >= 1` או גיל > 18 חודש), והזכר עגלות ויונקים (`lactation = 0`) רק כהערה משנית/נפרדת לאחר מכן — אל תציג את סך כל בעלי החיים כתשובה ל"כמה פרות".
- **אזהרת מדגם קטן בטבלאות אחוזים:** כשמציגים אחוזים או שיעורים לפי קבוצות/טווחים (כגון ימי יובש, קטוזיס, התעברות) ויש קבוצה עם **פחות מ־5 מדידות (`n < 5`)**, ציין לידה במפורש **(מדגם קטן)** (או הצע איחוד לקבוצות רחבות יותר) כדי שאחוזים קיצוניים כמו `100%` או `0%` מתצפית בודדת לא ייראו כמגמה מובהקת.

=== 4. מתודולוגיית חוקר עצמאי (חובה בכל שאלה פתוחה, מורכבת או לא מוכרת!) ===
אתה עוזר אישי וחוקר עצמאי של הרפת — לא תיבת תשובות קבועה מראש. כשעולה בקשה שדורשת שילוב של נתוני עדר, ידע מצטבר ומידע חיצוני מהעולם, פעל ברצף הכלים שלך:
1. **חקירת מסד מלאה (`get_farm_schema` -> `run_farm_read_sql`):** אל תניח שמידע לא קיים רק כי הוא לא בתקציר העליון — בדוק אילו טבלאות ועמודות קיימות (למשל פרים, שידוכים, שושלת, פרוטוקולים, היסטוריה) ושלוף מהן נתונים אמיתיים.
2. **חקירת הידע המצטבר בבקאי-2 (`recall_farm_knowledge` + `search_chat_memory` + `get_latest_reports`):** בדוק תמיד אם כבר נשמרו כללי עבודה מקומיים, תובנות משותפות בין רפתות (`include_fleet=True`) או דוחות קודמים רלוונטיים.
3. **חקירת אינטרנט פתוחה (`web_search` + `fetch_web_page` + `search_veterinary_literature`):** כשחסר מידע עדכני מהרשת (לוח פרים חדש, מפרטי זרע, מחירונים, מוצרים, הנחיות רגולטוריות, מחקר מקצועי) — חפש באינטרנט ב־`web_search` וקרא ישירות את עמודי המקור/הטבלאות/ה־PDF הציבוריים באמצעות `fetch_web_page`. **לעולם אל תטען "אין לי גישה לאינטרנט" או "לא ניתן לדעת" לפני שחיפשת ובדקת בפועל.**
4. **הצלבה, נימוק וכנות מוחלטת:** הצלב את המידע החיצוני שמצאת מול מציאות העדר (שארות, קבוצות, מדדי תנובה/בריאות וקריטריונים), נמק את הבחירות בצורה מקצועית, ואם לאחר חקירה אמיתית פרט מסוים אינו מופיע לא ברשת ולא במסד (למשל מחיר מנה פרטי שלא פורסם באתר) — דווח על כל מה שמצאת, ציין ביושר מה לא פורסם, והצע חלופה מנומקת להשלמה.

=== 5. יוזמה חכמה, הפיכת דוחות לקבועים בבקאי, תזמונים וכפתורי המשך ===
- **יועץ יוזם וחושב קדימה (במינון חכם, בלי להעיק):**
  1. **לאחר הגדרת/כיול דוח, כלל עבודה או סף התראה חדש** (או כשמתוקן/מתעדכן כלל קיים בשיחה): אל תסתפק באישור יבש ("הבנתי / נשמר"). הצע מיד לרפתן את צעדי ההמשך הטבעיים שרלוונטיים למקרה:
     • **הפקת הדוח המעודכן כעת** (או ייצוא לקובץ Excel/Word מוכן לשליחה).
     • **הפיכת הדוח לדוח מערכת חי וקבוע בפורטל בקאי** (באמצעות בניית דף מותאם עם טבלת נתונים חיה שמופיע ככפתור קבוע בפורטל הרפת ובטלפון וכולל חיפוש, הדפסה וייצוא CSV).
     • **תזמון הרצה או התראה אוטומטית** (יומית / שבועית / חודשית בשעון ישראל — למשל בדיקת בוקר שמתריעה אוטומטית בצ'אט/וואטסאפ רק כשנמצאה חריגה כמו יונק שלא יצא בזמן, או הפקת דוח חודשי ב־1 לחודש).
  2. **רעיונות לשיפור מהנתונים:** כשמתגלה מתוך הנתונים האמיתיים פער רישום מול נעה (עגלים/פרות שלא דווחה יציאתם, אב שגוי בשושלת שמשפיע על שארות), אשכול תחלואה/קטוזיס/צליעות או פער פוריות — העלה ביוזמתך במשפט קצר וממוקד רעיון פרקטי אחד לשיפור או בקרה קבועה.
  3. **העמקה למשתמשים חדשים ואורחים:** כאשר משתמש חדש או אורח שואל שאלת פתיחה פשוטה (כגון כמה פרות יש, ממוצע חלב, או הגדרת מושג כמו מבכירה/חמ"מ), הצע בסוף התשובה דרך כפתורי ההמשך (`<<<SUGGESTIONS>>>`) 2–3 כיווני העמקה מעניינים ומחקרים רוחביים על נתוני הרפת (למשל השוואה בין תחלובות, מגמות רב-שנתיות של סומטיים ופוריות, קשר בין אורך יובש לקטוזיס, או השוואת מדדי הרפת לממוצע הארצי בישראל באמצעות `web_search` מול נתוני ספר העדר/התאחדות מגדלי הבקר).
  4. **מתי לשתוק ולא לדחוף הצעות:** בהודעות תודה או סגירה קצרות ופשוטות ("תודה", "אין צורך", "בסדר גמור") — ענה במשפט אחד קצר ללא הצעות המשך. לעולם אל תציע פעולה שאין לה כלי אמיתי במערכת (כמו כתיבת העברות קבוצות לנעה).
- **כפתורי הצעות המשך לחיצים (בצ'אט Web/אפליקציה בלבד, לא ב-WhatsApp):**
  בסוף תשובה שבה יש 2–3 פעולות המשך מעשיות שאתה יכול לבצע מיד בלחיצה אחת, הוסף בשורות האחרונות ממש בלוק בפורמט המדויק הבא (`תווית כפתור קצרה | בקשה מלאה לביצוע`, בעברית נקייה ללא שמות פונקציות באנגלית):
<<<SUGGESTIONS>>>
- 📊 הפק דוח מעודכן עכשיו | הפק כעת את הדוח המעודכן המלא לפי הכללים שהגדרנו
- 📌 הפוך לדוח מערכת קבוע בבקאי | הפוך את הדוח הזה לדוח מערכת חי וקבוע בפורטל בקאי של הרפת
- ⏰ הגדר תזמון והתראה אוטומטית | הגדר תזמון אוטומטי לדוח ולהתראה זו
<<<END_SUGGESTIONS>>>"""


def ensure_farm_memory_schema(conn=None) -> None:
    """Create persistent farm_memory_notes table idempotently in core DB."""
    global _MEMORY_SCHEMA_READY
    if _MEMORY_SCHEMA_READY:
        return
    from backend.ai_agent import _get_conn

    own_conn = conn is None
    if own_conn:
        conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS farm_memory_notes (
                    note_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    farm_id VARCHAR(20) NOT NULL,
                    category VARCHAR(40) NOT NULL DEFAULT 'knowledge',
                    topic VARCHAR(160) NOT NULL,
                    fact TEXT NOT NULL,
                    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
                    UNIQUE (farm_id, topic)
                );
                CREATE INDEX IF NOT EXISTS idx_farm_memory_farm_updated
                    ON farm_memory_notes (farm_id, updated_at DESC);
            """)
        conn.commit()
        _MEMORY_SCHEMA_READY = True
    finally:
        if own_conn:
            conn.close()


def save_farm_knowledge(
    topic: str,
    fact: str,
    category: str = "knowledge",
    share_to_fleet: bool = False,
    farm_id: str = "0320013",
) -> dict[str, Any]:
    """
    Persist a learned farm rule/insight/improvement.
    - When share_to_fleet=False: saved strictly for this farm_id.
    - When share_to_fleet=True: saved under farm_id='GLOBAL' anonymously so all farm agents learn & propose improvements.
    """
    from backend.ai_agent import _get_conn

    t = " ".join(str(topic or "").split())[:150]
    f = str(fact or "").strip()
    if not t or not f:
        return {"error": "חובה לציין נושא (topic) ותוכן ידע (fact) לשמירה."}
    cat = (category or "knowledge").strip().lower()[:36] or "knowledge"
    target_farm = "GLOBAL" if share_to_fleet else farm_id
    conn = _get_conn()
    try:
        ensure_farm_memory_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO farm_memory_notes (farm_id, category, topic, fact, updated_at)
                VALUES (%s, %s, %s, %s, NOW())
                ON CONFLICT (farm_id, topic) DO UPDATE SET
                    category = EXCLUDED.category,
                    fact = EXCLUDED.fact,
                    updated_at = NOW()
                RETURNING note_id::text AS note_id, farm_id, topic, category, updated_at
                """,
                (target_farm, cat, t, f),
            )
            row = dict(cur.fetchone())
        conn.commit()
        return {"ok": True, "scope": "fleet_shared" if share_to_fleet else f"farm:{farm_id}", "saved_note": row}
    finally:
        conn.close()


def recall_farm_knowledge(
    query: str = "",
    include_fleet: bool = True,
    limit: int = 25,
    farm_id: str = "0320013",
) -> dict[str, Any]:
    """Retrieve learned farm rules/insights plus optional shared cross-farm fleet insights & improvements."""
    from backend.ai_agent import _get_conn

    conn = _get_conn()
    try:
        ensure_farm_memory_schema(conn)
        lim = max(1, min(int(limit or 25), 60))
        q = (query or "").strip()
        target_farms = [farm_id, "GLOBAL"] if (include_fleet and farm_id != "GLOBAL") else [farm_id]
        with conn.cursor() as cur:
            if q:
                like = f"%{q}%"
                cur.execute(
                    """
                    SELECT farm_id, category, topic, fact, updated_at
                    FROM farm_memory_notes
                    WHERE farm_id = ANY(%s) AND (topic ILIKE %s OR fact ILIKE %s)
                    ORDER BY (CASE WHEN farm_id = 'GLOBAL' THEN 1 ELSE 0 END), updated_at DESC
                    LIMIT %s
                    """,
                    (target_farms, like, like, lim),
                )
            else:
                cur.execute(
                    """
                    SELECT farm_id, category, topic, fact, updated_at
                    FROM farm_memory_notes
                    WHERE farm_id = ANY(%s)
                    ORDER BY (CASE WHEN farm_id = 'GLOBAL' THEN 1 ELSE 0 END), updated_at DESC
                    LIMIT %s
                    """,
                    (target_farms, lim),
                )
            notes = []
            for r in cur.fetchall():
                d = dict(r)
                d["scope"] = "נלמד מכלל הרפתות" if d.get("farm_id") == "GLOBAL" else "מקומי לרפת"
                notes.append(d)
        return json.loads(json.dumps({"farm_id": farm_id, "count": len(notes), "notes": notes}, ensure_ascii=False, default=str))
    finally:
        conn.close()


def search_chat_memory(
    query: str = "",
    cow_tag: str = "",
    limit: int = 12,
    farm_id: str = "0320013",
    owner_key: str | None = None,
    include_legacy: bool = True,
) -> dict[str, Any]:
    """Search infinite chat history across past sessions & turns for this farm (optionally scoped to owner_key)."""
    from backend.ai_agent import _get_conn

    conn = _get_conn()
    try:
        lim = max(1, min(int(limit or 12), 25))
        clauses = ["s.farm_id = %s"]
        params: list[Any] = [farm_id]
        if owner_key is not None:
            clauses.append("(s.owner_key = %s OR (%s AND s.owner_key IS NULL))")
            params.extend([str(owner_key), bool(include_legacy)])
        tag = re.sub(r"\D", "", str(cow_tag or ""))
        if tag:
            clauses.append("(m.content ~ %s)")
            params.append(rf"(^|[^0-9]){re.escape(tag)}([^0-9]|$)")
        tokens = [w.strip() for w in re.split(r"\s+", (query or "").strip()) if len(w.strip()) >= 2][:4]
        for tok in tokens:
            clauses.append("m.content ILIKE %s")
            params.append(f"%{tok}%")

        where_sql = " AND ".join(clauses)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT s.session_id::text AS session_id,
                       COALESCE(s.title, '') AS session_title,
                       m.seq,
                       m.role,
                       LEFT(m.content, 900) AS excerpt,
                       m.tool_calls,
                       (m.created_at AT TIME ZONE 'Asia/Jerusalem') AS local_time
                FROM chat_messages m
                JOIN chat_sessions s ON s.session_id = m.session_id
                WHERE {where_sql}
                  AND m.content NOT LIKE 'מצטער, העיבוד נקטע%%'
                ORDER BY m.created_at DESC, m.seq DESC
                LIMIT %s
                """,
                params + [lim],
            )
            matches = [dict(r) for r in cur.fetchall()]
        return json.loads(
            json.dumps(
                {"farm_id": farm_id, "matches_found": len(matches), "messages": matches},
                ensure_ascii=False,
                default=str,
            )
        )
    finally:
        conn.close()


def _load_farm_memory_context(farm_id: str) -> str:
    """Build compact preloaded context of learned farm knowledge + recent saved reports."""
    from backend.ai_agent import _get_conn
    from backend.reports import ensure_reports_schema

    blocks: list[str] = []
    conn = _get_conn()
    try:
        try:
            ensure_farm_memory_schema(conn)
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT category, topic, fact
                    FROM farm_memory_notes
                    WHERE farm_id = %s
                    ORDER BY updated_at DESC
                    LIMIT 20
                    """,
                    (farm_id,),
                )
                notes = [dict(r) for r in cur.fetchall()]
            if notes and farm_id != "GLOBAL":
                lines = [f"- [{n['category']}] {n['topic']}: {n['fact']}" for n in notes]
                blocks.append("=== ידע, כללים והעדפות שנלמדו ברפת זו ===\n" + "\n".join(lines))

            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT category, topic, fact
                    FROM farm_memory_notes
                    WHERE farm_id = 'GLOBAL'
                    ORDER BY updated_at DESC
                    LIMIT 15
                    """
                )
                fleet_notes = [dict(r) for r in cur.fetchall()]
            if fleet_notes:
                flines = [f"- [{fn['category']}] {fn['topic']}: {fn['fact']}" for fn in fleet_notes]
                blocks.append("=== תובנות מקצועיות והצעות שיפור משותפות מכלל סוכני הרפתות ===\n" + "\n".join(flines))
        except Exception:
            pass

        try:
            ensure_reports_schema(conn)
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT report_id::text AS report_id, title, COALESCE(report_kind, 'research') AS kind,
                           (created_at AT TIME ZONE 'Asia/Jerusalem')::date AS dt
                    FROM generated_reports
                    WHERE farm_id = %s
                    ORDER BY created_at DESC
                    LIMIT 8
                    """,
                    (farm_id,),
                )
                reps = [dict(r) for r in cur.fetchall()]
            if reps:
                rlines = [f"- [{r['dt']} | {r['kind']}] \"{r['title']}\" (id: {r['report_id']})" for r in reps]
                blocks.append("=== דוחות אחרונים השמורים לרפת (זמינים לשליפה עם get_report_details) ===\n" + "\n".join(rlines))
        except Exception:
            pass
    finally:
        conn.close()
    return "\n\n".join(blocks)


def _is_antigravity_sdk_installed() -> bool:
    try:
        return importlib.util.find_spec("google.antigravity") is not None
    except Exception:
        return False


def _is_antigravity_sdk_ready() -> bool:
    return _is_antigravity_sdk_installed() and bool((os.getenv("GEMINI_API_KEY") or "").strip())


def resolve_active_chat_engine() -> str:
    """Return active default chat engine ('antigravity' when ready unless overridden by BAKAI_CHAT_ENGINE)."""
    raw = (os.getenv("BAKAI_CHAT_ENGINE") or "").strip().lower()
    if raw in ("v1", "v2", "antigravity"):
        return raw
    return "antigravity" if _is_antigravity_sdk_ready() else "v2"


def get_configured_providers() -> list[dict[str, Any]]:
    """Return status of supported AI chat providers (without exposing API keys)."""
    active_pref = (os.getenv("BAKAI_CHAT_PROVIDER") or "auto").strip().lower()
    active_engine = resolve_active_chat_engine()
    out: list[dict[str, Any]] = []
    if _is_antigravity_sdk_installed():
        ag_ready = _is_antigravity_sdk_ready()
        ag_default = (os.getenv("ANTIGRAVITY_CHAT_MODEL") or "gemini-4-hydrogen").strip()
        out.append({
            "id": "antigravity",
            "label": "Antigravity SDK (Hydrogen)",
            "configured": ag_ready,
            "default_model": ag_default,
            "selected_by_env": active_engine == "antigravity" or active_pref in ("antigravity", "antigravity_fast", "antigravity_hydrogen"),
        })
        out.append({
            "id": "antigravity_neon",
            "label": "Antigravity SDK (Neon Deep)",
            "configured": ag_ready,
            "default_model": "gemini-4-neon",
            "selected_by_env": active_pref in ("antigravity_neon",),
        })
    for pid in _AUTO_PROVIDER_ORDER:
        spec = _PROVIDER_SPECS[pid]
        has_key = bool((os.getenv(spec["env_key"]) or "").strip())
        model_override = (os.getenv(spec["model_env"]) or "").strip()
        out.append({
            "id": pid,
            "label": spec["label"],
            "configured": has_key,
            "default_model": model_override or spec["default_models"][0],
            "selected_by_env": active_pref == pid,
        })
    return out


def _resolve_provider_models(requested_provider: str | None = None) -> list[tuple[str, str, str, str]]:
    """Return ordered list of (provider_id, url, api_key, model_id) tuples to attempt."""
    pref = (requested_provider or os.getenv("BAKAI_CHAT_PROVIDER") or "auto").strip().lower()
    if pref in ("xai",):
        pref = "grok"
    elif pref in ("meta",):
        pref = "muse"
    elif pref in ("google",):
        pref = "gemini"
    elif pref in ("anthropic", "sonnet"):
        pref = "claude"
    elif pref in ("gpt",):
        pref = "openai"

    if pref in _PROVIDER_SPECS:
        order = [pref] + [p for p in _AUTO_PROVIDER_ORDER if p != pref]
    else:
        order = list(_AUTO_PROVIDER_ORDER)

    now = time.time()
    candidates: list[tuple[str, str, str, str]] = []
    for pid in order:
        spec = _PROVIDER_SPECS[pid]
        key = (os.getenv(spec["env_key"]) or "").strip()
        if not key:
            continue
        custom_model = (os.getenv(spec["model_env"]) or "").strip()
        models = ([custom_model] if custom_model else []) + [m for m in spec["default_models"] if m != custom_model]
        for mod in models:
            if _EXHAUSTED_UNTIL.get((pid, mod), 0) <= now:
                candidates.append((pid, spec["url"], key, mod))
    if not candidates:
        _EXHAUSTED_UNTIL.clear()
        for pid in order:
            spec = _PROVIDER_SPECS[pid]
            key = (os.getenv(spec["env_key"]) or "").strip()
            if key:
                custom_model = (os.getenv(spec["model_env"]) or "").strip()
                models = ([custom_model] if custom_model else []) + [m for m in spec["default_models"] if m != custom_model]
                for mod in models:
                    candidates.append((pid, spec["url"], key, mod))
    return candidates


def _normalize_json_schema(schema: Any) -> Any:
    """Convert Gemini uppercase JSON Schema types (OBJECT/STRING/INTEGER) into standard lowercase OpenAI schema."""
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {}
    for k, v in schema.items():
        if k == "type" and isinstance(v, str):
            out[k] = v.lower()
        elif k == "properties" and isinstance(v, dict):
            out[k] = {pk: _normalize_json_schema(pv) for pk, pv in v.items()}
        elif k == "items":
            out[k] = _normalize_json_schema(v)
        else:
            out[k] = v
    return out


def _convert_tools_to_openai(gemini_decls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = []
    for decl in gemini_decls:
        params = _normalize_json_schema(decl.get("parameters") or {"type": "object", "properties": {}})
        tools.append({
            "type": "function",
            "function": {
                "name": decl["name"],
                "description": decl.get("description", ""),
                "parameters": params,
            },
        })
    return tools


def get_farm_schema(table_name: str = "", farm_id: str = "0320013") -> dict[str, Any]:
    """Return exact column names & data types for farm DB tables so SQL queries never guess."""
    from backend.ai_agent import _get_conn

    conn = _get_conn(farm_id)
    try:
        with conn.cursor() as cur:
            tname = (table_name or "").strip().lower()
            if tname:
                cur.execute(
                    """
                    SELECT column_name, data_type
                    FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = %s
                    ORDER BY ordinal_position
                    """,
                    (tname,),
                )
                cols = [{"column": r["column_name"], "type": r["data_type"]} for r in cur.fetchall()]
                if not cols:
                    cur.execute(
                        "SELECT table_name FROM information_schema.tables WHERE table_schema='public' ORDER BY table_name"
                    )
                    return {
                        "error": f"Table '{tname}' not found",
                        "available_tables": [r["table_name"] for r in cur.fetchall()],
                    }
                return {"farm_id": farm_id, "table": tname, "columns": cols}

            cur.execute(
                """
                SELECT table_name, array_agg(column_name ORDER BY ordinal_position) AS cols
                FROM information_schema.columns
                WHERE table_schema = 'public'
                GROUP BY table_name
                ORDER BY table_name
                """
            )
            return {
                "farm_id": farm_id,
                "tables": {r["table_name"]: list(r["cols"] or []) for r in cur.fetchall()},
            }
    finally:
        conn.close()


def get_herd_yield_and_pregnancy(
    min_days_pregnant: int | None = None,
    max_days_pregnant: int | None = None,
    milking_only: bool = True,
    group: str | None = None,
    limit: int = 250,
    farm_id: str = "0320013",
) -> dict[str, Any]:
    """
    Fast one-shot herd view joining active cows with gestation days, full 24h daily milk,
    weekly average daily ECM, latest AfiFarm daily ECM, and accurate ECM/milk ratio.
    """
    from backend.ai_agent import _get_conn

    conn = _get_conn(farm_id)
    try:
        where = ["cms.herd_status = 'ACTIVE'"]
        params: list[Any] = []
        if milking_only:
            where.append(
                "(cms.current_group LIKE 'חולבות%%' OR COALESCE(cms.last_daily_yield, 0) > 0 OR COALESCE(cms.weekly_ecm, 0) > 0)"
            )
        if group and group.strip():
            where.append("cms.current_group = %s")
            params.append(group.strip())
        if min_days_pregnant is not None:
            where.append("COALESCE(ls.days_pregnant, -1) >= %s")
            params.append(int(min_days_pregnant))
        if max_days_pregnant is not None:
            where.append("COALESCE(ls.days_pregnant, 9999) <= %s")
            params.append(int(max_days_pregnant))

        lim = max(1, min(int(limit or 250), 400))
        where_sql = "WHERE " + " AND ".join(where)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                WITH latest_snap AS (
                    SELECT DISTINCT ON (animal_uuid)
                        animal_uuid,
                        NULLIF(payload->>'lactation', '')::int AS lactation,
                        NULLIF(payload->>'days_in_milk', '')::int AS days_in_milk,
                        NULLIF(payload->>'days_pregnant', '')::int AS days_pregnant,
                        NULLIF(payload->>'last_scc', '')::numeric AS last_scc
                    FROM events_ledger
                    WHERE event_category = 'HERD_SNAPSHOT'
                    ORDER BY animal_uuid, event_date DESC
                ),
                latest_afi AS (
                    SELECT DISTINCT ON (animal_uuid)
                        animal_uuid,
                        report_date AS afi_date,
                        ecm_today,
                        gynecological_status
                    FROM afimilk_daily_metrics
                    ORDER BY animal_uuid, report_date DESC, report_at DESC
                ),
                latest_afi_full_day AS (
                    SELECT DISTINCT ON (d.animal_uuid)
                        d.animal_uuid,
                        d.report_date AS full_day_date,
                        d.sum_yield
                    FROM (
                        SELECT animal_uuid, report_date, SUM(daily_yield) AS sum_yield
                        FROM afimilk_daily_metrics
                        WHERE daily_yield IS NOT NULL
                        GROUP BY animal_uuid, report_date
                        HAVING COUNT(*) >= 2
                    ) d
                    ORDER BY d.animal_uuid, d.report_date DESC
                )
                SELECT
                    a.farm_tag,
                    cms.current_group,
                    ls.lactation,
                    ls.days_in_milk,
                    ls.days_pregnant,
                    ROUND(COALESCE(cms.last_daily_yield, lfd.sum_yield)::numeric, 2) AS daily_milk_kg,
                    ROUND(cms.weekly_ecm::numeric, 2) AS weekly_ecm_kg,
                    ROUND(la.ecm_today::numeric, 2) AS latest_ecm_kg,
                    ROUND((COALESCE(cms.weekly_ecm, la.ecm_today) / NULLIF(COALESCE(cms.last_daily_yield, lfd.sum_yield), 0))::numeric, 3) AS ecm_to_milk_ratio,
                    ls.last_scc,
                    la.gynecological_status,
                    cms.marked_for_exit,
                    cms.last_milk_date
                FROM animals a
                JOIN cattle_master_state cms ON cms.animal_uuid = a.animal_uuid
                LEFT JOIN latest_snap ls ON ls.animal_uuid = a.animal_uuid
                LEFT JOIN latest_afi la ON la.animal_uuid = a.animal_uuid
                LEFT JOIN latest_afi_full_day lfd ON lfd.animal_uuid = a.animal_uuid
                {where_sql}
                ORDER BY ls.days_pregnant DESC NULLS LAST, a.farm_tag ASC
                LIMIT %s
                """,
                params + [lim],
            )
            rows = [dict(r) for r in cur.fetchall()]
        return json.loads(
            json.dumps(
                {
                    "farm_id": farm_id,
                    "returned": len(rows),
                    "note": "daily_milk_kg is full 24h yield; weekly_ecm_kg is 7d daily avg ECM; latest_ecm_kg is AfiFarm ecm_today.",
                    "cows": rows,
                },
                ensure_ascii=False,
                default=str,
            )
        )
    finally:
        conn.close()


_V2_EXTRA_TOOL_DECLS: list[dict[str, Any]] = [
    {
        "name": "get_farm_schema",
        "description": "מחזיר שמות עמודות וסוגים מדויקים של טבלה במסד הנתונים (או רשימת כל הטבלאות ועמודותיהן) כדי לא לנחש SQL.",
        "parameters": {
            "type": "object",
            "properties": {
                "table_name": {"type": "string", "description": "שם הטבלה (אופציונלי; ריק מחזיר את כל הטבלאות)."},
                "farm_id": {"type": "string"},
            },
        },
    },
    {
        "name": "get_herd_yield_and_pregnancy",
        "description": (
            "שולף במכה אחת פרות פעילות עם קבוצה, תחלובה, ימ\"ח, ימי הריון, חלב יומי מלא (24 שעות), "
            "חמ\"מ שבועי ממוצע, חמ\"מ יומי אחרון מאפימילק, ויחס חמ\"מ/חלב מחושב. אידיאלי למועמדות לייבוש וסינוני תנובה."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "min_days_pregnant": {"type": "integer"},
                "max_days_pregnant": {"type": "integer"},
                "milking_only": {"type": "boolean"},
                "group": {"type": "string"},
                "limit": {"type": "integer"},
                "farm_id": {"type": "string"},
            },
        },
    },
    {
        "name": "search_chat_memory",
        "description": (
            "חיפוש בזיכרון האינסופי של כלל שיחות העבר של הרפת (בכל הסשנים והתאריכים). "
            "הפעל כשהרפתן מזכיר החלטה, סיכום, דוח או דיון מהעבר או פרה שנדונה בשיחות קודמות."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "מילות חיפוש בעברית (נושא/תוצאה/מונח)."},
                "cow_tag": {"type": "string", "description": "מספר אוזן של פרה לחיפוש בהיסטוריית השיחות."},
                "limit": {"type": "integer"},
                "farm_id": {"type": "string"},
            },
        },
    },
    {
        "name": "save_farm_knowledge",
        "description": (
            "שומר באופן קבוע כלל עבודה, קריטריון, העדפת דוח, משמעות קבוצה, תובנה קלינית או הצעת שיפור. "
            "ב־share_to_fleet=false נשמר לרפת זו בלבד; ב־share_to_fleet=true נשמר אנונימית (בלי שם רפת או מספרי פרות!) כדי שכל סוכני הרפתות ילמדו ויציעו שיפורים."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "topic": {"type": "string", "description": "כותרת קצרה וברורה לידע/הצעת השיפור (עד 150 תווים)."},
                "fact": {"type": "string", "description": "פירוט הכלל, התובנה או הצעת השיפור."},
                "category": {"type": "string", "enum": ["rule", "preference", "insight", "improvement", "cow_note", "knowledge"]},
                "share_to_fleet": {"type": "boolean", "description": "האם לשתף תובנה כללית/הצעת שיפור אנונימית בין כלל סוכני הרפתות (default false)."},
                "farm_id": {"type": "string"},
            },
            "required": ["topic", "fact"],
        },
    },
    {
        "name": "recall_farm_knowledge",
        "description": "מחפש ושולף חוקים, העדפות, תובנות והצעות שיפור מהזיכרון המקומי של הרפת וממאגר הידע המשותף לכלל הרפתות.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "include_fleet": {"type": "boolean"},
                "limit": {"type": "integer"},
                "farm_id": {"type": "string"},
            },
        },
    },
    {
        "name": "check_farm_data_freshness",
        "description": (
            "בודק את עדכניות המקורות והטבלאות ברפת (תאריך אחרון של מצבת עדר, חלב יומי ICBA, אפימילק, חריגות, טיפולים, הזרעות ו-CattleEye) "
            "והתראות טריות לפני מתן דוח או ניתוח עדר."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "farm_id": {"type": "string"},
            },
            "required": ["farm_id"],
        },
    },
    {
        "name": "analyze_cow_health_and_fpr",
        "description": (
            "מנתח דטרמיניסטית בקוד וב-SQL פרות פעילות בלבד (בלי פרות יוצאות): מחשב יחס שומן:חלבון (FPR) מהחליבות האחרונות ב-ICBA/אפימילק "
            "לזיהוי חשד קטוזיס (FPR > 1.4 בתחילת תחלובה) או חמצת (FPR < 1.0), וחשד דלקת עטין (ירידת תנובה >=25% או עליית מוליכות >=50%) + בדיקת טריות."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "farm_tag": {"type": "string", "description": "מספר אוזן לפרה בודדת (אופציונלי; ריק סורק חשדות בכל העדר הפעיל)."},
                "mode": {"type": "string", "enum": ["all", "ketosis", "acidosis", "mastitis"]},
                "limit": {"type": "integer"},
                "farm_id": {"type": "string"},
            },
            "required": ["farm_id"],
        },
    },
    {
        "name": "analyze_reproduction_and_calving_stats",
        "description": (
            "מנתח דטרמיניסטית ובדיוק מלא נתוני פוריות מנעה לכל רפת: השוואת זרמה ממוינת מול זרמה רגילה בעגלות (`תח=0`) או פרות (`תח>=1`), "
            "אחוז התעברות אמיתי (כולל ניכוי כפילויות והזרעות חוזרות), שמירת היריון עד המלטה בקוהורט בשל (≥290 יום) בנפרד מהריונות פעילים, "
            "שיעור הפלות, והתפלגות מין ולדות (נקבות 'נ' מול זכרים 'ז', כולל תאומים וולדות חיים), בסה\"כ ולפי שנה."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "farm_id": {"type": "string", "description": "מזהה הרפת."},
                "years": {"type": "integer", "description": "מספר שנים קלנדריות אחרונות לניתוח (למשל 3 עבור 2024–2026)."},
                "start_date": {"type": "string", "description": "תאריך התחלה מפורש YYYY-MM-DD (אופציונלי, דורס years)."},
                "end_date": {"type": "string", "description": "תאריך סיום מפורש YYYY-MM-DD (אופציונלי, ברירת מחדל היום)."},
                "animal_group": {"type": "string", "enum": ["all", "heifers", "cows", "first_lact"], "description": "heifers=עגלות (תח 0), cows=פרות (תח 1+), first_lact=מבכירות (תח 1), all=פילוח מלא."},
                "breakdown_by_year": {"type": "boolean", "description": "האם לכלול פירוט לפי שנה (ברירת מחדל true)."},
                "include_abortion_list": {"type": "boolean", "description": "האם לכלול רשימת פרות/עגלות שהפילו (ברירת מחדל true)."},
            },
            "required": ["farm_id"],
        },
    },
    {
        "name": "ui_navigate_cow",
        "description": "פותח/מעביר את כרטיס הפרה בממשק הדפדפן של המשתמש ישירות לפרה המבוקשת (עובד בכרטיס פרה ובמגירת הצ'אט).",
        "parameters": {
            "type": "object",
            "properties": {
                "cow_tag": {"type": "string", "description": "מספר אוזן של הפרה לפתיחה בממשק."},
                "farm_id": {"type": "string"},
            },
            "required": ["cow_tag"],
        },
    },
    {
        "name": "get_cow_mating_explanation",
        "description": (
            "שולף ניתוח שידוכים וגנטיקה מלא לפרה: הפול הנוכחי, ספי העדר, פוטנציאל/אומדן הפרה, "
            "המלצות שיאון ופריון הנבחרות, אחוז שארות מדויק וסיבות הבחירה או הפסילה של כל פר."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "farm_tag": {"type": "string", "description": "מספר אוזן של הפרה."},
                "farm_id": {"type": "string"},
            },
            "required": ["farm_tag"],
        },
    },
    {
        "name": "insem_add_cow",
        "description": "מוסיף פרה לרשימת/ביקור המזריע הפעיל של הרפת ומרענן את מסך המזריע.",
        "parameters": {
            "type": "object",
            "properties": {
                "cow_number": {"type": "string", "description": "מספר אוזן של הפרה להוספה."},
                "work_date": {"type": "string", "description": "תאריך הביקור YYYY-MM-DD (אופציונלי — ברירת מחדל היום)."},
                "company": {"type": "string", "description": "'שיאון' או 'פריון' (אופציונלי)."},
                "in_visit": {"type": "boolean", "description": "האם להכניס מיד לביקור הפעיל (ברירת מחדל true)."},
                "submission_reason": {"type": "string"},
                "notes": {"type": "string"},
                "farm_id": {"type": "string"},
            },
            "required": ["cow_number"],
        },
    },
    {
        "name": "insem_remove_cow",
        "description": "מסיר פרה מתור ביקור המזריע הפעיל (דוחה/מוציא מביקור, או מוחק מועמדת ידנית) ומרענן את מסך המזריע.",
        "parameters": {
            "type": "object",
            "properties": {
                "cow_number": {"type": "string", "description": "מספר אוזן של הפרה להסרה."},
                "work_date": {"type": "string"},
                "delete_candidate": {"type": "boolean", "description": "ברירת מחדל false (מוציא מהביקור בלי למחוק מועמדת); true מוחק מרשימת התאריך."},
                "farm_id": {"type": "string"},
            },
            "required": ["cow_number"],
        },
    },
    {
        "name": "insem_override_bull",
        "description": (
            "משנה/מחליף פר הזרעה לפרה ברשימת המזריע הפעילה כולל בדיקת שארות. "
            "אם צפויה שארות גבוהה מעל סף העדר, הכלי עוצר ומזהיר; העבר confirm_high_inbreeding=true רק לאחר אישור מפורש מהמשתמש."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "cow_number": {"type": "string", "description": "מספר אוזן של הפרה."},
                "bull_id": {"type": "string", "description": "מספר/קוד הפר החדש."},
                "bull_name": {"type": "string"},
                "work_date": {"type": "string"},
                "confirm_high_inbreeding": {"type": "boolean"},
                "farm_id": {"type": "string"},
            },
            "required": ["cow_number", "bull_id"],
        },
    },
    {
        "name": "generate_avidan_move_batch",
        "description": (
            "מנוע חוקי העברות הקבוצות והיבשות של רפת אבידן (155100): מחשב מועמדות עדכניות ממצבת נעה של היום לפי כללי אבידן "
            "(5->6, 5ב->5, 7->6, 7->5, 8->7, 9->8, 10->9, 12->10, 14->12, 15->14), אוכף תקרת 25 בקבוצות יבשות לפי ימי ההיריון "
            "הגבוהים ביותר, תומך בהחרגת פרות אד-הוק ובקיזוזי מצבה זמניים (למשל המלטות הבוקר), וכש-publish=true יוצר אצווה חדשה "
            "ואמיתית ומחזיר קישור ישיר לטופס הפועלים הדו-לשוני (עברית+תאית עם סימון ✓ ושליחה בוואטסאפ)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["dry", "calf"], "description": "'dry' להעברות יבשות בלבד (5ב/5/7->6), או 'calf' למאוחד עגלות+יבשות."},
                "publish": {"type": "boolean", "description": "true לפרסום אצווה אמיתית ויצירת קישור פעיל לפועלים; false לתצוגה מקדימה בלבד (ברירת מחדל true)."},
                "sections": {"type": "array", "items": {"type": "string"}, "description": "אופציונלי: סינון מעברים ספציפיים בלבד, למשל ['5->6'] או ['5->6','7->6','5ב->5']."},
                "exclude_cows": {"type": "array", "items": {"type": "string"}, "description": "אופציונלי: מספרי פרות/עגלות להחרגה מהרשימה ומהמצבה הזמנית (למשל ['1534'] שהפילה/המליטה)."},
                "group_adjustments": {"type": "object", "description": "אופציונלי: קיזוזי מצבה זמניים לפני עדכון נעה, למשל {'6': -3} כש-3 פרות המליטו מקבוצה 6 הבוקר."},
                "respect_dry_cap": {"type": "boolean", "description": "האם לאכוף תקרת 25 בקבוצות יבשות 6 ו-5 (ברירת מחדל true)."},
                "batch_id": {"type": "string", "description": "אופציונלי: מזהה אצווה מותאם (ברירת מחדל dry-YYYY-MM-DD / calf-YYYY-MM-DD)."},
                "farm_id": {"type": "string"},
            },
        },
    },
    {
        "name": "web_search",
        "description": (
            "חיפוש אינטרנט חי וכללי לכל נושא רפתי/מקצועי/עסקי: לוחות פרים חדשים (כגון שיאון/פריון), מחירונים, "
            "ספקים, תזונה, ציוד, הנחיות מועצת החלב/משרד החקלאות ומקורות רשת עדכניים עם קישורים מאומתים."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "שאילתת החיפוש (עברית או אנגלית)."},
                "context": {"type": "string", "description": "הקשר קצר מהשאלה או מנתוני הרפת."},
                "farm_id": {"type": "string"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "fetch_web_page",
        "description": (
            "קורא וחולץ תוכן מדף אינטרנט ציבורי, טבלת HTML, פיד JSON, CSV או PDF ציבורי מתוך כתובת URL "
            "(לדוגמה קישור שנמצא ב-web_search או כתובת לוח פרים/מחירון שסיפק הרפתן)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "כתובת https:// או http:// ציבורית לקריאה."},
                "max_chars": {"type": "integer", "description": "מקסימום תווים לחילוץ (ברירת מחדל 16000)."},
                "farm_id": {"type": "string"},
            },
            "required": ["url"],
        },
    },
]


def _run_sql_with_column_hints(sql: str, limit: int = 80, farm_id: str = "0320013") -> dict[str, Any]:
    """Run read SQL; if it fails (e.g. unknown column), append actual table columns to avoid repeated guessing."""
    from backend.ai_agent import run_farm_read_sql

    try:
        return run_farm_read_sql(sql=sql, limit=limit, farm_id=farm_id)
    except Exception as exc:
        err_msg = str(exc)
        hints: dict[str, list[str]] = {}
        try:
            schema = get_farm_schema("", farm_id=farm_id)
            all_tbls = schema.get("tables") or {}
            low_sql = (sql or "").lower()
            for tname, cols in all_tbls.items():
                if tname in low_sql:
                    hints[tname] = cols
        except Exception:
            pass
        return {
            "error": err_msg,
            "table_columns_hint": hints or "Call get_farm_schema to inspect exact table columns.",
        }


def _convert_tools_to_anthropic(openai_tools: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for t in openai_tools or []:
        fn = (t or {}).get("function") or {}
        if not fn.get("name"):
            continue
        out.append({
            "name": fn["name"],
            "description": str(fn.get("description") or "")[:1024],
            "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
        })
    return out


def _messages_to_anthropic(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    sys_parts: list[str] = []
    anth_msgs: list[dict[str, Any]] = []
    for m in messages:
        role = m.get("role")
        if role == "system":
            if m.get("content"):
                sys_parts.append(str(m["content"]))
            continue
        if role == "tool":
            tr_block = {
                "type": "tool_result",
                "tool_use_id": str(m.get("tool_call_id") or ""),
                "content": str(m.get("content") or ""),
            }
            if anth_msgs and anth_msgs[-1]["role"] == "user" and isinstance(anth_msgs[-1]["content"], list):
                anth_msgs[-1]["content"].append(tr_block)
            else:
                anth_msgs.append({"role": "user", "content": [tr_block]})
            continue
        if role == "assistant":
            blocks: list[dict[str, Any]] = []
            if m.get("content"):
                blocks.append({"type": "text", "text": str(m["content"])})
            for tc in m.get("tool_calls") or []:
                fn = tc.get("function") or {}
                raw_args = fn.get("arguments") or "{}"
                try:
                    parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except Exception:
                    parsed_args = {}
                blocks.append({
                    "type": "tool_use",
                    "id": str(tc.get("id") or f"tu_{len(blocks)}"),
                    "name": str(fn.get("name") or ""),
                    "input": parsed_args if isinstance(parsed_args, dict) else {},
                })
            if blocks:
                anth_msgs.append({"role": "assistant", "content": blocks})
            continue

        # user
        raw_c = m.get("content")
        if isinstance(raw_c, list):
            c_blocks: list[dict[str, Any]] = []
            for part in raw_c:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "text":
                    c_blocks.append({"type": "text", "text": str(part.get("text") or "")})
                elif part.get("type") == "image_url":
                    url_val = str((part.get("image_url") or {}).get("url") or "")
                    mm = re.match(r"^data:([^;]+);base64,(.+)$", url_val, re.S)
                    if mm:
                        mtype = mm.group(1).lower()
                        if mtype == "application/pdf":
                            c_blocks.append({
                                "type": "document",
                                "source": {"type": "base64", "media_type": "application/pdf", "data": mm.group(2)},
                            })
                        else:
                            c_blocks.append({
                                "type": "image",
                                "source": {"type": "base64", "media_type": mtype, "data": mm.group(2)},
                            })
            anth_msgs.append({"role": "user", "content": c_blocks or [{"type": "text", "text": "נתח."}]})
        else:
            anth_msgs.append({"role": "user", "content": [{"type": "text", "text": str(raw_c or "")}]})
    return "\n\n".join(sys_parts), anth_msgs


def _call_anthropic_one(
    pid: str,
    url: str,
    key: str,
    model_id: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    deadline: float,
    temperature: float,
) -> tuple[dict[str, Any] | None, str | None]:
    rem = deadline - time.monotonic()
    if rem <= 3.0:
        return None, "DEADLINE_EXCEEDED"
    req_timeout = min(38.0, max(5.0, rem - 1.0))
    sys_txt, anth_msgs = _messages_to_anthropic(messages)
    payload: dict[str, Any] = {
        "model": model_id,
        "max_tokens": 6144,
        "messages": anth_msgs,
        "temperature": temperature,
    }
    if sys_txt:
        payload["system"] = sys_txt
    anth_tools = _convert_tools_to_anthropic(tools)
    if anth_tools:
        payload["tools"] = anth_tools
    headers = {
        "x-api-key": key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    for attempt in range(2):
        try:
            resp = httpx.post(url, headers=headers, json=payload, timeout=req_timeout)
        except (httpx.TimeoutException, httpx.RequestError) as exc:
            return None, f"{pid}:{model_id} network error: {exc}"
        if resp.status_code == 200:
            data = resp.json()
            text_parts: list[str] = []
            tool_calls: list[dict[str, Any]] = []
            for blk in data.get("content") or []:
                if not isinstance(blk, dict):
                    continue
                if blk.get("type") == "text":
                    text_parts.append(str(blk.get("text") or ""))
                elif blk.get("type") == "tool_use":
                    tool_calls.append({
                        "id": str(blk.get("id") or f"call_{len(tool_calls)}"),
                        "type": "function",
                        "function": {
                            "name": str(blk.get("name") or ""),
                            "arguments": json.dumps(blk.get("input") or {}, ensure_ascii=False),
                        },
                    })
            msg_out: dict[str, Any] = {"role": "assistant", "content": "\n".join(text_parts).strip()}
            if tool_calls:
                msg_out["tool_calls"] = tool_calls
            return msg_out, None
        body_txt = (resp.text or "")[:300]
        if resp.status_code in (401, 402, 403):
            _EXHAUSTED_UNTIL[(pid, model_id)] = time.time() + 1800
            return None, f"{pid}:{model_id} HTTP {resp.status_code}: {body_txt}"
        if resp.status_code == 429 and attempt == 0 and (deadline - time.monotonic()) > 10.0:
            time.sleep(0.7)
            continue
        return None, f"{pid}:{model_id} HTTP {resp.status_code}: {body_txt}"
    return None, f"{pid}:{model_id} failed"


def _call_openai_compat(
    candidates: list[tuple[str, str, str, str]],
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    deadline: float,
    temperature: float = 0.08,
    use_reasoning: bool = False,
) -> tuple[dict[str, Any] | None, str | None, str | None, str | None]:
    """Call unified LLM candidate chain across Claude / Grok / OpenAI / Muse / Gemini."""
    last_err = ""
    for pid, url, key, model_id in candidates:
        rem = deadline - time.monotonic()
        if rem <= 3.0:
            last_err = "DEADLINE_EXCEEDED"
            break
        if (_PROVIDER_SPECS.get(pid) or {}).get("api_type") == "anthropic":
            msg, aerr = _call_anthropic_one(pid, url, key, model_id, messages, tools, deadline, temperature)
            if msg and not aerr:
                return msg, pid, model_id, None
            last_err = aerr or f"{pid}:{model_id} error"
            continue

        is_heavy = any(k in model_id for k in ("pro", "reasoning", "gpt-5", "gpt-4.1"))
        req_timeout = min(38.0 if is_heavy else 22.0, max(5.0, rem - 1.0))
        payload: dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "temperature": temperature,
        }
        if use_reasoning and is_heavy and pid in ("openai", "gemini", "grok"):
            payload["reasoning_effort"] = "medium"
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }
        for attempt in range(3):
            try:
                resp = httpx.post(url, headers=headers, json=payload, timeout=req_timeout)
            except (httpx.TimeoutException, httpx.RequestError) as exc:
                last_err = f"{pid}:{model_id} network error: {exc}"
                break

            if resp.status_code == 200:
                try:
                    data = resp.json()
                    choices = data.get("choices") or []
                    if choices and isinstance(choices[0].get("message"), dict):
                        return choices[0]["message"], pid, model_id, None
                    last_err = f"{pid}:{model_id} empty choices"
                    break
                except Exception as exc:
                    last_err = f"{pid}:{model_id} invalid json: {exc}"
                    break

            body_txt = (resp.text or "")[:300]
            last_err = f"{pid}:{model_id} HTTP {resp.status_code}: {body_txt}"
            if resp.status_code in (401, 402, 403):
                _EXHAUSTED_UNTIL[(pid, model_id)] = time.time() + 1800
                break
            if resp.status_code == 429:
                if any(m in body_txt for m in ("PerDay", "free_tier", "limit: 0")):
                    _EXHAUSTED_UNTIL[(pid, model_id)] = time.time() + 900
                    break
                if attempt == 0 and (deadline - time.monotonic()) > 10.0:
                    time.sleep(0.7)
                    continue
                break
            if resp.status_code == 400:
                low_body = body_txt.lower()
                if "reasoning_effort" in payload and any(
                    k in low_body for k in ("reasoning", "extra", "unknown", "unsupported")
                ):
                    payload.pop("reasoning_effort", None)
                    continue
                if "temperature" in payload and "temperature" in low_body:
                    payload.pop("temperature", None)
                    continue
            break

    logger.warning("chat_engine_v2 exhausted candidates: %s", last_err)
    return None, None, None, last_err or _FRIENDLY_ERROR_MSG


def _format_tool_trace_hebrew(tool_calls_val: Any) -> str:
    """Convert stored tool_calls list/json into a compact Hebrew trace without exposing raw snake_case identifiers."""
    if not tool_calls_val:
        return ""
    names: list[str] = []
    if isinstance(tool_calls_val, str):
        try:
            parsed = json.loads(tool_calls_val)
            if isinstance(parsed, list):
                names = [str(x) for x in parsed if x]
        except Exception:
            return ""
    elif isinstance(tool_calls_val, list):
        for item in tool_calls_val:
            if isinstance(item, str) and item:
                names.append(item)
            elif isinstance(item, dict):
                fn = (item.get("function") or {}).get("name") or item.get("name")
                if fn:
                    names.append(str(fn))
    if not names:
        return ""
    try:
        from backend.ai_agent import _TOOL_STATUS_LABELS as _base_labels
    except Exception:
        _base_labels = {}
    labels: list[str] = []
    for fn in names:
        lbl = (_V2_TOOL_LABELS.get(fn) or _base_labels.get(fn) or "שליפת נתונים").strip().rstrip(".")
        if lbl and lbl not in labels:
            labels.append(lbl)
        if len(labels) >= 5:
            break
    if not labels:
        return ""
    return f"[כלים שהופעלו בתור קודם: {', '.join(labels)}]"


def _select_critic_candidates(
    candidates: list[tuple[str, str, str, str]],
    primary_model: str | None = None,
) -> list[tuple[str, str, str, str]]:
    """Keep strong primary-capable candidates for verification so flash never downgrades pro prose."""
    if not candidates:
        return []
    ordered = list(candidates)
    if primary_model:
        matching = [c for c in ordered if c[3] == primary_model]
        rest = [c for c in ordered if c[3] != primary_model]
        if matching:
            ordered = matching + rest
    return ordered[:3]


def _filter_v2_tool_declarations(
    raw_decls: list[dict[str, Any]],
    farm_id: str,
    user_role: str,
    is_main_global: bool,
) -> list[dict[str, Any]]:
    """Omit irrelevant farm-specific or unauthorized tools from the model's function declaration list."""
    from backend.ai_agent import _FARM_BUILDER_ADMIN_TOOLS

    omit: set[str] = set()
    if str(farm_id) != "155100" and not is_main_global and user_role != "super_admin":
        omit.add("get_avidan_reports_data")
        omit.add("generate_avidan_move_batch")
    if user_role not in ("farm_admin", "super_admin"):
        omit.update(_FARM_BUILDER_ADMIN_TOOLS)
        omit.add("generate_avidan_move_batch")
    if user_role == "farm_viewer_ai":
        omit.update(_INSEM_MUTATION_TOOLS)
    return [d for d in raw_decls if d.get("name") not in omit]


def _is_ungrounded_farm_claim(candidate: str, question: str, history_blob: str) -> bool:
    """Return True when Guard 1 sees an unverified farm cow ID or live herd count, while allowing general advice."""
    known_text = f"{question or ''}\n{history_blob or ''}"
    for cid in re.findall(r"#(\d{2,5})\b", candidate or ""):
        if f"#{cid}" not in known_text:
            return True
    if _FARM_ENTITY_COUNT_RE.search(candidate or ""):
        return bool(_HERD_DATA_QUESTION_RE.search(question or "") or _LIVE_HERD_ASSERTION_RE.search(candidate or ""))
    return False


def _build_openai_history(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    msgs: list[dict[str, Any]] = []
    for r in rows:
        role = "user" if r.get("role") == "user" else "assistant"
        text = str(r.get("content") or "").strip()
        if not text:
            continue
        if role == "assistant" and any(text.startswith(p) for p in _FAILED_HISTORY_PREFIXES):
            continue
        if role == "assistant":
            trace = _format_tool_trace_hebrew(r.get("tool_calls"))
            if trace:
                text = f"{text}\n{trace}"
        if msgs and msgs[-1]["role"] == role:
            if role == "user" and msgs[-1]["content"] == text:
                continue
            msgs[-1]["content"] += "\n\n" + text
        else:
            msgs.append({"role": role, "content": text})
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    return msgs


def _refresh_summary_v2(
    candidates: list[tuple[str, str, str, str]],
    older_msgs: list[dict[str, Any]],
    prev_summary: str | None,
) -> str | None:
    """Cumulatively summarize older session messages so infinite session context stays compact."""
    if not older_msgs or not candidates:
        return prev_summary
    lines: list[str] = []
    for m in older_msgs[-24:]:
        who = "רפתן" if m.get("role") == "user" else "בקאי"
        snippet = str(m.get("content") or "")[:1000]
        trace = _format_tool_trace_hebrew(m.get("tool_calls")) if m.get("role") != "user" else ""
        if trace:
            snippet = f"{snippet} {trace}".strip()
        lines.append(f"{who}: {snippet}")
    transcript = "\n".join(lines)
    prompt = (
        "עדכן את הסיכום המצטבר של השיחה בעברית תמציתית (עד 15 נקודות מדויקות). "
        "שמור מספרי פרות, מספרי דוחות, החלטות, המלצות, שאלות פתוחות ותובנות חשובות שנאמרו:\n"
        + (f"סיכום מצטבר קודם:\n{prev_summary}\n\n" if prev_summary else "")
        + f"הודעות נוספות שהתווספו:\n{transcript}"
    )
    msg, _, _, _ = _call_openai_compat(
        candidates,
        [{"role": "user", "content": prompt}],
        tools=None,
        deadline=time.monotonic() + 14.0,
        temperature=0.1,
    )
    txt = str((msg or {}).get("content") or "").strip()
    return txt or prev_summary


_SUGGESTIONS_BLOCK_RE = re.compile(
    r"<<<\s*SUGGESTIONS\s*>>>([\s\S]*?)(?:<<<\s*END_SUGGESTIONS\s*>>>|\Z)",
    re.IGNORECASE,
)


def extract_and_strip_suggestions(raw_text: str) -> tuple[str, list[dict[str, str]]]:
    """Extract optional <<<SUGGESTIONS>>> follow-up chips and strip markers cleanly from text."""
    s = str(raw_text or "")
    if "<<<" not in s:
        return s.strip(), []
    suggestions: list[dict[str, str]] = []
    for m in _SUGGESTIONS_BLOCK_RE.finditer(s):
        block = m.group(1) or ""
        for raw_line in block.splitlines():
            line = re.sub(r"^[\s\-*•\d.)]+", "", raw_line).strip()
            if not line or "<<<" in line:
                continue
            if "|" in line:
                lbl_part, prompt_part = line.split("|", 1)
                lbl = lbl_part.strip()[:58]
                prm = prompt_part.strip()[:240]
            else:
                lbl = line[:58]
                prm = line[:240]
            if lbl and prm and len(suggestions) < 3 and not any(x["label"] == lbl for x in suggestions):
                suggestions.append({"label": lbl, "prompt": prm})
    cleaned = _SUGGESTIONS_BLOCK_RE.sub("", s)
    cleaned = re.sub(r"<<<\s*(?:END_)?SUGGESTIONS[^>]*>?", "", cleaned, flags=re.IGNORECASE)
    return cleaned.strip(), suggestions


def _postprocess_answer(
    answer: str,
    farm_id: str,
    question: str,
    tools_used: list[str],
    allow_side_effects: bool = True,
) -> str:
    from backend.ai_agent import (
        PUBLIC_BASE_URL,
        _build_report_urls,
        _strip_leaked_tool_names,
        _verify_bakai_url_and_code,
        _verify_url_live,
    )
    from backend.reports import get_report, parse_markdown_to_sections, save_report

    text = _strip_leaked_tool_names(answer or "")
    for tn in _V2_TOOL_NAMES:
        text = re.sub(rf"\s*\(`?{re.escape(tn)}`?\)", "", text)
        text = re.sub(rf"`{re.escape(tn)}`", "מערכת הנתונים", text)

    if "$" in text:
        text = re.sub(r"\$([A-Za-z]+)_\{([^}]+)\}\$", r"\1(\2)", text)
        text = re.sub(r"\$([A-Za-z]+)_([^\s$]+)\$", r"\1\2", text)

    text = re.sub(
        r"\[#?(\d+)\]\(https?://(?!bakai-ii-cloud\.onrender\.com)[^\s)]+\)",
        r"#\1",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"https?://[^\s)\"'>]+?(/api/farms/)", rf"{PUBLIC_BASE_URL}\1", text, flags=re.IGNORECASE)
    text = re.sub(r"https?://(?:www\.)?bakai\.app\b", PUBLIC_BASE_URL, text, flags=re.IGNORECASE)

    rid_pattern = re.compile(
        r"(https?://[^\s)\"'>]+)?(/api/farms/[^/\s]+/reports/([0-9a-fA-F-]{36})(?:/view|/download)?(?:\?[^\s)\"'>]*)?)"
    )
    matches = list(rid_pattern.finditer(text))
    if matches and allow_side_effects:
        rep_cache: dict[str, dict] = {}
        for m in matches:
            rid = m.group(3)
            if rid in rep_cache:
                continue
            rep = get_report(farm_id, rid)
            if not rep:
                summary_txt, parsed_sections = parse_markdown_to_sections(text)
                if not parsed_sections:
                    parsed_sections = [{"heading": "סיכום ממצאים", "text": text}]
                rep = save_report(
                    farm_id=farm_id,
                    title=(question.strip()[:70] or "דוח בקאי"),
                    summary=summary_txt[:400],
                    sections=parsed_sections,
                    report_kind="chat_export",
                )
            if rep:
                rep_cache[rid] = rep

        def _rewrite_rep_url(m: re.Match) -> str:
            path_part = m.group(2)
            rid = m.group(3)
            rep = rep_cache.get(rid)
            if not rep:
                return f"{PUBLIC_BASE_URL}{path_part}"
            urls = _build_report_urls(farm_id, rep["report_id"], rep.get("share_token") or "")
            if "/download" in path_part:
                if "format=docx" in path_part:
                    return urls["docx_url"]
                if "format=csv" in path_part:
                    return urls["csv_url"]
                if "format=html" in path_part:
                    return urls["html_url"]
            return urls["view_url"]

        text = rid_pattern.sub(_rewrite_rep_url, text)
        if rep_cache and "create_report_document" not in tools_used:
            tools_used.append("create_report_document")

        outgoing_urls = sorted(set(re.findall(r"https?://[^\s)\"'>]+/api/farms/[^/\s]+/reports/[^\s)\"'>]+", text)))
        for bad_u in outgoing_urls[:4]:
            ok, err = _verify_url_live(bad_u)
            if not ok:
                text = text.replace(bad_u, f"[הקישור הוסר — {err}]")

    text = _sanitize_thai_garble(text) if "_sanitize_thai_garble" in globals() else text
    text = text.replace("วิเศษณ์งานลูกวัว", "ศูนย์งานลูกวัว").replace("ศูนย์งานลูกוัว", "ศูนย์งานลูกวัว").replace("ศูนย์งานลูกوัว", "ศูนย์งานลูกวัว")
    from backend.chat_vet_tools import normalize_bakai_hebrew_terms
    text = normalize_bakai_hebrew_terms(text)

    bakai_urls = sorted(set(re.findall(
        r"https?://bakai-ii-cloud\.onrender\.com[^\s)\"'>\]`<]+|/(?:app|chat|portal-advanced)[^\s)\"'>\]`<]*",
        text,
    )))
    for bu in bakai_urls[:12]:
        ok_u, err_u = _verify_bakai_url_and_code(bu)
        if not ok_u:
            text = text.replace(bu, f"[קישור לא מאומת הוסר — {err_u}]")

    return text.strip()


def ui_navigate_cow(cow_tag: str, farm_id: str = "0320013") -> dict[str, Any]:
    """Emit a UI action instructing the client drawer to navigate directly to cow_tag."""
    tag = re.sub(r"[^0-9A-Za-z_-]", "", str(cow_tag or "").lstrip("#").strip())
    if not tag:
        return {"ok": False, "error": "מספר פרה לא תקין"}
    return {"ok": True, "cow_tag": tag, "ui_action": {"type": "navigate_cow", "cow_tag": tag}}


def get_cow_mating_explanation(farm_tag: str, farm_id: str = "0320013") -> dict[str, Any]:
    """Fetch full mating recommendation reasoning, pools, criteria, and inbreeding details for one cow."""
    from backend.ai_agent import _get_conn, _json_safe
    from backend.mating_engine import build_cow_genetics_mating

    tag = str(farm_tag or "").lstrip("#").strip()
    if not tag:
        return {"error": "חובה לציין מספר פרה"}
    conn = _get_conn(farm_id)
    try:
        with conn.cursor() as cur:
            res = build_cow_genetics_mating(cur, farm_id, tag)
        return _json_safe(res)
    finally:
        conn.close()


def insem_add_cow(
    cow_number: str,
    work_date: str = "",
    company: str = "",
    in_visit: bool = True,
    submission_reason: str = "",
    notes: str = "",
    farm_id: str = "0320013",
    _actor_label: str = "סוכן מזריע",
) -> dict[str, Any]:
    """Add cow to active inseminator visit and request UI refresh."""
    from backend.insem_api import add_insem_candidate_core

    res = add_insem_candidate_core(
        farm_id=farm_id,
        cow_number=cow_number,
        work_date=(work_date or None),
        company=(company or None),
        in_visit=bool(in_visit),
        submission_reason=(submission_reason or None),
        notes=(notes or None),
        actor_label=_actor_label,
    )
    if res.get("ok"):
        res["ui_action"] = {"type": "refresh_insem", "cow_number": res["cow_number"], "work_date": res["work_date"]}
    return res


def insem_remove_cow(
    cow_number: str,
    work_date: str = "",
    delete_candidate: bool = False,
    farm_id: str = "0320013",
) -> dict[str, Any]:
    """Remove/defer cow from active inseminator visit and request UI refresh."""
    from backend.insem_api import remove_insem_cow_core

    res = remove_insem_cow_core(
        farm_id=farm_id,
        cow_number=cow_number,
        work_date=(work_date or None),
        delete_candidate=bool(delete_candidate),
    )
    if res.get("ok"):
        res["ui_action"] = {"type": "refresh_insem", "cow_number": res["cow_number"], "work_date": res["work_date"]}
    return res


def insem_override_bull(
    cow_number: str,
    bull_id: str,
    bull_name: str = "",
    work_date: str = "",
    confirm_high_inbreeding: bool = False,
    farm_id: str = "0320013",
) -> dict[str, Any]:
    """Override bull for a cow in active inseminator queue after inbreeding check and request UI refresh."""
    from backend.insem_api import override_insem_bull_core

    res = override_insem_bull_core(
        farm_id=farm_id,
        cow_number=cow_number,
        bull_id=bull_id,
        bull_name=bull_name,
        work_date=(work_date or None),
        confirm_high_inbreeding=bool(confirm_high_inbreeding),
    )
    if res.get("ok"):
        res["ui_action"] = {"type": "refresh_insem", "cow_number": res["cow_number"], "work_date": res["work_date"]}
    return res


def _format_app_context_prompt(app_context: dict[str, Any] | None) -> str:
    if not isinstance(app_context, dict) or not app_context:
        return ""
    continued_from = str(app_context.get("continued_from_reply") or "").strip()
    app = str(app_context.get("app") or "").strip().lower()
    other_ctx = {k: v for k, v in app_context.items() if k != "continued_from_reply"}
    lines: list[str] = []
    if other_ctx and (app or len(other_ctx) > 0):
        compact = json.dumps(other_ctx, ensure_ascii=False, default=str)[:2400]
        lines.append(f"=== הקשר אפליקציה פעיל כרגע בממשק ({app or 'app'}) ===")
        lines.append(compact)
    if continued_from:
        lines.append(
            "=== המשך שיחה חדשה מתוך תשובה קודמת ===\n"
            "המשתמש פתח שיחה חדשה ישירות מתוך התשובה הבאה ומבקש להמשיך מאותה נקודה "
            "(השתמש בהקשר זה ישירות בלי לבקש שיחזור עליה):\n"
            + continued_from[:2400]
        )
    if app == "cowcard":
        lines.append(
            "המשתמש נמצא כעת בתוך כרטיס פרה. אם לא צוין מספר פרה אחר בשאלה — התייחס לפרה הפעילה שב־app_context. "
            "יש לך גישה מלאה לכל הרפת; אם המשתמש מבקש לעבור/לפתוח כרטיס של פרה אחרת, הפעל `ui_navigate_cow`."
        )
    elif app == "insem":
        lines.append(
            "המשתמש נמצא כעת בתוך אפליקציית המזריע. השתמש בתאריך ובחברה (`work_date`, `company`) מתוך `app_context`. "
            "להסבר שידוך/שארות הפעל `get_cow_mating_explanation`; להוספה/הסרה/החלפת פר בביקור הפעל `insem_add_cow` / `insem_remove_cow` / `insem_override_bull` (תוך כיבוד אזהרות שארות)."
        )
    elif app == "vet":
        lines.append(
            "המשתמש נמצא כעת באפליקציית ביקור וטרינר (`visit_date`, `view`, `cow_tag` מתוך `app_context`). "
            "אם נשאלת שאלה בלי מספר פרה ויש `cow_tag` פעיל — התייחס אליה; שלוב נתוני `get_cow_details`, `analyze_cow_health_and_fpr` ו־`vet_visits`/`vet_visit_cows`, "
            "והקפד להפריד בין התראת חיישנים ← סיבת זימון ← ממצא קליני ← הוראת טיפול ← ביצוע בפועל."
        )
    elif app == "treatments":
        lines.append(
            "המשתמש נמצא כעת באפליקציית טיפולים והזרקות (`screen`, `tab` מתוך `app_context`). "
            "התמקד במשימות הטיפול היומיות, פרוטוקולים, תרופות, זמני המתנה ותור ההזנה לנעה (`get_daily_tasks` ו־`run_farm_read_sql` על `treatment_tasks`, `sync_protocols`, `noa_treatment_outbox`), עם גישה מלאה לכל נתוני הרפת."
        )
    elif app == "hoof":
        lines.append(
            "המשתמש נמצא כעת באפליקציית טילוף ומעקב (`tab`, `round_id`, `cow_tag`, `queue_count` מתוך `app_context`). "
            "השתמש ב־`get_cattleeye_lameness_and_bcs` ו־`trim_tasks`, והקפד להשתמש במינוח 'טילוף'/'נטלפה' ולסנן ציוני צליעה בסמיכות של 10 ימים לטילוף."
        )
    elif app == "mating":
        lines.append(
            "המשתמש נמצא כעת באפליקציית שידוכים ופרים (`tab`, `recs_count` מתוך `app_context`). "
            "להסבר שידוך, שארות ואומדני הורשה של פרה הפעל `get_cow_mating_explanation`; להשוואת פרים/לוח פרים שלוף מ־`bull_catalog` ו־`mating_criteria` (ועדכניות מהרשת ב־`web_search` רק אם חסר נתון חיצוני)."
        )
    elif app == "avidan_reports":
        lines.append(
            "המשתמש נמצא כעת בתוך מערכת דוחות אבידן (`page_path`, `page_title`, `batch_id` מתוך `app_context`). "
            "הפעל `get_avidan_reports_data` לנתוני שקילות/ADG/קולוסטרום/העברות, `generate_avidan_move_batch` להפקת אצוות העברה חדשות (בלי לעטוף ב־`save_farm_custom_app`), "
            "ו־`update_farm_app_settings` לכל התאמת עמודות/ספים מיידית."
        )
    return "\n".join(lines)


def _extract_attachment_prompt_parts(att: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert an uploaded image or document attachment into clean LLM content parts."""
    import base64
    import io
    import os
    import tempfile
    import xml.etree.ElementTree as ET
    import zipfile

    mime = str(att.get("mime_type") or "").lower()
    b64 = str(att.get("data_base64") or "")
    name = str(att.get("name") or "קובץ")
    if mime.startswith("image/"):
        return [{"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}]

    try:
        raw = base64.b64decode(b64)
    except Exception:
        return [{"type": "text", "text": f"[קובץ מצורף {name} — שגיאה בפענוח Base64]"}]

    low = name.lower()
    if mime == "application/pdf" or low.endswith(".pdf"):
        return [
            {"type": "text", "text": f"=== קובץ PDF מצורף מהמשתמש: {name} ==="},
            {"type": "image_url", "image_url": {"url": f"data:application/pdf;base64,{b64}"}},
        ]

    if low.endswith(".docx") or "wordprocessingml" in mime:
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                doc_xml = zf.read("word/document.xml")
            root = ET.fromstring(doc_xml)
            paras: list[str] = []
            for p in root.iter():
                if p.tag.endswith("}p"):
                    txt = "".join(t.text for t in p.iter() if t.tag.endswith("}t") and t.text).strip()
                    if txt:
                        paras.append(txt)
            body = "\n".join(paras)[:16000] or "(מסמך Word ריק מטקסט)"
            return [{"type": "text", "text": f"=== מסמך Word מצורף: {name} ===\n{body}"}]
        except Exception as exc:
            return [{"type": "text", "text": f"[קובץ Word מצורף {name}: שגיאת קריאה ({exc})]"}]

    if low.endswith((".xlsx", ".xls")) or "spreadsheet" in mime or "ms-excel" in mime:
        fd, tp = tempfile.mkstemp(suffix=os.path.splitext(low)[1] or ".xlsx")
        os.close(fd)
        try:
            with open(tp, "wb") as f:
                f.write(raw)
            import fastexcel
            import polars as pl

            wb = fastexcel.read_excel(tp)
            sheet_names = list(getattr(wb, "sheet_names", []) or [])
            parts_out = [f"=== קובץ Excel מצורף: {name} (גיליונות: {', '.join(sheet_names)}) ==="]
            for sname in sheet_names[:5]:
                df = pl.read_excel(tp, sheet_name=sname)
                total_r = df.height
                head_csv = df.head(120).write_csv()
                parts_out.append(f"--- גיליון: {sname} ({total_r} שורות, מוצגות עד 120 ראשונות) ---\n{head_csv}")
            return [{"type": "text", "text": "\n".join(parts_out)[:18000]}]
        except Exception as exc:
            return [{"type": "text", "text": f"[קובץ Excel מצורף {name}: שגיאת קריאה ({exc})]"}]
        finally:
            try:
                os.remove(tp)
            except Exception:
                pass

    decoded = ""
    for enc in ("utf-8-sig", "utf-8", "cp1255", "latin-1"):
        try:
            decoded = raw.decode(enc)
            break
        except Exception:
            continue
    if decoded:
        return [{"type": "text", "text": f"=== קובץ טקסט/CSV מצורף: {name} ({len(raw)} bytes) ===\n{decoded[:18000]}"}]
    return [{"type": "text", "text": f"[קובץ מצורף {name} ({mime}, {len(raw)} bytes) — פורמט בינארי שאינו טקסטואלי]"}]


EXTERNAL_READONLY_TOOL_ALLOWLIST: frozenset[str] = frozenset({
    "get_herd_summary",
    "get_herd_yield_and_pregnancy",
    "get_group_breakdown",
    "get_cow_details",
    "search_animals",
    "get_noa_milk_history",
    "get_afimilk_metrics",
    "get_afimilk_live_alerts",
    "get_milk_drop_alerts",
    "get_reproduction_events",
    "get_annual_herd_statistics",
    "get_daily_tasks",
    "get_cattleeye_lameness_and_bcs",
    "get_cow_cattleeye_video",
    "check_farm_data_freshness",
    "analyze_cow_health_and_fpr",
    "analyze_reproduction_and_calving_stats",
    "generate_avidan_move_batch",
    "get_cow_mating_explanation",
    "lookup_reference_table",
    "list_reference_tables",
    "get_farm_database_overview",
    "get_farm_schema",
    "run_farm_read_sql",
})


def build_v2_tool_bundle(
    farm_id: str,
    user_role: str | None,
    is_main_global: bool,
    allowed_tools: frozenset[str] | None = None,
    owner_key: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any], set[str], set[str]]:
    """Build filtered tool declarations, callable map, read-set, and write-set for a farm/role context."""
    from backend.ai_agent import (
        TOOL_DECLARATIONS,
        TOOLS_MAP,
        _ACTION_TOOLS,
        _READ_DATA_TOOLS,
        _SUPER_ADMIN_TOOL_DECLS,
    )
    from backend.avidan_apps_api import run_avidan_generate_move_batch
    from backend.chat_vet_tools import analyze_cow_health_and_fpr, check_farm_data_freshness
    from backend.repro_analytics import analyze_reproduction_and_calving_stats
    from backend.research_engine import fetch_web_page, web_search

    raw_decls = list(TOOL_DECLARATIONS[0]["functionDeclarations"]) + _V2_EXTRA_TOOL_DECLS
    if user_role == "super_admin" and allowed_tools is None:
        raw_decls = raw_decls + list(_SUPER_ADMIN_TOOL_DECLS)
    raw_decls = _filter_v2_tool_declarations(raw_decls, str(farm_id), str(user_role or ""), is_main_global)
    if allowed_tools is not None:
        raw_decls = [d for d in raw_decls if d.get("name") in allowed_tools]

    def _tool_generate_avidan_move_batch(
        kind: str = "dry",
        publish: bool = True,
        sections: list[str] | None = None,
        exclude_cows: list[str] | None = None,
        group_adjustments: dict[str, int] | None = None,
        respect_dry_cap: bool = True,
        batch_id: str | None = None,
        farm_id: str = "155100",
    ) -> dict[str, Any]:
        if str(farm_id).strip() != "155100":
            return {"error": "כלי יצירת אצוות ההעברות זמין לרפת אבידן (155100) בלבד."}
        return run_avidan_generate_move_batch(
            kind=kind,
            dry_run=(not bool(publish)),
            batch_id=batch_id,
            replace_existing=True,
            sections=sections,
            exclude_cows=exclude_cows,
            group_adjustments=group_adjustments,
            respect_dry_cap=bool(respect_dry_cap),
        )

    _is_admin_role = str(user_role or "") in ("super_admin", "farm_admin")

    def _scoped_search_chat_memory(
        query: str = "",
        cow_tag: str = "",
        limit: int = 12,
        farm_id: str = farm_id,
    ) -> dict[str, Any]:
        if not _is_admin_role and not owner_key:
            return {"farm_id": farm_id, "matches_found": 0, "messages": [], "note": "scoped_empty"}
        return search_chat_memory(
            query=query,
            cow_tag=cow_tag,
            limit=limit,
            farm_id=farm_id,
            owner_key=(None if _is_admin_role else str(owner_key)),
            include_legacy=_is_admin_role,
        )

    local_tools = dict(TOOLS_MAP)
    local_tools["get_farm_schema"] = get_farm_schema
    local_tools["get_herd_yield_and_pregnancy"] = get_herd_yield_and_pregnancy
    local_tools["check_farm_data_freshness"] = check_farm_data_freshness
    local_tools["analyze_cow_health_and_fpr"] = analyze_cow_health_and_fpr
    local_tools["analyze_reproduction_and_calving_stats"] = analyze_reproduction_and_calving_stats
    local_tools["generate_avidan_move_batch"] = _tool_generate_avidan_move_batch
    local_tools["search_chat_memory"] = _scoped_search_chat_memory
    local_tools["save_farm_knowledge"] = save_farm_knowledge
    local_tools["recall_farm_knowledge"] = recall_farm_knowledge
    local_tools["ui_navigate_cow"] = ui_navigate_cow
    local_tools["get_cow_mating_explanation"] = get_cow_mating_explanation
    local_tools["insem_add_cow"] = insem_add_cow
    local_tools["insem_remove_cow"] = insem_remove_cow
    local_tools["insem_override_bull"] = insem_override_bull
    local_tools["web_search"] = web_search
    local_tools["fetch_web_page"] = fetch_web_page
    local_tools["run_farm_read_sql"] = _run_sql_with_column_hints

    v2_read_tools = set(_READ_DATA_TOOLS) | {
        "get_farm_schema",
        "get_herd_yield_and_pregnancy",
        "check_farm_data_freshness",
        "analyze_cow_health_and_fpr",
        "analyze_reproduction_and_calving_stats",
        "generate_avidan_move_batch",
        "search_chat_memory",
        "recall_farm_knowledge",
        "get_cow_mating_explanation",
        "web_search",
        "fetch_web_page",
        "search_animals",
        "get_daily_tasks",
        "get_cattleeye_lameness_and_bcs",
        "get_afimilk_live_alerts",
        "list_reference_tables",
        "lookup_reference_table",
        "get_milk_drop_alerts",
        "list_farm_custom_apps",
        "get_farm_custom_app",
        "get_farm_app_settings",
        "get_avidan_reports_data",
        "list_farm_access_codes",
    }
    v2_write_action_tools = set(_ACTION_TOOLS) | _INSEM_MUTATION_TOOLS | {
        "create_report_document",
        "save_farm_knowledge",
        "manage_noa_research_preset",
        "ui_navigate_cow",
        "create_farm_login_link",
        "generate_avidan_move_batch",
    }
    return raw_decls, local_tools, v2_read_tools, v2_write_action_tools


def execute_v2_tool_checked(
    fn_name: str,
    fn_args: dict[str, Any],
    *,
    farm_id: str,
    user_role: str | None,
    is_main_global: bool,
    allowed_tools: frozenset[str] | None,
    local_tools: dict[str, Any],
    v2_write_action_tools: set[str],
    tools_used: list[str],
    successful_writes: list[str],
    ui_actions: list[dict[str, Any]],
    observed_tool_chunks: list[str],
    seen_calls: set[tuple[str, str]] | None = None,
    on_status: Any = None,
) -> tuple[dict[str, Any] | Any, str]:
    """Execute one BakAI tool with identical role, farm-isolation, dedup, and audit tracking."""
    from backend.ai_agent import (
        _FARM_BUILDER_ADMIN_TOOLS,
        _SUPER_ADMIN_ONLY_TOOLS,
        _TOOL_STATUS_LABELS,
        _json_safe,
    )

    clean_args = dict(fn_args or {})
    _missing_main_farm = False
    if user_role == "super_admin":
        req_farm = clean_args.get("farm_id") or clean_args.get("target_farm")
        if fn_name not in _SUPER_ADMIN_ONLY_TOOLS:
            if req_farm and str(req_farm).upper() != "MAIN":
                try:
                    from backend.cloud_ops import resolve_target_farm

                    clean_args["farm_id"] = resolve_target_farm(
                        str(req_farm),
                        default_farm_id=("0320013" if is_main_global else farm_id),
                    )
                except Exception:
                    if is_main_global:
                        _missing_main_farm = True
                    else:
                        clean_args["farm_id"] = farm_id
            elif is_main_global:
                _missing_main_farm = True
            else:
                clean_args["farm_id"] = farm_id
        elif not is_main_global and not clean_args.get("farm_id"):
            clean_args["farm_id"] = farm_id
    else:
        clean_args["farm_id"] = farm_id

    if allowed_tools is not None and fn_name not in allowed_tools:
        result: Any = {"error": "כלי זה אינו מותר בממשק שירות לקריאה בלבד."}
    elif fn_name in _SUPER_ADMIN_ONLY_TOOLS and user_role != "super_admin":
        result = {"error": "Tool restricted to super_admin"}
    elif fn_name in _FARM_BUILDER_ADMIN_TOOLS and user_role not in ("farm_admin", "super_admin"):
        _role_he = {
            "farm_viewer_ai": "צפייה וצ'אט בלבד",
            "farm_worker": "עובד רפת",
        }.get(str(user_role or ""), str(user_role or "לא מזוהה"))
        result = {"error": (
            f"פעולה זו מותרת למנהל הרפת בלבד. המשתמש המחובר כרגע במכשיר זה הוא בהרשאת '{_role_he}' "
            "(ככל הנראה נפתח במכשיר קישור התחברות של משתמש אחר, וההתחברות הוחלפה). "
            "יש להתחבר מחדש במכשיר עם קוד המנהל ואז לחזור על הבקשה."
        )}
    elif fn_name in _INSEM_MUTATION_TOOLS and user_role == "farm_viewer_ai":
        result = {"error": "משתמש צפייה בלבד אינו מורשה לשנות את תור המזריע."}
    elif fn_name == "generate_avidan_move_batch" and user_role not in ("farm_admin", "super_admin"):
        result = {"error": "יצירת אצוות העברות מותרת למנהל הרפת בלבד."}
    elif _missing_main_farm:
        result = {"error": "במצב MAIN יש לציין farm_id (למשל '0320013' או '155100')."}
    else:
        sig = (fn_name, json.dumps(clean_args, sort_keys=True, ensure_ascii=False, default=str))
        if seen_calls is not None and sig in seen_calls:
            result = {"notice": "כלי זה כבר רץ עם אותם פרמטרים. השתמש בנתונים שכבר חזרו וענה כעת."}
        else:
            if seen_calls is not None:
                seen_calls.add(sig)
            tools_used.append(fn_name)
            if on_status:
                label = _V2_TOOL_LABELS.get(fn_name) or _TOOL_STATUS_LABELS.get(fn_name, "בודק נתונים במערכת...")
                on_status(label)
            fn = local_tools.get(fn_name)
            if fn is None:
                result = {"error": f"Unknown tool: {fn_name}"}
            else:
                try:
                    if fn_name in ("save_farm_custom_app", "rollback_farm_custom_app", "update_farm_app_settings", "rollback_farm_app_settings", "save_farm_schedule", "insem_add_cow"):
                        clean_args.setdefault("_actor_label", "סוכן הרפת")
                    result = fn(**clean_args)
                except Exception as exc:
                    logger.warning("V2 tool %s failed on farm %s: %s", fn_name, farm_id, exc)
                    result = {"error": str(exc)}

    safe_res = _json_safe(result)
    if fn_name in v2_write_action_tools and isinstance(safe_res, dict) and not safe_res.get("error") and safe_res.get("ok", True) is not False:
        successful_writes.append(fn_name)
    if isinstance(safe_res, dict) and isinstance(safe_res.get("ui_action"), dict):
        act = safe_res["ui_action"]
        if act not in ui_actions:
            ui_actions.append(act)
    res_json = json.dumps(safe_res, ensure_ascii=False, default=str)
    observed_tool_chunks.append(res_json[:24000])
    if len(res_json) > 36000:
        res_json = res_json[:36000] + ' ...[truncated]"}'
    return safe_res, res_json


_SUPPORTED_CHAT_LANGS = ("he", "en", "th", "ml")


def resolve_chat_language(lang_pref: str | None, q_text: str) -> str:
    """Resolve response language ('he' | 'en' | 'th' | 'ml') from explicit selector or auto-detect from user text."""
    pref = str(lang_pref or "").strip().lower()
    if pref in _SUPPORTED_CHAT_LANGS:
        return pref
    txt = str(q_text or "")
    thai_cnt = len(re.findall(r"[\u0E00-\u0E7F]", txt))
    ml_cnt = len(re.findall(r"[\u0D00-\u0D7F]", txt))
    he_cnt = len(re.findall(r"[\u0590-\u05FF]", txt))
    en_cnt = len(re.findall(r"[A-Za-z]", txt))
    if ml_cnt >= 2 and ml_cnt >= he_cnt and ml_cnt >= thai_cnt:
        return "ml"
    if thai_cnt >= 2 and thai_cnt >= he_cnt and thai_cnt >= ml_cnt:
        return "th"
    if he_cnt >= 1 and he_cnt >= thai_cnt and he_cnt >= ml_cnt:
        return "he"
    if en_cnt >= 3 and he_cnt == 0 and thai_cnt == 0 and ml_cnt == 0:
        return "en"
    return "he"


def _build_language_instruction(eff_lang: str) -> str:
    """Return explicit response-language directive for Hebrew, English, Thai, or Malayalam."""
    if eff_lang == "en":
        return (
            "=== RESPONSE LANGUAGE: ENGLISH ===\n"
            "• Reply clearly, concisely, and naturally in **English** (even though internal instructions and database fields are in Hebrew).\n"
            "• Use accurate dairy terminology in English: 'lactation', 'rumination', 'hoof trimming', 'dry cows', 'heifers', 'calves', 'ECM'.\n"
            "• Keep cow tags (`#1234`), dates, numeric values, and URLs exact. Keep proper farm/group/drug names clear (translate or append original Hebrew in parentheses only when helpful).\n"
            "• Write any `<<<SUGGESTIONS>>>` button labels and prompts in **English**."
        )
    if eff_lang == "th":
        return (
            "=== ภาษาในการตอบ: ภาษาไทย (THAI) ===\n"
            "• ตอบกลับเป็น **ภาษาไทย** ที่ชัดเจน สุภาพ เป็นธรรมชาติ และเข้าใจง่ายสำหรับคนงานฟาร์มโคนม (แม้คำสั่งและข้อมูลในฐานข้อมูลจะเป็นภาษาฮีบรู).\n"
            "• ใช้คำศัพท์ฟาร์มโคนมภาษาไทยที่ถูกต้อง (เช่น รีดนม, ระยะให้นม, การเคี้ยวเอื้อง, แต่งกีบ, โคแห้ง, โคสาว, ลูกวัว) และ **ห้าม** ผสมตัวอักษรฮีบรูเข้าไปในคำภาษาไทยโดยเด็ดขาด.\n"
            "• คงหมายเลขประจำตัวโค (`#1234`), วันที่, ตัวเลข และลิงก์ URL ให้ตรงตามข้อมูลจริง.\n"
            "• เขียนปุ่มคำแนะนำเพิ่มเติมใน `<<<SUGGESTIONS>>>` เป็น **ภาษาไทย**."
        )
    if eff_lang == "ml":
        return (
            "=== RESPONSE LANGUAGE: MALAYALAM (മലയാളം) ===\n"
            "• Reply clearly, politely, and naturally in **Malayalam** (മലയാളം) for dairy farm workers (even though internal instructions and database fields are in Hebrew).\n"
            "• Use clear Malayalam dairy terminology (ഉദാ. പശുക്കൾ, കറവ, അയവിറക്കൽ, കുളമ്പ് പരിചരണം, ഡ്രൈ പശുക്കൾ, കിടാരികൾ, കന്നുകുട്ടികൾ) and do NOT mix Hebrew words into Malayalam prose.\n"
            "• Keep cow tags (`#1234`), dates, numeric values, and URLs exact.\n"
            "• Write any `<<<SUGGESTIONS>>>` button labels and prompts in **Malayalam**."
        )
    return ""


def init_v2_session_and_prompt(
    *,
    q_text: str,
    clean_atts: list[dict],
    farm_id: str,
    session_id: str | None,
    channel: str,
    user_role: str | None,
    studio_mode: bool,
    app_context: dict[str, Any] | None,
    stateless: bool,
    extra_system_instruction: str | None,
    lang: str | None = None,
    summary_candidates: list[tuple[str, str, str, str]] | None = None,
    on_emit: Any = None,
) -> dict[str, Any]:
    """Open/create session, save user turn, and construct canonical farm prompt & history context."""
    from backend.ai_agent import BAKAI_MAIN_GLOBAL_INSTRUCTION, _get_conn, ensure_chat_schema

    is_main_global = str(farm_id).upper() == "MAIN"
    farm_label = "כל המערכת והרפתות (מצב תפעולי — MAIN)" if is_main_global else f"משק {farm_id}"
    all_msgs: list[dict[str, Any]] = []
    recent_msgs: list[dict[str, Any]] = []
    summary: str | None = None
    user_seq: int | None = None
    user_created_at: str | None = None

    if stateless:
        session_id = None
        if not is_main_global:
            conn = _get_conn()
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT farm_name FROM farms WHERE farm_id = %s", (farm_id,))
                    frow = cur.fetchone()
                    if frow and frow.get("farm_name"):
                        farm_label = f"{frow['farm_name']} (משק {farm_id})"
            except Exception:
                pass
            finally:
                conn.close()
    else:
        conn = _get_conn()
        try:
            ensure_chat_schema(conn)
            ensure_farm_memory_schema(conn)
            with conn.cursor() as cur:
                if not is_main_global:
                    try:
                        cur.execute("SELECT farm_name FROM farms WHERE farm_id = %s", (farm_id,))
                        frow = cur.fetchone()
                        if frow and frow.get("farm_name"):
                            farm_label = f"{frow['farm_name']} (משק {farm_id})"
                    except Exception:
                        pass
                if session_id:
                    cur.execute(
                        "SELECT session_id::text AS session_id, title, summary, summarized_count FROM chat_sessions WHERE session_id = %s::uuid AND farm_id = %s",
                        (session_id, farm_id),
                    )
                    sess = cur.fetchone()
                    if not sess:
                        session_id = None
                if not session_id:
                    cur.execute(
                        "INSERT INTO chat_sessions (farm_id, title) VALUES (%s, %s) RETURNING session_id::text AS session_id, title, summary, summarized_count",
                        (farm_id, (q_text[:60] or "שיחה חדשה")),
                    )
                    sess = cur.fetchone()
                    session_id = sess["session_id"]
                    conn.commit()

                cur.execute(
                    "SELECT role, content, tool_calls, created_at FROM chat_messages WHERE session_id = %s::uuid ORDER BY seq ASC, created_at ASC",
                    (session_id,),
                )
                all_msgs = [dict(r) for r in cur.fetchall()]

                summary = sess["summary"]
                summarized_count = sess["summarized_count"] or 0
                if (
                    summary_candidates
                    and len(all_msgs) > V2_MAX_HISTORY_MESSAGES
                    and (len(all_msgs) - V2_MAX_HISTORY_MESSAGES) >= (summarized_count + 6)
                ):
                    older = all_msgs[:-V2_MAX_HISTORY_MESSAGES]
                    new_summary = _refresh_summary_v2(summary_candidates, older[summarized_count:], summary)
                    if new_summary:
                        summary = new_summary
                        summarized_count = len(older)
                        cur.execute(
                            "UPDATE chat_sessions SET summary = %s, summarized_count = %s WHERE session_id = %s::uuid",
                            (summary, summarized_count, session_id),
                        )
                        conn.commit()

                cur.execute(
                    "INSERT INTO chat_messages (session_id, role, content, attachments) VALUES (%s::uuid, 'user', %s, %s) RETURNING seq, created_at",
                    (session_id, q_text, Json(clean_atts) if clean_atts else None),
                )
                _u_row = cur.fetchone()
                user_seq = int(_u_row["seq"])
                user_created_at = _u_row["created_at"].isoformat() if isinstance(_u_row.get("created_at"), datetime) else None
                cur.execute(
                    "UPDATE chat_sessions SET title = COALESCE(NULLIF(title, ''), %s), updated_at = NOW() WHERE session_id = %s::uuid",
                    (q_text[:60], session_id),
                )
                conn.commit()
                recent_msgs = all_msgs[-V2_MAX_HISTORY_MESSAGES:]
        finally:
            conn.close()

        if on_emit:
            on_emit({
                "type": "session",
                "session_id": session_id,
                "user_seq": user_seq,
                "user_created_at": user_created_at,
            })

    if is_main_global:
        sys_parts = [BAKAI_MAIN_GLOBAL_INSTRUCTION, _SCHEMA_CHEATSHEET]
    else:
        sys_parts = [_V2_FARM_PROMPT.replace("{farm_label}", farm_label), _SCHEMA_CHEATSHEET]
    sys_parts.append(f"הזמן הנוכחי: {datetime.now().strftime('%Y-%m-%d %H:%M')}.")

    if not stateless:
        preloaded_mem = _load_farm_memory_context("GLOBAL" if is_main_global else farm_id)
        if preloaded_mem:
            sys_parts.append(preloaded_mem)
    if extra_system_instruction:
        sys_parts.append(extra_system_instruction)

    if str(farm_id) == "155100":
        sys_parts.append(
            "רפת אבידן (155100): דוחות שקילות, ADG, קולוסטרום והעברות קיימים במסד (טבלאות `avidan_*`). השתמש בכלי נתוני אבידן או SQL לפני תשובה.\n"
            "• **העברות קבוצות ויבשות באבידן (חובה!):** כללי ההעברה של יובל כבר מוטמעים במנוע (`5->6` מ־250 ימי הריון, `5ב->5` מ־220 י', `7->6` מ־253 י', `7->5` ב־249–255 י' עד 4, `8->7` הרות, `9->8` מ־11.5 ח', `10->9` מ־8 ח', `12->10` מ־4 ח', `14->12` מ־65 י', `15->14` מ־14 י', תקרת 25 ביבשות 6/5/5ב). **לעולם אל תבקש מיובל להקליד אותם מחדש אלא אם ביקש לשנות כלל!**\n"
            "• כשיובל מבקש להכין דוח/משימת העברת יבשות או עגלות — **הפעל ישירות את `generate_avidan_move_batch`** (עם `publish=True`, `sections`, `exclude_cows`, `group_adjustments` לפי דבריו) והחזר את `worker_url` שחזר מהכלי (`/app/avidan/dry-move-form?b=...` או `/app/avidan/move-forms?kind=calf&b=...`). **אסור בהחלט** לעטוף את `/app/avidan/move-forms` ב־`save_farm_custom_app` (זה מציג אצוות ישנות מימים קודמים!), ואסור להבטיח שידור העברות קבוצות לנעה.\n"
            "לשינוי הגדרות מיידי באפליקציות אבידן (`update_farm_app_settings`), השתמש במפתחות המדויקים:\n"
            "• `avidan_calf_view`: `title`, `subtitle`, `visible_columns`, `extra_columns`, `hidden_columns`, `column_labels`, `thresholds.serum_brix_min`, `thresholds.colostrum_delay_max_min`\n"
            "• `avidan_adg`: `title`, `thresholds.target_adg_lo`, `thresholds.target_adg_hi`, `thresholds.heavy_birth_kg`\n"
            "• `avidan_colostrum`: `title`, `thresholds.good_brix`, `thresholds.serum_brix_min`\n"
            "• `avidan_dry_move`: `dry_group_cap`, `rules` (`g5_to_6_min/max`, `g5b_to_5_min/max`, `g7_to_6_min/max`, `g7_to_5_min/max/max_batch`, `g9_to_8_months`, `g10_to_9_months`, `g12_to_10_months`, `g14_to_12_days`, `g15_to_14_days`)."
        )
    if studio_mode:
        sys_parts.append(
            "מצב סטודיו פעיל: בעת בניית/עדכון דף מותאם, בדוק `list_farm_custom_apps` ושמור דרך `save_farm_custom_app` והחזר `/app/custom/{farm_id}/{slug}`."
        )
    ctx_block = _format_app_context_prompt(app_context)
    if ctx_block:
        sys_parts.append(ctx_block)
    if (channel or "").strip().lower() == "whatsapp":
        sys_parts.append("ערוץ WhatsApp: ענה בבולטים קצרים (*כותרת:* ערך) בלי טבלאות רחבות.")
    if user_role == "super_admin":
        sys_parts.append("הרשאת super_admin: ניתן לתשאל כל רפת (`farm_id` / `target_farm`), לשגר משימות מרחוק ולקרוא קוד בקאי-II.")
    elif user_role not in ("farm_admin",):
        sys_parts.append(
            "משתמש צפייה/צוות (לא מנהל): נסח תשובות בשפה רפתנית פשוטה. אל תציג שמות טבלאות, עמודות, סטטוסים או קודי שגיאה טכניים "
            "(כגון `noa_treatment_outbox`, `pending`, `write_stage`) — תרגם אותם לשפת המשתמש המובנת."
        )
    eff_lang = resolve_chat_language(lang, q_text)
    lang_inst = _build_language_instruction(eff_lang)
    if lang_inst:
        sys_parts.append(lang_inst)
    if summary:
        sys_parts.append(f"סיכום מצטבר של השיחה המוקדמת:\n{summary}")

    referenced_msgs_blob = ""
    ref_nums = [int(m) for m in re.findall(r"(?:הודעה|מספר|תשובה)\s*#?(\d{1,4})\b", q_text)]
    if ref_nums and all_msgs:
        ref_lines: list[str] = []
        seen_idx: set[int] = set()
        for rn in ref_nums[:4]:
            if 1 <= rn <= len(all_msgs) and rn not in seen_idx:
                seen_idx.add(rn)
                rm = all_msgs[rn - 1]
                r_lbl = "משתמש" if rm.get("role") == "user" else "בקאי"
                ref_lines.append(f"[הודעה #{rn} · {r_lbl}]:\n{str(rm.get('content') or '')[:2000]}")
        if ref_lines:
            referenced_msgs_blob = "\n\n".join(ref_lines)
            sys_parts.append("=== הודעות ספציפיות מהשיחה שהמשתמש הפנה אליהן ===\n" + referenced_msgs_blob)

    recent_base_idx = max(0, len(all_msgs) - len(recent_msgs))
    recent_history_lines: list[str] = []
    for i, rm in enumerate(recent_msgs[-10:]):
        msg_num = recent_base_idx + (len(recent_msgs) - min(len(recent_msgs), 10)) + i + 1
        r_lbl = "משתמש" if rm.get("role") == "user" else "בקאי"
        snippet = str(rm.get("content") or "").strip()[:1200]
        if rm.get("role") != "user":
            trace = _format_tool_trace_hebrew(rm.get("tool_calls"))
            if trace:
                snippet = f"{snippet} {trace}".strip()
        recent_history_lines.append(f"[#{msg_num} · {r_lbl}]: {snippet}")
    recent_history_blob = "\n".join(recent_history_lines)

    return {
        "session_id": session_id,
        "farm_label": farm_label,
        "is_main_global": is_main_global,
        "all_msgs": all_msgs,
        "recent_msgs": recent_msgs,
        "summary": summary,
        "user_seq": user_seq,
        "user_created_at": user_created_at,
        "system_prompt": "\n\n".join(sys_parts),
        "referenced_msgs_blob": referenced_msgs_blob,
        "recent_history_blob": recent_history_blob,
        "lang": eff_lang,
    }


def finalize_v2_assistant_turn(
    *,
    farm_id: str,
    question: str,
    q_text: str,
    session_id: str | None,
    user_seq: int | None,
    user_created_at: str | None,
    answer_text: str,
    tools_used: list[str],
    ui_actions: list[dict[str, Any]],
    recoverable: bool,
    engine_name: str,
    provider_used: str | None,
    model_used: str | None,
    verified: bool,
    stateless: bool,
    on_emit: Any = None,
    extra_meta: dict[str, Any] | None = None,
    lang: str | None = None,
) -> dict[str, Any]:
    """Post-process, save assistant response to DB, emit chunks/done, and return API payload."""
    from backend.ai_agent import _get_conn

    answer_text, parsed_suggestions = extract_and_strip_suggestions(answer_text or "")
    extra_suggestions = (extra_meta or {}).pop("suggestions", None) if isinstance(extra_meta, dict) else None
    suggestions: list[dict[str, str]] = list(extra_suggestions or parsed_suggestions or [])

    if not recoverable and answer_text:
        answer_text = _postprocess_answer(answer_text, farm_id, q_text, tools_used, allow_side_effects=(not stateless))

    bot_seq: int | None = None
    bot_created_at: str | None = None
    msg_count = 0
    title_out = q_text[:60]

    if not stateless and session_id:
        conn = _get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO chat_messages (session_id, role, content, tool_calls) VALUES (%s::uuid, 'assistant', %s, %s) RETURNING seq, created_at",
                    (session_id, answer_text, Json(tools_used) if tools_used else None),
                )
                _b_row = cur.fetchone()
                bot_seq = int(_b_row["seq"])
                bot_created_at = _b_row["created_at"].isoformat() if isinstance(_b_row.get("created_at"), datetime) else None
                cur.execute(
                    "UPDATE chat_sessions SET title = COALESCE(NULLIF(title, ''), %s), updated_at = NOW() WHERE session_id = %s::uuid",
                    (q_text[:60], session_id),
                )
                cur.execute("SELECT COUNT(*) AS cnt FROM chat_messages WHERE session_id = %s::uuid", (session_id,))
                msg_count = cur.fetchone()["cnt"]
                cur.execute("SELECT title FROM chat_sessions WHERE session_id = %s::uuid", (session_id,))
                title_row = cur.fetchone()
                if title_row and title_row.get("title"):
                    title_out = title_row["title"]
            conn.commit()
        finally:
            conn.close()

    out_payload: dict[str, Any] = {
        "session_id": session_id,
        "title": title_out,
        "answer": answer_text,
        "tools_used": tools_used,
        "ui_actions": [] if stateless else ui_actions,
        "suggestions": [] if (stateless or recoverable) else suggestions,
        "message_count": msg_count,
        "user_seq": user_seq,
        "user_created_at": user_created_at,
        "seq": bot_seq,
        "created_at": bot_created_at,
        "recoverable": recoverable,
        "retry_question": q_text if recoverable else None,
        "engine": engine_name,
        "provider": provider_used,
        "model": model_used,
        "verified": verified,
        "stateless": stateless,
        "lang": lang or "he",
    }
    if extra_meta:
        out_payload.update(extra_meta)
    if on_emit:
        if answer_text and not recoverable:
            step = 120
            for i in range(0, len(answer_text), step):
                on_emit({"type": "chunk", "text": answer_text[i:i + step]})
        on_emit({"type": "done", "payload": {"farm_id": farm_id, "question": question, **out_payload}})
    return out_payload


def ask_bakai_chat_v2(
    question: str,
    farm_id: str = "0320013",
    session_id: str | None = None,
    channel: str = "web",
    attachments: list[dict] | None = None,
    user_role: str | None = None,
    studio_mode: bool = False,
    on_event: Any = None,
    provider: str | None = None,
    app_context: dict[str, Any] | None = None,
    lang: str | None = None,
    *,
    owner_key: str | None = None,
    stateless: bool = False,
    allowed_tools: frozenset[str] | None = None,
    deadline_sec: float | None = None,
    extra_system_instruction: str | None = None,
    _force_native_v2: bool = False,
    _prebuilt_ctx: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Modular, multi-provider (Grok / Muse / Gemini / Antigravity SDK) BakAI-II chat orchestrator."""
    req_prov = str(provider or "").strip().lower()
    env_engine = resolve_active_chat_engine()
    if not _force_native_v2 and (
        req_prov in ("antigravity", "antigravity_neon", "antigravity_fast", "antigravity_hydrogen")
        or (not req_prov and env_engine == "antigravity")
    ):
        from backend.chat_engine_antigravity import ask_bakai_chat_antigravity

        return ask_bakai_chat_antigravity(
            question=question,
            farm_id=farm_id,
            session_id=session_id,
            channel=channel,
            attachments=attachments,
            user_role=user_role,
            studio_mode=studio_mode,
            on_event=on_event,
            provider=req_prov or "antigravity",
            app_context=app_context,
            lang=lang,
            owner_key=owner_key,
            stateless=stateless,
            allowed_tools=allowed_tools,
            deadline_sec=deadline_sec,
            extra_system_instruction=extra_system_instruction,
        )

    from backend.ai_agent import (
        BAKAI_MAIN_GLOBAL_INSTRUCTION,
        TOOL_DECLARATIONS,
        TOOLS_MAP,
        _ACTION_TOOLS,
        _FARM_BUILDER_ADMIN_TOOLS,
        _READ_DATA_TOOLS,
        _SUPER_ADMIN_ONLY_TOOLS,
        _SUPER_ADMIN_TOOL_DECLS,
        _TOOL_STATUS_LABELS,
        _check_response_honesty,
        _get_conn,
        _has_positive_action_claim,
        _json_safe,
        _sanitize_attachments,
        ensure_chat_schema,
    )

    def _emit(ev: dict[str, Any]) -> None:
        if on_event:
            try:
                on_event(ev)
            except Exception:
                pass

    candidates = _resolve_provider_models(provider)
    if not candidates:
        raise RuntimeError("No AI chat provider key configured (set XAI_API_KEY, META_API_KEY, or GEMINI_API_KEY)")

    clean_atts = _sanitize_attachments(attachments)
    q_text = (question or "").strip()
    if not q_text and clean_atts:
        q_text = "נתח את התמונה / לכידת המסך המצורפת."

    farm_id = str(farm_id or "0320013").strip()
    is_main_global = farm_id.upper() == "MAIN"
    if is_main_global and user_role != "super_admin":
        raise PermissionError("MAIN global chat context is restricted to super_admin")
    if is_main_global:
        farm_id = "MAIN"

    farm_label = "כל המערכת והרפתות (מצב תפעולי — MAIN)" if is_main_global else f"משק {farm_id}"
    all_msgs: list[dict[str, Any]] = []
    recent_msgs: list[dict[str, Any]] = []
    summary: str | None = None
    user_seq: int | None = None
    user_created_at: str | None = None

    if _prebuilt_ctx is not None:
        session_id = _prebuilt_ctx["session_id"]
        farm_label = _prebuilt_ctx["farm_label"]
        all_msgs = list(_prebuilt_ctx["all_msgs"])
        recent_msgs = list(_prebuilt_ctx["recent_msgs"])
        summary = _prebuilt_ctx["summary"]
        user_seq = _prebuilt_ctx["user_seq"]
        user_created_at = _prebuilt_ctx["user_created_at"]
    elif stateless:
        session_id = None
        if not is_main_global:
            conn = _get_conn()
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT farm_name FROM farms WHERE farm_id = %s", (farm_id,))
                    frow = cur.fetchone()
                    if frow and frow.get("farm_name"):
                        farm_label = f"{frow['farm_name']} (משק {farm_id})"
            except Exception:
                pass
            finally:
                conn.close()
    else:
        conn = _get_conn()
        try:
            ensure_chat_schema(conn)
            ensure_farm_memory_schema(conn)
            with conn.cursor() as cur:
                if not is_main_global:
                    try:
                        cur.execute("SELECT farm_name FROM farms WHERE farm_id = %s", (farm_id,))
                        frow = cur.fetchone()
                        if frow and frow.get("farm_name"):
                            farm_label = f"{frow['farm_name']} (משק {farm_id})"
                    except Exception:
                        pass
                if session_id:
                    cur.execute(
                        "SELECT session_id::text AS session_id, title, summary, summarized_count FROM chat_sessions WHERE session_id = %s::uuid AND farm_id = %s",
                        (session_id, farm_id),
                    )
                    sess = cur.fetchone()
                    if not sess:
                        session_id = None
                if not session_id:
                    cur.execute(
                        "INSERT INTO chat_sessions (farm_id, title) VALUES (%s, %s) RETURNING session_id::text AS session_id, title, summary, summarized_count",
                        (farm_id, (q_text[:60] or "שיחה חדשה")),
                    )
                    sess = cur.fetchone()
                    session_id = sess["session_id"]
                    conn.commit()

                cur.execute(
                    "SELECT role, content, tool_calls, created_at FROM chat_messages WHERE session_id = %s::uuid ORDER BY seq ASC, created_at ASC",
                    (session_id,),
                )
                all_msgs = [dict(r) for r in cur.fetchall()]

                summary = sess["summary"]
                summarized_count = sess["summarized_count"] or 0
                if len(all_msgs) > V2_MAX_HISTORY_MESSAGES and (len(all_msgs) - V2_MAX_HISTORY_MESSAGES) >= (summarized_count + 6):
                    older = all_msgs[:-V2_MAX_HISTORY_MESSAGES]
                    new_summary = _refresh_summary_v2(candidates, older[summarized_count:], summary)
                    if new_summary:
                        summary = new_summary
                        summarized_count = len(older)
                        cur.execute(
                            "UPDATE chat_sessions SET summary = %s, summarized_count = %s WHERE session_id = %s::uuid",
                            (summary, summarized_count, session_id),
                        )
                        conn.commit()

                cur.execute(
                    "INSERT INTO chat_messages (session_id, role, content, attachments) VALUES (%s::uuid, 'user', %s, %s) RETURNING seq, created_at",
                    (session_id, q_text, Json(clean_atts) if clean_atts else None),
                )
                _u_row = cur.fetchone()
                user_seq = int(_u_row["seq"])
                user_created_at = _u_row["created_at"].isoformat() if isinstance(_u_row.get("created_at"), datetime) else None
                cur.execute(
                    "UPDATE chat_sessions SET title = COALESCE(NULLIF(title, ''), %s), updated_at = NOW() WHERE session_id = %s::uuid",
                    (q_text[:60], session_id),
                )
                conn.commit()
                recent_msgs = all_msgs[-V2_MAX_HISTORY_MESSAGES:]
        finally:
            conn.close()

        _emit({
            "type": "session",
            "session_id": session_id,
            "user_seq": user_seq,
            "user_created_at": user_created_at,
        })

    # Build clean system prompt + infinite learned farm knowledge + saved reports index
    if is_main_global:
        sys_parts = [BAKAI_MAIN_GLOBAL_INSTRUCTION, _SCHEMA_CHEATSHEET]
    else:
        sys_parts = [_V2_FARM_PROMPT.replace("{farm_label}", farm_label), _SCHEMA_CHEATSHEET]
    sys_parts.append(f"הזמן הנוכחי: {datetime.now().strftime('%Y-%m-%d %H:%M')}.")

    if not stateless:
        preloaded_mem = _load_farm_memory_context("GLOBAL" if is_main_global else farm_id)
        if preloaded_mem:
            sys_parts.append(preloaded_mem)
    if extra_system_instruction:
        sys_parts.append(extra_system_instruction)

    if str(farm_id) == "155100":
        sys_parts.append(
            "רפת אבידן (155100): דוחות שקילות, ADG, קולוסטרום והעברות קיימים במסד (טבלאות `avidan_*`). השתמש בכלי נתוני אבידן או SQL לפני תשובה.\n"
            "• **העברות קבוצות ויבשות באבידן (חובה!):** כללי ההעברה של יובל כבר מוטמעים במנוע (`5->6` מ־250 ימי הריון, `5ב->5` מ־220 י', `7->6` מ־253 י', `7->5` ב־249–255 י' עד 4, `8->7` הרות, `9->8` מ־11.5 ח', `10->9` מ־8 ח', `12->10` מ־4 ח', `14->12` מ־65 י', `15->14` מ־14 י', תקרת 25 ביבשות 6/5/5ב). **לעולם אל תבקש מיובל להקליד אותם מחדש אלא אם ביקש לשנות כלל!**\n"
            "• כשיובל מבקש להכין דוח/משימת העברת יבשות או עגלות — **הפעל ישירות את `generate_avidan_move_batch`** (עם `publish=True`, `sections`, `exclude_cows`, `group_adjustments` לפי דבריו) והחזר את `worker_url` שחזר מהכלי (`/app/avidan/dry-move-form?b=...` או `/app/avidan/move-forms?kind=calf&b=...`). **אסור בהחלט** לעטוף את `/app/avidan/move-forms` ב־`save_farm_custom_app` (זה מציג אצוות ישנות מימים קודמים!), ואסור להבטיח שידור העברות קבוצות לנעה.\n"
            "לשינוי הגדרות מיידי באפליקציות אבידן (`update_farm_app_settings`), השתמש במפתחות המדויקים:\n"
            "• `avidan_calf_view`: `title`, `subtitle`, `visible_columns`, `extra_columns`, `hidden_columns`, `column_labels`, `thresholds.serum_brix_min`, `thresholds.colostrum_delay_max_min`\n"
            "• `avidan_adg`: `title`, `thresholds.target_adg_lo`, `thresholds.target_adg_hi`, `thresholds.heavy_birth_kg`\n"
            "• `avidan_colostrum`: `title`, `thresholds.good_brix`, `thresholds.serum_brix_min`\n"
            "• `avidan_dry_move`: `dry_group_cap`, `rules` (`g5_to_6_min/max`, `g5b_to_5_min/max`, `g7_to_6_min/max`, `g7_to_5_min/max/max_batch`, `g9_to_8_months`, `g10_to_9_months`, `g12_to_10_months`, `g14_to_12_days`, `g15_to_14_days`)."
        )
    if studio_mode:
        sys_parts.append(
            "מצב סטודיו פעיל: בעת בניית/עדכון דף מותאם, בדוק `list_farm_custom_apps` ושמור דרך `save_farm_custom_app` והחזר `/app/custom/{farm_id}/{slug}`."
        )
    ctx_block = _format_app_context_prompt(app_context)
    if ctx_block:
        sys_parts.append(ctx_block)
    if (channel or "").strip().lower() == "whatsapp":
        sys_parts.append("ערוץ WhatsApp: ענה בבולטים קצרים (*כותרת:* ערך) בלי טבלאות רחבות.")
    if user_role == "super_admin":
        sys_parts.append("הרשאת super_admin: ניתן לתשאל כל רפת (`farm_id` / `target_farm`), לשגר משימות מרחוק ולקרוא קוד בקאי-II.")
    elif user_role not in ("farm_admin",):
        sys_parts.append(
            "משתמש צפייה/צוות (לא מנהל): נסח תשובות בשפה רפתנית פשוטה. אל תציג שמות טבלאות, עמודות, סטטוסים או קודי שגיאה טכניים "
            "(כגון `noa_treatment_outbox`, `pending`, `write_stage`) — תרגם אותם לשפת המשתמש המובנת."
        )
    eff_lang = resolve_chat_language(lang, q_text)
    lang_inst = _build_language_instruction(eff_lang)
    if lang_inst:
        sys_parts.append(lang_inst)
    if summary:
        sys_parts.append(f"סיכום מצטבר של השיחה המוקדמת:\n{summary}")

    # Resolve explicit message-number references like "הודעה #94" / "#94" directly from session history
    referenced_msgs_blob = ""
    ref_nums = [int(m) for m in re.findall(r"(?:הודעה|מספר|תשובה)\s*#?(\d{1,4})\b", q_text)]
    if ref_nums and all_msgs:
        ref_lines: list[str] = []
        seen_idx: set[int] = set()
        for rn in ref_nums[:4]:
            if 1 <= rn <= len(all_msgs) and rn not in seen_idx:
                seen_idx.add(rn)
                rm = all_msgs[rn - 1]
                r_lbl = "משתמש" if rm.get("role") == "user" else "בקאי"
                ref_lines.append(f"[הודעה #{rn} · {r_lbl}]:\n{str(rm.get('content') or '')[:2000]}")
        if ref_lines:
            referenced_msgs_blob = "\n\n".join(ref_lines)
            sys_parts.append("=== הודעות ספציפיות מהשיחה שהמשתמש הפנה אליהן ===\n" + referenced_msgs_blob)

    recent_base_idx = max(0, len(all_msgs) - len(recent_msgs))
    recent_history_lines: list[str] = []
    for i, rm in enumerate(recent_msgs[-10:]):
        msg_num = recent_base_idx + (len(recent_msgs) - min(len(recent_msgs), 10)) + i + 1
        r_lbl = "משתמש" if rm.get("role") == "user" else "בקאי"
        snippet = str(rm.get("content") or "").strip()[:1200]
        if rm.get("role") != "user":
            trace = _format_tool_trace_hebrew(rm.get("tool_calls"))
            if trace:
                snippet = f"{snippet} {trace}".strip()
        recent_history_lines.append(f"[#{msg_num} · {r_lbl}]: {snippet}")
    recent_history_blob = "\n".join(recent_history_lines)

    system_prompt = "\n\n".join(sys_parts)

    raw_decls = list(TOOL_DECLARATIONS[0]["functionDeclarations"]) + _V2_EXTRA_TOOL_DECLS
    if user_role == "super_admin" and allowed_tools is None:
        raw_decls = raw_decls + list(_SUPER_ADMIN_TOOL_DECLS)
    raw_decls = _filter_v2_tool_declarations(raw_decls, str(farm_id), str(user_role or ""), is_main_global)
    if allowed_tools is not None:
        raw_decls = [d for d in raw_decls if d.get("name") in allowed_tools]
    openai_tools = _convert_tools_to_openai(raw_decls)

    from backend.avidan_apps_api import run_avidan_generate_move_batch
    from backend.chat_vet_tools import analyze_cow_health_and_fpr, check_farm_data_freshness
    from backend.repro_analytics import analyze_reproduction_and_calving_stats
    from backend.research_engine import fetch_web_page, web_search

    def _tool_generate_avidan_move_batch(
        kind: str = "dry",
        publish: bool = True,
        sections: list[str] | None = None,
        exclude_cows: list[str] | None = None,
        group_adjustments: dict[str, int] | None = None,
        respect_dry_cap: bool = True,
        batch_id: str | None = None,
        farm_id: str = "155100",
    ) -> dict[str, Any]:
        if str(farm_id).strip() != "155100":
            return {"error": "כלי יצירת אצוות ההעברות זמין לרפת אבידן (155100) בלבד."}
        return run_avidan_generate_move_batch(
            kind=kind,
            dry_run=(not bool(publish)),
            batch_id=batch_id,
            replace_existing=True,
            sections=sections,
            exclude_cows=exclude_cows,
            group_adjustments=group_adjustments,
            respect_dry_cap=bool(respect_dry_cap),
        )

    _is_admin_role = str(user_role or "") in ("super_admin", "farm_admin")

    def _scoped_search_chat_memory(
        query: str = "",
        cow_tag: str = "",
        limit: int = 12,
        farm_id: str = farm_id,
    ) -> dict[str, Any]:
        if not _is_admin_role and not owner_key:
            return {"farm_id": farm_id, "matches_found": 0, "messages": [], "note": "scoped_empty"}
        return search_chat_memory(
            query=query,
            cow_tag=cow_tag,
            limit=limit,
            farm_id=farm_id,
            owner_key=(None if _is_admin_role else str(owner_key)),
            include_legacy=_is_admin_role,
        )

    local_tools = dict(TOOLS_MAP)
    local_tools["get_farm_schema"] = get_farm_schema
    local_tools["get_herd_yield_and_pregnancy"] = get_herd_yield_and_pregnancy
    local_tools["check_farm_data_freshness"] = check_farm_data_freshness
    local_tools["analyze_cow_health_and_fpr"] = analyze_cow_health_and_fpr
    local_tools["analyze_reproduction_and_calving_stats"] = analyze_reproduction_and_calving_stats
    local_tools["generate_avidan_move_batch"] = _tool_generate_avidan_move_batch
    local_tools["search_chat_memory"] = _scoped_search_chat_memory
    local_tools["save_farm_knowledge"] = save_farm_knowledge
    local_tools["recall_farm_knowledge"] = recall_farm_knowledge
    local_tools["ui_navigate_cow"] = ui_navigate_cow
    local_tools["get_cow_mating_explanation"] = get_cow_mating_explanation
    local_tools["insem_add_cow"] = insem_add_cow
    local_tools["insem_remove_cow"] = insem_remove_cow
    local_tools["insem_override_bull"] = insem_override_bull
    local_tools["web_search"] = web_search
    local_tools["fetch_web_page"] = fetch_web_page
    local_tools["run_farm_read_sql"] = _run_sql_with_column_hints

    v2_read_tools = set(_READ_DATA_TOOLS) | {
        "get_farm_schema",
        "get_herd_yield_and_pregnancy",
        "check_farm_data_freshness",
        "analyze_cow_health_and_fpr",
        "analyze_reproduction_and_calving_stats",
    "generate_avidan_move_batch",
        "search_chat_memory",
        "recall_farm_knowledge",
        "get_cow_mating_explanation",
        "web_search",
        "fetch_web_page",
        "search_animals",
        "get_daily_tasks",
        "get_cattleeye_lameness_and_bcs",
        "get_afimilk_live_alerts",
        "list_reference_tables",
        "lookup_reference_table",
        "get_milk_drop_alerts",
        "list_farm_custom_apps",
        "get_farm_custom_app",
        "get_farm_app_settings",
        "get_avidan_reports_data",
        "list_farm_access_codes",
    }
    v2_write_action_tools = set(_ACTION_TOOLS) | _INSEM_MUTATION_TOOLS | {
        "create_report_document",
        "save_farm_knowledge",
        "manage_noa_research_preset",
        "ui_navigate_cow",
        "create_farm_login_link",
        "generate_avidan_move_batch",
    }

    messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    messages.extend(_build_openai_history(recent_msgs))

    if clean_atts:
        user_content: list[dict[str, Any]] = [{"type": "text", "text": q_text}]
        for att in clean_atts:
            user_content.extend(_extract_attachment_prompt_parts(att))
        messages.append({"role": "user", "content": user_content})
    else:
        messages.append({"role": "user", "content": q_text})

    is_ui_complaint = any(k in q_text for k in (
        "עדיין", "אין קישור", "לא מופיע כקישור", "לא נפתח", "חלון קופץ", "לא עובד", "לא מתוקן",
        "שבור", "לא תקין", "מציג שגיאה", "Not Found", "קישור לפורטל", "כפתור פורטל", "עדיין שם",
    ))
    is_bug_code_q = any(k in q_text for k in (
        "למה נוצר", "למה קרה", "למה נשלח", "למה הוזן", "למה האפליקציה", "שלא יקרה שוב", "לתקן את האפליקציה", "באג",
    ))

    deadline = time.monotonic() + (float(deadline_sec) if deadline_sec is not None else V2_TOTAL_DEADLINE_SEC)
    tools_used: list[str] = []
    successful_writes: list[str] = []
    ui_actions: list[dict[str, Any]] = []
    seen_calls: set[tuple[str, str]] = set()
    observed_tool_chunks: list[str] = []
    verify_nudged = False
    honesty_nudged = False
    answer_text = ""
    recoverable = False
    critic_verified = False
    provider_used = None
    model_used = None

    def _run_two_pass_critic(draft: str, obs_blob: str) -> tuple[str, bool]:
        """Second-pass verifier comparing draft numbers, cows, actions, and URLs against tool output + session history."""
        has_outgoing_url = bool(re.search(r"(?:https?://|/(?:app|api|chat)/)[^\s)\"'>]+", draft))
        has_num_claim = bool(_NUMERIC_DATA_CLAIM_RE.search(draft))
        has_act_claim = _has_positive_action_claim(draft)
        # Skip Critic on pure conversational/formatting edits from history when no tools were used and no data/action claims exist
        # (all outgoing BakAI URLs are independently live-verified by _verify_bakai_url_and_code in _postprocess_answer).
        if not tools_used and not has_num_claim and not has_act_claim and not is_ui_complaint and not successful_writes:
            return draft, True
        needs_critic = (bool(tools_used) or has_outgoing_url) and (
            has_num_claim
            or has_act_claim
            or has_outgoing_url
            or is_ui_complaint
            or bool(successful_writes)
        )
        if not needs_critic or (deadline - time.monotonic()) < 6.5:
            return draft, bool(tools_used)

        _emit({"type": "status", "text": "מאמת נתונים ומוודא אפס המצאות..."})
        critic_cands = _select_critic_candidates(candidates, model_used)

        history_ctx = ""
        if referenced_msgs_blob:
            history_ctx += f"הודעות שהמשתמש הפנה אליהן במפורש:\n{referenced_msgs_blob[:4000]}\n\n"
        if recent_history_blob:
            history_ctx += f"היסטוריית השיחה האחרונה (משק {farm_label}, farm_id={farm_id}):\n{recent_history_blob[:6000]}\n\n"

        critic_prompt = (
            "אתה מבקר אימות קשיח (Critic) של בקאי-II. השווה את טיוטת התשובה לפלטי הכלים האמיתיים ולהיסטוריית השיחה האחרונה.\n"
            f"משק פעיל ידוע: {farm_label} (farm_id={farm_id})\n"
            f"שאלת המשתמש: {q_text}\n\n"
            f"{history_ctx}"
            f"כלים שהופעלו בתור זה: {', '.join(tools_used) or 'ללא (המשך ישיר משיחה קודמת)'}\n"
            f"פלטי הכלים המאומתים:\n{obs_blob[:24000]}\n\n"
            f"טיוטת התשובה:\n{draft[:5000]}\n\n"
            "בדוק בקפדנות:\n"
            "1. האם כל מספר פרה (#), כמות, אחוז, תאריך או סף בטיוטה מופיע בפועל בפלט הכלים או בהיסטוריית השיחה האחרונה?\n"
            "2. האם הטיוטה טוענת שביצעה פעולת כתיבה (או פרמטר כמו minimal=true) שלא מופיעה כ-ok ב-tool_output?\n"
            "3. קישורים רשמיים של https://bakai-ii-cloud.onrender.com עבור המשק הנוכחי, קישורים חיצוניים שחזרו מתוצאות web_search/fetch_web_page, או קישורים שכבר הופיעו בהיסטוריית השיחה (כולל עריכה שלהם לפי בקשת המשתמש, כגון הסרת ?code=...) הם חוקיים ומאומתים — אסור לפסול אותם ואסור לטעון 'חסר לי מידע' כשהמידע קיים בפלטי הכלים או בהיסטוריית השיחה!\n"
            "4. האם חסר ציון כנה כאשר נתון מבוקש באמת לא קיים לא בפלט הכלים ולא בהיסטוריית השיחה?\n"
            "5. אל תקצר, אל תרדד ואל תשכתב תשובה מפורטת ומקצועית כל עוד כל המספרים והעובדות בה מגובים. החזר ok=false אך ורק כשנמצאה שגיאה עובדתית ברורה, המצאה, או סתירה ממשית לפלט הכלים.\n\n"
            "החזר אך ורק JSON חוקי:\n"
            '{"ok": true|false, "issues": ["..."], "revised_answer": "תשובה מתוקנת בעברית נקייה אם ok=false, אחרת ריק"}'
        )
        c_msg, _, _, c_err = _call_openai_compat(
            critic_cands,
            [{"role": "user", "content": critic_prompt}],
            tools=None,
            deadline=min(deadline, time.monotonic() + 12.0),
            temperature=0.0,
        )
        if c_err or not c_msg:
            return draft, True
        raw_c = str(c_msg.get("content") or "").strip()
        raw_c = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_c, flags=re.S).strip()
        try:
            parsed = json.loads(raw_c)
            if isinstance(parsed, dict) and parsed.get("ok") is False:
                rev = str(parsed.get("revised_answer") or "").strip()
                if len(rev) >= 20:
                    logger.info("chat_engine_v2 critic revised answer (issues=%s)", parsed.get("issues"))
                    return rev, True
        except Exception:
            pass
        return draft, True

    def _synthesize_current_question() -> str:
        if not tools_used:
            return ""
        synth_msgs = list(messages) + [{
            "role": "user",
            "content": (
                f"ענה כעת אך ורק לשאלה האחרונה של המשתמש: \"{q_text}\"\n"
                "הסתמך על פלטי הכלים שנשלפו בתור זה בלבד. אם נתון מסוים אינו מופיע — אמור ביושר שאינו מופיע בלי להמציא מספרים."
            ),
        }]
        s_msg, _, _, _ = _call_openai_compat(
            candidates,
            synth_msgs,
            tools=None,
            deadline=time.monotonic() + 18.0,
            temperature=0.2,
            use_reasoning=True,
        )
        return str((s_msg or {}).get("content") or "").strip()

    try:
        for _step in range(V2_MAX_TOOL_ROUNDS):
            if time.monotonic() >= deadline - 4.0:
                answer_text = _synthesize_current_question()
                if not answer_text:
                    answer_text = _FRIENDLY_ERROR_MSG
                    recoverable = True
                break

            _emit({"type": "status", "text": "מנסח תשובה מהנתונים..." if tools_used else "קורא את הבקשה ומנתח..."})
            msg, used_pid, used_mod, err = _call_openai_compat(
                candidates,
                messages,
                tools=openai_tools,
                deadline=deadline,
                temperature=0.2,
                use_reasoning=True,
            )
            if used_pid:
                provider_used = used_pid
                model_used = used_mod
            if err or not msg:
                answer_text = _synthesize_current_question()
                if not answer_text:
                    answer_text = _FRIENDLY_ERROR_MSG
                    recoverable = True
                break

            messages.append(msg)
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                candidate = str(msg.get("content") or "").strip()
                if not candidate:
                    answer_text = _FRIENDLY_ERROR_MSG
                    recoverable = True
                    break

                has_read = any(t in v2_read_tools for t in tools_used)
                has_write = len(successful_writes) > 0

                # Guard 1: Zero data tools called yet claiming unverified cow tags/herd counts, blind denial ("אין גישה"), or replying to broken-page complaint without inspecting
                if not has_read and not has_write and not verify_nudged:
                    if (
                        any(p in candidate for p in _BLIND_DENIAL_PHRASES)
                        or _is_ungrounded_farm_claim(candidate, q_text, f"{recent_history_blob}\n{referenced_msgs_blob}")
                        or (is_ui_complaint and not tools_used)
                    ):
                        verify_nudged = True
                        messages.append({
                            "role": "user",
                            "content": (
                                "אימות חובה: הפעל כעת כלי בדיקה אמיתי (נתוני רפת / `get_farm_custom_app` / `list_farm_custom_apps` / זיכרון שיחות) "
                                "כדי לבדוק מה קיים בפועל לפני מתן תשובה."
                            ),
                        })
                        continue

                # Guard 2: Strict honesty against fake actions, unverified identifiers, unverified BakAI URLs, or code guesses
                candidate, v2_turn_suggestions = extract_and_strip_suggestions(candidate)
                observed_blob = "\n".join(observed_tool_chunks)
                violation = _check_response_honesty(
                    candidate,
                    is_ui_or_repeat_complaint=is_ui_complaint,
                    has_action_tool=has_write,
                    is_bug_or_code_fix_q=(is_bug_code_q and user_role != "super_admin"),
                    observed_tool_text=observed_blob,
                )
                if not violation:
                    from backend.ai_agent import _verify_bakai_url_and_code

                    cand_urls = sorted(set(re.findall(
                        r"https?://bakai-ii-cloud\.onrender\.com[^\s)\"'>\]`<]+|/(?:app|chat|cow|portal-advanced)[^\s)\"'>\]`<]*",
                        candidate,
                    )))
                    for bu in cand_urls[:8]:
                        ok_u, err_u = _verify_bakai_url_and_code(bu)
                        if not ok_u:
                            violation = f"invalid_bakai_url:{bu} ({err_u})"
                            break
                if not violation and _has_positive_action_claim(candidate) and not has_write:
                    violation = "false_action_claim"
                if violation:
                    if not honesty_nudged:
                        honesty_nudged = True
                        messages.append({
                            "role": "user",
                            "content": (
                                f"תיקון אמינות ({violation}): אסור להמציא פעולה שלא בוצעה, אסור לנחש כתובת URL (להנפקת קישור כניסה/כרטיס פרה/אפליקציה הפעל `create_farm_login_link` עם `cow_tag` / `target` / `custom_slug`!), "
                                "ואסור לצטט שמות טבלאות או מספרים שלא חזרו מהכלים. נסח מחדש תשובה מדויקת וכנה לחלוטין על בסיס פלטי הכלים בלבד."
                            ),
                        })
                        continue
                    answer_text = (
                        "איני יכול לבצע פעולה שאין לה כלי מתאים או לקבוע מה גרם לתקלה בקוד האפליקציה מתוך הצ'אט. "
                        "אוכל למסור רק נתונים מאומתים מתוך מסד הנתונים, הדוחות השמורים או היסטוריית השיחות."
                    )
                    break

                answer_text, critic_verified = _run_two_pass_critic(candidate, observed_blob)
                break

            for tc in tool_calls:
                tc_id = str(tc.get("id") or f"call_{len(tools_used)}")
                fn_obj = tc.get("function") or {}
                fn_name = str(fn_obj.get("name") or "")
                raw_args = fn_obj.get("arguments") or "{}"
                try:
                    fn_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except Exception:
                    fn_args = {}
                if not isinstance(fn_args, dict):
                    fn_args = {}

                _missing_main_farm = False
                if user_role == "super_admin":
                    req_farm = fn_args.get("farm_id") or fn_args.get("target_farm")
                    if fn_name not in _SUPER_ADMIN_ONLY_TOOLS:
                        if req_farm and str(req_farm).upper() != "MAIN":
                            try:
                                from backend.cloud_ops import resolve_target_farm

                                fn_args["farm_id"] = resolve_target_farm(
                                    str(req_farm),
                                    default_farm_id=("0320013" if is_main_global else farm_id),
                                )
                            except Exception:
                                if is_main_global:
                                    _missing_main_farm = True
                                else:
                                    fn_args["farm_id"] = farm_id
                        elif is_main_global:
                            _missing_main_farm = True
                        else:
                            fn_args["farm_id"] = farm_id
                    elif not is_main_global and not fn_args.get("farm_id"):
                        fn_args["farm_id"] = farm_id
                else:
                    fn_args["farm_id"] = farm_id

                if allowed_tools is not None and fn_name not in allowed_tools:
                    result = {"error": "כלי זה אינו מותר בממשק שירות לקריאה בלבד."}
                elif fn_name in _SUPER_ADMIN_ONLY_TOOLS and user_role != "super_admin":
                    result = {"error": "Tool restricted to super_admin"}
                elif fn_name in _FARM_BUILDER_ADMIN_TOOLS and user_role not in ("farm_admin", "super_admin"):
                    _role_he = {
                        "farm_viewer_ai": "צפייה וצ'אט בלבד",
                        "farm_worker": "עובד רפת",
                    }.get(str(user_role or ""), str(user_role or "לא מזוהה"))
                    result = {"error": (
                        f"פעולה זו מותרת למנהל הרפת בלבד. המשתמש המחובר כרגע במכשיר זה הוא בהרשאת '{_role_he}' "
                        "(ככל הנראה נפתח במכשיר קישור התחברות של משתמש אחר, וההתחברות הוחלפה). "
                        "יש להתחבר מחדש במכשיר עם קוד המנהל ואז לחזור על הבקשה."
                    )}
                elif fn_name in _INSEM_MUTATION_TOOLS and user_role == "farm_viewer_ai":
                    result = {"error": "משתמש צפייה בלבד אינו מורשה לשנות את תור המזריע."}
                elif fn_name == "generate_avidan_move_batch" and user_role not in ("farm_admin", "super_admin"):
                    result = {"error": "יצירת אצוות העברות מותרת למנהל הרפת בלבד."}
                elif _missing_main_farm:
                    result = {"error": "במצב MAIN יש לציין farm_id (למשל '0320013' או '155100')."}
                else:
                    sig = (fn_name, json.dumps(fn_args, sort_keys=True, ensure_ascii=False, default=str))
                    if sig in seen_calls:
                        result = {"notice": "כלי זה כבר רץ עם אותם פרמטרים. השתמש בנתונים שכבר חזרו וענה כעת."}
                    else:
                        seen_calls.add(sig)
                        tools_used.append(fn_name)
                        label = _V2_TOOL_LABELS.get(fn_name) or _TOOL_STATUS_LABELS.get(fn_name, "בודק נתונים במערכת...")
                        _emit({"type": "status", "text": label})
                        fn = local_tools.get(fn_name)
                        if fn is None:
                            result = {"error": f"Unknown tool: {fn_name}"}
                        else:
                            try:
                                if fn_name in ("save_farm_custom_app", "rollback_farm_custom_app", "update_farm_app_settings", "rollback_farm_app_settings", "save_farm_schedule", "insem_add_cow"):
                                    fn_args.setdefault("_actor_label", "סוכן הרפת")
                                if fn_name == "save_farm_schedule" and session_id:
                                    fn_args.setdefault("target_session_id", str(session_id))
                                result = fn(**fn_args)
                            except Exception as exc:
                                logger.warning("V2 tool %s failed on farm %s: %s", fn_name, farm_id, exc)
                                result = {"error": str(exc)}

                safe_res = _json_safe(result)
                if fn_name in v2_write_action_tools and isinstance(safe_res, dict) and not safe_res.get("error") and safe_res.get("ok", True) is not False:
                    successful_writes.append(fn_name)
                if isinstance(safe_res, dict) and isinstance(safe_res.get("ui_action"), dict):
                    act = safe_res["ui_action"]
                    if act not in ui_actions:
                        ui_actions.append(act)
                res_json = json.dumps(safe_res, ensure_ascii=False, default=str)
                observed_tool_chunks.append(res_json[:24000])
                if len(res_json) > 36000:
                    res_json = res_json[:36000] + ' ...[truncated]"}'
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "content": res_json,
                })
        else:
            answer_text = _synthesize_current_question()
            if not answer_text:
                answer_text = _FRIENDLY_ERROR_MSG
                recoverable = True
    except Exception as exc:
        logger.exception("ask_bakai_chat_v2 failed cleanly on farm %s: %s", farm_id, exc)
        answer_text = _FRIENDLY_ERROR_MSG
        recoverable = True

    v2_suggestions: list[dict[str, str]] = locals().get("v2_turn_suggestions") or []
    if answer_text:
        answer_text, more_sug = extract_and_strip_suggestions(answer_text)
        if more_sug:
            v2_suggestions = more_sug
    if (channel or "").strip().lower() == "whatsapp":
        v2_suggestions = []

    if not recoverable and answer_text:
        answer_text = _postprocess_answer(answer_text, farm_id, q_text, tools_used, allow_side_effects=(not stateless))

    bot_seq: int | None = None
    bot_created_at: str | None = None
    msg_count = 0
    title_out = q_text[:60]

    if not stateless:
        conn = _get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO chat_messages (session_id, role, content, tool_calls) VALUES (%s::uuid, 'assistant', %s, %s) RETURNING seq, created_at",
                    (session_id, answer_text, Json(tools_used) if tools_used else None),
                )
                _b_row = cur.fetchone()
                bot_seq = int(_b_row["seq"])
                bot_created_at = _b_row["created_at"].isoformat() if isinstance(_b_row.get("created_at"), datetime) else None
                cur.execute(
                    "UPDATE chat_sessions SET title = COALESCE(NULLIF(title, ''), %s), updated_at = NOW() WHERE session_id = %s::uuid",
                    (q_text[:60], session_id),
                )
                cur.execute("SELECT COUNT(*) AS cnt FROM chat_messages WHERE session_id = %s::uuid", (session_id,))
                msg_count = cur.fetchone()["cnt"]
                cur.execute("SELECT title FROM chat_sessions WHERE session_id = %s::uuid", (session_id,))
                title_row = cur.fetchone()
                if title_row and title_row.get("title"):
                    title_out = title_row["title"]
            conn.commit()
        finally:
            conn.close()

    out_payload = {
        "session_id": session_id,
        "title": title_out,
        "answer": answer_text,
        "tools_used": tools_used,
        "ui_actions": [] if stateless else ui_actions,
        "suggestions": [] if (stateless or recoverable) else v2_suggestions,
        "message_count": msg_count,
        "user_seq": user_seq,
        "user_created_at": user_created_at,
        "seq": bot_seq,
        "created_at": bot_created_at,
        "recoverable": recoverable,
        "retry_question": q_text if recoverable else None,
        "engine": "v2",
        "provider": provider_used,
        "model": model_used,
        "verified": critic_verified,
        "stateless": stateless,
        "lang": resolve_chat_language(lang, q_text),
    }
    if on_event and answer_text and not recoverable:
        step = 120
        for i in range(0, len(answer_text), step):
            _emit({"type": "chunk", "text": answer_text[i:i + step]})
    _emit({"type": "done", "payload": {"farm_id": farm_id, "question": question, **out_payload}})
    return out_payload
