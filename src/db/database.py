from __future__ import annotations

import logging
import math
from typing import Any

import numpy as np
import pandas as pd

from config.settings import (
    ACTION_HISTORY_11M_COLUMNS,
    UNIVERSE_750_COLUMNS,
    UNIVERSE_1000_EX_750_COLUMNS
)
from src.db.supabase_client import fetch_all_rows_paginated, get_supabase_client
from src.utils.common import is_missing_scalar

logger = logging.getLogger(__name__)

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

REPLACE_BEFORE_INSERT_TABLES = {
    "open_partial_journal",
    "closed_journal",
}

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

UNIVERSE_TABLE_COLUMNS: dict[str, list[str]] = {
    "universe_of_750_stocks_scores": UNIVERSE_750_COLUMNS,
    "universe_1000_ex_750_scores": UNIVERSE_1000_EX_750_COLUMNS,
}


def _resolve_client(client: Any = None) -> Any:
    if client is not None:
        return client
    try:
        return get_supabase_client()
    except Exception as exc:
        logger.error("Supabase client is not initialized: %s", exc)
        return None


def fetch_existing_table_data(
    table_name: str,
    client: Any = None,
) -> tuple[dict[str, str | None], dict[str, dict[str, Any]]]:
    """Fetches all rows from a Supabase table with pagination."""
    created_at_by_instrument: dict[str, str | None] = {}
    rows_by_instrument: dict[str, dict[str, Any]] = {}

    sb = _resolve_client(client)
    if not sb:
        return created_at_by_instrument, rows_by_instrument

    try:
        rows = fetch_all_rows_paginated(sb, table_name)
        for item in rows:
            inst = item.get("Instrument")
            if inst:
                inst_str = str(inst).strip()
                created_at_by_instrument[inst_str] = item.get("Created At")
                rows_by_instrument[inst_str] = item
    except Exception as exc:
        logger.warning("Could not fetch existing data from '%s': %s", table_name, exc)

    return created_at_by_instrument, rows_by_instrument


def _clear_supabase_table(client: Any, table_name: str) -> None:
    """Deletes all rows from a Supabase table before a full snapshot insert."""
    attempts = [
        lambda q: q.not_.is_("Instrument", "null"),
        lambda q: q.neq("Instrument", ""),
    ]
    last_err: Exception | None = None
    for apply_filter in attempts:
        try:
            query = client.table(table_name).delete()
            apply_filter(query).execute()
            return
        except Exception as err:
            last_err = err
    if last_err is not None:
        raise last_err


def _coerce_int_or_none(val: Any) -> int | None:
    if val is None or is_missing_scalar(val):
        return None
    if isinstance(val, (bool, np.bool_)):
        return int(val)
    if isinstance(val, (int, np.integer)):
        return int(val)
    if isinstance(val, (float, np.floating)):
        fval = float(val)
        return None if (math.isnan(fval) or math.isinf(fval)) else int(round(fval))
    s = str(val).strip()
    if not s or s.lower() in {"none", "nan", "null"}:
        return None
    try:
        num = float(s)
        return None if (math.isnan(num) or math.isinf(num)) else int(round(num))
    except ValueError:
        return None


def _sanitize_record_for_json(rec: dict[str, Any]) -> dict[str, Any]:
    """Ensures no NaN/Inf/NumPy scalar values reach JSON serialization."""
    cleaned: dict[str, Any] = {}
    for k, v in rec.items():
        if v is None:
            cleaned[k] = None
        elif isinstance(v, (bool, np.bool_)):
            cleaned[k] = bool(v)
        elif isinstance(v, (int, np.integer)):
            cleaned[k] = int(v)
        elif isinstance(v, (float, np.floating)):
            fval = float(v)
            cleaned[k] = None if (math.isnan(fval) or math.isinf(fval)) else fval
        elif is_missing_scalar(v):
            cleaned[k] = None
        else:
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
            "Removed %d duplicate row(s) on %s for '%s' before insert.",
            removed,
            pk_cols,
            table_name,
        )
    return deduped


def save_dataframe_to_sql(
    df: pd.DataFrame,
    table_name: str,
    run_timestamp: str,
    client: Any = None,
) -> None:
    """Saves a pandas DataFrame to Supabase using the REST API client with NaN cleaning."""
    sb = _resolve_client(client)

    if df is None or df.empty:
        if table_name in REPLACE_BEFORE_INSERT_TABLES and sb:
            _clear_supabase_table(sb, table_name)
            logger.info("[Success] Cleared all rows from '%s' (empty DataFrame).", table_name)
            return
        logger.warning("DataFrame for table '%s' is empty. Skipping upload.", table_name)
        return

    if not sb:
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
                existing_created_at, _ = fetch_existing_table_data(table_name, client=sb)
                if "Instrument" in df_clean.columns:
                    df_clean["Created At"] = (
                        df_clean["Instrument"]
                        .astype(str)
                        .str.strip()
                        .map(existing_created_at)
                        .fillna(run_timestamp)
                    )
                else:
                    df_clean["Created At"] = run_timestamp

        if table_name in UNIVERSE_SCORE_TABLES:
            expected_cols = UNIVERSE_TABLE_COLUMNS.get(table_name, UNIVERSE_750_COLUMNS)
            for col in expected_cols:
                if col not in df_clean.columns:
                    df_clean[col] = None
            df_clean = df_clean[expected_cols].where(
                pd.notnull(df_clean[expected_cols]), None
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

        for col in INTEGER_COLUMNS_BY_TABLE.get(table_name, set()):
            if col in df_clean.columns:
                df_clean[col] = df_clean[col].map(_coerce_int_or_none)

        records = [_sanitize_record_for_json(r) for r in df_clean.to_dict(orient="records")]
        chunk_size = 500

        if table_name in REPLACE_BEFORE_INSERT_TABLES:
            _clear_supabase_table(sb, table_name)
            for i in range(0, len(records), chunk_size):
                sb.table(table_name).insert(records[i : i + chunk_size]).execute()
            logger.info("[Success] Replaced and inserted %d rows into '%s'.", len(records), table_name)
        else:
            for i in range(0, len(records), chunk_size):
                sb.table(table_name).upsert(records[i : i + chunk_size]).execute()
            logger.info("[Success] Synced %d rows to '%s'.", len(records), table_name)

    except Exception as exc:
        logger.error("Failed to save DataFrame to '%s': %s", table_name, exc)
        raise