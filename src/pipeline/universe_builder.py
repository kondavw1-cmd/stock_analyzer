from __future__ import annotations

import logging
from typing import Any

import pandas as pd

from config.settings import ALLOCATION_PCT, TOTAL_CAPITAL
from src.analytics.pipeline_hierarchy import attach_4level_hierarchy_to_df
from src.data_engine.market_data import (
    download_sector_index_history,
    get_required_sector_indices,
)
from src.pipeline.checkpoints import EXCLUDED_SYMBOL_PATTERN
from src.utils.helpers import (
    build_universe_750_scores_df,
    ensure_universe_ranking_columns,
)

logger = logging.getLogger("PortfolioEngine.universe_builder")


def build_universe_and_hierarchy(
    df_scored_results: pd.DataFrame,
    open_journal_df: pd.DataFrame,
    classification_map: dict[str, Any],
    universe: str,
    total_capital: float = TOTAL_CAPITAL,
    allocation_pct: float = ALLOCATION_PCT,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    scored_inst_col = "Instrument" if "Instrument" in df_scored_results.columns else "Ticker"
    scored_with_hierarchy = attach_4level_hierarchy_to_df(
        df=df_scored_results,
        classification_map=classification_map,
        instrument_col=scored_inst_col,
    )

    universe_df = build_universe_750_scores_df(
        df_scored_results=scored_with_hierarchy,
        total_capital=total_capital,
        allocation_pct=allocation_pct,
        open_journal_df=open_journal_df,
    )

    if not universe_df.empty and "Instrument" in universe_df.columns:
        mask = universe_df["Instrument"].astype(str).str.contains(
            EXCLUDED_SYMBOL_PATTERN, case=False, na=False
        )
        universe_df = universe_df[~mask].copy()

    universe_df = attach_4level_hierarchy_to_df(
        df=universe_df,
        classification_map=classification_map,
        instrument_col="Instrument",
    )
    universe_df = ensure_universe_ranking_columns(
        universe_df=universe_df,
        source_scored_df=scored_with_hierarchy,
    )

    sector_to_index = get_required_sector_indices(
        universe_df,
        sector_col="Sector",
        fallback="^NSEI",
    )
    sector_index_hist = download_sector_index_history(
        sector_to_index.values(),
        period="1y",
        interval="1d",
    )
    logger.info(
        "Resolved %d sector->index mappings (%d index histories downloaded) for [%s].",
        len(sector_to_index),
        len(sector_index_hist),
        universe,
    )

    return scored_with_hierarchy, universe_df