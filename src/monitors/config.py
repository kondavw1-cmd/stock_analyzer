from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class ExpansionProfile:
    min_bars: int
    ema_min_bars: int
    body_lookback: int
    expansion_mult: float


@dataclass(frozen=True)
class TimeframeSpec:
    key: str
    label: str
    rule: str | None
    period: str
    min_bars: int
    ath_lookback_years: int
    webhook_env: str
    expansion: ExpansionProfile


@dataclass(frozen=True)
class UniverseSpec:
    key: str
    scores_table: str
    action_filter: str = "+ADD"


TIMEFRAME_SPECS: dict[str, TimeframeSpec] = {
    "1d": TimeframeSpec(
        key="1d",
        label="1D",
        rule=None,
        period="2y",
        min_bars=26,
        ath_lookback_years=12,
        webhook_env="DISCORD_WEBHOOK_1D",
        expansion=ExpansionProfile(
            min_bars=26,
            ema_min_bars=26,
            body_lookback=20,
            expansion_mult=2.0,
        ),
    ),
    "1w": TimeframeSpec(
        key="1w",
        label="1W",
        rule="W-FRI",
        period="10y",
        min_bars=26,
        ath_lookback_years=12,
        webhook_env="DISCORD_WEBHOOK_1W",
        expansion=ExpansionProfile(
            min_bars=26,
            ema_min_bars=26,
            body_lookback=20,
            expansion_mult=2.0,
        ),
    ),
    "1m": TimeframeSpec(
        key="1m",
        label="1M",
        rule="ME",
        period="max",
        min_bars=6,
        ath_lookback_years=15,
        webhook_env="DISCORD_WEBHOOK_1M",
        expansion=ExpansionProfile(
            min_bars=6,
            ema_min_bars=12,
            body_lookback=12,
            expansion_mult=1.8,
        ),
    ),
}

UNIVERSE_SPECS: dict[str, UniverseSpec] = {
    "nifty_750": UniverseSpec(
        key="nifty_750",
        scores_table="universe_of_750_stocks_scores",
    ),
    "nifty_1000_ex_750": UniverseSpec(
        key="nifty_1000_ex_750",
        scores_table="universe_1000_ex_750_scores",
    ),
}


def resolve_webhook_url(tf_key: str) -> str | None:
    spec = TIMEFRAME_SPECS.get(tf_key)
    if spec:
        specific = os.getenv(spec.webhook_env)
        if specific:
            return specific
    return os.getenv("DISCORD_WEBHOOK_URL")