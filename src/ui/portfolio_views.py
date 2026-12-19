from __future__ import annotations

import numpy as np
import pandas as pd


def build_closed_history_view(df: pd.DataFrame, consolidate: bool = True) -> pd.DataFrame:
    """Prepares closed trades for either consolidated per-Instrument or detailed FIFO lot view."""
    if df is None or df.empty:
        return pd.DataFrame()

    work = df.copy()
    sym_col = next((c for c in ["Instrument", "Symbol"] if c in work.columns), None)
    qty_col = next((c for c in ["Qty.", "Qty", "Quantity"] if c in work.columns), None)
    buy_cost_col = next(
        (c for c in ["Avg. Buy Cost", "Avg. cost", "Buy Price"] if c in work.columns), None
    )
    sell_cost_col = next(
        (c for c in ["Avg. Sell Cost", "Sell Price", "Exit Price"] if c in work.columns), None
    )
    buy_val_col = next(
        (c for c in ["Buy Value", "Invested", "Buy Val"] if c in work.columns), None
    )
    sell_val_col = next(
        (c for c in ["Sell Value", "Exit Value", "Sell Val"] if c in work.columns), None
    )
    gross_pnl_col = next(
        (c for c in ["Gross P&L", "Gross PnL", "Gross Pnl", "P&L"] if c in work.columns), None
    )
    charges_col = next(
        (c for c in ["Charges", "Total Charges", "Taxes & Charges"] if c in work.columns), None
    )
    net_pnl_col = next(
        (c for c in ["Net Pnl", "Net P&L", "Net PnL"] if c in work.columns), None
    )
    pct_col = next(
        (c for c in ["Net Pnl Pct", "Net chg.", "P&L %", "Return %"] if c in work.columns), None
    )

    num_cols = [
        c
        for c in [
            qty_col,
            buy_cost_col,
            sell_cost_col,
            buy_val_col,
            sell_val_col,
            gross_pnl_col,
            charges_col,
            net_pnl_col,
            pct_col,
        ]
        if c and c in work.columns
    ]
    for c in num_cols:
        work[c] = pd.to_numeric(work[c], errors="coerce").fillna(0.0)

    if not consolidate or not sym_col:
        return work

    agg_dict: dict[str, tuple[str, str]] = {}
    if "Status" in work.columns:
        agg_dict["Status"] = ("Status", "last")
    if qty_col:
        agg_dict[qty_col] = (qty_col, "sum")
    if buy_val_col:
        agg_dict[buy_val_col] = (buy_val_col, "sum")
    if sell_val_col:
        agg_dict[sell_val_col] = (sell_val_col, "sum")
    if gross_pnl_col:
        agg_dict[gross_pnl_col] = (gross_pnl_col, "sum")
    if charges_col:
        agg_dict[charges_col] = (charges_col, "sum")
    if net_pnl_col:
        agg_dict[net_pnl_col] = (net_pnl_col, "sum")

    for meta_col in ["Market CAP", "ATH (P-66%)", "ATP (P-75%)"]:
        if meta_col in work.columns:
            agg_dict[meta_col] = (meta_col, "last")

    work["_lots_count"] = 1
    agg_dict["Trades"] = ("_lots_count", "sum")

    grouped = work.groupby(sym_col, as_index=False).agg(**agg_dict)

    if qty_col and buy_val_col and buy_cost_col:
        grouped[buy_cost_col] = np.where(
            grouped[qty_col] > 0, grouped[buy_val_col] / grouped[qty_col], 0.0
        )
    if qty_col and sell_val_col and sell_cost_col:
        grouped[sell_cost_col] = np.where(
            grouped[qty_col] > 0, grouped[sell_val_col] / grouped[qty_col], 0.0
        )
    if buy_val_col and net_pnl_col and pct_col:
        grouped[pct_col] = np.where(
            grouped[buy_val_col] > 0, (grouped[net_pnl_col] / grouped[buy_val_col]) * 100.0, 0.0
        )

    preferred_order = [
        sym_col,
        "Status",
        "Trades",
        qty_col,
        buy_cost_col,
        sell_cost_col,
        buy_val_col,
        sell_val_col,
        gross_pnl_col,
        charges_col,
        net_pnl_col,
        pct_col,
        "Market CAP",
        "ATH (P-66%)",
        "ATP (P-75%)",
    ]
    ordered = [c for c in preferred_order if c and c in grouped.columns]
    remaining = [c for c in grouped.columns if c not in ordered]
    return grouped[ordered + remaining].sort_values(sym_col).reset_index(drop=True)


def build_zerodha_holdings_view(df: pd.DataFrame, consolidate: bool = True) -> pd.DataFrame:
    """Prepares open positions for Zerodha consolidated or FIFO lot-level display."""
    if df is None or df.empty:
        return pd.DataFrame()

    work = df.copy()
    sym_col = next((c for c in ["Instrument", "Symbol"] if c in work.columns), None)
    qty_col = next((c for c in ["Qty.", "Qty", "Quantity"] if c in work.columns), None)
    avg_col = next((c for c in ["Avg. cost", "Avg. Buy Cost", "Buy Price"] if c in work.columns), None)
    ltp_col = next((c for c in ["LTP", "Last Price", "Close"] if c in work.columns), None)
    inv_col = next((c for c in ["Invested", "Buy Value"] if c in work.columns), None)
    cur_col = next((c for c in ["Cur. val", "Current Value"] if c in work.columns), None)
    pnl_col = next((c for c in ["P&L", "Unrealized P&L", "PnL"] if c in work.columns), None)
    net_col = next((c for c in ["Net chg.", "Net Chg %", "P&L %"] if c in work.columns), None)
    day_col = next((c for c in ["Day chg.", "Day Chg %"] if c in work.columns), None)

    if sym_col and sym_col != "Instrument":
        work["Instrument"] = work[sym_col]
    if qty_col and qty_col != "Qty.":
        work["Qty."] = pd.to_numeric(work[qty_col], errors="coerce").fillna(0.0)
    if avg_col and avg_col != "Avg. cost":
        work["Avg. cost"] = pd.to_numeric(work[avg_col], errors="coerce").fillna(0.0)
    if ltp_col and ltp_col != "LTP":
        work["LTP"] = pd.to_numeric(work[ltp_col], errors="coerce").fillna(0.0)
    if inv_col and inv_col != "Invested":
        work["Invested"] = pd.to_numeric(work[inv_col], errors="coerce").fillna(0.0)
    if cur_col and cur_col != "Cur. val":
        work["Cur. val"] = pd.to_numeric(work[cur_col], errors="coerce").fillna(0.0)
    if pnl_col and pnl_col != "P&L":
        work["P&L"] = pd.to_numeric(work[pnl_col], errors="coerce").fillna(0.0)

    for col in ("Qty.", "Avg. cost", "LTP", "Invested", "Cur. val", "P&L", "Net chg.", "Day chg.", "Allowed Shares", "Allowed Investment", "Defined SL [RISK]"):
        if col in work.columns:
            work[col] = pd.to_numeric(work[col], errors="coerce")

    if "Invested" in work.columns and "Qty." in work.columns and "Avg. cost" in work.columns:
        missing_inv = work["Invested"].isna()
        work.loc[missing_inv, "Invested"] = work.loc[missing_inv, "Qty."] * work.loc[missing_inv, "Avg. cost"]

    if "Cur. val" in work.columns and "Qty." in work.columns and "LTP" in work.columns:
        missing_cur = work["Cur. val"].isna()
        work.loc[missing_cur, "Cur. val"] = work.loc[missing_cur, "Qty."] * work.loc[missing_cur, "LTP"]

    if "P&L" in work.columns and "Cur. val" in work.columns and "Invested" in work.columns:
        missing_pnl = work["P&L"].isna()
        work.loc[missing_pnl, "P&L"] = work.loc[missing_pnl, "Cur. val"] - work.loc[missing_pnl, "Invested"]

    if "Net chg." not in work.columns:
        work["Net chg."] = np.nan
    if "Invested" in work.columns and "P&L" in work.columns:
        missing_net = work["Net chg."].isna()
        work.loc[missing_net, "Net chg."] = np.where(
            work.loc[missing_net, "Invested"] > 0,
            (work.loc[missing_net, "P&L"] / work.loc[missing_net, "Invested"]) * 100.0,
            0.0,
        )

    if "Day chg." not in work.columns:
        work["Day chg."] = 0.0
    else:
        work["Day chg."] = work["Day chg."].fillna(0.0)

    if not consolidate or "Instrument" not in work.columns:
        return work.reset_index(drop=True)

    agg_spec: dict[str, tuple[str, str]] = {}
    for col in ("Status", "Entry Date", "Holding Duration"):
        if col in work.columns:
            agg_spec[col] = (col, "last")
    for col in ("Qty.", "Invested", "Cur. val", "P&L", "Allowed Shares", "Allowed Investment"):
        if col in work.columns:
            agg_spec[col] = (col, "sum")
    for col in ("LTP", "Defined SL [RISK]"):
        if col in work.columns:
            agg_spec[col] = (col, "last")

    work["_day_weighted"] = work["Cur. val"].fillna(0.0) * work["Day chg."].fillna(0.0)
    agg_spec["_day_weighted"] = ("_day_weighted", "sum")

    grouped = work.groupby("Instrument", as_index=False).agg(**agg_spec)
    grouped["Avg. cost"] = np.where(
        grouped["Qty."] > 0,
        grouped["Invested"].fillna(0.0) / grouped["Qty."],
        0.0,
    )
    grouped["Net chg."] = np.where(
        grouped["Invested"].fillna(0.0) > 0,
        (grouped["P&L"].fillna(0.0) / grouped["Invested"].fillna(0.0)) * 100.0,
        0.0,
    )
    grouped["Day chg."] = np.where(
        grouped["Cur. val"].fillna(0.0) > 0,
        grouped["_day_weighted"] / grouped["Cur. val"].fillna(0.0),
        0.0,
    )
    grouped = grouped.drop(columns=["_day_weighted"], errors="ignore")
    return grouped.sort_values("Instrument").reset_index(drop=True)