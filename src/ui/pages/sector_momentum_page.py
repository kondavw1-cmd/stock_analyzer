from __future__ import annotations

import inspect

from src.ui.auth import has_permission
from src.ui.sector_momentum_tab import render_sector_momentum_tab
from src.utils.supabase_repo import (
    fetch_table_data,
    filter_df_to_group_symbols,
    get_group_symbols,
    get_session_supabase,
    load_universe_df,
)


def page_sector_momentum(group_name: str, group_cfg: dict) -> None:
    supabase = get_session_supabase()
    universe_df = load_universe_df(group_cfg)
    allowed_symbols = get_group_symbols(universe_df)

    raw_open_df = fetch_table_data(group_cfg["open_table"], warn_on_error=False)
    raw_closed_df = fetch_table_data(group_cfg["closed_table"], warn_on_error=False)

    open_df = filter_df_to_group_symbols(raw_open_df, allowed_symbols, strict=bool(allowed_symbols))
    closed_df = filter_df_to_group_symbols(raw_closed_df, allowed_symbols, strict=bool(allowed_symbols))

    momentum_table = group_cfg.get(
        "momentum_history_table",
        "hierarchy_momentum_history_751_1000"
        if group_cfg.get("momentum_scope") == "nifty_751_1000"
        else "hierarchy_momentum_history_750",
    )

    can_edit_remarks = has_permission("edit_remarks")

    sig = inspect.signature(render_sector_momentum_tab)
    call_kwargs = {}
    if "supabase" in sig.parameters:
        call_kwargs["supabase"] = supabase
    if "universe" in sig.parameters:
        call_kwargs["universe"] = group_cfg.get("momentum_scope")
    elif "scope" in sig.parameters:
        call_kwargs["scope"] = group_cfg.get("momentum_scope")
    if "group_name" in sig.parameters:
        call_kwargs["group_name"] = group_name
    if "history_table" in sig.parameters:
        call_kwargs["history_table"] = momentum_table
    if "df_scored_results" in sig.parameters:
        call_kwargs["df_scored_results"] = universe_df
    elif "universe_df" in sig.parameters:
        call_kwargs["universe_df"] = universe_df
    if "open_journal_df" in sig.parameters:
        call_kwargs["open_journal_df"] = open_df
    if "closed_journal_df" in sig.parameters:
        call_kwargs["closed_journal_df"] = closed_df
    if "can_edit_remarks" in sig.parameters:
        call_kwargs["can_edit_remarks"] = can_edit_remarks
    elif "allow_edit_remarks" in sig.parameters:
        call_kwargs["allow_edit_remarks"] = can_edit_remarks
    elif "read_only" in sig.parameters:
        call_kwargs["read_only"] = not can_edit_remarks

    render_sector_momentum_tab(**call_kwargs)