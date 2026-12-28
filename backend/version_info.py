"""Shared version metadata for BakAI-II (apps, reports, and print sheets)."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

BAKAI_APP_VERSION = "v2.81"


def resolve_bakai_git_sha() -> str:
    env_sha = (os.getenv("RENDER_GIT_COMMIT") or os.getenv("GIT_COMMIT") or "").strip()
    if env_sha:
        return env_sha[:7]
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(Path(__file__).resolve().parent.parent),
            stderr=subprocess.DEVNULL,
            timeout=2,
        )
        return out.decode("utf-8", errors="ignore").strip()[:7]
    except Exception:
        return ""


_BAKAI_GIT_SHA = resolve_bakai_git_sha()
BAKAI_VERSION_DISPLAY = f"{BAKAI_APP_VERSION} · {_BAKAI_GIT_SHA}" if _BAKAI_GIT_SHA else BAKAI_APP_VERSION


def get_bakai_version_info() -> dict[str, str]:
    sha = resolve_bakai_git_sha() or _BAKAI_GIT_SHA
    display = f"{BAKAI_APP_VERSION} · {sha}" if sha else BAKAI_APP_VERSION
    return {"version": BAKAI_APP_VERSION, "commit": sha, "display": display}
