from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

import pandas as pd

from config.settings import (
    ACTION_HISTORY_11M_COLUMNS,
    MONTH_COLS_OF_ACTION,
    WEEK_COLS,
    WIDE_HISTORY_TABLE,
)
from src.db.database import fetch_existing_table_data

logger = logging.getLogger(__name__)

MONTH_PRIOR_COLS: list[str] = ["Month 1", "Month 2", "Month 3", "Month 4"]
WEEK_PRIOR_COLS: list[str] = list(WEEK_COLS[:4])


def is_monthly_universe(universe_table: str) -> bool:
    """Returns True for Nifty 750 monthly-cadence tables; False for weekly universes."""
    name = (universe_table or "").strip().lower()
    return "750" in name and "1000" not in name


def get_prior_cols_for_universe(universe_table: str) -> list[str]:
    """Returns the 4 prior-period columns for the given universe table."""
    return list(MONTH_PRIOR_COLS) if is_monthly_universe(universe_table) else list(WEEK_PRIOR_COLS)


def get_month_col(dt: datetime) -> str:
    """Maps a datetime to 'Jan'..'Dec'."""
    return MONTH_COLS_OF_ACTION[dt.month - 1]


def get_month_week_col(dt: datetime) -> str:
    """Maps a date to 'Week 1'..'Week 4' (5th calendar week collapses to 'Week 4')."""
    first_of_month = dt.replace(day=1)
    base_week = first_of_month.isocalendar().week
    current_week = dt.isocalendar().week

    if current_week < base_week:
        weeks_in_prev_year = datetime(first_of_month.year, 12, 28).isocalendar().week
        week_offset = (weeks_in_prev_year - base_week) + current_week
    else:
        week_offset = current_week - base_week

    week_slot = min(max(week_offset + 1, 1), 4)
    return f"Week {week_slot}"


def get_last_week_action(hist: dict[str, Any]) -> str | None:
    """Returns the latest recorded weekly action (Week 4 down to Week 1), falling back to ACTION."""
    for col in reversed(WEEK_PRIOR_COLS):
        val = hist.get(col)
        if val is not None and str(val).strip() != "":
            return str(val)
    action = hist.get("ACTION")
    if action is not None and str(action).strip() != "":
        return str(action)
    return None


def _parse_run_date(raw_val: Any) -> datetime | None:
    if raw_val is None:
        return None
    if isinstance(raw_val, datetime):
        return raw_val
    ts = pd.to_datetime(str(raw_val)[:10], format="%Y-%m-%d", errors="coerce")
    return None if pd.isna(ts) else ts.to_pydatetime()


def _normalize_symbol(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip().upper()
    return s[:-3] if s.endswith(".NS") else s


def _lookup_hist_by_instrument(
    history_map: dict[str, dict[str, Any]],
    instrument: str,
) -> dict[str, Any]:
    if instrument in history_map:
        return history_map[instrument]
    norm = _normalize_symbol(instrument)
    if not norm:
        return {}
    for k, v in history_map.items():
        if _normalize_symbol(k) == norm:
            return v
    return {}


def build_monthly_history_df(
    months_to_archive: dict[tuple[int, int], tuple[datetime, dict[str, dict[str, Any]]]],
    today_str: str,
    history_table: str = WIDE_HISTORY_TABLE,
    existing_rows_by_inst: dict[str, dict[str, Any]] | None = None,
) -> pd.DataFrame:
    """Builds the updated DataFrame for monthly action history rollover."""
    if not months_to_archive:
        return pd.DataFrame()

    if existing_rows_by_inst is None:
        _, existing_rows_by_inst = fetch_existing_table_data(history_table)

    month_updates_by_inst: dict[str, dict[str, str | None]] = {}
    for ym in sorted(months_to_archive.keys()):
        last_dt, month_subset = months_to_archive[ym]
        target_month_col = get_month_col(last_dt)
        for inst, hist in month_subset.items():
            if not inst:
                continue
            month_updates_by_inst.setdefault(str(inst).strip(), {})[target_month_col] = (
                get_last_week_action(hist)
            )

    all_instruments = sorted(set(existing_rows_by_inst.keys()) | set(month_updates_by_inst.keys()))
    wide_rows: list[dict[str, Any]] = []

    for inst in all_instruments:
        base = existing_rows_by_inst.get(inst, {"Instrument": inst})
        row_out: dict[str, Any] = {"Instrument": inst}
        for m_col in MONTH_COLS_OF_ACTION:
            row_out[m_col] = base.get(m_col)
        for m_col, action_val in month_updates_by_inst.get(inst, {}).items():
            row_out[m_col] = action_val
        row_out["Last Updated At"] = today_str
        wide_rows.append(row_out)

    return pd.DataFrame(wide_rows)[ACTION_HISTORY_11M_COLUMNS]


def _shift_prior_slots(
    hist: dict[str, Any],
    prior_cols: list[str],
    is_new_period: bool,
) -> dict[str, Any]:
    """Shifts prior 4 slots on a new period boundary; preserves them within the same period.

    Current period lives in `ACTION`, so only the 4 prior slots are rotated:
    prior ACTION -> slot 1, slot 1 -> slot 2, slot 2 -> slot 3, slot 3 -> slot 4.
    """
    if not is_new_period:
        return {col: hist.get(col) for col in prior_cols}

    prev_action = hist.get("ACTION")
    prev_slots = [hist.get(col) for col in prior_cols]
    shifted_vals = [prev_action, *prev_slots[:-1]]
    return {col: shifted_vals[idx] for idx, col in enumerate(prior_cols)}


def process_action_history(
    current_df: pd.DataFrame,
    universe_table: str = "universe_of_750_stocks_scores",
    history_table: str = WIDE_HISTORY_TABLE,
    history_map: dict[str, dict[str, Any]] | None = None,
    existing_history_rows: dict[str, dict[str, Any]] | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Updates rolling prior-period columns while keeping current period in ACTION.

    - Nifty 750 (monthly): tracks Month 1..Month 4 (last 4 months); ACTION = current month.
    - Nifty 751-1000 (weekly): tracks Week 1..Week 4 (last 4 weeks); ACTION = current week.
    """
    today = datetime.now()
    today_str = today.strftime("%Y-%m-%d")
    monthly_mode = is_monthly_universe(universe_table)
    prior_cols = get_prior_cols_for_universe(universe_table)

    if history_map is None:
        _, history_map = fetch_existing_table_data(universe_table)

    months_to_archive: dict[tuple[int, int], tuple[datetime, dict[str, dict[str, Any]]]] = {}
    if monthly_mode:
        for inst, hist in history_map.items():
            last_dt = _parse_run_date(hist.get("Last Updated At"))
            if last_dt is None:
                continue
            ym = (last_dt.year, last_dt.month)
            if ym < (today.year, today.month):
                if ym not in months_to_archive:
                    months_to_archive[ym] = (last_dt, {})
                months_to_archive[ym][1][inst] = hist

    history_df = build_monthly_history_df(
        months_to_archive=months_to_archive,
        today_str=today_str,
        history_table=history_table,
        existing_rows_by_inst=existing_history_rows,
    )

    work_df = current_df.copy()
    for col in prior_cols:
        if col not in work_df.columns:
            work_df[col] = None

    updated_rows: list[dict[str, Any]] = []
    for _, row in work_df.iterrows():
        row_dict = row.to_dict()
        instrument = str(row_dict.get("Instrument", "")).strip()

        hist = _lookup_hist_by_instrument(history_map, instrument)
        last_dt = _parse_run_date(hist.get("Last Updated At"))

        if monthly_mode:
            is_new_period = (
                last_dt is not None
                and (today.year, today.month) != (last_dt.year, last_dt.month)
            )
        else:
            is_new_period = (
                last_dt is not None
                and today.isocalendar()[:2] != last_dt.isocalendar()[:2]
            )

        shifted = _shift_prior_slots(hist, prior_cols, is_new_period=is_new_period)
        for col, val in shifted.items():
            # Preserve any pre-populated values on current_df when hist has None
            if val is None and row_dict.get(col) is not None:
                continue
            row_dict[col] = val

        row_dict["Last Updated At"] = today_str
        updated_rows.append(row_dict)

    cols = list(work_df.columns)
    for extra in [*prior_cols, "Last Updated At"]:
        if extra not in cols:
            cols.append(extra)
    updated_universe_df = (
        pd.DataFrame(updated_rows)[cols] if updated_rows else pd.DataFrame(columns=cols)
    )
    return updated_universe_df, history_df