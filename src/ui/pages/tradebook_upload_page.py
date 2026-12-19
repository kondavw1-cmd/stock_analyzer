from __future__ import annotations

from typing import Optional

import pandas as pd
import streamlit as st

from config.universes import TRADEBOOK_DIR, TRADEBOOK_FILENAME
from src.ui.components import render_page_header_and_kpis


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

    uploaded = st.file_uploader(
        "Upload Tradebook CSV",
        type=["csv"],
        key="common_tradebook_uploader",
    )

    df_preview: Optional[pd.DataFrame] = None
    if uploaded is not None:
        df_preview = pd.read_csv(uploaded)
        st.success(f"Loaded `{uploaded.name}` ({len(df_preview)} rows).")
        if st.button(f"Save to `{target_path.name}`", type="primary", key="common_save_tb"):
            df_preview.to_csv(target_path, index=False)
            st.success(f"Saved tradebook to `{target_path}`.")
    elif target_path.exists():
        df_preview = pd.read_csv(target_path)
        st.info(f"Showing saved tradebook `{target_path.name}` ({len(df_preview)} rows).")
    else:
        st.info("No tradebook file uploaded yet.")

    if df_preview is not None and not df_preview.empty:
        st.dataframe(df_preview.head(100), use_container_width=True, hide_index=True)