import datetime
import os
from pathlib import Path
import subprocess
import sys

# ׳”׳’׳“׳¨׳•׳× ׳ ׳×׳™׳‘׳™׳
BASE_DIR = Path(__file__).resolve().parent
LOGS_DIR = BASE_DIR / "logs"
CHANGELOG_FILE = BASE_DIR / "CHANGELOG.md"
STATE_FILE = BASE_DIR / "PROJECT_STATE.md"


def copy_to_clipboard(text: str):
    """׳׳¢׳×׳™׳§ ׳˜׳§׳¡׳˜ ׳׳׳•׳— (Clipboard) ׳‘-Windows ׳׳׳ ׳¡׳₪׳¨׳™׳•׳× ׳—׳™׳¦׳•׳ ׳™׳•׳×"""
    try:
        process = subprocess.Popen(["clip"], stdin=subprocess.PIPE, shell=True)
        process.communicate(input=text.encode("utf-16le"))
    except Exception as e:
        print(f"ג ן¸ ׳׳ ׳”׳¦׳׳—׳×׳™ ׳׳”׳¢׳×׳™׳§ ׳׳׳•׳—: {e}")


def run_git_sync(commit_message: str):
    """׳׳‘׳¦׳¢ add, commit ׳•-push ׳-GitHub"""
    try:
        subprocess.run(["git", "add", "."], cwd=BASE_DIR, check=True)
        # ׳‘׳“׳™׳§׳” ׳׳ ׳™׳© ׳©׳™׳ ׳•׳™׳™׳ ׳׳₪׳ ׳™ commit ׳›׳“׳™ ׳׳׳ ׳•׳¢ ׳©׳’׳™׳׳”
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
            print("ג… ׳”׳§׳•׳“ ׳•׳”׳×׳™׳¢׳•׳“ ׳¡׳•׳ ׳›׳¨׳ ׳• ׳‘׳”׳¦׳׳—׳” ׳-GitHub.")
        else:
            print("ג„¹ן¸ ׳׳™׳ ׳©׳™׳ ׳•׳™׳™׳ ׳—׳“׳©׳™׳ ׳׳“׳—׳™׳₪׳” ׳-GitHub.")
    except subprocess.CalledProcessError as e:
        print(f"ג ׳©׳’׳™׳׳” ׳‘׳¡׳ ׳›׳¨׳•׳ GitHub: {e}")
    except FileNotFoundError:
        print("ג ׳₪׳§׳•׳“׳× git ׳׳ ׳ ׳׳¦׳׳” ׳‘-PATH. ׳•׳“׳ ׳©-Git ׳׳•׳×׳§׳ ׳•׳׳•׳’׳“׳¨.")


def init_docs():
    """׳™׳•׳¦׳¨ ׳§׳‘׳¦׳™ ׳×׳™׳¢׳•׳“ ׳¨׳׳©׳•׳ ׳™׳™׳ ׳׳ ׳׳™׳ ׳ ׳§׳™׳™׳׳™׳"""
    LOGS_DIR.mkdir(exist_ok=True)
    if not STATE_FILE.exists():
        STATE_FILE.write_text(
            "# BakAI-II - ׳×׳׳•׳ ׳× ׳׳¦׳‘ ׳ ׳•׳›׳—׳™׳× (Project State)\n\n"
            "## ׳׳¨׳›׳™׳˜׳§׳˜׳•׳¨׳” ׳•׳¨׳›׳™׳‘׳™׳\n- **Database:** Neon (PostgreSQL)\n- **Ingest:** ingest_noa.py (hlv.db)\n- **Core API:** ׳‘׳‘׳™׳¦׳•׳¢\n\n"
            "## ׳”׳¦׳¢׳“ ׳”׳‘׳\n- ׳׳”׳©׳׳™׳ ׳‘׳“׳™׳§׳× ׳¨׳™׳¦׳” ׳¨׳׳©׳•׳ ׳” ׳׳×׳•׳¢׳“׳×.\n",
            encoding="utf-8",
        )
    if not CHANGELOG_FILE.exists():
        CHANGELOG_FILE.write_text(
            "# BakAI-II - ׳™׳•׳׳ ׳©׳׳‘׳™׳ ׳•׳”׳¨׳¦׳•׳× (Changelog)\n\n", encoding="utf-8"
        )


def main():
    init_docs()

    if len(sys.argv) < 2:
        print(
            '׳©׳™׳׳•׳©: python run_step.py <script_to_run.py> ["׳×׳™׳׳•׳¨ ׳§׳¦׳¨ ׳©׳ ׳”׳©׳׳‘"]'
        )
        sys.exit(1)

    target_script = sys.argv[1]
    step_desc = sys.argv[2] if len(sys.argv) > 2 else f"׳”׳¨׳¦׳× {target_script}"
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    file_ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

    print(f"נ€ ׳׳¨׳™׳¥ ׳׳× {target_script} ({step_desc})...")

    # ׳”׳¨׳¦׳× ׳”׳¡׳§׳¨׳™׳₪׳˜ ׳”׳׳‘׳•׳§׳© ׳•׳׳›׳™׳“׳× ׳”׳₪׳׳˜ + ׳”׳©׳’׳™׳׳•׳×
    result = subprocess.run(
        [sys.executable, "-X", "utf8", target_script],
        cwd=BASE_DIR,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    status_icon = "ג… ׳”׳¦׳׳—׳”" if result.returncode == 0 else "ג ׳ ׳›׳©׳"
    log_content = (
        f"=== BakAI-II Execution Log ===\n"
        f"׳–׳׳: {timestamp}\n"
        f"׳©׳׳‘: {step_desc}\n"
        f"׳¡׳§׳¨׳™׳₪׳˜: {target_script}\n"
        f"׳¡׳˜׳˜׳•׳¡: {status_icon} (Exit Code: {result.returncode})\n"
        f"\n--- STDOUT (׳₪׳׳˜) ---\n{result.stdout.strip() or '(׳׳׳ ׳₪׳׳˜)'}\n"
        f"\n--- STDERR (׳©׳’׳™׳׳•׳×) ---\n{result.stderr.strip() or '(׳׳׳ ׳©׳’׳™׳׳•׳×)'}\n"
    )

    # 1. ׳©׳׳™׳¨׳× ׳§׳•׳‘׳¥ ׳׳•׳’ ׳׳׳ ׳‘׳×׳™׳§׳™׳™׳× logs
    log_file = LOGS_DIR / f"run_{file_ts}_{Path(target_script).stem}.log"
    log_file.write_text(log_content, encoding="utf-8")

    # 2. ׳”׳•׳¡׳₪׳× ׳¨׳©׳•׳׳” ׳-CHANGELOG.md
    changelog_entry = (
        f"## [{timestamp}] {step_desc}\n"
        f"- **׳¡׳§׳¨׳™׳₪׳˜:** `{target_script}`\n"
        f"- **׳¡׳˜׳˜׳•׳¡:** {status_icon}\n"
        f"- **׳§׳•׳‘׳¥ ׳׳•׳’:** `{log_file.name}`\n\n"
        f"```text\n{(result.stdout + result.stderr).strip()[:1500]}\n```\n\n---\n\n"
    )
    with open(CHANGELOG_FILE, "a", encoding="utf-8") as f:
        f.write(changelog_entry)

    # 3. ׳”׳¢׳×׳§׳× ׳×׳§׳¦׳™׳¨ ׳׳•׳›׳ ׳׳”׳“׳‘׳§׳” ׳‘׳©׳™׳—׳× ׳”-AI ׳׳׳•׳— (Clipboard)
    ai_payload = (
        f"׳“׳™׳•׳•׳— ׳©׳׳‘ BakAI-II ({timestamp}):\n"
        f"׳©׳׳‘: {step_desc} | ׳¡׳§׳¨׳™׳₪׳˜: {target_script} | ׳¡׳˜׳˜׳•׳¡: {status_icon}\n"
        f"׳₪׳׳˜/׳©׳’׳™׳׳•׳×:\n```text\n{(result.stdout + result.stderr).strip()[:2500]}\n```\n"
        f"׳׳ ׳ ׳×׳¢׳“ ׳•׳ ׳×׳— ׳׳× ׳”׳×׳•׳¦׳׳”."
    )
    copy_to_clipboard(ai_payload)

    # 4. ׳¡׳ ׳›׳¨׳•׳ ׳׳•׳˜׳•׳׳˜׳™ ׳-GitHub
    run_git_sync(f"Step [{timestamp}]: {step_desc} ({status_icon})")

    print("\nנ“‹ ׳”׳₪׳׳˜ ׳”׳•׳¢׳×׳§ ׳׳•׳˜׳•׳׳˜׳™׳× ׳׳׳•׳—! ׳₪׳©׳•׳˜ ׳׳—׳¥ Ctrl+V ׳›׳׳ ׳‘׳¦'׳׳˜.")


if __name__ == "__main__":
    main()

