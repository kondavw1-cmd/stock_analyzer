from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from src.ui.common import normalize_symbol
from src.ui.sector_momentum.constants import (
    COLUMN_LABELS,
    COMPOSITE_WEIGHTS,
    DEC2_COLS,
    INT_COLS,
)
from src.ui.sector_momentum.data import _dedupe_columns

DEFAULT_ALLOWED_RISK_PCT: float = 0.01


def compute_allocation_pct_from_stocks(num_stocks: int | float) -> float:
    """Computes equal-weight allocation fraction (e.g., 15 stocks -> 1/15) for prefilling UI."""
    try:
        count = int(num_stocks)
    except (TypeError, ValueError):
        return 0.0
    if count <= 0:
        return 0.0
    return 1.0 / float(count)


def compute_position_risk_metrics(
    *,
    tot_cost: float,
    tot_qty: float,
    ltp_sym: float,
    total_capital: float,
    allocation_pct: float,
    allowed_risk_pct: float = DEFAULT_ALLOWED_RISK_PCT,
) -> dict[str, float | int]:
    """Computes per-symbol allocation and stop-loss metrics using persisted risk %."""
    total_capital_f = float(total_capital or 0.0)
    allocation_pct_f = float(allocation_pct or 0.0)
    risk_pct_f = max(
        0.0,
        float(allowed_risk_pct if allowed_risk_pct is not None else DEFAULT_ALLOWED_RISK_PCT),
    )
    tot_cost_f = float(tot_cost or 0.0)
    tot_qty_f = float(tot_qty or 0.0)
    ltp_f = float(ltp_sym or 0.0)

    invested_sym = round(tot_cost_f, 3)
    cur_val_sym = round(tot_qty_f * ltp_f, 3)
    base_allowed = allocation_pct_f * total_capital_f
    allowed_investment = round(base_allowed - invested_sym, 3)
    allowed_shares = int(allowed_investment / ltp_f) if allowed_investment > 0 and ltp_f > 0 else 0
    invested_alloc_pct = round((invested_sym / total_capital_f) * 100, 3) if total_capital_f > 0 else 0.0
    cur_val_alloc_pct = round((cur_val_sym / total_capital_f) * 100, 3) if total_capital_f > 0 else 0.0

    if tot_qty_f <= 0:
        defined_sl = 0.0
    else:
        avg_cost_sym = tot_cost_f / tot_qty_f
        base_risk = total_capital_f * risk_pct_f
        risk_amount = (base_risk / 2.0) if invested_sym < (base_allowed * 0.5) else base_risk
        defined_sl = round(max(0.0, avg_cost_sym - (risk_amount / tot_qty_f)), 3)

    return {
        "Allowed Investment": allowed_investment,
        "Allowed Shares": allowed_shares,
        "Invested Allocation %": invested_alloc_pct,
        "Current Value Allocation %": cur_val_alloc_pct,
        "Defined SL [RISK]": defined_sl,
    }


def _attach_composite_breakdown_cols(df: pd.DataFrame) -> pd.DataFrame:
    """Computes display-only within-group 0-100 component scores matching rank_stocks_in_group_composite."""
    out = df.copy()
    weighted_sum = pd.Series(0.0, index=out.index, dtype=float)
    active_weight = 0.0

    for src_col, (out_col, weight) in COMPOSITE_WEIGHTS.items():
        if src_col not in out.columns:
            continue
        vals = pd.to_numeric(out[src_col], errors="coerce")
        if not vals.notna().any():
            continue
        lo, hi = vals.min(skipna=True), vals.max(skipna=True)
        if pd.isna(lo) or pd.isna(hi) or hi == lo:
            scaled = pd.Series(50.0, index=out.index, dtype=float)
        else:
            scaled = (((vals - lo) / (hi - lo)) * 100.0).fillna(50.0)
        out[out_col] = scaled.round(2)
        weighted_sum += scaled * weight
        active_weight += weight

    if active_weight > 0 and "group_composite_score" not in out.columns:
        out["group_composite_score"] = (weighted_sum / active_weight).round(2)
    return out


def _apply_universe_sizing(
    df: pd.DataFrame,
    total_capital: float,
    allocation_pct: float,
) -> pd.DataFrame:
    if df is None or df.empty:
        return df
    out = df.copy()
    target_inv = float(total_capital) * float(allocation_pct)
    out["Allowed Investment"] = target_inv

    if "LTP" in out.columns:
        ltp = pd.to_numeric(out["LTP"], errors="coerce")
        valid = ltp > 0
        shares = pd.Series(pd.NA, index=out.index, dtype="Float64")
        shares.loc[valid] = (target_inv / ltp.loc[valid]).round(0)
        out["Allowed Shares"] = shares
    return out


def _apply_open_position_allocations(
    df: pd.DataFrame,
    open_journal_df: pd.DataFrame | None,
) -> pd.DataFrame:
    """Subtracts open-position Invested (and shares if available) from Allowed Investment / Allowed Shares."""
    if df is None or df.empty or open_journal_df is None or open_journal_df.empty:
        return df
    if "traded_status" not in df.columns:
        return df

    sym_col = next((c for c in ("Instrument", "Ticker", "Symbol") if c in df.columns), None)
    j_sym_col = next(
        (
            c
            for c in ("Instrument", "Ticker", "Symbol", "TradingSymbol", "tradingsymbol")
            if c in open_journal_df.columns
        ),
        None,
    )
    j_inv_col = next(
        (
            c
            for c in ("Invested", "invested", "Investment", "Invested Amount", "Cost", "Value")
            if c in open_journal_df.columns
        ),
        None,
    )
    if not sym_col or not j_sym_col or not j_inv_col:
        return df

    j_qty_col = next(
        (c for c in ("Qty", "Quantity", "Shares", "Net Qty", "Open Qty", "open_qty") if c in open_journal_df.columns),
        None,
    )

    journal = _dedupe_columns(open_journal_df.copy())
    journal["_sym_key"] = journal[j_sym_col].map(normalize_symbol)
    journal["_inv_num"] = pd.to_numeric(journal[j_inv_col], errors="coerce")
    journal = journal[journal["_sym_key"].notna() & journal["_inv_num"].notna()]
    if journal.empty:
        return df

    inv_map = journal.groupby("_sym_key")["_inv_num"].sum()
    if j_qty_col:
        journal["_qty_num"] = pd.to_numeric(journal[j_qty_col], errors="coerce")
        qty_map = journal.groupby("_sym_key")["_qty_num"].sum()
    else:
        qty_map = pd.Series(dtype=float)

    out = df.copy()
    is_open_pos = out["traded_status"].astype(str).str.strip().str.upper() == "OPEN_POSITION"
    if not is_open_pos.any():
        return out

    sym_keys = out.loc[is_open_pos, sym_col].map(normalize_symbol)
    mapped_inv = sym_keys.map(inv_map)
    valid_inv_mask = mapped_inv.notna()
    if not valid_inv_mask.any():
        return out

    target_idx = out.loc[is_open_pos].index[valid_inv_mask]
    inv_vals = mapped_inv.loc[valid_inv_mask].astype(float)

    if "Allowed Investment" in out.columns:
        base_inv = pd.to_numeric(out.loc[target_idx, "Allowed Investment"], errors="coerce").fillna(0.0)
        rem_inv = (base_inv - inv_vals.values).clip(lower=0.0)
        out.loc[target_idx, "Allowed Investment"] = rem_inv
    else:
        rem_inv = pd.Series(0.0, index=target_idx, dtype=float)

    if "Allowed Shares" in out.columns:
        if not qty_map.empty:
            mapped_qty = sym_keys.map(qty_map).loc[valid_inv_mask]
            qty_vals = pd.to_numeric(mapped_qty, errors="coerce")
            base_shares = pd.to_numeric(out.loc[target_idx, "Allowed Shares"], errors="coerce")
            rem_shares = (base_shares - qty_vals.values).clip(lower=0.0)
            out.loc[target_idx, "Allowed Shares"] = rem_shares.combine_first(base_shares).round(0)
        elif "LTP" in out.columns:
            ltp_vals = pd.to_numeric(out.loc[target_idx, "LTP"], errors="coerce")
            valid_ltp = ltp_vals > 0
            rem_shares = pd.Series(float("nan"), index=target_idx, dtype=float)
            rem_shares.loc[valid_ltp] = (rem_inv.loc[valid_ltp] / ltp_vals.loc[valid_ltp]).round(0)
            base_shares = pd.to_numeric(out.loc[target_idx, "Allowed Shares"], errors="coerce")
            out.loc[target_idx, "Allowed Shares"] = rem_shares.combine_first(base_shares)

    return out


def _format_numeric_precision(df: pd.DataFrame) -> pd.DataFrame:
    """Coerces designated int and 2-decimal columns cleanly for consistent rendering."""
    out = df.copy()
    for col in out.columns:
        if col in INT_COLS:
            num = pd.to_numeric(out[col], errors="coerce")
            out[col] = num.round(0).astype("Int64")
        elif col in DEC2_COLS:
            num = pd.to_numeric(out[col], errors="coerce")
            out[col] = num.round(2)
    return out


def _build_column_config(columns: list[str]) -> dict[str, Any]:
    config: dict[str, Any] = {}
    for col in columns:
        label = COLUMN_LABELS.get(col, col)
        if col == "REMARKS":
            config[col] = st.column_config.TextColumn(
                label,
                help="Edit REMARKS on NOT_TRADED rows; OPEN / CLOSED rows are protected on save.",
                max_chars=250,
            )
        elif col in INT_COLS:
            config[col] = st.column_config.NumberColumn(label, help=col, format="%d")
        elif col in DEC2_COLS:
            config[col] = st.column_config.NumberColumn(label, help=col, format="%.2f")
        elif label != col:
            config[col] = st.column_config.Column(label, help=col)
    return config