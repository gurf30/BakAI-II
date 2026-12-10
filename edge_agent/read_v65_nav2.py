v65_path = r"edge_agent\noa_source\candidate\AllEvents-v65.ps1"
lines = open(v65_path, encoding="utf-8", errors="replace").read().splitlines()
for i in range(1199, min(1275, len(lines))):
    print(f"L{i+1}: {lines[i][:125]}")
