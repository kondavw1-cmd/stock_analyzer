from __future__ import annotations

from typing import Any

from src.trading.charges import (
    ChargeBreakdown,
    ZerodhaChargesResult,
    calculate_zerodha_charges,
)

__all__ = [
    "ChargeBreakdown",
    "ZerodhaChargesResult",
    "calculate_zerodha_charges",
    "run_multi_timeframe_monitors",
    "run_daily_monitors",
]


def __getattr__(name: str) -> Any:
    if name == "run_multi_timeframe_monitors":
        from src.trading.price_monitor import run_multi_timeframe_monitors

        return run_multi_timeframe_monitors
    if name == "run_daily_monitors":
        from src.trading.price_monitor import run_multi_timeframe_monitors

        def _run_daily_monitors(
            client: Any = None,
            timeframes: list[str] | None = None,
        ) -> dict[str, dict[str, int]]:
            return run_multi_timeframe_monitors(client=client, timeframes=timeframes or ["1d"])

        return _run_daily_monitors
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")