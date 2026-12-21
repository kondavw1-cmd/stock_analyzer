from __future__ import annotations

from typing import Any

import pandas as pd

from config.settings import (
    CLASSIFICATION_TABLE,
    WEEK_COLS,
    WIDE_HISTORY_TABLE,
)

UNIVERSE_750_SCORES_TABLE = "universe_of_750_stocks_scores"
UNIVERSE_1000_EX_750_SCORES_TABLE = "universe_1000_ex_750_scores"
MOMENTUM_HISTORY_750_TABLE = "hierarchy_momentum_history_750"
MOMENTUM_HISTORY_751_1000_TABLE = "hierarchy_momentum_history_751_1000"

MONTH_PRIOR_COLS: tuple[str, ...] = ("Month 1", "Month 2", "Month 3", "Month 4")
WEEK_PRIOR_COLS: tuple[str, ...] = tuple(WEEK_COLS[:4])
LEGACY_WEEK_COLS: frozenset[str] = frozenset(WEEK_PRIOR_COLS)

AUTH_SESSION_KEYS: tuple[str, ...] = (
    "auth_user",
    "auth_access_token",
    "auth_refresh_token",
    "user_profile",
    "_authed_supabase_client",
    "parsed_classification_rows",
)


def normalize_symbol(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip().upper()
    if not s or s in {"NONE", "NAN", "NULL", "-"}:
        return ""
    return s[:-3] if s.endswith(".NS") else s


def normalize_remark_cell(val: Any) -> str | None:
    if val is None:
        return None
    try:
        if pd.isna(val):
            return None
    except (TypeError, ValueError):
        pass
    s = str(val).strip()
    if not s or s.lower() in {"none", "nan", "null"}:
        return None
    return s


def normalize_universe_key(
    universe: str | None = None,
    scope: str | None = None,
    group_name: str | None = None,
) -> str:
    raw = (universe or scope or group_name or "nifty_750").strip().lower()
    cleaned = (
        raw.replace("–", "-")
        .replace("—", "-")
        .replace("-", "_")
        .replace(" ", "_")
    )
    if any(token in cleaned for token in ("751_1000", "1000_ex_750", "ex_750", "751")):
        return "nifty_1000_ex_750"
    return "nifty_750"


def is_monthly_universe_context(
    universe: str | None = None,
    scope: str | None = None,
    group_name: str | None = None,
    table_name: str | None = None,
) -> bool:
    if table_name and table_name.strip() == UNIVERSE_750_SCORES_TABLE:
        return True
    if table_name and table_name.strip() == UNIVERSE_1000_EX_750_SCORES_TABLE:
        return False
    return normalize_universe_key(universe=universe, scope=scope, group_name=group_name) == "nifty_750"


def get_prior_history_cols(
    universe: str | None = None,
    scope: str | None = None,
    group_name: str | None = None,
    table_name: str | None = None,
) -> list[str]:
    if is_monthly_universe_context(
        universe=universe,
        scope=scope,
        group_name=group_name,
        table_name=table_name,
    ):
        return list(MONTH_PRIOR_COLS)
    return list(WEEK_PRIOR_COLS)


def prepare_display_history_df(
    df: pd.DataFrame,
    universe: str | None = None,
    scope: str | None = None,
    group_name: str | None = None,
    table_name: str | None = None,
) -> pd.DataFrame:
    """Ensures cadence-specific prior columns exist and drops stale Week 1-4 on Nifty 750."""
    if df is None or df.empty:
        return df
    out = df.copy()
    is_monthly = is_monthly_universe_context(
        universe=universe,
        scope=scope,
        group_name=group_name,
        table_name=table_name,
    )
    active_cols = list(MONTH_PRIOR_COLS) if is_monthly else list(WEEK_PRIOR_COLS)

    if is_monthly:
        stale_weeks = [c for c in LEGACY_WEEK_COLS if c in out.columns]
        if stale_weeks:
            out = out.drop(columns=stale_weeks)

    for col in active_cols:
        if col not in out.columns:
            out[col] = None
    return out


def get_readonly_history_cols(
    columns: list[str] | tuple[str, ...] | pd.Index,
    universe: str | None = None,
    scope: str | None = None,
    group_name: str | None = None,
    table_name: str | None = None,
) -> list[str]:
    col_set = set(columns)
    preferred = get_prior_history_cols(
        universe=universe,
        scope=scope,
        group_name=group_name,
        table_name=table_name,
    )
    return [c for c in preferred if c in col_set]


def resolve_scores_table(universe_key: str, group_cfg: dict[str, Any] | None = None) -> str:
    if group_cfg:
        tables = group_cfg.get("universe_tables") or []
        if tables:
            return str(tables[0]).strip()
    if universe_key == "nifty_1000_ex_750":
        return UNIVERSE_1000_EX_750_SCORES_TABLE
    return UNIVERSE_750_SCORES_TABLE


def resolve_history_table(
    universe_key: str,
    history_table: str | None = None,
    group_cfg: dict[str, Any] | None = None,
) -> str:
    if history_table and str(history_table).strip():
        return str(history_table).strip()
    if group_cfg and group_cfg.get("momentum_history_table"):
        return str(group_cfg["momentum_history_table"]).strip()
    if universe_key == "nifty_1000_ex_750":
        return MOMENTUM_HISTORY_751_1000_TABLE
    return MOMENTUM_HISTORY_750_TABLE


def resolve_action_history_table(group_cfg: dict[str, Any]) -> str:
    return str(group_cfg.get("action_history_table") or WIDE_HISTORY_TABLE).strip()


def safe_divide_series(numerator: pd.Series, denominator: pd.Series, scale: float = 1.0) -> pd.Series:
    num = pd.to_numeric(numerator, errors="coerce").fillna(0.0)
    den = pd.to_numeric(denominator, errors="coerce").fillna(0.0)
    out = pd.Series(0.0, index=num.index, dtype="float64")
    mask = den != 0.0
    out.loc[mask] = (num.loc[mask] / den.loc[mask]) * scale
    return out


def find_first_col(df: pd.DataFrame, candidates: tuple[str, ...]) -> str | None:
    if df is None or df.empty:
        return None
    return next((c for c in candidates if c in df.columns), None)


def clamp_table_height(row_count: int, min_h: int = 220, max_h: int = 760, row_h: int = 36) -> int:
    return min(max((row_count + 1) * row_h + 12, min_h), max_h)


__all__ = [
    "AUTH_SESSION_KEYS",
    "CLASSIFICATION_TABLE",
    "LEGACY_WEEK_COLS",
    "MOMENTUM_HISTORY_750_TABLE",
    "MOMENTUM_HISTORY_751_1000_TABLE",
    "MONTH_PRIOR_COLS",
    "UNIVERSE_1000_EX_750_SCORES_TABLE",
    "UNIVERSE_750_SCORES_TABLE",
    "WEEK_PRIOR_COLS",
    "clamp_table_height",
    "find_first_col",
    "get_prior_history_cols",
    "get_readonly_history_cols",
    "is_monthly_universe_context",
    "normalize_remark_cell",
    "normalize_symbol",
    "normalize_universe_key",
    "prepare_display_history_df",
    "resolve_action_history_table",
    "resolve_history_table",
    "resolve_scores_table",
    "safe_divide_series",
]