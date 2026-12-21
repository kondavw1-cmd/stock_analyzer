from __future__ import annotations

import logging
import os

import pandas as pd

from config.settings import ALLOCATION_PCT, TOTAL_CAPITAL
from src.data_engine.tradebook_parser import (
    process_closed_tradebook,
    process_open_partial_tradebook,
)
from src.pipeline.checkpoints import EXCLUDED_SYMBOL_PATTERN
from src.utils.helpers import enrich_closed_journal_df, enrich_open_journal_df

logger = logging.getLogger("PortfolioEngine.journals")

DEFAULT_TRADEBOOK_PATH = os.path.join("data", "tradebook-DIZ015-EQ.csv")


def _filter_excluded_symbols(df: pd.DataFrame | None, candidates: tuple[str, ...]) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    col = next((c for c in candidates if c in df.columns), None)
    if not col:
        return df.copy()
    mask = df[col].astype(str).str.contains(EXCLUDED_SYMBOL_PATTERN, case=False, na=False)
    return df[~mask].copy()


def load_and_enrich_journals(
    df_scored_results: pd.DataFrame,
    tradebook_path: str = DEFAULT_TRADEBOOK_PATH,
    total_capital: float = TOTAL_CAPITAL,
    allocation_pct: float = ALLOCATION_PCT,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    open_journal_df = pd.DataFrame()
    closed_journal_df = pd.DataFrame()

    if not os.path.exists(tradebook_path):
        logger.warning("Tradebook CSV not found at '%s'. Skipping journals.", tradebook_path)
        return open_journal_df, closed_journal_df

    logger.info("Processing tradebook data from %s...", tradebook_path)

    raw_closed = process_closed_tradebook(
        csv_filepath=tradebook_path,
        segment="delivery",
        exchange="NSE",
    )
    filtered_closed = _filter_excluded_symbols(raw_closed, ("symbol", "Instrument"))
    if not filtered_closed.empty:
        closed_journal_df = enrich_closed_journal_df(filtered_closed, df_scored_results)

    raw_open = process_open_partial_tradebook(
        csv_filepath=tradebook_path,
        total_capital=total_capital,
        allocation_pct=allocation_pct,
    )
    filtered_open = _filter_excluded_symbols(raw_open, ("Instrument", "symbol"))
    if not filtered_open.empty:
        open_journal_df = enrich_open_journal_df(filtered_open, df_scored_results)

    return open_journal_df, closed_journal_df