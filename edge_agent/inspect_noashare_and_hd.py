import os

ac_dir = r"C:\AIShare\AutoCopy"

print("=== 1. AutoCopy_NOAShare.ps1 (Full File - Read-Only) ===")
noa_ac = os.path.join(ac_dir, "AutoCopy_NOAShare.ps1")
if os.path.exists(noa_ac):
    print(open(noa_ac, encoding="utf-8", errors="replace").read())

print("\n=== 2. NOA_Export_HerdData_TEST.ps1 (Headers & Output Path) ===")
hd_path = os.path.join(ac_dir, "NOA_Export_HerdData_TEST.ps1")
if os.path.exists(hd_path):
    txt = open(hd_path, encoding="utf-8", errors="replace").read()
    for i, line in enumerate(txt.splitlines(), 1):
        if any(k in line.lower() for k in ["reportname", "out", "share", "column", "header", "minrows", "exit "]):
            print(f"L{i}: {line.strip()[:120]}")
