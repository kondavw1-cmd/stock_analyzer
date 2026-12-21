from __future__ import annotations

import streamlit as st

from src.ui.allocation_config import (
    DEFAULT_ALLOWED_RISK_PCT,
    DEFAULT_NUM_STOCKS,
    get_universe_sizing_config,
    reset_universe_allocation,
    save_universe_allocation,
)
from src.ui.auth import get_current_role, has_permission
from src.ui.sector_momentum.sizing import compute_allocation_pct_from_stocks


def can_manage_position_sizing() -> bool:
    role = str(get_current_role() or "").strip().lower()
    if role == "admin":
        return True
    for perm in ("manage_allocations", "edit_allocations", "admin_access"):
        try:
            if has_permission(perm):
                return True
        except Exception:
            pass
    return False


def render_sidebar_position_sizing(
    *,
    uni_key: str,
    universe_label: str,
    expanded: bool = False,
) -> None:
    sizing_cfg = get_universe_sizing_config(uni_key)
    cur_cap = float(sizing_cfg["total_capital"])
    cur_stocks = int(sizing_cfg.get("num_stocks", DEFAULT_NUM_STOCKS))
    cur_pct = float(sizing_cfg["allocation_pct"])
    cur_risk_pct = float(sizing_cfg.get("allowed_risk_pct", DEFAULT_ALLOWED_RISK_PCT))
    is_admin = can_manage_position_sizing()

    with st.expander("⚙️ Position Sizing", expanded=expanded):
        st.caption(f"Universe: **{universe_label}**")
        if not is_admin:
            st.metric("Total Capital", f"₹{cur_cap:,.0f}")
            st.metric("Number of Stocks", f"{cur_stocks}")
            st.metric("Allocation %", f"{cur_pct * 100:.2f}%")
            st.metric("Risk Allocation %", f"{cur_risk_pct * 100:.2f}%")
            st.caption("Read-only: only **admin** can change sizing.")
            return

        cap_key = f"sb_cap_{uni_key}"
        stocks_key = f"sb_stocks_{uni_key}"
        pct_key = f"sb_pct_{uni_key}"
        risk_key = f"sb_risk_{uni_key}"

        if cap_key not in st.session_state:
            st.session_state[cap_key] = cur_cap
        if stocks_key not in st.session_state:
            st.session_state[stocks_key] = cur_stocks
        if pct_key not in st.session_state:
            st.session_state[pct_key] = round(cur_pct * 100.0, 2)
        if risk_key not in st.session_state:
            st.session_state[risk_key] = round(cur_risk_pct * 100.0, 2)

        def _sync_pct_from_stocks(s_k: str = stocks_key, p_k: str = pct_key) -> None:
            count = int(st.session_state.get(s_k) or 0)
            if count > 0:
                st.session_state[p_k] = round(
                    compute_allocation_pct_from_stocks(count) * 100.0, 2
                )

        cap_val = st.number_input(
            "Total Capital (₹)",
            min_value=0.0,
            step=10_000.0,
            key=cap_key,
        )
        num_stocks_val = st.number_input(
            "Number of Stocks",
            min_value=1,
            max_value=200,
            step=1,
            key=stocks_key,
            on_change=_sync_pct_from_stocks,
        )
        pct_val = st.number_input(
            "Allocation (%)",
            min_value=0.0,
            max_value=100.0,
            step=0.25,
            format="%.2f",
            key=pct_key,
        )
        risk_pct_val = st.number_input(
            "Risk Allocation (%)",
            min_value=0.0,
            max_value=20.0,
            step=0.05,
            format="%.2f",
            help="Portfolio risk % per position for Defined SL (halved when invested < 50% of per-stock cap).",
            key=risk_key,
        )

        per_stock_cap = cap_val * (pct_val / 100.0)
        per_trade_risk = cap_val * (risk_pct_val / 100.0)
        st.caption(
            f"Per-stock cap: **₹{per_stock_cap:,.2f}** ({int(num_stocks_val)} stocks) • "
            f"Max risk/stock: **₹{per_trade_risk:,.2f}**"
        )

        b1, b2 = st.columns(2)
        with b1:
            if st.button("Save", key=f"sb_save_{uni_key}", type="primary", use_container_width=True):
                save_universe_allocation(
                    universe_key=uni_key,
                    total_capital=float(cap_val),
                    allocation_pct=float(pct_val) / 100.0,
                    num_stocks=int(num_stocks_val),
                    allowed_risk_pct=float(risk_pct_val) / 100.0,
                )
                st.cache_data.clear()
                st.rerun()
        with b2:
            if st.button("Reset", key=f"sb_reset_{uni_key}", use_container_width=True):
                reset_universe_allocation(uni_key)
                for k in (cap_key, stocks_key, pct_key, risk_key):
                    st.session_state.pop(k, None)
                st.cache_data.clear()
                st.rerun()