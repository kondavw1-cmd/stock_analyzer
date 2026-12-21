from __future__ import annotations

import logging
from typing import Any

import pandas as pd

from config.settings import UNIVERSE_750
from src.analytics.action_history import process_action_history
from src.db.database import save_dataframe_to_sql
from src.db.supabase_storage import export_and_upload_report_and_prune
from src.notifications.notifications import (
    notify_pipeline_status,
    send_filtered_table_notifications,
)
from src.pipeline.momentum_snapshots import compute_and_save_momentum_snapshots

logger = logging.getLogger("PortfolioEngine.sync_and_notify")

OPEN_JOURNAL_TABLE = "open_partial_journal"
CLOSED_JOURNAL_TABLE = "closed_journal"
ACTION_HISTORY_TABLE = "action_history_last_week_11m"
UNIVERSE_750_SCORES_TABLE = "universe_of_750_stocks_scores"


def export_report_to_storage(
    skip_upload: bool,
    universe: str,
    df_scored_results: pd.DataFrame,
    universe_df: pd.DataFrame,
    open_journal_df: pd.DataFrame,
    closed_journal_df: pd.DataFrame,
) -> str:
    if skip_upload:
        logger.info("Skipping upload (--skip-upload flag active).")
        return "Upload report to Supabase Storage is Skipped"

    logger.info("Uploading report for [%s] to Supabase Storage...", universe)
    upload_status = export_and_upload_report_and_prune(
        df_scored_results=df_scored_results,
        universe_750_df=universe_df,
        open_journal_df=open_journal_df,
        closed_journal_df=closed_journal_df,
        universe=universe,
    )
    return (
        "✅ Upload report to Supabase Storage is SUCCESS"
        if upload_status
        else "❌ Upload report to Supabase Storage is FAILED"
    )


def sync_outputs_and_snapshots(
    supabase: Any,
    skip_db: bool,
    skip_momentum: bool,
    universe: str,
    scores_table: str,
    run_date: str,
    ranking_mode: str,
    min_leader_score: float,
    df_scored_results: pd.DataFrame,
    universe_df: pd.DataFrame,
    open_journal_df: pd.DataFrame,
    closed_journal_df: pd.DataFrame,
) -> pd.DataFrame:
    updated_universe_df = universe_df

    if not skip_db:
        logger.info("Syncing processed dataframes for [%s] to Supabase...", universe)

        if universe == UNIVERSE_750 and not updated_universe_df.empty:
            updated_universe_df, action_history_df = process_action_history(
                current_df=updated_universe_df,
                universe_table=UNIVERSE_750_SCORES_TABLE,
                history_table=ACTION_HISTORY_TABLE,
            )
            if not action_history_df.empty:
                logger.info(
                    "Saving %d monthly last-week history rows to %s...",
                    len(action_history_df),
                    ACTION_HISTORY_TABLE,
                )

                save_dataframe_to_sql(action_history_df, ACTION_HISTORY_TABLE, run_date)

        if not updated_universe_df.empty:
            logger.info(
                "Saving %d universe score rows to '%s'...",
                len(updated_universe_df),
                scores_table,
            )
            save_dataframe_to_sql(updated_universe_df, scores_table, run_date)

        if not open_journal_df.empty:
            logger.info(
                "Saving %d open journal rows to '%s'...",
                len(open_journal_df),
                OPEN_JOURNAL_TABLE,
            )
            save_dataframe_to_sql(open_journal_df, OPEN_JOURNAL_TABLE, run_date)
        if not closed_journal_df.empty:
            logger.info(
                "Saving %d closed journal rows to '%s'...",
                len(closed_journal_df),
                CLOSED_JOURNAL_TABLE,
            )
            save_dataframe_to_sql(closed_journal_df, CLOSED_JOURNAL_TABLE, run_date)
    else:
        logger.info("Skipping Supabase DB sync (--skip-db enabled).")

    if skip_momentum:
        logger.info("Skipping 4-tier momentum snapshots (--skip-momentum enabled).")
        return updated_universe_df

    try:
        compute_and_save_momentum_snapshots(
            supabase=supabase,
            df_scored=df_scored_results,
            run_date=run_date,
            universe=universe,
            ranking_mode=ranking_mode,
            min_leader_score=min_leader_score,
            save_to_db=not skip_db,
        )
    except Exception as exc:
        logger.error("Failed to compute/save momentum snapshots: %s", exc, exc_info=True)

    return updated_universe_df


def dispatch_completion_notifications(
    skip_notifications: bool,
    mode: str,
    universe: str,
    run_date: str,
    upload_status_msg: str,
    df_scored_results: pd.DataFrame,
    universe_df: pd.DataFrame,
    open_journal_df: pd.DataFrame,
    closed_journal_df: pd.DataFrame,
) -> None:
    if skip_notifications:
        logger.info("Skipping notifications (--skip-notifications enabled).")
        return

    success_message = (
        f"Successfully completed EOD pipeline run for {run_date} "
        f"({mode.upper()} mode, universe={universe}).\n"
        f"Processed {len(df_scored_results)} valid tickers.\n"
        f"{upload_status_msg}".strip()
    )
    notify_pipeline_status(status="SUCCESS", details=success_message, is_error=False)

    allowed_symbols: set[str] | None = None
    if not universe_df.empty and "Instrument" in universe_df.columns:
        allowed_symbols = set(universe_df["Instrument"].dropna().astype(str))
    elif not df_scored_results.empty and "Instrument" in df_scored_results.columns:
        allowed_symbols = set(df_scored_results["Instrument"].dropna().astype(str))

    send_filtered_table_notifications(
        open_df=open_journal_df,
        closed_df=closed_journal_df,
        universe_df=universe_df,
        universe=universe,
        allowed_symbols=allowed_symbols,
    )