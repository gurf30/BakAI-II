live_hd = r"C:\AIShare\AutoCopy\NOA_Export_HerdData_TEST.ps1"
lines = open(live_hd, encoding="utf-8", errors="replace").read().splitlines()
print(f"=== Live HerdData_TEST (Lines 200-{len(lines)}) ===")
for i in range(199, len(lines)):
    print(f"L{i+1}: {lines[i][:130]}")
