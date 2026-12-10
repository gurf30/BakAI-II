import os

base = r"edge_agent\noa_source"

print("=== 1. NOA_RobotCore.ps1 (Lines 708-820: Identity, Session, Cleanup, Excel) ===")
core_lines = open(os.path.join(base, "shared", "NOA_RobotCore.ps1"), encoding="utf-8", errors="replace").read().splitlines()
for i in range(707, min(820, len(core_lines))):
    print(f"L{i+1}: {core_lines[i][:130]}")

print("\n=== 2. candidate/HerdData-HD4.ps1 (How it uses Core & navigates to HerdData) ===")
hd4_lines = open(os.path.join(base, "candidate", "HerdData-HD4.ps1"), encoding="utf-8", errors="replace").read().splitlines()
for i, line in enumerate(hd4_lines, 1):
    low = line.lower()
    if any(k in low for k in ["start-noa", "assert-core", "send-alt", "report", "focus-noa", "saveas", "out", "minrows"]):
        print(f"L{i}: {line.strip()[:130]}")
