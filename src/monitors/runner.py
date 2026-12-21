# src/monitors/runner.py
from __future__ import annotations

import logging
import time
from typing import Any

import pandas as pd

from src.monitors.market_adapter import (
    download_daily_batch,
    extract_symbol_df,
    resample_ohlcv,
)

from src.db.supabase_client import get_supabase_client
from src.monitors.config import TIMEFRAME_SPECS
from src.monitors.dispatcher import dispatch_timeframe_alerts
from src.monitors.evaluators import (
    evaluate_ath_breakouts,
    evaluate_ema_breakdowns,
    evaluate_stop_loss,
)
from src.monitors.sources import load_open_positions, load_universe_watchlist
from src.utils.common import to_yahoo_ticker

logger = logging.getLogger("monitors.runner")


def run_monitor_pipeline(
    alerts: set[str] | None = None,
    timeframes: list[str] | None = None,
    universes: list[str] | None = None,
    dry_run: bool = False,
    client: Any = None,
) -> dict[str, dict[str, int]]:
    enabled_alerts = alerts or {"sl", "ema", "ath"}
    selected_tfs = [tf.lower() for tf in (timeframes or ["1d", "1w", "1m"]) if tf.lower() in TIMEFRAME_SPECS]
    selected_universes = universes or ["nifty_750"]

    start = time.time()
    supabase = client or get_supabase_client()

    positions = load_open_positions(supabase) if (enabled_alerts & {"sl", "ema"}) else {}
    watchlist = load_universe_watchlist(supabase, selected_universes) if ("ath" in enabled_alerts) else []

    all_tickers = sorted(set(positions.keys()) | set(watchlist))
    if not all_tickers:
        logger.warning("No tickers found for selected monitors.")
        return {}

    yf_map = {t: to_yahoo_ticker(t) for t in all_tickers}
    yf_symbols = [yf_map[t] for t in all_tickers if yf_map[t]]
    summary: dict[str, dict[str, int]] = {}

    for tf_key in selected_tfs:
        spec = TIMEFRAME_SPECS[tf_key]
        batch = download_daily_batch(yf_symbols, period=spec.period)

        candles_by_ticker: dict[str, pd.DataFrame | None] = {}
        closes_by_ticker: dict[str, float | None] = {}
        for ticker in all_tickers:
            raw_df = extract_symbol_df(batch, yf_map[ticker], len(yf_symbols))
            candles = resample_ohlcv(raw_df, spec.rule)
            candles_by_ticker[ticker] = candles

            close_val: float | None = None
            if candles is not None and not candles.empty and "Close" in candles.columns:
                close_s = pd.to_numeric(candles["Close"], errors="coerce").dropna()
                if not close_s.empty:
                    close_val = float(close_s.iloc[-1])

            if close_val is None:
                logger.warning("[%s][%s] Missing candle close; skipping.", ticker, spec.label)
            closes_by_ticker[ticker] = close_val
        
        sl_alerts = (
            evaluate_stop_loss(spec.label, positions, closes_by_ticker)
            if "sl" in enabled_alerts
            else []
        )
        ema_alerts = (
            evaluate_ema_breakdowns(spec.label, positions, candles_by_ticker, min_bars=spec.min_bars)
            if "ema" in enabled_alerts
            else []
        )
        ath_alerts = (
            evaluate_ath_breakouts(
                spec.label,
                watchlist,
                candles_by_ticker,
                lookback_years=spec.ath_lookback_years,
                expansion_mult=spec.expansion.expansion_mult,
                min_bars=spec.expansion.min_bars,
                ema_min_bars=spec.expansion.ema_min_bars,
                body_lookback=spec.expansion.body_lookback,
            )
            if "ath" in enabled_alerts
            else []
        )
        dispatch_timeframe_alerts(
            tf_key=tf_key,
            sl_alerts=sl_alerts,
            ema_alerts=ema_alerts,
            ath_alerts=ath_alerts,
            dry_run=dry_run,
        )

        summary[tf_key] = {
            "sl": len(sl_alerts),
            "ema": len(ema_alerts),
            "ath": len(ath_alerts),
        }
        logger.info("[%s] Summary -> %s", spec.label, summary[tf_key])

    logger.info("Monitor pipeline completed in %.2fs.", time.time() - start)
    return summary