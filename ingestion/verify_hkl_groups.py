import os, glob, csv
from datetime import datetime

print("=== 1. Parent C:\\bkr_v1 files ===")
for p in sorted(glob.glob(r"C:\bkr_v1\*")):
    print(os.path.basename(p))

print("\n=== 2. Latest d0320013.hkl records per cow ===")
latest_by_cow = {}
with open(r"C:\bkr_v1\files\d0320013.hkl", "r", encoding="cp1255", errors="replace") as f:
    for r in csv.reader(f):
        if len(r) >= 11:
            tag = r[1].strip()
            try:
                dt = datetime.strptime(r[9].strip(), "%d/%m/%Y").date()
                latest_by_cow[tag] = (dt, r[8].strip(), r[10].strip(), r)
            except ValueError:
                pass

g1 = [t for t, v in latest_by_cow.items() if v[2] == "1"]
g2 = [t for t, v in latest_by_cow.items() if v[2] == "2"]
print(f"Total unique cows in d0320013.hkl: {len(latest_by_cow)} | Code '1': {len(g1)} | Code '2': {len(g2)}")
if g1:
    print("Sample Code '1' cow:", g1[0], latest_by_cow[g1[0]][:3])
if g2:
    print("Sample Code '2' cow:", g2[0], latest_by_cow[g2[0]][:3])
