# NOA Reference & System Tables Export Robot — Handoff (BakAI-II)

תיקייה זו מכילה עותק נקי של רובוט הייצוא הגנרי לטבלאות עזר וטבלאות מערכת מתוכנת נעה (NOA), המיועד להקמת רפת חדשה, ריצה חודשית, או ריצה לפי דרישה.

## 1. קבצים בתיקייה
- `Bakai2_GenericExport.ps1` — רובוט הייצוא הגנרי (UTF-8 עם BOM). טוען את התלויות המשותפות (`Bakai2_Paths.ps1`, `Bakai2_HerdData.ps1 -AsLibrary`, `NOA_RobotCore.ps1`) מתיקיית האב `edge_agent\robot_runner\`.
- `noa_tables_catalog.json` — קטלוג מלא של 26 טבלאות (9 טבלאות תפריט ישירות + 17 טבלאות מערכת מתוך מסך `10186`).
- `HANDOFF.md` — מסמך מסירה זה.

---

## 2. רשימת הטבלאות בקטלוג (`noa_tables_catalog.json`)

פורמט שם הקובץ האחיד לכל טבלה: `noa_ref_<table_key>_yyyyMMdd_HHmmss.xlsx` (נשמר ל-`C:\BakAI2_Data\exports\noa\`).

### א. טבלאות תפריט ישירות (WM_COMMAND ישיר)
| מפתח (`table_key`) | שם בקטלוג | שם בעברית בנעה | `WM_COMMAND` | קידומת קובץ מיוצא |
|---|---|---|---|---|
| `groups` | `Groups` | טבלת קבוצות | `10013` | `noa_ref_groups_*.xlsx` |
| `affiliation_groups` | `AffiliationGroups` | קבוצות שיוך | `10017` | `noa_ref_affiliation_groups_*.xlsx` |
| `treatments_spec` | `TreatmentsSpec` | מפרט טיפולים | `10033` | `noa_ref_treatments_spec_*.xlsx` |
| `vaccines_spec` | `VaccinesSpec` | מפרט חיסונים | `10044` | `noa_ref_vaccines_spec_*.xlsx` |
| `reporting_protocols` | `ReportingProtocols` | פרוטוקולי דיווח | `10045` | `noa_ref_reporting_protocols_*.xlsx` |
| `sync_protocols` | `SyncProtocols` | פרוטוקולי סינכרון | `10046` | `noa_ref_sync_protocols_*.xlsx` |
| `feeds` | `FeedsList` | רשימת מזונות | `10081` | `noa_ref_feeds_*.xlsx` |
| `suppliers` | `SuppliersCustomers` | ספקים/לקוחות | `10182` | `noa_ref_suppliers_*.xlsx` |
| `employees` | `Employees` | רשימת עובדים | `10183` | `noa_ref_employees_*.xlsx` |

### ב. טבלאות מערכת (מתוך `WM_COMMAND 10186` — "רשימת טבלאות המערכת (54 טבלאות)")
הניווט מתבצע ע"י פתיחת `10186`, סינון בתיבת `שם טבלה:` לפי השם הקצר (ללא המילה "טבלת"), ודאבל-קליק פיזי שאינו תלוי רזולוציה/מיקום (`GetWindowRect` של ה-`pbdw`, מרכז רוחב, `Top + 36px`).

| מפתח (`table_key`) | שם בקטלוג | מחרוזת סינון בנעה (`system_table`) | קוד טבלה בנעה | קידומת קובץ מיוצא |
|---|---|---|---|---|
| `breeds` | `Breeds` | `גזעים` | `804` | `noa_ref_breeds_*.xlsx` |
| `bulls` | `Bulls` | `פרים` | `806` | `noa_ref_bulls_*.xlsx` |
| `inseminators` | `Inseminators` | `מזריעים` | `807` | `noa_ref_inseminators_*.xlsx` |
| `insem_reasons` | `InsemSubmitReasons` | `סיבות הגשה למזריע` | `808` | `noa_ref_insem_reasons_*.xlsx` |
| `insem_codes` | `InseminatorCodes` | `קודי מזריע` | `809` | `noa_ref_insem_codes_*.xlsx` |
| `heat_types` | `HeatTypes` | `סוגי דרישה` | `815` | `noa_ref_heat_types_*.xlsx` |
| `calving_types` | `CalvingTypes` | `אופן המלטה` | `816` | `noa_ref_calving_types_*.xlsx` |
| `exit_reasons` | `ExitReasons` | `סיבות יציאה` | `817` | `noa_ref_exit_reasons_*.xlsx` |
| `exit_methods` | `ExitMethods` | `אופן יציאה` | `818` | `noa_ref_exit_methods_*.xlsx` |
| `vets` | `Vets` | `רופאים` | `819` | `noa_ref_vets_*.xlsx` |
| `calf_status` | `CalfStatus` | `מצב ולד` | `821` | `noa_ref_calf_status_*.xlsx` |
| `vet_call_reasons` | `VetCallReasons` | `סיבות זימון לרופא` | `825` | `noa_ref_vet_call_reasons_*.xlsx` |
| `events_catalog` | `EventsCatalog` | `ארועים` | `830` | `noa_ref_events_catalog_*.xlsx` |
| `diagnoses` | `MedicalDiagnoses` | `אבחנות רפואיות` | `875` | `noa_ref_diagnoses_*.xlsx` |
| `medicines` | `Medicines` | `תרופות` | `877` | `noa_ref_medicines_*.xlsx` |
| `bacteriology` | `BacteriologyCodes` | `קודים בקטריולוגים` | `903` | `noa_ref_bacteriology_*.xlsx` |
| `medical_treatments` | `MedicalTreatments` | `טיפולים רפואיים` | `910` | `noa_ref_medical_treatments_*.xlsx` |

---

## 3. דוגמת כותרות עמודות שנמדדו בפועל מ-Excel

- **`noa_ref_groups` (הגדרת רשימת קבוצות — 12 שורות, 13 עמודות):**
  `קוד קבוצה`, `שם קבוצה`, `מספר ראשים`, `שלוחה 1`, `שלוחה 2`, `סוג סככה`, `צפיפות מירבית (מ"ר לראש)`, `שטח סככה כולל מדרך במ"ר`, `אורך אבוס במטר`, `אורך שקתות במטר`, `קבוצת יבשות`, `קבוצה חיצונית`, `קבוצת פיטום`
- **`noa_ref_medicines` (טבלת תרופות, קוד 877 — 819 שורות, 10 עמודות):**
  `קוד תרופה`, `שם תרופה`, `מארז`, `גודל/נפח`, `יחמ"ד`, `ימי המתנה חלב`, `ימי המתנה בשר`, `קבוצה`, `בשימוש רפתן`, `זמין לשימוש`
- **אינדקס 54 טבלאות המערכת (`10186` — 56 שורות, 2 עמודות):**
  `קוד`, `שם טבלה`

*(שאר 24 הטבלאות בקטלוג עדיין לא יוצאו בפועל; כותרותיהן יתקבלו בהרצת `-All`.)*

---

## 4. תלויות ואופן הרצה
- **תלויות משותפות (בתיקיית האב `edge_agent\robot_runner\`):** `Bakai2_Paths.ps1`, `Bakai2_HerdData.ps1`, `NOA_RobotCore.ps1`.
- **הגדרות נתיבים:** נקראות אוטומטית מ-`C:\BakAI2_Data\config\farm_identity.json` (ניתן לדרוס עם `-ConfigPath`, משתנה הסביבה `BAKAI_CONFIG`, או `-ExportDir`).
- **בטיחות:** חלון אזהרה אדום (`TopMost`) פתוח עד סגירת אקסל, hook מקלדת/עכבר של הליבה פעיל (אין לגעת במחשב בזמן ריצה), והלוג מועתק ללוח (`Set-Clipboard`) ב-`finally`.
- **פקודות הרצה:**
  ```powershell
  # ייצוא טבלה אחת מהקטלוג
  powershell -NoProfile -ExecutionPolicy Bypass -File "edge_agent\robot_runner\ref_tables\Bakai2_GenericExport.ps1" -Table Medicines

  # ייצוא כל 26 הטבלאות בקטלוג ברצף (הקמת רפת / ריצה חודשית)
  powershell -NoProfile -ExecutionPolicy Bypass -File "edge_agent\robot_runner\ref_tables\Bakai2_GenericExport.ps1" -All

  # ייצוא טבלת מערכת אד-הוק לפי שם קצר
  powershell -NoProfile -ExecutionPolicy Bypass -File "edge_agent\robot_runner\ref_tables\Bakai2_GenericExport.ps1" -SystemTable "רופאים" -Prefix noa_ref_vets
  ```

---

## 5. מיקום הקבצים שכבר יוצאו בפועל במחשב
הקבצים יוצאו ל-`C:\BakAI2_Data\exports\noa\` וכבר נאספו ואומתו ע"י סוכן הקצה (`bakai_edge_agent.py`) אל `C:\BakAI2_Data\queue\verified\`:
- `C:\BakAI2_Data\queue\verified\NOA_EXPORT__20261211_165713__noa_ref_groups_20261211_165505.xlsx` (`noa_ref_groups`, 12 שורות)
- `C:\BakAI2_Data\queue\verified\NOA_EXPORT__20261211_171648__noa_ref_medicines_20261211_171231.xlsx` (`noa_ref_medicines`, 819 שורות)
- `C:\BakAI2_Data\queue\verified\NOA_EXPORT__20261211_165713__noa_ref_inseminators_20261211_165613.xlsx` (אינדקס 54 טבלאות המערכת מהבדיקה המקדימה)
