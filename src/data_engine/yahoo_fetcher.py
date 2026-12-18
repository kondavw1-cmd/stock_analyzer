import io
import logging
import os
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd
import yfinance as yf

logger = logging.getLogger(__name__)

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/115.0.0.0 Safari/537.36"
    )
}

NIFTY_1000_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.niftyindices.com/",
    "Accept": "text/csv,text/plain,*/*",
}

def _extract_symbols_from_df(df: pd.DataFrame) -> list[str] | None:
    """Extracts cleaned uppercase symbol strings from a constituent DataFrame."""
    df.columns = df.columns.str.strip().str.upper()

    if "SERIES" in df.columns:
        eq_df = df[df["SERIES"].astype(str).str.strip().str.upper() == "EQ"]
        if not eq_df.empty:
            df = eq_df

    symbol_col = [col for col in df.columns if "SYMBOL" in col]
    if not symbol_col:
        return None

    symbols = (
        df[symbol_col[0]]
        .dropna()
        .astype(str)
        .str.strip()
        .str.upper()
        .tolist()
    )
    return [s for s in symbols if s] or None


def fetch_csv_with_fallbacks(urls, headers=None):
    """Tries to download a CSV from a list of fallback URLs and returns clean symbols."""
    req_headers = headers or DEFAULT_HEADERS
    for url in urls:
        try:
            req = urllib.request.Request(url, headers=req_headers)
            with urllib.request.urlopen(req, timeout=15) as response:
                csv_data = response.read().decode("utf-8", errors="ignore")
            df = pd.read_csv(io.StringIO(csv_data))
            symbols = _extract_symbols_from_df(df)
            if symbols:
                return symbols
        except Exception:
            continue
    return None


def load_symbols_from_csv_or_urls(
    sources: list[str],
    headers: dict | None = None,
) -> list[str] | None:
    """Loads ticker symbols from local CSV file paths first, then remote URLs."""
    req_headers = headers or NIFTY_1000_HEADERS
    for src in sources:
        if not src:
            continue
        try:
            if os.path.exists(src):
                df = pd.read_csv(src)
                print("nifty 1000 from csv")
            else:
                req = urllib.request.Request(src, headers=req_headers)
                print("nifty 1000 from url")
                with urllib.request.urlopen(req, timeout=15) as response:
                    csv_data = response.read().decode("utf-8", errors="ignore")
                df = pd.read_csv(io.StringIO(csv_data))

            symbols = _extract_symbols_from_df(df)
            if symbols:
                logger.info(f"Loaded {len(symbols)} symbols from '{src}'.")
                return symbols
        except Exception as exc:
            logger.debug(f"Could not load symbols from '{src}': {exc}")
            continue
    return None


def _to_ns_tickers(symbols: list[str] | None) -> list[str]:
    """Converts raw NSE symbols into deduplicated '.NS' tickers preserving order."""
    if not symbols:
        return []
    out = []
    seen = set()
    for raw in symbols:
        sym = str(raw).strip().upper()
        if not sym:
            continue
        ticker = sym if sym.endswith(".NS") else f"{sym}.NS"
        if ticker not in seen:
            seen.add(ticker)
            out.append(ticker)
    return out


def fetch_nifty_750_universe():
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

    ticker_to_board = {}
    classified_tickers = []
    seen = set()

    def _add_tickers(raw_symbols, board_label, source_label):
        if not raw_symbols:
            return 0
        cleaned_raw = [str(s).strip().upper() for s in raw_symbols if str(s).strip()]
        ns_list = _to_ns_tickers(cleaned_raw)
        ns_set = {str(t).strip().upper() for t in ns_list if str(t).strip()}

        dropped = sorted(
            {sym for sym in cleaned_raw if f"{sym}.NS" not in ns_set and sym not in ns_set}
        )
        if dropped:
            logger.info(
                f"-> [{source_label}] Filtered/dropped {len(dropped)} raw symbols during normalization: {dropped}"
            )

        added = 0
        for ticker in ns_list:
            norm_ticker = str(ticker).strip().upper()
            if norm_ticker and norm_ticker not in seen:
                seen.add(norm_ticker)
                classified_tickers.append(norm_ticker)
                ticker_to_board[norm_ticker] = board_label
                added += 1
        return added

    logger.info("Fetching Nifty 750 constituents from NSE India...")

    # 1. Fetch board classifications from the four core sub-indices (ordered largest -> smallest)
    board_indices = [
        "NIFTY 50",
        "NIFTY NEXT 50",
        "NIFTY MIDCAP 150",
        "NIFTY SMALLCAP 250",
    ]
    for index_name in board_indices:
        symbols = fetch_csv_with_fallbacks(url_map[index_name], headers)
        if symbols:
            added = _add_tickers(symbols, index_name, index_name)
            logger.info(
                f"-> Loaded {len(symbols)} raw symbols for {index_name} ({added} new unique tickers added)"
            )
        else:
            logger.info(f"[Warning] Failed to fetch {index_name}")

    # 2. Fetch NIFTY TOTAL MARKET as authoritative Nifty 750 universe source
    total_market_symbols = fetch_csv_with_fallbacks(
        url_map["NIFTY TOTAL MARKET"], headers
    )
    if total_market_symbols:
        added_from_tm = _add_tickers(
            total_market_symbols,
            "NIFTY TOTAL MARKET",
            "NIFTY TOTAL MARKET",
        )
        logger.info(
            f"-> Successfully loaded {len(total_market_symbols)} symbols for NIFTY TOTAL MARKET "
            f"({added_from_tm} additional tickers not in sub-indices)"
        )
    elif not classified_tickers:
        logger.info(
            "[Error] Critical failure: Could not fetch NIFTY TOTAL MARKET or core Nifty 750 index lists."
        )

    logger.info(f"Total unique Nifty 750 tickers loaded: {len(classified_tickers)}\n")

    return classified_tickers, ticker_to_board


DEFAULT_NIFTY_1000_URL = (
    "https://www.niftyindices.com/IndexConstituent/ind_nifty1000EqualWeight_list.csv"
)


def fetch_top_1000_nse_universe(
    nifty_750_tickers: list[str] | None = None,
    custom_1000_sources: list[str] | None = None,
) -> list[str]:
    """Loads Nifty 1000 symbols strictly from `DEFAULT_NIFTY_1000_URL`
    (plus any explicit `custom_1000_sources`), without fallback scraping.
    """
    sources = (custom_1000_sources or []) + [DEFAULT_NIFTY_1000_URL]

    loaded_1000 = load_symbols_from_csv_or_urls(sources, NIFTY_1000_HEADERS)
    if not loaded_1000:
        logger.warning(
            f"Could not fetch Nifty 1000 list from {DEFAULT_NIFTY_1000_URL}; "
            "returning empty list (fallback disabled)."
        )
        return []

    tickers_1000 = list(dict.fromkeys(_to_ns_tickers(loaded_1000)))
    logger.info(f"Loaded {len(tickers_1000)} Nifty 1000 tickers from {DEFAULT_NIFTY_1000_URL}.")
    return tickers_1000


def fetch_nifty_1000_minus_750_universe(
    nifty_750_tickers: list[str] | None = None,
    top_1000_tickers: list[str] | None = None,
    custom_1000_sources: list[str] | None = None,
):
    """Returns (delta_tickers, ticker_to_board) representing Nifty 1000 minus Nifty 750."""
    base_750, base_board_map = (
        (nifty_750_tickers, {})
        if nifty_750_tickers is not None
        else fetch_nifty_750_universe()
    )
    set_750 = set(_to_ns_tickers(base_750))

    pool_1000 = (
        list(dict.fromkeys(_to_ns_tickers(top_1000_tickers)))
        if top_1000_tickers is not None
        else fetch_top_1000_nse_universe(
            nifty_750_tickers=list(set_750),
            custom_1000_sources=custom_1000_sources,
        )
    )

    delta_tickers = [t for t in pool_1000 if t not in set_750]
    ticker_to_board = {
        t: base_board_map.get(t, "NIFTY 1000 EX-750") for t in delta_tickers
    }

    logger.info(
        f"Nifty 1000 minus Nifty 750 count: {len(delta_tickers)} tickers "
        f"(from {len(pool_1000)} in 1000-pool minus {len(set_750)} in 750-universe)."
    )
    return delta_tickers, ticker_to_board

def fetch_single_ticker_history(ticker: str, period: str = "5y") -> pd.DataFrame:
    """Fetches historical OHLCV data for a single stock ticker from Yahoo Finance."""
    yahoo_ticker = ticker if ".NS" in ticker or "." in ticker else f"{ticker}.NS"

    try:
        stock = yf.Ticker(yahoo_ticker)
        df = stock.history(period=period, auto_adjust=True)

        if df.empty:
            logger.warning(f"No historical data returned for {yahoo_ticker}")
            return pd.DataFrame()

        df = df.reset_index()
        df["Instrument"] = ticker.replace(".NS", "").upper()

        rename_map = {
            "Date": "date",
            "Open": "open",
            "High": "high",
            "Low": "low",
            "Close": "close",
            "Volume": "volume",
        }
        df = df.rename(columns=rename_map)

        cols_to_keep = [
            c
            for c in ["date", "Instrument", "open", "high", "low", "close", "volume"]
            if c in df.columns
        ]
        return df[cols_to_keep]

    except Exception as e:
        logger.error(f"Error fetching data for {yahoo_ticker}: {e}")
        return pd.DataFrame()


def fetch_historical_data(
    tickers: list,
    period: str = "5y",
    multi_threaded: bool = True,
    max_workers: int = 10,
) -> pd.DataFrame:
    """
    Fetches historical data for a list of tickers.
    Pass multi_threaded=True for concurrent fetching or multi_threaded=False for sequential iteration.
    """
    logger.info(
        f"Starting historical fetch for {len(tickers)} tickers "
        f"(Period: {period}, Multi-threaded: {multi_threaded})..."
    )
    all_data = []

    if multi_threaded:
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_ticker = {
                executor.submit(fetch_single_ticker_history, ticker, period): ticker
                for ticker in tickers
            }

            for future in as_completed(future_to_ticker):
                ticker = future_to_ticker[future]
                try:
                    df = future.result()
                    if not df.empty:
                        all_data.append(df)
                except Exception as e:
                    logger.error(f"Thread failed for {ticker}: {e}")
    else:
        for ticker in tickers:
            try:
                df = fetch_single_ticker_history(ticker, period)
                if not df.empty:
                    all_data.append(df)
            except Exception as e:
                logger.error(f"Sequential fetch failed for {ticker}: {e}")

    if not all_data:
        logger.warning("Historical fetch returned no data across all tickers.")
        return pd.DataFrame()

    combined_df = pd.concat(all_data, ignore_index=True)
    logger.info(f"Historical fetch complete. Total rows fetched: {len(combined_df)}")
    return combined_df