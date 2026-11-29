import argparse
import logging
import sys
import time
from pathlib import Path
import traceback

# Ensure project root is in sys.path when executed directly
project_root = Path(__file__).resolve().parent.parent.parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

import numpy as np
import pandas as pd
import yfinance as yf

from src.utils.notifications import notify_pipeline_status, send_grouped_price_alerts
from src.utils.supabase_client import get_supabase_client

# --- CONFIGURE STRUCTURED LOGGING ---
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s (%(filename)s:%(lineno)d): %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("price_monitor")


def _extract_symbol_df(batch_data: pd.DataFrame, yf_sym: str, total_tickers: int) -> pd.DataFrame | None:
    if batch_data is None or batch_data.empty:
        return None
    if total_tickers == 1:
        return batch_data
    if isinstance(batch_data.columns, pd.MultiIndex):
        if yf_sym in batch_data.columns.get_level_values(0):
            return batch_data[yf_sym]
    elif yf_sym in batch_data.columns:
        return batch_data[yf_sym]
    return None


def _compute_daily_metrics(df: pd.DataFrame | None) -> tuple[float | None, dict[str, float] | None]:
    if df is None or df.empty or "Close" not in df.columns:
        return None, None

    close_series = df["Close"].dropna()
    if len(close_series) < 26:
        return None, None

    current_close = float(close_series.iloc[-1])
    emas = {
        "EMA_5": float(close_series.ewm(span=5, adjust=False).mean().iloc[-1]),
        "EMA_13": float(close_series.ewm(span=13, adjust=False).mean().iloc[-1]),
        "EMA_26": float(close_series.ewm(span=26, adjust=False).mean().iloc[-1]),
    }
    return current_close, emas


def run_daily_monitors() -> None:
    """
    Runs daily (1d) checks:
    - Open positions: Stop-loss breach + alert when daily price is below ANY of EMA 5 / 13 / 26
    - Universe (+ADD): True historical ATH breakouts
    """
    start_time = time.time()
    logger.info("==================================================")
    logger.info("Starting DAILY price monitoring check (1d)...")
    logger.info("==================================================")

    supabase = get_supabase_client()
    stats = {
        "positions_checked": 0,
        "sl_triggered": 0,
        "ema_triggered": 0,
        "universe_checked": 0,
        "ath_triggered": 0,
    }

    # --- 1. COLLECT TICKERS FROM SUPABASE ---
    logger.info("Fetching open positions and universe watchlist from Supabase...")
    try:
        open_response = supabase.table("open_partial_journal").select("*").execute()
        open_df = pd.DataFrame(open_response.data) if open_response.data else pd.DataFrame()

        open_positions: dict[str, dict[str, float]] = {}
        if not open_df.empty:
            for _, row in open_df.iterrows():
                raw_inst = str(row.get("Instrument", "")).strip()
                if not raw_inst:
                    continue
                clean_ticker = raw_inst.replace(".NS", "").upper()
                avg_cost = float(row.get("Avg. cost") or 0.0)
                raw_sl = row.get("Defined SL [RISK]")
                defined_sl = float(raw_sl) if pd.notnull(raw_sl) and raw_sl != "" else avg_cost * 0.95
                open_positions[clean_ticker] = {
                    "avg_cost": avg_cost,
                    "defined_sl": defined_sl,
                }
        logger.info("Loaded %d open positions from 'open_partial_journal'.", len(open_positions))

        universe_response = (
            supabase.table("universe_of_750_stocks_scores")
            .select("Instrument")
            .eq("ACTION", "+ADD")
            .execute()
        )
        universe_tickers: list[str] = []
        if universe_response.data:
            for row in universe_response.data:
                raw_inst = str(row.get("Instrument", "")).strip()
                if not raw_inst:
                    continue
                universe_tickers.append(raw_inst.replace(".NS", "").upper())
        logger.info("Loaded %d universe watchlist stocks with '+ADD' status.", len(universe_tickers))

    except Exception as db_err:
        logger.error("Failed to fetch data from Supabase: %s", db_err, exc_info=True)
        return

    all_unique_tickers = sorted(set(open_positions.keys()) | set(universe_tickers))
    if not all_unique_tickers:
        logger.warning("No active stocks found across journals or universe to monitor. Exiting.")
        return

    tickers_yf = [f"{ticker}.NS" for ticker in all_unique_tickers]
    logger.info("Preparing daily batch download for %d unique instrument(s)...", len(tickers_yf))

    try:
        # --- 2. BATCH DAILY DOWNLOAD (for Daily LTP, Daily EMAs 5/13/26, and ATH) ---
        download_start = time.time()
        batch_data = yf.download(
            tickers=tickers_yf,
            period="1y",
            interval="1d",
            group_by="ticker",
            auto_adjust=False,
            threads=True,
            progress=False,
        )
        logger.info("Daily batch download completed in %.2f seconds.", time.time() - download_start)

        daily_metrics_by_ticker: dict[str, tuple[float | None, dict[str, float] | None, float | None]] = {}
        for ticker in all_unique_tickers:
            yf_sym = f"{ticker}.NS"
            sym_df = _extract_symbol_df(batch_data, yf_sym, len(tickers_yf))
            current_close, emas = _compute_daily_metrics(sym_df)
            daily_high = None
            if sym_df is not None and not sym_df.empty and "High" in sym_df.columns:
                high_series = sym_df["High"].dropna()
                if not high_series.empty:
                    daily_high = float(high_series.max())
            daily_metrics_by_ticker[ticker] = (current_close, emas, daily_high)

        sl_alerts: list[dict] = []
        ema_alerts: list[dict] = []
        ath_alerts: list[dict] = []

        # --- 3. EVALUATE OPEN POSITIONS (Stop-Loss & Below ANY Daily EMA) ---
        logger.info("--- Evaluating Open Positions (Daily Stop-Loss & Any Daily EMA 5/13/26) ---")
        for ticker, meta in open_positions.items():
            stats["positions_checked"] += 1
            current_close, emas, _ = daily_metrics_by_ticker.get(ticker, (None, None, None))

            if current_close is None or emas is None:
                logger.warning("[%s] Insufficient daily historical data or empty dataframe.", ticker)
                continue

            defined_sl = meta["defined_sl"]
            logger.info(
                "Position -> %s: Close=₹%.2f | SL=₹%.2f | D-EMA5=₹%.2f | D-EMA13=₹%.2f | D-EMA26=₹%.2f",
                ticker,
                current_close,
                defined_sl,
                emas["EMA_5"],
                emas["EMA_13"],
                emas["EMA_26"],
            )

            # A. Stop-Loss Breach
            if current_close <= defined_sl:
                logger.warning(
                    "🚨 SL ALERT [%s]: Daily close (₹%.2f) <= SL (₹%.2f)",
                    ticker,
                    current_close,
                    defined_sl,
                )
                stats["sl_triggered"] += 1
                diff_pct = ((current_close - defined_sl) / defined_sl * 100) if defined_sl else 0.0
                sl_alerts.append(
                    {
                        "Ticker": ticker,
                        "LTP": round(current_close, 2),
                        "SL": round(defined_sl, 2),
                        "Diff%": round(diff_pct, 2),
                    }
                )

            # B. Below ANY ONE Daily EMA (5, 13, or 26) — include exact value per breached EMA
            breached_items = [
                (short_lbl, val)
                for short_lbl, val in (
                    ("E5", emas["EMA_5"]),
                    ("E13", emas["EMA_13"]),
                    ("E26", emas["EMA_26"]),
                )
                if current_close < val
            ]
            if breached_items:
                breached_detail = ", ".join(f"{lbl}:{val:.2f}" for lbl, val in breached_items)
                logger.warning(
                    "🚨 EMA ALERT [%s]: Daily close (₹%.2f) below %s",
                    ticker,
                    current_close,
                    breached_detail,
                )
                stats["ema_triggered"] += 1
                ema_alerts.append(
                    {
                        "Ticker": ticker,
                        "LTP": round(current_close, 2),
                        "Breached EMAs": breached_detail,
                    }
                )

        # --- 4. EVALUATE TRUE HISTORICAL ATH BREAKOUTS (Universe +ADD) ---
        logger.info("--- Evaluating Universe Watchlist (True Historical ATH Breakouts) ---")
        for ticker in universe_tickers:
            yf_sym = f"{ticker}.NS"
            stats["universe_checked"] += 1
            current_close, _, _ = daily_metrics_by_ticker.get(ticker, (None, None, None))
            if current_close is None:
                continue

            try:
                hist_max = yf.Ticker(yf_sym).history(period="max", auto_adjust=False)
                if hist_max is None or hist_max.empty or "High" not in hist_max.columns:
                    continue
                ath_price = float(hist_max["High"].max())
                if np.isnan(ath_price):
                    continue

                logger.info(
                    "Universe -> %s: Daily Close=₹%.2f | True ATH Ref=₹%.2f",
                    ticker,
                    current_close,
                    ath_price,
                )
                if current_close >= ath_price:
                    logger.warning(
                        "🚨 ATH ALERT [%s]: Daily close (₹%.2f) >= True ATH (₹%.2f)",
                        ticker,
                        current_close,
                        ath_price,
                    )
                    stats["ath_triggered"] += 1
                    ath_alerts.append(
                        {
                            "Ticker": ticker,
                            "LTP": round(current_close, 2),
                            "ATH": round(ath_price, 2),
                        }
                    )
            except Exception as ath_err:
                logger.debug("Error checking historical ATH for %s: %s", ticker, ath_err)

        # --- 5. DISPATCH GROUPED TABLE ALERTS ---
        send_grouped_price_alerts(
            sl_alerts=sl_alerts,
            ema_alerts=ema_alerts,
            ath_alerts=ath_alerts,
        )
    except Exception as e:
        logger.error("Critical error during daily batch processing: %s", e, exc_info=True)

    elapsed_time = time.time() - start_time
    logger.info("==================================================")
    logger.info("Daily Price Monitoring Summary:")
    logger.info(" • Open Positions Scanned : %d", stats["positions_checked"])
    logger.info(" • Stop-Loss Breaches     : %d", stats["sl_triggered"])
    logger.info(" • Any-EMA Alerts         : %d", stats["ema_triggered"])
    logger.info(" • Universe Stocks Scanned: %d", stats["universe_checked"])
    logger.info(" • ATH Breakouts Detected : %d", stats["ath_triggered"])
    logger.info(" • Total Execution Time   : %.2f seconds", elapsed_time)
    logger.info("==================================================")


def main() -> None:
    try:
        run_daily_monitors()
    except Exception as e:
        error_trace = traceback.format_exc()
        logger.error(f"[Error] Daily price monitor failed: {e}\n{error_trace}", exc_info=True)
        notify_pipeline_status(
            status="FAILURE",
            details=f"Daily Price Monitor Error: {e}\n\nTraceback:\n{error_trace[:3500]}",
            is_error=True,
        )
        raise

if __name__ == "__main__":
    main()