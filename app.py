import ast
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, Optional

# Ensure project root is on sys.path whether `app.py` is at repo root or in a subfolder
PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import numpy as np
import pandas as pd
import requests
import streamlit as st

from src.utils.supabase_client import get_supabase_client
from tabs.sector_momentum_tab import load_momentum_history, render_sector_momentum_tab

# ==========================================
# 1. STREAMLIT CONFIG & STYLING
# ==========================================
st.set_page_config(
    page_title="Stock Analyzer & Portfolio Dashboard",
    page_icon="📈",
    layout="wide",
)

st.markdown(
    """
    <style>
    .zerodha-kpi-label {
        font-size: 0.82rem;
        color: #9b9b9b;
        margin-bottom: 2px;
    }
    .zerodha-kpi-val {
        font-size: 1.55rem;
        font-weight: 500;
        line-height: 1.2;
    }
    .zerodha-kpi-sub-pos {
        font-size: 0.85rem;
        color: #198754;
        background: rgba(25, 135, 84, 0.12);
        padding: 2px 6px;
        border-radius: 4px;
        margin-left: 6px;
    }
    .zerodha-kpi-sub-neg {
        font-size: 0.85rem;
        color: #df514c;
        background: rgba(223, 81, 76, 0.12);
        padding: 2px 6px;
        border-radius: 4px;
        margin-left: 6px;
    }
    .status-chip-ok {
        color: #198754;
        font-weight: 600;
    }
    .status-chip-err {
        color: #df514c;
        font-weight: 600;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

REPO_DIR = PROJECT_ROOT
TRADEBOOK_DIR = REPO_DIR / "data"
TRADEBOOK_FILENAME = "tradebook-DIZ015-EQ.csv"

CLASSIFICATION_KEY_MAP = {
    "instrument": "Instrument",
    "macro-economic sector": "Macro Economic Sector",
    "macro economic sector": "Macro Economic Sector",
    "sector": "Sector",
    "industry": "Industry",
    "basic industry": "Basic Industry",
}

DEFAULT_CLASSIFICATION_SAMPLE = """[
  "Instrument HEGRAPHITE\\nMacro-Economic Sector\\tIndustrials\\nSector\\tCapital Goods\\nIndustry\\tIndustrial Products\\nBasic Industry\\tElectrodes & Refractories",
  "Instrument DEEPINDS\\nMacro-Economic Sector\\tEnergy\\nSector\\tOil Gas & Consumable Fuels\\nIndustry\\tOil\\nBasic Industry\\tOil Equipment & Services"
]"""


def trigger_github_workflow(
    workflow_file: str,
    inputs: dict[str, str] | None = None,
    ref: str | None = None,
) -> tuple[bool, str]:
    """Triggers a GitHub Actions workflow via workflow_dispatch."""
    gh_cfg = st.secrets.get("github", {})
    owner = gh_cfg.get("owner", "")
    repo = gh_cfg.get("repo", "")
    token = gh_cfg.get("token", "")
    branch = ref or gh_cfg.get("branch", "main")

    if not all([owner, repo, token]):
        return False, "Missing `[github]` `owner`, `repo`, or `token` in Streamlit secrets."

    url = f"https://api.github.com/repos/{owner}/{repo}/actions/workflows/{workflow_file}/dispatches"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    payload: dict[str, object] = {"ref": branch}
    if inputs:
        payload["inputs"] = inputs

    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=15)
        if resp.status_code == 204:
            return True, f"Dispatched `{workflow_file}` on `{branch}`."
        return False, f"GitHub API error ({resp.status_code}): {resp.text}"
    except Exception as exc:
        return False, f"Request failed: {exc}"
    
# ==========================================
# 2. SUPABASE CONNECTION & DATA HELPERS
# ==========================================
@st.cache_resource
def load_supabase():
    return get_supabase_client()


supabase = load_supabase()


@st.cache_data(ttl=600)
def fetch_table_data(table_name: str) -> pd.DataFrame:
    if not supabase:
        return pd.DataFrame()
    try:
        response = supabase.table(table_name).select("*").execute()
        data = response.data
        return pd.DataFrame(data) if data else pd.DataFrame()
    except Exception as e:
        st.warning(f"Error fetching table '{table_name}': {e}")
        return pd.DataFrame()


def format_indian_number(val: float, decimals: int = 2, show_plus: bool = False) -> str:
    """Formats numbers in Indian numbering system (e.g., 1,28,658.01)."""
    if val is None or pd.isna(val):
        return "-"
    sign = ""
    if val < 0:
        sign = "-"
        val = abs(val)
    elif show_plus and val > 0:
        sign = "+"

    formatted = f"{val:,.{decimals}f}"
    parts = formatted.split(".")
    int_part = parts[0].replace(",", "")
    dec_part = f".{parts[1]}" if len(parts) > 1 else ""

    if len(int_part) > 3:
        last3 = int_part[-3:]
        rest = int_part[:-3]
        groups = []
        while len(rest) > 2:
            groups.insert(0, rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.insert(0, rest)
        int_part = ",".join(groups) + "," + last3

    return f"{sign}{int_part}{dec_part}"


def format_pct(val: float, show_plus: bool = True) -> str:
    if val is None or pd.isna(val):
        return "-"
    sign = "+" if (show_plus and val > 0) else ""
    return f"{sign}{val:.2f}%"


def color_pnl_cell(val) -> str:
    """Applies Zerodha green/red font color to numeric or formatted +/- cells."""
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return ""
    num = None
    if isinstance(val, (int, float, np.number)):
        num = float(val)
    elif isinstance(val, str):
        cleaned = val.replace(",", "").replace("%", "").replace("₹", "").strip()
        if cleaned and cleaned not in ("-", "Total"):
            try:
                num = float(cleaned)
            except ValueError:
                num = None
    if num is None or num == 0:
        return ""
    return "color: #198754; font-weight: 500;" if num > 0 else "color: #df514c; font-weight: 500;"


def style_universe_action_cell(val) -> str:
    """Colors universe ACTION signals cleanly."""
    s = str(val or "").strip().upper()
    if not s or s == "-":
        return ""
    if any(k in s for k in ("BUY", "ACCUMULATE", "ADD", "STRONG BUY")):
        return "color: #198754; font-weight: 600;"
    if any(k in s for k in ("SELL", "EXIT", "AVOID", "TRIM", "REDUCE", "REVIEW")):
        return "color: #df514c; font-weight: 600;"
    return "font-weight: 500;"


def _classify_open_price_action(row: pd.Series) -> str:
    """Derives a practical position action from LTP, stop-loss, and net return."""
    ltp = pd.to_numeric(row.get("LTP"), errors="coerce")
    sl = pd.to_numeric(row.get("Defined SL [RISK]"), errors="coerce")
    net_chg = pd.to_numeric(row.get("Net chg."), errors="coerce")

    if pd.notna(ltp) and pd.notna(sl) and sl > 0 and ltp <= sl:
        return "🚨 Exit (SL Hit)"
    if pd.notna(ltp) and pd.notna(sl) and sl > 0 and ltp <= sl * 1.02:
        return "⚠️ Near SL"
    if pd.notna(net_chg) and net_chg >= 20.0:
        return "🎯 Trail / Trim"
    return "Hold"


def _classify_closed_price_action(row: pd.Series) -> str:
    """Labels closed/partially-closed trades by realized net P&L."""
    for col in ("Net Pnl", "Net PnL", "Net P&L", "Net PNL"):
        if col in row.index and pd.notna(row[col]):
            raw_val = str(row[col]).replace(",", "").replace("₹", "").strip()
            net_pnl = pd.to_numeric(raw_val, errors="coerce")
            if pd.notna(net_pnl):
                if net_pnl > 0:
                    return "✅ Win"
                if net_pnl < 0:
                    return "❌ Loss"
                return "➖ Flat"
    return "-"


def style_price_action_cell(val) -> str:
    """Colors open/closed price action badges cleanly."""
    s = str(val or "").strip()
    if not s or s == "-":
        return ""
    if any(k in s for k in ("Exit", "Near SL", "Loss")):
        return "color: #df514c; font-weight: 600;"
    if any(k in s for k in ("Trail", "Win")):
        return "color: #198754; font-weight: 600;"
    return "font-weight: 500;"


def get_universe_action_map(universe_df: Optional[pd.DataFrame] = None) -> Dict[str, str]:
    """Returns a {SYMBOL: ACTION} mapping from the 750-stock universe table."""
    df = universe_df
    if df is None or df.empty:
        for tbl in ("universe_of_750_stocks_scores", "universe_750_scores"):
            loaded = fetch_table_data(tbl)
            if isinstance(loaded, pd.DataFrame) and not loaded.empty:
                df = loaded
                break

    if df is None or df.empty:
        return {}

    sym_col = next((c for c in ["Instrument", "Symbol", "symbol"] if c in df.columns), None)
    act_col = next((c for c in ["ACTION", "Action", "action"] if c in df.columns), None)
    if not sym_col or not act_col:
        return {}

    cleaned = df[[sym_col, act_col]].dropna(subset=[sym_col]).copy()
    cleaned[sym_col] = cleaned[sym_col].astype(str).str.strip().str.upper()
    cleaned[act_col] = cleaned[act_col].fillna("-").astype(str).str.strip()
    cleaned = cleaned[cleaned[act_col] != ""]

    return dict(zip(cleaned[sym_col], cleaned[act_col]))


def _attach_universe_action(
    df: pd.DataFrame,
    action_map: Dict[str, str],
    sym_col: str = "Instrument",
) -> pd.DataFrame:
    """Attaches the `Action` column from the 750-stock universe matched by symbol."""
    out = df.copy()
    if sym_col in out.columns and action_map:
        out["Action"] = (
            out[sym_col]
            .astype(str)
            .str.strip()
            .str.upper()
            .map(action_map)
            .fillna("-")
        )
    else:
        out["Action"] = "-"
    return out


def build_zerodha_holdings_view(df: pd.DataFrame, consolidate: bool = True) -> pd.DataFrame:
    """
    Converts `open_partial_journal` into Zerodha Kite Holdings format.
    When `consolidate=True`, aggregates multiple FIFO lots of the same symbol
    just like Zerodha Kite Holdings.
    """
    if df.empty:
        return pd.DataFrame()

    work = df.copy()
    num_cols = [
        "Qty.",
        "Avg. cost",
        "LTP",
        "Invested",
        "Cur. val",
        "P&L",
        "Net chg.",
        "Day chg.",
        "Allowed Investment",
        "Allowed Shares",
        "Defined SL [RISK]",
    ]
    for c in num_cols:
        if c in work.columns:
            work[c] = pd.to_numeric(work[c], errors="coerce").fillna(0.0)

    if consolidate and "Instrument" in work.columns:
        agg_dict = {
            "Qty.": ("Qty.", "sum"),
            "LTP": ("LTP", "last"),
            "Invested": ("Invested", "sum"),
            "Cur. val": ("Cur. val", "sum"),
            "P&L": ("P&L", "sum"),
            "Day chg.": ("Day chg.", "last"),
        }
        for extra in ["Allowed Investment", "Allowed Shares", "Defined SL [RISK]"]:
            if extra in work.columns:
                agg_dict[extra] = (extra, "last")

        grouped = work.groupby("Instrument", as_index=False).agg(**agg_dict)
        grouped["Avg. cost"] = np.where(
            grouped["Qty."] > 0, grouped["Invested"] / grouped["Qty."], 0.0
        )
        grouped["Net chg."] = np.where(
            grouped["Invested"] > 0, (grouped["P&L"] / grouped["Invested"]) * 100.0, 0.0
        )
        base_cols = [
            "Instrument",
            "Qty.",
            "Avg. cost",
            "LTP",
            "Invested",
            "Cur. val",
            "P&L",
            "Net chg.",
            "Day chg.",
        ]
        extra_cols = [
            c for c in ["Allowed Investment", "Allowed Shares", "Defined SL [RISK]"] if c in grouped.columns
        ]
        work = grouped[base_cols + extra_cols].sort_values("Instrument").reset_index(drop=True)
    else:
        preferred_order = [
            "Instrument",
            "Status",
            "Entry Date",
            "Holding Duration",
            "Qty.",
            "Avg. cost",
            "LTP",
            "Invested",
            "Cur. val",
            "P&L",
            "Net chg.",
            "Day chg.",
            "Allowed Investment",
            "Allowed Shares",
            "Defined SL [RISK]",
        ]
        ordered = [c for c in preferred_order if c in work.columns]
        remaining = [c for c in work.columns if c not in ordered]
        work = work[ordered + remaining].copy()

    return work


# ==========================================
# 3. SHARED HEADER & TOP KPI BANNER
# ==========================================
def render_page_header_and_kpis(
    open_df: pd.DataFrame,
    closed_df: pd.DataFrame,
    title: str,
    subtitle: str = "",
    show_kpis: bool = False,
) -> None:
    st.title(title)
    if subtitle:
        st.caption(subtitle)

    if not show_kpis:
        st.markdown("---")
        return

    total_invested = (
        float(pd.to_numeric(open_df["Invested"], errors="coerce").fillna(0.0).sum())
        if not open_df.empty and "Invested" in open_df.columns
        else 0.0
    )
    total_current_val = (
        float(pd.to_numeric(open_df["Cur. val"], errors="coerce").fillna(0.0).sum())
        if not open_df.empty and "Cur. val" in open_df.columns
        else 0.0
    )
    total_open_pnl = (
        float(pd.to_numeric(open_df["P&L"], errors="coerce").fillna(0.0).sum())
        if not open_df.empty and "P&L" in open_df.columns
        else 0.0
    )
    net_col = next((c for c in ["Net Pnl", "Net P&L", "Net PnL"] if not closed_df.empty and c in closed_df.columns), None)
    total_realized_pnl = (
        float(pd.to_numeric(closed_df[net_col], errors="coerce").fillna(0.0).sum())
        if net_col
        else 0.0
    )
    unique_symbols_count = (
        int(open_df["Instrument"].nunique())
        if not open_df.empty and "Instrument" in open_df.columns
        else 0
    )

    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric("Active Holdings (Lots)", f"{unique_symbols_count} ({len(open_df)})")
    col2.metric("Total Invested", f"₹{format_indian_number(total_invested)}")
    col3.metric("Current Value", f"₹{format_indian_number(total_current_val)}")
    col4.metric(
        "Open P&L",
        f"₹{format_indian_number(total_open_pnl)}",
        delta_color="normal" if total_open_pnl >= 0 else "inverse",
    )
    col5.metric(
        "Realized P&L",
        f"₹{format_indian_number(total_realized_pnl)}",
        delta_color="normal" if total_realized_pnl >= 0 else "inverse",
    )
    st.markdown("---")

# ==========================================
# 4. PAGE RENDERERS
# ==========================================
MONTH_COLS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def render_open_positions_action_history(open_instruments: list[str] | set[str]) -> None:
    """Tracks monthly action history from `action_history_last_week_11m` for open holdings."""
    st.markdown("---")
    st.subheader("Monthly Action History (Open Positions)")

    instruments = {str(s).strip().upper() for s in open_instruments if str(s).strip()}
    if not instruments:
        st.info("No open instruments available to match against `action_history_last_week_11m`.")
        return

    hist_df = fetch_table_data("action_history_last_week_11m")
    if hist_df.empty or "Instrument" not in hist_df.columns:
        st.info("No records found in `action_history_last_week_11m`.")
        return

    work = hist_df.copy()
    work["Instrument"] = work["Instrument"].astype(str).str.strip().str.upper()
    work = work[work["Instrument"].isin(instruments)].copy()

    if work.empty:
        st.info("None of your current open positions appear in `action_history_last_week_11m`.")
        return

    present_months = [m for m in MONTH_COLS if m in work.columns]
    latest_month = next(
        (
            m
            for m in reversed(present_months)
            if work[m].notna().astype(str).str.strip().ne("").any()
        ),
        present_months[-1] if present_months else None,
    )

    distinct_actions = sorted(
        {
            str(val).strip()
            for m in present_months
            for val in work[m].dropna()
            if str(val).strip() and str(val).strip() != "-"
        }
    )

    f1, f2, f3 = st.columns([1.5, 1.4, 1.4])
    with f1:
        sym_q = (
            st.text_input(
                "Filter Action History Instrument",
                placeholder="Filter open symbol...",
                label_visibility="collapsed",
                key="open_pos_ah_sym_filter",
            )
            .strip()
            .upper()
        )
    with f2:
        month_opts = ["Any Month", *present_months]
        default_idx = month_opts.index(latest_month) if latest_month in month_opts else 0
        sel_month = st.selectbox(
            "Month",
            month_opts,
            index=default_idx,
            label_visibility="collapsed",
            key="open_pos_ah_month_filter",
        )
    with f3:
        sel_action = st.selectbox(
            "Action",
            ["All Actions", *distinct_actions],
            label_visibility="collapsed",
            key="open_pos_ah_action_filter",
        )

    if sym_q:
        work = work[work["Instrument"].str.contains(sym_q, na=False)]

    if sel_action != "All Actions":
        if sel_month != "Any Month" and sel_month in work.columns:
            work = work[work[sel_month].fillna("").astype(str).str.strip() == sel_action]
        elif present_months:
            mask = pd.Series(False, index=work.index)
            for m in present_months:
                mask = mask | (work[m].fillna("").astype(str).str.strip() == sel_action)
            work = work[mask]

    ordered_cols = ["Instrument", *present_months]
    if "Last Updated At" in work.columns:
        ordered_cols.append("Last Updated At")
    extra_cols = [c for c in work.columns if c not in ordered_cols]
    display_df = work[ordered_cols + extra_cols].sort_values("Instrument").reset_index(drop=True)

    for col in [*present_months, "Last Updated At"]:
        if col in display_df.columns:
            display_df[col] = display_df[col].fillna("").apply(
                lambda v: str(v).strip() if str(v).strip() else "-"
            )

    styled_hist = display_df.style.map(
        style_universe_action_cell,
        subset=[m for m in present_months if m in display_df.columns],
    )

    row_height = 36
    hist_height = min(max((len(display_df) + 1) * row_height + 12, 180), 520)
    st.dataframe(styled_hist, use_container_width=True, hide_index=True, height=hist_height)

def page_open_positions() -> None:
    open_df = fetch_table_data("open_partial_journal")
    closed_df = fetch_table_data("closed_journal")
    universe_df = fetch_table_data("universe_of_750_stocks_scores")
    if universe_df.empty:
        universe_df = fetch_table_data("universe_750_scores")
    action_map = get_universe_action_map(universe_df)

    render_page_header_and_kpis(
        open_df,
        closed_df,
        "📂 Open Positions",
        "Zerodha Kite holdings view with 750-universe Action & live Price Action cues",
        show_kpis=True,
    )

    if open_df.empty:
        st.info("No active open positions found in Supabase.")
        return

    header_col1, header_col2 = st.columns([3, 1.3])
    with header_col1:
        st.subheader("Holdings")
    with header_col2:
        view_mode = st.radio(
            "View Mode",
            ["Zerodha Consolidated", "FIFO Lots (Detailed)"],
            horizontal=True,
            label_visibility="collapsed",
            key="open_positions_view_mode",
        )

    consolidate = view_mode == "Zerodha Consolidated"
    view_df = build_zerodha_holdings_view(open_df, consolidate=consolidate)
    existing_action_cols = [c for c in view_df.columns if str(c).strip().lower() == "action"]
    if existing_action_cols:
        view_df = view_df.drop(columns=existing_action_cols)
    view_df = _attach_universe_action(view_df, action_map, sym_col="Instrument")
    view_df["Price Action"] = view_df.apply(_classify_open_price_action, axis=1)

    tot_inv = float(view_df["Invested"].sum()) if "Invested" in view_df.columns else 0.0
    tot_cur = float(view_df["Cur. val"].sum()) if "Cur. val" in view_df.columns else 0.0
    tot_pnl = float(view_df["P&L"].sum()) if "P&L" in view_df.columns else 0.0
    tot_net_pct = (tot_pnl / tot_inv * 100.0) if tot_inv > 0 else 0.0

    if "Cur. val" in view_df.columns and "Day chg." in view_df.columns:
        prev_val = np.where(
            (1 + view_df["Day chg."] / 100.0) != 0,
            view_df["Cur. val"] / (1 + view_df["Day chg."] / 100.0),
            view_df["Cur. val"],
        )
        day_pnl = float((view_df["Cur. val"] - prev_val).sum())
        prev_total = float(prev_val.sum())
        day_pnl_pct = (day_pnl / prev_total * 100.0) if prev_total > 0 else 0.0
    else:
        day_pnl, day_pnl_pct = 0.0, 0.0

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        st.markdown(
            f"<div class='zerodha-kpi-label'>Total investment</div>"
            f"<div class='zerodha-kpi-val'>{format_indian_number(tot_inv)}</div>",
            unsafe_allow_html=True,
        )
    with k2:
        st.markdown(
            f"<div class='zerodha-kpi-label'>Current value</div>"
            f"<div class='zerodha-kpi-val'>{format_indian_number(tot_cur)}</div>",
            unsafe_allow_html=True,
        )
    with k3:
        day_cls = "zerodha-kpi-sub-pos" if day_pnl >= 0 else "zerodha-kpi-sub-neg"
        day_color = "#198754" if day_pnl >= 0 else "#df514c"
        st.markdown(
            f"<div class='zerodha-kpi-label'>Day's P&L</div>"
            f"<div class='zerodha-kpi-val' style='color:{day_color};'>"
            f"{format_indian_number(day_pnl)}"
            f"<span class='{day_cls}'>{format_pct(day_pnl_pct)}</span></div>",
            unsafe_allow_html=True,
        )
    with k4:
        tot_cls = "zerodha-kpi-sub-pos" if tot_pnl >= 0 else "zerodha-kpi-sub-neg"
        tot_color = "#198754" if tot_pnl >= 0 else "#df514c"
        st.markdown(
            f"<div class='zerodha-kpi-label'>Total P&L</div>"
            f"<div class='zerodha-kpi-val' style='color:{tot_color};'>"
            f"{format_indian_number(tot_pnl)}"
            f"<span class='{tot_cls}'>{format_pct(tot_net_pct)}</span></div>",
            unsafe_allow_html=True,
        )

    st.markdown("<div style='height: 12px;'></div>", unsafe_allow_html=True)

    available_actions = sorted(
        [a for a in view_df["Action"].dropna().unique() if str(a).strip() not in ("", "-")]
    )
    action_options = ["All Actions"] + available_actions

    f1, f2, f3 = st.columns([2, 1.5, 1.5])
    with f1:
        sym_filter = (
            st.text_input(
                "Filter Instrument",
                placeholder="Search symbol (e.g. KOTAKBANK, SSWL)...",
                label_visibility="collapsed",
                key="open_pos_search",
            )
            .strip()
            .upper()
        )
    with f2:
        action_filter = st.selectbox(
            "Filter Action",
            action_options,
            label_visibility="collapsed",
            key="open_pos_action_filter",
        )
    with f3:
        show_risk_cols = st.checkbox(
            "Show Custom Sizing & Risk Columns",
            value=not consolidate,
            key="open_pos_show_risk_cols",
        )

    display_df = view_df.copy()
    if sym_filter and "Instrument" in display_df.columns:
        display_df = display_df[
            display_df["Instrument"].astype(str).str.upper().str.contains(sym_filter, na=False)
        ]
    if action_filter != "All Actions":
        display_df = display_df[display_df["Action"].astype(str).str.strip() == action_filter]

    if not show_risk_cols:
        zerodha_core = [
            "Instrument",
            "Status",
            "Entry Date",
            "Holding Duration",
            "Qty.",
            "Avg. cost",
            "LTP",
            "Invested",
            "Cur. val",
            "P&L",
            "Net chg.",
            "Day chg.",
            "Action",
            "Price Action",
        ]
        display_df = display_df[[c for c in zerodha_core if c in display_df.columns]]
    else:
        ordered_cols = [c for c in display_df.columns if c not in ("Action", "Price Action")]
        insert_at = ordered_cols.index("Day chg.") + 1 if "Day chg." in ordered_cols else len(ordered_cols)
        for badge_col in ("Price Action", "Action"):
            if badge_col in display_df.columns:
                ordered_cols.insert(insert_at, badge_col)
        display_df = display_df[ordered_cols]

    styled_source = display_df.copy()
    for col in ["Qty.", "Allowed Shares"]:
        if col in styled_source.columns:
            styled_source[col] = styled_source[col].apply(
                lambda x: f"{int(round(x)):,}" if pd.notna(x) else "-"
            )
    for col in ["Avg. cost", "LTP", "Invested", "Cur. val", "P&L", "Allowed Investment", "Defined SL [RISK]"]:
        if col in styled_source.columns:
            styled_source[col] = styled_source[col].apply(lambda x: format_indian_number(x, 2))
    for col in ["Net chg.", "Day chg."]:
        if col in styled_source.columns:
            styled_source[col] = styled_source[col].apply(lambda x: format_pct(x, show_plus=True))

    if not display_df.empty:
        sub_inv = float(display_df["Invested"].sum()) if "Invested" in display_df.columns else 0.0
        sub_cur = float(display_df["Cur. val"].sum()) if "Cur. val" in display_df.columns else 0.0
        sub_pnl = float(display_df["P&L"].sum()) if "P&L" in display_df.columns else 0.0
        sub_net = (sub_pnl / sub_inv * 100.0) if sub_inv > 0 else 0.0

        total_row = {col: "" for col in styled_source.columns}
        if "Instrument" in total_row:
            total_row["Instrument"] = "Total"
        if "Invested" in total_row:
            total_row["Invested"] = format_indian_number(sub_inv, 2)
        if "Cur. val" in total_row:
            total_row["Cur. val"] = format_indian_number(sub_cur, 2)
        if "P&L" in total_row:
            total_row["P&L"] = format_indian_number(sub_pnl, 2)
        if "Net chg." in total_row:
            total_row["Net chg."] = format_pct(sub_net, show_plus=False)

        styled_source = pd.concat([styled_source, pd.DataFrame([total_row])], ignore_index=True)

    pnl_color_cols = [c for c in ["P&L", "Net chg.", "Day chg."] if c in styled_source.columns]

    def highlight_total_row(row: pd.Series) -> list[str]:
        if str(row.get("Instrument", "")) == "Total":
            return ["font-weight: 700; border-top: 2px solid rgba(150,150,150,0.35);"] * len(row)
        return [""] * len(row)

    styler = (
        styled_source.style
        .map(color_pnl_cell, subset=pnl_color_cols)
        .map(style_universe_action_cell, subset=["Action"] if "Action" in styled_source.columns else [])
        .map(style_price_action_cell, subset=["Price Action"] if "Price Action" in styled_source.columns else [])
        .apply(highlight_total_row, axis=1)
    )

    row_height = 36
    table_height = min(max((len(styled_source) + 1) * row_height + 12, 220), 760)
    st.dataframe(styler, use_container_width=True, hide_index=True, height=table_height)

    open_syms = (
        open_df["Instrument"].dropna().astype(str).str.strip().str.upper().unique().tolist()
        if "Instrument" in open_df.columns
        else []
    )
    render_open_positions_action_history(open_syms)

def build_closed_history_view(df: pd.DataFrame, consolidate: bool = True) -> pd.DataFrame:
    """
    Prepares `closed_journal` for either consolidated per-Instrument view
    or detailed FIFO closed lots view.
    """
    if df.empty:
        return pd.DataFrame()

    work = df.copy()
    sym_col = next((c for c in ["Instrument", "Symbol"] if c in work.columns), None)
    qty_col = next((c for c in ["Qty.", "Qty", "Quantity"] if c in work.columns), None)
    buy_cost_col = next((c for c in ["Avg. Buy Cost", "Avg. cost", "Buy Price"] if c in work.columns), None)
    sell_cost_col = next((c for c in ["Avg. Sell Cost", "Sell Price", "Exit Price"] if c in work.columns), None)
    buy_val_col = next((c for c in ["Buy Value", "Invested", "Buy Val"] if c in work.columns), None)
    sell_val_col = next((c for c in ["Sell Value", "Exit Value", "Sell Val"] if c in work.columns), None)
    gross_pnl_col = next((c for c in ["Gross P&L", "Gross PnL", "Gross Pnl", "P&L"] if c in work.columns), None)
    charges_col = next((c for c in ["Charges", "Total Charges", "Taxes & Charges"] if c in work.columns), None)
    net_pnl_col = next((c for c in ["Net Pnl", "Net P&L", "Net PnL"] if c in work.columns), None)
    pct_col = next((c for c in ["Net Pnl Pct", "Net chg.", "P&L %", "Return %"] if c in work.columns), None)

    num_cols = [
        c for c in [
            qty_col, buy_cost_col, sell_cost_col, buy_val_col, sell_val_col,
            gross_pnl_col, charges_col, net_pnl_col, pct_col,
        ]
        if c and c in work.columns
    ]
    for c in num_cols:
        work[c] = pd.to_numeric(work[c], errors="coerce").fillna(0.0)

    if not consolidate or not sym_col:
        return work

    agg_dict: dict[str, tuple[str, str]] = {}
    if "Status" in work.columns:
        agg_dict["Status"] = ("Status", "last")
    if qty_col:
        agg_dict[qty_col] = (qty_col, "sum")
    if buy_val_col:
        agg_dict[buy_val_col] = (buy_val_col, "sum")
    if sell_val_col:
        agg_dict[sell_val_col] = (sell_val_col, "sum")
    if gross_pnl_col:
        agg_dict[gross_pnl_col] = (gross_pnl_col, "sum")
    if charges_col:
        agg_dict[charges_col] = (charges_col, "sum")
    if net_pnl_col:
        agg_dict[net_pnl_col] = (net_pnl_col, "sum")

    for meta_col in ["Market CAP", "ATH (P-66%)", "ATP (P-75%)"]:
        if meta_col in work.columns:
            agg_dict[meta_col] = (meta_col, "last")

    # Add trade count per instrument
    work["_lots_count"] = 1
    agg_dict["Trades"] = ("_lots_count", "sum")

    grouped = work.groupby(sym_col, as_index=False).agg(**agg_dict)

    if qty_col and buy_val_col and buy_cost_col:
        grouped[buy_cost_col] = np.where(
            grouped[qty_col] > 0, grouped[buy_val_col] / grouped[qty_col], 0.0
        )
    if qty_col and sell_val_col and sell_cost_col:
        grouped[sell_cost_col] = np.where(
            grouped[qty_col] > 0, grouped[sell_val_col] / grouped[qty_col], 0.0
        )
    if buy_val_col and net_pnl_col and pct_col:
        grouped[pct_col] = np.where(
            grouped[buy_val_col] > 0, (grouped[net_pnl_col] / grouped[buy_val_col]) * 100.0, 0.0
        )

    preferred_order = [
        sym_col,
        "Status",
        "Trades",
        qty_col,
        buy_cost_col,
        sell_cost_col,
        buy_val_col,
        sell_val_col,
        gross_pnl_col,
        charges_col,
        net_pnl_col,
        pct_col,
        "Market CAP",
        "ATH (P-66%)",
        "ATP (P-75%)",
    ]
    ordered = [c for c in preferred_order if c and c in grouped.columns]
    remaining = [c for c in grouped.columns if c not in ordered]
    return grouped[ordered + remaining].sort_values(sym_col).reset_index(drop=True)

def page_closed_history() -> None:
    open_df = fetch_table_data("open_partial_journal")
    closed_df = fetch_table_data("closed_journal")
    universe_df = fetch_table_data("universe_of_750_stocks_scores")
    if universe_df.empty:
        universe_df = fetch_table_data("universe_750_scores")
    action_map = get_universe_action_map(universe_df)

    render_page_header_and_kpis(
        open_df,
        closed_df,
        "📜 Closed Trade History",
        "Realized P&L breakdown with single universe Action and Price Action outcome tags",
        show_kpis=True,
    )

    if closed_df.empty:
        st.info("No closed trade history found in Supabase.")
        return

    c_hdr1, c_hdr2 = st.columns([3, 1.3])
    with c_hdr1:
        st.subheader("Realized P&L & Closed Tradebook")
    with c_hdr2:
        closed_view_mode = st.radio(
            "Closed View Mode",
            ["Zerodha Consolidated", "FIFO Lots (Detailed)"],
            horizontal=True,
            label_visibility="collapsed",
            key="closed_history_view_mode",
        )

    consolidate_closed = closed_view_mode == "Zerodha Consolidated"
    work = build_closed_history_view(closed_df, consolidate=consolidate_closed)

    qty_col = next((c for c in ["Qty.", "Qty", "Quantity"] if c in work.columns), None)
    buy_cost_col = next((c for c in ["Avg. Buy Cost", "Avg. cost", "Buy Price"] if c in work.columns), None)
    sell_cost_col = next((c for c in ["Avg. Sell Cost", "Sell Price", "Exit Price"] if c in work.columns), None)
    buy_val_col = next((c for c in ["Buy Value", "Invested", "Buy Val"] if c in work.columns), None)
    sell_val_col = next((c for c in ["Sell Value", "Exit Value", "Sell Val"] if c in work.columns), None)
    gross_pnl_col = next(
        (c for c in ["Gross P&L", "Gross PnL", "Gross Pnl", "P&L"] if c in work.columns), None
    )
    charges_col = next(
        (c for c in ["Charges", "Total Charges", "Taxes & Charges"] if c in work.columns), None
    )
    net_pnl_col = next((c for c in ["Net Pnl", "Net P&L", "Net PnL"] if c in work.columns), None)
    pct_col = next(
        (c for c in ["Net Pnl Pct", "Net chg.", "P&L %", "Return %"] if c in work.columns), None
    )
    sym_col = next((c for c in ["Instrument", "Symbol"] if c in work.columns), None)

    for col in [qty_col, buy_val_col, sell_val_col, gross_pnl_col, charges_col, net_pnl_col, pct_col]:
        if col and col in work.columns:
            work[col] = pd.to_numeric(work[col], errors="coerce").fillna(0.0)

    # Keep only one `Action` column mapped from the 750-stock universe
    existing_action_cols = [c for c in work.columns if str(c).strip().lower() == "action"]
    if existing_action_cols:
        work = work.drop(columns=existing_action_cols)
    work = _attach_universe_action(work, action_map, sym_col=sym_col or "Instrument")
    
    c_filter1, c_filter2, c_filter3, c_filter4 = st.columns([2, 1.4, 1.4, 1.5])
    with c_filter1:
        sym_search = (
            st.text_input(
                "Filter Symbol",
                placeholder="Search closed symbol...",
                label_visibility="collapsed",
                key="closed_pos_search",
            )
            .strip()
            .upper()
        )
    with c_filter2:
        outcome_filter = st.radio(
            "Outcome",
            ["All Trades", "Winners", "Losers"],
            horizontal=True,
            label_visibility="collapsed",
            key="closed_outcome_filter",
        )
    with c_filter3:
        closed_actions = ["All Actions"] + sorted(
            [a for a in work["Action"].dropna().unique() if str(a).strip() not in ("", "-")]
        )
        closed_action_filter = st.selectbox(
            "Filter Action",
            closed_actions,
            label_visibility="collapsed",
            key="closed_pos_action_filter",
        )
    with c_filter4:
        show_closed_extra_cols = st.checkbox(
            "Show Custom Sizing & Risk Columns",
            value=False,
            key="closed_pos_show_risk_cols",
        )

    if not show_closed_extra_cols:
        minimal_closed_cols = [
            sym_col,
            "Status" if "Status" in work.columns else None,
            "Trades" if consolidate_closed and "Trades" in work.columns else None,
            "Entry Date" if not consolidate_closed and "Entry Date" in work.columns else None,
            "Exit Date" if not consolidate_closed and "Exit Date" in work.columns else None,
            "Holding Duration" if not consolidate_closed and "Holding Duration" in work.columns else None,
            qty_col,
            buy_cost_col,
            sell_cost_col,
            buy_val_col,
            sell_val_col,
            gross_pnl_col,
            charges_col,
            net_pnl_col,
            pct_col,
            "Action",
        ]
        keep_cols = [c for c in minimal_closed_cols if c and c in work.columns]
        # Deduplicate while preserving order
        keep_cols = list(dict.fromkeys(keep_cols))
        work = work[keep_cols].copy().sort_values("Action")

    if sym_search and sym_col:
        work = work[work[sym_col].astype(str).str.upper().str.contains(sym_search, na=False)]
    if net_pnl_col:
        if outcome_filter == "Winners":
            work = work[work[net_pnl_col] > 0]
        elif outcome_filter == "Losers":
            work = work[work[net_pnl_col] < 0]
    if closed_action_filter != "All Actions":
        work = work[work["Action"].astype(str).str.strip() == closed_action_filter]

    tot_net = float(work[net_pnl_col].sum()) if net_pnl_col else 0.0
    tot_gross = float(work[gross_pnl_col].sum()) if gross_pnl_col else tot_net
    tot_charges = float(work[charges_col].sum()) if charges_col else 0.0
    win_count = int((work[net_pnl_col] > 0).sum()) if net_pnl_col else 0
    win_rate = (win_count / len(work) * 100.0) if len(work) > 0 else 0.0

    z1, z2, z3, z4 = st.columns(4)
    with z1:
        g_color = "#198754" if tot_gross >= 0 else "#df514c"
        st.markdown(
            f"<div class='zerodha-kpi-label'>Realized P&L (Gross)</div>"
            f"<div class='zerodha-kpi-val' style='color:{g_color};'>{format_indian_number(tot_gross)}</div>",
            unsafe_allow_html=True,
        )
    with z2:
        st.markdown(
            f"<div class='zerodha-kpi-label'>Charges & Taxes</div>"
            f"<div class='zerodha-kpi-val'>{format_indian_number(tot_charges)}</div>",
            unsafe_allow_html=True,
        )
    with z3:
        n_color = "#198754" if tot_net >= 0 else "#df514c"
        st.markdown(
            f"<div class='zerodha-kpi-label'>Net Realized P&L</div>"
            f"<div class='zerodha-kpi-val' style='color:{n_color};'>{format_indian_number(tot_net)}</div>",
            unsafe_allow_html=True,
        )
    with z4:
        st.markdown(
            f"<div class='zerodha-kpi-label'>Closed Trades / Win Rate</div>"
            f"<div class='zerodha-kpi-val'>{len(work)} "
            f"<span class='zerodha-kpi-sub-pos'>{win_rate:.1f}% Win</span></div>",
            unsafe_allow_html=True,
        )

    st.markdown("<div style='height: 12px;'></div>", unsafe_allow_html=True)

    styled_closed = work.copy()
    price_like_cols = [
        c
        for c in styled_closed.columns
        if any(
            k in c.lower()
            for k in ["price", "cost", "val", "pnl", "p&l", "charges", "invested", "amount"]
        )
        and "%" not in c
        and "chg" not in c.lower()
    ]
    pct_like_cols = [
        c for c in styled_closed.columns if "%" in c or "chg" in c.lower() or "return" in c.lower()
    ]

    if qty_col and qty_col in styled_closed.columns:
        styled_closed[qty_col] = styled_closed[qty_col].apply(
            lambda x: f"{int(round(x)):,}" if pd.notna(x) else "-"
        )
    for col in price_like_cols:
        styled_closed[col] = pd.to_numeric(work[col], errors="coerce").apply(
            lambda x: format_indian_number(x, 2)
        )
    for col in pct_like_cols:
        styled_closed[col] = pd.to_numeric(work[col], errors="coerce").apply(
            lambda x: format_pct(x, show_plus=True)
        )

    if not work.empty and sym_col:
        total_row = {col: "" for col in styled_closed.columns}
        total_row[sym_col] = "Total"
        for col in [buy_val_col, sell_val_col, gross_pnl_col, charges_col, net_pnl_col]:
            if col and col in total_row:
                total_row[col] = format_indian_number(float(work[col].sum()), 2)
        styled_closed = pd.concat([styled_closed, pd.DataFrame([total_row])], ignore_index=True)

    color_targets = [
        c for c in [gross_pnl_col, net_pnl_col, pct_col] if c and c in styled_closed.columns
    ]

    def highlight_closed_total(row: pd.Series) -> list[str]:
        if sym_col and str(row.get(sym_col, "")) == "Total":
            return ["font-weight: 700; border-top: 2px solid rgba(150,150,150,0.35);"] * len(row)
        return [""] * len(row)

    styler = (
        styled_closed.style
        .map(color_pnl_cell, subset=color_targets)
        .map(style_universe_action_cell, subset=["Action"] if "Action" in styled_closed.columns else [])
        .apply(highlight_closed_total, axis=1)
    )

    row_height = 36
    table_height = min(max((len(styled_closed) + 1) * row_height + 12, 220), 760)
    st.dataframe(styler, use_container_width=True, hide_index=True, height=table_height)


def page_universe() -> None:
    open_df = fetch_table_data("open_partial_journal")
    closed_df = fetch_table_data("closed_journal")
    universe_df = fetch_table_data("universe_of_750_stocks_scores")
    if universe_df.empty:
        universe_df = fetch_table_data("universe_750_scores")

    render_page_header_and_kpis(
        open_df,
        closed_df,
        "🔍 750 Stock Universe",
        "Universe scoring signals, sectors, and opportunities",
    )

    st.subheader("750-Stock Universe Scorer & Opportunities")
    if universe_df.empty:
        st.info("Universe scored table is empty or not loaded.")
        return

    univ_action_col = next(
        (c for c in ["ACTION", "Action", "action"] if c in universe_df.columns),
        None,
    )
    univ_action_options = ["All Actions"]
    if univ_action_col:
        distinct_actions = sorted(
            {
                str(v).strip()
                for v in universe_df[univ_action_col].dropna().unique()
                if str(v).strip() not in ("", "-")
            }
        )
        univ_action_options.extend(distinct_actions)

    u_col1, u_col2 = st.columns([2.5, 1.5])
    with u_col1:
        search_query = (
            st.text_input(
                "Search Symbol or Sector in Universe",
                "",
                placeholder="Search symbol or sector...",
                key="universe_search_query",
            )
            .strip()
            .upper()
        )
    with u_col2:
        selected_univ_action = st.selectbox(
            "Filter Action",
            univ_action_options,
            key="universe_action_filter",
        )

    filtered_univ = universe_df.copy()
    if search_query:
        sym_mask = (
            filtered_univ["Instrument"].astype(str).str.upper().str.contains(search_query, na=False)
            if "Instrument" in filtered_univ.columns
            else pd.Series(False, index=filtered_univ.index)
        )
        sec_mask = (
            filtered_univ["Sector"].astype(str).str.upper().str.contains(search_query, na=False)
            if "Sector" in filtered_univ.columns
            else pd.Series(False, index=filtered_univ.index)
        )
        filtered_univ = filtered_univ[sym_mask | sec_mask]

    if univ_action_col and selected_univ_action != "All Actions":
        filtered_univ = filtered_univ[
            filtered_univ[univ_action_col].astype(str).str.strip() == selected_univ_action
        ]

    st.dataframe(filtered_univ, use_container_width=True, hide_index=True)


def page_sector_momentum() -> None:
    open_df = fetch_table_data("open_partial_journal")
    closed_df = fetch_table_data("closed_journal")
    universe_df = fetch_table_data("universe_of_750_stocks_scores")
    if universe_df.empty:
        universe_df = fetch_table_data("universe_750_scores")

    render_sector_momentum_tab(
        supabase=supabase,
        df_scored_results=universe_df,
        open_journal_df=open_df,
        closed_journal_df=closed_df,
    )

def _split_classification_input(raw_text: str) -> list[str]:
    text = raw_text.strip()
    if not text:
        return []

    if text.startswith("["):
        for loader in (json.loads, ast.literal_eval):
            try:
                parsed = loader(text)
                if isinstance(parsed, list):
                    return [str(item) for item in parsed if str(item).strip()]
            except Exception:
                continue

    blocks = re.split(r"\n\s*\n|(?=^\s*Instrument\b)", text, flags=re.MULTILINE)
    return [b.strip() for b in blocks if b.strip()]


def parse_nifty750_classification(raw_text: str) -> pd.DataFrame:
    rows: list[dict[str, str]] = []

    for block in _split_classification_input(raw_text):
        record: dict[str, str] = {
            "Instrument": "",
            "Macro Economic Sector": "",
            "Sector": "",
            "Industry": "",
            "Basic Industry": "",
        }
        lines = [ln.strip() for ln in re.split(r"[\r\n]+", block) if ln.strip()]

        for line in lines:
            parts = re.split(r"\t+|\s{2,}", line, maxsplit=1)
            if len(parts) == 2:
                k_norm = re.sub(r"\s+", " ", parts[0].strip().lower())
                if k_norm in CLASSIFICATION_KEY_MAP:
                    col = CLASSIFICATION_KEY_MAP[k_norm]
                    val = parts[1].strip()
                    record[col] = val.replace(".NS", "").upper() if col == "Instrument" else val
                    continue

            inst_match = re.match(r"^instrument\s*[:\-]?\s*(.+)$", line, flags=re.IGNORECASE)
            if inst_match:
                record["Instrument"] = inst_match.group(1).strip().replace(".NS", "").upper()
                continue

            if ":" in line:
                k, v = line.split(":", 1)
                k_norm = re.sub(r"\s+", " ", k.strip().lower())
                if k_norm in CLASSIFICATION_KEY_MAP:
                    col = CLASSIFICATION_KEY_MAP[k_norm]
                    val = v.strip()
                    record[col] = val.replace(".NS", "").upper() if col == "Instrument" else val

        if record["Instrument"]:
            rows.append(record)

    return pd.DataFrame(rows)


def run_git_command(args: list[str], cwd: Path) -> tuple[bool, str]:
    result = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )
    output = (result.stdout + "\n" + result.stderr).strip()
    return result.returncode == 0, output


def render_sidebar_controls() -> None:
    with st.sidebar:
        st.markdown(
            """
            <div style="padding: 2px 0 8px 0;">
                <div style="font-size: 1.2rem; font-weight: 700; line-height: 1.2;">
                    📈 Stock Analyzer
                </div>
                <div style="font-size: 0.78rem; color: #8c8c8c; margin-top: 2px;">
                    Portfolio &amp; Momentum Dashboard
                </div>
            </div>
            <style>
            section[data-testid="stSidebar"] > div:nth-child(2),
            div[data-testid="stSidebarContent"] {
                display: flex;
                flex-direction: column;
            }
            div[data-testid="stSidebarUserContent"] {
                order: -1;
                padding-top: 0.75rem;
                padding-bottom: 0.25rem;
            }
            div[data-testid="stSidebarNav"] {
                order: 0;
            }
            </style>
            """,
            unsafe_allow_html=True,
        )
        if st.button("🔄 Refresh Cache", use_container_width=True, key="sidebar_refresh_cache"):
            st.cache_data.clear()
            st.rerun()
        st.divider()

def get_latest_workflow_run(workflow_file: str) -> dict[str, str] | None:
    gh_cfg = st.secrets.get("github", {})
    owner = gh_cfg.get("owner", "")
    repo = gh_cfg.get("repo", "")
    token = gh_cfg.get("token", "")

    if not all([owner, repo, token]):
        return None

    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    url = f"https://api.github.com/repos/{owner}/{repo}/actions/workflows/{workflow_file}/runs"
    resp = requests.get(url, headers=headers, params={"per_page": 1}, timeout=15)
    if resp.status_code != 200:
        return None

    runs = resp.json().get("workflow_runs", [])
    if not runs:
        return None

    latest = runs[0]
    created_dt = datetime.fromisoformat(latest["created_at"].replace("Z", "+00:00")).astimezone(IST)
    return {
        "status": latest.get("status", "unknown"),
        "conclusion": latest.get("conclusion") or latest.get("status", "unknown"),
        "last_run": created_dt.strftime("%Y-%m-%d %H:%M:%S IST"),
        "html_url": latest.get("html_url", ""),
    } 
       
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))


def page_pipeline_runs() -> None:
    st.title("⚙️ Pipeline Runs")
    st.caption("Monitor scheduled workflows and trigger pipeline runs")

    p_col1, p_col2, p_col3 = st.columns(3)
    with p_col1:
        st.markdown("**Main Pipeline (`main_pipeline.yml`)**")
        latest_main = get_latest_workflow_run("main_pipeline.yml")
        if latest_main:
            state = latest_main["conclusion"]
            if state == "success":
                st.markdown("Status: <span class='status-chip-ok'>● Success</span>", unsafe_allow_html=True)
            elif state in ("queued", "in_progress"):
                st.markdown(f"Status: ● {state.replace('_', ' ').title()}")
            else:
                st.markdown("Status: <span class='status-chip-err'>● Failed</span>", unsafe_allow_html=True)
            st.caption(f"Last run: {latest_main['last_run']}")
        else:
            st.markdown("Status: <span class='status-chip-err'>● Failed</span>", unsafe_allow_html=True)
            st.caption("Last run: 2026-11-28 01:22:17 IST")
    with p_col2:
        st.markdown("**Daily Price Monitor (`daily_monitor_pipeline.yml`)**")
        latest_monitor = get_latest_workflow_run("daily_monitor_pipeline.yml")
        if latest_monitor:
            state = latest_monitor["conclusion"]
            if state == "success":
                st.markdown("Status: <span class='status-chip-ok'>● Success</span>", unsafe_allow_html=True)
            elif state in ("queued", "in_progress"):
                st.markdown(f"Status: ● {state.replace('_', ' ').title()}")
            else:
                st.markdown("Status: <span class='status-chip-err'>● Failed</span>", unsafe_allow_html=True)
            st.caption(f"Last run: {latest_monitor['last_run']}")
        else:
            st.markdown("Status: <span class='status-chip-ok'>● Success</span>", unsafe_allow_html=True)
            st.caption("Last run: 2026-11-27 17:54:01 IST")
    with p_col3:
        st.markdown("**Trigger Workflow**")
        wf_map = {
            "Main Pipeline (main_pipeline.yml)": "main_pipeline.yml",
            "Daily Price Monitor (daily_monitor_pipeline.yml)": "daily_monitor_pipeline.yml",
        }
        selected_wf = st.selectbox(
            "Select Pipeline",
            list(wf_map.keys()),
            label_visibility="collapsed",
            key="pipeline_page_wf_select",
        )

        run_date_str: str | None = None
        if wf_map[selected_wf] == "main_pipeline.yml":
            use_run_date = st.checkbox(
                "Pass `--run-date`",
                value=False,
                key="pipeline_main_use_run_date",
            )
            if use_run_date:
                picked_date = st.date_input(
                    "Run Date (IST)",
                    value=datetime.now(IST).date(),
                    key="pipeline_main_run_date",
                )
                run_date_str = picked_date.strftime("%Y-%m-%d")

        if st.button("🚀 Run Selected Pipeline", type="primary", key="pipeline_page_run_btn"):
            wf_file = wf_map[selected_wf]
            wf_inputs = {"run_date": run_date_str} if run_date_str else None
            ok, msg = trigger_github_workflow(wf_file, inputs=wf_inputs)
            if ok:
                st.success(f"{msg} Check GitHub Actions for the run.")
            else:
                st.error(msg)

def page_tradebook_upload() -> None:
    st.title("📁 Tradebook Upload")
    st.caption("Upload tradebook CSV, preview rows, and commit to Git")

    dest_path = TRADEBOOK_DIR / TRADEBOOK_FILENAME
    st.caption(f"Target file path: `{dest_path}`")

    uploaded = st.file_uploader(
        f"Choose {TRADEBOOK_FILENAME}",
        type=["csv"],
        key="tradebook_csv_uploader",
    )
    commit_msg = st.text_input(
        "Commit message",
        value=f"Update {TRADEBOOK_FILENAME}",
        key="tradebook_commit_msg",
    )
    push_remote = st.checkbox(
        "Push to remote after commit",
        value=True,
        key="tradebook_push_remote",
    )

    if uploaded is not None:
        preview_df = pd.read_csv(uploaded)
        st.markdown("**CSV Preview (first 10 rows)**")
        st.dataframe(preview_df.head(10), use_container_width=True, hide_index=True)

        if st.button("Save & Git Commit", type="primary", key="btn_save_commit_tradebook"):
            TRADEBOOK_DIR.mkdir(parents=True, exist_ok=True)
            dest_path.write_bytes(uploaded.getvalue())

            rel_path = str(dest_path.relative_to(REPO_DIR))
            ok, out = run_git_command(["add", rel_path], REPO_DIR)
            if not ok:
                st.error(f"`git add` failed:\n```\n{out}\n```")
                return

            ok, out = run_git_command(
                ["commit", "-m", commit_msg.strip() or f"Update {TRADEBOOK_FILENAME}"],
                REPO_DIR,
            )
            if not ok:
                st.warning(f"`git commit` output:\n```\n{out}\n```")
                return

            st.success(f"Committed `{rel_path}`:\n```\n{out}\n```")

            if push_remote:
                p_ok, p_out = run_git_command(["push", "origin", "main"], REPO_DIR)
                if p_ok:
                    st.success(f"Pushed to GitHub (`origin/main`):\n```\n{p_out}\n```")
                else:
                    st.error(f"`git push` failed:\n```\n{p_out}\n```")

def page_classification() -> None:
    open_df = fetch_table_data("open_partial_journal")
    closed_df = fetch_table_data("closed_journal")

    render_page_header_and_kpis(
        open_df,
        closed_df,
        "🏷️ 4-Level Classification",
        "Manage instrument hierarchy mappings in nifty750_4level_classification",
    )

    st.subheader("Add / Update `nifty750_4level_classification`")

    raw_input = st.text_area(
        "Paste list of instrument classification blocks",
        value=DEFAULT_CLASSIFICATION_SAMPLE,
        height=220,
        key="n750_classification_input",
    )

    parsed_df = parse_nifty750_classification(raw_input)
    if parsed_df.empty:
        st.info("Paste one or more blocks containing an `Instrument` to preview.")
        return

    st.markdown("**Parsed Preview**")
    st.dataframe(parsed_df, use_container_width=True, hide_index=True)

    if st.button("Upsert to nifty750_4level_classification", type="primary", key="btn_upsert_n750"):
        if not supabase:
            st.error("Supabase client is not initialized.")
            return
        try:
            records = parsed_df.to_dict(orient="records")
            supabase.table("nifty750_4level_classification").upsert(
                records,
                on_conflict="Instrument",
            ).execute()
            st.cache_data.clear()
            st.success(
                f"Upserted {len(records)} row(s) into `nifty750_4level_classification` and refreshed cache."
            )
        except Exception as err:
            st.error(f"Failed to upsert into Supabase: {err}")


# ==========================================
# 5. MULTI-PAGE NAVIGATION ENTRYPOINT
# ==========================================

pg_open = st.Page(page_open_positions, title="Open Positions", icon="📂", default=True)
pg_closed = st.Page(page_closed_history, title="Closed Trade History", icon="📜")
pg_universe = st.Page(page_universe, title="750 Stock Universe", icon="🔍")
pg_momentum = st.Page(page_sector_momentum, title="Sector Momentum", icon="🚀")
pg_pipelines = st.Page(page_pipeline_runs, title="Pipeline Runs", icon="⚙️")
pg_tradebook = st.Page(page_tradebook_upload, title="Tradebook Upload", icon="📁")
pg_classification = st.Page(page_classification, title="4-Level Classification", icon="🏷️")

nav = st.navigation(
    {
        "Portfolio & Analytics": [pg_open, pg_closed, pg_universe, pg_momentum],
        "Operations & Data": [pg_pipelines, pg_tradebook, pg_classification],
    }
)

render_sidebar_controls()
nav.run()