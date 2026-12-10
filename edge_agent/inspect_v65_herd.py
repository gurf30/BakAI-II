import os

base = r"edge_agent\noa_source"

print("=== 1. candidate/HerdData-HD4.ps1 (Core usage & Navigation) ===")
hd4 = open(os.path.join(base, "candidate", "HerdData-HD4.ps1"), encoding="utf-8", errors="replace").read().splitlines()
for i, line in enumerate(hd4[:90], 1):
    print(f"L{i}: {line[:125]}")

print("\n=== 2. candidate/AllEvents-v65.ps1 (HerdData navigation lines) ===")
v65 = open(os.path.join(base, "candidate", "AllEvents-v65.ps1"), encoding="utf-8", errors="replace").read().splitlines()
for i, line in enumerate(v65, 1):
    if "herd" in line.lower() or "start-noa" in line.lower():
        print(f"L{i}: {line.strip()[:125]}")
