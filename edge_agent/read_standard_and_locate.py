import os, glob

base = r"edge_agent\noa_source"

print("=== 1. references/noa_export_standard.md ===")
std_path = os.path.join(base, "references", "noa_export_standard.md")
if os.path.exists(std_path):
    print(open(std_path, encoding="utf-8", errors="replace").read()[:3500])

print("\n=== 2. shared/Bakai_FarmGuard.ps1 ===")
fg_path = os.path.join(base, "shared", "Bakai_FarmGuard.ps1")
if os.path.exists(fg_path):
    print(open(fg_path, encoding="utf-8", errors="replace").read())

print("\n=== 3. Locate live NOA robot installation on Gurfinkel PC (read-only) ===")
for root_dir in [r"C:\bkr_v1", r"C:\Bakai", r"C:\NOA", r"C:\Scripts", r"C:\Users\SagiGurfinkel"]:
    if not os.path.exists(root_dir):
        continue
    for r, dirs, files in os.walk(root_dir):
        if "BakAI-II" in r or "AppData" in r or "node_modules" in r:
            continue
        for fn in files:
            if any(k in fn.lower() for k in ["noa_robot", "allevents", "herddata", "farmguard", "autocopy", "robotjob"]):
                full = os.path.join(r, fn)
                print(f"Found: {full} ({os.path.getsize(full)} bytes)")
