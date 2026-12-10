import os, glob

print("--- 1. Other files in C:\\bkr_v1\\files ---")
for p in sorted(glob.glob(r"C:\bkr_v1\files\*")):
    bn = os.path.basename(p)
    if not bn.startswith(("yezia_", "icba")):
        print(bn)

db_files = glob.glob(r"C:\bkr_v1\**\*.db", recursive=True) + glob.glob(r"C:\bkr_v1\**\*.sqlite*", recursive=True)
print("\n--- 2. SQLite DB files found ---")
for d in db_files:
    print(d)
