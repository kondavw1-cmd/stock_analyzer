from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st
import yfinance as yf

from src.ui.allocation_config import DEFAULT_ALLOWED_RISK_PCT, get_universe_sizing_config
from src.ui.common import normalize_symbol
from src.ui.sector_momentum.sizing import compute_position_risk_metrics

IST = ZoneInfo("Asia/Kolkata")


def _find_col(df: pd.DataFrame, candidates: tuple[str, ...]) -> str | None:
    for c in candidates:
        if c in df.columns:
            return c
    lower_map = {str(c).strip().lower(): c for c in df.columns}
    for c in candidates:
        hit = lower_map.get(c.strip().lower())
        if hit is not None:
            return hit
    return None


def to_nse_ticker(symbol: str) -> str:
    clean = normalize_symbol(symbol) or str(symbol or "").strip().upper()
    clean = clean.replace(".NS", "").replace(".BO", "")
    return f"{clean}.NS" if clean else ""


@st.cache_data(ttl=60 * 60 * 12, show_spinner=False)
def fetch_yfinance_ltp_map(symbols: tuple[str, ...], day_key: str) -> dict[str, float]:
    """Fetches latest LTPs from yfinance for NSE symbols, cached per refresh key."""
    _ = day_key
    tickers = [t for t in (to_nse_ticker(s) for s in symbols) if t]
    if not tickers:
        return {}

    ltp_by_sym: dict[str, float] = {}
    unique_tickers = sorted(set(tickers))

    try:
        data = yf.download(
            tickers=unique_tickers,
            period="5d",
            interval="1d",
            group_by="ticker",
            auto_adjust=False,
            progress=False,
            threads=True,
        )
    except Exception:
        data = None

    if data is not None and not data.empty:
        for ticker in unique_tickers:
            sym = ticker.removesuffix(".NS")
            try:
                if isinstance(data.columns, pd.MultiIndex):
                    if ticker in data.columns.get_level_values(0):
                        closes = data[ticker]["Close"].dropna()
                    else:
                        closes = pd.Series(dtype=float)
                else:
                    closes = data["Close"].dropna() if "Close" in data.columns else pd.Series(dtype=float)
                if not closes.empty:
                    ltp_by_sym[sym] = float(closes.iloc[-1])
            except Exception:
                continue

    # Fallback for any symbols missing from batch download
    for ticker in unique_tickers:
        sym = ticker.removesuffix(".NS")
        if sym in ltp_by_sym:
            continue
        try:
            fi = yf.Ticker(ticker).fast_info
            price = fi.get("lastPrice") or fi.get("regularMarketPrice")
            if price and float(price) > 0:
                ltp_by_sym[sym] = float(price)
        except Exception:
            continue

    return ltp_by_sym


def apply_daily_ltp_to_positions(
    df: pd.DataFrame,
    *,
    uni_key: str,
    force_refresh: bool = False,
) -> tuple[pd.DataFrame, str]:
    """Updates Open Positions with yfinance LTP and recalculates P&L + Defined SL."""
    if df is None or df.empty:
        return df, "No open positions"

    sym_col = _find_col(df, ("Instrument", "Ticker", "Symbol", "TradingSymbol"))
    qty_col = _find_col(df, ("Qty.", "Qty", "Quantity", "Open Qty", "Net Qty"))
    cost_col = _find_col(df, ("Invested", "Total Cost", "Cost", "Value"))
    if not sym_col or not qty_col or not cost_col:
        return df, "Missing required columns for LTP update"

    now_ist = datetime.now(IST)
    today_ist = now_ist.strftime("%Y-%m-%d")
    cache_stamp = f"{today_ist}:{now_ist.strftime('%H%M%S')}" if force_refresh else today_ist

    symbols = tuple(
        sorted({normalize_symbol(s) for s in df[sym_col].dropna() if normalize_symbol(s)})
    )
    ltp_map = fetch_yfinance_ltp_map(symbols, cache_stamp)
    if not ltp_map:
        return df, f"yfinance returned no prices ({today_ist})"

    sizing_cfg = get_universe_sizing_config(uni_key)
    total_capital = float(sizing_cfg["total_capital"])
    allocation_pct = float(sizing_cfg["allocation_pct"])
    allowed_risk_pct = float(sizing_cfg.get("allowed_risk_pct", DEFAULT_ALLOWED_RISK_PCT))

    sym_tot_cost = (
        df.assign(
            _sym=df[sym_col].map(normalize_symbol),
            _cost=pd.to_numeric(df[cost_col], errors="coerce").fillna(0.0),
        )
        .groupby("_sym")["_cost"]
        .sum()
    )
    sym_tot_qty = (
        df.assign(
            _sym=df[sym_col].map(normalize_symbol),
            _qty=pd.to_numeric(df[qty_col], errors="coerce").fillna(0.0),
        )
        .groupby("_sym")["_qty"]
        .sum()
    )
    is_consolidated = df[sym_col].map(normalize_symbol).nunique() == len(df)

    out = df.copy()
    ltp_col = _find_col(out, ("LTP", "ltp")) or "LTP"
    if ltp_col not in out.columns:
        out[ltp_col] = pd.NA

    val_col = _find_col(out, ("Cur. val", "Current Value"))
    pnl_col = _find_col(out, ("P&L", "Unrealized P&L"))
    net_chg_col = _find_col(out, ("Net chg.", "P&L %"))
    sl_col = _find_col(out, ("Defined SL [RISK]",))
    val_alloc_col = _find_col(out, ("Current Value Allocation %",))

    updated_count = 0
    for idx, row in out.iterrows():
        sym = normalize_symbol(row[sym_col])
        if not sym or sym not in ltp_map:
            continue

        ltp_val = float(ltp_map[sym])
        qty_val = float(pd.to_numeric(row[qty_col], errors="coerce") or 0.0)
        cost_val = float(pd.to_numeric(row[cost_col], errors="coerce") or 0.0)

        out.at[idx, ltp_col] = round(ltp_val, 2)
        updated_count += 1

        if qty_val > 0:
            cur_val = round(qty_val * ltp_val, 2)
            pnl = round(cur_val - cost_val, 2)
            pnl_pct = round((pnl / cost_val) * 100.0, 2) if cost_val > 0 else 0.0

            if val_col:
                out.at[idx, val_col] = cur_val
            if pnl_col:
                out.at[idx, pnl_col] = pnl
            if net_chg_col:
                out.at[idx, net_chg_col] = pnl_pct

            sl_cost = float(sym_tot_cost.get(sym, cost_val)) if not is_consolidated else cost_val
            sl_qty = float(sym_tot_qty.get(sym, qty_val)) if not is_consolidated else qty_val
            metrics = compute_position_risk_metrics(
                tot_cost=sl_cost,
                tot_qty=sl_qty,
                ltp_sym=ltp_val,
                total_capital=total_capital,
                allocation_pct=allocation_pct,
                allowed_risk_pct=allowed_risk_pct,
            )
            if sl_col:
                out.at[idx, sl_col] = metrics["Defined SL [RISK]"]
            if val_alloc_col:
                out.at[idx, val_alloc_col] = metrics["Current Value Allocation %"]

    stamp_text = now_ist.strftime("%Y-%m-%d %H:%M IST")
    return out, f"Updated {updated_count}/{len(symbols)} symbols via yfinance ({stamp_text}) • Day: {today_ist}"


def render_open_positions_ltp_bar(
    df: pd.DataFrame,
    *,
    uni_key: str,
    key_prefix: str = "open_pos",
) -> tuple[pd.DataFrame, str | None]:
    """Renders manual LTP refresh controls inside Open Positions (no auto-fetch on rerun)."""
    payload_key = f"{key_prefix}_ltp_payload_{uni_key}"
    status_key = f"{key_prefix}_ltp_status_{uni_key}"

    c1, c2 = st.columns([1.3, 3.7])
    with c1:
        force_clicked = st.button(
            "📈 Refresh Daily LTP",
            key=f"{key_prefix}_refresh_ltp_{uni_key}",
            width="stretch",
        )

    if force_clicked:
        fetch_yfinance_ltp_map.clear()
        updated_df, msg = apply_daily_ltp_to_positions(df, uni_key=uni_key, force_refresh=True)
        sym_col = _find_col(updated_df, ("Instrument", "Ticker", "Symbol", "TradingSymbol"))
        ltp_col = _find_col(updated_df, ("LTP", "ltp"))
        ltp_map: dict[str, float] = {}
        if sym_col and ltp_col and not updated_df.empty:
            for _, row in updated_df.iterrows():
                sym = normalize_symbol(row[sym_col])
                val = pd.to_numeric(row[ltp_col], errors="coerce")
                if sym and pd.notna(val) and float(val) > 0:
                    ltp_map[sym] = float(val)
        st.session_state[payload_key] = ltp_map
        st.session_state[status_key] = msg
        with c2:
            st.caption(msg)
        return updated_df, msg

    cached_map = st.session_state.get(payload_key)
    status_msg = st.session_state.get(status_key)
    if isinstance(cached_map, dict) and cached_map and not df.empty:
        sym_col = _find_col(df, ("Instrument", "Ticker", "Symbol", "TradingSymbol"))
        qty_col = _find_col(df, ("Qty.", "Qty", "Quantity", "Open Qty", "Net Qty"))
        cost_col = _find_col(df, ("Invested", "Total Cost", "Cost", "Value"))
        if sym_col and qty_col and cost_col:
            sizing_cfg = get_universe_sizing_config(uni_key)
            total_capital = float(sizing_cfg["total_capital"])
            allocation_pct = float(sizing_cfg["allocation_pct"])
            allowed_risk_pct = float(sizing_cfg.get("allowed_risk_pct", DEFAULT_ALLOWED_RISK_PCT))

            sym_tot_cost = (
                df.assign(
                    _sym=df[sym_col].map(normalize_symbol),
                    _cost=pd.to_numeric(df[cost_col], errors="coerce").fillna(0.0),
                )
                .groupby("_sym")["_cost"]
                .sum()
            )
            sym_tot_qty = (
                df.assign(
                    _sym=df[sym_col].map(normalize_symbol),
                    _qty=pd.to_numeric(df[qty_col], errors="coerce").fillna(0.0),
                )
                .groupby("_sym")["_qty"]
                .sum()
            )
            is_consolidated = df[sym_col].map(normalize_symbol).nunique() == len(df)

            out = df.copy()
            ltp_col = _find_col(out, ("LTP", "ltp")) or "LTP"
            if ltp_col not in out.columns:
                out[ltp_col] = pd.NA
            val_col = _find_col(out, ("Cur. val", "Current Value"))
            pnl_col = _find_col(out, ("P&L", "Unrealized P&L"))
            net_chg_col = _find_col(out, ("Net chg.", "P&L %"))
            sl_col = _find_col(out, ("Defined SL [RISK]",))
            val_alloc_col = _find_col(out, ("Current Value Allocation %",))

            for idx, row in out.iterrows():
                sym = normalize_symbol(row[sym_col])
                if not sym or sym not in cached_map:
                    continue
                ltp_val = float(cached_map[sym])
                qty_val = float(pd.to_numeric(row[qty_col], errors="coerce") or 0.0)
                cost_val = float(pd.to_numeric(row[cost_col], errors="coerce") or 0.0)
                out.at[idx, ltp_col] = round(ltp_val, 2)
                if qty_val > 0:
                    cur_val = round(qty_val * ltp_val, 2)
                    pnl = round(cur_val - cost_val, 2)
                    pnl_pct = round((pnl / cost_val) * 100.0, 2) if cost_val > 0 else 0.0
                    if val_col:
                        out.at[idx, val_col] = cur_val
                    if pnl_col:
                        out.at[idx, pnl_col] = pnl
                    if net_chg_col:
                        out.at[idx, net_chg_col] = pnl_pct

                    sl_cost = float(sym_tot_cost.get(sym, cost_val)) if not is_consolidated else cost_val
                    sl_qty = float(sym_tot_qty.get(sym, qty_val)) if not is_consolidated else qty_val
                    metrics = compute_position_risk_metrics(
                        tot_cost=sl_cost,
                        tot_qty=sl_qty,
                        ltp_sym=ltp_val,
                        total_capital=total_capital,
                        allocation_pct=allocation_pct,
                        allowed_risk_pct=allowed_risk_pct,
                    )
                    if sl_col:
                        out.at[idx, sl_col] = metrics["Defined SL [RISK]"]
                    if val_alloc_col:
                        out.at[idx, val_alloc_col] = metrics["Current Value Allocation %"]

            with c2:
                st.caption(status_msg or "Using refreshed LTP")
            return out, status_msg

    with c2:
        st.caption(status_msg or "Using stored/snapshot LTP — click Refresh Daily LTP to fetch from yfinance")
    return df, None