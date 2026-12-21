from __future__ import annotations

import argparse
import calendar
import logging
import os
import sys
import traceback
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.monitors.runner import run_monitor_pipeline
from src.notifications.notifications import notify_pipeline_status

IST = ZoneInfo("Asia/Kolkata")


def _configure_logging() -> logging.Logger:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s (%(filename)s:%(lineno)d): %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)],
        force=True,
    )
    return logging.getLogger("monitor_cli")


def _parse_holidays(raw: str | None) -> set[date]:
    if not raw:
        return set()
    return {
        date.fromisoformat(token.strip())
        for token in raw.split(",")
        if token.strip()
    }


def _is_trading_day(d: date, holidays: set[date]) -> bool:
    return d.weekday() < 5 and d not in holidays


def _last_working_day_of_month(d: date, holidays: set[date]) -> date:
    last_day = calendar.monthrange(d.year, d.month)[1]
    cur = date(d.year, d.month, last_day)
    while not _is_trading_day(cur, holidays):
        cur -= timedelta(days=1)
    return cur


def _is_weekly_close_day(d: date, holidays: set[date]) -> bool:
    if not _is_trading_day(d, holidays):
        return False
    if d.weekday() == 4:  # Friday
        return True
    # Holiday-Friday fallback: Thursday is the last trading day of the week
    if d.weekday() == 3 and (d + timedelta(days=1)) in holidays:
        return True
    return False


def resolve_scheduled_timeframes(
    today: date,
    holidays: set[date],
    force_weekly: bool = False,
    force_monthly: bool = False,
) -> list[str]:
    if force_monthly:
        return ["1m"]
    if force_weekly:
        return ["1w"]

    if not _is_trading_day(today, holidays):
        return []

    if today == _last_working_day_of_month(today, holidays):
        return ["1m"]
    if _is_weekly_close_day(today, holidays):
        return ["1w"]
    return ["1d"]

def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Standalone multi-timeframe stock price monitoring CLI."
    )
    parser.add_argument(
        "--alerts",
        nargs="+",
        choices=["sl", "ema", "ath", "all"],
        default=["all"],
        help="Alert evaluators to run (default: all).",
    )
    parser.add_argument(
        "--timeframes",
        nargs="+",
        choices=["1d", "1w", "1m"],
        default=None,
        help="Explicit candle timeframes; if omitted, resolved automatically by NSE schedule.",
    )
    parser.add_argument(
        "--schedule",
        action="store_true",
        help="Apply NSE trading-day / Friday / month-end gating when --timeframes is omitted.",
    )
    parser.add_argument(
        "--holidays",
        default=os.environ.get("NSE_HOLIDAYS", ""),
        help="Comma-separated YYYY-MM-DD NSE holidays (default: NSE_HOLIDAYS env).",
    )
    parser.add_argument(
        "--run-date",
        default="",
        help="Optional IST date override in YYYY-MM-DD for schedule checks.",
    )
    parser.add_argument(
        "--force-weekly",
        action="store_true",
        help="Force include 1w in scheduled mode.",
    )
    parser.add_argument(
        "--force-monthly",
        action="store_true",
        help="Force include 1m in scheduled mode.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Evaluate alerts and log summaries without sending Discord webhooks.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    logger = _configure_logging()
    args = parse_args(argv)

    alerts = {"sl", "ema", "ath"} if "all" in args.alerts else set(args.alerts)

    if args.timeframes is not None:
        resolved_tfs = list(dict.fromkeys(args.timeframes))
    elif args.schedule:
        today = (
            date.fromisoformat(args.run_date.strip())
            if args.run_date.strip()
            else datetime.now(IST).date()
        )
        holidays = _parse_holidays(args.holidays)
        resolved_tfs = resolve_scheduled_timeframes(
            today=today,
            holidays=holidays,
            force_weekly=args.force_weekly,
            force_monthly=args.force_monthly,
        )
        if not resolved_tfs:
            logger.info("Skipping %s (non-trading day / NSE holiday).", today.isoformat())
            return
    else:
        resolved_tfs = ["1d", "1w", "1m"]

    ath_enabled = "ath" in alerts
    other_alerts = alerts - {"ath"}

    universes = ["nifty_750", "nifty_1000_ex_750"]

    try:
        if ath_enabled:
            run_monitor_pipeline(
                alerts={"ath"},
                timeframes=resolved_tfs,
                universes=universes,
                dry_run=args.dry_run,
            )
        if other_alerts:
            # Keep SL/EMA on 1d when running scheduled/multi-TF ATH, or honor explicit 1d
            other_tfs = ["1d"] if "1d" in resolved_tfs or args.schedule else resolved_tfs
            run_monitor_pipeline(
                alerts=other_alerts,
                timeframes=resolved_tfs,
                universes=universes,
                dry_run=args.dry_run,
            )
    except Exception as exc:
        trace = traceback.format_exc()
        logger.error("Monitor CLI failed: %s\n%s", exc, trace)
        notify_pipeline_status(
            status="FAILURE",
            details=f"Monitor CLI Error: {exc}\n\nTraceback:\n{trace[:3500]}",
            is_error=True,
        )
        raise


if __name__ == "__main__":
    main()