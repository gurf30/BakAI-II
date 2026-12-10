import os

print("=== 1. Live AIShare Directory Scan (Read-Only) ===")
candidates = [
    r"C:\AIShare",
    os.path.join(os.environ.get("OneDrive", ""), "AIShare"),
    os.path.join(os.environ.get("USERPROFILE", ""), "OneDrive", "AIShare")
]
for cand in candidates:
    if cand and os.path.exists(cand):
        print("Active Share Found:", cand)
        for root, dirs, files in os.walk(cand):
            for fn in sorted(files):
                fp = os.path.join(root, fn)
                rel = os.path.relpath(fp, cand)
                print(f"  {rel} ({os.path.getsize(fp)} bytes)")
        break

print("\n=== 2. tools/request.py (Network/Queue Hooks) ===")
req_path = r"edge_agent\noa_source\tools\request.py"
if os.path.exists(req_path):
    print(open(req_path, encoding="utf-8", errors="replace").read()[:2000])
