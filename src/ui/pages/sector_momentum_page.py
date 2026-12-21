from __future__ import annotations

from typing import Any

from src.db.supabase_repo import (
    fetch_table_data,
    filter_df_to_group_symbols,
    get_group_symbols,
    get_session_supabase,
    load_universe_df,
)
from src.ui.auth import has_permission
from src.ui.common import (
    normalize_universe_key,
    prepare_display_history_df,
    resolve_history_table,
    resolve_scores_table,
)
from src.ui.sector_momentum_tab import render_sector_momentum_tab


def page_sector_momentum(group_name: str, group_cfg: dict[str, Any]) -> None:
    supabase = get_session_supabase()
    scope = group_cfg.get("momentum_scope")
    uni_key = normalize_universe_key(universe=scope, scope=scope, group_name=group_name)
    scores_table = resolve_scores_table(uni_key, group_cfg=group_cfg)

    raw_universe_df = load_universe_df(group_cfg)
    universe_df = prepare_display_history_df(
        raw_universe_df,
        universe=uni_key,
        scope=scope,
        group_name=group_name,
        table_name=scores_table,
    )
    allowed_symbols = get_group_symbols(universe_df)

    raw_open_df = fetch_table_data(group_cfg["open_table"], warn_on_error=False)
    raw_closed_df = fetch_table_data(group_cfg["closed_table"], warn_on_error=False)

    open_df = filter_df_to_group_symbols(raw_open_df, allowed_symbols, strict=bool(allowed_symbols))
    closed_df = filter_df_to_group_symbols(raw_closed_df, allowed_symbols, strict=bool(allowed_symbols))

    momentum_table = resolve_history_table(uni_key, group_cfg=group_cfg)

    render_sector_momentum_tab(
        supabase=supabase,
        df_scored_results=universe_df,
        open_journal_df=open_df,
        closed_journal_df=closed_df,
        universe=scope or uni_key,
        group_name=group_name,
        history_table=momentum_table,
        can_edit_remarks=has_permission("edit_remarks"),
    )