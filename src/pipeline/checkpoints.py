from __future__ import annotations

import logging
import os
from typing import Any

import pandas as pd

from config.settings import (
    CACHE_DIR,
    DEBUG_BOARD_MAP_OVERRIDES,
    UNIVERSE_1000_EX_750,
    get_debug_tickers,
)
from src.analytics.scoring_engine import (
    apply_grading_and_scoring_matrices,
    compute_risk_return_metrics,
)
from src.data_engine.market_data import (
    download_historical_data_and_compute_returns,
    process_universe_metadata,
)
from src.data_engine.yahoo_fetcher import (
    fetch_nifty_1000_minus_750_universe,
    fetch_nifty_750_universe,
)

logger = logging.getLogger("PortfolioEngine.checkpoints")
EXCLUDED_TICKERS = {"DUMMYHEG.NS", "DUMMYINXGN.NS"}
EXCLUDED_SYMBOL_PATTERN = "GOLDBEES|BAGMANE"

DEFAULT_DEBUG_BOARD_750 = "Nifty Next 50"
DEFAULT_DEBUG_BOARD_1000_EX_750 = "Nifty 1000 ex 750"


def _build_debug_board_map(tickers: list[str], universe: str) -> dict[str, str]:
    default_board = (
        DEFAULT_DEBUG_BOARD_1000_EX_750
        if universe == UNIVERSE_1000_EX_750
        else DEFAULT_DEBUG_BOARD_750
    )
    return {
        t: DEBUG_BOARD_MAP_OVERRIDES.get(t, default_board)
        for t in tickers
    }


def clear_universe_cache(cache_paths: dict[str, str]) -> None:
    for path in cache_paths.values():
        if os.path.exists(path):
            os.remove(path)
            logger.info("[CLI] Removed cache file: %s", path)


def load_or_fetch_universe(
    mode: str,
    universe: str,
    cache_path: str,
) -> tuple[list[str], dict[str, str]]:
    os.makedirs(CACHE_DIR, exist_ok=True)
    if mode == "debug":
        tickers = [t for t in get_debug_tickers(universe) if t not in EXCLUDED_TICKERS]
        board_map = _build_debug_board_map(tickers, universe)
        logger.info(
            "[Debug] Using %d universe-specific debug tickers for [%s].",
            len(tickers),
            universe,
        )
        return tickers, board_map

    if os.path.exists(cache_path):
        logger.info("[Checkpoint] Loading [%s] universe from cache: %s", universe, cache_path)
        df = pd.read_pickle(cache_path)
        raw_tickers = [t for t in df["raw_tickers"].iloc[0] if t not in EXCLUDED_TICKERS]
        return raw_tickers, df["ticker_to_board_map"].iloc[0]

    logger.info("Fetching [%s] universe from live sources...", universe)
    nifty_750_tickers, nifty_750_board_map = fetch_nifty_750_universe()
    if universe == UNIVERSE_1000_EX_750:
        raw_tickers, board_map = fetch_nifty_1000_minus_750_universe(
            nifty_750_tickers=nifty_750_tickers,
        )
    else:
        raw_tickers, board_map = nifty_750_tickers, nifty_750_board_map

    raw_tickers = [t for t in raw_tickers if t not in EXCLUDED_TICKERS]
    pd.to_pickle(
        pd.DataFrame({"raw_tickers": [raw_tickers], "ticker_to_board_map": [board_map]}),
        cache_path,
    )
    logger.info("[Checkpoint] Saved [%s] universe checkpoint. raw_tickers: %d", universe, len(raw_tickers))
    return raw_tickers, board_map


def load_or_compute_metadata(
    raw_tickers: list[str],
    board_map: dict[str, str],
    universe: str,
    classification_map: dict[str, Any],
    cache_path: str,
) -> tuple[list[str], dict[str, Any], dict[str, Any]]:
    if os.path.exists(cache_path):
        logger.info("[Checkpoint] Loading [%s] metadata from cache: %s", universe, cache_path)
        df = pd.read_pickle(cache_path)
        return (
            df["valid_tickers"].iloc[0],
            df["stock_sector_map"].iloc[0],
            df["stock_metadata_map"].iloc[0],
        )

    logger.info("Processing [%s] metadata & financial statements...", universe)
    valid_tickers, sector_map, metadata_map = process_universe_metadata(
        raw_tickers=raw_tickers,
        ticker_to_board_map=board_map,
        universe=universe,
        classification_map=classification_map,
    )
    pd.to_pickle(
        pd.DataFrame(
            {
                "valid_tickers": [valid_tickers],
                "stock_sector_map": [sector_map],
                "stock_metadata_map": [metadata_map],
            }
        ),
        cache_path,
    )
    logger.info("[Checkpoint] Saved [%s] metadata checkpoint.", universe)
    return valid_tickers, sector_map, metadata_map


def load_or_compute_scores(
    valid_tickers: list[str],
    sector_map: dict[str, Any],
    metadata_map: dict[str, Any],
    universe: str,
    returns_cache: str,
    scores_cache: str,
) -> pd.DataFrame:
    if os.path.exists(scores_cache):
        logger.info("[Checkpoint] Loading [%s] scored results from cache: %s", universe, scores_cache)
        scored = pd.read_csv(scores_cache)
    else:
        if os.path.exists(returns_cache):
            logger.info("[Checkpoint] Loading [%s] returns from cache: %s", universe, returns_cache)
            ret_df = pd.read_pickle(returns_cache)
            daily_returns = ret_df["daily_returns"].iloc[0]
            n500_returns = ret_df["n500_returns"].iloc[0]
            n500_variance = ret_df["n500_variance"].iloc[0]
            n500_annual = ret_df["n500_actual_return_annual"].iloc[0]
            sector_matrix = ret_df["sector_returns_matrix"].iloc[0]
        else:
            logger.info("Downloading [%s] historical data and computing returns matrix...", universe)
            (
                daily_returns,
                n500_returns,
                n500_variance,
                n500_annual,
                sector_matrix,
            ) = download_historical_data_and_compute_returns(
                valid_tickers,
                sector_map,
                universe=universe,
            )
            pd.to_pickle(
                pd.DataFrame(
                    {
                        "daily_returns": [daily_returns],
                        "n500_returns": [n500_returns],
                        "n500_variance": [n500_variance],
                        "n500_actual_return_annual": [n500_annual],
                        "sector_returns_matrix": [sector_matrix],
                    }
                ),
                returns_cache,
            )
            logger.info("[Checkpoint] Saved [%s] historical returns checkpoint.", universe)

        logger.info("Running [%s] risk/return calculation and grading engine...", universe)
        raw_results = compute_risk_return_metrics(
            valid_tickers=valid_tickers,
            daily_returns=daily_returns,
            n500_returns=n500_returns,
            n500_variance=n500_variance,
            n500_actual_return_annual=n500_annual,
            sector_returns_matrix=sector_matrix,
            stock_metadata_map=metadata_map,
        )
        scored = apply_grading_and_scoring_matrices(raw_results)
        scored.to_csv(scores_cache, index=False)
        logger.info("[Checkpoint] Saved [%s] scored results checkpoint.", universe)

    if "Ticker" in scored.columns:
        scored = scored[~scored["Ticker"].str.contains(EXCLUDED_SYMBOL_PATTERN, case=False, na=False)]
    return scored