from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from src.db.supabase_repo import invalidate_table_cache
from src.utils.common import normalize_nullable_text, normalize_symbol


def resolve_scores_table_for_universe(universe_key: str) -> str:
    """Returns the Supabase scores table for the normalized universe key."""
    if universe_key == "nifty_1000_ex_750":
        return "universe_1000_ex_750_scores"
    return "universe_of_750_stocks_scores"


def save_remarks_updates(
    supabase: Any,
    table_name: str,
    original_df: pd.DataFrame,
    edited_df: pd.DataFrame,
    instrument_col: str = "Instrument",
    remarks_col: str = "REMARKS",
) -> tuple[int, dict[str, str | None]]:
    """Compares edited_df vs original_df on remarks_col and updates changed rows in Supabase."""
    if (
        supabase is None
        or not table_name
        or original_df is None
        or edited_df is None
        or remarks_col not in edited_df.columns
    ):
        return 0, {}

    orig_inst_col = next(
        (c for c in (instrument_col, "Instrument", "Ticker", "Symbol") if c in original_df.columns),
        None,
    )
    edit_inst_col = next(
        (c for c in (instrument_col, "Instrument", "Ticker", "Symbol") if c in edited_df.columns),
        None,
    )
    if not orig_inst_col or not edit_inst_col:
        return 0, {}

    orig_map: dict[str, str | None] = {}
    for _, row in original_df.iterrows():
        key = normalize_symbol(row.get(orig_inst_col))
        if key:
            orig_map[key] = normalize_nullable_text(
                row.get(remarks_col) if remarks_col in original_df.columns else None
            )

    updates_by_sym: dict[str, str | None] = {}
    raw_updates: list[tuple[str, str | None]] = []

    for _, row in edited_df.iterrows():
        raw_inst = row.get(edit_inst_col)
        key = normalize_symbol(raw_inst)
        if not key or raw_inst is None or str(raw_inst).strip() == "":
            continue
        new_val = normalize_nullable_text(row.get(remarks_col))
        if new_val != orig_map.get(key):
            updates_by_sym[key] = new_val
            raw_updates.append((str(raw_inst).strip(), new_val))

    if not raw_updates:
        return 0, {}

    updated_count = 0
    for inst_val, new_remark in raw_updates:
        res = (
            supabase.table(table_name)
            .update({remarks_col: new_remark})
            .eq(instrument_col, inst_val)
            .execute()
        )
        rows_hit = len(res.data) if getattr(res, "data", None) else 0
        if rows_hit == 0 and not inst_val.upper().endswith((".NS", ".BO")):
            res_ns = (
                supabase.table(table_name)
                .update({remarks_col: new_remark})
                .eq(instrument_col, f"{inst_val}.NS")
                .execute()
            )
            rows_hit = len(res_ns.data) if getattr(res_ns, "data", None) else 0
        updated_count += rows_hit

    if updated_count > 0:
        invalidate_table_cache(table_name)
    return updated_count, updates_by_sym


def render_editable_remarks_table(
    df: pd.DataFrame,
    editor_key: str,
    save_button_label: str = "Save Remarks",
    row_styler: Any = None,
    hide_index: bool = True,
    column_config: dict[str, Any] | None = None,
) -> tuple[pd.DataFrame, bool]:
    """Renders df with only REMARKS editable and a save button."""
    work_df = df.copy()
    if "REMARKS" not in work_df.columns:
        work_df["REMARKS"] = None
    work_df["REMARKS"] = work_df["REMARKS"].map(normalize_nullable_text)

    readonly_cols = [c for c in work_df.columns if c != "REMARKS"]
    merged_config: dict[str, Any] = {
        "REMARKS": st.column_config.TextColumn(
            "REMARKS",
            help="Edit remarks and click Save Remarks to persist to Supabase.",
            max_chars=250,
        )
    }
    if column_config:
        merged_config.update(column_config)

    target_for_editor = work_df.style.apply(row_styler, axis=1) if row_styler else work_df
    edited = st.data_editor(
        target_for_editor,
        key=editor_key,
        disabled=readonly_cols,
        hide_index=hide_index,
        width="stretch",
        num_rows="fixed",
        column_config=merged_config,
    )
    edited_df = edited.data.copy() if isinstance(edited, pd.io.formats.style.Styler) else edited.copy()
    save_clicked = st.button(save_button_label, key=f"{editor_key}_save_btn", type="primary")
    return edited_df, save_clicked