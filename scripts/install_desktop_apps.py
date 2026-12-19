#!/usr/bin/env python3
"""BakAI-II Desktop App Installer (Windows Chrome / Edge) with Selection Screen.

Running without --apps opens a BakAI-II Navy Tkinter selection dialog so the user
can tick which apps to install, choose desktop shortcuts vs Chrome PWA tabs, and
choose Cloud vs Local server — nothing is installed until the user clicks Install.
"""
from __future__ import annotations

import argparse
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
LOGOS_DIR = REPO_ROOT / "frontend" / "brand" / "logos"
DEFAULT_BASE_URL = "https://bakai-ii-cloud.onrender.com"
LOCAL_BASE_URL = "http://127.0.0.1:8000"

APPS: list[dict[str, str]] = [
    {"key": "main", "name": "BakAI-II (אפליקציה ראשית)", "desc": "מסך פתיחה, דופק העדר ויועץ AI", "path": "/", "icon": "bakai2_logo_192.png"},
    {"key": "vet", "name": "ביקור וטרינר", "desc": "בדיקות רופא, קשירה והקלטה", "path": "/app/vet/", "icon": "bakai2_vet_icon_192.png"},
    {"key": "treatments", "name": "טיפולים והזרקות", "desc": "משימות שטח והזרקות יומיות", "path": "/app/treatments/", "icon": "bakai2_injections_icon_192.png"},
    {"key": "insem", "name": "מזריע (שטח)", "desc": "סבב הזרעות, הודעה, קשירה ונעה", "path": "/app/insem/", "icon": "bakai2_insem_icon_192.png"},
    {"key": "mating", "name": "שידוכים ופרים", "desc": "תכנון שידוכים וקרבת שארות", "path": "/app/mating/", "icon": "bakai2_mating_icon_192.png"},
    {"key": "milk-tests", "name": "בדיקות חלב", "desc": "דגימות, סריקת אצוות ומועצת החלב", "path": "/app/milk-tests/", "icon": "bakai2_milk_tests_icon_192.png"},
    {"key": "noa-outbox", "name": "הזנה לנעה (Outbox)", "desc": "ממתינים לדיווח ורובוט נעה", "path": "/app/noa-outbox/", "icon": "bakai2_noa_outbox_icon_192.png"},
    {"key": "cowcard", "name": "כרטיס פרה", "desc": "איתור מהיר והיסטוריה מלאה", "path": "/app/cowcard/", "icon": "bakai2_cowcard_icon_192.png"},
    {"key": "treatments-manage", "name": "ניהול טיפולים (מחשב)", "desc": "פרוטוקולים, תרופות ויבוא מבקאי 1", "path": "/app/treatments/manage", "icon": "bakai2_injections_icon_192.png"},
    {"key": "security", "name": "אבטחה וקודים", "desc": "קודי גישה גלובליים", "path": "/app/security/", "icon": "bakai2_logo_192.png"},
]


def build_url(base_url: str, path: str, farm: str, install: bool) -> str:
    base = base_url.rstrip("/")
    params = []
    if farm:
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
) -> str:
    urls = [build_url(base_url, app["path"], farm, install=True) for app in apps]
    if step_by_step and not dry_run:
        for idx, (app, url) in enumerate(zip(apps, urls), 1):
            print(f"[{idx}/{len(apps)}] {app['name']} -> {url}")
            subprocess.Popen([str(browser), url])
            if idx < len(apps):
                input("לחץ על סמל ההתקנה בשורת הכתובת, ואז Enter לפתיחת הבאה...")
    elif not dry_run:
        subprocess.Popen([str(browser), "--new-window", *urls])
    else:
        for app, url in zip(apps, urls):
            print(f"  • {app['name']}: {url}")
    return f"נפתחו {len(apps)} לשוניות בדפדפן Chrome/Edge.\nבכל לשונית לחץ על סמל ההתקנה בשורת הכתובת או על '📲 התקן עכשיו'."


def run_desktop_shortcuts(
    apps: list[dict[str, str]],
    browser: Path,
    base_url: str,
    farm: str,
    dest_dir: Path,
    dry_run: bool,
) -> str:
    icon_cache = Path(os.environ.get("LOCALAPPDATA", str(REPO_ROOT))) / "BakAI-II" / "icons"
    for app in apps:
        url = build_url(base_url, app["path"], farm, install=False)
        clean_title = app["name"].replace("/", "-")
        lnk = dest_dir / f"BakAI-II {clean_title}.lnk" if not clean_title.startswith("BakAI-II") else dest_dir / f"{clean_title}.lnk"
        ico = icon_cache / f"{app['key']}.ico"
        print(f"  • {lnk.name} -> {url}")
        if not dry_run:
            ok_ico = png_to_ico(LOGOS_DIR / app["icon"], ico)
            create_windows_shortcut(lnk, browser, f'--app="{url}"', ico if ok_ico else None)
    return f"נוצרו בהצלחה {len(apps)} אפליקציות עם אייקון BakAI-II בתוך:\n{dest_dir}"


def build_selection_gui(
    browser: Path,
    default_base_url: str,
    default_farm: str,
    default_mode: str = "desktop-shortcuts",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Create the BakAI-II Tkinter selection window and return state handle (call root.mainloop())."""
    import tkinter as tk
    from tkinter import messagebox

    NAVY = "#1B365D"
    BLUE = "#2563EB"
    BG = "#F7F5EF"
    SURFACE = "#FFFFFF"
    BORDER = "#D6DFEA"
    SOFT = "#EFF4FA"

    root = tk.Tk()
    root.title("BakAI-II — בחירת אפליקציות להתקנה")
    root.configure(bg=BG)
    root.geometry("620x740")
    root.minsize(540, 620)

    result: dict[str, Any] = {"installed": False, "summary": ""}

    # Top Navy Banner
    hdr = tk.Frame(root, bg=NAVY, padx=18, pady=14)
    hdr.pack(fill="x")
    tk.Label(hdr, text="BakAI-II — התקנת אפליקציות למחשב", bg=NAVY, fg="#FFFFFF",
             font=("Segoe UI", 14, "bold"), anchor="e").pack(fill="x")
    tk.Label(hdr, text="סמן אילו אפליקציות להתקין, בחר אופן התקנה ולחץ 'התקן'",
             bg=NAVY, fg="#DBEAFE", font=("Segoe UI", 10), anchor="e").pack(fill="x")

    # Quick Select Toolbar
    bar = tk.Frame(root, bg=BG, padx=16, pady=8)
    bar.pack(fill="x")

    app_vars: dict[str, tk.BooleanVar] = {a["key"]: tk.BooleanVar(value=True) for a in APPS}
    thumbs: list[tk.PhotoImage] = []

    def set_selection(keys: set[str] | None) -> None:
        for a in APPS:
            app_vars[a["key"]].set(True if keys is None else (a["key"] in keys))
        refresh_btn()

    tk.Button(bar, text="בחר הכל", command=lambda: set_selection(None), bg=SURFACE, fg=NAVY,
              relief="solid", bd=1, padx=10, pady=3, font=("Segoe UI", 9, "bold")).pack(side="right", padx=(6, 0))
    tk.Button(bar, text="נקה הכל", command=lambda: set_selection(set()), bg=SURFACE, fg=NAVY,
              relief="solid", bd=1, padx=10, pady=3, font=("Segoe UI", 9)).pack(side="right", padx=(6, 0))
    tk.Button(bar, text="שדה בלבד (וטרינר/טיפולים/מזריע)",
              command=lambda: set_selection({"vet", "treatments", "insem"}), bg=SOFT, fg=NAVY,
              relief="solid", bd=1, padx=10, pady=3, font=("Segoe UI", 9, "bold")).pack(side="right")

    # Scrollable checklist box
    list_outer = tk.Frame(root, bg=SURFACE, highlightbackground=BORDER, highlightthickness=1)
    list_outer.pack(fill="both", expand=True, padx=16, pady=(0, 10))
    canvas = tk.Canvas(list_outer, bg=SURFACE, highlightthickness=0)
    vsb = tk.Scrollbar(list_outer, orient="vertical", command=canvas.yview)
    list_inner = tk.Frame(canvas, bg=SURFACE)
    list_inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
    win_id = canvas.create_window((0, 0), window=list_inner, anchor="nw")
    canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win_id, width=e.width))
    canvas.configure(yscrollcommand=vsb.set)
    vsb.pack(side="left", fill="y")
    canvas.pack(side="right", fill="both", expand=True)

    for a in APPS:
        row = tk.Frame(list_inner, bg=SURFACE, padx=12, pady=6)
        row.pack(fill="x")
        tk.Frame(list_inner, bg="#EFF4FA", height=1).pack(fill="x", padx=12)

        chk = tk.Checkbutton(row, variable=app_vars[a["key"]], command=lambda: refresh_btn(),
                             bg=SURFACE, activebackground=SURFACE)
        chk.pack(side="right", padx=(6, 0))

        png_path = LOGOS_DIR / a["icon"]
        if png_path.is_file():
            try:
                img = tk.PhotoImage(file=str(png_path)).subsample(6, 6)
                thumbs.append(img)
                tk.Label(row, image=img, bg=SURFACE).pack(side="right", padx=(6, 8))
            except Exception:
                pass

        txt = tk.Frame(row, bg=SURFACE)
        txt.pack(side="right", fill="x", expand=True)
        tk.Label(txt, text=a["name"], bg=SURFACE, fg=NAVY, font=("Segoe UI", 10, "bold"), anchor="e").pack(fill="x")
        tk.Label(txt, text=a["desc"], bg=SURFACE, fg="#4E607A", font=("Segoe UI", 8), anchor="e").pack(fill="x")

        # Clicking text toggles checkbox too
        for w in (txt,):
            w.bind("<Button-1>", lambda _e, k=a["key"]: (app_vars[k].set(not app_vars[k].get()), refresh_btn()))

    # Settings panel
    opts = tk.Frame(root, bg=SURFACE, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=10)
    opts.pack(fill="x", padx=16, pady=(0, 10))

    mode_var = tk.StringVar(value=default_mode)
    tk.Label(opts, text="אופן התקנה:", bg=SURFACE, fg=NAVY, font=("Segoe UI", 9, "bold"), anchor="e").pack(fill="x")
    tk.Radiobutton(opts, text="יצירת קיצורי דרך כחלון אפליקציה בשולחן העבודה (מהיר בבת אחת, עם אייקונים)",
                   variable=mode_var, value="desktop-shortcuts", bg=SURFACE, anchor="e", justify="right").pack(fill="x")
    tk.Radiobutton(opts, text="פתיחת לשוניות Chrome רגילות עם כפתור 'התקן עכשיו' (PWA רשמי)",
                   variable=mode_var, value="chrome-pwa", bg=SURFACE, anchor="e", justify="right").pack(fill="x")

    desk_root_var = tk.BooleanVar(value=False)
    tk.Checkbutton(opts, text="שמור ישירות על שולחן העבודה (במקום בתוך תיקיית BakAI-II Apps)",
                   variable=desk_root_var, bg=SURFACE, anchor="e").pack(fill="x", pady=(4, 4))

    srv_row = tk.Frame(opts, bg=SURFACE)
    srv_row.pack(fill="x", pady=(2, 0))
    srv_var = tk.StringVar(value="local" if "127.0.0.1" in default_base_url or "localhost" in default_base_url else "cloud")
    farm_var = tk.StringVar(value=default_farm)

    tk.Label(srv_row, text="מספר משק:", bg=SURFACE, fg=NAVY, font=("Segoe UI", 9, "bold")).pack(side="right", padx=(0, 4))
    tk.Entry(srv_row, textvariable=farm_var, width=9, justify="center").pack(side="right", padx=(0, 14))
    tk.Radiobutton(srv_row, text="ענן Render", variable=srv_var, value="cloud", bg=SURFACE).pack(side="right", padx=(0, 8))
    tk.Radiobutton(srv_row, text="שרת מקומי (127.0.0.1:8000)", variable=srv_var, value="local", bg=SURFACE).pack(side="right")

    # Bottom action bar
    footer = tk.Frame(root, bg=BG, padx=16, pady=12)
    footer.pack(fill="x")

    install_btn = tk.Button(footer, text="", bg=BLUE, fg="#FFFFFF", activebackground=NAVY, activeforeground="#FFFFFF",
                            relief="flat", padx=18, pady=9, font=("Segoe UI", 10, "bold"), cursor="hand2")
    install_btn.pack(side="right")
    tk.Button(footer, text="ביטול", command=root.destroy, bg=SURFACE, fg=NAVY, relief="solid", bd=1,
              padx=14, pady=9, font=("Segoe UI", 10)).pack(side="left")

    def refresh_btn() -> None:
        cnt = sum(1 for a in APPS if app_vars[a["key"]].get())
        install_btn.configure(
            text=f"התקן אפליקציות שנבחרו ({cnt})",
            state=("normal" if cnt > 0 else "disabled"),
            bg=(BLUE if cnt > 0 else "#94A3B8"),
        )

    def do_install() -> None:
        chosen = [a for a in APPS if app_vars[a["key"]].get()]
        if not chosen:
            return
        base_url = LOCAL_BASE_URL if srv_var.get() == "local" else DEFAULT_BASE_URL
        farm = farm_var.get().strip() or "0320013"
        mode = mode_var.get()
        install_btn.configure(state="disabled", text="מתקין...")
        root.update_idletasks()
        try:
            if mode == "chrome-pwa":
                msg = run_chrome_pwa(chosen, browser, base_url, farm, step_by_step=False, dry_run=dry_run)
            else:
                desktop = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop"
                dest = desktop if desk_root_var.get() else (desktop / "BakAI-II Apps")
                msg = run_desktop_shortcuts(chosen, browser, base_url, farm, dest, dry_run=dry_run)
            result["installed"] = True
            result["summary"] = msg
            messagebox.showinfo("BakAI-II — התקנה הושלמה", msg, parent=root)
            root.destroy()
        except Exception as exc:
            messagebox.showerror("שגיאת התקנה", str(exc), parent=root)
            refresh_btn()

    install_btn.configure(command=do_install)
    refresh_btn()
    return {"root": root, "app_vars": app_vars, "install_btn": install_btn, "result": result}


def main() -> None:
    parser = argparse.ArgumentParser(description="התקנת אפליקציות BakAI-II על מחשב Windows")
    parser.add_argument("--mode", choices=["chrome-pwa", "desktop-shortcuts"], default="desktop-shortcuts")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help=f"כתובת השרת (ברירת מחדל: {DEFAULT_BASE_URL})")
    parser.add_argument("--farm", default="0320013", help="מספר משק (ברירת מחדל: 0320013)")
    parser.add_argument("--apps", nargs="*", help="מפתחות אפליקציה (לדוגמה: vet treatments insem) או all; בלי דגל זה נפתח מסך הבחירה")
    parser.add_argument("--browser", choices=["auto", "chrome", "edge"], default="auto")
    parser.add_argument("--step-by-step", action="store_true", help="פתח לשונית אחת בכל פעם עם Enter ביניהן")
    parser.add_argument("--desktop-root", action="store_true", help="צור ישירות על שולחן העבודה במקום בתת-תיקייה BakAI-II Apps")
    parser.add_argument("--no-gui", action="store_true", help="אל תפתח חלון גרפי; השתמש ב-CLI ישירות")
    parser.add_argument("--dry-run", action="store_true", help="הצג מה יבוצע בלי לפתוח חלונות או לכתוב קבצים")
    args = parser.parse_args()

    browser = find_browser(args.browser)
    if not browser:
        raise SystemExit("לא נמצא Google Chrome או Microsoft Edge במחשב.")

    # Default: open selection screen first and only install after user confirms selection
    if args.apps is None and not args.no_gui:
        gui = build_selection_gui(browser, args.base_url, args.farm, default_mode=args.mode, dry_run=args.dry_run)
        gui["root"].mainloop()
        return

    apps = select_apps(args.apps)
    if args.mode == "chrome-pwa":
        msg = run_chrome_pwa(apps, browser, args.base_url, args.farm, args.step_by_step, args.dry_run)
    else:
        desktop = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop"
        dest = desktop if args.desktop_root else (desktop / "BakAI-II Apps")
        msg = run_desktop_shortcuts(apps, browser, args.base_url, args.farm, dest, args.dry_run)
    print(msg)


if __name__ == "__main__":
    main()
