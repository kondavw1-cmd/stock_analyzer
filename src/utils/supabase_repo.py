from __future__ import annotations

from typing import Any, Dict, Optional, Set

import pandas as pd
import requests
import streamlit as st

from src.config.universes import UNIVERSE_GROUPS
from src.utils.supabase_client import get_supabase_client


@st.cache_resource
def load_supabase():
    return get_supabase_client()


@st.cache_data(ttl=600)
def fetch_table_data(table_name: str, warn_on_error: bool = True) -> pd.DataFrame:
    supabase = load_supabase()
    if not supabase or not table_name:
        return pd.DataFrame()
    try:
        response = supabase.table(table_name).select("*").execute()
        data = response.data
        return pd.DataFrame(data) if data else pd.DataFrame()
    except Exception as e:
        if warn_on_error:
            st.warning(f"Error fetching table '{table_name}': {e}")
        return pd.DataFrame()


def load_universe_df(group_cfg: dict) -> pd.DataFrame:
    tables = group_cfg.get("universe_tables", [])
    for idx, tbl in enumerate(tables):
        is_last = idx == len(tables) - 1
        df = fetch_table_data(tbl, warn_on_error=is_last)
        if isinstance(df, pd.DataFrame) and not df.empty:
            return df
    return pd.DataFrame()


def get_group_symbols(universe_df: pd.DataFrame) -> Set[str]:
    if universe_df is None or universe_df.empty:
        return set()
    sym_col = next((c for c in ["Instrument", "Symbol", "symbol"] if c in universe_df.columns), None)
    if not sym_col:
        return set()
    return {
        str(s).strip().upper()
        for s in universe_df[sym_col].dropna()
        if str(s).strip()
    }


def filter_df_to_group_symbols(
    df: pd.DataFrame,
    allowed_symbols: Set[str],
    strict: bool = True,
) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    sym_col = next((c for c in ["Instrument", "Symbol", "symbol"] if c in df.columns), None)
    if not sym_col:
        return pd.DataFrame() if strict else df.copy()
    if not allowed_symbols:
        return pd.DataFrame() if strict else df.copy()

    work = df.copy()
    norm_syms = work[sym_col].astype(str).str.strip().str.upper()
    return work[norm_syms.isin(allowed_symbols)].copy()


def get_universe_action_map(
    universe_df: Optional[pd.DataFrame] = None,
    group_cfg: Optional[dict] = None,
) -> Dict[str, str]:
    df = universe_df
    if df is None or df.empty:
        df = load_universe_df(group_cfg or UNIVERSE_GROUPS["Nifty 750"])

    if df is None or df.empty:
        return {}

    sym_col = next((c for c in ["Instrument", "Symbol", "symbol"] if c in df.columns), None)
    act_col = next((c for c in ["ACTION", "Action", "action"] if c in df.columns), None)
    if not sym_col or not act_col:
        return {}

    cleaned = df[[sym_col, act_col]].dropna(subset=[sym_col]).copy()
    cleaned[sym_col] = cleaned[sym_col].astype(str).str.strip().str.upper()
    cleaned[act_col] = cleaned[act_col].fillna("-").astype(str).str.strip()
    cleaned = cleaned[cleaned[act_col] != ""]

    return dict(zip(cleaned[sym_col], cleaned[act_col]))


def attach_universe_action(
    df: pd.DataFrame,
    action_map: Dict[str, str],
    sym_col: str = "Instrument",
) -> pd.DataFrame:
    out = df.copy()
    if sym_col in out.columns and action_map:
        out["Action"] = (
            out[sym_col]
            .astype(str)
            .str.strip()
            .str.upper()
            .map(action_map)
            .fillna("-")
        )
    else:
        out["Action"] = "-"
    return out


def trigger_github_workflow(
    workflow_file: str,
    inputs: dict[str, str] | None = None,
    ref: str | None = None,
) -> tuple[bool, str]:
    gh_cfg = st.secrets.get("github", {})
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
    payload: dict[str, object] = {"ref": branch}
    if inputs:
        payload["inputs"] = inputs

    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=15)
        if resp.status_code == 204:
            return True, f"Dispatched `{workflow_file}` on `{branch}`."
        return False, f"GitHub API error ({resp.status_code}): {resp.text}"
    except Exception as exc:
        return False, f"Request failed: {exc}"


def upsert_classifications(table_name: str, rows: list[dict[str, str]]) -> None:
    supabase = load_supabase()
    if supabase is None:
        raise RuntimeError("Supabase client is not initialized.")
    supabase.table(table_name).upsert(rows, on_conflict="Instrument").execute()
    st.cache_data.clear()