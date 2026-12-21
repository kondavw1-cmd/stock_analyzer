from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from src.db.supabase_client import fetch_all_rows_paginated
from src.monitors.config import UNIVERSE_SPECS
from src.utils.common import normalize_symbol, to_finite_float


@dataclass(frozen=True)
class OpenPosition:
    ticker: str
    avg_cost: float
    defined_sl: float


def load_open_positions(supabase: Any) -> dict[str, OpenPosition]:
    rows = fetch_all_rows_paginated(supabase, "open_partial_journal")
    positions: dict[str, OpenPosition] = {}
    for row in rows:
        ticker = normalize_symbol(row.get("Instrument"))
        if not ticker:
            continue
        avg_cost = to_finite_float(row.get("Avg. cost")) or 0.0
        raw_sl = to_finite_float(row.get("Defined SL [RISK]"))
        defined_sl = raw_sl if raw_sl is not None else avg_cost * 0.95
        positions[ticker] = OpenPosition(
            ticker=ticker,
            avg_cost=avg_cost,
            defined_sl=defined_sl,
        )
    return positions


def load_universe_watchlist(supabase: Any, universe_keys: list[str]) -> list[str]:
    tickers: list[str] = []
    seen: set[str] = set()

    for key in universe_keys:
        spec = UNIVERSE_SPECS.get(key)
        if not spec:
            continue
        rows = fetch_all_rows_paginated(
            supabase,
            spec.scores_table,
            columns="Instrument",
            filters=lambda q, action=spec.action_filter: q.eq("ACTION", action),
        )
        for row in rows:
            ticker = normalize_symbol(row.get("Instrument"))
            if ticker and ticker not in seen:
                seen.add(ticker)
                tickers.append(ticker)

    return tickers