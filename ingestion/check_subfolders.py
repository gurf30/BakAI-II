import os, csv
from collections import Counter

base = r"C:\bkr_v1\files"
print("=== 1. Subfolders check ===")
for sub in ["bi", "export", "siloking", "itrim", "go_robot"]:
    sp = os.path.join(base, sub)
    if os.path.isdir(sp):
        sub_files = sorted(os.listdir(sp))
        print(f"Folder {sub}: {len(sub_files)} files -> {sub_files[-5:]}")

print("\n=== 2. Last column values in d0320013.hkl (recent dates) ===")
last_vals = Counter()
with open(os.path.join(base, "d0320013.hkl"), "r", encoding="cp1255", errors="replace") as f:
    for r in csv.reader(f):
        if len(r) >= 11 and "2026" in r[9]:
            last_vals[r[10].strip()] += 1
print("2026 Group/Code counts:", dict(last_vals))
