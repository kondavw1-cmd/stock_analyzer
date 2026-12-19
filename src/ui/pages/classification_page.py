from __future__ import annotations

import ast
import json
import re

import pandas as pd
import streamlit as st

from config.universes import (
    CLASSIFICATION_KEY_MAP,
    CLASSIFICATION_TABLE,
    DEFAULT_CLASSIFICATION_SAMPLE,
)
from src.ui.components import render_page_header_and_kpis
from src.utils.supabase_repo import (
    fetch_table_data,
    load_supabase,
    upsert_classifications,
)


def _parse_classification_items(raw_text: str) -> list[dict[str, str]]:
    cleaned_text = raw_text.strip()
    if not cleaned_text:
        return []

    try:
        parsed = json.loads(cleaned_text)
    except json.JSONDecodeError:
        parsed = ast.literal_eval(cleaned_text)

    if not isinstance(parsed, list):
        raise ValueError("Expected a list of classification strings or objects.")

    rows: list[dict[str, str]] = []
    for item in parsed:
        if isinstance(item, dict):
            row = {
                "Instrument": str(item.get("Instrument", item.get("instrument", ""))).strip().upper(),
                "Macro Economic Sector": str(
                    item.get("Macro Economic Sector", item.get("Macro-Economic Sector", ""))
                ).strip(),
                "Sector": str(item.get("Sector", item.get("sector", ""))).strip(),
                "Industry": str(item.get("Industry", item.get("industry", ""))).strip(),
                "Basic Industry": str(item.get("Basic Industry", item.get("basic industry", ""))).strip(),
            }
            if row["Instrument"]:
                rows.append(row)
            continue

        text = str(item)
        row = {
            "Instrument": "",
            "Macro Economic Sector": "",
            "Sector": "",
            "Industry": "",
            "Basic Industry": "",
        }
        inst_match = re.search(r"\bInstrument\s+([A-Za-z0-9_\-.&]+)", text, flags=re.IGNORECASE)
        if inst_match:
            row["Instrument"] = inst_match.group(1).strip().upper()

        for line in text.splitlines():
            parts = re.split(r"\t+|\s{2,}", line.strip(), maxsplit=1)
            if len(parts) == 2:
                mapped_col = CLASSIFICATION_KEY_MAP.get(parts[0].strip().lower())
                if mapped_col:
                    row[mapped_col] = parts[1].strip()

        if row["Instrument"]:
            rows.append(row)

    return rows


def page_four_level_classification() -> None:
    render_page_header_and_kpis(
        pd.DataFrame(),
        pd.DataFrame(),
        "🏷️ 4-Level Classification",
        "Common Macro Economic Sector, Sector, Industry, and Basic Industry mapping",
        show_kpis=False,
    )

    existing_df = fetch_table_data(CLASSIFICATION_TABLE, warn_on_error=False)
    if existing_df.empty:
        existing_df = fetch_table_data("universe_of_750_stocks_scores", warn_on_error=False)

    if not existing_df.empty:
        cls_cols = [
            c
            for c in [
                "Instrument",
                "Symbol",
                "Macro Economic Sector",
                "Sector",
                "Industry",
                "Basic Industry",
            ]
            if c in existing_df.columns
        ]
        if cls_cols:
            q = (
                st.text_input(
                    "Filter Classified Stocks",
                    placeholder="Search symbol or sector...",
                    label_visibility="collapsed",
                    key="common_cls_search",
                )
                .strip()
                .upper()
            )
            view_cls = existing_df[cls_cols].copy()
            if q:
                mask = pd.Series(False, index=view_cls.index)
                for c in view_cls.columns:
                    mask = mask | view_cls[c].astype(str).str.upper().str.contains(q, na=False)
                view_cls = view_cls[mask]
            st.subheader("Existing Classifications")
            st.dataframe(view_cls, use_container_width=True, hide_index=True, height=360)

    st.markdown("---")
    st.subheader("Parse & Upsert Classification Blocks")
    raw_input = st.text_area(
        "Paste Classification JSON / List",
        value=DEFAULT_CLASSIFICATION_SAMPLE,
        height=150,
        key="common_cls_raw",
    )

    if st.button("Parse Classification", key="common_cls_parse"):
        try:
            parsed_rows = _parse_classification_items(raw_input)
            if not parsed_rows:
                st.session_state.pop("parsed_classification_rows", None)
                st.warning("No valid classification items found.")
            else:
                st.session_state["parsed_classification_rows"] = parsed_rows
        except Exception as exc:
            st.session_state.pop("parsed_classification_rows", None)
            st.error(f"Failed to parse classification input: {exc}")

    parsed_rows = st.session_state.get("parsed_classification_rows")
    if parsed_rows:
        st.dataframe(pd.DataFrame(parsed_rows), use_container_width=True, hide_index=True)
        supabase = load_supabase()
        if supabase and st.button(f"Upsert to `{CLASSIFICATION_TABLE}`", key="common_cls_upsert"):
            upsert_classifications(CLASSIFICATION_TABLE, parsed_rows)
            st.session_state.pop("parsed_classification_rows", None)
            st.success(f"Upserted {len(parsed_rows)} rows into `{CLASSIFICATION_TABLE}`.")