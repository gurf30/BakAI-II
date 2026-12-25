"""Shared multi-farm database connection helper for all BakAI-II ingestion modules."""
from __future__ import annotations

import contextlib
import contextvars
import os
from pathlib import Path
from typing import Iterator

import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import RealDictCursor

_ACTIVE_INGEST_FARM: contextvars.ContextVar[str] = contextvars.ContextVar("bakai_ingest_farm_id", default="")


@contextlib.contextmanager
def farm_db_context(farm_id: str | None) -> Iterator[None]:
    """Bind a farm_id for nested ingestion calls inside the current thread/worker."""
    token = _ACTIVE_INGEST_FARM.set((farm_id or "").strip())
    try:
        yield
    finally:
        _ACTIVE_INGEST_FARM.reset(token)


def get_farm_ingestion_conn(
    farm_id: str | None = None,
    *,
    dict_cursor: bool = False,
    connect_timeout: int = 30,
):
    """Open a PostgreSQL connection for the target farm (preserving expected tuple vs dict cursor)."""
    repo_root = Path(__file__).resolve().parents[1]
    load_dotenv(repo_root / ".env")
    load_dotenv(repo_root / ".env.local", override=True)
    load_dotenv(".env.local")

    fid = (farm_id or _ACTIVE_INGEST_FARM.get() or os.getenv("BAKAI_FARM_ID") or "").strip()
    if fid:
        from backend.auth import ensure_farm_core_schema, resolve_farm_db_dsn

        dsn = resolve_farm_db_dsn(fid)
        kwargs = {"connect_timeout": connect_timeout}
        if dict_cursor:
            kwargs["cursor_factory"] = RealDictCursor
        conn = psycopg2.connect(dsn, **kwargs)
        try:
            ensure_farm_core_schema(conn, farm_id=fid)
        except Exception:
            conn.close()
            raise
        return conn

    url = os.getenv("DATABASE_URL") or os.getenv("NEON_DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    kwargs = {"connect_timeout": connect_timeout}
    if dict_cursor:
        kwargs["cursor_factory"] = RealDictCursor
    return psycopg2.connect(url, **kwargs)
