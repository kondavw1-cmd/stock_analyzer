from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from src.ui.auth import get_current_role, has_permission
from src.ui.components import render_page_header_and_kpis, render_stored_status
from src.utils.supabase_repo import get_session_supabase, load_universe_df


def _resolve_universe_remarks_table(group_name: str, group_cfg: dict) -> str:
    tables = group_cfg.get("universe_tables") or []
    if tables:
        return str(tables[0]).strip()

    combined = (
        f"{group_name} {group_cfg.get('key_prefix', '')} {group_cfg.get('universe_label', '')}"
    ).lower()
    normalized = combined.replace("–", "-").replace("—", "-").replace("-", "_")
    if any(token in normalized for token in ("751_1000", "1000_ex_750", "ex_750", "751")):
        return "universe_1000_ex_750_scores"
    return "universe_of_750_stocks_scores"


def _normalize_remark_cell(val: Any) -> str | None:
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


def _normalize_universe_sym(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip().upper()
    return s[:-3] if s.endswith(".NS") else s


def _persist_universe_remarks(
    target_table: str,
    original_df: pd.DataFrame,
    edited_df: pd.DataFrame,
    sym_col: str | None,
) -> tuple[int, dict[str, str | None]]:
    if not has_permission("edit_remarks"):
        raise PermissionError("Your current role does not have permission to edit REMARKS.")

    db = get_session_supabase()
    if db is None or not target_table or "REMARKS" not in edited_df.columns:
        return 0, {}

    orig_sym = (
        sym_col
        if sym_col and sym_col in original_df.columns
        else next((c for c in ["Instrument", "Symbol", "symbol"] if c in original_df.columns), None)
    )
    edit_sym = (
        sym_col
        if sym_col and sym_col in edited_df.columns
        else next((c for c in ["Instrument", "Symbol", "symbol"] if c in edited_df.columns), None)
    )
    if not orig_sym or not edit_sym:
        return 0, {}

    orig_map: dict[str, str | None] = {}
    for _, row in original_df.iterrows():
        key = _normalize_universe_sym(row.get(orig_sym))
        if key:
            orig_map[key] = _normalize_remark_cell(
                row.get("REMARKS") if "REMARKS" in original_df.columns else None
            )

    updates_by_key: dict[str, str | None] = {}
    raw_updates: list[tuple[str, str | None]] = []

    for _, row in edited_df.iterrows():
        raw_inst = row.get(edit_sym)
        key = _normalize_universe_sym(raw_inst)
        if not key or raw_inst is None or str(raw_inst).strip() == "":
            continue

        new_val = _normalize_remark_cell(row.get("REMARKS"))
        old_val = orig_map.get(key)
        if new_val != old_val:
            updates_by_key[key] = new_val
            raw_updates.append((str(raw_inst).strip(), new_val))

    if not raw_updates:
        return 0, {}

    updated_count = 0
    for inst_val, new_remark in raw_updates:
        res = (
            db.table(target_table)
            .update({"REMARKS": new_remark})
            .eq(edit_sym, inst_val)
            .execute()
        )
        hit_count = len(res.data) if getattr(res, "data", None) else 0
        if hit_count == 0 and not inst_val.upper().endswith(".NS"):
            res_ns = (
                db.table(target_table)
                .update({"REMARKS": new_remark})
                .eq(edit_sym, f"{inst_val}.NS")
                .execute()
            )
            hit_count = len(res_ns.data) if getattr(res_ns, "data", None) else 0
        updated_count += max(hit_count, 1)

    st.cache_data.clear()
    return updated_count, updates_by_key


def page_stock_universe(group_name: str, group_cfg: dict) -> None:
    prefix = group_cfg["key_prefix"]
    status_key = f"{prefix}_univ_remarks_status"
    universe_df = load_universe_df(group_cfg)
    target_table = _resolve_universe_remarks_table(group_name, group_cfg)
    can_edit_remarks = has_permission("edit_remarks")

    render_page_header_and_kpis(
        pd.DataFrame(),
        pd.DataFrame(),
        f"{group_cfg['universe_label']} — {group_name}",
        f"Screener scores, sectors, and signals strictly for {group_name}",
        show_kpis=False,
    )

    render_stored_status(status_key)

    if universe_df.empty:
        st.info(
            f"No universe records found for **{group_name}** "
            f"(checked tables: `{', '.join(group_cfg.get('universe_tables', []))}`)."
        )
        return

    sym_col = next((c for c in ["Instrument", "Symbol", "symbol"] if c in universe_df.columns), None)
    act_col = next((c for c in ["ACTION", "Action", "action"] if c in universe_df.columns), None)
    sec_col = next(
        (c for c in ["Sector", "Macro Economic Sector", "Industry"] if c in universe_df.columns),
        None,
    )

    f1, f2, f3 = st.columns([2, 1.5, 1.5])
    with f1:
        q = (
            st.text_input(
                "Search Universe",
                placeholder="Search symbol...",
                label_visibility="collapsed",
                key=f"{prefix}_univ_search",
            )
            .strip()
            .upper()
        )
    with f2:
        if act_col:
            act_opts = ["All Actions"] + sorted(
                [a for a in universe_df[act_col].dropna().astype(str).str.strip().unique() if a and a != "-"]
            )
            sel_act = st.selectbox(
                "Action", act_opts, label_visibility="collapsed", key=f"{prefix}_univ_act"
            )
        else:
            sel_act = "All Actions"
    with f3:
        if sec_col:
            sec_opts = ["All Sectors"] + sorted(
                [s for s in universe_df[sec_col].dropna().astype(str).str.strip().unique() if s and s != "-"]
            )
            sel_sec = st.selectbox(
                "Sector", sec_opts, label_visibility="collapsed", key=f"{prefix}_univ_sec"
            )
        else:
            sel_sec = "All Sectors"

    filtered = universe_df.copy()
    if q and sym_col:
        filtered = filtered[filtered[sym_col].astype(str).str.upper().str.contains(q, na=False)]
    if act_col and sel_act != "All Actions":
        filtered = filtered[filtered[act_col].astype(str).str.strip() == sel_act]
    if sec_col and sel_sec != "All Sectors":
        filtered = filtered[filtered[sec_col].astype(str).str.strip() == sel_sec]

    st.caption(f"Showing {len(filtered)} of {len(universe_df)} stocks in {group_name}")

    editable_df = filtered.copy()
    if "REMARKS" not in editable_df.columns:
        editable_df["REMARKS"] = None
    editable_df["REMARKS"] = editable_df["REMARKS"].map(_normalize_remark_cell)

    row_height = 36
    table_height = min(max((len(editable_df) + 1) * row_height + 12, 240), 780)
    editor_key = f"{prefix}_univ_remarks_editor_{sel_act}_{sel_sec}_{q}"

    if not can_edit_remarks:
        st.session_state.pop(editor_key, None)
        st.caption(f"Read-only view for role `{get_current_role()}`.")
        st.dataframe(
            editable_df,
            use_container_width=True,
            hide_index=True,
            height=table_height,
        )
        return

    readonly_cols = [c for c in editable_df.columns if c != "REMARKS"]

    edited_df = st.data_editor(
        editable_df,
        key=editor_key,
        disabled=readonly_cols,
        use_container_width=True,
        hide_index=True,
        height=table_height,
        num_rows="fixed",
        column_config={
            "REMARKS": st.column_config.TextColumn(
                "REMARKS",
                help="Edit remarks and click Save Remarks to update Supabase.",
                max_chars=250,
            )
        },
    )

    if st.button(f"Save Remarks ({group_name})", key=f"{editor_key}_save", type="primary"):
        try:
            saved_count, _ = _persist_universe_remarks(
                target_table=target_table,
                original_df=editable_df,
                edited_df=edited_df,
                sym_col=sym_col,
            )
            if saved_count > 0:
                st.session_state[status_key] = (
                    "success",
                    f"Updated {saved_count} remark(s) in `{target_table}`.",
                )
            else:
                st.session_state[status_key] = ("info", "No `REMARKS` changes to save.")
        except Exception as exc:
            st.session_state[status_key] = (
                "error",
                f"Could not save `REMARKS` to `{target_table}`: {exc}",
            )
        st.rerun()