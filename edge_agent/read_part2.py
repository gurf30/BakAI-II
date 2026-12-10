import os

base = r"edge_agent\noa_source"

print("=== 1. Standard Sections 8-10 ===")
std_path = os.path.join(base, "references", "noa_export_standard.md")
txt = open(std_path, encoding="utf-8", errors="replace").read()
idx = txt.find("**8.")
print(txt[idx:] if idx != -1 else txt[-2000:])

print("\n=== 2. shared/Bakai_FarmGuard.ps1 ===")
fg_path = os.path.join(base, "shared", "Bakai_FarmGuard.ps1")
print(open(fg_path, encoding="utf-8", errors="replace").read())

print("\n=== 3. Live Robot Files on Gurfinkel PC ===")
for drive in ["C:\\", "D:\\"]:
    if not os.path.exists(drive):
        continue
    for r, dirs, files in os.walk(drive):
        if any(skip in r for skip in ["BakAI-II", "Windows", "Program Files", "AppData", ".Bin"]):
            continue
        for fn in files:
            if any(k in fn.lower() for k in ["noa_robot", "allevents", "herddata", "farmguard", "autocopy", "robotjob"]):
                full = os.path.join(r, fn)
                print(f"Found: {full} ({os.path.getsize(full)} bytes)")
