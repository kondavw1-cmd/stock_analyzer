from __future__ import annotations

import logging
import time
from typing import Iterable

import pandas as pd
import yfinance as yf

logger = logging.getLogger("monitors.market_adapter")

OHLCV_AGG = {
    "Open": "first",
    "High": "max",
    "Low": "min",
    "Close": "last",
    "Volume": "sum",
}


def _download_chunk(symbols: list[str], period: str) -> pd.DataFrame:
    return yf.download(
        tickers=symbols,
        period=period,
        interval="1d",
        group_by="ticker",
        auto_adjust=False,
        threads=True,
        progress=False,
    )


def download_daily_batch(
    tickers_yf: Iterable[str],
    period: str,
    chunk_size: int = 60,
    pause_sec: float = 0.5,
) -> pd.DataFrame:
    symbols = [s for s in dict.fromkeys(tickers_yf) if s]
    if not symbols:
        return pd.DataFrame()

    frames: list[pd.DataFrame] = []
    failed_symbols: list[str] = []

    for i in range(0, len(symbols), chunk_size):
        chunk = symbols[i : i + chunk_size]
        try:
            df = _download_chunk(chunk, period=period)
            if df is not None and not df.empty:
                frames.append(df)
            else:
                failed_symbols.extend(chunk)
        except Exception as exc:
            logger.warning("Batch chunk download failed (%d symbols): %s", len(chunk), exc)
            failed_symbols.extend(chunk)

        if i + chunk_size < len(symbols) and pause_sec > 0:
            time.sleep(pause_sec)

    # Single targeted retry for any failed/empty chunks
    if failed_symbols:
        retry_syms = list(dict.fromkeys(failed_symbols))
        logger.info("Retrying %d symbols from failed chunks...", len(retry_syms))
        for i in range(0, len(retry_syms), 25):
            sub = retry_syms[i : i + 25]
            try:
                df = _download_chunk(sub, period=period)
                if df is not None and not df.empty:
                    frames.append(df)
            except Exception as exc:
                logger.warning("Retry chunk failed (%d symbols): %s", len(sub), exc)

    if not frames:
        return pd.DataFrame()
    if len(frames) == 1:
        return frames[0]
    return pd.concat(frames, axis=1)


def extract_symbol_df(
    batch_data: pd.DataFrame,
    yf_symbol: str,
    total_tickers: int,
) -> pd.DataFrame | None:
    if batch_data is None or batch_data.empty:
        return None

    if isinstance(batch_data.columns, pd.MultiIndex):
        lvl0 = batch_data.columns.get_level_values(0)
        if yf_symbol in lvl0:
            sub = batch_data[yf_symbol]
            return sub if isinstance(sub, pd.DataFrame) else None

        lvl1 = batch_data.columns.get_level_values(1)
        if yf_symbol in lvl1:
            sub = batch_data.xs(yf_symbol, axis=1, level=1)
            return sub if isinstance(sub, pd.DataFrame) else None
        return None

    if total_tickers == 1 and "Close" in batch_data.columns:
        return batch_data
    if yf_symbol in batch_data.columns:
        col = batch_data[yf_symbol]
        return col.to_frame(name="Close") if isinstance(col, pd.Series) else col
    return None


def resample_ohlcv(df: pd.DataFrame | None, rule: str | None) -> pd.DataFrame | None:
    if df is None or df.empty or "Close" not in df.columns:
        return None

    work = df.copy()
    if not isinstance(work.index, pd.DatetimeIndex):
        work.index = pd.to_datetime(work.index, errors="coerce")
    work = work[work.index.notna()].sort_index()
    work = work[~work.index.duplicated(keep="last")]
    if work.empty:
        return None

    if getattr(work.index, "tz", None) is not None:
        work.index = work.index.tz_localize(None)

    if rule is None:
        return work

    agg = {col: fn for col, fn in OHLCV_AGG.items() if col in work.columns}
    resampled = work.resample(rule, label="right", closed="right").agg(agg).dropna(subset=["Close"])
    return resampled if not resampled.empty else None


def compute_emas(candles: pd.DataFrame, spans: tuple[int, ...] = (5, 13, 26)) -> dict[int, float]:
    if candles is None or candles.empty or "Close" not in candles.columns:
        return {}
    close_s = pd.to_numeric(candles["Close"], errors="coerce").dropna()
    if close_s.empty:
        return {}
    return {
        span: float(close_s.ewm(span=span, adjust=False).mean().iloc[-1])
        for span in spans
    }