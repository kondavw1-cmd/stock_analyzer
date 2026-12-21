from __future__ import annotations

from typing import Any

import pandas as pd

from src.monitors.market_adapter import compute_emas
from src.monitors.sources import OpenPosition


def evaluate_ema_breakdowns(
    tf_label: str,
    positions: dict[str, OpenPosition],
    candles_by_ticker: dict[str, pd.DataFrame | None],
    min_bars: int = 26,
) -> list[dict[str, Any]]:
    _ = tf_label
    alerts: list[dict[str, Any]] = []
    for ticker in positions:
        candles = candles_by_ticker.get(ticker)
        if candles is None or len(candles) < min_bars:
            continue
        close_s = pd.to_numeric(candles["Close"], errors="coerce").dropna()
        if len(close_s) < min_bars:
            continue

        close_val = float(close_s.iloc[-1])
        emas = compute_emas(candles, spans=(5, 13, 26))
        breached = [str(span) for span in (5, 13, 26) if close_val < emas[span]]
        if breached:
            alerts.append(
                {
                    "Ticker": ticker[:12],
                    "Close": f"{close_val:.1f}",
                    "EMA": "/".join(breached),
                }
            )
    return alerts