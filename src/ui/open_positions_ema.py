from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st
import yfinance as yf

from src.monitors.market_adapter import compute_emas
from src.monitors.sources import OpenPosition
from src.ui.common import normalize_symbol

IST = ZoneInfo("Asia/Kolkata")


def evaluate_ema_breakdowns(
    tf_label: str,
    positions: dict[str, OpenPosition],
    candles_by_ticker: dict[str, pd.DataFrame | None],
    min_bars: int = 26,
    ltp_by_ticker: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    _ = tf_label
    alerts: list[dict[str, Any]] = []
    ltp_map = ltp_by_ticker or {}

    for ticker in positions:
        candles = candles_by_ticker.get(ticker)
        if candles is None or len(candles) < min_bars or "Close" not in candles:
            continue
        close_s = pd.to_numeric(candles["Close"], errors="coerce").dropna()
        if len(close_s) < min_bars:
            continue

        ltp_override = ltp_map.get(ticker)
        if ltp_override is not None and ltp_override > 0:
            series_for_ema = pd.concat(
                [close_s, pd.Series([float(ltp_override)], index=[close_s.index[-1] + pd.Timedelta(seconds=1) if isinstance(close_s.index, pd.DatetimeIndex) else close_s.index[-1] + 1])],
            )
            eval_df = pd.DataFrame({"Close": series_for_ema})
            emas = compute_emas(eval_df, spans=(5, 13, 26))
            ref_val = float(ltp_override)
        else:
            emas = compute_emas(candles, spans=(5, 13, 26))
            ref_val = float(close_s.iloc[-1])

        breached = [str(span) for span in (5, 13, 26) if ref_val < emas[span]]
        if breached:
            alerts.append(
                {
                    "Ticker": ticker[:12],
                    "Close": f"{ref_val:.1f}",
                    "EMA": "/".join(breached),
                }
            )
    return alerts


@st.cache_data(ttl=60 * 60 * 12, show_spinner=False)
def fetch_daily_ema_candles(symbols: tuple[str, ...], day_key: str) -> dict[str, pd.DataFrame]:
    """Fetches ~3 months of daily NSE candles via yfinance for 5/13/26 EMA checks."""
    _ = day_key
    clean_syms = [normalize_symbol(s) for s in symbols if normalize_symbol(s)]
    if not clean_syms:
        return {}

    tickers = sorted({f"{s.removesuffix('.NS').removesuffix('.BO')}.NS" for s in clean_syms})
    try:
        data = yf.download(
            tickers=tickers,
            period="3mo",
            interval="1d",
            group_by="ticker",
            auto_adjust=False,
            progress=False,
            threads=True,
        )
    except Exception:
        return {}

    if data is None or data.empty:
        return {}

    candles_by_sym: dict[str, pd.DataFrame] = {}
    is_multi = isinstance(data.columns, pd.MultiIndex)
    for ticker in tickers:
        sym = ticker.removesuffix(".NS")
        try:
            df_t = data[ticker].dropna(how="all") if is_multi else data.dropna(how="all")
            if df_t is not None and not df_t.empty and "Close" in df_t.columns:
                candles_by_sym[sym] = df_t.copy()
        except Exception:
            continue
    return candles_by_sym


def build_ema_breakdown_map(
    symbols: list[str],
    candles_by_ticker: dict[str, pd.DataFrame | None] | None,
    *,
    tf_label: str = "1d",
    min_bars: int = 26,
    ltp_by_symbol: dict[str, float] | None = None,
) -> dict[str, str]:
    """Maps normalized symbol -> 'Below 5/13/26' or 'Above 5/13/26' using LTP when provided."""
    _ = tf_label
    if not candles_by_ticker:
        return {}

    norm_candles: dict[str, pd.DataFrame | None] = {}
    for raw_key, df in candles_by_ticker.items():
        sym = normalize_symbol(str(raw_key).removesuffix(".NS").removesuffix(".BO"))
        if sym:
            norm_candles[sym] = df

    norm_ltp: dict[str, float] = {}
    if ltp_by_symbol:
        for raw_sym, val in ltp_by_symbol.items():
            sym = normalize_symbol(str(raw_sym).removesuffix(".NS").removesuffix(".BO"))
            if sym and val is not None and float(val) > 0:
                norm_ltp[sym] = float(val)

    result: dict[str, str] = {}
    for raw_sym in symbols:
        sym = normalize_symbol(raw_sym)
        if not sym or sym not in norm_candles:
            continue
        candles = norm_candles[sym]
        if candles is None or len(candles) < min_bars or "Close" not in candles:
            continue
        close_s = pd.to_numeric(candles["Close"], errors="coerce").dropna()
        if len(close_s) < min_bars:
            continue

        ltp_val = norm_ltp.get(sym)
        if ltp_val is not None:
            next_idx = (
                close_s.index[-1] + pd.Timedelta(seconds=1)
                if isinstance(close_s.index, pd.DatetimeIndex)
                else close_s.index[-1] + 1
            )
            series_for_ema = pd.concat([close_s, pd.Series([ltp_val], index=[next_idx])])
            emas = compute_emas(pd.DataFrame({"Close": series_for_ema}), spans=(5, 13, 26))
            ref_val = ltp_val
        else:
            emas = compute_emas(candles, spans=(5, 13, 26))
            ref_val = float(close_s.iloc[-1])

        breached = [str(span) for span in (5, 13, 26) if ref_val < emas[span]]
        result[sym] = f"Below {'/'.join(breached)}" if breached else "Above 5/13/26"

    return result


def attach_ema_breakdown_column(
    df: pd.DataFrame,
    candles_by_ticker: dict[str, pd.DataFrame | None] | None = None,
    *,
    col_name: str = "EMA Breakdown",
    tf_label: str = "1d",
    min_bars: int = 26,
    fetch_if_missing: bool = True,
    ltp_by_symbol: dict[str, float] | None = None,
) -> pd.DataFrame:
    if df.empty or "Instrument" not in df.columns:
        return df

    out = df.copy()
    syms = tuple(sorted({normalize_symbol(s) for s in out["Instrument"].dropna() if normalize_symbol(s)}))
    resolved_candles = candles_by_ticker

    if not resolved_candles and fetch_if_missing and syms:
        today_ist = datetime.now(IST).strftime("%Y-%m-%d")
        resolved_candles = fetch_daily_ema_candles(syms, today_ist)

    derived_ltp = ltp_by_symbol
    if derived_ltp is None and "LTP" in out.columns:
        derived_ltp = {}
        for _, row in out.iterrows():
            sym = normalize_symbol(row["Instrument"])
            val = pd.to_numeric(row["LTP"], errors="coerce")
            if sym and pd.notna(val) and float(val) > 0:
                derived_ltp[sym] = float(val)

    ema_map = build_ema_breakdown_map(
        list(syms),
        resolved_candles,
        tf_label=tf_label,
        min_bars=min_bars,
        ltp_by_symbol=derived_ltp,
    )
    out[col_name] = out["Instrument"].map(
        lambda s: ema_map.get(normalize_symbol(s), "-") if normalize_symbol(s) else "-"
    )
    return out