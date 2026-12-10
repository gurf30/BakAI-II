import os, glob, csv

def preview_csv(pattern, label):
    files = sorted(glob.glob(pattern))
    print(f"=== {label} (Found {len(files)} files) ===")
    if not files:
        return
    latest = files[-1]
    print("Latest file:", os.path.basename(latest))
    with open(latest, "r", encoding="cp1255", errors="replace") as f:
        reader = csv.reader(f)
        for i in range(4):
            row = next(reader, None)
            if row:
                print(f"Row {i}:", row[:15])

preview_csv(r"C:\bkr_v1\files\vs0320013_*.csv", "VS Herd Files")
print()
preview_csv(r"C:\bkr_v1\files\yezia_me0320013_*.csv", "Yezia Events/Exit Files")
