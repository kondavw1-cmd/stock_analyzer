from __future__ import annotations

import pandas as pd
import streamlit as st

from src.ui.portfolio_views import build_closed_history_view
from src.ui.components import render_page_header_and_kpis
from src.ui.styling import (
    classify_closed_price_action,
    color_pnl_cell,
    format_indian_number,
    format_pct,
    style_price_action_cell,
    style_universe_action_cell,
)
from src.utils.supabase_repo import (
    attach_universe_action,
    fetch_table_data,
    filter_df_to_group_symbols,
    get_group_symbols,
    get_universe_action_map,
    load_universe_df,
)


def page_closed_history(group_name: str, group_cfg: dict) -> None:
    prefix = group_cfg["key_prefix"]
    universe_df = load_universe_df(group_cfg)
    allowed_symbols = get_group_symbols(universe_df)
    action_map = get_universe_action_map(universe_df, group_cfg)

    raw_open_df = fetch_table_data(group_cfg["open_table"], warn_on_error=False)
    raw_closed_df = fetch_table_data(group_cfg["closed_table"])

    open_df = filter_df_to_group_symbols(raw_open_df, allowed_symbols, strict=bool(allowed_symbols))
    closed_df = filter_df_to_group_symbols(raw_closed_df, allowed_symbols, strict=bool(allowed_symbols))

    render_page_header_and_kpis(
        open_df,
        closed_df,
        f"📜 Closed Trade History — {group_name}",
        f"Showing only {group_name} closed trades ({len(allowed_symbols)} universe symbols)",
        show_kpis=True,
    )

    if closed_df.empty:
        st.info(f"No closed trade records found for **{group_name}**.")
        return

    c_head1, c_head2 = st.columns([3, 1.3])
    with c_head1:
        st.subheader("Closed Trades")
    with c_head2:
        mode = st.radio(
            "Closed View Mode",
            ["Consolidated by Symbol", "Detailed Lots"],
            horizontal=True,
            label_visibility="collapsed",
            key=f"{prefix}_closed_view_mode",
        )

    view_df = build_closed_history_view(closed_df, consolidate=(mode == "Consolidated by Symbol"))
    sym_col = next((c for c in ["Instrument", "Symbol"] if c in view_df.columns), None)
    if sym_col:
        view_df = attach_universe_action(view_df, action_map, sym_col=sym_col)
    view_df["Outcome"] = view_df.apply(classify_closed_price_action, axis=1)

    f1, f2, f3 = st.columns([2, 1.5, 1.5])
    with f1:
        q = (
            st.text_input(
                "Filter Closed Symbol",
                placeholder="Search symbol...",
                label_visibility="collapsed",
                key=f"{prefix}_closed_search",
            )
            .strip()
            .upper()
        )
    with f2:
        outcomes = ["All Outcomes"] + sorted(
            [o for o in view_df["Outcome"].dropna().unique() if str(o).strip() not in ("", "-")]
        )
        sel_outcome = st.selectbox(
            "Outcome Filter",
            outcomes,
            label_visibility="collapsed",
            key=f"{prefix}_closed_outcome",
        )
    with f3:
        actions = ["All Actions"] + sorted(
            [a for a in view_df["Action"].dropna().unique() if str(a).strip() not in ("", "-")]
        )
        sel_action = st.selectbox(
            "Action Filter",
            actions,
            label_visibility="collapsed",
            key=f"{prefix}_closed_action",
        )

    display_df = view_df.copy()
    if q and sym_col:
        display_df = display_df[display_df[sym_col].astype(str).str.upper().str.contains(q, na=False)]
    if sel_outcome != "All Outcomes":
        display_df = display_df[display_df["Outcome"] == sel_outcome]
    if sel_action != "All Actions":
        display_df = display_df[display_df["Action"] == sel_action]

    num_fmt_cols = [
        c
        for c in [
            "Avg. Buy Cost",
            "Avg. Sell Cost",
            "Buy Value",
            "Sell Value",
            "Gross P&L",
            "Charges",
            "Net Pnl",
            "Net P&L",
            "Net PnL",
        ]
        if c in display_df.columns
    ]
    pct_fmt_cols = [c for c in ["Net Pnl Pct", "Net chg."] if c in display_df.columns]

    styled = display_df.copy()
    for c in num_fmt_cols:
        styled[c] = pd.to_numeric(styled[c], errors="coerce").apply(
            lambda x: format_indian_number(x, 2) if pd.notna(x) else "-"
        )
    for c in pct_fmt_cols:
        styled[c] = pd.to_numeric(styled[c], errors="coerce").apply(
            lambda x: format_pct(x, show_plus=True) if pd.notna(x) else "-"
        )

    color_cols = [
        c
        for c in ["Gross P&L", "Net Pnl", "Net P&L", "Net PnL", "Net Pnl Pct", "Net chg."]
        if c in styled.columns
    ]
    styler = (
        styled.style
        .map(color_pnl_cell, subset=color_cols)
        .map(style_universe_action_cell, subset=["Action"] if "Action" in styled.columns else [])
        .map(style_price_action_cell, subset=["Outcome"] if "Outcome" in styled.columns else [])
    )

    row_height = 36
    table_height = min(max((len(styled) + 1) * row_height + 12, 220), 760)
    st.dataframe(styler, use_container_width=True, hide_index=True, height=table_height)