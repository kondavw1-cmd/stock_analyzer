import logging
from datetime import datetime
import numpy as np
import pandas as pd
from dotenv import load_dotenv

from src.utils.supabase_client import get_supabase_client

from config.settings import (
    UNIVERSE_750_COLUMNS,
    ACTION_HISTORY_11M_COLUMNS,
)

load_dotenv()

logger = logging.getLogger(__name__)
supabase = get_supabase_client()


def fetch_existing_table_data(table_name: str) -> tuple[dict[str, str | None], dict[str, dict]]:
    """
    Fetches all rows from a Supabase table and returns:
- created_at_by_instrument: {Instrument: Created At or None}
- rows_by_instrument: {Instrument: full_row_dict}
    """
    created_at_by_instrument: dict[str, str | None] = {}
    rows_by_instrument: dict[str, dict] = {}

    if not supabase:
        logger.error("Supabase client is not initialized. Check SUPABASE_URL and SUPABASE_KEY.")
        return created_at_by_instrument, rows_by_instrument

    try:
        response = supabase.table(table_name).select("*").execute()
        if response.data:
            for item in response.data:
                inst = item.get("Instrument")
                if inst:
                    inst_str = str(inst)
                    created_at_by_instrument[inst_str] = item.get("Created At")
                    rows_by_instrument[inst_str] = item
    except Exception as e:
        logger.warning(f"Could not fetch existing data from '{table_name}': {e}")

    return created_at_by_instrument, rows_by_instrument


REPLACE_BEFORE_INSERT_TABLES = {
    "open_partial_journal",
    "closed_journal",
}


def _clear_supabase_table(table_name: str) -> None:
    """Deletes all rows from a Supabase table before a full snapshot insert."""
    # PostgREST requires a filter clause on DELETE; matching non-null primary/text columns
    # or `neq("id", -1)` / `not_.is_("Instrument", "null")` clears all rows cleanly.
    delete_filters = [
        ("not_.is_", ("Instrument", "null")),
        ("neq", ("Instrument", "")),
    ]
    last_err = None
    for method_name, args in delete_filters:
        try:
            query = supabase.table(table_name).delete()
            getattr(query, method_name)(*args).execute()
            return
        except Exception as err:
            last_err = err
    if last_err is not None:
        raise last_err


def save_dataframe_to_sql(df: pd.DataFrame, table_name: str, run_timestamp: str) -> None:
    """Saves a pandas DataFrame to Supabase using the REST API client with NaN cleaning."""
    if df is None or df.empty:
        if table_name in REPLACE_BEFORE_INSERT_TABLES and supabase:
            _clear_supabase_table(table_name)
            logger.info(
                f"[Success] Cleared all rows from '{table_name}' (empty DataFrame)."
            )
            return
        logger.warning(f"DataFrame for table '{table_name}' is empty. Skipping upload.")
        return

    if not supabase:
        logger.error("Supabase client is not initialized. Check your SUPABASE_URL and SUPABASE_KEY.")
        return

    try:
        df_clean = df.replace(r"^\s*$", None, regex=True)
        df_clean = df_clean.replace(
            {np.nan: None, pd.NaT: None, np.inf: None, -np.inf: None, "": None}
        )
        df_clean = df_clean.astype(object).where(pd.notnull(df_clean), None)

        historical_tables = [
            "action_history_last_week_11m",
            "hierarchy_momentum_history",
        ]

        if table_name not in historical_tables:
            df_clean["Last Updated At"] = run_timestamp

            if table_name == "universe_of_750_stocks_scores":
                existing_created_at, _ = fetch_existing_table_data(table_name)
                if "Instrument" in df_clean.columns:
                    df_clean["Created At"] = (
                        df_clean["Instrument"]
                        .astype(str)
                        .map(existing_created_at)
                        .fillna(run_timestamp)
                    )
                else:
                    df_clean["Created At"] = run_timestamp

        # Enforce exact column ordering for target tables
        if table_name == "universe_of_750_stocks_scores":
            for col in UNIVERSE_750_COLUMNS:
                if col not in df_clean.columns:
                    df_clean[col] = None
            df_clean = df_clean[UNIVERSE_750_COLUMNS].where(
                pd.notnull(df_clean[UNIVERSE_750_COLUMNS]), None
            )
        elif table_name == "action_history_last_week_11m":
            for col in ACTION_HISTORY_11M_COLUMNS:
                if col not in df_clean.columns:
                    df_clean[col] = None
            df_clean = df_clean[ACTION_HISTORY_11M_COLUMNS].where(
                pd.notnull(df_clean[ACTION_HISTORY_11M_COLUMNS]), None
            )

        records = df_clean.to_dict(orient="records")
        chunk_size = 500

        if table_name in REPLACE_BEFORE_INSERT_TABLES:
            _clear_supabase_table(table_name)
            for i in range(0, len(records), chunk_size):
                chunk = records[i : i + chunk_size]
                supabase.table(table_name).insert(chunk).execute()
            logger.info(
                f"[Success] Replaced all rows and inserted {len(records)} rows into '{table_name}' via REST API."
            )
        else:
            for i in range(0, len(records), chunk_size):
                chunk = records[i : i + chunk_size]
                supabase.table(table_name).upsert(chunk).execute()
            logger.info(
                f"[Success] Successfully synced {len(records)} rows to Supabase table '{table_name}' via REST API."
            )

    except Exception as e:
        logger.error(f"Failed to save DataFrame to Supabase table '{table_name}': {e}")
        raise