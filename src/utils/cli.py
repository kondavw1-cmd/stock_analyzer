from __future__ import annotations

import argparse
from datetime import datetime

from config.settings import (
    CURRENT_RUN_DATE,
    DEFAULT_UNIVERSE,
    SUPPORTED_UNIVERSES,
)


def _valid_run_date(value: str) -> str:
    try:
        datetime.strptime(value.strip(), "%Y-%m-%d")
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Invalid --run-date '{value}'; expected YYYY-MM-DD.") from exc
    return value.strip()


def _valid_leader_score(value: str) -> float:
    score = float(value)
    if not (0.0 <= score <= 100.0):
        raise argparse.ArgumentTypeError("--min-leader-score must be between 0.0 and 100.0.")
    return score


def parse_arguments() -> argparse.Namespace:
    """Parses command-line arguments for pipeline control."""
    parser = argparse.ArgumentParser(description="Stock Analysis & Portfolio Engine")

    parser.add_argument(
        "--skip-upload",
        action="store_true",
        help="Skip uploading reports to Supabase Storage during execution.",
    )
    parser.add_argument(
        "--mode",
        type=str,
        choices=["debug", "full"],
        default="debug",
        help="Execution mode: 'debug' uses a minimal 10-stock list, 'full' runs the selected universe.",
    )
    parser.add_argument(
        "--universe",
        default="all",
        choices=["all", "both", "nifty_750", "nifty_1000_ex_750"],
        help="Universe to run: 'all'/'both' (sequentially), 'nifty_750', or 'nifty_1000_ex_750'.",
    )
    parser.add_argument(
        "--continue-on-error",
        action="store_true",
        help="When running multiple universes sequentially, log failures and continue to the next universe.",
    )
    parser.add_argument(
        "--clear-cache",
        action="store_true",
        help="Clear all intermediate cache files in data/cache/ before starting.",
    )
    parser.add_argument(
        "--skip-db",
        action="store_true",
        help="Skip syncing computed DataFrames to Supabase PostgreSQL.",
    )
    parser.add_argument(
        "--skip-notifications",
        action="store_true",
        help="Skip sending Discord webhooks and email alerts.",
    )
    parser.add_argument(
        "--run-date",
        type=_valid_run_date,
        default=CURRENT_RUN_DATE,
        help="Run date (YYYY-MM-DD); anchors momentum snapshots to that week's Friday.",
    )
    parser.add_argument(
        "--ranking-mode",
        type=str,
        choices=["weighted_count", "count_first"],
        default="weighted_count",
        help="Momentum leadership ranking mode (default: weighted_count).",
    )
    parser.add_argument(
        "--min-leader-score",
        type=_valid_leader_score,
        default=55.0,
        help="Minimum leadership_score gate for LEADER status (0..100, default: 55.0).",
    )
    parser.add_argument(
        "--skip-momentum",
        action="store_true",
        help="Skip building and persisting 4-tier hierarchy momentum snapshots.",
    )
    return parser.parse_args()