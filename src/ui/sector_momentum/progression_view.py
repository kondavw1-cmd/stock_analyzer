from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st


def _get_default_leader_improving_groups(
    ranked_df: pd.DataFrame,
    all_groups: list[str],
    fallback_limit: int = 5,
) -> list[str]:
    valid_set = set(all_groups)
    defaults: list[str] = []

    if not ranked_df.empty and "group_name" in ranked_df.columns:
        if "leadership_status" in ranked_df.columns:
            status_norm = ranked_df["leadership_status"].astype(str).str.strip().str.upper()
            matched = ranked_df.loc[status_norm.isin({"LEADER", "IMPROVING"}), "group_name"]
            for grp in matched.dropna().astype(str):
                if grp in valid_set and grp not in defaults:
                    defaults.append(grp)

        if not defaults:
            for grp in ranked_df["group_name"].dropna().astype(str).head(fallback_limit):
                if grp in valid_set and grp not in defaults:
                    defaults.append(grp)

    if not defaults:
        defaults = all_groups[:fallback_limit]

    return defaults


def render_progression_section(
    tier_df: pd.DataFrame,
    ranked_df: pd.DataFrame,
    uni_label: str,
    kp: str,
    selected_tier: str | None = None,
    selected_week: Any = None,
) -> None:
    st.subheader(f"Historical Progression — {uni_label}")
    all_groups = sorted(tier_df["group_name"].dropna().astype(str).unique())
    default_groups = _get_default_leader_improving_groups(ranked_df, all_groups)

    tier_token = str(selected_tier or "default")
    week_token = str(selected_week if selected_week is not None else "latest")
    groups_key = f"{kp}_groups_{tier_token}"
    sig_key = f"{kp}_groups_sig"
    current_sig = f"{tier_token}|{week_token}"

    # Re-seed defaults whenever Hierarchy Tier (or Snapshot Week) changes
    if st.session_state.get(sig_key) != current_sig:
        st.session_state[sig_key] = current_sig
        st.session_state[groups_key] = default_groups
    elif groups_key in st.session_state:
        st.session_state[groups_key] = [
            g for g in st.session_state[groups_key] if g in set(all_groups)
        ]

    p1, p2, p3 = st.columns([2.0, 1.0, 1.2])
    with p1:
        selected_groups = st.multiselect(
            "Groups to Compare",
            options=all_groups,
            default=default_groups,
            key=groups_key,
            placeholder="Choose options" if not all_groups else "Select groups...",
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
            key=f"{kp}_metric",
        )
    with p3:
        view_mode = st.radio(
            "View",
            options=["Delta Bars", "Slope / Lines", "Summary Table"],
            horizontal=True,
            key=f"{kp}_prog_view",
        )

    if not (selected_groups and trend_metric in tier_df.columns and "week_end_date" in tier_df.columns):
        return

    plot_src = tier_df[tier_df["group_name"].astype(str).isin(selected_groups)].copy()
    plot_src["group_name"] = plot_src["group_name"].astype(str)
    plot_src["week_end_date"] = pd.to_datetime(plot_src["week_end_date"], errors="coerce").dt.normalize()
    plot_src["val"] = pd.to_numeric(plot_src[trend_metric], errors="coerce")
    plot_src = (
        plot_src.dropna(subset=["week_end_date", "val"])
        .groupby(["group_name", "week_end_date"], as_index=False)["val"]
        .mean()
        .sort_values(["group_name", "week_end_date"])
    )

    if plot_src.empty:
        return

    dates_sorted = sorted(plot_src["week_end_date"].unique())
    latest_dt = dates_sorted[-1]
    prev_dt = dates_sorted[-2] if len(dates_sorted) >= 2 else None

    latest_s = plot_src[plot_src["week_end_date"] == latest_dt].set_index("group_name")["val"]
    summary = pd.DataFrame({"Latest": latest_s})
    if prev_dt is not None:
        prev_s = plot_src[plot_src["week_end_date"] == prev_dt].set_index("group_name")["val"]
        summary["Prev"] = prev_s
        summary["Delta"] = summary["Latest"] - summary["Prev"]
    summary = summary.sort_values("Latest", ascending=False).reset_index()

    if view_mode == "Summary Table" or len(dates_sorted) <= 1:
        st.caption("Showing summary table (multi-point trend line appears once additional snapshots are saved).")
        st.dataframe(summary.round(2), hide_index=True, width="stretch")
        return

    if view_mode == "Delta Bars" and "Delta" in summary.columns:
        bar_chart = (
            alt.Chart(summary)
            .mark_bar()
            .encode(
                y=alt.Y("group_name:N", sort="-x", title=None),
                x=alt.X("Delta:Q", title=f"Δ {trend_metric} ({prev_dt:%Y-%m-%d} → {latest_dt:%Y-%m-%d})"),
                color=alt.condition(
                    alt.datum.Delta >= 0,
                    alt.value("#198754"),
                    alt.value("#dc3545"),
                ),
                tooltip=["group_name", "Prev", "Latest", "Delta"],
            )
            .properties(height=max(180, 36 * len(summary)))
        )
        st.altair_chart(bar_chart, use_container_width=True)
        return

    if trend_metric == "leadership_rank":
        y_scale = alt.Scale(reverse=True, zero=False, nice=True)
    else:
        val_min = float(plot_src["val"].min())
        val_max = float(plot_src["val"].max())
        pad = max((val_max - val_min) * 0.15, 1.0)
        y_domain_low = 0.0 if val_min >= 0 and (val_min - pad) < 0 else val_min - pad
        y_domain_high = (
            100.0
            if trend_metric == "leadership_score" and val_max <= 100 and (val_max + pad) > 100
            else val_max + pad
        )
        y_scale = alt.Scale(domain=[y_domain_low, y_domain_high], nice=False)

    base = alt.Chart(plot_src).encode(
        x=alt.X(
            "week_end_date:T",
            title="Snapshot Date",
            axis=alt.Axis(format="%Y-%m-%d", tickCount=len(dates_sorted)),
        ),
        y=alt.Y("val:Q", title=trend_metric, scale=y_scale),
        color=alt.Color(
            "group_name:N",
            legend=alt.Legend(orient="bottom", columns=3, title=None),
        ),
        detail="group_name:N",
        tooltip=[
            alt.Tooltip("group_name:N", title="Group"),
            alt.Tooltip("week_end_date:T", title="Date", format="%Y-%m-%d"),
            alt.Tooltip("val:Q", title=trend_metric, format=".2f"),
        ],
    )

    lines = base.mark_line(strokeWidth=2.5, interpolate="linear")
    points = base.mark_point(filled=True, size=65)
    slope_chart = (lines + points).properties(height=340)

    st.altair_chart(slope_chart, use_container_width=True)