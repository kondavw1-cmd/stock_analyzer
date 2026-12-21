from __future__ import annotations

from typing import Any

import pandas as pd
import requests
import streamlit as st

from config.settings import UNIVERSE_GROUPS
from src.db.supabase_client import fetch_all_rows_paginated, get_supabase_client
from src.utils.common import normalize_symbol


@st.cache_resource
def load_supabase():
    """Base Supabase client for initial sign-in calls."""
    return get_supabase_client()


def get_session_supabase():
    """Returns a Supabase client bound to the current user's JWT session when available."""
    access_token = st.session_state.get("auth_access_token")
    refresh_token = st.session_state.get("auth_refresh_token")

    if not access_token or not refresh_token:
        return load_supabase()

    client = st.session_state.get("_authed_supabase_client")
    if client is None:
        client = get_supabase_client()
        st.session_state["_authed_supabase_client"] = client

    try:
        client.auth.set_session(access_token, refresh_token)
    except Exception:
        pass
    return client


def _cache_scope_key() -> str:
    user = st.session_state.get("auth_user") or {}
    profile = st.session_state.get("user_profile") or {}
    user_id = user.get("id") if isinstance(user, dict) else getattr(user, "id", None)
    role = profile.get("role", "anon") if isinstance(profile, dict) else "anon"
    return f"{user_id or 'anon'}:{role}"


def invalidate_table_cache(table_name: str | None = None) -> None:
    """Clears cached table data."""
    _ = table_name
    _fetch_table_data_cached.clear()


@st.cache_data(ttl=600)
def _fetch_table_data_cached(
    scope_key: str,
    table_name: str,
    warn_on_error: bool = True,
) -> pd.DataFrame:
    _ = scope_key
    supabase = get_session_supabase()
    if not supabase or not table_name:
        return pd.DataFrame()
    try:
        rows = fetch_all_rows_paginated(supabase, table_name)
        return pd.DataFrame(rows) if rows else pd.DataFrame()
    except Exception as exc:
        if warn_on_error:
            st.warning(f"Error fetching table '{table_name}': {exc}")
        return pd.DataFrame()


def fetch_table_data(table_name: str, warn_on_error: bool = True) -> pd.DataFrame:
    return _fetch_table_data_cached(_cache_scope_key(), table_name, warn_on_error)


def load_universe_df(group_cfg: dict[str, Any]) -> pd.DataFrame:
    tables = group_cfg.get("universe_tables", [])
    for idx, tbl in enumerate(tables):
        is_last = idx == len(tables) - 1
        df = fetch_table_data(tbl, warn_on_error=is_last)
        if isinstance(df, pd.DataFrame) and not df.empty:
            return df
    return pd.DataFrame()


def get_group_symbols(universe_df: pd.DataFrame) -> set[str]:
    if universe_df is None or universe_df.empty:
        return set()
    sym_col = next((c for c in ["Instrument", "Symbol", "symbol"] if c in universe_df.columns), None)
    if not sym_col:
        return set()
    return {normalize_symbol(s) for s in universe_df[sym_col].dropna() if normalize_symbol(s)}


def filter_df_to_group_symbols(
    df: pd.DataFrame,
    allowed_symbols: set[str],
    strict: bool = True,
) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    sym_col = next((c for c in ["Instrument", "Symbol", "symbol"] if c in df.columns), None)
    if not sym_col:
        return pd.DataFrame() if strict else df.copy()
    if not allowed_symbols:
        return pd.DataFrame() if strict else df.copy()

    norm_allowed = {normalize_symbol(s) for s in allowed_symbols if normalize_symbol(s)}
    norm_syms = df[sym_col].map(normalize_symbol)
    return df[norm_syms.isin(norm_allowed)].copy()


def get_universe_action_map(
    universe_df: pd.DataFrame | None = None,
    group_cfg: dict[str, Any] | None = None,
) -> dict[str, str]:
    df = universe_df
    if df is None or df.empty:
        fallback_cfg = group_cfg or next(iter(UNIVERSE_GROUPS.values()), {})
        df = load_universe_df(fallback_cfg)

    if df is None or df.empty:
        return {}

    sym_col = next((c for c in ["Instrument", "Symbol", "symbol"] if c in df.columns), None)
    act_col = next((c for c in ["ACTION", "Action", "action"] if c in df.columns), None)
    if not sym_col or not act_col:
        return {}

    cleaned = df[[sym_col, act_col]].dropna(subset=[sym_col]).copy()
    cleaned[sym_col] = cleaned[sym_col].map(normalize_symbol)
    cleaned[act_col] = cleaned[act_col].fillna("-").astype(str).str.strip()
    cleaned = cleaned[(cleaned[sym_col] != "") & (cleaned[act_col] != "")]
    return dict(zip(cleaned[sym_col], cleaned[act_col]))


def attach_universe_action(
    df: pd.DataFrame,
    action_map: dict[str, str],
    sym_col: str = "Instrument",
) -> pd.DataFrame:
    out = df.copy()
    if sym_col in out.columns and action_map:
        out["Action"] = out[sym_col].map(normalize_symbol).map(action_map).fillna("-")
    else:
        out["Action"] = "-"
    return out


def upsert_classifications(table_name: str, rows: list[dict[str, str]]) -> None:
    supabase = get_session_supabase()
    if not supabase:
        raise RuntimeError("Supabase client is not initialized.")
    supabase.table(table_name).upsert(rows, on_conflict="Instrument").execute()
    invalidate_table_cache(table_name)


def trigger_github_workflow(
    workflow_file: str,
    inputs: dict[str, str] | None = None,
    ref: str | None = None,
) -> tuple[bool, str]:
    try:
        gh_cfg = st.secrets.get("github", {})
    except Exception:
        gh_cfg = {}

    owner = gh_cfg.get("owner", "")
    repo = gh_cfg.get("repo", "")
    token = gh_cfg.get("token", "")
    branch = ref or gh_cfg.get("branch", "main")

    if not all([owner, repo, token]):
        return False, "Missing `[github]` `owner`, `repo`, or `token` in Streamlit secrets."

    url = f"https://api.github.com/repos/{owner}/{repo}/actions/workflows/{workflow_file}/dispatches"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    payload: dict[str, Any] = {"ref": branch}
    if inputs:
        payload["inputs"] = inputs

    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=15)
        if resp.status_code == 204:
            return True, f"Dispatched `{workflow_file}` on `{branch}`."
        return False, f"GitHub API error ({resp.status_code}): {resp.text}"
    except Exception as exc:
        return False, f"Request failed: {exc}"