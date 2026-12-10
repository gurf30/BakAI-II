import os, glob

ac_dir = r"C:\AIShare\AutoCopy"
print("=== 1. AutoCopy Scripts Found (Read-Only) ===")
ps_files = sorted(glob.glob(os.path.join(ac_dir, "*.ps1")))
for p in ps_files:
    if ".bak" not in p:
        print(f"Script: {os.path.basename(p)} ({os.path.getsize(p)} bytes)")

print("\n=== 2. Inspect Main AutoCopy Script Logic (File Patterns, Cleanup & URLs) ===")
main_ac = [p for p in ps_files if "autocopy" in os.path.basename(p).lower() and ".bak" not in p]
if main_ac:
    txt = open(main_ac[0], encoding="utf-8", errors="replace").read()
    for i, line in enumerate(txt.splitlines(), 1):
        low = line.lower()
        if any(k in low for k in ["http", "base44", "remove-item", "move-item", "herd", "allevents", "icba", "afishare", ".xlsx", ".csv", "farm"]):
            print(f"L{i}: {line.strip()[:120]}")

print("\n=== 3. Check Today's Afimilk CSV Columns ===")
afi_csv = r"C:\AIShare\AFIShare\יעילות הזנה כל הפרות 2 10-12-2026 16-00.csv"
if os.path.exists(afi_csv):
    with open(afi_csv, "r", encoding="cp1255", errors="replace") as f:
        for i in range(3):
            l = f.readline().strip()
            if l:
                print(f"Row {i}:", l.encode("unicode_escape").decode("ascii")[:140])
