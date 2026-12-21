from __future__ import annotations

import io
import logging
import os
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import pandas as pd
import yfinance as yf

from config.settings import DEFAULT_HEADERS, NIFTY_1000_HEADERS
from src.utils.common import normalize_symbol, to_yahoo_ticker

logger = logging.getLogger(__name__)

DEFAULT_NIFTY_1000_URL = (
    "https://www.niftyindices.com/IndexConstituent/ind_nifty1000EqualWeight_list.csv"
)


def _extract_symbols_from_df(df: pd.DataFrame) -> list[str] | None:
    """Extracts cleaned uppercase symbol strings from a constituent DataFrame."""
    df.columns = df.columns.str.strip().str.upper()

    if "SERIES" in df.columns:
        eq_df = df[df["SERIES"].astype(str).str.strip().str.upper() == "EQ"]
        if not eq_df.empty:
            df = eq_df

    symbol_col = next((col for col in df.columns if "SYMBOL" in col), None)
    if not symbol_col:
        return None

    symbols = [normalize_symbol(s) for s in df[symbol_col].dropna()]
    cleaned = [s for s in symbols if s]
    return cleaned or None


def fetch_csv_with_fallbacks(urls: list[str], headers: dict[str, str] | None = None) -> list[str] | None:
    """Tries to download a CSV from fallback URLs and returns clean symbols."""
    req_headers = headers or DEFAULT_HEADERS
    for url in urls:
        try:
            req = urllib.request.Request(url, headers=req_headers)
            with urllib.request.urlopen(req, timeout=15) as response:
                csv_data = response.read().decode("utf-8", errors="ignore")
            symbols = _extract_symbols_from_df(pd.read_csv(io.StringIO(csv_data)))
            if symbols:
                return symbols
        except Exception as exc:
            logger.debug("Fallback CSV fetch failed for %s: %s", url, exc)
    return None


def load_symbols_from_csv_or_urls(
    sources: list[str],
    headers: dict[str, str] | None = None,
) -> list[str] | None:
    """Loads ticker symbols from local CSV paths first, then remote URLs."""
    req_headers = headers or NIFTY_1000_HEADERS
    for src in sources:
        if not src:
            continue
        try:
            if os.path.exists(src):
                df = pd.read_csv(src)
                logger.info("Loaded Nifty 1000 source from local CSV: %s", src)
            else:
                req = urllib.request.Request(src, headers=req_headers)
                logger.info("Fetching Nifty 1000 source from URL: %s", src)
                with urllib.request.urlopen(req, timeout=15) as response:
                    csv_data = response.read().decode("utf-8", errors="ignore")
                df = pd.read_csv(io.StringIO(csv_data))

            symbols = _extract_symbols_from_df(df)
            if symbols:
                logger.info("Loaded %d symbols from '%s'.", len(symbols), src)
                return symbols
        except Exception as exc:
            logger.debug("Could not load symbols from '%s': %s", src, exc)
    return None


def _to_ns_tickers(symbols: list[str] | None) -> list[str]:
    """Converts raw NSE symbols into deduplicated '.NS' tickers preserving order."""
    if not symbols:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for raw in symbols:
        ticker = to_yahoo_ticker(raw)
        if ticker and ticker not in seen:
            seen.add(ticker)
            out.append(ticker)
    return out


def fetch_nifty_750_universe() -> tuple[list[str], dict[str, str]]:
    """Downloads official constituent lists from NSE India for the Nifty 750 universe."""
    headers = DEFAULT_HEADERS
    url_map = {
        "NIFTY 50": [
            "https://archives.nseindia.com/content/indices/ind_nifty50list.csv",
            "https://www.nseindia.com/content/indices/ind_nifty50list.csv",
        ],
        "NIFTY NEXT 50": [
            "https://archives.nseindia.com/content/indices/ind_niftynext50list.csv",
            "https://www.nseindia.com/content/indices/ind_niftynext50list.csv",
        ],
        "NIFTY MIDCAP 150": [
            "https://archives.nseindia.com/content/indices/ind_niftymidcap150list.csv",
            "https://archives.nseindia.com/content/indices/ind_niftymidcap150_list.csv",
        ],
        "NIFTY SMALLCAP 250": [
            "https://archives.nseindia.com/content/indices/ind_niftysmallcap250list.csv",
            "https://archives.nseindia.com/content/indices/ind_niftysmallcap250_list.csv",
        ],
        "NIFTY MICROCAP 250": [
            "https://archives.nseindia.com/content/indices/ind_niftymicrocap250list.csv",
            "https://archives.nseindia.com/content/indices/ind_niftymicrocap_microcap250list.csv",
            "https://archives.nseindia.com/content/indices/ind_niftymicrocap250_list.csv",
        ],
        "NIFTY TOTAL MARKET": [
            "https://archives.nseindia.com/content/indices/ind_niftytotalmarket_list.csv",
            "https://archives.nseindia.com/content/indices/ind_niftytotalmarketlist.csv",
            "https://www.nseindia.com/content/indices/ind_niftytotalmarket_list.csv",
        ],
    }

    ticker_to_board: dict[str, str] = {}
    classified_tickers: list[str] = []
    seen: set[str] = set()

    def _add_tickers(raw_symbols: list[str] | None, board_label: str) -> int:
        if not raw_symbols:
            return 0
        added = 0
        for ticker in _to_ns_tickers(raw_symbols):
            if ticker not in seen:
                seen.add(ticker)
                classified_tickers.append(ticker)
                ticker_to_board[ticker] = board_label
                added += 1
        return added

    for index_name in ("NIFTY 50", "NIFTY NEXT 50", "NIFTY MIDCAP 150", "NIFTY SMALLCAP 250"):
        symbols = fetch_csv_with_fallbacks(url_map[index_name], headers)
        if symbols:
            added = _add_tickers(symbols, index_name)
            logger.info("Loaded %d symbols for %s (%d new).", len(symbols), index_name, added)
        else:
            logger.warning("Failed to fetch %s.", index_name)

    total_market_symbols = fetch_csv_with_fallbacks(url_map["NIFTY TOTAL MARKET"], headers)
    if total_market_symbols:
        added_tm = _add_tickers(total_market_symbols, "NIFTY TOTAL MARKET")
        logger.info("Loaded %d symbols for NIFTY TOTAL MARKET (%d new).", len(total_market_symbols), added_tm)
    elif not classified_tickers:
        logger.error("Could not fetch NIFTY TOTAL MARKET or core Nifty 750 lists.")

    return classified_tickers, ticker_to_board


def fetch_top_1000_nse_universe(
    nifty_750_tickers: list[str] | None = None,
    custom_1000_sources: list[str] | None = None,
) -> list[str]:
    """Loads Nifty 1000 symbols from custom sources and DEFAULT_NIFTY_1000_URL."""
    _ = nifty_750_tickers
    sources = (custom_1000_sources or []) + [DEFAULT_NIFTY_1000_URL]
    loaded_1000 = load_symbols_from_csv_or_urls(sources, NIFTY_1000_HEADERS)
    if not loaded_1000:
        logger.warning("Could not fetch Nifty 1000 list from %s.", DEFAULT_NIFTY_1000_URL)
        return []
    return _to_ns_tickers(loaded_1000)


def fetch_nifty_1000_minus_750_universe(
    nifty_750_tickers: list[str] | None = None,
    top_1000_tickers: list[str] | None = None,
    custom_1000_sources: list[str] | None = None,
) -> tuple[list[str], dict[str, str]]:
    """Returns (delta_tickers, ticker_to_board) for Nifty 1000 minus Nifty 750."""
    base_750, base_board_map = (
        (nifty_750_tickers, {}) if nifty_750_tickers is not None else fetch_nifty_750_universe()
    )
    set_750 = set(_to_ns_tickers(base_750))
    pool_1000 = (
        _to_ns_tickers(top_1000_tickers)
        if top_1000_tickers is not None
        else fetch_top_1000_nse_universe(list(set_750), custom_1000_sources=custom_1000_sources)
    )
    delta_tickers = [t for t in pool_1000 if t not in set_750]
    ticker_to_board = {t: base_board_map.get(t, "NIFTY 1000 EX-750") for t in delta_tickers}
    return delta_tickers, ticker_to_board


def fetch_single_ticker_history(
    ticker: str,
    period: str = "5y",
    max_retries: int = 2,
) -> pd.DataFrame:
    """Fetches historical OHLCV data for a single stock ticker from Yahoo Finance."""
    yahoo_ticker = to_yahoo_ticker(ticker)
    if not yahoo_ticker:
        return pd.DataFrame()

    for attempt in range(1, max_retries + 1):
        try:
            df = yf.Ticker(yahoo_ticker).history(period=period, auto_adjust=True)
            if df is None or df.empty:
                logger.warning("No historical data returned for %s", yahoo_ticker)
                return pd.DataFrame()

            df = df.reset_index()
            df["Instrument"] = normalize_symbol(ticker)
            df = df.rename(
                columns={
                    "Date": "date",
                    "Open": "open",
                    "High": "high",
                    "Low": "low",
                    "Close": "close",
                    "Volume": "volume",
                }
            )
            cols = [c for c in ["date", "Instrument", "open", "high", "low", "close", "volume"] if c in df.columns]
            return df[cols]
        except Exception as exc:
            if attempt == max_retries:
                logger.error("Error fetching data for %s: %s", yahoo_ticker, exc)
                return pd.DataFrame()
            time.sleep(0.5 * attempt)

    return pd.DataFrame()


def fetch_historical_data(
    tickers: list[str],
    period: str = "5y",
    multi_threaded: bool = True,
    max_workers: int = 10,
) -> pd.DataFrame:
    """Fetches historical OHLCV rows for a list of tickers."""
    logger.info(
        "Starting historical fetch for %d tickers (period=%s, multi_threaded=%s).",
        len(tickers),
        period,
        multi_threaded,
    )
    all_data: list[pd.DataFrame] = []

    if multi_threaded:
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {executor.submit(fetch_single_ticker_history, t, period): t for t in tickers}
            for future in as_completed(futures):
                ticker = futures[future]
                try:
                    df = future.result()
                    if not df.empty:
                        all_data.append(df)
                except Exception as exc:
                    logger.error("Thread failed for %s: %s", ticker, exc)
    else:
        for ticker in tickers:
            df = fetch_single_ticker_history(ticker, period)
            if not df.empty:
                all_data.append(df)

    if not all_data:
        return pd.DataFrame()
    return pd.concat(all_data, ignore_index=True)