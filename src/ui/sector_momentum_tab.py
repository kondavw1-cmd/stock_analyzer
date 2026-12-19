from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pandas as pd
import streamlit as st

from src.ui.auth import get_current_role, has_permission
from src.utils.momentum import (
    TIER_COLUMN_MAP,
    _normalize_group_label,
    _normalize_symbol,
    attach_leadership_ranking,
    build_weekly_hierarchy_snapshots,
    extract_traded_symbol_sets,
    rank_stocks_in_group_composite,
)

TIER_ORDER = ["SECTOR", "MACRO_ECONOMIC_SECTOR", "INDUSTRY", "BASIC_INDUSTRY"]

CONSTITUENT_STOCK_COLS = [
    "group_rank",
    "Instrument",
    "traded_status",
    "ACTION",
    "group_composite_score",
    "REVISION SCORE",
    "Nifty 500 [OTP] (P-82%)",
    "Sector Index (P-82%)",
    "Sharpe_Ratio",
    "ATP (P-75%)",
    "ATH (P-66%)",
    "Allowed Investment",
    "Allowed Shares",
    "REMARKS",
    "Week 1",
    "Week 2",
    "Week 3",
    "Week 4",
    "Review_Score",
    "Nifty_Alpha",
]


def _render_stored_status(status_key: str) -> None:
    if status_key in st.session_state:
        level, msg = st.session_state.pop(status_key)
        if level == "success":
            st.success(msg)
        elif level == "info":
            st.info(msg)
        else:
            st.error(msg)


def resolve_scores_table(universe_key: str) -> str:
    """Resolves the universe-specific scores table used to persist REMARKS."""
    if universe_key == "nifty_1000_ex_750":
        return "universe_1000_ex_750_scores"
    return "universe_of_750_stocks_scores"


def _normalize_remark_value(val: Any) -> str | None:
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


def _is_not_traded_status(val: Any) -> bool:
    return str(val or "").strip().upper() == "NOT_TRADED"


def _save_constituent_remarks(
    supabase: Any,
    table_name: str,
    original_df: pd.DataFrame,
    edited_df: pd.DataFrame,
) -> tuple[int, dict[str, str | None]]:
    """Persists changed REMARKS values back to Supabase keyed by Instrument."""
    if not has_permission("edit_remarks"):
        raise PermissionError("Your current role does not have permission to edit REMARKS.")

    if supabase is None or not table_name or "REMARKS" not in edited_df.columns:
        return 0, {}

    inst_col = next(
        (c for c in ("Instrument", "Ticker", "Symbol") if c in original_df.columns and c in edited_df.columns),
        None,
    )
    if not inst_col:
        return 0, {}

    orig_map: dict[str, str | None] = {}
    for _, row in original_df.iterrows():
        key = _normalize_symbol(row.get(inst_col))
        if key:
            orig_map[key] = _normalize_remark_value(
                row.get("REMARKS") if "REMARKS" in original_df.columns else None
            )

    updates_by_key: dict[str, str | None] = {}
    raw_updates: list[tuple[str, str | None]] = []

    for _, row in edited_df.iterrows():
        if "traded_status" in edited_df.columns and not _is_not_traded_status(row.get("traded_status")):
            continue

        raw_inst = row.get(inst_col)
        key = _normalize_symbol(raw_inst)
        if not key or raw_inst is None or str(raw_inst).strip() == "":
            continue

        new_val = _normalize_remark_value(row.get("REMARKS"))
        old_val = orig_map.get(key)
        if new_val != old_val:
            updates_by_key[key] = new_val
            raw_updates.append((str(raw_inst).strip(), new_val))

    if not raw_updates:
        return 0, {}

    updated_rows = 0
    for inst_val, new_remark in raw_updates:
        res = (
            supabase.table(table_name)
            .update({"REMARKS": new_remark})
            .eq("Instrument", inst_val)
            .execute()
        )
        hit_count = len(res.data) if getattr(res, "data", None) else 0
        if hit_count == 0 and not inst_val.upper().endswith(".NS"):
            res_ns = (
                supabase.table(table_name)
                .update({"REMARKS": new_remark})
                .eq("Instrument", f"{inst_val}.NS")
                .execute()
            )
            hit_count = len(res_ns.data) if getattr(res_ns, "data", None) else 0
        updated_rows += max(hit_count, 1)

    st.cache_data.clear()
    return updated_rows, updates_by_key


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


def resolve_history_table(
    universe_key: str,
    history_table: str | None = None,
) -> str:
    if history_table and str(history_table).strip():
        return str(history_table).strip()
    if universe_key == "nifty_1000_ex_750":
        return "hierarchy_momentum_history_751_1000"
    return "hierarchy_momentum_history_750"


def format_universe_label(universe_key: str, group_name: str | None = None) -> str:
    if group_name and str(group_name).strip():
        return str(group_name).strip()
    return "Nifty 751–1000" if universe_key == "nifty_1000_ex_750" else "Nifty 750"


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


def _enrich_constituents_with_scores(
    stocks_ranked: pd.DataFrame,
    scores_df: pd.DataFrame | None,
) -> pd.DataFrame:
    """Ensures constituent stock rows include scoring, sizing, remarks, and Week 1–4 columns."""
    if stocks_ranked is None or stocks_ranked.empty:
        return pd.DataFrame()

    df = stocks_ranked.copy()
    if scores_df is not None and not scores_df.empty:
        left_sym_col = next(
            (c for c in ("Instrument", "Ticker", "Symbol") if c in df.columns),
            None,
        )
        right_sym_col = next(
            (c for c in ("Instrument", "Ticker", "Symbol") if c in scores_df.columns),
            None,
        )

        if left_sym_col and right_sym_col:
            extra_cols = [
                "ATP (P-75%)",
                "ATH (P-66%)",
                "Nifty 500 [OTP] (P-82%)",
                "Sector Index (P-82%)",
                "Allowed Investment",
                "Allowed Shares",
                "REMARKS",
                "REVISION SCORE",
                "ACTION",
                "Sharpe_Ratio",
                "Week 1",
                "Week 2",
                "Week 3",
                "Week 4",
                "Review_Score",
                "Nifty_Alpha",
            ]
            cols_to_pull = [c for c in extra_cols if c in scores_df.columns]
            if cols_to_pull:
                df["_sym_key"] = df[left_sym_col].apply(_normalize_symbol)
                score_lookup = scores_df[[right_sym_col, *cols_to_pull]].copy()
                score_lookup["_sym_key"] = score_lookup[right_sym_col].apply(_normalize_symbol)
                score_lookup = (
                    score_lookup.drop_duplicates(subset=["_sym_key"], keep="last")
                    .drop(columns=[right_sym_col])
                    .set_index("_sym_key")
                )

                for col in cols_to_pull:
                    mapped = df["_sym_key"].map(score_lookup[col])
                    if col in df.columns:
                        df[col] = df[col].combine_first(mapped)
                    else:
                        df[col] = mapped

                df = df.drop(columns=["_sym_key"], errors="ignore")

    for col in CONSTITUENT_STOCK_COLS:
        if col not in df.columns:
            df[col] = None

    return df


@st.cache_data(ttl=300)
def load_momentum_history(
    _supabase: Any,
    table_name: str,
    weeks: int = 52,
) -> pd.DataFrame:
    """Loads up to `weeks` of snapshot rows from a universe-specific momentum table."""
    if _supabase is None or not table_name:
        return pd.DataFrame()

    cutoff_date = (date.today() - timedelta(weeks=weeks)).isoformat()

    try:
        res = (
            _supabase.table(table_name)
            .select("*")
            .gte("week_end_date", cutoff_date)
            .order("week_end_date", desc=False)
            .limit(10000)
            .execute()
        )
    except Exception:
        return pd.DataFrame()

    rows = res.data or []
    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows)
    if "week_end_date" in df.columns:
        df["week_end_date"] = pd.to_datetime(df["week_end_date"], errors="coerce")
    if "tier" in df.columns:
        df["tier"] = df["tier"].astype(str).str.strip().str.upper()
    return df


def _compute_fallback_snapshots(
    df_scored_results: pd.DataFrame | None,
    ranking_mode: str,
    min_leader_score: float = 55.0,
) -> pd.DataFrame:
    """Fallback snapshot builder when a group's history table has no rows yet."""
    if df_scored_results is None or df_scored_results.empty:
        return pd.DataFrame()

    ref_date = date.today().isoformat()
    if "run_date" in df_scored_results.columns and df_scored_results["run_date"].notna().any():
        ref_date = str(df_scored_results["run_date"].dropna().iloc[-1])[:10]

    try:
        snaps = build_weekly_hierarchy_snapshots(
            df_scored=df_scored_results,
            prior_snapshots_df=pd.DataFrame(),
            ref_date=ref_date,
            include_leadership=True,
            ranking_mode=ranking_mode,
            min_leader_score=min_leader_score,
        )
    except TypeError:
        snaps = build_weekly_hierarchy_snapshots(
            df_scored=df_scored_results,
            prior_snapshots_df=pd.DataFrame(),
            ref_date=ref_date,
        )

    if snaps is None or snaps.empty:
        return pd.DataFrame()

    out = snaps.copy()
    dt = pd.to_datetime(ref_date, errors="coerce") or pd.Timestamp.today()
    if "snapshot_week" not in out.columns:
        iso = dt.isocalendar()
        out["snapshot_week"] = f"{iso.year}-W{int(iso.week):02d}"
    if "week_end_date" not in out.columns:
        out["week_end_date"] = dt
    else:
        out["week_end_date"] = pd.to_datetime(out["week_end_date"], errors="coerce").fillna(dt)
    if "tier" in out.columns:
        out["tier"] = out["tier"].astype(str).str.strip().str.upper()
    return out


def render_sector_momentum_tab(
    supabase: Any,
    df_scored_results: pd.DataFrame | None = None,
    open_journal_df: pd.DataFrame | None = None,
    closed_journal_df: pd.DataFrame | None = None,
    universe: str | None = None,
    scope: str | None = None,
    group_name: str | None = None,
    history_table: str | None = None,
    **kwargs: Any,
) -> None:
    uni_key = normalize_universe_key(universe=universe, scope=scope, group_name=group_name)
    uni_label = format_universe_label(uni_key, group_name=group_name)
    target_table = resolve_history_table(uni_key, history_table=history_table)
    scores_table = resolve_scores_table(uni_key)
    kp = f"sm_{uni_key}"
    remarks_status_key = f"{kp}_remarks_status"

    if "can_edit_remarks" in kwargs:
        can_edit_remarks = bool(kwargs["can_edit_remarks"]) and has_permission("edit_remarks")
    elif "allow_edit_remarks" in kwargs:
        can_edit_remarks = bool(kwargs["allow_edit_remarks"]) and has_permission("edit_remarks")
    elif "read_only" in kwargs:
        can_edit_remarks = (not bool(kwargs["read_only"])) and has_permission("edit_remarks")
    else:
        can_edit_remarks = has_permission("edit_remarks")

    st.header(f"Sector Momentum — {uni_label}")
    _render_stored_status(remarks_status_key)

    c1, c2, c3 = st.columns([1.2, 1.3, 1.5])
    with c1:
        selected_tier = st.selectbox(
            "Hierarchy Tier",
            options=TIER_ORDER,
            index=0,
            key=f"{kp}_tier",
        )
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
        selected_week = st.selectbox(
            "Snapshot Week",
            options=weeks_sorted,
            index=0,
            key=f"{kp}_week",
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

    st.subheader(f"Historical Progression — {uni_label}")
    all_groups = sorted(tier_df["group_name"].dropna().unique())
    default_groups = ranked_df["group_name"].dropna().head(5).tolist()

    p1, p2 = st.columns([2.2, 1.0])
    with p1:
        selected_groups = st.multiselect(
            "Groups to Compare",
            options=all_groups,
            default=default_groups,
            key=f"{kp}_groups",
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

    if selected_groups and trend_metric in tier_df.columns and "week_end_date" in tier_df.columns:
        plot_src = tier_df[tier_df["group_name"].isin(selected_groups)].copy()
        plot_src["week_end_date"] = pd.to_datetime(
            plot_src["week_end_date"], errors="coerce"
        ).dt.normalize()
        plot_src = plot_src.dropna(subset=["week_end_date"])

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
                "Only 1 snapshot date exists in this table so far; a multi-point trend line appears once additional snapshots are saved."
            )
            st.dataframe(pivot, use_container_width=True)
        else:
            pivot.index = pivot.index.strftime("%Y-%m-%d")
            st.line_chart(pivot, use_container_width=True)

    st.divider()

    st.subheader(f"Constituent Stock Ranking Within Group — {uni_label}")
    if df_scored_results is None or df_scored_results.empty:
        st.caption("No scored stocks available for this group.")
        return

    group_options = ranked_df["group_name"].dropna().tolist()
    d1, d2 = st.columns([2.0, 1.0])
    with d1:
        drill_group = st.selectbox(
            "Select Group to Rank Stocks",
            options=group_options,
            key=f"{kp}_drill_group",
        )
    with d2:
        only_traded = st.checkbox(
            "Show only already-traded stocks",
            value=False,
            key=f"{kp}_only_traded",
        )

    stocks_ranked = rank_stocks_in_group_composite(
        stocks_df=df_scored_results,
        tier=selected_tier,
        group_name=drill_group,
        open_journal_df=open_journal_df,
        closed_journal_df=closed_journal_df,
    )

    if only_traded and not stocks_ranked.empty and "is_traded" in stocks_ranked.columns:
        stocks_ranked = stocks_ranked[stocks_ranked["is_traded"]].reset_index(drop=True)

    if stocks_ranked.empty:
        st.info(f"No matching stocks found for `{drill_group}` in `{selected_tier}` ({uni_label}).")
    else:
        enriched_stocks = _enrich_constituents_with_scores(
            stocks_ranked=stocks_ranked,
            scores_df=df_scored_results,
        )
        stock_cols = [
            c
            for c in CONSTITUENT_STOCK_COLS
            if c in enriched_stocks.columns
            and (c not in {"Review_Score", "Nifty_Alpha"} or enriched_stocks[c].notna().any())
        ]
        view_df = enriched_stocks[stock_cols].copy()
        view_df["REMARKS"] = view_df["REMARKS"].map(_normalize_remark_value)
        if "group_composite_score" in view_df.columns:
            view_df["group_composite_score"] = pd.to_numeric(
                view_df["group_composite_score"], errors="coerce"
            ).apply(lambda v: f"{v:.2f}" if pd.notna(v) else "-")

        styled_view_df = view_df.style.apply(style_constituent_row, axis=1)

        if not can_edit_remarks:
            st.caption(f"Read-only view for role `{get_current_role()}`.")
            st.dataframe(
                styled_view_df,
                hide_index=True,
                use_container_width=True,
            )
            return

        readonly_cols = [c for c in view_df.columns if c != "REMARKS"]
        editor_key = f"{kp}_remarks_editor_{selected_tier}_{drill_group}_{int(only_traded)}"

        edited_view_df = st.data_editor(
            styled_view_df,
            key=editor_key,
            disabled=readonly_cols,
            hide_index=True,
            use_container_width=True,
            num_rows="fixed",
            column_config={
                "REMARKS": st.column_config.TextColumn(
                    "REMARKS",
                    help="Edit REMARKS on NOT_TRADED rows; OPEN / CLOSED rows are protected on save.",
                    max_chars=250,
                )
            },
        )

        guarded_edited_df = edited_view_df.copy()
        if "traded_status" in guarded_edited_df.columns and "REMARKS" in guarded_edited_df.columns:
            traded_mask = ~guarded_edited_df["traded_status"].map(_is_not_traded_status)
            guarded_edited_df.loc[traded_mask, "REMARKS"] = view_df.loc[traded_mask, "REMARKS"].values

        if st.button(f"Save Remarks ({uni_label})", key=f"{editor_key}_save", type="primary"):
            try:
                saved_count, updates_map = _save_constituent_remarks(
                    supabase=supabase,
                    table_name=scores_table,
                    original_df=view_df,
                    edited_df=guarded_edited_df,
                )
                if saved_count > 0:
                    if (
                        df_scored_results is not None
                        and not df_scored_results.empty
                        and "REMARKS" in df_scored_results.columns
                    ):
                        sym_col = next(
                            (c for c in ("Instrument", "Ticker", "Symbol") if c in df_scored_results.columns),
                            None,
                        )
                        if sym_col:
                            mask = (
                                df_scored_results[sym_col]
                                .map(_normalize_symbol)
                                .isin(updates_map.keys())
                            )
                            df_scored_results.loc[mask, "REMARKS"] = (
                                df_scored_results.loc[mask, sym_col]
                                .map(_normalize_symbol)
                                .map(updates_map)
                            )
                    st.session_state[remarks_status_key] = (
                        "success",
                        f"Updated {saved_count} NOT_TRADED remark(s) in `{scores_table}`.",
                    )
                else:
                    st.session_state[remarks_status_key] = (
                        "info",
                        "No `NOT_TRADED` `REMARKS` changes to save.",
                    )
            except Exception as exc:
                st.session_state[remarks_status_key] = (
                    "error",
                    f"Could not save `REMARKS` to `{scores_table}`: {exc}",
                )
            st.rerun()