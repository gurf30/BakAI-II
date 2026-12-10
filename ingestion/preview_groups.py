import os, csv

for fn in ["sivug_parot_trader.csv", "m0320013.bri", "B0320013_18092025.csv"]:
    fp = os.path.join(r"C:\bkr_v1\files", fn)
    print(f"=== {fn} ===")
    if os.path.exists(fp):
        with open(fp, "r", encoding="cp1255", errors="replace") as f:
            for i in range(5):
                line = f.readline()
                if not line:
                    break
                print(f"L{i}:", line.strip().encode("unicode_escape").decode("ascii")[:140])
