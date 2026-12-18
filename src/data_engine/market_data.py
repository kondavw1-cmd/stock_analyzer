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
    DEFAULT_UNIVERSE,
    SECTOR_INDEX_MAP,
    UNIVERSE_1000_EX_750,
    UNIVERSE_750,
    get_universe_config,
    normalize_universe,
)
from src.utils.helpers import get_market_cap_tier_inr, parse_upcoming_event

from pipeline_hierarchy import (
    HIERARCHY_DEFAULTS,
    normalize_hierarchy_label,
    normalize_instrument,
)

logger = logging.getLogger(__name__)

DEFAULT_SECTOR_INDEX = "^NSEI"

# Normalized sector label -> yfinance index ticker (supplements config.settings.SECTOR_INDEX_MAP)
_NORMALIZED_SECTOR_INDEX_LOOKUP: dict[str, str] = {
    # Financials
    "financial services": "^CNXFIN",
    "financial": "^CNXFIN",
    "financial_services": "^CNXFIN",
    # Technology
    "information technology": "^CNXIT",
    "technology": "^CNXIT",
    # Energy & Utilities
    "oil gas & consumable fuels": "^CNXENERGY",
    "energy": "^CNXENERGY",
    "power": "^CNXENERGY",
    "utilities": "^CNXENERGY",
    # Auto & Consumer Cyclical
    "automobile and auto components": "^CNXAUTO",
    "consumer_cyclical": "^CNXAUTO",
    "auto": "^CNXAUTO",
    # FMCG & Consumer Defensive
    "fast moving consumer goods": "^CNXFMCG",
    "consumer_defensive": "^CNXFMCG",
    "fmcg": "^CNXFMCG",
    # Healthcare
    "healthcare": "^CNXPHARMA",
    # Industrials, Capital Goods, Construction & Materials
    "capital goods": "^CNXINFRA",
    "construction": "^CNXINFRA",
    "construction materials": "^CNXINFRA",
    "industrials": "^CNXINFRA",
    "metals & mining": "^CNXMETAL",
    "chemicals": "^CNXMETAL",
    "basic_materials": "^CNXMETAL",
    # Realty
    "realty": "^CNXREALTY",
    "real_estate": "^CNXREALTY",
    # Media, Telecom & Broader / Proxy Sectors
    "media entertainment & publication": "^NSEI",
    "telecommunication": "^NSEI",
    "communication_services": "^CNXIT",
    "consumer durables": "^CNXFMCG",
    "consumer services": "^NSEI",
    "services": "^NSEI",
    "textiles": "^NSEI",
    "forest materials": "^CNXMETAL",
    "diversified": "^NSEI",
    "miscellaneous": "^NSEI",
    "conglomerates": "^NSEI",
}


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
    """Resolves a sector label (from 4-level hierarchy/scores or Yahoo info) to a yfinance index ticker."""
    if not sector:
        return fallback

    raw_str = str(sector).strip()
    if raw_str in SECTOR_INDEX_MAP:
        return SECTOR_INDEX_MAP[raw_str]

    upper_underscored = raw_str.upper().replace(" ", "_")
    if upper_underscored in SECTOR_INDEX_MAP:
        return SECTOR_INDEX_MAP[upper_underscored]

    norm_key = _normalize_sector_key(raw_str)
    if norm_key in _NORMALIZED_SECTOR_INDEX_LOOKUP:
        return _NORMALIZED_SECTOR_INDEX_LOOKUP[norm_key]

    for k, v in SECTOR_INDEX_MAP.items():
        if _normalize_sector_key(k) == norm_key:
            return v

    return fallback


def get_required_sector_indices(
    df: pd.DataFrame,
    sector_col: str = "Sector",
    fallback: str = DEFAULT_SECTOR_INDEX,
) -> dict[str, str]:
    """Maps each unique sector in `df` (e.g., from `universe_1000_ex_750_scores`)
    to its required yfinance index symbol.
    """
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
    return {
        sec: get_yfinance_sector_index(sec, fallback=fallback)
        for sec in unique_sectors
    }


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


def _normalize_nse_symbol(raw_sym: str) -> str:
    """Normalizes NSE symbols into Yahoo Finance '.NS' ticker format."""
    sym = str(raw_sym).strip().upper()
    if not sym:
        return ""
    if not sym.endswith(".NS") and not sym.startswith("^"):
        sym = f"{sym}.NS"
    return sym


def build_universe_tickers(
    universe: str,
    nifty_750_symbols: list[str] | set[str],
    nifty_1000_symbols: list[str] | set[str] | None = None,
) -> list[str]:
    """Builds the ordered ticker list for 'nifty_750' or 'nifty_1000_ex_750'."""
    key = normalize_universe(universe)
    norm_750 = [
        _normalize_nse_symbol(s)
        for s in nifty_750_symbols
        if _normalize_nse_symbol(s)
    ]
    set_750 = set(norm_750)

    if key == UNIVERSE_750:
        return list(dict.fromkeys(norm_750))

    if key == UNIVERSE_1000_EX_750:
        if not nifty_1000_symbols:
            raise ValueError(
                "nifty_1000_symbols is required to build 'nifty_1000_ex_750'."
            )
        norm_1000 = [
            _normalize_nse_symbol(s)
            for s in nifty_1000_symbols
            if _normalize_nse_symbol(s)
        ]
        delta_tickers = [
            sym for sym in dict.fromkeys(norm_1000) if sym not in set_750
        ]
        return delta_tickers

    return list(dict.fromkeys(norm_750))


def fetch_metadata_single(
    symbol: str,
    ticker_to_board_map: dict,
    default_board_label: str = "NIFTY TOTAL MARKET",
    classification_map: dict[str, dict[str, str]] | None = None,
):
    """Fetches metadata, prices, and financial statements for a single ticker
    sequentially using standard yfinance, resolving Sector and Industry from
    `nifty_4level_classification` when available.
    """
    ticker_obj = yf.Ticker(symbol)
    info = ticker_obj.info

    # Handle empty data
    if not info or not isinstance(info, dict) or len(info) <= 1:
        return symbol, None

    base_sym = normalize_instrument(symbol)
    cls_entry = (classification_map or {}).get(base_sym, {})

    raw_sector = cls_entry.get("Sector") or info.get("sector")
    raw_industry = cls_entry.get("Industry") or info.get("industry")

    sector_name = normalize_hierarchy_label(
        raw_sector,
        HIERARCHY_DEFAULTS["Sector"],
    )
    industry_name = normalize_hierarchy_label(
        raw_industry,
        HIERARCHY_DEFAULTS["Industry"],
    )

    mcap_raw = info.get("marketCap")
    mcap_tier = get_market_cap_tier_inr(mcap_raw)

    # Map Sector Index Symbol from resolved Sector
    sector_index_symbol = get_yfinance_sector_index(
        sector_name, fallback="^CRSLDX"
    )
    board_based_label = ticker_to_board_map.get(symbol, default_board_label)

    try:
        calendar_data = ticker_obj.calendar
    except Exception:
        calendar_data = None

    event_dt, event_lbl = parse_upcoming_event(calendar_data)

    # Extract Current Price
    price = info.get("currentPrice") or info.get("regularMarketPrice")
    stock_price = float(price) if price is not None else np.nan

    # Extract All-Time High (ATH) Price
    try:
        hist_max = ticker_obj.history(period="max")
        ath_price = (
            float(hist_max["High"].max())
            if (hist_max is not None and not hist_max.empty)
            else np.nan
        )
    except Exception:
        ath_price = np.nan

    # Initialize financial metrics as NaN
    max_hist_qtr, curr_qtr, prev_qtr1, prev_qtr2, prev_yr, ttm_prof = [
        np.nan
    ] * 6

    # 1. Quarterly financial segment extraction
    try:
        q_financials = ticker_obj.quarterly_financials
        if q_financials is not None and not q_financials.empty:
            possible_keys = [
                "Net Income Including Noncontrolling Interests",
                "Net Income",
                "Net Income Common Stockholders",
                "Net Income From Continuing Operation Net Minority Interest",
            ]

            net_income_series = None
            for key in possible_keys:
                if key in q_financials.index:
                    net_income_series = q_financials.loc[key]
                    break

            if net_income_series is not None and len(net_income_series) > 0:
                net_income_series = pd.to_numeric(net_income_series, errors="coerce")
                max_hist_qtr = float(net_income_series.max()) / 10000000
                curr_qtr = (
                    float(net_income_series.iloc[0]) / 10000000
                    if len(net_income_series) > 0
                    else np.nan
                )
                prev_qtr1 = (
                    float(net_income_series.iloc[1]) / 10000000
                    if len(net_income_series) > 1
                    else np.nan
                )
                prev_qtr2 = (
                    float(net_income_series.iloc[2]) / 10000000
                    if len(net_income_series) > 2
                    else np.nan
                )
    except Exception:
        pass

    # 2. Annual profit data extraction segment
    try:
        annual_financials = ticker_obj.financials
        if annual_financials is not None and not annual_financials.empty:
            annual_keys = [
                "Net Income",
                "Net Income Including Noncontrolling Interests",
            ]
            for key in annual_keys:
                if key in annual_financials.index:
                    series = pd.to_numeric(annual_financials.loc[key], errors="coerce")
                    if len(series) > 0:
                        prev_yr = float(series.iloc[0]) / 10000000
                        break
    except Exception:
        pass

    # 3. Trailing Twelve Month data segment
    try:
        if (
            hasattr(ticker_obj, "ttm_financials")
            and ticker_obj.ttm_financials is not None
            and not ticker_obj.ttm_financials.empty
        ):
            ttm_keys = [
                "Net Income Including Noncontrolling Interests",
                "Net Income",
            ]
            for key in ttm_keys:
                if key in ticker_obj.ttm_financials.index:
                    series = pd.to_numeric(
                        ticker_obj.ttm_financials.loc[key], errors="coerce"
                    )
                    if len(series) > 0:
                        ttm_prof = float(series.iloc[0] / 10000000)
                        break
    except Exception:
        pass

    return symbol, {
        "Sector": sector_name,
        "Sector_Index_Symbol": sector_index_symbol,
        "Industry": industry_name,
        "Board_Based": board_based_label,
        "Index_Type": (
            "Benchmark" if sector_index_symbol == "^CRSLDX" else "Sectoral"
        ),
        "Market_Cap_Amount": mcap_raw,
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
    raw_tickers: list,
    ticker_to_board_map: dict,
    universe: str = DEFAULT_UNIVERSE,
    classification_map: dict[str, dict[str, str]] | None = None,
):
    """Iterates through the raw ticker universe sequentially to retrieve metadata
    and financial statements with error handling.
    """
    uni_key = normalize_universe(universe)
    default_board = (
        "NIFTY 1000 EX-750"
        if uni_key == UNIVERSE_1000_EX_750
        else "NIFTY TOTAL MARKET"
    )
    logger.info(
        f"\nRetrieving metadata, prices, and financial statements for [{uni_key}]..."
    )
    stock_sector_map = {}
    stock_metadata_map = {}
    valid_tickers = []

    total_tickers = len(raw_tickers)
    for i, symbol in enumerate(raw_tickers, 1):
        try:
            result = fetch_metadata_single(
                symbol,
                ticker_to_board_map,
                default_board_label=default_board,
                classification_map=classification_map,
            )

            if result is not None:
                sym, meta = result
                if meta is not None:
                    stock_sector_map[sym] = meta["Sector"]
                    stock_metadata_map[sym] = meta
                    valid_tickers.append(sym)

            if i % 50 == 0 or i == total_tickers:
                print(
                    f"[Progress:{uni_key}] Processed {i}/{total_tickers} tickers..."
                )

        except Exception as e:
            logger.info(f"[Skipping] {symbol} Error: {e}")

    logger.info("\n--- Processing Complete ---")
    logger.info(f"Universe: {uni_key}")
    logger.info(f"Original Tickers Count: {len(raw_tickers)}")
    logger.info(f"Successfully Processed Tickers: {len(valid_tickers)}")

    if not valid_tickers:
        raise ValueError(
            f"No valid tickers were successfully processed for {uni_key}."
        )

    return valid_tickers, stock_sector_map, stock_metadata_map


def download_historical_data_and_compute_returns(
    valid_tickers: list,
    stock_sector_map: dict,
    universe: str = DEFAULT_UNIVERSE,
):
    """Downloads 1 year of daily historical prices in chunks, computes returns,
    benchmark variance, and sector return matrices.
    """
    if not valid_tickers:
        raise ValueError(
            f"No valid_tickers provided to download_historical_data_and_compute_returns for [{universe}]."
        )

    uni_cfg = get_universe_config(universe)
    chunk_size = uni_cfg.get("chunk_size", CHUNK_SIZE)

    logger.info(
        "\nDownloading 1 year of daily historical prices for [%s] in chunks of %s...",
        normalize_universe(universe),
        chunk_size,
    )

    chunk_dfs: list[pd.DataFrame] = []

    logger.info("Downloading benchmark index (%s)...", BENCHMARK_TICKER)
    bench_raw = yf.download(BENCHMARK_TICKER, period="1y", progress=False)
    if bench_raw is not None and not bench_raw.empty and "Close" in bench_raw:
        benchmark_df = bench_raw["Close"]
        if isinstance(benchmark_df, pd.Series):
            benchmark_df = benchmark_df.to_frame(name=BENCHMARK_TICKER)
        benchmark_df = benchmark_df.ffill().bfill()
        chunk_dfs.append(benchmark_df)
    else:
        logger.warning("Benchmark download returned empty/None for '%s'.", BENCHMARK_TICKER)

    for i in tqdm(
        range(0, len(valid_tickers), chunk_size), desc="Downloading Stock Chunks"
    ):
        chunk = valid_tickers[i : i + chunk_size]
        try:
            downloaded = yf.download(chunk, period="1y", progress=False)
            if downloaded is None or downloaded.empty or "Close" not in downloaded:
                logger.warning(
                    "[Warning] Empty/None download for chunk starting at index %d", i
                )
                continue

            chunk_raw = downloaded["Close"]
            if isinstance(chunk_raw, pd.Series):
                col_name = chunk[0] if len(chunk) == 1 else "Close"
                chunk_raw = chunk_raw.to_frame(name=col_name)

            chunk_cleaned = chunk_raw.ffill().bfill()
            if not chunk_cleaned.empty:
                chunk_dfs.append(chunk_cleaned)
        except Exception as e:
            logger.warning(
                "[Warning] Failed to download chunk starting at index %d: %s", i, e
            )

    if not chunk_dfs:
        raise RuntimeError(
            f"No historical price data could be downloaded for [{normalize_universe(universe)}]."
        )

    raw_data = pd.concat(chunk_dfs, axis=1, sort=True)
    raw_data = raw_data.ffill().bfill()

    daily_returns = raw_data.pct_change()

    if BENCHMARK_TICKER in daily_returns.columns:
        n500_returns = daily_returns[BENCHMARK_TICKER].dropna()
    else:
        n500_returns = daily_returns.mean(axis=1, skipna=True).dropna()

    n500_variance = n500_returns.var()
    n500_actual_return_annual = (1 + n500_returns).prod() - 1

    unique_sectors = set(stock_sector_map.values())
    sector_returns_matrix = {}
    for sec in unique_sectors:
        sec_stocks = [
            s
            for s, sn in stock_sector_map.items()
            if sn == sec and s in daily_returns.columns
        ]
        if sec_stocks:
            sector_returns_matrix[sec] = daily_returns[sec_stocks].mean(
                axis=1, skipna=True
            )
        else:
            sector_returns_matrix[sec] = n500_returns

    return (
        daily_returns,
        n500_returns,
        n500_variance,
        n500_actual_return_annual,
        sector_returns_matrix,
    )