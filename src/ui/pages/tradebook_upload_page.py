from __future__ import annotations

import pandas as pd
import streamlit as st

from config.settings import TRADEBOOK_DIR, TRADEBOOK_FILENAME
from src.ui.components import render_page_header_and_kpis

REQUIRED_TRADEBOOK_COLS = {"symbol", "trade_date", "quantity", "price"}


def _validate_tradebook_columns(df: pd.DataFrame) -> list[str]:
    lower_cols = {str(c).strip().lower() for c in df.columns}
    missing = sorted(col for col in REQUIRED_TRADEBOOK_COLS if col not in lower_cols)
    return missing


def page_tradebook_upload() -> None:
    render_page_header_and_kpis(
        pd.DataFrame(),
        pd.DataFrame(),
        "📁 Tradebook Upload",
        "Common tradebook uploader and previewer",
        show_kpis=False,
    )

    TRADEBOOK_DIR.mkdir(parents=True, exist_ok=True)
    target_path = TRADEBOOK_DIR / TRADEBOOK_FILENAME

    uploaded = st.file_uploader("Upload Tradebook CSV", type=["csv"], key="common_tradebook_uploader")

    df_preview: pd.DataFrame | None = None
    if uploaded is not None:
        try:
            df_preview = pd.read_csv(uploaded)
        except Exception as exc:
            st.error(f"Could not parse uploaded CSV: {exc}")
            return

        missing_cols = _validate_tradebook_columns(df_preview)
        if missing_cols:
            st.warning(f"CSV is missing expected columns: {', '.join(missing_cols)}")

        st.success(f"Loaded `{uploaded.name}` ({len(df_preview)} rows).")
        if st.button(f"Save to `{target_path.name}`", type="primary", key="common_save_tb"):
            try:
                df_preview.to_csv(target_path, index=False)
                st.cache_data.clear()
                st.success(f"Saved tradebook to `{target_path}` and cleared data cache.")
            except Exception as exc:
                st.error(f"Failed to save tradebook: {exc}")
    elif target_path.exists():
        try:
            df_preview = pd.read_csv(target_path)
            st.info(f"Showing saved tradebook `{target_path.name}` ({len(df_preview)} rows).")
        except Exception as exc:
            st.error(f"Could not read saved tradebook `{target_path}`: {exc}")
    else:
        st.info("No tradebook file uploaded yet.")

    if df_preview is not None and not df_preview.empty:
        st.dataframe(df_preview.head(100), width="stretch", hide_index=True)