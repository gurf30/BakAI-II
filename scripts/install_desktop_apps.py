#!/usr/bin/env python3
"""BakAI-II Desktop App Installer Helper (Windows Chrome / Edge).

Helps install all BakAI-II web apps on a Windows PC cleanly in two ways:
1. chrome-pwa (recommended): Opens each app with ?farm=...&install=1 directly in
   regular Chrome/Edge browser tabs (outside any standalone BakAI-II window),
   so Chrome's native Install App button and '📲 התקן עכשיו' banner work at once.
2. desktop-shortcuts: Builds standalone '--app=<url>' Windows shortcuts (.lnk)
   with sharp Navy .ico icons (from frontend/brand/logos/*_192.png) in
   Desktop\\BakAI-II Apps\\ with zero extra clicks.
"""
from __future__ import annotations

import argparse
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from typing import Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
LOGOS_DIR = REPO_ROOT / "frontend" / "brand" / "logos"
DEFAULT_BASE_URL = "https://bakai-ii-cloud.onrender.com"

APPS: list[dict[str, str]] = [
    {"key": "main", "name": "BakAI-II ניהול עדר חכם", "path": "/", "icon": "bakai2_logo_192.png"},
    {"key": "vet", "name": "BakAI-II ביקור וטרינר", "path": "/app/vet/", "icon": "bakai2_vet_icon_192.png"},
    {"key": "treatments", "name": "BakAI-II טיפולים והזרקות", "path": "/app/treatments/", "icon": "bakai2_injections_icon_192.png"},
    {"key": "insem", "name": "BakAI-II מזריע שטח", "path": "/app/insem/", "icon": "bakai2_insem_icon_192.png"},
    {"key": "mating", "name": "BakAI-II שידוכים ופרים", "path": "/app/mating/", "icon": "bakai2_mating_icon_192.png"},
    {"key": "milk-tests", "name": "BakAI-II בדיקות חלב", "path": "/app/milk-tests/", "icon": "bakai2_milk_tests_icon_192.png"},
    {"key": "noa-outbox", "name": "BakAI-II הזנה לנעה", "path": "/app/noa-outbox/", "icon": "bakai2_noa_outbox_icon_192.png"},
    {"key": "cowcard", "name": "BakAI-II כרטיס פרה", "path": "/app/cowcard/", "icon": "bakai2_cowcard_icon_192.png"},
    {"key": "treatments-manage", "name": "BakAI-II ניהול טיפולים", "path": "/app/treatments/manage", "icon": "bakai2_injections_icon_192.png"},
    {"key": "security", "name": "BakAI-II אבטחה וקודים", "path": "/app/security/", "icon": "bakai2_logo_192.png"},
]


def build_url(base_url: str, path: str, farm: str, install: bool) -> str:
    base = base_url.rstrip("/")
    params = []
    if path != "/":
        params.append(f"farm={farm}")
    elif farm:
        params.append(f"farm={farm}")
    if install:
        params.append("install=1")
    qs = ("?" + "&".join(params)) if params else ""
    return f"{base}{path}{qs}"


def find_browser(preferred: str = "auto") -> Path | None:
    chrome_candidates = [
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
    ]
    edge_candidates = [
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Microsoft/Edge/Application/msedge.exe",
    ]
    order = (
        chrome_candidates + edge_candidates
        if preferred == "chrome"
        else edge_candidates + chrome_candidates
        if preferred == "edge"
        else chrome_candidates + edge_candidates
    )
    for c in order:
        if c and c.is_file():
            return c
    for name in ("chrome.exe", "msedge.exe", "chrome", "msedge"):
        hit = shutil.which(name)
        if hit:
            return Path(hit)
    return None


def png_to_ico(png_path: Path, ico_path: Path) -> bool:
    """Wrap a <=256px PNG directly inside a standard Windows ICO container."""
    if not png_path.is_file():
        return False
    data = png_path.read_bytes()
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return False
    width, height = struct.unpack(">II", data[16:24])
    w_byte = 0 if width >= 256 else width
    h_byte = 0 if height >= 256 else height
    header = struct.pack("<HHH", 0, 1, 1)
    entry = struct.pack("<BBBBHHII", w_byte, h_byte, 0, 0, 1, 32, len(data), 22)
    ico_path.parent.mkdir(parents=True, exist_ok=True)
    ico_path.write_bytes(header + entry + data)
    return True


def create_windows_shortcut(lnk_path: Path, target: Path, arguments: str, icon_path: Path | None) -> None:
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    icon_loc = str(icon_path) if icon_path and icon_path.is_file() else str(target)
    ps_script = (
        "$sh = New-Object -ComObject WScript.Shell; "
        "$sc = $sh.CreateShortcut($env:BAKAI_LNK); "
        "$sc.TargetPath = $env:BAKAI_TARGET; "
        "$sc.Arguments = $env:BAKAI_ARGS; "
        "$sc.IconLocation = $env:BAKAI_ICON; "
        "$sc.Save()"
    )
    env = os.environ.copy()
    env["BAKAI_LNK"] = str(lnk_path)
    env["BAKAI_TARGET"] = str(target)
    env["BAKAI_ARGS"] = arguments
    env["BAKAI_ICON"] = icon_loc
    subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], env=env, check=True)


def select_apps(keys: Sequence[str] | None) -> list[dict[str, str]]:
    if not keys or "all" in keys:
        return list(APPS)
    wanted = {k.strip().lower() for k in keys if k.strip()}
    matched = [a for a in APPS if a["key"] in wanted]
    if not matched:
        valid = ", ".join(a["key"] for a in APPS)
        raise SystemExit(f"לא נמצאו אפליקציות תואמות. אפשרויות: {valid}")
    return matched


def run_chrome_pwa(
    apps: list[dict[str, str]],
    browser: Path,
    base_url: str,
    farm: str,
    step_by_step: bool,
    dry_run: bool,
) -> None:
    print(f"\nדפדפן שנבחר: {browser}")
    print("פותח כל אפליקציה בלשונית דפדפן רגילה עם ?install=1 כדי שתוכל ללחוץ 'התקן' מיידית:\n")
    if step_by_step:
        for idx, app in enumerate(apps, 1):
            url = build_url(base_url, app["path"], farm, install=True)
            print(f"[{idx}/{len(apps)}] {app['name']} -> {url}")
            if not dry_run:
                subprocess.Popen([str(browser), url])
                if idx < len(apps):
                    input("לחץ על סמל ההתקנה בשורת הכתובת (או 'התקן עכשיו'), ואז לחץ Enter לפתיחת האפליקציה הבאה...")
    else:
        urls = [build_url(base_url, app["path"], farm, install=True) for app in apps]
        for app, url in zip(apps, urls):
            print(f"  • {app['name']}: {url}")
        if not dry_run:
            subprocess.Popen([str(browser), "--new-window", *urls])
            print("\nנפתחו כל הלשוניות בחלון Chrome חדש — בכל לשונית לחץ על סמל ההתקנה שבשורת הכתובת.")


def run_desktop_shortcuts(
    apps: list[dict[str, str]],
    browser: Path,
    base_url: str,
    farm: str,
    dest_dir: Path,
    dry_run: bool,
) -> None:
    icon_cache = Path(os.environ.get("LOCALAPPDATA", str(REPO_ROOT))) / "BakAI-II" / "icons"
    print(f"\nתיקיית קיצורי דרך: {dest_dir}")
    for app in apps:
        url = build_url(base_url, app["path"], farm, install=False)
        lnk = dest_dir / f"{app['name']}.lnk"
        ico = icon_cache / f"{app['key']}.ico"
        print(f"  • {lnk.name} -> {url}")
        if not dry_run:
            ok_ico = png_to_ico(LOGOS_DIR / app["icon"], ico)
            create_windows_shortcut(lnk, browser, f'--app="{url}"', ico if ok_ico else None)
    if not dry_run:
        print(f"\nהושלם! נוצרו {len(apps)} אפליקציות עם אייקון BakAI-II בתיקייה: {dest_dir}")


def main() -> None:
    parser = argparse.ArgumentParser(description="התקנת אפליקציות BakAI-II על מחשב Windows")
    parser.add_argument("--mode", choices=["chrome-pwa", "desktop-shortcuts"], help="מצב הפעלה")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help=f"כתובת השרת (ברירת מחדל: {DEFAULT_BASE_URL})")
    parser.add_argument("--farm", default="0320013", help="מספר משק (ברירת מחדל: 0320013)")
    parser.add_argument("--apps", nargs="*", help="מפתחות אפליקציה (לדוגמה: vet treatments insem) או all")
    parser.add_argument("--browser", choices=["auto", "chrome", "edge"], default="auto")
    parser.add_argument("--step-by-step", action="store_true", help="פתח לשונית אחת בכל פעם עם Enter ביניהן")
    parser.add_argument("--desktop-root", action="store_true", help="צור ישירות על שולחן העבודה במקום בתת-תיקייה BakAI-II Apps")
    parser.add_argument("--dry-run", action="store_true", help="הצג מה יבוצע בלי לפתוח חלונות או לכתוב קבצים")
    args = parser.parse_args()

    apps = select_apps(args.apps)
    browser = find_browser(args.browser)
    if not browser:
        raise SystemExit("לא נמצא Google Chrome או Microsoft Edge במחשב.")

    mode = args.mode
    if not mode:
        print("בחר שיטת התקנה במחשב:")
        print("  1. פתיחת לשוניות Chrome להתקנת PWA רשמית (מומלץ)")
        print("  2. יצירת קיצורי דרך כחלון אפליקציה בשולחן העבודה (אוטומטי בבת אחת)")
        choice = input("בחר 1 או 2 [ברירת מחדל 1]: ").strip() or "1"
        mode = "desktop-shortcuts" if choice == "2" else "chrome-pwa"

    if mode == "chrome-pwa":
        run_chrome_pwa(apps, browser, args.base_url, args.farm, args.step_by_step, args.dry_run)
    else:
        desktop = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop"
        dest = desktop if args.desktop_root else (desktop / "BakAI-II Apps")
        run_desktop_shortcuts(apps, browser, args.base_url, args.farm, dest, args.dry_run)


if __name__ == "__main__":
    main()
