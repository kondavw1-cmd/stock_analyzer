import argparse

from config.settings import (
    CURRENT_RUN_DATE,
    DEFAULT_UNIVERSE,
    SUPPORTED_UNIVERSES,
)


def parse_arguments():
    """Parses command-line arguments for pipeline control."""
    parser = argparse.ArgumentParser(description="Stock Analysis & Portfolio Engine")

    parser.add_argument(
        "--skip-upload",
        action="store_true",
        help="Skip upload reports to supabase storage during execution",
    )

    print("[INFO] PortfolioEngine: Starting pipeline execution...")
    parser.add_argument(
        "--mode",
        type=str,
        choices=["debug", "full"],
        default="debug",
        help="Execution mode: 'debug' uses a minimal 10-stock list, 'full' runs the selected universe.",
    )
    parser.add_argument(
        "--universe",
        type=str,
        choices=list(SUPPORTED_UNIVERSES),
        default=DEFAULT_UNIVERSE,
        help=(
            "Target stock universe: 'nifty_750' (default) or "
            "'nifty_1000_ex_750' (Nifty 1000 minus Nifty 750)."
        ),
    )
    parser.add_argument(
        "--clear-cache",
        action="store_true",
        help="Clear all intermediate cache files in data/cache/ before starting.",
    )
    parser.add_argument(
        "--skip-db",
        action="store_true",
        help="Skip syncing computed dataframes to Supabase PostgreSQL.",
    )
    parser.add_argument(
        "--skip-notifications",
        action="store_true",
        help="Skip sending Discord webhooks and email alerts.",
    )
    parser.add_argument(
        "--run-date",
        type=str,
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
        type=float,
        default=55.0,
        help="Minimum leadership_score gate for LEADER status (default: 55.0).",
    )
    parser.add_argument(
        "--skip-momentum",
        action="store_true",
        help="Skip building and persisting 4-tier hierarchy momentum snapshots.",
    )
    return parser.parse_args()