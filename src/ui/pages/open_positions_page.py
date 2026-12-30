from __future__ import annotations

import math
from typing import Any

import pandas as pd
import streamlit as st
import yfinance as yf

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
    style_ema_breakdown_cell,
    style_price_action_cell,
    style_universe_action_cell,
    classify_circuit_from_day_chg,
    style_circuit_cell
)

try:
    from src.ui.open_positions_ltp import fetch_cached_nse_ltp_map as _external_fetch_ltp_map
except ImportError:  # pragma: no cover
    _external_fetch_ltp_map = None


@st.cache_data(ttl=900, show_spinner=False)
def _fetch_nse_ltp_map_cached(
    symbols: tuple[str, ...],
    cache_bust: int = 0,
) -> dict[str, dict[str, float]]:
    """Fetches NSE LTP and day % change via yfinance with TTL caching."""
    _ = cache_bust
    if _external_fetch_ltp_map is not None:
        try:
            ext = _external_fetch_ltp_map(symbols, cache_bust=cache_bust)
            if isinstance(ext, dict) and ext:
                return ext
        except Exception:
            pass

    clean_syms = [normalize_symbol(s) for s in symbols if normalize_symbol(s)]
    if not clean_syms:
        return {}

    ticker_map = {f"{s}.NS": s for s in clean_syms}
    tickers = list(ticker_map.keys())
    results: dict[str, dict[str, float]] = {}

    try:
        data = yf.download(
            tickers=tickers,
            period="5d",
            interval="1d",
            group_by="ticker",
            auto_adjust=True,
            progress=False,
            threads=True,
        )
    except Exception:
        return {}

    if data is None or data.empty:
        return {}

    for yf_sym, raw_sym in ticker_map.items():
        try:
            if isinstance(data.columns, pd.MultiIndex):
                if yf_sym not in data.columns.get_level_values(0):
                    continue
                close = pd.to_numeric(data[yf_sym]["Close"], errors="coerce").dropna()
            else:
                close = pd.to_numeric(data["Close"], errors="coerce").dropna()

            if close.empty:
                continue
            ltp = float(close.iloc[-1])
            if ltp <= 0:
                continue
            prev_close = float(close.iloc[-2]) if len(close) >= 2 else ltp
            day_chg_pct = ((ltp - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0
            results[raw_sym] = {
                "ltp": round(ltp, 4),
                "day_chg_pct": round(day_chg_pct, 2),
            }
        except Exception:
            continue

    return results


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


def _attach_sizing_columns(df: pd.DataFrame, *, uni_key: str) -> pd.DataFrame:
    """Computes remaining Allowed Investment (cap - Invested) and Allowed Shares."""
    if df.empty:
        return df

    out = df.copy()
    sizing_cfg = get_universe_sizing_config(uni_key) or {}

    default_capital = (
        300000.0
        if uni_key.startswith("nifty_750")
        else float(sizing_cfg.get("total_capital") or 300000.0)
    )
    default_alloc_pct = 6.5
    default_cap = round(default_capital * default_alloc_pct / 100.0, 2)  # ₹19,500.00

    total_capital = float(sizing_cfg.get("total_capital") or 0.0)
    allocation_pct = float(sizing_cfg.get("allocation_pct") or 0.0)
    per_stock_cap = (
        round(total_capital * allocation_pct / 100.0, 2)
        if total_capital > 0 and allocation_pct > 0
        else 0.0
    )
    if per_stock_cap < 1000.0:
        per_stock_cap = default_cap

    qty_series = (
        pd.to_numeric(out["Qty."], errors="coerce").fillna(0.0)
        if "Qty." in out.columns
        else pd.Series(0.0, index=out.index)
    )
    inv_series = (
        pd.to_numeric(out["Invested"], errors="coerce").fillna(0.0)
        if "Invested" in out.columns
        else pd.Series(0.0, index=out.index)
    )
    ltp_series = (
        pd.to_numeric(out["LTP"], errors="coerce")
        if "LTP" in out.columns
        else pd.Series(0.0, index=out.index)
    )
    avg_cost_series = (
        pd.to_numeric(out["Avg. cost"], errors="coerce")
        if "Avg. cost" in out.columns
        else pd.Series(0.0, index=out.index)
    )
    ref_price = ltp_series.where(ltp_series > 0, avg_cost_series)

    allowed_inv_vals: list[float] = []
    allowed_shares_vals: list[int] = []
    for idx in out.index:
        invested_val = max(0.0, float(inv_series.loc[idx]))
        rem_inv = round(max(0.0, per_stock_cap - invested_val), 2)
        price_val = float(ref_price.loc[idx]) if pd.notna(ref_price.loc[idx]) else 0.0
        cur_qty = max(0.0, float(qty_series.loc[idx]))

        if per_stock_cap <= 0 or price_val <= 0 or rem_inv <= 0:
            allowed_inv_vals.append(rem_inv)
            allowed_shares_vals.append(0)
            continue

        max_shares_by_cap = math.floor(per_stock_cap / price_val)
        rem_shares_by_qty = max(0, max_shares_by_cap - int(math.floor(cur_qty)))
        rem_shares_by_budget = math.floor(rem_inv / price_val)
        rem_shares = min(rem_shares_by_qty, rem_shares_by_budget)

        allowed_inv_vals.append(rem_inv)
        allowed_shares_vals.append(rem_shares)

    out["Allowed Investment"] = allowed_inv_vals
    out["Allowed Shares"] = allowed_shares_vals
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


def _hydrate_open_df_with_ltp(open_df: pd.DataFrame, prefix: str) -> pd.DataFrame:
    """Auto-hydrates LTP and Day chg. on every load from cached yfinance data + session overrides."""
    if open_df.empty or "Instrument" not in open_df.columns:
        return open_df

    syms = tuple(
        sorted({normalize_symbol(s) for s in open_df["Instrument"] if normalize_symbol(s)})
    )
    if not syms:
        return open_df

    bust = int(st.session_state.get(f"{prefix}_ltp_cache_bust", 0))
    fetched_map = _fetch_nse_ltp_map_cached(syms, cache_bust=bust)

    session_map = (
        st.session_state.get(f"{prefix}_open_pos_ltp_map")
        or st.session_state.get("open_pos_ltp_map")
        or {}
    )
    norm_session = {
        normalize_symbol(k): float(v)
        for k, v in session_map.items()
        if normalize_symbol(k) and pd.notna(v) and float(v) > 0
    }

    out = open_df.copy()
    norm_syms = out["Instrument"].map(normalize_symbol)

    fetched_ltp = pd.to_numeric(
        norm_syms.map(lambda s: fetched_map.get(s, {}).get("ltp")),
        errors="coerce",
    )
    session_ltp = pd.to_numeric(norm_syms.map(norm_session), errors="coerce")
    existing_ltp = (
        pd.to_numeric(out["LTP"], errors="coerce")
        if "LTP" in out.columns
        else pd.Series(index=out.index, dtype="float64")
    )

    merged_ltp = existing_ltp.where(existing_ltp.notna() & (existing_ltp > 0), fetched_ltp)
    merged_ltp = session_ltp.where(session_ltp.notna() & (session_ltp > 0), merged_ltp)
    out["LTP"] = merged_ltp

    fetched_day = pd.to_numeric(
        norm_syms.map(lambda s: fetched_map.get(s, {}).get("day_chg_pct")),
        errors="coerce",
    )
    if fetched_day.notna().any():
        existing_day = (
            pd.to_numeric(out["Day chg."], errors="coerce")
            if "Day chg." in out.columns
            else pd.Series(0.0, index=out.index)
        )
        out["Day chg."] = fetched_day.where(fetched_day.notna(), existing_day).fillna(0.0).round(2)

    combined_cache = {
        s: float(v["ltp"])
        for s, v in fetched_map.items()
        if isinstance(v, dict) and float(v.get("ltp", 0.0)) > 0
    }
    combined_cache.update(norm_session)
    if combined_cache:
        st.session_state[f"{prefix}_open_pos_ltp_map"] = combined_cache

    return _recalculate_holdings_from_ltp(out)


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
    open_df = _hydrate_open_df_with_ltp(open_df, prefix)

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
        st.session_state[f"{prefix}_ltp_cache_bust"] = int(st.session_state.get(f"{prefix}_ltp_cache_bust", 0)) + 1
        view_df = _recalculate_holdings_from_ltp(view_df)
        if "Instrument" in view_df.columns and "LTP" in view_df.columns:
            ltp_updates = {
                normalize_symbol(sym): float(price)
                for sym, price in zip(view_df["Instrument"], pd.to_numeric(view_df["LTP"], errors="coerce"))
                if normalize_symbol(sym) and pd.notna(price) and price > 0
            }
            if ltp_updates:
                st.session_state[f"{prefix}_open_pos_ltp_map"] = ltp_updates

    view_df = _attach_defined_sl_column(view_df, uni_key=prefix)
    view_df = _attach_sizing_columns(view_df, uni_key=prefix)

    # Circuit flag column based on Day chg. (with optional per-symbol band_pct overrides)
    band_map: dict[str, float] = st.session_state.get(f"{prefix}_circuit_band_map") or {}
    if "Day chg." in view_df.columns:
        syms_for_circuit = (
            view_df["Instrument"].map(normalize_symbol)
            if "Instrument" in view_df.columns
            else pd.Series("", index=view_df.index)
        )
        view_df["Circuit"] = [
            classify_circuit_from_day_chg(chg, band_pct=band_map.get(sym))
            for sym, chg in zip(syms_for_circuit, view_df["Day chg."])
        ]
    else:
        view_df["Circuit"] = "-"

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

    # Capture Allowed Shares from view_df before column filtering removes it
    allowed_shares_by_sym: dict[str, float] = {}
    if "Instrument" in view_df.columns and "Allowed Shares" in view_df.columns:
        shares_num = pd.to_numeric(view_df["Allowed Shares"], errors="coerce").fillna(0.0)
        for sym_raw, sh in zip(view_df["Instrument"], shares_num):
            sym = normalize_symbol(sym_raw)
            if sym:
                allowed_shares_by_sym[sym] = max(allowed_shares_by_sym.get(sym, 0.0), float(sh))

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
            "Circuit",
            "Action",
            "Price Action",
            "EMA Breakdown",
        ]
        display_df = display_df[[c for c in zerodha_core if c in display_df.columns]]
    else:
        badge_cols = ("Circuit", "EMA Breakdown", "Price Action", "Action")
        ordered_cols = [c for c in display_df.columns if c not in badge_cols]
        insert_at = ordered_cols.index("Day chg.") + 1 if "Day chg." in ordered_cols else len(ordered_cols)
        for badge_col in badge_cols:
            if badge_col in display_df.columns:
                ordered_cols.insert(insert_at, badge_col)
        display_df = display_df[ordered_cols]

    yellow_row_positions: set[int] = set()
    if "Instrument" in display_df.columns and allowed_shares_by_sym:
        for pos, sym_raw in enumerate(display_df["Instrument"]):
            sym = normalize_symbol(sym_raw)
            if sym and allowed_shares_by_sym.get(sym, 0.0) > 0:
                yellow_row_positions.add(pos)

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
    total_row_pos = len(styled_source) - 1 if not display_df.empty else -1

    def highlight_rows(row: pd.Series) -> list[str]:
        row_pos = styled_source.index.get_loc(row.name)
        if row_pos == total_row_pos or str(row.get("Instrument", "")) == "Total":
            return ["font-weight: 700; border-top: 2px solid rgba(150,150,150,0.35);"] * len(row)
        if row_pos in yellow_row_positions:
            return ["background-color: rgba(255, 230, 109, 0.45);"] * len(row)
        return [""] * len(row)

    styler = (
        styled_source.style.map(color_pnl_cell, subset=pnl_color_cols)
        .map(style_universe_action_cell, subset=["Action"] if "Action" in styled_source.columns else [])
        .map(style_price_action_cell, subset=["Price Action"] if "Price Action" in styled_source.columns else [])
        .map(style_ema_breakdown_cell, subset=["EMA Breakdown"] if "EMA Breakdown" in styled_source.columns else [])
        .map(style_circuit_cell, subset=["Circuit"] if "Circuit" in styled_source.columns else [])
        .apply(highlight_rows, axis=1)
    )
    st.dataframe(styler, width="stretch", hide_index=True, height=clamp_table_height(len(styled_source)))

    open_syms = (
        open_df["Instrument"].map(normalize_symbol).dropna().unique().tolist()
        if "Instrument" in open_df.columns
        else []
    )
    render_open_positions_action_history([s for s in open_syms if s], allowed_symbols, group_cfg)