from __future__ import annotations

import logging
from typing import Any

from src.analytics.pipeline_hierarchy import fetch_classification_map
from src.pipeline.checkpoints import (
    load_or_compute_metadata,
    load_or_compute_scores,
    load_or_fetch_universe,
)
from src.pipeline.journals import load_and_enrich_journals
from src.pipeline.logging_utils import StageTimer, log_stage
from src.pipeline.sync_and_notify import (
    dispatch_completion_notifications,
    export_report_to_storage,
    sync_outputs_and_snapshots,
)
from src.pipeline.universe_builder import build_universe_and_hierarchy

logger = logging.getLogger("PortfolioEngine.runner")


def run_eod_pipeline(
    args: Any,
    supabase: Any,
    run_date: str,
    universe: str,
    uni_cfg: dict[str, Any],
    cache_paths: dict[str, str],
) -> None:
    mode = getattr(args, "mode", "default")
    ranking_mode = getattr(args, "ranking_mode", None) or "weighted_count"
    min_leader_score = float(getattr(args, "min_leader_score", None) or 55.0)
    skip_momentum = bool(getattr(args, "skip_momentum", False))
    skip_upload = bool(getattr(args, "skip_upload", False))
    skip_db = bool(getattr(args, "skip_db", False))
    skip_notifications = bool(getattr(args, "skip_notifications", False))
    scores_table = uni_cfg.get("scores_table", "universe_of_750_stocks_scores")

    logger.info("=========================================================")
    logger.info(
        "Initializing Portfolio Engine | Mode: %s | Universe: %s (%s)",
        str(mode).upper(),
        universe,
        uni_cfg.get("label", universe),
    )
    logger.info("=========================================================")

    log_stage(logger, "STEP 1. Fetch Universe & Board Map (Debug vs Full)")
    with StageTimer(logger, "STEP 1"):
        raw_tickers, board_map = load_or_fetch_universe(
            mode=mode,
            universe=universe,
            cache_path=cache_paths["universe"],
        )
        logger.info("[STEP 1] Universe ready: %d tickers, %d board entries.", len(raw_tickers), len(board_map))

    log_stage(logger, "STEP 2. Process Metadata & Financial Statements")
    with StageTimer(logger, "STEP 2"):
        classification_map = fetch_classification_map(supabase)
        valid_tickers, sector_map, metadata_map = load_or_compute_metadata(
            raw_tickers=raw_tickers,
            board_map=board_map,
            universe=universe,
            classification_map=classification_map,
            cache_path=cache_paths["metadata"],
        )
        logger.info(
            "[STEP 2] Metadata ready: %d valid tickers, %d sector mappings.",
            len(valid_tickers),
            len(sector_map),
        )

    log_stage(logger, "STEPS 3–5. Returns, Risk/Return Calculation & Grading")
    with StageTimer(logger, "STEPS 3-5"):
        df_scored_results = load_or_compute_scores(
            valid_tickers=valid_tickers,
            sector_map=sector_map,
            metadata_map=metadata_map,
            universe=universe,
            returns_cache=cache_paths["returns"],
            scores_cache=cache_paths["scored_results"],
        )
        logger.info("[STEPS 3-5] Scored rows after exclusions: %d", len(df_scored_results))

    log_stage(logger, "STEP 6. Process Tradebook Journals")
    with StageTimer(logger, "STEP 6"):
        open_journal_df, closed_journal_df = load_and_enrich_journals(
            df_scored_results=df_scored_results,
        )
        logger.info(
            "[STEP 6] Journals ready: open=%d rows, closed=%d rows.",
            len(open_journal_df),
            len(closed_journal_df),
        )

    log_stage(logger, "STEP 7. Build Universe Scores DataFrame & Attach 4-Level Hierarchy")
    with StageTimer(logger, "STEP 7"):
        df_scored_results, universe_df = build_universe_and_hierarchy(
            df_scored_results=df_scored_results,
            open_journal_df=open_journal_df,
            classification_map=classification_map,
            universe=universe,
        )
        logger.info("[STEP 7] Universe rows built: %d", len(universe_df))

    log_stage(logger, "STEP 8. Export to Multi-Tab Excel Report & Upload to Supabase Storage")
    with StageTimer(logger, "STEP 8"):
        upload_status_msg = export_report_to_storage(
            skip_upload=skip_upload,
            universe=universe,
            df_scored_results=df_scored_results,
            universe_df=universe_df,
            open_journal_df=open_journal_df,
            closed_journal_df=closed_journal_df,
        )
        logger.info("[STEP 8] %s", upload_status_msg)
    
    log_stage(logger, "STEP 9. Sync Dataframes to Supabase PostgreSQL (Conditionally)")
    with StageTimer(logger, "STEP 9"):
        universe_df = sync_outputs_and_snapshots(
            supabase=supabase,
            skip_db=skip_db,
            skip_momentum=skip_momentum,
            universe=universe,
            scores_table=scores_table,
            run_date=run_date,
            ranking_mode=ranking_mode,
            min_leader_score=min_leader_score,
            df_scored_results=df_scored_results,
            universe_df=universe_df,
            open_journal_df=open_journal_df,
            closed_journal_df=closed_journal_df,
        )

    log_stage(logger, "STEP 10. Dispatch Success Notifications (Conditionally)")
    with StageTimer(logger, "STEP 10"):
        dispatch_completion_notifications(
            skip_notifications=skip_notifications,
            mode=str(mode),
            universe=universe,
            run_date=run_date,
            upload_status_msg=upload_status_msg,
            df_scored_results=df_scored_results,
            universe_df=universe_df,
            open_journal_df=open_journal_df,
            closed_journal_df=closed_journal_df,
        )

    logger.info("=== Execution Complete Successfully ===")