from __future__ import annotations

import pandas as pd

from src.ui.common import find_first_col, safe_divide_series


def build_zerodha_holdings_view(df: pd.DataFrame, consolidate: bool = True) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()

    work = df.copy()
    num_cols = [
        "Qty.",
        "Avg. cost",
        "LTP",
        "Invested",
        "Cur. val",
        "P&L",
        "Net chg.",
        "Day chg.",
        "Allowed Investment",
        "Allowed Shares",
        "Defined SL [RISK]",
    ]
    for c in num_cols:
        if c in work.columns:
            work[c] = pd.to_numeric(work[c], errors="coerce").fillna(0.0)

    if consolidate and "Instrument" in work.columns:
        agg_dict: dict[str, tuple[str, str]] = {
            "Qty.": ("Qty.", "sum"),
            "LTP": ("LTP", "last"),
            "Invested": ("Invested", "sum"),
            "Cur. val": ("Cur. val", "sum"),
            "P&L": ("P&L", "sum"),
            "Day chg.": ("Day chg.", "last"),
        }
        extra_cols = [
            c for c in ["Allowed Investment", "Allowed Shares", "Defined SL [RISK]"] if c in work.columns
        ]
        for extra in extra_cols:
            agg_dict[extra] = (extra, "last")

        grouped = work.groupby("Instrument", as_index=False).agg(**agg_dict)
        grouped["Avg. cost"] = safe_divide_series(grouped["Invested"], grouped["Qty."])
        grouped["Net chg."] = safe_divide_series(grouped["P&L"], grouped["Invested"], scale=100.0)

        base_cols = [
            "Instrument",
            "Qty.",
            "Avg. cost",
            "LTP",
            "Invested",
            "Cur. val",
            "P&L",
            "Net chg.",
            "Day chg.",
        ]
        return grouped[base_cols + extra_cols].sort_values("Instrument").reset_index(drop=True)

    preferred_order = [
        "Instrument",
        "Status",
        "Entry Date",
        "Holding Duration",
        "Qty.",
        "Avg. cost",
        "LTP",
        "Invested",
        "Cur. val",
        "P&L",
        "Net chg.",
        "Day chg.",
        "Allowed Investment",
        "Allowed Shares",
        "Defined SL [RISK]",
    ]
    ordered = [c for c in preferred_order if c in work.columns]
    remaining = [c for c in work.columns if c not in ordered]
    return work[ordered + remaining].copy()


def build_closed_history_view(df: pd.DataFrame, consolidate: bool = True) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()

    work = df.copy()
    sym_col = find_first_col(work, ("Instrument", "Symbol"))
    qty_col = find_first_col(work, ("Qty.", "Qty", "Quantity"))
    buy_cost_col = find_first_col(work, ("Avg. Buy Cost", "Avg. cost", "Buy Price"))
    sell_cost_col = find_first_col(work, ("Avg. Sell Cost", "Sell Price", "Exit Price"))
    buy_val_col = find_first_col(work, ("Buy Value", "Invested", "Buy Val"))
    sell_val_col = find_first_col(work, ("Sell Value", "Exit Value", "Sell Val"))
    gross_pnl_col = find_first_col(work, ("Gross P&L", "Gross PnL", "Gross Pnl", "P&L"))
    charges_col = find_first_col(work, ("Charges", "Total Charges", "Taxes & Charges"))
    net_pnl_col = find_first_col(work, ("Net Pnl", "Net P&L", "Net PnL"))
    pct_col = find_first_col(work, ("Net Pnl Pct", "Net chg.", "P&L %", "Return %"))

    num_cols = [
        c
        for c in (
            qty_col,
            buy_cost_col,
            sell_cost_col,
            buy_val_col,
            sell_val_col,
            gross_pnl_col,
            charges_col,
            net_pnl_col,
            pct_col,
        )
        if c
    ]
    for c in num_cols:
        work[c] = pd.to_numeric(work[c], errors="coerce").fillna(0.0)

    if not consolidate or not sym_col:
        return work

    agg_dict: dict[str, tuple[str, str]] = {}
    if "Status" in work.columns:
        agg_dict["Status"] = ("Status", "last")
    for col in (qty_col, buy_val_col, sell_val_col, gross_pnl_col, charges_col, net_pnl_col):
        if col:
            agg_dict[col] = (col, "sum")
    for meta_col in ("Market CAP AMT", "Market CAP", "ATH (P-66%)", "ATP (P-75%)"):
        if meta_col in work.columns:
            agg_dict[meta_col] = (meta_col, "last")

    counts = work.groupby(sym_col).size().rename("Trades")
    grouped = work.groupby(sym_col, as_index=False).agg(**agg_dict).merge(counts, on=sym_col, how="left")

    if qty_col and buy_val_col and buy_cost_col:
        grouped[buy_cost_col] = safe_divide_series(grouped[buy_val_col], grouped[qty_col])
    if qty_col and sell_val_col and sell_cost_col:
        grouped[sell_cost_col] = safe_divide_series(grouped[sell_val_col], grouped[qty_col])
    if buy_val_col and net_pnl_col and pct_col:
        grouped[pct_col] = safe_divide_series(grouped[net_pnl_col], grouped[buy_val_col], scale=100.0)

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
        "Market CAP AMT",
        "Market CAP",
        "ATH (P-66%)",
        "ATP (P-75%)",
    ]
    ordered = [c for c in preferred_order if c and c in grouped.columns]
    remaining = [c for c in grouped.columns if c not in ordered]
    return grouped[ordered + remaining].sort_values(sym_col).reset_index(drop=True)