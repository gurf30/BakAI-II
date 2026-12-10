import os

base = r"edge_agent\noa_source"
print("=== 1. MANIFEST.tsv ===")
mf = os.path.join(base, "MANIFEST.tsv")
if os.path.exists(mf):
    print(open(mf, encoding="utf-8", errors="replace").read())

print("=== 2. Base44 / Network / Queue Hooks in Source Package ===")
for root, _, files in os.walk(base):
    for fn in sorted(files):
        fp = os.path.join(root, fn)
        rel = os.path.relpath(fp, base)
        txt = open(fp, encoding="utf-8", errors="replace").read()
        hits = [line.strip() for line in txt.splitlines() if any(k in line.lower() for k in ["base44", "http", "ingest", "robotjob", "webhook", "api_key", "token"])]
        if hits:
            print(f"[{rel}] ({len(hits)} hits):")
            for h in hits[:3]:
                print("  ->", h[:120])
