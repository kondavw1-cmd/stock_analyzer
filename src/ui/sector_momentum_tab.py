from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from config.settings import TIER_ORDER
from src.analytics.momentum import attach_leadership_ranking
from src.ui.auth import get_current_role, has_permission
from src.ui.common import (
    is_monthly_universe_context,
    normalize_universe_key,
    prepare_display_history_df,
    resolve_history_table,
    resolve_scores_table,
)
from src.ui.components import render_stored_status
from src.ui.sector_momentum.constituents_view import render_constituents_section
from src.ui.sector_momentum.data import (
    _compute_fallback_snapshots,
    _dedupe_columns,
    attach_group_traded_counts,
    format_universe_label,
    load_momentum_history,
)
from src.ui.sector_momentum.progression_view import render_progression_section
from src.ui.sector_momentum.sizing import _build_column_config, _format_numeric_precision

REMARKS_OPTIONS: list[str] = [
    "Already In Trade",
    "F&P - CTLB",
    "F&P - YTB",
    "C & H - CTLB",
    "C & H - YTB",
    "Watchlist - WFNO",
    "Indepth Analysis",
    "Bottom Momentum",
]


def render_sector_momentum_tab(
    supabase: Any,
    df_scored_results: pd.DataFrame | None = None,
    open_journal_df: pd.DataFrame | None = None,
    closed_journal_df: pd.DataFrame | None = None,
    universe: str | None = None,
    scope: str | None = None,
    group_name: str | None = None,
    history_table: str | None = None,
    can_edit_remarks: bool | None = None,
    allow_edit_remarks: bool | None = None,
    read_only: bool | None = None,
) -> None:
    uni_key = normalize_universe_key(universe=universe, scope=scope, group_name=group_name)
    uni_label = format_universe_label(uni_key, group_name=group_name)
    target_table = resolve_history_table(uni_key, history_table=history_table)
    scores_table = resolve_scores_table(uni_key)
    is_monthly = is_monthly_universe_context(
        universe=uni_key,
        scope=scope,
        group_name=group_name,
        table_name=scores_table,
    )
    kp = f"sm_{uni_key}"
    remarks_status_key = f"{kp}_remarks_status"
    alloc_status_key = f"{kp}_alloc_status"

    if df_scored_results is not None and not df_scored_results.empty:
        df_scored_results = _dedupe_columns(
            prepare_display_history_df(
                df_scored_results,
                universe=uni_key,
                scope=scope,
                group_name=group_name,
                table_name=scores_table,
            )
        )

    role_perm = has_permission("edit_remarks")
    if can_edit_remarks is not None:
        edit_allowed = bool(can_edit_remarks) and role_perm
    elif allow_edit_remarks is not None:
        edit_allowed = bool(allow_edit_remarks) and role_perm
    elif read_only is not None:
        edit_allowed = (not bool(read_only)) and role_perm
    else:
        edit_allowed = role_perm

    st.header(f"Sector Momentum — {uni_label}")
    render_stored_status(remarks_status_key)
    render_stored_status(alloc_status_key)

    c1, c2, c3 = st.columns([1.2, 1.3, 1.5])
    with c1:
        selected_tier = st.selectbox("Hierarchy Tier", options=TIER_ORDER, index=0, key=f"{kp}_tier")
    with c3:
        mode_label = st.radio(
            "Ranking Mode",
            options=["weighted_count", "count_first"],
            index=0,
            horizontal=True,
            key=f"{kp}_mode",
        )

    hist_df = load_momentum_history(supabase, table_name=target_table, weeks=52)
    is_live_preview = False
    if hist_df.empty and df_scored_results is not None and not df_scored_results.empty:
        hist_df = _compute_fallback_snapshots(
            df_scored_results=df_scored_results,
            ranking_mode=mode_label,
            min_leader_score=55.0,
        )
        is_live_preview = not hist_df.empty

    if hist_df is None or hist_df.empty or "tier" not in hist_df.columns:
        st.info(
            f"No snapshots found in `{target_table}` for **{uni_label}** yet. "
            f"Run your pipeline to populate `{target_table}`."
        )
        return

    tier_df = hist_df[hist_df["tier"] == selected_tier].copy()
    if tier_df.empty:
        st.warning(f"No `{selected_tier}` tier rows found in `{target_table}` for **{uni_label}**.")
        return

    weeks_sorted = sorted(tier_df["snapshot_week"].dropna().unique(), reverse=True)
    with c2:
        selected_week = st.selectbox("Snapshot Week", options=weeks_sorted, index=0, key=f"{kp}_week")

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

    leader_cnt = int((ranked_df["leadership_status"] == "LEADER").sum()) if "leadership_status" in ranked_df.columns else 0
    improving_cnt = int((ranked_df["leadership_status"] == "IMPROVING").sum()) if "leadership_status" in ranked_df.columns else 0
    total_adds = (
        int(pd.to_numeric(ranked_df["add_action_count"], errors="coerce").fillna(0).sum())
        if "add_action_count" in ranked_df.columns
        else 0
    )
    earliest_dt = tier_df["week_end_date"].min() if "week_end_date" in tier_df.columns else pd.NaT
    start_str = earliest_dt.strftime("%Y-%m-%d") if pd.notna(earliest_dt) else "N/A"
    cadence_note = "Monthly cadence" if uni_key == "nifty_750" else "Weekly cadence"
    preview_note = " • Live preview from scored stocks (table empty)" if is_live_preview else ""

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Groups Ranked", len(ranked_df))
    k2.metric("LEADERS (>= 55.0)", leader_cnt)
    k3.metric("IMPROVING (WoW)", improving_cnt)
    k4.metric("Total +ADD Signals", total_adds)

    st.caption(
        f"Table: `{target_table}` ({cadence_note}) • Tracking since **{start_str}** • "
        f"**{len(weeks_sorted)}** snapshots stored{preview_note}."
    )

    st.subheader(f"Weekly Snapshot — {selected_week} ({selected_tier}) • {uni_label}")
    if mode_label == "count_first":
        st.caption(
            "`leadership_score` (`count_first` mode): weighted 0–100 sum of `avg_review_score` (0.30) + "
            "`buy_action_pct` (0.25) + `avg_nifty_alpha` (0.20) + `qoq_profit_growth_pct` (0.15) + "
            "`wow_review_score_delta` (0.10). "
            "Sorted by `add_action_count` desc, `leadership_score` desc, "
            "`avg_review_score` desc, `group_name` asc; **LEADERS** require `leadership_score >= 55.0`."
        )
    else:
        st.caption(
            "`leadership_score` (`weighted_count` mode): weighted 0–100 sum of `avg_review_score` (0.25) + "
            "`add_action_count` (0.20) + `buy_action_pct` (0.20) + `avg_nifty_alpha` (0.15) + "
            "`qoq_profit_growth_pct` (0.10) + `wow_review_score_delta` (0.10). "
            "Sorted by `leadership_score` desc, "
            "`avg_review_score` desc, `add_action_count` desc, `group_name` asc; **LEADERS** require `leadership_score >= 55.0`."
        )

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
    snap_view = _format_numeric_precision(ranked_df[snap_cols])
    st.dataframe(
        snap_view,
        width="stretch",
        hide_index=True,
        column_config=_build_column_config(list(snap_view.columns)),
    )

    st.divider()
    render_progression_section(
        tier_df=tier_df,
        ranked_df=ranked_df,
        uni_label=uni_label,
        kp=kp,
    )

    st.divider()
    render_constituents_section(
        supabase=supabase,
        scores_table=scores_table,
        df_scored_results=df_scored_results,
        open_journal_df=open_journal_df,
        closed_journal_df=closed_journal_df,
        ranked_df=ranked_df,
        selected_tier=selected_tier,
        uni_key=uni_key,
        uni_label=uni_label,
        scope=scope,
        group_name=group_name,
        is_monthly=is_monthly,
        edit_allowed=edit_allowed,
        role_label=get_current_role(),
        kp=kp,
        remarks_status_key=remarks_status_key,
        alloc_status_key=alloc_status_key,
        remarks_options=REMARKS_OPTIONS,
    )