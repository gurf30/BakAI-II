import os

live_hd = r"C:\AIShare\AutoCopy\NOA_Export_HerdData_TEST.ps1"
cand_hd = r"edge_agent\noa_source\candidate\HerdData-HD4.ps1"

for label, path in [("Live HerdData_TEST", live_hd), ("Candidate HerdData-HD4", cand_hd)]:
    print(f"=== {label} ===")
    if os.path.exists(path):
        txt = open(path, encoding="utf-8", errors="replace").read()
        lines = txt.splitlines()
        print(f"Total lines: {len(lines)}")
        for i, line in enumerate(lines[:35], 1):
            print(f"L{i}: {line[:120]}")
        print("--- Output / Save / Validation lines ---")
        for i, line in enumerate(lines, 1):
            low = line.lower()
            if any(k in low for k in ["aishare", "noashare", "out", "save", "reportname", "column", "exit "]):
                print(f"L{i}: {line.strip()[:120]}")
