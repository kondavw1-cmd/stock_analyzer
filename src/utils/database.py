import logging
import math
from typing import Any

import numpy as np
import pandas as pd
from dotenv import load_dotenv

from config.settings import (
    ACTION_HISTORY_11M_COLUMNS,
    UNIVERSE_750_COLUMNS,
)
from src.utils.supabase_client import get_supabase_client

load_dotenv()

logger = logging.getLogger(__name__)
supabase = get_supabase_client()

UNIVERSE_SCORE_TABLES = {
    "universe_of_750_stocks_scores",
    "universe_750_scores",
    "universe_1000_ex_750_scores",
}

HISTORICAL_TABLES = {
    "action_history_last_week_11m",
    "hierarchy_momentum_history",
    "hierarchy_momentum_history_750",
    "hierarchy_momentum_history_751_1000",
}

JOURNAL_PK_COLUMNS: dict[str, list[str]] = {
    "open_partial_journal": ["Instrument", "Status", "Entry Date", "Qty.", "Avg. cost"],
}


def fetch_existing_table_data(
    table_name: str,
) -> tuple[dict[str, str | None], dict[str, dict]]:
    """Fetches all rows from a Supabase table and returns:
- created_at_by_instrument: {Instrument: Created At or None}
- rows_by_instrument: {Instrument: full_row_dict}
    """
    created_at_by_instrument: dict[str, str | None] = {}
    rows_by_instrument: dict[str, dict] = {}

    if not supabase:
        logger.error(
            "Supabase client is not initialized. Check SUPABASE_URL and SUPABASE_KEY."
        )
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
    attempts = [
        lambda q: q.not_.is_("Instrument", "null"),
        lambda q: q.neq("Instrument", ""),
    ]
    last_err = None
    for apply_filter in attempts:
        try:
            query = supabase.table(table_name).delete()
            apply_filter(query).execute()
            return
        except Exception as err:
            last_err = err
    if last_err is not None:
        raise last_err


_MOMENTUM_INT_COLS = {
    "rank_change",
    "stock_count",
    "add_action_count",
    "leadership_rank",
}

INTEGER_COLUMNS_BY_TABLE: dict[str, set[str]] = {
    "hierarchy_momentum_history": set(_MOMENTUM_INT_COLS),
    "hierarchy_momentum_history_750": set(_MOMENTUM_INT_COLS),
    "hierarchy_momentum_history_751_1000": set(_MOMENTUM_INT_COLS),
}


def _coerce_int_or_none(val: Any) -> int | None:
    if val is None:
        return None
    try:
        if pd.isna(val):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, (int, np.integer)):
        return int(val)
    if isinstance(val, (float, np.floating)):
        if math.isnan(float(val)) or math.isinf(float(val)):
            return None
        return int(round(float(val)))
    s = str(val).strip()
    if not s or s.lower() in {"none", "nan", "null"}:
        return None
    try:
        num = float(s)
        if math.isnan(num) or math.isinf(num):
            return None
        return int(round(num))
    except ValueError:
        return None


def _sanitize_record_for_json(rec: dict[str, Any]) -> dict[str, Any]:
    """Ensures no NaN/Inf/NumPy scalar values reach JSON serialization."""
    cleaned: dict[str, Any] = {}
    for k, v in rec.items():
        if v is None:
            cleaned[k] = None
            continue
        if isinstance(v, float):
            cleaned[k] = None if (math.isnan(v) or math.isinf(v)) else v
            continue
        if isinstance(v, np.floating):
            fval = float(v)
            cleaned[k] = None if (math.isnan(fval) or math.isinf(fval)) else fval
            continue
        if isinstance(v, np.integer):
            cleaned[k] = int(v)
            continue
        if isinstance(v, np.bool_):
            cleaned[k] = bool(v)
            continue
        try:
            if pd.isna(v):
                cleaned[k] = None
                continue
        except (TypeError, ValueError):
            pass
        cleaned[k] = v
    return cleaned


def _deduplicate_journal_df(df: pd.DataFrame, table_name: str) -> pd.DataFrame:
    pk_cols = JOURNAL_PK_COLUMNS.get(table_name)
    if not pk_cols or not set(pk_cols).issubset(df.columns):
        return df
    before_len = len(df)
    deduped = df.drop_duplicates(subset=pk_cols, keep="last").reset_index(drop=True)
    removed = before_len - len(deduped)
    if removed > 0:
        logger.warning(
            f"Removed {removed} duplicate row(s) on {pk_cols} for '{table_name}' before insert."
        )
    return deduped


def save_dataframe_to_sql(
    df: pd.DataFrame, table_name: str, run_timestamp: str
) -> None:
    """Saves a pandas DataFrame to Supabase using the REST API client with NaN cleaning."""
    if df is None or df.empty:
        if table_name in REPLACE_BEFORE_INSERT_TABLES and supabase:
            _clear_supabase_table(table_name)
            logger.info(
                f"[Success] Cleared all rows from '{table_name}' (empty DataFrame)."
            )
            return
        logger.warning(
            f"DataFrame for table '{table_name}' is empty. Skipping upload."
        )
        return

    if not supabase:
        logger.error(
            "Supabase client is not initialized. Check your SUPABASE_URL and SUPABASE_KEY."
        )
        return

    try:
        df_clean = df.copy()
        str_cols = df_clean.select_dtypes(include=["object", "string"]).columns
        for col in str_cols:
            df_clean[col] = df_clean[col].replace(r"^\s*$", None, regex=True)

        df_clean = df_clean.replace(
            {np.nan: None, pd.NaT: None, np.inf: None, -np.inf: None, "": None}
        ).infer_objects(copy=False)
        df_clean = df_clean.astype(object).where(pd.notnull(df_clean), None)

        if table_name not in HISTORICAL_TABLES:
            df_clean["Last Updated At"] = run_timestamp

            if table_name in UNIVERSE_SCORE_TABLES:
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
        if table_name in UNIVERSE_SCORE_TABLES:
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

        if table_name in REPLACE_BEFORE_INSERT_TABLES:
            df_clean = _deduplicate_journal_df(df_clean, table_name)

        # Coerce integer columns (e.g., floats like 6.0 / -2.0 or numeric strings) to Python int
        int_cols = INTEGER_COLUMNS_BY_TABLE.get(table_name, set())
        for col in int_cols:
            if col in df_clean.columns:
                df_clean[col] = df_clean[col].map(_coerce_int_or_none)

        records = [
            _sanitize_record_for_json(r) for r in df_clean.to_dict(orient="records")
        ]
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
        logger.error(
            f"Failed to save DataFrame to Supabase table '{table_name}': {e}"
        )
        raise