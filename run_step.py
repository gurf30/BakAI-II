import datetime
from pathlib import Path
import subprocess
import sys

BASE_DIR = Path(__file__).resolve().parent
LOGS_DIR = BASE_DIR / "logs"
CHANGELOG_FILE = BASE_DIR / "CHANGELOG.md"

def copy_to_clipboard(text: str):
    try:
        subprocess.run(["clip"], input=text.encode("utf-16le"), check=True)
    except Exception as e:
        print(f"Clipboard warning: {e}")

def run_git_sync(commit_message: str):
    try:
        subprocess.run(["git", "add", "."], cwd=BASE_DIR, check=True)
        status = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=BASE_DIR,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if status.stdout.strip():
            subprocess.run(["git", "commit", "-m", commit_message], cwd=BASE_DIR, check=True)
            subprocess.run(["git", "push"], cwd=BASE_DIR, check=True)
            print("Synced to GitHub successfully.")
        else:
            print("No new changes to push.")
    except Exception as e:
        print(f"Git sync warning: {e}")

def main():
    LOGS_DIR.mkdir(exist_ok=True)
    if len(sys.argv) < 2:
        print('Usage: python run_step.py <script.py> ["Step description"]')
        sys.exit(1)

    target_script = sys.argv[1]
    step_desc = sys.argv[2] if len(sys.argv) > 2 else f"Run {target_script}"
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    file_ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

    print(f"Running {target_script} ({step_desc})...")

    result = subprocess.run(
        [sys.executable, "-X", "utf8", target_script],
        cwd=BASE_DIR,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    status_label = "SUCCESS" if result.returncode == 0 else "FAILED"
    combined_out = (result.stdout + result.stderr).strip() or "(no output)"

    log_content = (
        f"=== BakAI-II Execution Log ===\n"
        f"Time: {timestamp}\n"
        f"Step: {step_desc}\n"
        f"Script: {target_script}\n"
        f"Status: {status_label} (Exit Code: {result.returncode})\n"
        f"\n--- OUTPUT ---\n{combined_out}\n"
    )

    log_file = LOGS_DIR / f"run_{file_ts}_{Path(target_script).stem}.log"
    log_file.write_text(log_content, encoding="utf-8")

    changelog_entry = (
        f"## [{timestamp}] {step_desc}\n"
        f"- **Script:** {target_script}\n"
        f"- **Status:** {status_label}\n"
        f"- **Log:** {log_file.name}\n\n"
        f"`	ext\n{combined_out[:1500]}\n`\n\n---\n\n"
    )
    with open(CHANGELOG_FILE, "a", encoding="utf-8") as f:
        f.write(changelog_entry)

    ai_payload = (
        f"BakAI-II Step Report ({timestamp}):\n"
        f"Step: {step_desc} | Script: {target_script} | Status: {status_label}\n"
        f"Output:\n`	ext\n{combined_out[:2500]}\n`\n"
        f"Please document and analyze."
    )
    copy_to_clipboard(ai_payload)
    run_git_sync(f"Step [{timestamp}]: {step_desc} ({status_label})")
    print("Done! Output copied to clipboard. Press Ctrl+V in chat.")

if __name__ == "__main__":
    main()
