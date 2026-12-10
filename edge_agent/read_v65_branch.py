import os

v65_path = r"edge_agent\noa_source\candidate\AllEvents-v65.ps1"
lines = open(v65_path, encoding="utf-8", errors="replace").read().splitlines()
for i in range(150, len(lines)):
    if "herddata" in lines[i].lower() or "herdtitle" in lines[i].lower():
        start = max(150, i - 2)
        end = min(len(lines), i + 28)
        print(f"=== AllEvents-v65.ps1 HerdData Branch (L{start+1}-L{end}) ===")
        for j in range(start, end):
            print(f"L{j+1}: {lines[j][:125]}")
        break
