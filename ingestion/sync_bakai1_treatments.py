#!/usr/bin/env python3
"""Sync live BakAI-1 (gurfimilk.base44.app) Treatments & Injections into BakAI-II Neon."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
load_dotenv(REPO_ROOT / ".env.local")
load_dotenv(REPO_ROOT / ".env")

from backend.bakai1_sync import sync_bakai1_treatments  # noqa: E402


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Import live BakAI-1 Treatments & Injections into BakAI-II Neon.")
    p.add_argument("--farm", default="0320013")
    p.add_argument("--reconcile-days", type=int, default=7)
    args = p.parse_args()
    res = sync_bakai1_treatments(farm_id=args.farm, reconcile_days=args.reconcile_days)
    print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
