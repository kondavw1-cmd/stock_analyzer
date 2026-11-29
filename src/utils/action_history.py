import logging
from datetime import datetime
import pandas as pd

from src.utils.database import fetch_existing_table_data

logger = logging.getLogger(__name__)
from src.utils.database import fetch_existing_table_data
from config.settings import(
    ACTION_HISTORY_11M_COLUMNS,
    WEEK_COLS,
    WIDE_HISTORY_TABLE,
    MONTH_COLS,
)


def get_month_col(dt: datetime) -> str:
    """Maps a datetime to 'Jan'..'Dec'."""
    return MONTH_COLS[dt.month - 1]


def get_month_week_col(dt: datetime) -> str:
    """
    Maps a date to 'Week 1'..'Week 4' by calendar week progression within the month.
    Any 5th calendar week in a month maps to 'Week 4' (latest week bucket).
    """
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


def get_last_week_action(hist: dict) -> str | None:
    """Returns the latest recorded weekly action (Week 4 down to Week 1)."""
    for col in reversed(WEEK_COLS):
        val = hist.get(col)
        if val is not None and str(val).strip() != "":
            return val
    return None


def build_monthly_history_df(
    months_to_archive: dict[tuple[int, int], tuple[datetime, dict[str, dict]]],
    today_str: str,
    history_table: str = WIDE_HISTORY_TABLE,
) -> pd.DataFrame:
    """
    Builds the updated DataFrame for `action_history_last_week_11m` (`Instrument`, `Jan`..`Dec`, `Last Updated At`).
    Returns an empty DataFrame if no completed months are rolling over.
    """
    if not months_to_archive:
        return pd.DataFrame()

    _, existing_rows_by_inst = fetch_existing_table_data(history_table)

    month_updates_by_inst: dict[str, dict[str, str | None]] = {}
    for ym in sorted(months_to_archive.keys()):
        last_dt, month_subset = months_to_archive[ym]
        target_month_col = get_month_col(last_dt)
        for inst, hist in month_subset.items():
            if not inst:
                continue
            month_updates_by_inst.setdefault(str(inst), {})[target_month_col] = (
                get_last_week_action(hist)
            )

    all_instruments = sorted(
        set(existing_rows_by_inst.keys()) | set(month_updates_by_inst.keys())
    )
    wide_rows = []

    for inst in all_instruments:
        base = existing_rows_by_inst.get(inst, {"Instrument": inst})
        row_out: dict = {"Instrument": inst}

        for m_col in MONTH_COLS:
            row_out[m_col] = base.get(m_col)

        for m_col, action_val in month_updates_by_inst.get(inst, {}).items():
            row_out[m_col] = action_val

        row_out["Last Updated At"] = today_str
        wide_rows.append(row_out)

    return pd.DataFrame(wide_rows)[ACTION_HISTORY_11M_COLUMNS]


def process_action_history(
    current_df: pd.DataFrame,
    universe_table: str = "universe_of_750_stocks_scores",
    history_table: str = WIDE_HISTORY_TABLE,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    - Updates current month's `Week 1`..`Week 4` action columns on `current_df`.
    - When entering a new month, captures prior month(s)' last-week action into
      `history_df` under that month's column (`Jan`..`Dec`) and resets `Week 1`..`Week 4`.

    Returns:
        (updated_universe_df, history_df)
    """
    today = datetime.now()
    today_str = today.strftime("%Y-%m-%d")
    current_week_col = get_month_week_col(today)

    _, history_map = fetch_existing_table_data(universe_table)

    months_to_archive: dict[tuple[int, int], tuple[datetime, dict[str, dict]]] = {}
    for inst, hist in history_map.items():
        last_run_date = hist.get("Last Updated At")
        if not last_run_date:
            continue
        last_dt = datetime.strptime(last_run_date, "%Y-%m-%d")
        ym = (last_dt.year, last_dt.month)
        if ym < (today.year, today.month):
            if ym not in months_to_archive:
                months_to_archive[ym] = (last_dt, {})
            months_to_archive[ym][1][inst] = hist

    history_df = build_monthly_history_df(
        months_to_archive=months_to_archive,
        today_str=today_str,
        history_table=history_table,
    )

    for col in WEEK_COLS:
        if col not in current_df.columns:
            current_df[col] = None

    updated_rows = []
    for _, row in current_df.iterrows():
        row = row.copy()
        instrument = str(row["Instrument"])
        new_action = row["ACTION"]

        hist = history_map.get(instrument, {})
        last_run_date = hist.get("Last Updated At")

        is_new_month = False
        if last_run_date:
            last_date_obj = datetime.strptime(last_run_date, "%Y-%m-%d")
            if (today.year, today.month) != (last_date_obj.year, last_date_obj.month):
                is_new_month = True

        if is_new_month:
            for col in WEEK_COLS:
                row[col] = None
            row[current_week_col] = new_action
        else:
            for col in WEEK_COLS:
                row[col] = hist.get(col)
            row[current_week_col] = new_action

        row["Last Updated At"] = today_str
        updated_rows.append(row)

    updated_universe_df = pd.DataFrame(updated_rows)
    return updated_universe_df, history_df