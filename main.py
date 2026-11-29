import datetime
import logging
import os
import shutil
import traceback
import warnings
import pandas as pd

from dotenv import load_dotenv

load_dotenv()  # Loads variables from your local .env file

# Suppress all warnings coming from yfinance internals
warnings.filterwarnings("ignore", module="yfinance.*")

from config.settings import (
    ALLOCATION_PCT,
    CURRENT_RUN_DATE,
    DEBUG_TICKERS,
    TOTAL_CAPITAL,
)
from pipeline_hierarchy import (
    attach_4level_hierarchy_to_df,
    fetch_classification_map,
)
from src.analytics.scoring_engine import (
    apply_grading_and_scoring_matrices,
    compute_risk_return_metrics,
)
from src.data_engine.market_data import (
    download_historical_data_and_compute_returns,
    process_universe_metadata,
)
from src.data_engine.tradebook_parser import (
    process_closed_tradebook,
    process_open_partial_tradebook,
)
from src.data_engine.yahoo_fetcher import fetch_nifty_750_universe
from src.utils.action_history import process_action_history
from src.utils.cli import parse_arguments
from src.utils.database import save_dataframe_to_sql
from src.utils.helpers import (
    build_universe_750_scores_df,
    enrich_closed_journal_df,
    enrich_open_journal_df,
    ensure_universe_ranking_columns,
)
from src.utils.momentum import (
    REQUIRED_SNAPSHOT_COLUMNS,
    build_weekly_hierarchy_snapshots,
    fetch_previous_week_snapshots,
    select_required_snapshot_columns,
)
from src.utils.notifications import (
    notify_pipeline_status,
    # After your dataframes are processed and synced to Supabase:
    send_filtered_table_notifications,
)
from src.utils.supabase_client import get_supabase_client
from src.utils.supabase_storage import export_and_upload_report_and_prune

from config.corporate_actions import apply_corporate_actions

supabase = get_supabase_client()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler()],
)

logger = logging.getLogger("PortfolioEngine")

CACHE_DIR = "data/cache"
UNIVERSE_CACHE = os.path.join(CACHE_DIR, "checkpoint_universe.pkl")
METADATA_CACHE = os.path.join(CACHE_DIR, "checkpoint_metadata.pkl")
RETURNS_CACHE = os.path.join(CACHE_DIR, "checkpoint_returns.pkl")
SCORES_CACHE = os.path.join(CACHE_DIR, "checkpoint_scored_results.csv")
MOMENTUM_TABLE = "hierarchy_momentum_history"

def _compute_and_save_momentum_snapshots(
    df_scored: pd.DataFrame,
    run_date: str,
    ranking_mode: str = "weighted_count",
    min_leader_score: float = 55.0,
    save_to_db: bool = True,
) -> pd.DataFrame:
    """Builds 4-tier weekly momentum snapshots with WoW deltas and persists only required columns."""
    if df_scored is None or df_scored.empty:
        logger.warning("Scored DataFrame is empty; skipping 4-tier momentum snapshots.")
        return pd.DataFrame(columns=REQUIRED_SNAPSHOT_COLUMNS)

    logger.info("Fetching prior Friday snapshot from '%s' for WoW deltas...", MOMENTUM_TABLE)
    prev_week_df = fetch_previous_week_snapshots(
        supabase=supabase,
        run_date=run_date,
        table_name=MOMENTUM_TABLE,
    )

    logger.info(
        "Building 4-tier hierarchy momentum snapshots (run_date=%s, mode=%s, min_leader_score=%.1f)...",
        run_date,
        ranking_mode,
        min_leader_score,
    )
    momentum_df = build_weekly_hierarchy_snapshots(
        df_scored=df_scored,
        prior_snapshots_df=prev_week_df,
        ref_date=run_date,
        include_leadership=True,
        ranking_mode=ranking_mode,
        min_leader_score=min_leader_score,
    )
    momentum_df = select_required_snapshot_columns(momentum_df)

    if momentum_df.empty:
        logger.warning("No 4-tier momentum snapshot rows generated; nothing to save.")
        return momentum_df

    if save_to_db:
        logger.info("Saving %d 4-tier momentum rows to '%s'...", len(momentum_df), MOMENTUM_TABLE)
        save_dataframe_to_sql(momentum_df, MOMENTUM_TABLE, run_date)
    else:
        logger.info("Skipping DB write for %d 4-tier momentum rows.", len(momentum_df))

    return momentum_df


def main():
    args = parse_arguments()
    run_date = getattr(args, "run_date", None) or CURRENT_RUN_DATE
    ranking_mode = getattr(args, "ranking_mode", None) or "weighted_count"
    min_leader_score = float(getattr(args, "min_leader_score", None) or 55.0)
    skip_momentum = bool(getattr(args, "skip_momentum", False))

    logger.info("=========================================================")
    logger.info(f"Initializing Portfolio Engine | Mode: {args.mode.upper()}")
    logger.info("=========================================================")

    # Handle cache clearing if requested
    if args.clear_cache and os.path.exists(CACHE_DIR):
        shutil.rmtree(CACHE_DIR)
        logger.info("[CLI] Cleared intermediate cache directory: data/cache/")

    os.makedirs(CACHE_DIR, exist_ok=True)

    try:
        logger.info("=====================================================================")
        logger.info("STEP 1. Fetch Universe & Board Map (Debug vs Full)")
        logger.info("=====================================================================")
        excluded_tickers = {"DUMMYHEG.NS", "DUMMYINXGN.NS"}
        extra_tickers = ["SSWL.NS", "TFCILTD.NS", 'ANTELOPUS.NS', 'DEEPINDS.NS', 'IOLCP.NS', 'IRISDOREME.NS', 'NELCO.NS', 'SHANTIGEAR.NS', 'UNIPARTS.NS', 'MANINDS.NS', 'RISHABH.NS', 'SEAMECLTD.NS']

        if args.mode == "debug":
            logger.info(f"Using DEBUG ticker list ({len(DEBUG_TICKERS)} stocks) for rapid testing.")
            raw_tickers = DEBUG_TICKERS
            ticker_to_board_map = {
                t: ("Nifty 50" if t in ["RELIANCE.NS", "TCS.NS", "HDFCBANK.NS"] else "Nifty Next 50")
                for t in raw_tickers
            }
        else:
            if os.path.exists(UNIVERSE_CACHE):
                logger.info("[Checkpoint] Loading Nifty 750 universe from cache...")
                universe_cache_df = pd.read_pickle(UNIVERSE_CACHE)
                cached_raw = universe_cache_df["raw_tickers"].iloc[0]
                raw_tickers = [t for t in cached_raw if t not in excluded_tickers]
                ticker_to_board_map = universe_cache_df["ticker_to_board_map"].iloc[0]
            else:
                logger.info("Fetching Nifty 750 universe from live sources...")
                raw_tickers, ticker_to_board_map = fetch_nifty_750_universe()
                raw_tickers = [t for t in raw_tickers if t not in excluded_tickers]
                raw_tickers = list(dict.fromkeys(raw_tickers + extra_tickers))
                pd.to_pickle(
                    pd.DataFrame(
                        {"raw_tickers": [raw_tickers], "ticker_to_board_map": [ticker_to_board_map]}
                    ),
                    UNIVERSE_CACHE,
                )
                logger.info(f"[Checkpoint] Saved universe checkpoint. raw_tickers: {len(raw_tickers)}")

        logger.info("=====================================================================")
        logger.info("STEP 2. Process Metadata & Financial Statements")
        logger.info("=====================================================================")
        if os.path.exists(METADATA_CACHE):
            logger.info("[Checkpoint] Loading metadata and financial statements from cache...")
            meta_cache_df = pd.read_pickle(METADATA_CACHE)
            valid_tickers = meta_cache_df["valid_tickers"].iloc[0]
            stock_sector_map = meta_cache_df["stock_sector_map"].iloc[0]
            stock_metadata_map = meta_cache_df["stock_metadata_map"].iloc[0]
        else:
            logger.info("Processing metadata & financial statements...")
            valid_tickers, stock_sector_map, stock_metadata_map = process_universe_metadata(
                raw_tickers, ticker_to_board_map
            )
            pd.to_pickle(
                pd.DataFrame({
                    "valid_tickers": [valid_tickers],
                    "stock_sector_map": [stock_sector_map],
                    "stock_metadata_map": [stock_metadata_map],
                }),
                METADATA_CACHE,
            )
            logger.info("[Checkpoint] Saved metadata checkpoint.")

        logger.info("=====================================================================")
        logger.info("Step 3. Download Historical Data & Compute Returns")
        logger.info("=====================================================================")
        if os.path.exists(RETURNS_CACHE):
            logger.info("[Checkpoint] Loading historical returns matrix from cache...")
            ret_cache_df = pd.read_pickle(RETURNS_CACHE)
            daily_returns = ret_cache_df["daily_returns"].iloc[0]
            n500_returns = ret_cache_df["n500_returns"].iloc[0]
            n500_variance = ret_cache_df["n500_variance"].iloc[0]
            n500_actual_return_annual = ret_cache_df["n500_actual_return_annual"].iloc[0]
            sector_returns_matrix = ret_cache_df["sector_returns_matrix"].iloc[0]
        else:
            logger.info("Downloading historical data and computing returns matrix...")
            (
                daily_returns,
                n500_returns,
                n500_variance,
                n500_actual_return_annual,
                sector_returns_matrix,
            ) = download_historical_data_and_compute_returns(valid_tickers, stock_sector_map)
            pd.to_pickle(
                pd.DataFrame({
                    "daily_returns": [daily_returns],
                    "n500_returns": [n500_returns],
                    "n500_variance": [n500_variance],
                    "n500_actual_return_annual": [n500_actual_return_annual],
                    "sector_returns_matrix": [sector_returns_matrix],
                }),
                RETURNS_CACHE,
            )
            logger.info("[Checkpoint] Saved historical returns checkpoint.")

        logger.info("=====================================================================")
        logger.info("STEPS 4 & 5. Risk/Return Calculation & Grading")
        logger.info("=====================================================================")
        if os.path.exists(SCORES_CACHE):
            logger.info("[Checkpoint] Loading scored results from cache...")
            df_scored_results = pd.read_csv(SCORES_CACHE)
        else:
            logger.info("Running risk/return calculation and grading engine...")
            df_results = compute_risk_return_metrics(
                valid_tickers=valid_tickers,
                daily_returns=daily_returns,
                n500_returns=n500_returns,
                n500_variance=n500_variance,
                n500_actual_return_annual=n500_actual_return_annual,
                sector_returns_matrix=sector_returns_matrix,
                stock_metadata_map=stock_metadata_map,
            )
            df_scored_results = apply_grading_and_scoring_matrices(df_results)
            df_scored_results.to_csv(SCORES_CACHE, index=False)
            logger.info("[Checkpoint] Saved scored results checkpoint.")

        df_scored_results = df_scored_results[
            ~df_scored_results["Ticker"].str.contains("GOLDBEES|BAGMANE", case=False, na=False)
        ]

        logger.info("=====================================================================")
        logger.info("STEP 6. Process Tradebook Journals")
        logger.info("=====================================================================")
        tradebook_path = os.path.join("data", "tradebook-DIZ015-EQ.csv")

        open_journal_df = pd.DataFrame()
        closed_journal_df = pd.DataFrame()

        if os.path.exists(tradebook_path):
            logger.info(f"Processing tradebook data from {tradebook_path}...")
            raw_closed_journal = process_closed_tradebook(
                csv_filepath=tradebook_path, segment="delivery", exchange="NSE"
            )
            if raw_closed_journal is not None and not raw_closed_journal.empty:
                symbol_col = "symbol" if "symbol" in raw_closed_journal.columns else "Instrument"
                raw_closed_journal = raw_closed_journal[
                    ~raw_closed_journal[symbol_col].str.contains("GOLDBEES|BAGMANE", case=False, na=False)
                ]
                closed_journal_df = enrich_closed_journal_df(raw_closed_journal, df_scored_results)

            raw_open_journal = process_open_partial_tradebook(
                csv_filepath=tradebook_path,
                total_capital=TOTAL_CAPITAL,
                allocation_pct=ALLOCATION_PCT,
            )
            if raw_open_journal is not None and not raw_open_journal.empty:
                inst_col = "Instrument" if "Instrument" in raw_open_journal.columns else "symbol"
                raw_open_journal = raw_open_journal[
                    ~raw_open_journal[inst_col].str.contains("GOLDBEES|BAGMANE", case=False, na=False)
                ]
                open_journal_df = enrich_open_journal_df(raw_open_journal, df_scored_results)
        else:
            logger.warning(f"Tradebook CSV not found at '{tradebook_path}'. Skipping journals.")

        logger.info("=====================================================================")
        logger.info("Step 7. Build Universe 750 Scores DataFrame & Attach 4-Level Hierarchy")
        logger.info("=====================================================================")

        classification_map = fetch_classification_map(supabase)

        scored_inst_col = "Instrument" if "Instrument" in df_scored_results.columns else "Ticker"
        df_scored_results = attach_4level_hierarchy_to_df(
            df=df_scored_results,
            classification_map=classification_map,
            instrument_col=scored_inst_col,
        )

        universe_750_df = build_universe_750_scores_df(
            df_scored_results=df_scored_results,
            total_capital=TOTAL_CAPITAL,
            allocation_pct=ALLOCATION_PCT,
            open_journal_df=open_journal_df,
        )

        universe_750_df = universe_750_df[
            ~universe_750_df["Instrument"].str.contains(
                "GOLDBEES|BAGMANE", case=False, na=False
            )
        ]

        universe_750_df = attach_4level_hierarchy_to_df(
            df=universe_750_df,
            classification_map=classification_map,
            instrument_col="Instrument",
        )

        universe_750_df = ensure_universe_ranking_columns(
            universe_df=universe_750_df,
            source_scored_df=df_scored_results,
        )

        logger.info("=====================================================================")
        logger.info("STEP 8. Export to Multi-Tab Excel Report & Upload to Supabase Storage")
        logger.info("=====================================================================")
        if not args.skip_upload:
            print("[INFO] PortfolioEngine: Upload report to Supabase Storage...")
            upload_status = export_and_upload_report_and_prune(
                df_scored_results=df_scored_results,
                universe_750_df=universe_750_df,
                open_journal_df=open_journal_df,
                closed_journal_df=closed_journal_df,
            )
            upload_report_and_prune_status = (
                "✅ Upload report to Supabase Storage is SUCCESS"
                if upload_status
                else "❌ Upload report to Supabase Storage is FAILED"
            )
        else:
            print("[INFO] PortfolioEngine: Skipping upload (--skip-upload flag active).")
            upload_report_and_prune_status = "Upload report to Supabase Storage is Skipped"

        logger.info("=====================================================================")
        logger.info("STEP 9. Sync Dataframes to Supabase PostgreSQL (Conditionally)")
        logger.info("=====================================================================")
        if not args.skip_db:
            logger.info("Syncing processed dataframes to Supabase...")

            universe_750_df, action_history_11m_df = process_action_history(
                current_df=universe_750_df,
                universe_table="universe_of_750_stocks_scores",
                history_table="action_history_last_week_11m",
            )

            if not action_history_11m_df.empty:
                logger.info("Saving monthly last-week history to action_history_last_week_11m...")
                save_dataframe_to_sql(action_history_11m_df, "action_history_last_week_11m", run_date)

            logger.info("Saving universe scores to universe_of_750_stocks_scores...")
            save_dataframe_to_sql(universe_750_df, "universe_of_750_stocks_scores", run_date)

            if not open_journal_df.empty:
                save_dataframe_to_sql(open_journal_df, "open_partial_journal", run_date)
            if not closed_journal_df.empty:
                save_dataframe_to_sql(closed_journal_df, "closed_journal", run_date)

            if not skip_momentum:
                try:
                    _compute_and_save_momentum_snapshots(
                        df_scored=df_scored_results,
                        run_date=run_date,
                        ranking_mode=ranking_mode,
                        min_leader_score=min_leader_score,
                        save_to_db=True,
                    )
                except Exception as e:
                    logger.error(f"[Pipeline Error] Failed to save momentum snapshots: {e}", exc_info=True)
            else:
                logger.info("[CLI] Skipping 4-tier momentum snapshots (--skip-momentum enabled).")
        else:
            logger.info("[CLI] Skipping Supabase DB sync (--skip-db enabled).")
            if not skip_momentum:
                try:
                    _compute_and_save_momentum_snapshots(
                        df_scored=df_scored_results,
                        run_date=run_date,
                        ranking_mode=ranking_mode,
                        min_leader_score=min_leader_score,
                        save_to_db=False,
                    )
                except Exception as e:
                    logger.error(f"[Pipeline Error] Failed to compute momentum snapshots: {e}", exc_info=True)

        logger.info("=====================================================================")
        logger.info("STEP 10. Dispatch Success Notifications (Conditionally)")
        logger.info("=====================================================================")
        if not getattr(args, "skip_notifications", False):
            mode_label = getattr(args, "mode", "default").upper()
            success_message = (
                f"Successfully completed EOD pipeline run for {run_date} ({mode_label} mode).\n"
                f"Processed {len(df_scored_results)} valid tickers.\n"
                f"{upload_report_and_prune_status}".strip()
            )
            notify_pipeline_status(status="SUCCESS", details=success_message, is_error=False)

            send_filtered_table_notifications(
                open_df=open_journal_df,
                closed_df=closed_journal_df,
                universe_df=universe_750_df,
            )
        else:
            logger.info("[CLI] Skipping notifications (--skip-notifications enabled).")

        logger.info("=== Execution Complete Successfully ===")
    
    except Exception as e:
        error_trace = traceback.format_exc()
        logger.error(f"[Error] Pipeline failed during execution: {e}\n{error_trace}", exc_info=True)
        if not args.skip_notifications:
            notify_pipeline_status(
                status="FAILURE",
                details=f"Error: {e}\n\nTraceback:\n{error_trace}",
                is_error=True,
            )
        raise

    finally:
        if args.mode == "debug" and os.path.exists(CACHE_DIR):
            shutil.rmtree(CACHE_DIR)
            logger.info("Cleaned up cache directory.")


if __name__ == "__main__":
    main()