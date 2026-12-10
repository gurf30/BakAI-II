import os, hashlib

print("=== 1. shared/Bakai_FarmGuard.ps1 ===")
fg_path = r"edge_agent\noa_source\shared\Bakai_FarmGuard.ps1"
print(open(fg_path, encoding="utf-8", errors="replace").read())

print("=== 2. Live C:\\AIShare Directory Scan (Read-Only) ===")
aishare = r"C:\AIShare"
if os.path.exists(aishare):
    for root, dirs, files in os.walk(aishare):
        for fn in sorted(files):
            fp = os.path.join(root, fn)
            rel = os.path.relpath(fp, aishare)
            sz = os.path.getsize(fp)
            print(f"{rel} ({sz} bytes)")
else:
    print("C:\\AIShare not found - checking C:\\*Share* or C:\\AutoCopy*")
    for d in os.listdir("C:\\"):
        if any(k in d.lower() for k in ["share", "auto", "noa", "bakai", "bkr"]):
            print("Root folder:", d)
