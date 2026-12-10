hd4_path = r"edge_agent\noa_source\candidate\HerdData-HD4.ps1"
lines = open(hd4_path, encoding="utf-8", errors="replace").read().splitlines()
print(f"=== HerdData-HD4.ps1 Key Paths (Total {len(lines)} lines) ===")
for i, line in enumerate(lines, 1):
    low = line.lower()
    if any(k in low for k in ["robotcore", "farmguard", "aishare", "noashare", "saveas", "out", "start-noa"]):
        print(f"L{i}: {line.strip()[:125]}")
