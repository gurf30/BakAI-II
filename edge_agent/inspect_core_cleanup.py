import os

base = r"edge_agent\noa_source"

print("=== 1. Exported Cleanup/Session Functions in shared/NOA_RobotCore.ps1 ===")
core_txt = open(os.path.join(base, "shared", "NOA_RobotCore.ps1"), encoding="utf-8", errors="replace").read()
for i, line in enumerate(core_txt.splitlines(), 1):
    if line.strip().startswith("function "):
        print(f"L{i}: {line.strip()}")

print("\n=== 2. How AllEvents-v64.ps1 starts & closes NOA windows ===")
v64_txt = open(os.path.join(base, "export", "AllEvents-v64.ps1"), encoding="utf-8", errors="replace").read()
for i, line in enumerate(v64_txt.splitlines(), 1):
    low = line.lower()
    if any(k in low for k in ["noaexport-start", "noasession-start", "close-noa", "dialog", "mdi", "wm_close"]):
        print(f"L{i}: {line.strip()[:120]}")
