from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import streamlit as st

from config.universes import COMMON_PAGES, UNIVERSE_GROUPS
from src.ui.auth import (
    COMMON_PAGE_PERMISSIONS,
    get_allowed_common_pages,
    get_allowed_groups,
    has_permission,
    is_authenticated,
    render_logout_sidebar,
    require_login,
)
from src.ui.pages.classification_page import page_four_level_classification
from src.ui.pages.closed_history_page import page_closed_history
from src.ui.pages.open_positions_page import page_open_positions
from src.ui.pages.pipeline_runs_page import page_pipeline_runs
from src.ui.pages.sector_momentum_page import page_sector_momentum
from src.ui.pages.stock_universe_page import page_stock_universe
from src.ui.pages.tradebook_upload_page import page_tradebook_upload
from src.ui.styling import inject_dashboard_styles
from src.utils.supabase_repo import load_supabase

st.set_page_config(
    page_title="Stock Analyzer & Portfolio Dashboard",
    page_icon="📈",
    layout="wide",
)
inject_dashboard_styles()


def _ensure_authenticated(supabase) -> None:
    if is_authenticated():
        return

    # Hide sidebar navigation while on the login screen
    st.markdown(
        """
        <style>
        [data-testid="stSidebar"],
        [data-testid="stSidebarNav"] {
            display: none !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    auth_result = require_login(supabase)
    if auth_result is False or not is_authenticated():
        st.stop()


def main() -> None:
    supabase = load_supabase()
    _ensure_authenticated(supabase)

    allowed_groups = get_allowed_groups(UNIVERSE_GROUPS)
    if not allowed_groups:
        st.error("No stock universe groups are assigned to your account. Contact an admin.")
        render_logout_sidebar(supabase)
        st.stop()

    allowed_common_pages = get_allowed_common_pages(list(COMMON_PAGES))
    common_options = ["(None)", *allowed_common_pages]

    with st.sidebar:
        st.markdown("### Stock Universe Group")
        group_names = list(allowed_groups.keys())
        selected_group = st.radio(
            "Select Stock Universe Group",
            group_names,
            label_visibility="collapsed",
            key="active_universe_group",
        )
        group_cfg = allowed_groups[selected_group]

        group_pages = [
            "📂 Open Positions",
            "📜 Closed Trade History",
            group_cfg["universe_label"],
            "🚀 Sector Momentum",
        ]

        st.markdown("---")
        st.markdown(f"### {selected_group} Pages")
        selected_page = st.radio(
            "Group Pages",
            group_pages,
            label_visibility="collapsed",
            key=f"nav_group_{group_cfg['key_prefix']}",
        )

        if allowed_common_pages:
            st.markdown("---")
            st.markdown("### Common Pages")
            selected_common = st.radio(
                "Common Pages",
                common_options,
                label_visibility="collapsed",
                key="nav_common_page",
            )
        else:
            st.session_state.pop("nav_common_page", None)
            selected_common = "(None)"

        render_logout_sidebar(supabase)

    if "last_nav_source" not in st.session_state:
        st.session_state["last_nav_source"] = "group"
    if "prev_group_page" not in st.session_state:
        st.session_state["prev_group_page"] = selected_page
    if "prev_common_page" not in st.session_state:
        st.session_state["prev_common_page"] = selected_common

    if selected_common not in common_options:
        selected_common = "(None)"
        st.session_state["last_nav_source"] = "group"

    if selected_common != st.session_state["prev_common_page"]:
        st.session_state["prev_common_page"] = selected_common
        st.session_state["last_nav_source"] = "common" if selected_common != "(None)" else "group"
    elif selected_page != st.session_state["prev_group_page"]:
        st.session_state["prev_group_page"] = selected_page
        st.session_state["last_nav_source"] = "group"

    active_page = (
        selected_common
        if st.session_state["last_nav_source"] == "common" and selected_common != "(None)"
        else selected_page
    )

    if active_page in COMMON_PAGE_PERMISSIONS:
        req_perm = COMMON_PAGE_PERMISSIONS[active_page]
        if not has_permission(req_perm):
            st.error("You do not have permission to access this page.")
            st.stop()

    if active_page == "📂 Open Positions":
        page_open_positions(selected_group, group_cfg)
    elif active_page == "📜 Closed Trade History":
        page_closed_history(selected_group, group_cfg)
    elif active_page == group_cfg["universe_label"]:
        page_stock_universe(selected_group, group_cfg)
    elif active_page == "🚀 Sector Momentum":
        page_sector_momentum(selected_group, group_cfg)
    elif active_page == "⚙️ Pipeline Runs":
        page_pipeline_runs()
    elif active_page == "📁 Tradebook Upload":
        page_tradebook_upload()
    elif active_page == "🏷️ 4-Level Classification":
        page_four_level_classification()


if __name__ == "__main__":
    main()