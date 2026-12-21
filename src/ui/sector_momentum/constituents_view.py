from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from src.analytics.momentum import rank_stocks_in_group_composite
from src.ui.allocation_config import (
    get_universe_allocation,
    reset_universe_allocation,
    save_universe_allocation,
)
from src.ui.common import (
    LEGACY_WEEK_COLS,
    MONTH_PRIOR_COLS,
    get_prior_history_cols,
    normalize_remark_cell,
)
from src.ui.sector_momentum.constants import (
    ADDITIONAL_CONSTITUENT_COLS,
    INITIAL_CONSTITUENT_COLS,
    INTERNAL_RANK_COLS,
)
from src.ui.sector_momentum.data import (
    _dedupe_columns,
    _enrich_constituents_with_scores,
    _is_not_traded_status,
    _save_constituent_remarks,
    style_constituent_row,
)
from src.ui.sector_momentum.sizing import (
    _apply_open_position_allocations,
    _apply_universe_sizing,
    _attach_composite_breakdown_cols,
    _build_column_config,
    _format_numeric_precision,
)

REMARKS_OPTIONS: list[str] = [
    "None",
    "Already In Trade",
    "F&P - CTLB",
    "F&P - YTB",
    "C & H - CTLB",
    "C & H - YTB",
    "Watchlist - WFNO",
    "Indepth Analysis",
    "Bottom Momentum",
]


def _normalize_remarks_for_editor(val: Any, is_open_or_traded: bool = False) -> str:
    normalized = normalize_remark_cell(val)
    if normalized is None:
        text = "" if val is None or (isinstance(val, float) and pd.isna(val)) else str(val).strip()
    else:
        text = str(normalized).strip()

    if not text or text.lower() in {"none", "nan", "null", "-"}:
        return "Already In Trade" if is_open_or_traded else "None"

    if text in REMARKS_OPTIONS:
        return text

    # Case-insensitive fallback match against known options
    lower_map = {opt.lower(): opt for opt in REMARKS_OPTIONS}
    return lower_map.get(text.lower(), text)


def _normalize_remarks_for_save(val: Any) -> str | None:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    text = str(val).strip()
    if not text or text.lower() in {"none", "nan", "null", "-"}:
        return None
    return text


def render_constituents_section(
    supabase: Any,
    scores_table: str,
    df_scored_results: pd.DataFrame | None,
    open_journal_df: pd.DataFrame | None,
    closed_journal_df: pd.DataFrame | None,
    ranked_df: pd.DataFrame,
    selected_tier: str,
    uni_key: str,
    uni_label: str,
    scope: str | None,
    group_name: str | None,
    is_monthly: bool,
    edit_allowed: bool,
    role_label: str,
    kp: str,
    remarks_status_key: str,
    alloc_status_key: str,
    remarks_options: list[str] | None = None,
) -> None:
    total_capital, allocation_pct = get_universe_allocation(uni_key)
    per_stock_cap = total_capital * allocation_pct
    options = list(dict.fromkeys(["None", *(remarks_options or REMARKS_OPTIONS)]))

    hdr_l, hdr_r = st.columns([4.0, 1.3])
    with hdr_l:
        st.subheader(f"Constituent Stock Ranking Within Group — {uni_label}")
        st.caption(
            "Composite weights: **REVISION SCORE (0.60)** + **Nifty 500 [OTP] (P-82%) (0.30)** + "
            f"**Sharpe_Ratio (0.10)** \
            \n Sizing: **₹{total_capital:,.0f}** × **{allocation_pct * 100:.2f}%** = "
            f"**₹{per_stock_cap:,.0f}**/stock (OPEN_POSITION subtracts Invested)."
        )

    if df_scored_results is None or df_scored_results.empty:
        st.caption("No scored stocks available for this group.")
        return

    group_options = ranked_df["group_name"].dropna().tolist()
    d1, d2, d3, d4, d5 = st.columns([2.0, 1.3, 1.1, 0.9, 1.1])
    with d1:
        drill_group = st.selectbox("Select Group to Rank Stocks", options=group_options, key=f"{kp}_drill_group")
    with d2:
        sym_query = (
            st.text_input("Search Symbol", placeholder="Search symbol...", key=f"{kp}_drill_search")
            .strip()
            .upper()
        )
    with d3:
        act_col_src = next((c for c in ("ACTION", "Action", "action") if c in df_scored_results.columns), None)
        if act_col_src:
            act_opts = ["All Actions"] + sorted(
                a for a in df_scored_results[act_col_src].dropna().astype(str).str.strip().unique() if a and a != "-"
            )
            sel_action = st.selectbox("Action", options=act_opts, key=f"{kp}_drill_action")
        else:
            sel_action = "All Actions"
    with d4:
        st.write("")
        only_traded = st.checkbox("Only traded", value=False, key=f"{kp}_only_traded")
    with d5:
        st.write("")
        show_all_cols = st.checkbox("Show all columns", value=False, key=f"{kp}_show_all_cols")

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
        return

    enriched_stocks = _enrich_constituents_with_scores(
        stocks_ranked=stocks_ranked,
        scores_df=df_scored_results,
        is_monthly=is_monthly,
    )

    sym_col_view = next((c for c in ("Instrument", "Ticker", "Symbol") if c in enriched_stocks.columns), None)
    if sym_query and sym_col_view:
        enriched_stocks = enriched_stocks[
            enriched_stocks[sym_col_view].astype(str).str.upper().str.contains(sym_query, na=False)
        ].reset_index(drop=True)

    act_col_view = next((c for c in ("ACTION", "Action", "action") if c in enriched_stocks.columns), None)
    if sel_action != "All Actions" and act_col_view:
        enriched_stocks = enriched_stocks[
            enriched_stocks[act_col_view].astype(str).str.strip() == sel_action
        ].reset_index(drop=True)

    if enriched_stocks.empty:
        st.info(f"No stocks match the current filters in `{drill_group}` ({uni_label}).")
        return

    enriched_stocks = _attach_composite_breakdown_cols(enriched_stocks)
    enriched_stocks = _apply_universe_sizing(
        df=enriched_stocks,
        total_capital=total_capital,
        allocation_pct=allocation_pct,
    )
    enriched_stocks = _apply_open_position_allocations(
        df=enriched_stocks,
        open_journal_df=open_journal_df,
    )

    prior_cols = get_prior_history_cols(
        universe=uni_key,
        scope=scope,
        group_name=group_name,
        table_name=scores_table,
    )

    resolved_initial_cols: list[str] = []
    for c in INITIAL_CONSTITUENT_COLS:
        if c in LEGACY_WEEK_COLS:
            if is_monthly:
                continue
            resolved_initial_cols.append(c)
        else:
            resolved_initial_cols.append(c)
            if c == "ACTION" and is_monthly:
                for pc in prior_cols:
                    if pc not in resolved_initial_cols:
                        resolved_initial_cols.append(pc)

    if show_all_cols:
        stock_cols: list[str] = []
        for c in resolved_initial_cols:
            if c in enriched_stocks.columns and c not in stock_cols:
                stock_cols.append(c)
                if c == "group_composite_score":
                    for dc in ("rev_0_100", "otp_0_100", "sharpe_0_100"):
                        if dc in enriched_stocks.columns and dc not in stock_cols:
                            stock_cols.append(dc)
        for c in ADDITIONAL_CONSTITUENT_COLS:
            if c in enriched_stocks.columns and c not in stock_cols:
                stock_cols.append(c)
        for c in enriched_stocks.columns:
            if (
                c not in stock_cols
                and c not in INTERNAL_RANK_COLS
                and c not in LEGACY_WEEK_COLS
                and c not in MONTH_PRIOR_COLS
            ):
                stock_cols.append(c)
    else:
        stock_cols = [c for c in resolved_initial_cols if c in enriched_stocks.columns]

    stock_cols = list(dict.fromkeys(stock_cols))
    view_df = _dedupe_columns(enriched_stocks[stock_cols].copy())
    if is_monthly:
        stale_weeks = [c for c in LEGACY_WEEK_COLS if c in view_df.columns]
        if stale_weeks:
            view_df = view_df.drop(columns=stale_weeks, errors="ignore")

    if "REMARKS" in view_df.columns:
        if "traded_status" in view_df.columns:
            open_or_traded_mask = ~view_df["traded_status"].map(_is_not_traded_status)
        else:
            open_or_traded_mask = pd.Series(False, index=view_df.index)
        view_df["REMARKS"] = [
            _normalize_remarks_for_editor(val, is_open_or_traded=bool(flag))
            for val, flag in zip(view_df["REMARKS"], open_or_traded_mask)
        ]
        # Ensure any unexpected existing string values remain selectable in the dropdown
        for existing_val in view_df["REMARKS"].dropna().astype(str).unique():
            if existing_val not in options:
                options.append(existing_val)

    view_df = _format_numeric_precision(view_df)

    st.caption(
        f"Showing {len(view_df)} of {len(stocks_ranked)} stocks in `{drill_group}` • "
        f"{'All columns' if show_all_cols else 'Initial columns'}"
    )

    st.markdown(
        """
        <style>
        [data-testid="stDataEditor"] [data-testid="stDataFrameResizable"] {
            font-size: 0.85rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    column_config = _build_column_config(list(view_df.columns))
    if "REMARKS" in column_config or "REMARKS" in view_df.columns:
        column_config["REMARKS"] = st.column_config.SelectboxColumn(
            "REMARKS",
            options=options,
            required=False,
            disabled=not edit_allowed,
        )

    styled_view_df = view_df.style.apply(style_constituent_row, axis=1)

    if not edit_allowed:
        st.caption(f"Read-only view for role `{role_label}`.")
        st.dataframe(styled_view_df, hide_index=True, width="stretch", column_config=column_config)
        return

    readonly_cols = [c for c in view_df.columns if c != "REMARKS"]
    editor_key = f"{kp}_remarks_editor_{drill_group}_{sel_action}_{int(show_all_cols)}"

    edited_view_df = st.data_editor(
        styled_view_df,
        key=editor_key,
        disabled=readonly_cols,
        hide_index=True,
        width="stretch",
        num_rows="fixed",
        column_config=column_config,
    )

    guarded_edited_df = _dedupe_columns(edited_view_df.copy())
    if "traded_status" in guarded_edited_df.columns and "REMARKS" in guarded_edited_df.columns:
        traded_mask = ~guarded_edited_df["traded_status"].map(_is_not_traded_status)
        guarded_edited_df.loc[traded_mask, "REMARKS"] = view_df.loc[traded_mask, "REMARKS"].values

    if "REMARKS" in guarded_edited_df.columns:
        guarded_edited_df["REMARKS"] = guarded_edited_df["REMARKS"].map(_normalize_remarks_for_save)

    save_orig_df = view_df.copy()
    if "REMARKS" in save_orig_df.columns:
        save_orig_df["REMARKS"] = save_orig_df["REMARKS"].map(_normalize_remarks_for_save)

    if st.button(f"Save Remarks ({uni_label})", key=f"{editor_key}_save", type="primary"):
        try:
            saved_count, _ = _save_constituent_remarks(
                supabase=supabase,
                table_name=scores_table,
                original_df=save_orig_df,
                edited_df=guarded_edited_df,
            )
            if saved_count > 0:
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