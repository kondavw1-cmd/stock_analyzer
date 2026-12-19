from __future__ import annotations

import pandas as pd
import streamlit as st

from src.ui.styling import format_indian_number


def render_page_header_and_kpis(
    open_df: pd.DataFrame,
    closed_df: pd.DataFrame,
    title: str,
    subtitle: str = "",
    show_kpis: bool = False,
) -> None:
    st.title(title)
    if subtitle:
        st.caption(subtitle)

    if not show_kpis:
        st.markdown("---")
        return

    total_invested = (
        float(pd.to_numeric(open_df["Invested"], errors="coerce").fillna(0.0).sum())
        if not open_df.empty and "Invested" in open_df.columns
        else 0.0
    )
    total_current_val = (
        float(pd.to_numeric(open_df["Cur. val"], errors="coerce").fillna(0.0).sum())
        if not open_df.empty and "Cur. val" in open_df.columns
        else 0.0
    )
    total_open_pnl = (
        float(pd.to_numeric(open_df["P&L"], errors="coerce").fillna(0.0).sum())
        if not open_df.empty and "P&L" in open_df.columns
        else 0.0
    )
    net_col = next(
        (c for c in ["Net Pnl", "Net P&L", "Net PnL"] if not closed_df.empty and c in closed_df.columns),
        None,
    )
    total_realized_pnl = (
        float(pd.to_numeric(closed_df[net_col], errors="coerce").fillna(0.0).sum())
        if net_col
        else 0.0
    )
    unique_symbols_count = (
        int(open_df["Instrument"].nunique())
        if not open_df.empty and "Instrument" in open_df.columns
        else 0
    )

    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric("Active Holdings (Lots)", f"{unique_symbols_count} ({len(open_df)})")
    col2.metric("Total Invested", f"₹{format_indian_number(total_invested)}")
    col3.metric("Current Value", f"₹{format_indian_number(total_current_val)}")
    col4.metric(
        "Open P&L",
        f"₹{format_indian_number(total_open_pnl)}",
        delta_color="normal" if total_open_pnl >= 0 else "inverse",
    )
    col5.metric(
        "Realized P&L",
        f"₹{format_indian_number(total_realized_pnl)}",
        delta_color="normal" if total_realized_pnl >= 0 else "inverse",
    )
    st.markdown("---")


def render_stored_status(status_key: str) -> None:
    if status_key in st.session_state:
        level, msg = st.session_state.pop(status_key)
        if level == "success":
            st.success(msg)
        elif level == "info":
            st.info(msg)
        else:
            st.error(msg)