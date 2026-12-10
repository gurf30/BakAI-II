import os

v65_path = r"edge_agent\noa_source\candidate\AllEvents-v65.ps1"
lines = open(v65_path, encoding="utf-8", errors="replace").read().splitlines()
for i, line in enumerate(lines, 1):
    if "herddata" in line.lower() or "herdtitle" in line.lower() or "05d4,0x05e6" in line.lower():
        start = max(0, i - 3)
        end = min(len(lines), i + 25)
        print(f"=== Context around L{i} ===")
        for j in range(start, end):
            print(f"L{j+1}: {lines[j][:125]}")
        break
