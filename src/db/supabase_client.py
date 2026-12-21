from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

from dotenv import load_dotenv
from supabase import Client, create_client

_PLACEHOLDERS = {"", "YOUR_SUPABASE_URL", "YOUR_SUPABASE_KEY", "CHANGE_ME"}


def ensure_dotenv_loaded() -> None:
    """Loads .env once at entrypoint boundaries without import-time mutation."""
    load_dotenv(override=False)


def _read_secret(key: str) -> str:
    env_val = (os.getenv(key) or "").strip()
    if env_val:
        return env_val

    try:
        import streamlit as st

        secrets: Any = getattr(st, "secrets", None)
        if secrets is not None and key in secrets:
            val = secrets[key]
            return "" if val is None else str(val).strip()
    except Exception:
        pass

    return ""


@lru_cache(maxsize=8)
def _create_cached_client(url: str, key: str) -> Client:
    return create_client(url, key)


def clear_supabase_client_cache() -> None:
    _create_cached_client.cache_clear()


def get_supabase_client(*, prefer_service_role: bool = False) -> Client:
    """Returns a cached Supabase client using env vars first, then Streamlit secrets."""
    ensure_dotenv_loaded()
    supabase_url = _read_secret("SUPABASE_URL")

    if prefer_service_role:
        supabase_key = _read_secret("SUPABASE_SERVICE_ROLE_KEY") or _read_secret("SUPABASE_KEY")
    else:
        supabase_key = (
            _read_secret("SUPABASE_ANON_KEY")
            or _read_secret("SUPABASE_KEY")
            or _read_secret("SUPABASE_SERVICE_ROLE_KEY")
        )

    if (
        not supabase_url
        or not supabase_key
        or supabase_url in _PLACEHOLDERS
        or supabase_key in _PLACEHOLDERS
    ):
        raise ValueError(
            "Supabase URL and Key are missing or invalid. "
            "Check .streamlit/secrets.toml or environment variables."
        )

    return _create_cached_client(supabase_url, supabase_key)


def fetch_all_rows_paginated(
    client: Any,
    table_name: str,
    *,
    columns: str = "*",
    page_size: int = 1000,
    filters: Any = None,
) -> list[dict[str, Any]]:
    """Fetches rows from a Supabase table in pages to avoid PostgREST truncation."""
    rows: list[dict[str, Any]] = []
    offset = 0
    while True:
        query = client.table(table_name).select(columns)
        if callable(filters):
            query = filters(query)
        res = query.range(offset, offset + page_size - 1).execute()
        batch = res.data or []
        if not batch:
            break
        rows.extend(batch)
        if len(batch) < page_size:
            break
        offset += page_size
    return rows