from __future__ import annotations

import io
import re
from typing import Any

import pandas as pd
import streamlit as st

from config.settings import CLASSIFICATION_KEY_MAP
from src.db.supabase_repo import fetch_table_data, load_supabase, upsert_classifications
from src.ui.common import clamp_table_height, normalize_symbol
from src.ui.components import render_page_header_and_kpis

CLASSIFICATION_TABLE_NAME = "nifty_4level_classification"

TARGET_COLUMNS = [
    "Instrument",
    "Macro Economic Sector",
    "Sector",
    "Industry",
    "Basic Industry",
]

LEVEL_COLUMNS = TARGET_COLUMNS[1:]

COLUMN_ALIASES: dict[str, str] = {
    "instrument": "Instrument",
    "symbol": "Instrument",
    "ticker": "Instrument",
    "macro economic sector": "Macro Economic Sector",
    "macro-economic sector": "Macro Economic Sector",
    "macro_economic_sector": "Macro Economic Sector",
    "sector": "Sector",
    "industry": "Industry",
    "basic industry": "Basic Industry",
    "basic_industry": "Basic Industry",
}

_PREFIXES = sorted(
    [
        "Macro-Economic Sector",
        "Macro Economic Sector",
        "Sector",
        "Industry",
        "Basic Industry",
    ],
    key=len,
    reverse=True,
)
_PREFIX_PATTERN = re.compile(
    r"^(?:" + "|".join(re.escape(p) for p in _PREFIXES) + r")\s*[:\-\t]+\s*",
    flags=re.IGNORECASE,
)


def _normalize_col_name(col: str) -> str:
    cleaned = re.sub(r"\s+", " ", str(col).strip().lower())
    if cleaned in COLUMN_ALIASES:
        return COLUMN_ALIASES[cleaned]
    mapped = CLASSIFICATION_KEY_MAP.get(cleaned)
    return mapped if mapped in TARGET_COLUMNS else str(col).strip()


def _parse_details_block(text: Any) -> list[str]:
    if text is None or (isinstance(text, float) and pd.isna(text)):
        return ["", "", "", ""]

    lines = [line.strip() for line in str(text).splitlines() if line.strip()]
    cleaned = [_PREFIX_PATTERN.sub("", line).strip() for line in lines]
    return (cleaned + ["", "", "", ""])[:4]


def _parse_classification_csv(uploaded_file: Any) -> list[dict[str, str]]:
    raw_bytes = uploaded_file.getvalue()
    if not raw_bytes:
        return []

    df = pd.read_csv(
        io.BytesIO(raw_bytes),
        dtype=str,
        keep_default_na=False,
        encoding="utf-8-sig",
    )
    if df.empty:
        return []

    df = df.loc[:, [c for c in df.columns if df[c].astype(str).str.strip().ne("").any()]]
    if df.empty:
        return []

    df.columns = [_normalize_col_name(c) for c in df.columns]

    ticker_col = "Instrument" if "Instrument" in df.columns else df.columns[0]
    has_flattened_levels = all(col in df.columns for col in LEVEL_COLUMNS)

    rows: list[dict[str, str]] = []
    if has_flattened_levels:
        for _, record in df.iterrows():
            inst = normalize_symbol(record.get(ticker_col, ""))
            if not inst:
                continue
            rows.append(
                {
                    "Instrument": inst,
                    "Macro Economic Sector": str(record.get("Macro Economic Sector", "")).strip(),
                    "Sector": str(record.get("Sector", "")).strip(),
                    "Industry": str(record.get("Industry", "")).strip(),
                    "Basic Industry": str(record.get("Basic Industry", "")).strip(),
                }
            )
        return rows

    details_cols = [c for c in df.columns if c != ticker_col]
    if not details_cols:
        raise ValueError(
            "CSV must either include the 4 classification columns or a details column with multi-line values."
        )
    details_col = details_cols[0]

    for _, record in df.iterrows():
        inst = normalize_symbol(record.get(ticker_col, ""))
        if not inst:
            continue
        macro, sector, industry, basic = _parse_details_block(record.get(details_col, ""))
        rows.append(
            {
                "Instrument": inst,
                "Macro Economic Sector": macro,
                "Sector": sector,
                "Industry": industry,
                "Basic Industry": basic,
            }
        )

    return rows


def _sorted_unique_values(df: pd.DataFrame, col: str) -> list[str]:
    if col not in df.columns:
        return []
    vals = df[col].dropna().astype(str).map(str.strip)
    return sorted(v for v in vals.unique() if v)


def _reset_filters(key_prefix: str) -> None:
    for col in LEVEL_COLUMNS:
        st.session_state[f"{key_prefix}_{col}"] = "All"
    st.session_state[f"{key_prefix}_instrument_search"] = ""


def _render_cascading_filters(df: pd.DataFrame, key_prefix: str) -> pd.DataFrame:
    search_col, reset_col = st.columns([5, 1])
    with search_col:
        query_raw = st.text_input(
            "Search Instrument",
            placeholder="Type symbol(s), e.g. RELIANCE or TCS, INFY...",
            key=f"{key_prefix}_instrument_search",
        )
    with reset_col:
        st.markdown("<div style='height: 1.75rem;'></div>", unsafe_allow_html=True)
        st.button(
            "Clear Filters",
            key=f"{key_prefix}_reset_filters",
            on_click=_reset_filters,
            args=(key_prefix,),
        )

    filtered = df.copy()
    cols = st.columns(len(LEVEL_COLUMNS))
    for idx, col in enumerate(LEVEL_COLUMNS):
        options = _sorted_unique_values(filtered, col) if col in filtered.columns else []
        prev_val = st.session_state.get(f"{key_prefix}_{col}", "All")
        if prev_val != "All" and prev_val not in options:
            st.session_state[f"{key_prefix}_{col}"] = "All"

        with cols[idx]:
            choice = st.selectbox(
                col,
                options=["All", *options],
                key=f"{key_prefix}_{col}",
            )
        if choice != "All" and col in filtered.columns:
            filtered = filtered[filtered[col].astype(str).str.strip() == choice]

    terms = [t.strip().upper() for t in re.split(r"[,\s]+", query_raw or "") if t.strip()]
    if terms:
        inst_col = (
            "Instrument"
            if "Instrument" in filtered.columns
            else ("Symbol" if "Symbol" in filtered.columns else None)
        )
        if inst_col:
            series = filtered[inst_col].astype(str).str.upper()
            mask = pd.Series(False, index=filtered.index)
            for term in terms:
                mask = mask | series.str.contains(re.escape(term), na=False)
            filtered = filtered[mask]

    return filtered


def _render_count_summary(df: pd.DataFrame, label: str) -> None:
    metric_cols = [
        ("Instrument", "Instrument" if "Instrument" in df.columns else "Symbol"),
        ("Macro Economic Sector", "Macro Economic Sector"),
        ("Sector", "Sector"),
        ("Industry", "Industry"),
        ("Basic Industry", "Basic Industry"),
    ]
    cols = st.columns(len(metric_cols))
    for idx, (display_label, col_name) in enumerate(metric_cols):
        if col_name in df.columns:
            vals = df[col_name].dropna().astype(str).map(str.strip)
            unique_count = int(vals[vals != ""].nunique())
        else:
            unique_count = 0
        cols[idx].metric(display_label, unique_count)
    st.caption(f"{label}: {len(df)} rows")


def page_four_level_classification() -> None:
    render_page_header_and_kpis(
        pd.DataFrame(),
        pd.DataFrame(),
        "🏷️ 4-Level Classification",
        "Common Macro Economic Sector, Sector, Industry, and Basic Industry mapping",
        show_kpis=False,
    )

    existing_df = fetch_table_data(CLASSIFICATION_TABLE_NAME, warn_on_error=False)

    if not existing_df.empty:
        cls_cols = [
            c
            for c in (
                "Instrument",
                "Symbol",
                "Macro Economic Sector",
                "Sector",
                "Industry",
                "Basic Industry",
            )
            if c in existing_df.columns
        ]
        if cls_cols:
            st.subheader("Existing Classifications")
            view_cls = _render_cascading_filters(existing_df[cls_cols].copy(), key_prefix="existing_cls")
            _render_count_summary(view_cls, f"Filtered `{CLASSIFICATION_TABLE_NAME}`")
            st.dataframe(
                view_cls,
                width="stretch",
                hide_index=True,
                height=clamp_table_height(len(view_cls), min_h=200, max_h=360),
            )

    st.markdown("---")
    st.subheader("Upload & Upsert Classification CSV")

    uploaded_csv = st.file_uploader(
        "Upload Classification CSV",
        type=["csv"],
        key="common_cls_csv_upload",
    )

    if uploaded_csv is not None:
        file_sig = f"{uploaded_csv.name}:{uploaded_csv.size}"
        if st.session_state.get("common_cls_file_sig") != file_sig:
            try:
                parsed_rows = _parse_classification_csv(uploaded_csv)
                st.session_state["common_cls_file_sig"] = file_sig
                if not parsed_rows:
                    st.session_state.pop("parsed_classification_rows", None)
                    st.warning("No valid classification rows found in the CSV.")
                else:
                    st.session_state["parsed_classification_rows"] = parsed_rows
            except Exception as exc:
                st.session_state["common_cls_file_sig"] = file_sig
                st.session_state.pop("parsed_classification_rows", None)
                st.error(f"Failed to parse CSV file: {exc}")
    else:
        st.session_state.pop("common_cls_file_sig", None)
        st.session_state.pop("parsed_classification_rows", None)

    parsed_rows = st.session_state.get("parsed_classification_rows")
    if parsed_rows:
        parsed_df = pd.DataFrame(parsed_rows)
        filtered_parsed_df = _render_cascading_filters(parsed_df, key_prefix="uploaded_cls")
        _render_count_summary(filtered_parsed_df, "Filtered upload preview")
        st.dataframe(filtered_parsed_df, width="stretch", hide_index=True)

        if st.button(f"Upsert to `{CLASSIFICATION_TABLE_NAME}`", key="common_cls_upsert"):
            supabase = load_supabase()
            if supabase is None:
                st.error("Supabase client is unavailable.")
                return
            rows_to_upsert = filtered_parsed_df.to_dict(orient="records")
            upsert_classifications(CLASSIFICATION_TABLE_NAME, rows_to_upsert)
            st.session_state.pop("parsed_classification_rows", None)
            st.success(f"Upserted {len(rows_to_upsert)} rows into `{CLASSIFICATION_TABLE_NAME}`.")