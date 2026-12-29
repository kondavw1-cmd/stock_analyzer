from __future__ import annotations

import pandas as pd
import streamlit as st

from src.ui.common import find_first_col
from src.ui.styling import format_indian_number


def _safe_col_sum(df: pd.DataFrame | None, col: str | None) -> float:
    if df is None or df.empty or not col or col not in df.columns:
        return 0.0
    return float(pd.to_numeric(df[col], errors="coerce").fillna(0.0).sum())


def render_page_header_and_kpis(
    open_df: pd.DataFrame | None,
    closed_df: pd.DataFrame | None,
    title: str,
    subtitle: str = "",
    show_kpis: bool = False,
    open_kpi_df: pd.DataFrame | None = None,
) -> None:
    st.title(title)
    if subtitle:
        st.caption(subtitle)

    if not show_kpis:
        st.markdown("---")
        return

    open_safe = open_df if isinstance(open_df, pd.DataFrame) else pd.DataFrame()
    kpi_open_safe = open_kpi_df if isinstance(open_kpi_df, pd.DataFrame) else open_safe
    closed_safe = closed_df if isinstance(closed_df, pd.DataFrame) else pd.DataFrame()

    total_invested = _safe_col_sum(kpi_open_safe, "Invested")
    total_current_val = _safe_col_sum(kpi_open_safe, "Cur. val")
    total_open_pnl = _safe_col_sum(kpi_open_safe, "P&L")

    net_col = find_first_col(closed_safe, ("Net Pnl", "Net P&L", "Net PnL"))
    total_realized_pnl = _safe_col_sum(closed_safe, net_col)

    unique_symbols_count = (
        int(open_safe["Instrument"].nunique())
        if not open_safe.empty and "Instrument" in open_safe.columns
        else 0
    )

    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric("Active Holdings (Lots)", f"{unique_symbols_count} ({len(open_safe)})")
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
    raw = st.session_state.get(status_key)
    if raw is None:
        return
    if not isinstance(raw, (tuple, list)) or len(raw) != 2:
        st.session_state.pop(status_key, None)
        return

    level, msg = raw
    st.session_state.pop(status_key, None)
    if level == "success":
        st.success(msg)
    elif level == "info":
        st.info(msg)
    else:
        st.error(msg)