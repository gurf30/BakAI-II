live_hd = r"C:\AIShare\AutoCopy\NOA_Export_HerdData_TEST.ps1"
lines = open(live_hd, encoding="utf-8", errors="replace").read().splitlines()
for i in range(244, len(lines)):
    print(f"L{i+1}: {lines[i][:130]}")
