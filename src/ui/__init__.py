from __future__ import annotations

from src.ui.auth import (
    get_allowed_common_pages,
    get_allowed_groups,
    get_current_profile,
    get_current_role,
    has_permission,
    has_role,
    is_authenticated,
    logout,
    render_logout_sidebar,
    require_login,
)
from src.ui.components import render_page_header_and_kpis, render_stored_status
from src.ui.portfolio_views import build_closed_history_view, build_zerodha_holdings_view
from src.ui.sector_momentum_tab import render_sector_momentum_tab
from src.ui.styling import (
    classify_closed_price_action,
    classify_open_price_action,
    color_pnl_cell,
    format_indian_number,
    format_pct,
    inject_dashboard_styles,
    style_price_action_cell,
    style_universe_action_cell,
)

__all__ = [
    "build_closed_history_view",
    "build_zerodha_holdings_view",
    "classify_closed_price_action",
    "classify_open_price_action",
    "color_pnl_cell",
    "format_indian_number",
    "format_pct",
    "get_allowed_common_pages",
    "get_allowed_groups",
    "get_current_profile",
    "get_current_role",
    "has_permission",
    "has_role",
    "inject_dashboard_styles",
    "is_authenticated",
    "logout",
    "render_logout_sidebar",
    "render_page_header_and_kpis",
    "render_sector_momentum_tab",
    "render_stored_status",
    "require_login",
    "style_price_action_cell",
    "style_universe_action_cell",
]