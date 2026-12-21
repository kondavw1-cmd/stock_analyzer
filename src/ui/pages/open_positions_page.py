from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from config.settings import MONTH_COLS
from src.db.supabase_repo import (
    attach_universe_action,
    fetch_table_data,
    filter_df_to_group_symbols,
    get_group_symbols,
    get_universe_action_map,
    load_universe_df,
)
from src.ui.allocation_config import DEFAULT_ALLOWED_RISK_PCT, get_universe_sizing_config
from src.ui.common import (
    clamp_table_height,
    normalize_symbol,
    resolve_action_history_table,
    safe_divide_series,
)
from src.ui.components import render_page_header_and_kpis
from src.ui.open_positions_ema import attach_ema_breakdown_column
from src.ui.open_positions_ltp import render_open_positions_ltp_bar
from src.ui.portfolio_views import build_zerodha_holdings_view
from src.ui.sector_momentum.sizing import compute_position_risk_metrics
from src.ui.styling import (
    classify_open_price_action,
    color_pnl_cell,
    format_indian_number,
    format_pct,
    style_price_action_cell,
    style_universe_action_cell,
    style_ema_breakdown_cell
)


def _attach_defined_sl_column(df: pd.DataFrame, *, uni_key: str) -> pd.DataFrame:
    """Computes Defined SL [RISK] for consolidated holdings (and per-symbol totals in FIFO view)."""
    if df.empty:
        return df

    out = df.copy()
    sizing_cfg = get_universe_sizing_config(uni_key)
    total_capital = float(sizing_cfg["total_capital"])
    allocation_pct = float(sizing_cfg["allocation_pct"])
    allowed_risk_pct = float(sizing_cfg.get("allowed_risk_pct", DEFAULT_ALLOWED_RISK_PCT))

    qty_series = (
        pd.to_numeric(out["Qty."], errors="coerce").fillna(0.0)
        if "Qty." in out.columns
        else pd.Series(0.0, index=out.index)
    )
    cost_series = (
        pd.to_numeric(out["Invested"], errors="coerce").fillna(0.0)
        if "Invested" in out.columns
        else pd.Series(0.0, index=out.index)
    )
    ltp_series = (
        pd.to_numeric(out["LTP"], errors="coerce").fillna(0.0)
        if "LTP" in out.columns
        else pd.Series(0.0, index=out.index)
    )

    sym_norm = (
        out["Instrument"].map(normalize_symbol)
        if "Instrument" in out.columns
        else pd.Series("", index=out.index)
    )
    is_consolidated = sym_norm.nunique() == len(out)
    sym_tot_cost = cost_series.groupby(sym_norm).sum()
    sym_tot_qty = qty_series.groupby(sym_norm).sum()

    sl_values: list[float | None] = []
    for idx in out.index:
        sym = sym_norm.loc[idx]
        qty_val = float(qty_series.loc[idx])
        cost_val = float(cost_series.loc[idx])
        ltp_val = float(ltp_series.loc[idx])

        if qty_val <= 0:
            sl_values.append(None)
            continue

        sl_cost = float(sym_tot_cost.get(sym, cost_val)) if not is_consolidated and sym else cost_val
        sl_qty = float(sym_tot_qty.get(sym, qty_val)) if not is_consolidated and sym else qty_val
        metrics = compute_position_risk_metrics(
            tot_cost=sl_cost,
            tot_qty=sl_qty,
            ltp_sym=ltp_val,
            total_capital=total_capital,
            allocation_pct=allocation_pct,
            allowed_risk_pct=allowed_risk_pct,
        )
        sl_values.append(float(metrics["Defined SL [RISK]"]))

    out["Defined SL [RISK]"] = sl_values
    return out


def _recalculate_holdings_from_ltp(df: pd.DataFrame) -> pd.DataFrame:
    """Recomputes Cur. val, P&L, Net chg., and Price Action after LTP updates."""
    if df.empty or "LTP" not in df.columns:
        return df

    out = df.copy()
    ltp = pd.to_numeric(out["LTP"], errors="coerce")
    qty = pd.to_numeric(out["Qty."], errors="coerce") if "Qty." in out.columns else pd.Series(0.0, index=out.index)
    inv = pd.to_numeric(out["Invested"], errors="coerce") if "Invested" in out.columns else pd.Series(0.0, index=out.index)

    valid_mask = ltp.notna() & (ltp > 0) & qty.notna() & (qty > 0)
    if not valid_mask.any():
        return out

    cur_val = (qty * ltp).round(2)
    out.loc[valid_mask, "Cur. val"] = cur_val.loc[valid_mask]

    if "Invested" in out.columns:
        pnl = (cur_val - inv).round(2)
        out.loc[valid_mask, "P&L"] = pnl.loc[valid_mask]
        net_chg = safe_divide_series(pnl, inv.where(inv != 0.0)) * 100.0
        out.loc[valid_mask, "Net chg."] = net_chg.loc[valid_mask].round(2)

    out["Price Action"] = out.apply(classify_open_price_action, axis=1)
    return out


def render_open_positions_action_history(
    open_instruments: list[str] | set[str],
    allowed_symbols: set[str],
    group_cfg: dict[str, Any],
) -> None:
    st.markdown("---")
    st.subheader("Monthly Action History (Open Positions)")

    prefix = group_cfg["key_prefix"]
    hist_table = resolve_action_history_table(group_cfg)

    allowed_norm = {normalize_symbol(s) for s in allowed_symbols if normalize_symbol(s)}
    scoped_open_syms = {
        sym
        for s in open_instruments
        for sym in (normalize_symbol(s),)
        if sym and sym in allowed_norm
    }
    if not scoped_open_syms:
        st.info("No open instruments in this Stock Universe Group to match in action history.")
        return

    hist_df = fetch_table_data(hist_table, warn_on_error=False)
    if hist_df.empty or "Instrument" not in hist_df.columns:
        st.info(f"No records found in `{hist_table}`.")
        return

    work = hist_df.copy()
    work["Instrument"] = work["Instrument"].map(normalize_symbol)
    work = work[work["Instrument"].isin(scoped_open_syms)].copy()
    if work.empty:
        st.info("None of the current open positions in this group appear in monthly action history.")
        return

    present_months = [m for m in MONTH_COLS if m in work.columns]
    latest_month = next(
        (m for m in reversed(present_months) if work[m].notna().astype(str).str.strip().ne("").any()),
        present_months[-1] if present_months else None,
    )
    distinct_actions = sorted(
        {
            str(val).strip()
            for m in present_months
            for val in work[m].dropna()
            if str(val).strip() and str(val).strip() != "-"
        }
    )

    f1, f2, f3 = st.columns([1.5, 1.4, 1.4])
    with f1:
        sym_q = (
            st.text_input(
                "Filter Action History Instrument",
                placeholder="Filter open symbol...",
                label_visibility="collapsed",
                key=f"{prefix}_open_pos_ah_sym_filter",
            )
            .strip()
            .upper()
        )
    with f2:
        month_opts = ["Any Month", *present_months]
        default_idx = month_opts.index(latest_month) if latest_month in month_opts else 0
        sel_month = st.selectbox(
            "Month",
            month_opts,
            index=default_idx,
            label_visibility="collapsed",
            key=f"{prefix}_open_pos_ah_month_filter",
        )
    with f3:
        sel_action = st.selectbox(
            "Action",
            ["All Actions", *distinct_actions],
            label_visibility="collapsed",
            key=f"{prefix}_open_pos_ah_action_filter",
        )

    if sym_q:
        work = work[work["Instrument"].str.contains(sym_q, na=False)]

    if sel_action != "All Actions":
        if sel_month != "Any Month" and sel_month in work.columns:
            work = work[work[sel_month].fillna("").astype(str).str.strip() == sel_action]
        elif present_months:
            mask = pd.Series(False, index=work.index)
            for m in present_months:
                mask = mask | (work[m].fillna("").astype(str).str.strip() == sel_action)
            work = work[mask]

    ordered_cols = ["Instrument", *present_months]
    if "Last Updated At" in work.columns:
        ordered_cols.append("Last Updated At")
    extra_cols = [c for c in work.columns if c not in ordered_cols]
    display_df = work[ordered_cols + extra_cols].sort_values("Instrument").reset_index(drop=True)

    for col in (*present_months, "Last Updated At"):
        if col in display_df.columns:
            display_df[col] = display_df[col].fillna("").apply(lambda v: str(v).strip() or "-")

    styled_hist = display_df.style.map(
        style_universe_action_cell,
        subset=[m for m in present_months if m in display_df.columns],
    )
    st.dataframe(
        styled_hist,
        width="stretch",
        hide_index=True,
        height=clamp_table_height(len(display_df), min_h=180, max_h=520),
    )


def page_open_positions(group_name: str, group_cfg: dict[str, Any]) -> None:
    prefix = group_cfg["key_prefix"]
    universe_df = load_universe_df(group_cfg)
    allowed_symbols = get_group_symbols(universe_df)
    action_map = get_universe_action_map(universe_df, group_cfg)

    raw_open_df = fetch_table_data(group_cfg["open_table"])
    raw_closed_df = fetch_table_data(group_cfg["closed_table"], warn_on_error=False)

    open_df = filter_df_to_group_symbols(raw_open_df, allowed_symbols, strict=bool(allowed_symbols))
    closed_df = filter_df_to_group_symbols(raw_closed_df, allowed_symbols, strict=bool(allowed_symbols))

    render_page_header_and_kpis(
        open_df,
        closed_df,
        f"📂 Open Positions — {group_name}",
        f"Showing only {group_name} stocks ({len(allowed_symbols)} universe symbols)",
        show_kpis=True,
    )

    if open_df.empty:
        st.info(f"No active open positions for **{group_name}**.")
        return

    header_col1, header_col2 = st.columns([3, 1.3])
    with header_col1:
        st.subheader("Holdings")
    with header_col2:
        view_mode = st.radio(
            "View Mode",
            ["Zerodha Consolidated", "FIFO Lots (Detailed)"],
            horizontal=True,
            label_visibility="collapsed",
            key=f"{prefix}_open_positions_view_mode",
        )

    consolidate = view_mode == "Zerodha Consolidated"
    view_df = build_zerodha_holdings_view(open_df, consolidate=consolidate)
    existing_action_cols = [c for c in view_df.columns if str(c).strip().lower() == "action"]
    if existing_action_cols:
        view_df = view_df.drop(columns=existing_action_cols)
    view_df = attach_universe_action(view_df, action_map, sym_col="Instrument")
    view_df["Price Action"] = view_df.apply(classify_open_price_action, axis=1)

    # Manual yfinance LTP refresh (updates LTP, Cur. val, P&L, Net chg., and Defined SL [RISK])
    view_df, ltp_status = render_open_positions_ltp_bar(
        view_df,
        uni_key=prefix,
        key_prefix=f"{prefix}_open_pos",
    )
    if ltp_status:
        view_df = _recalculate_holdings_from_ltp(view_df)

    view_df = _attach_defined_sl_column(view_df, uni_key=prefix)

    # EMA 5/13/26 breakdown join (uses session candles if provided, else daily cached yfinance candles)
    candles_by_ticker = st.session_state.get(f"{prefix}_open_pos_ema_candles")
    view_df = attach_ema_breakdown_column(
        view_df,
        candles_by_ticker,
        col_name="EMA Breakdown",
        fetch_if_missing=True,
    )

    tot_inv = float(view_df["Invested"].sum()) if "Invested" in view_df.columns else 0.0
    tot_cur = float(view_df["Cur. val"].sum()) if "Cur. val" in view_df.columns else 0.0
    tot_pnl = float(view_df["P&L"].sum()) if "P&L" in view_df.columns else 0.0
    tot_net_pct = (tot_pnl / tot_inv * 100.0) if tot_inv > 0 else 0.0

    if "Cur. val" in view_df.columns and "Day chg." in view_df.columns:
        day_chg = pd.to_numeric(view_df["Day chg."], errors="coerce").fillna(0.0)
        cur_val = pd.to_numeric(view_df["Cur. val"], errors="coerce").fillna(0.0)
        denom = 1.0 + (day_chg / 100.0)
        prev_val = safe_divide_series(cur_val, denom.where(denom != 0.0, 1.0))
        day_pnl = float((cur_val - prev_val).sum())
        prev_total = float(prev_val.sum())
        day_pnl_pct = (day_pnl / prev_total * 100.0) if prev_total > 0 else 0.0
    else:
        day_pnl, day_pnl_pct = 0.0, 0.0

    k1, k2, k3, k4 = st.columns(4)
    k1.markdown(
        f"<div class='zerodha-kpi-label'>Total investment</div>"
        f"<div class='zerodha-kpi-val'>{format_indian_number(tot_inv)}</div>",
        unsafe_allow_html=True,
    )
    k2.markdown(
        f"<div class='zerodha-kpi-label'>Current value</div>"
        f"<div class='zerodha-kpi-val'>{format_indian_number(tot_cur)}</div>",
        unsafe_allow_html=True,
    )
    day_cls = "zerodha-kpi-sub-pos" if day_pnl >= 0 else "zerodha-kpi-sub-neg"
    day_color = "#198754" if day_pnl >= 0 else "#df514c"
    k3.markdown(
        f"<div class='zerodha-kpi-label'>Day's P&L</div>"
        f"<div class='zerodha-kpi-val' style='color:{day_color};'>"
        f"{format_indian_number(day_pnl)}<span class='{day_cls}'>{format_pct(day_pnl_pct)}</span></div>",
        unsafe_allow_html=True,
    )
    tot_cls = "zerodha-kpi-sub-pos" if tot_pnl >= 0 else "zerodha-kpi-sub-neg"
    tot_color = "#198754" if tot_pnl >= 0 else "#df514c"
    k4.markdown(
        f"<div class='zerodha-kpi-label'>Total P&L</div>"
        f"<div class='zerodha-kpi-val' style='color:{tot_color};'>"
        f"{format_indian_number(tot_pnl)}<span class='{tot_cls}'>{format_pct(tot_net_pct)}</span></div>",
        unsafe_allow_html=True,
    )

    st.markdown("<div style='height: 12px;'></div>", unsafe_allow_html=True)

    available_actions = sorted(
        a for a in view_df["Action"].dropna().astype(str).str.strip().unique() if a and a != "-"
    )
    f1, f2, f3 = st.columns([2, 1.5, 1.5])
    with f1:
        sym_filter = (
            st.text_input(
                "Filter Instrument",
                placeholder="Search symbol (e.g. KOTAKBANK, SSWL)...",
                label_visibility="collapsed",
                key=f"{prefix}_open_pos_search",
            )
            .strip()
            .upper()
        )
    with f2:
        action_filter = st.selectbox(
            "Filter Action",
            ["All Actions", *available_actions],
            label_visibility="collapsed",
            key=f"{prefix}_open_pos_action_filter",
        )
    with f3:
        show_risk_cols = st.checkbox(
            "Show Custom Sizing & Risk Columns",
            value=not consolidate,
            key=f"{prefix}_open_pos_show_risk_cols",
        )

    display_df = view_df.copy()
    if sym_filter and "Instrument" in display_df.columns:
        display_df = display_df[display_df["Instrument"].astype(str).str.upper().str.contains(sym_filter, na=False)]
    if action_filter != "All Actions":
        display_df = display_df[display_df["Action"].astype(str).str.strip() == action_filter]

    if not show_risk_cols:
        zerodha_core = [
            "Instrument",
            "Status",
            "Entry Date",
            "Holding Duration",
            "Qty.",
            "Avg. cost",
            "LTP",
            "Defined SL [RISK]",
            "Invested",
            "Cur. val",
            "P&L",
            "Net chg.",
            "Day chg.",
            "Action",
            "Price Action",
            "EMA Breakdown",
        ]
        display_df = display_df[[c for c in zerodha_core if c in display_df.columns]]
    else:
        ordered_cols = [c for c in display_df.columns if c not in ("Action", "Price Action", "EMA Breakdown")]
        insert_at = ordered_cols.index("Day chg.") + 1 if "Day chg." in ordered_cols else len(ordered_cols)
        for badge_col in ("EMA Breakdown", "Price Action", "Action"):
            if badge_col in display_df.columns:
                ordered_cols.insert(insert_at, badge_col)
        display_df = display_df[ordered_cols]

    styled_source = display_df.copy()
    for col in ("Qty.", "Allowed Shares"):
        if col in styled_source.columns:
            styled_source[col] = pd.to_numeric(styled_source[col], errors="coerce").apply(
                lambda x: f"{int(round(x)):,}" if pd.notna(x) else "-"
            )
    for col in ("Avg. cost", "LTP", "Invested", "Cur. val", "P&L", "Allowed Investment", "Defined SL [RISK]"):
        if col in styled_source.columns:
            styled_source[col] = pd.to_numeric(styled_source[col], errors="coerce").apply(
                lambda x: format_indian_number(x, 2) if pd.notna(x) else "-"
            )
    for col in ("Net chg.", "Day chg."):
        if col in styled_source.columns:
            styled_source[col] = pd.to_numeric(styled_source[col], errors="coerce").apply(
                lambda x: format_pct(x, show_plus=True) if pd.notna(x) else "-"
            )

    if not display_df.empty:
        sub_inv = float(display_df["Invested"].sum()) if "Invested" in display_df.columns else 0.0
        sub_cur = float(display_df["Cur. val"].sum()) if "Cur. val" in display_df.columns else 0.0
        sub_pnl = float(display_df["P&L"].sum()) if "P&L" in display_df.columns else 0.0
        sub_net = (sub_pnl / sub_inv * 100.0) if sub_inv > 0 else 0.0

        total_row = {col: "" for col in styled_source.columns}
        if "Instrument" in total_row:
            total_row["Instrument"] = "Total"
        if "Invested" in total_row:
            total_row["Invested"] = format_indian_number(sub_inv, 2)
        if "Cur. val" in total_row:
            total_row["Cur. val"] = format_indian_number(sub_cur, 2)
        if "P&L" in total_row:
            total_row["P&L"] = format_indian_number(sub_pnl, 2)
        if "Net chg." in total_row:
            total_row["Net chg."] = format_pct(sub_net, show_plus=False)

        styled_source = pd.concat([styled_source, pd.DataFrame([total_row])], ignore_index=True)

    pnl_color_cols = [c for c in ("P&L", "Net chg.", "Day chg.") if c in styled_source.columns]

    def highlight_total_row(row: pd.Series) -> list[str]:
        if str(row.get("Instrument", "")) == "Total":
            return ["font-weight: 700; border-top: 2px solid rgba(150,150,150,0.35);"] * len(row)
        return [""] * len(row)

    styler = (
        styled_source.style.map(color_pnl_cell, subset=pnl_color_cols)
        .map(style_universe_action_cell, subset=["Action"] if "Action" in styled_source.columns else [])
        .map(style_price_action_cell, subset=["Price Action"] if "Price Action" in styled_source.columns else [])
        .map(style_ema_breakdown_cell, subset=["EMA Breakdown"] if "EMA Breakdown" in styled_source.columns else [])
        .apply(highlight_total_row, axis=1)
    )
    st.dataframe(styler, width="stretch", hide_index=True, height=clamp_table_height(len(styled_source)))

    open_syms = (
        open_df["Instrument"].map(normalize_symbol).dropna().unique().tolist()
        if "Instrument" in open_df.columns
        else []
    )
    render_open_positions_action_history([s for s in open_syms if s], allowed_symbols, group_cfg)