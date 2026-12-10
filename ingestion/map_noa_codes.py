import os, glob, csv
from collections import Counter

vs_file = sorted(glob.glob(r"C:\bkr_v1\files\vs0320013_*.csv"))[-1]
with open(vs_file, "r", encoding="cp1255", errors="replace") as f:
    headers = next(csv.reader(f))
print("=== VS Headers (Index: Name) ===")
for i, h in enumerate(headers):
    print(f"{i}: {h.encode('unicode_escape').decode('ascii')}")

codes = Counter()
samples = {}
for fp in sorted(glob.glob(r"C:\bkr_v1\files\yezia_me0320013_*.csv")):
    with open(fp, "r", encoding="cp1255", errors="replace") as f:
        for r in csv.reader(f):
            if r:
                c = r[0].strip()
                codes[c] += 1
                if c not in samples:
                    samples[c] = r[:10]

print("\n=== Yezia Record Codes ===")
for code, cnt in sorted(codes.items()):
    print(f"Code '{code}' ({cnt} rows) -> Sample: {samples[code]}")
