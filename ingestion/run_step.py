import datetime
import os
from pathlib import Path
import subprocess
import sys

# הגדרות נתיבים
BASE_DIR = Path(__file__).resolve().parent
LOGS_DIR = BASE_DIR / "logs"
CHANGELOG_FILE = BASE_DIR / "CHANGELOG.md"
STATE_FILE = BASE_DIR / "PROJECT_STATE.md"


def copy_to_clipboard(text: str):
    """מעתיק טקסט ללוח (Clipboard) ב-Windows ללא ספריות חיצוניות"""
    try:
        process = subprocess.Popen(["clip"], stdin=subprocess.PIPE, shell=True)
        process.communicate(input=text.encode("utf-16le"))
    except Exception as e:
        print(f"⚠️ לא הצלחתי להעתיק ללוח: {e}")


def run_git_sync(commit_message: str):
    """מבצע add, commit ו-push ל-GitHub"""
    try:
        subprocess.run(["git", "add", "."], cwd=BASE_DIR, check=True)
        # בדיקה אם יש שינויים לפני commit כדי למנוע שגיאה
        status = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=BASE_DIR,
            capture_output=True,
            text=True,
        )
        if status.stdout.strip():
            subprocess.run(
                ["git", "commit", "-m", commit_message], cwd=BASE_DIR, check=True
            )
            subprocess.run(["git", "push"], cwd=BASE_DIR, check=True)
            print("✅ הקוד והתיעוד סונכרנו בהצלחה ל-GitHub.")
        else:
            print("ℹ️ אין שינויים חדשים לדחיפה ל-GitHub.")
    except subprocess.CalledProcessError as e:
        print(f"❌ שגיאה בסנכרון GitHub: {e}")
    except FileNotFoundError:
        print("❌ פקודת git לא נמצאה ב-PATH. ודא ש-Git מותקן ומוגדר.")


def init_docs():
    """יוצר קבצי תיעוד ראשוניים אם אינם קיימים"""
    LOGS_DIR.mkdir(exist_ok=True)
    if not STATE_FILE.exists():
        STATE_FILE.write_text(
            "# BakAI-II - תמונת מצב נוכחית (Project State)\n\n"
            "## ארכיטקטורה ורכיבים\n- **Database:** Neon (PostgreSQL)\n- **Ingest:** ingest_noa.py (hlv.db)\n- **Core API:** בביצוע\n\n"
            "## הצעד הבא\n- להשלים בדיקת ריצה ראשונה מתועדת.\n",
            encoding="utf-8",
        )
    if not CHANGELOG_FILE.exists():
        CHANGELOG_FILE.write_text(
            "# BakAI-II - יומן שלבים והרצות (Changelog)\n\n", encoding="utf-8"
        )


def main():
    init_docs()

    if len(sys.argv) < 2:
        print(
            'שימוש: python run_step.py <script_to_run.py> ["תיאור קצר של השלב"]'
        )
        sys.exit(1)

    target_script = sys.argv[1]
    step_desc = sys.argv[2] if len(sys.argv) > 2 else f"הרצת {target_script}"
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    file_ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

    print(f"🚀 מריץ את {target_script} ({step_desc})...")

    # הרצת הסקריפט המבוקש ולכידת הפלט + השגיאות
    result = subprocess.run(
        [sys.executable, target_script],
        cwd=BASE_DIR,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    status_icon = "✅ הצלחה" if result.returncode == 0 else "❌ נכשל"
    log_content = (
        f"=== BakAI-II Execution Log ===\n"
        f"זמן: {timestamp}\n"
        f"שלב: {step_desc}\n"
        f"סקריפט: {target_script}\n"
        f"סטטוס: {status_icon} (Exit Code: {result.returncode})\n"
        f"\n--- STDOUT (פלט) ---\n{result.stdout.strip() or '(ללא פלט)'}\n"
        f"\n--- STDERR (שגיאות) ---\n{result.stderr.strip() or '(ללא שגיאות)'}\n"
    )

    # 1. שמירת קובץ לוג מלא בתיקיית logs
    log_file = LOGS_DIR / f"run_{file_ts}_{Path(target_script).stem}.log"
    log_file.write_text(log_content, encoding="utf-8")

    # 2. הוספת רשומה ל-CHANGELOG.md
    changelog_entry = (
        f"## [{timestamp}] {step_desc}\n"
        f"- **סקריפט:** `{target_script}`\n"
        f"- **סטטוס:** {status_icon}\n"
        f"- **קובץ לוג:** `{log_file.name}`\n\n"
        f"```text\n{(result.stdout + result.stderr).strip()[:1500]}\n```\n\n---\n\n"
    )
    with open(CHANGELOG_FILE, "a", encoding="utf-8") as f:
        f.write(changelog_entry)

    # 3. העתקת תקציר מוכן להדבקה בשיחת ה-AI ללוח (Clipboard)
    ai_payload = (
        f"דיווח שלב BakAI-II ({timestamp}):\n"
        f"שלב: {step_desc} | סקריפט: {target_script} | סטטוס: {status_icon}\n"
        f"פלט/שגיאות:\n```text\n{(result.stdout + result.stderr).strip()[:2500]}\n```\n"
        f"אנא תעד ונתח את התוצאה."
    )
    copy_to_clipboard(ai_payload)

    # 4. סנכרון אוטומטי ל-GitHub
    run_git_sync(f"Step [{timestamp}]: {step_desc} ({status_icon})")

    print("\n📋 הפלט הועתק אוטומטית ללוח! פשוט לחץ Ctrl+V כאן בצ'אט.")


if __name__ == "__main__":
    main()
