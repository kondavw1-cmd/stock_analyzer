from __future__ import annotations

import logging
import traceback
import warnings
from typing import Any

from dotenv import load_dotenv

from config.corporate_actions import apply_corporate_actions  # noqa: F401
from config.settings import (
    CURRENT_RUN_DATE,
    UNIVERSE_1000_EX_750,
    UNIVERSE_750,
    get_cache_paths,
    get_universe_config,
    normalize_universe,
)
from src.db.supabase_client import get_supabase_client
from src.notifications.notifications import notify_pipeline_status
from src.pipeline.checkpoints import clear_universe_cache
from src.pipeline.runner import run_eod_pipeline
from src.utils.cli import parse_arguments

logger = logging.getLogger("PortfolioEngine")

SEQUENTIAL_UNIVERSES: tuple[str, ...] = (UNIVERSE_750, UNIVERSE_1000_EX_750)


def resolve_target_universes(raw_universe: str | None) -> list[str]:
    token = (raw_universe or "all").strip().lower().replace("-", "_")
    if token in {"all", "both", "sequential"}:
        return list(SEQUENTIAL_UNIVERSES)
    return [normalize_universe(token)]


def main() -> None:
    load_dotenv()
    warnings.filterwarnings("ignore", module="yfinance.*")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[logging.StreamHandler()],
    )

    args = parse_arguments()
    run_date = getattr(args, "run_date", None) or CURRENT_RUN_DATE
    continue_on_error = bool(getattr(args, "continue_on_error", False))
    skip_notifications = bool(getattr(args, "skip_notifications", False))
    target_universes = resolve_target_universes(getattr(args, "universe", "all"))

    supabase = get_supabase_client()
    failures: list[tuple[str, str]] = []

    for idx, universe in enumerate(target_universes, start=1):
        uni_cfg = get_universe_config(universe)
        cache_paths = get_cache_paths(universe)

        logger.info(
            "=== [%d/%d] Running universe: %s (%s) ===",
            idx,
            len(target_universes),
            universe,
            uni_cfg.get("label", universe),
        )

        if getattr(args, "clear_cache", False):
            clear_universe_cache(cache_paths)

        try:
            run_eod_pipeline(
                args=args,
                supabase=supabase,
                run_date=run_date,
                universe=universe,
                uni_cfg=uni_cfg,
                cache_paths=cache_paths,
            )
        except Exception as exc:
            error_trace = traceback.format_exc()
            logger.error(
                "[Error] Pipeline failed for universe=%s: %s\n%s",
                universe,
                exc,
                error_trace,
                exc_info=True,
            )
            if not skip_notifications:
                notify_pipeline_status(
                    status="FAILURE",
                    details=f"Universe: {universe}\nError: {exc}\n\nTraceback:\n{error_trace}",
                    is_error=True,
                )
            failures.append((universe, str(exc)))
            if not continue_on_error:
                raise

    if failures:
        summary = "; ".join(f"{u}: {msg}" for u, msg in failures)
        raise RuntimeError(f"One or more universes failed: {summary}")


if __name__ == "__main__":
    main()