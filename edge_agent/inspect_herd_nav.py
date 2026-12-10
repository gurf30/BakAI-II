import os

base = r"edge_agent\noa_source"

print("=== 1. tools/NOA_Calib_HerdNav.ps1 (HerdData Navigation) ===")
nav_path = os.path.join(base, "tools", "NOA_Calib_HerdNav.ps1")
if os.path.exists(nav_path):
    lines = open(nav_path, encoding="utf-8", errors="replace").read().splitlines()
    for i, line in enumerate(lines[:95], 1):
        print(f"L{i}: {line[:125]}")

print("\n=== 2. candidate/AllEvents-v65.ps1 (HerdData Branch) ===")
v65_path = os.path.join(base, "candidate", "AllEvents-v65.ps1")
if os.path.exists(v65_path):
    v65_lines = open(v65_path, encoding="utf-8", errors="replace").read().splitlines()
    for i, line in enumerate(v65_lines, 1):
        if "herddata" in line.lower() or "05d4,0x05e6" in line.lower():
            start = max(0, i - 3)
            end = min(len(v65_lines), i + 12)
            print(f"--- Context around L{i} ---")
            for j in range(start, end):
                print(f"L{j+1}: {v65_lines[j][:125]}")
            break
