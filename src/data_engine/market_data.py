from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from typing import Any

import numpy as np
import pandas as pd
import yfinance as yf
from tqdm import tqdm

from config.settings import (
    BENCHMARK_TICKER,
    CHUNK_SIZE,
    DEFAULT_SECTOR_INDEX,
    DEFAULT_UNIVERSE,
    NORMALIZED_SECTOR_INDEX_LOOKUP,
    UNIVERSE_1000_EX_750,
    UNIVERSE_750,
    get_universe_config,
    normalize_universe,
)
from src.analytics.pipeline_hierarchy import (
    HIERARCHY_DEFAULTS,
    normalize_hierarchy_label,
    normalize_instrument,
)
from src.utils.common import to_yahoo_ticker
from src.utils.helpers import get_market_cap_tier_inr, parse_upcoming_event, market_cap_inr_to_crores

logger = logging.getLogger(__name__)

INR_CRORE_DIVISOR = 1e7


def _normalize_sector_key(sector: str | None) -> str:
    """Normalizes sector names across spaces, underscores, commas, and case."""
    if not sector:
        return ""
    cleaned = str(sector).strip().lower().replace(",", " ")
    return re.sub(r"\s+", " ", cleaned)


def get_yfinance_sector_index(
    sector: str | None,
    fallback: str = DEFAULT_SECTOR_INDEX,
) -> str:
    """Resolves a sector label to a yfinance index ticker."""
    if not sector:
        return fallback

    raw_str = str(sector).strip()
    if raw_str in NORMALIZED_SECTOR_INDEX_LOOKUP:
        return NORMALIZED_SECTOR_INDEX_LOOKUP[raw_str]

    upper_underscored = raw_str.upper().replace(" ", "_")
    if upper_underscored in NORMALIZED_SECTOR_INDEX_LOOKUP:
        return NORMALIZED_SECTOR_INDEX_LOOKUP[upper_underscored]

    norm_key = _normalize_sector_key(raw_str)
    if norm_key in NORMALIZED_SECTOR_INDEX_LOOKUP:
        return NORMALIZED_SECTOR_INDEX_LOOKUP[norm_key]

    for key, ticker in NORMALIZED_SECTOR_INDEX_LOOKUP.items():
        if _normalize_sector_key(key) == norm_key:
            return ticker

    return fallback


def get_required_sector_indices(
    df: pd.DataFrame,
    sector_col: str = "Sector",
    fallback: str = DEFAULT_SECTOR_INDEX,
) -> dict[str, str]:
    """Maps each unique sector in `df` to its required yfinance index symbol."""
    if df is None or df.empty or sector_col not in df.columns:
        return {}

    unique_sectors = (
        df[sector_col]
        .dropna()
        .astype(str)
        .map(str.strip)
        .loc[lambda s: s != ""]
        .unique()
    )
    return {sec: get_yfinance_sector_index(sec, fallback=fallback) for sec in unique_sectors}


def download_sector_index_history(
    index_symbols: Iterable[str],
    period: str = "1y",
    interval: str = "1d",
) -> dict[str, pd.DataFrame]:
    """Downloads historical price data for each unique yfinance index ticker."""
    symbols = sorted({s.strip() for s in index_symbols if s and s.strip()})
    history: dict[str, pd.DataFrame] = {}

    for sym in symbols:
        try:
            hist = yf.Ticker(sym).history(period=period, interval=interval)
            if hist is not None and not hist.empty:
                history[sym] = hist
            else:
                logger.warning("No yfinance history returned for index '%s'", sym)
        except Exception as exc:
            logger.warning("Failed to download yfinance history for '%s': %s", sym, exc)

    return history


def build_universe_tickers(
    universe: str,
    nifty_750_symbols: list[str] | set[str],
    nifty_1000_symbols: list[str] | set[str] | None = None,
) -> list[str]:
    """Builds the ordered ticker list for 'nifty_750' or 'nifty_1000_ex_750'."""
    key = normalize_universe(universe)
    norm_750 = [t for s in nifty_750_symbols if (t := to_yahoo_ticker(s))]
    set_750 = set(norm_750)

    if key == UNIVERSE_1000_EX_750:
        if not nifty_1000_symbols:
            raise ValueError("nifty_1000_symbols is required to build 'nifty_1000_ex_750'.")
        norm_1000 = [t for s in nifty_1000_symbols if (t := to_yahoo_ticker(s))]
        return [sym for sym in dict.fromkeys(norm_1000) if sym not in set_750]

    return list(dict.fromkeys(norm_750))


def _extract_latest_net_income_crores(statement: pd.DataFrame | None, keys: list[str]) -> float:
    if statement is None or statement.empty:
        return float("nan")
    for key in keys:
        if key in statement.index:
            series = pd.to_numeric(statement.loc[key], errors="coerce").dropna()
            if not series.empty:
                return float(series.iloc[0]) / INR_CRORE_DIVISOR
    return float("nan")


def fetch_metadata_single(
    symbol: str,
    ticker_to_board_map: dict[str, str],
    default_board_label: str = "NIFTY TOTAL MARKET",
    classification_map: dict[str, dict[str, str]] | None = None,
    sector_fallback: str = DEFAULT_SECTOR_INDEX,
) -> tuple[str, dict[str, Any] | None]:
    """Fetches metadata, prices, and financial statements for a single ticker."""
    ticker_obj = yf.Ticker(symbol)
    info = ticker_obj.info

    if not info or not isinstance(info, dict) or len(info) <= 1:
        return symbol, None

    base_sym = normalize_instrument(symbol)
    cls_entry = (classification_map or {}).get(base_sym, {})

    sector_name = normalize_hierarchy_label(
        cls_entry.get("Sector") or info.get("sector"),
        HIERARCHY_DEFAULTS["Sector"],
    )
    industry_name = normalize_hierarchy_label(
        cls_entry.get("Industry") or info.get("industry"),
        HIERARCHY_DEFAULTS["Industry"],
    )

    mcap_raw = info.get("marketCap")
    mcap_tier = get_market_cap_tier_inr(mcap_raw)
    mcap_crores = market_cap_inr_to_crores(mcap_raw, decimals=2)

    sector_index_symbol = get_yfinance_sector_index(sector_name, fallback=sector_fallback)
    board_based_label = ticker_to_board_map.get(symbol, default_board_label)

    try:
        calendar_data = ticker_obj.calendar
    except Exception as exc:
        logger.debug("Calendar fetch failed for %s: %s", symbol, exc)
        calendar_data = None
    event_dt, event_lbl = parse_upcoming_event(calendar_data)

    price = info.get("currentPrice") or info.get("regularMarketPrice")
    stock_price = float(price) if price is not None else np.nan

    try:
        hist_max = ticker_obj.history(period="max")
        ath_price = (
            float(hist_max["High"].max())
            if (hist_max is not None and not hist_max.empty and "High" in hist_max)
            else np.nan
        )
    except Exception as exc:
        logger.debug("ATH history fetch failed for %s: %s", symbol, exc)
        ath_price = np.nan

    max_hist_qtr = curr_qtr = prev_qtr1 = prev_qtr2 = np.nan
    try:
        q_fin = ticker_obj.quarterly_financials
        if q_fin is not None and not q_fin.empty:
            q_keys = [
                "Net Income Including Noncontrolling Interests",
                "Net Income",
                "Net Income Common Stockholders",
                "Net Income From Continuing Operation Net Minority Interest",
            ]
            net_income_series = next((q_fin.loc[k] for k in q_keys if k in q_fin.index), None)
            if net_income_series is not None and len(net_income_series) > 0:
                vals = pd.to_numeric(net_income_series, errors="coerce")
                max_hist_qtr = float(vals.max()) / INR_CRORE_DIVISOR
                curr_qtr = float(vals.iloc[0]) / INR_CRORE_DIVISOR
                if len(vals) > 1:
                    prev_qtr1 = float(vals.iloc[1]) / INR_CRORE_DIVISOR
                if len(vals) > 2:
                    prev_qtr2 = float(vals.iloc[2]) / INR_CRORE_DIVISOR
    except Exception as exc:
        logger.debug("Quarterly financials failed for %s: %s", symbol, exc)

    prev_yr = np.nan
    try:
        prev_yr = _extract_latest_net_income_crores(
            ticker_obj.financials,
            ["Net Income", "Net Income Including Noncontrolling Interests"],
        )
    except Exception as exc:
        logger.debug("Annual financials failed for %s: %s", symbol, exc)

    ttm_prof = np.nan
    try:
        ttm_stmt = getattr(ticker_obj, "ttm_financials", None)
        ttm_prof = _extract_latest_net_income_crores(
            ttm_stmt,
            ["Net Income Including Noncontrolling Interests", "Net Income"],
        )
    except Exception as exc:
        logger.debug("TTM financials failed for %s: %s", symbol, exc)

    return symbol, {
        "Sector": sector_name,
        "Sector_Index_Symbol": sector_index_symbol,
        "Industry": industry_name,
        "Board_Based": board_based_label,
        "Index_Type": "Benchmark" if sector_index_symbol == BENCHMARK_TICKER else "Sectoral",
        "Market_Cap_Amount": mcap_crores,
        "Market_Cap_Tier": mcap_tier,
        "Upcoming_Event_Date": event_dt,
        "Upcoming_Event_Name": event_lbl,
        "Stock_Price": stock_price,
        "ATH_Price": ath_price,
        "Max_Historic_Qtr_Profit": max_hist_qtr,
        "Current_Qtr_Profit": curr_qtr,
        "Prev_Qtr1_Profit": prev_qtr1,
        "Prev_Qtr2_Profit": prev_qtr2,
        "Prev_Year_Profit": prev_yr,
        "TTM_Profit": ttm_prof,
    }


def process_universe_metadata(
    raw_tickers: list[str],
    ticker_to_board_map: dict[str, str],
    universe: str = DEFAULT_UNIVERSE,
    classification_map: dict[str, dict[str, str]] | None = None,
) -> tuple[list[str], dict[str, str], dict[str, dict[str, Any]]]:
    """Iterates through raw tickers to retrieve metadata and financial statements."""
    uni_key = normalize_universe(universe)
    default_board = "NIFTY 1000 EX-750" if uni_key == UNIVERSE_1000_EX_750 else "NIFTY TOTAL MARKET"
    logger.info("Retrieving metadata for [%s] (%d tickers)...", uni_key, len(raw_tickers))

    stock_sector_map: dict[str, str] = {}
    stock_metadata_map: dict[str, dict[str, Any]] = {}
    valid_tickers: list[str] = []

    total_tickers = len(raw_tickers)
    for i, symbol in enumerate(raw_tickers, 1):
        try:
            sym, meta = fetch_metadata_single(
                symbol,
                ticker_to_board_map,
                default_board_label=default_board,
                classification_map=classification_map,
            )
            if meta is not None:
                stock_sector_map[sym] = meta["Sector"]
                stock_metadata_map[sym] = meta
                valid_tickers.append(sym)
            if i % 50 == 0 or i == total_tickers:
                logger.info("[Progress:%s] Processed %d/%d tickers.", uni_key, i, total_tickers)
        except Exception as exc:
            logger.warning("[Skipping] %s Error: %s", symbol, exc)

    if not valid_tickers:
        raise ValueError(f"No valid tickers were successfully processed for {uni_key}.")

    return valid_tickers, stock_sector_map, stock_metadata_map


def _extract_close_frame(downloaded: pd.DataFrame, fallback_cols: list[str]) -> pd.DataFrame:
    if downloaded is None or downloaded.empty:
        return pd.DataFrame()
    if isinstance(downloaded.columns, pd.MultiIndex):
        if "Close" in downloaded.columns.get_level_values(0):
            close_df = downloaded["Close"]
        elif "Close" in downloaded.columns.get_level_values(-1):
            close_df = downloaded.xs("Close", axis=1, level=-1)
        else:
            return pd.DataFrame()
    elif "Close" in downloaded.columns:
        close_df = downloaded["Close"]
    else:
        return pd.DataFrame()

    if isinstance(close_df, pd.Series):
        col_name = fallback_cols[0] if len(fallback_cols) == 1 else "Close"
        close_df = close_df.to_frame(name=col_name)
    return close_df.ffill().bfill()


def download_historical_data_and_compute_returns(
    valid_tickers: list[str],
    stock_sector_map: dict[str, str],
    universe: str = DEFAULT_UNIVERSE,
):
    """Downloads 1 year of daily historical prices in chunks and computes return matrices."""
    if not valid_tickers:
        raise ValueError(f"No valid_tickers provided for [{universe}].")

    uni_cfg = get_universe_config(universe)
    chunk_size = uni_cfg.get("chunk_size", CHUNK_SIZE)
    chunk_dfs: list[pd.DataFrame] = []

    bench_raw = yf.download(BENCHMARK_TICKER, period="1y", progress=False, auto_adjust=True)
    bench_df = _extract_close_frame(bench_raw, [BENCHMARK_TICKER])
    if not bench_df.empty:
        chunk_dfs.append(bench_df)
    else:
        logger.warning("Benchmark download returned empty/None for '%s'.", BENCHMARK_TICKER)

    for i in tqdm(range(0, len(valid_tickers), chunk_size), desc="Downloading Stock Chunks"):
        chunk = valid_tickers[i : i + chunk_size]
        try:
            downloaded = yf.download(chunk, period="1y", progress=False, auto_adjust=True)
            chunk_cleaned = _extract_close_frame(downloaded, chunk)
            if not chunk_cleaned.empty:
                chunk_dfs.append(chunk_cleaned)
            else:
                logger.warning("Empty/None download for chunk starting at index %d", i)
        except Exception as exc:
            logger.warning("Failed to download chunk starting at index %d: %s", i, exc)

    if not chunk_dfs:
        raise RuntimeError(f"No historical price data downloaded for [{normalize_universe(universe)}].")

    raw_data = pd.concat(chunk_dfs, axis=1, sort=True)
    raw_data = raw_data.loc[:, ~raw_data.columns.duplicated()].ffill().bfill()

    daily_returns = raw_data.pct_change()
    n500_returns = (
        daily_returns[BENCHMARK_TICKER].dropna()
        if BENCHMARK_TICKER in daily_returns.columns
        else daily_returns.mean(axis=1, skipna=True).dropna()
    )

    n500_variance = n500_returns.var()
    n500_actual_return_annual = (1 + n500_returns).prod() - 1

    sector_returns_matrix: dict[str, pd.Series] = {}
    for sec in set(stock_sector_map.values()):
        sec_stocks = [s for s, sn in stock_sector_map.items() if sn == sec and s in daily_returns.columns]
        sector_returns_matrix[sec] = (
            daily_returns[sec_stocks].mean(axis=1, skipna=True) if sec_stocks else n500_returns
        )

    return (
        daily_returns,
        n500_returns,
        n500_variance,
        n500_actual_return_annual,
        sector_returns_matrix,
    )