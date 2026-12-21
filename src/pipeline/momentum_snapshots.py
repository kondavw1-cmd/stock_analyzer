from __future__ import annotations

import logging
from typing import Any

import pandas as pd

from src.analytics.momentum import (
    REQUIRED_SNAPSHOT_COLUMNS,
    build_weekly_hierarchy_snapshots,
    fetch_previous_week_snapshots,
    select_required_snapshot_columns,
)
from src.db.database import save_dataframe_to_sql

logger = logging.getLogger("PortfolioEngine.momentum")

MOMENTUM_TABLE_750 = "hierarchy_momentum_history_750"
MOMENTUM_TABLE_751_1000 = "hierarchy_momentum_history_751_1000"


def resolve_momentum_table(
    universe: str | None = None,
    momentum_table: str | None = None,
) -> str:
    if momentum_table and str(momentum_table).strip():
        return str(momentum_table).strip()
    normalized = (
        (universe or "")
        .strip()
        .lower()
        .replace("–", "-")
        .replace("—", "-")
        .replace("-", "_")
        .replace(" ", "_")
    )
    if any(token in normalized for token in ("751_1000", "1000_ex_750", "ex_750", "751")):
        return MOMENTUM_TABLE_751_1000
    return MOMENTUM_TABLE_750


def compute_and_save_momentum_snapshots(
    supabase: Any,
    df_scored: pd.DataFrame,
    run_date: str,
    universe: str | None = None,
    momentum_table: str | None = None,
    ranking_mode: str = "weighted_count",
    min_leader_score: float = 55.0,
    save_to_db: bool = True,
) -> pd.DataFrame:
    target_table = resolve_momentum_table(universe=universe, momentum_table=momentum_table)
    if df_scored is None or df_scored.empty:
        return pd.DataFrame(columns=REQUIRED_SNAPSHOT_COLUMNS)

    prev_week_df = fetch_previous_week_snapshots(
        supabase=supabase,
        run_date=run_date,
        table_name=target_table,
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
        return momentum_df

    if save_to_db:
        save_dataframe_to_sql(momentum_df, target_table, run_date)
    return momentum_df