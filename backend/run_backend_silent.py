"""Windowless launcher for the BakAI-II FastAPI backend under pythonw.exe."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description="Run BakAI-II FastAPI backend silently")
    parser.add_argument("--log-file", default=r"C:\BakAI2_Data\logs\backend.log")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    os.chdir(repo_root)
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))

    log_path = Path(args.log_file)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_fh = open(log_path, "a", encoding="utf-8", buffering=1)
    sys.stdout = log_fh
    sys.stderr = log_fh

    logging.basicConfig(
        stream=log_fh,
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        force=True,
    )

    import uvicorn

    log_config = uvicorn.config.LOGGING_CONFIG.copy()
    for handler in log_config.get("handlers", {}).values():
        if isinstance(handler, dict) and handler.get("class") == "logging.StreamHandler":
            handler["stream"] = "ext://sys.stderr"
    for formatter in log_config.get("formatters", {}).values():
        if isinstance(formatter, dict):
            formatter["use_colors"] = False

    uvicorn.run(
        "backend.main:app",
        host=args.host,
        port=args.port,
        log_config=log_config,
        use_colors=False,
        access_log=True,
    )


if __name__ == "__main__":
    main()
