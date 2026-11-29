from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import numpy as np
import pandas as pd
import streamlit as st

from src.utils.momentum import (
    TIER_COLUMN_MAP,
    _normalize_group_label,
    _normalize_symbol,
    attach_leadership_ranking,
    extract_traded_symbol_sets,
    rank_stocks_in_group_composite,
)


def style_constituent_row(row: pd.Series) -> list[str]:
    status = str(row.get("traded_status", "")).strip().upper()
    if "OPEN" in status:
        return ["background-color: rgba(25, 135, 84, 0.16);"] * len(row)
    if "CLOSED" in status:
        return ["background-color: rgba(13, 110, 253, 0.08);"] * len(row)
    return [""] * len(row)


def attach_group_traded_counts(
    snapshot_df: pd.DataFrame,
    stocks_df: pd.DataFrame | None,
    tier: str,
    open_journal_df: pd.DataFrame | None = None,
    closed_journal_df: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Adds per-group `open_count`, `closed_count`, and `traded_count` for `tier`."""
    out = snapshot_df.copy()
    if out.empty:
        return out

    out["open_count"] = 0
    out["closed_count"] = 0
    out["traded_count"] = 0

    src_col = TIER_COLUMN_MAP.get(str(tier).upper())
    if stocks_df is None or stocks_df.empty or not src_col or src_col not in stocks_df.columns:
        return out

    sym_col = next((c for c in ("Ticker", "Instrument", "Symbol") if c in stocks_df.columns), None)
    if not sym_col:
        return out

    open_syms, closed_syms = extract_traded_symbol_sets(open_journal_df, closed_journal_df)
    if not open_syms and not closed_syms:
        return out

    work = stocks_df.copy()
    work["_group_key"] = work[src_col].apply(_normalize_group_label)
    work = work[work["_group_key"].notna()]
    if work.empty:
        return out

    norm_syms = work[sym_col].apply(_normalize_symbol)
    work["_is_open"] = norm_syms.isin(open_syms).astype(int)
    work["_is_closed"] = norm_syms.isin(closed_syms).astype(int)
    work["_is_traded"] = ((work["_is_open"] + work["_is_closed"]) > 0).astype(int)

    agg = (
        work.groupby("_group_key", as_index=True)[["_is_open", "_is_closed", "_is_traded"]]
        .sum()
        .rename(
            columns={
                "_is_open": "open_count",
                "_is_closed": "closed_count",
                "_is_traded": "traded_count",
            }
        )
    )

    group_keys = out["group_name"].apply(_normalize_group_label)
    for col_name in ("open_count", "closed_count", "traded_count"):
        out[col_name] = group_keys.map(agg[col_name]).fillna(0).astype(int)

    return out


@st.cache_data(ttl=300)
def load_momentum_history(_supabase: Any, weeks: int = 52) -> pd.DataFrame:
    """Loads up to 52 weeks of rows from hierarchy_momentum_history."""
    cutoff_date = (date.today() - timedelta(weeks=weeks)).isoformat()

    res = (
        _supabase.table("hierarchy_momentum_history")
        .select(
            "snapshot_week, week_end_date, tier, group_name, "
            "stock_count, add_action_count, buy_action_pct, "
            "avg_review_score, avg_nifty_alpha, qoq_profit_growth_pct, "
            "wow_review_score_delta, rank_change, leadership_score, "
            "leadership_rank, leadership_status"
        )
        .gte("week_end_date", cutoff_date)
        .order("week_end_date", desc=False)
        .limit(10000)
        .execute()
    )

    rows = res.data or []
    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows)
    df["week_end_date"] = pd.to_datetime(df["week_end_date"], errors="coerce")
    return df


def render_sector_momentum_tab(
    supabase: Any,
    df_scored_results: pd.DataFrame | None = None,
    open_journal_df: pd.DataFrame | None = None,
    closed_journal_df: pd.DataFrame | None = None,
) -> None:
    st.header("Sector Momentum")

    df_hist = load_momentum_history(supabase, weeks=52)
    if df_hist.empty:
        st.info(
            "No snapshots in `hierarchy_momentum_history` yet. "
            "Run your pipeline to record your first weekly Friday snapshot."
        )
        return

    tier_order = ["SECTOR", "MACRO_ECONOMIC_SECTOR", "INDUSTRY", "BASIC_INDUSTRY"]
    available_tiers = [t for t in tier_order if t in df_hist["tier"].dropna().unique()]

    c1, c2, c3 = st.columns([1.2, 1.3, 1.5])
    with c1:
        selected_tier = st.selectbox("Hierarchy Tier", options=available_tiers, index=0, key="sm_tier")

    tier_df = df_hist[df_hist["tier"] == selected_tier].copy()
    if tier_df.empty:
        st.warning(f"No data for tier `{selected_tier}` yet.")
        return

    weeks_sorted = sorted(tier_df["snapshot_week"].dropna().unique(), reverse=True)
    with c2:
        selected_week = st.selectbox("Snapshot Week", options=weeks_sorted, index=0, key="sm_week")

    with c3:
        mode_label = st.radio(
            "Ranking Mode",
            options=["weighted_count", "count_first"],
            index=0,
            horizontal=True,
            key="sm_mode",
        )

    week_df = tier_df[tier_df["snapshot_week"] == selected_week].copy()
    ranked_df = attach_leadership_ranking(
        week_df,
        top_leader_rank=3,
        min_leader_score=55.0,
        ranking_mode=mode_label,
    ).sort_values("leadership_rank")

    ranked_df = attach_group_traded_counts(
        snapshot_df=ranked_df,
        stocks_df=df_scored_results,
        tier=selected_tier,
        open_journal_df=open_journal_df,
        closed_journal_df=closed_journal_df,
    )

    leader_cnt = (
        int((ranked_df["leadership_status"] == "LEADER").sum())
        if "leadership_status" in ranked_df.columns
        else 0
    )
    improving_cnt = (
        int((ranked_df["leadership_status"] == "IMPROVING").sum())
        if "leadership_status" in ranked_df.columns
        else 0
    )
    total_adds = int(pd.to_numeric(ranked_df["add_action_count"], errors="coerce").fillna(0).sum())
    earliest_dt = tier_df["week_end_date"].min()
    start_str = earliest_dt.strftime("%Y-%m-%d") if pd.notna(earliest_dt) else "N/A"

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Groups Ranked", len(ranked_df))
    k2.metric("LEADERS (>= 55.0)", leader_cnt)
    k3.metric("IMPROVING (WoW)", improving_cnt)
    k4.metric("Total +ADD Signals", total_adds)

    st.caption(
        f"Tracking since **{start_str}** • **{len(weeks_sorted)} / 52** weekly snapshots stored "
        f"(WoW deltas & rank changes populate from Week 2 onward)."
    )

    st.subheader(f"Weekly Snapshot — {selected_week} ({selected_tier})")
    snap_cols = [
        c
        for c in (
            "leadership_rank",
            "group_name",
            "leadership_status",
            "leadership_score",
            "stock_count",
            "traded_count",
            "open_count",
            "closed_count",
            "add_action_count",
            "buy_action_pct",
            "avg_review_score",
            "avg_nifty_alpha",
            "qoq_profit_growth_pct",
            "wow_review_score_delta",
            "rank_change",
        )
        if c in ranked_df.columns
    ]
    st.dataframe(ranked_df[snap_cols], use_container_width=True, hide_index=True)

    st.divider()

    st.subheader("1-Year Historical Progression")
    all_groups = sorted(tier_df["group_name"].dropna().unique())
    default_groups = ranked_df["group_name"].dropna().head(5).tolist()

    p1, p2 = st.columns([2.2, 1.0])
    with p1:
        selected_groups = st.multiselect(
            "Groups to Compare",
            options=all_groups,
            default=default_groups,
            key="sm_groups",
        )
    with p2:
        trend_metric = st.selectbox(
            "Metric",
            options=[
                "leadership_score",
                "add_action_count",
                "buy_action_pct",
                "avg_review_score",
                "avg_nifty_alpha",
                "qoq_profit_growth_pct",
                "leadership_rank",
            ],
            index=0,
            key="sm_metric",
        )

    if selected_groups and trend_metric in tier_df.columns:
        plot_src = tier_df[tier_df["group_name"].isin(selected_groups)].copy()
        pivot = (
            plot_src.pivot_table(
                index="week_end_date",
                columns="group_name",
                values=trend_metric,
                aggfunc="mean",
            )
            .sort_index()
        )
        if len(pivot) <= 1:
            st.caption(
                "Only 1 weekly snapshot exists so far; line chart appears automatically as more Friday runs are saved."
            )
            st.dataframe(pivot, use_container_width=True)
        else:
            st.line_chart(pivot, use_container_width=True)

    st.divider()

    st.subheader("Constituent Stock Ranking Within Group")
    if df_scored_results is None or df_scored_results.empty:
        st.caption("Pass `df_scored_results` to rank individual stocks inside a group.")
        return

    d1, d2 = st.columns([2.0, 1.0])
    with d1:
        drill_group = st.selectbox(
            "Select Group to Rank Stocks",
            options=ranked_df["group_name"].dropna().tolist(),
            key="sm_drill_group",
        )
    with d2:
        only_traded = st.checkbox(
            "Show only already-traded stocks",
            value=False,
            key="sm_only_traded",
        )

    stocks_ranked = rank_stocks_in_group_composite(
        stocks_df=df_scored_results,
        tier=selected_tier,
        group_name=drill_group,
        open_journal_df=open_journal_df,
        closed_journal_df=closed_journal_df,
    )

    if only_traded and not stocks_ranked.empty:
        stocks_ranked = stocks_ranked[stocks_ranked["is_traded"]].reset_index(drop=True)

    if stocks_ranked.empty:
        st.info(f"No matching stocks found for `{drill_group}` in `{selected_tier}`.")
    else:
        stock_cols = [
            c
            for c in (
                "group_rank",
                "Ticker",
                "Instrument",
                "traded_status",
                "ACTION",
                "group_composite_score",
                "REVISION SCORE",
                "Nifty 500 [OTP] (P-82%)",
                "Sector Index (P-82%)",
                "Sharpe_Ratio",
                "Review_Score",
                "Nifty_Alpha",
            )
            if c in stocks_ranked.columns
        ]
        view_df = stocks_ranked[stock_cols].copy()
        if "group_composite_score" in view_df.columns:
            view_df["group_composite_score"] = pd.to_numeric(
                view_df["group_composite_score"], errors="coerce"
            ).apply(lambda v: f"{v:.2f}" if pd.notna(v) else "-")

        def _highlight_traded(row: pd.Series) -> list[str]:
            status = str(row.get("traded_status", "")).strip().upper()
            if status in ["OPEN_POSITION", "OPEN + CLOSED"]:
                return ["background-color: rgba(25, 135, 84, 0.16);"] * len(row)
            if "CLOSED_TRADE" in status:
                return ["background-color: rgba(13, 110, 253, 0.08);"] * len(row)
            return [""] * len(row)

        st.dataframe(
            view_df.style.apply(_highlight_traded, axis=1),
            use_container_width=True,
            hide_index=True,
        )