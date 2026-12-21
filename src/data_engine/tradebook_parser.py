from __future__ import annotations

import collections
import logging
from collections.abc import Iterable
from datetime import date
from typing import Any

import pandas as pd
import yfinance as yf

from config.settings import ALLOCATION_PCT, DEFAULT_CORPORATE_SPLITS, TOTAL_CAPITAL
from src.trading.charges import calculate_zerodha_charges
from src.utils.common import normalize_symbol, to_yahoo_ticker
from src.utils.helpers import calculate_holding_duration_in_weeks

logger = logging.getLogger(__name__)


def _apply_corporate_splits(
    df: pd.DataFrame,
    symbol_col: str,
    time_col: str,
    corporate_splits: dict[str, Iterable[tuple[str, float]]] | None = None,
) -> pd.DataFrame:
    """Adjusts trade quantities and prices for splits/bonuses prior to ex_date."""
    splits = DEFAULT_CORPORATE_SPLITS if corporate_splits is None else corporate_splits
    if df.empty or not splits:
        return df

    adjusted = df.copy()
    adjusted["quantity"] = pd.to_numeric(adjusted["quantity"], errors="coerce")
    adjusted["price"] = pd.to_numeric(adjusted["price"], errors="coerce")
    trade_dates = pd.to_datetime(adjusted[time_col], errors="coerce").dt.date
    norm_symbols = adjusted[symbol_col].map(normalize_symbol)

    for symbol, events in splits.items():
        target_sym = normalize_symbol(symbol)
        sym_mask = norm_symbols == target_sym
        if not sym_mask.any():
            continue

        for ex_date_str, mult in events:
            if mult is None or mult <= 0 or mult == 1.0:
                continue
            ex_dt = date.fromisoformat(ex_date_str)
            lot_mask = sym_mask & trade_dates.notna() & (trade_dates < ex_dt)
            if lot_mask.any():
                adjusted.loc[lot_mask, "quantity"] = adjusted.loc[lot_mask, "quantity"] * float(mult)
                adjusted.loc[lot_mask, "price"] = adjusted.loc[lot_mask, "price"] / float(mult)

    return adjusted


def _parse_trade_batches(
    csv_filepath: str,
    corporate_splits: dict[str, Iterable[tuple[str, float]]] | None = None,
) -> list[dict[str, Any]]:
    """Parses CSV, applies corporate splits, and runs FIFO lot matching."""
    df = pd.read_csv(csv_filepath)
    df.columns = df.columns.str.strip().str.lower()

    symbol_col = "tradingsymbol" if "tradingsymbol" in df.columns else "symbol"
    type_col = "trade_type" if "trade_type" in df.columns else "buy_sell"
    time_col = "order_execution_time" if "order_execution_time" in df.columns else "trade_date"

    df[time_col] = pd.to_datetime(df[time_col], errors="coerce")
    df["quantity"] = pd.to_numeric(df["quantity"], errors="coerce")
    df["price"] = pd.to_numeric(df["price"], errors="coerce")
    df = df.dropna(subset=["quantity", "price"]).sort_values(by=time_col, kind="mergesort").reset_index(drop=True)

    df = _apply_corporate_splits(df, symbol_col=symbol_col, time_col=time_col, corporate_splits=corporate_splits)

    trade_batches: list[dict[str, Any]] = []
    batch_counter = 0
    open_batches: dict[str, collections.deque[dict[str, Any]]] = collections.defaultdict(collections.deque)

    for _, row in df.iterrows():
        symbol = normalize_symbol(row[symbol_col])
        if not symbol:
            continue
        t_type = str(row[type_col]).strip().lower()
        qty = float(row["quantity"])
        price = float(row["price"])
        if qty <= 0 or price < 0:
            continue
        timestamp = row[time_col]

        if t_type in {"buy", "b", "purchase"}:
            batch = {
                "batch_id": batch_counter,
                "symbol": symbol,
                "entry_time": timestamp,
                "buy_qty": qty,
                "remaining_qty": qty,
                "buy_price": price,
                "sold_qty": 0.0,
                "sell_revenue": 0.0,
                "exit_times": [],
            }
            batch_counter += 1
            trade_batches.append(batch)
            open_batches[symbol].append(batch)
        else:
            sell_qty_remaining = qty
            while sell_qty_remaining > 0 and open_batches[symbol]:
                batch = open_batches[symbol][0]
                matched_qty = min(sell_qty_remaining, batch["remaining_qty"])
                batch["sold_qty"] += matched_qty
                batch["remaining_qty"] -= matched_qty
                batch["sell_revenue"] += matched_qty * price
                batch["exit_times"].append(timestamp)
                sell_qty_remaining -= matched_qty
                if batch["remaining_qty"] == 0:
                    open_batches[symbol].popleft()

    return trade_batches


def _compute_position_risk_metrics(
    tot_qty: float,
    tot_cost: float,
    ltp_sym: float,
    total_capital: float,
    allocation_pct: float,
) -> dict[str, Any]:
    avg_cost_sym = tot_cost / tot_qty
    invested_sym = round(tot_cost, 3)
    cur_val_sym = round(tot_qty * ltp_sym, 3)
    base_allowed = allocation_pct * total_capital
    allowed_investment = round(base_allowed - invested_sym, 3)
    allowed_shares = int(allowed_investment / ltp_sym) if allowed_investment > 0 and ltp_sym > 0 else 0
    invested_alloc_pct = round((invested_sym / total_capital) * 100, 3) if total_capital > 0 else 0.0
    cur_val_alloc_pct = round((cur_val_sym / total_capital) * 100, 3) if total_capital > 0 else 0.0
    allowed_risk_pct = 0.01
    risk_amount = (total_capital * allowed_risk_pct) / 2 if invested_sym < (base_allowed *0.5) else (total_capital * allowed_risk_pct)
    defined_sl = round(avg_cost_sym - (risk_amount / tot_qty), 3)
    return {
        "Allowed Investment": allowed_investment,
        "Allowed Shares": allowed_shares,
        "Invested Allocation %": invested_alloc_pct,
        "Current Value Allocation %": cur_val_alloc_pct,
        "Defined SL [RISK]": defined_sl,
    }


def process_closed_tradebook(
    csv_filepath: str,
    segment: str = "delivery",
    exchange: str = "NSE",
    corporate_splits: dict[str, Iterable[tuple[str, float]]] | None = None,
) -> pd.DataFrame:
    """Returns CLOSED and PARTIAL_CLOSED FIFO batches with regulatory charges."""
    trade_batches = _parse_trade_batches(csv_filepath, corporate_splits=corporate_splits)
    results: list[dict[str, Any]] = []

    for b in trade_batches:
        sold_qty = b["sold_qty"]
        buy_qty = b["buy_qty"]
        if sold_qty <= 0:
            continue

        status = "CLOSED" if sold_qty >= buy_qty else "PARTIAL_CLOSED"
        effective_qty = sold_qty if status == "PARTIAL_CLOSED" else buy_qty
        buy_price = b["buy_price"]
        buy_value = round(effective_qty * buy_price, 3)
        sell_value = round(b["sell_revenue"], 3)
        avg_sell_price = sell_value / effective_qty if effective_qty > 0 else 0.0

        charge_result = calculate_zerodha_charges(
            buy_price=buy_price,
            sell_price=avg_sell_price,
            qty=effective_qty,
            segment=segment,
            exchange=exchange,
        )
        net_pnl = charge_result["net_pnl"]
        net_pnl_pct = round((net_pnl / buy_value) * 100, 3) if buy_value > 0 else 0.0

        entry_time = b["entry_time"]
        exit_time = max(b["exit_times"]) if b["exit_times"] else pd.NaT
        holding_duration = (
            calculate_holding_duration_in_weeks(entry_time, exit_time)
            if pd.notna(exit_time) and pd.notna(entry_time)
            else ""
        )

        results.append(
            {
                "Instrument": b["symbol"],
                "Status": status,
                "Entry Date": entry_time.strftime("%Y-%m-%d") if pd.notna(entry_time) else "",
                "Exit Date": exit_time.strftime("%Y-%m-%d") if pd.notna(exit_time) else "",
                "Holding Duration": holding_duration,
                "Qty": int(round(effective_qty)),
                "Avg. Buy Cost": round(buy_price, 3),
                "Avg. Sell Cost": round(avg_sell_price, 3),
                "Buy Value": buy_value,
                "Sell Value": sell_value,
                "Gross PnL": round(charge_result["gross_pnl"], 3),
                "Total Charges": round(charge_result["total_charges"], 3),
                "Net Pnl": round(net_pnl, 3),
                "Net Pnl Pct": round(net_pnl_pct, 3),
            }
        )

    return pd.DataFrame(results)


def process_open_partial_tradebook(
    csv_filepath: str,
    total_capital: float = TOTAL_CAPITAL,
    allocation_pct: float = ALLOCATION_PCT,
    corporate_splits: dict[str, Iterable[tuple[str, float]]] | None = None,
) -> pd.DataFrame:
    """Returns OPEN and PARTIAL_OPEN FIFO batches enriched with live LTP and risk metrics."""
    trade_batches = _parse_trade_batches(csv_filepath, corporate_splits=corporate_splits)
    symbol_aggregates: dict[str, dict[str, float]] = collections.defaultdict(
        lambda: {"total_qty": 0.0, "total_cost": 0.0}
    )
    symbols_to_fetch: set[str] = set()

    for b in trade_batches:
        remaining_qty = b["remaining_qty"]
        if remaining_qty > 0:
            sym = b["symbol"]
            symbols_to_fetch.add(sym)
            symbol_aggregates[sym]["total_qty"] += remaining_qty
            symbol_aggregates[sym]["total_cost"] += remaining_qty * b["buy_price"]

    if not symbols_to_fetch:
        return pd.DataFrame(
            columns=[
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
                "Invested Allocation %",
                "Current Value Allocation %",
                "Defined SL [RISK]",
            ]
        )

    ticker_map = {s: to_yahoo_ticker(s) for s in symbols_to_fetch}
    tickers_list = sorted({t for t in ticker_map.values() if t})

    try:
        data = yf.download(tickers_list, period="2d", progress=False, group_by="ticker", auto_adjust=True)
    except Exception as exc:
        logger.warning("Failed to fetch live prices for open tradebook: %s", exc)
        data = pd.DataFrame()

    symbol_price_data: dict[str, dict[str, float | None]] = {}
    for symbol in symbols_to_fetch:
        t_symbol = ticker_map[symbol]
        ltp = prev_close = None
        try:
            if data is not None and not data.empty:
                if isinstance(data.columns, pd.MultiIndex):
                    if t_symbol in data.columns.get_level_values(0):
                        hist = data[t_symbol].dropna(subset=["Close"])
                    else:
                        hist = pd.DataFrame()
                elif "Close" in data.columns:
                    hist = data.dropna(subset=["Close"])
                else:
                    hist = pd.DataFrame()

                if not hist.empty:
                    ltp = float(hist["Close"].iloc[-1])
                    prev_close = float(hist["Close"].iloc[-2]) if len(hist) > 1 else ltp
        except Exception as exc:
            logger.debug("Price parse error for %s: %s", symbol, exc)
        symbol_price_data[symbol] = {"ltp": ltp, "prev_close": prev_close}

    symbol_metrics: dict[str, dict[str, Any]] = {}
    for symbol, agg in symbol_aggregates.items():
        tot_qty = agg["total_qty"]
        if tot_qty <= 0:
            continue
        avg_cost_sym = agg["total_cost"] / tot_qty
        ltp_sym = symbol_price_data.get(symbol, {}).get("ltp")
        if ltp_sym is None:
            ltp_sym = avg_cost_sym
        symbol_metrics[symbol] = _compute_position_risk_metrics(
            tot_qty=tot_qty,
            tot_cost=agg["total_cost"],
            ltp_sym=ltp_sym,
            total_capital=total_capital,
            allocation_pct=allocation_pct,
        )

    results: list[dict[str, Any]] = []
    for b in trade_batches:
        remaining_qty = b["remaining_qty"]
        if remaining_qty <= 0:
            continue

        symbol = b["symbol"]
        status = "OPEN" if b["sold_qty"] == 0 else "PARTIAL_OPEN"
        avg_cost = round(b["buy_price"], 3)
        qty = int(round(remaining_qty))

        p_data = symbol_price_data.get(symbol, {})
        ltp = round(p_data["ltp"] if p_data.get("ltp") is not None else avg_cost, 3)
        prev_close = round(p_data["prev_close"] if p_data.get("prev_close") is not None else ltp, 3)

        invested = round(qty * avg_cost, 3)
        cur_val = round(qty * ltp, 3)
        pnl = round(cur_val - invested, 3)
        net_chg_pct = round(((ltp - avg_cost) / avg_cost) * 100, 3) if avg_cost > 0 else 0.0
        day_chg_pct = round(((ltp - prev_close) / prev_close) * 100, 3) if prev_close > 0 else 0.0

        entry_time = b["entry_time"]
        holding_duration = (
            calculate_holding_duration_in_weeks(entry_time, pd.Timestamp.now())
            if pd.notna(entry_time)
            else "Open"
        )
        metrics = symbol_metrics.get(
            symbol,
            {
                "Allowed Investment": 0.0,
                "Allowed Shares": 0,
                "Invested Allocation %": 0.0,
                "Current Value Allocation %": 0.0,
                "Defined SL [RISK]": avg_cost,
            },
        )

        results.append(
            {
                "Instrument": symbol,
                "Status": status,
                "Entry Date": entry_time.strftime("%Y-%m-%d") if pd.notna(entry_time) else "",
                "Holding Duration": holding_duration,
                "Qty.": qty,
                "Avg. cost": avg_cost,
                "LTP": ltp,
                "Invested": invested,
                "Cur. val": cur_val,
                "P&L": pnl,
                "Net chg.": net_chg_pct,
                "Day chg.": day_chg_pct,
                "Allowed Investment": metrics["Allowed Investment"],
                "Allowed Shares": metrics["Allowed Shares"],
                "Invested Allocation %": metrics["Invested Allocation %"],
                "Current Value Allocation %": metrics["Current Value Allocation %"],
                "Defined SL [RISK]": metrics["Defined SL [RISK]"],
            }
        )

    return pd.DataFrame(results)