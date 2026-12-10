import os, glob

base = r"C:\bkr_v1\files"
candidates = [
    "A0320013.hkl", "B0320013.hkl", "E0320013.hkl",
    "M0320013.hkl", "T0320013.hkl", "d0320013.hkl",
    "T0320013.lis", "f0320013.lis", "tohnit2026.psr",
    "tohnit2026_klali.psr", "tohnit2026_onot.psr"
]

for fn in candidates:
    fp = os.path.join(base, fn)
    if not os.path.exists(fp):
        continue
    print(f"=== {fn} (size: {os.path.getsize(fp)} bytes) ===")
    with open(fp, "r", encoding="cp1255", errors="replace") as f:
        lines = [l.rstrip("\r\n") for l in f if l.strip()]
    for line in lines[:4]:
        print("  HEAD:", line.encode("unicode_escape").decode("ascii")[:130])
    for line in lines:
        if " 157 " in f" {line} " or ",157," in f",{line}," or "\t157\t" in f"\t{line}\t" or line.startswith("157 ") or line.startswith("00157"):
            print("  COW_157:", line.encode("unicode_escape").decode("ascii")[:130])
            break

print("\n=== Subfolders check ===")
for sub in ["bi", "export", "siloking", "itrim", "go_robot"]:
    sp = os.path.join(base, sub)
    if os.path.isdir(sp):
        sub_files = os.listdir(sp)
        print(f"Folder {sub}: {len(sub_files)} files -> {sub_files[:5]}")
