from __future__ import annotations

from datetime import datetime
from typing import Callable

import streamlit as st


def render_sidebar_header_and_controls(
    title: str = "Portfolio Engine",
    subtitle: str | None = None,
    on_clear_extra_caches: Callable[[], None] | None = None,
) -> None:
    with st.sidebar:
        st.title(title)
        if subtitle:
            st.caption(subtitle)

        col_btn, col_info = st.columns([1.3, 1])
        with col_btn:
            refresh_clicked = st.button(
                "Refresh Cache",
                key="sidebar_refresh_cache_btn",
                width="stretch",
                help="Clear cached Supabase/UI data and reload fresh tables.",
            )
        with col_info:
            last_refresh = st.session_state.get("last_cache_refresh_at")
            st.caption(f"Synced: {last_refresh}" if last_refresh else "Cached")

        if refresh_clicked:
            st.cache_data.clear()
            st.cache_resource.clear()
            if on_clear_extra_caches is not None:
                on_clear_extra_caches()
            st.session_state["last_cache_refresh_at"] = datetime.now().strftime("%H:%M:%S")
            st.rerun()

        st.divider()