from __future__ import annotations

from typing import Any

from src.monitors.sources import OpenPosition


def evaluate_stop_loss(
    tf_label: str,
    positions: dict[str, OpenPosition],
    closes_by_ticker: dict[str, float | None],
) -> list[dict[str, Any]]:
    _ = tf_label
    alerts: list[dict[str, Any]] = []
    for ticker, pos in positions.items():
        close_val = closes_by_ticker.get(ticker)
        if close_val is None or pos.defined_sl <= 0:
            continue
        if close_val <= pos.defined_sl:
            diff_pct = ((close_val - pos.defined_sl) / pos.defined_sl) * 100.0
            alerts.append(
                {
                    "Ticker": ticker[:12],
                    "Close": f"{close_val:.1f}",
                    "SL": f"{pos.defined_sl:.1f}",
                    "Diff%": f"{diff_pct:.1f}",
                }
            )
    return alerts