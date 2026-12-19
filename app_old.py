import ast
import inspect
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, Optional, Set, Any

# Ensure project root is on sys.path whether `app.py` is at repo root or in a subfolder
PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import numpy as np
import pandas as pd
import requests
import streamlit as st

from src.utils.supabase_client import get_supabase_client
from tabs.sector_momentum_tab import render_sector_momentum_tab

# ==========================================
# 1. STREAMLIT CONFIG, GROUPS & STYLING
# ==========================================
st.set_page_config(
    page_title="Stock Analyzer & Portfolio Dashboard",
    page_icon="📈",
    layout="wide",
)

UNIVERSE_GROUPS: Dict[str, dict] = {
    "Nifty 750": {
        "key_prefix": "n750",
        "universe_label": "🔍 750 Stock Universe",
        "open_table": "open_partial_journal",
        "closed_table": "closed_journal",
        "universe_tables": ["universe_of_750_stocks_scores", "universe_750_scores"],
        "momentum_history_table": "hierarchy_momentum_history_750",
        "action_history_table": "action_history_last_week_11m",
        "momentum_scope": "nifty_750",
    },
    "Nifty 751-1000": {
        "key_prefix": "n751_1000",
        "universe_label": "🔍 751-1000 Stock Universe",
        "open_table": "open_partial_journal",
        "closed_table": "closed_journal",
        "universe_tables": ["universe_1000_ex_750_scores", "universe_751_1000_stocks_scores"],
        "momentum_history_table": "hierarchy_momentum_history_751_1000",
        "action_history_table": "action_history_last_week_11m",
        "momentum_scope": "nifty_751_1000",
    },
}

COMMON_PAGES = [
    "⚙️ Pipeline Runs",
    "📁 Tradebook Upload",
    "🏷️ 4-Level Classification",
]

CLASSIFICATION_TABLE = "stock_classification_4level"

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
def fetch_table_data(table_name: str, warn_on_error: bool = True) -> pd.DataFrame:
    if not supabase or not table_name:
        return pd.DataFrame()
    try:
        response = supabase.table(table_name).select("*").execute()
        data = response.data
        return pd.DataFrame(data) if data else pd.DataFrame()
    except Exception as e:
        if warn_on_error:
            st.warning(f"Error fetching table '{table_name}': {e}")
        return pd.DataFrame()


def load_universe_df(group_cfg: dict) -> pd.DataFrame:
    """Loads the universe table for the active Stock Universe Group."""
    tables = group_cfg.get("universe_tables", [])
    for idx, tbl in enumerate(tables):
        is_last = idx == len(tables) - 1
        df = fetch_table_data(tbl, warn_on_error=is_last)
        if isinstance(df, pd.DataFrame) and not df.empty:
            return df
    return pd.DataFrame()


def get_group_symbols(universe_df: pd.DataFrame) -> Set[str]:
    """Extracts uppercase stock symbols belonging strictly to the active universe group."""
    if universe_df is None or universe_df.empty:
        return set()
    sym_col = next((c for c in ["Instrument", "Symbol", "symbol"] if c in universe_df.columns), None)
    if not sym_col:
        return set()
    return {
        str(s).strip().upper()
        for s in universe_df[sym_col].dropna()
        if str(s).strip()
    }


def filter_df_to_group_symbols(
    df: pd.DataFrame,
    allowed_symbols: Set[str],
    strict: bool = True,
) -> pd.DataFrame:
    """
    Filters a DataFrame so only rows whose Instrument/Symbol belongs to `allowed_symbols`
    are returned. When `strict=True` and `allowed_symbols` is empty, returns an empty DataFrame
    so stocks from another universe never leak into the active group.
    """
    if df is None or df.empty:
        return pd.DataFrame()
    sym_col = next((c for c in ["Instrument", "Symbol", "symbol"] if c in df.columns), None)
    if not sym_col:
        return pd.DataFrame() if strict else df.copy()
    if not allowed_symbols:
        return pd.DataFrame() if strict else df.copy()

    work = df.copy()
    norm_syms = work[sym_col].astype(str).str.strip().str.upper()
    return work[norm_syms.isin(allowed_symbols)].copy()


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


def get_universe_action_map(
    universe_df: Optional[pd.DataFrame] = None,
    group_cfg: Optional[dict] = None,
) -> Dict[str, str]:
    """Returns a {SYMBOL: ACTION} mapping from the active group's universe table."""
    df = universe_df
    if df is None or df.empty:
        df = load_universe_df(group_cfg or UNIVERSE_GROUPS["Nifty 750"])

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
    """Attaches the `Action` column from the active universe matched by symbol."""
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
    Converts open positions into Zerodha Kite Holdings format.
    When `consolidate=True`, aggregates multiple FIFO lots of the same symbol.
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
    net_col = next(
        (c for c in ["Net Pnl", "Net P&L", "Net PnL"] if not closed_df.empty and c in closed_df.columns),
        None,
    )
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
# 4. GROUP-SPECIFIC PAGE RENDERERS
# ==========================================
MONTH_COLS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def render_open_positions_action_history(
    open_instruments: list[str] | set[str],
    allowed_symbols: Set[str],
    group_cfg: dict,
) -> None:
    """Tracks monthly action history strictly for open holdings in the selected group."""
    st.markdown("---")
    st.subheader("Monthly Action History (Open Positions)")

    prefix = group_cfg["key_prefix"]
    hist_table = group_cfg.get("action_history_table", "action_history_last_week_11m")

    scoped_open_syms = {
        str(s).strip().upper()
        for s in open_instruments
        if str(s).strip() and str(s).strip().upper() in allowed_symbols
    }
    if not scoped_open_syms:
        st.info("No open instruments in this Stock Universe Group to match in action history.")
        return

    hist_df = fetch_table_data(hist_table, warn_on_error=False)
    if hist_df.empty or "Instrument" not in hist_df.columns:
        st.info(f"No records found in `{hist_table}`.")
        return

    work = hist_df.copy()
    work["Instrument"] = work["Instrument"].astype(str).str.strip().str.upper()
    work = work[work["Instrument"].isin(scoped_open_syms)].copy()

    if work.empty:
        st.info("None of the current open positions in this group appear in monthly action history.")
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
                key=f"{prefix}_open_pos_ah_sym_filter",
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
            key=f"{prefix}_open_pos_ah_month_filter",
        )
    with f3:
        sel_action = st.selectbox(
            "Action",
            ["All Actions", *distinct_actions],
            label_visibility="collapsed",
            key=f"{prefix}_open_pos_ah_action_filter",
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


def page_open_positions(group_name: str, group_cfg: dict) -> None:
    prefix = group_cfg["key_prefix"]
    universe_df = load_universe_df(group_cfg)
    allowed_symbols = get_group_symbols(universe_df)
    action_map = get_universe_action_map(universe_df, group_cfg)

    raw_open_df = fetch_table_data(group_cfg["open_table"])
    raw_closed_df = fetch_table_data(group_cfg["closed_table"], warn_on_error=False)

    open_df = filter_df_to_group_symbols(raw_open_df, allowed_symbols, strict=bool(allowed_symbols))
    closed_df = filter_df_to_group_symbols(raw_closed_df, allowed_symbols, strict=bool(allowed_symbols))

    render_page_header_and_kpis(
        open_df,
        closed_df,
        f"📂 Open Positions — {group_name}",
        f"Showing only {group_name} stocks ({len(allowed_symbols)} universe symbols)",
        show_kpis=True,
    )

    if open_df.empty:
        st.info(f"No active open positions for **{group_name}**.")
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
            key=f"{prefix}_open_positions_view_mode",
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
                key=f"{prefix}_open_pos_search",
            )
            .strip()
            .upper()
        )
    with f2:
        action_filter = st.selectbox(
            "Filter Action",
            action_options,
            label_visibility="collapsed",
            key=f"{prefix}_open_pos_action_filter",
        )
    with f3:
        show_risk_cols = st.checkbox(
            "Show Custom Sizing & Risk Columns",
            value=not consolidate,
            key=f"{prefix}_open_pos_show_risk_cols",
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
    render_open_positions_action_history(open_syms, allowed_symbols, group_cfg)


def build_closed_history_view(df: pd.DataFrame, consolidate: bool = True) -> pd.DataFrame:
    """
    Prepares closed trades for either consolidated per-Instrument view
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
        c
        for c in [
            qty_col,
            buy_cost_col,
            sell_cost_col,
            buy_val_col,
            sell_val_col,
            gross_pnl_col,
            charges_col,
            net_pnl_col,
            pct_col,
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


def page_closed_history(group_name: str, group_cfg: dict) -> None:
    prefix = group_cfg["key_prefix"]
    universe_df = load_universe_df(group_cfg)
    allowed_symbols = get_group_symbols(universe_df)
    action_map = get_universe_action_map(universe_df, group_cfg)

    raw_open_df = fetch_table_data(group_cfg["open_table"], warn_on_error=False)
    raw_closed_df = fetch_table_data(group_cfg["closed_table"])

    open_df = filter_df_to_group_symbols(raw_open_df, allowed_symbols, strict=bool(allowed_symbols))
    closed_df = filter_df_to_group_symbols(raw_closed_df, allowed_symbols, strict=bool(allowed_symbols))

    render_page_header_and_kpis(
        open_df,
        closed_df,
        f"📜 Closed Trade History — {group_name}",
        f"Showing only {group_name} closed trades ({len(allowed_symbols)} universe symbols)",
        show_kpis=True,
    )

    if closed_df.empty:
        st.info(f"No closed trade records found for **{group_name}**.")
        return

    c_head1, c_head2 = st.columns([3, 1.3])
    with c_head1:
        st.subheader("Closed Trades")
    with c_head2:
        mode = st.radio(
            "Closed View Mode",
            ["Consolidated by Symbol", "Detailed Lots"],
            horizontal=True,
            label_visibility="collapsed",
            key=f"{prefix}_closed_view_mode",
        )

    view_df = build_closed_history_view(closed_df, consolidate=(mode == "Consolidated by Symbol"))
    sym_col = next((c for c in ["Instrument", "Symbol"] if c in view_df.columns), None)
    if sym_col:
        view_df = _attach_universe_action(view_df, action_map, sym_col=sym_col)
    view_df["Outcome"] = view_df.apply(_classify_closed_price_action, axis=1)

    f1, f2, f3 = st.columns([2, 1.5, 1.5])
    with f1:
        q = (
            st.text_input(
                "Filter Closed Symbol",
                placeholder="Search symbol...",
                label_visibility="collapsed",
                key=f"{prefix}_closed_search",
            )
            .strip()
            .upper()
        )
    with f2:
        outcomes = ["All Outcomes"] + sorted(
            [o for o in view_df["Outcome"].dropna().unique() if str(o).strip() not in ("", "-")]
        )
        sel_outcome = st.selectbox(
            "Outcome Filter",
            outcomes,
            label_visibility="collapsed",
            key=f"{prefix}_closed_outcome",
        )
    with f3:
        actions = ["All Actions"] + sorted(
            [a for a in view_df["Action"].dropna().unique() if str(a).strip() not in ("", "-")]
        )
        sel_action = st.selectbox(
            "Action Filter",
            actions,
            label_visibility="collapsed",
            key=f"{prefix}_closed_action",
        )

    display_df = view_df.copy()
    if q and sym_col:
        display_df = display_df[display_df[sym_col].astype(str).str.upper().str.contains(q, na=False)]
    if sel_outcome != "All Outcomes":
        display_df = display_df[display_df["Outcome"] == sel_outcome]
    if sel_action != "All Actions":
        display_df = display_df[display_df["Action"] == sel_action]

    num_fmt_cols = [
        c
        for c in [
            "Avg. Buy Cost",
            "Avg. Sell Cost",
            "Buy Value",
            "Sell Value",
            "Gross P&L",
            "Charges",
            "Net Pnl",
            "Net P&L",
            "Net PnL",
        ]
        if c in display_df.columns
    ]
    pct_fmt_cols = [c for c in ["Net Pnl Pct", "Net chg."] if c in display_df.columns]

    styled = display_df.copy()
    for c in num_fmt_cols:
        styled[c] = pd.to_numeric(styled[c], errors="coerce").apply(
            lambda x: format_indian_number(x, 2) if pd.notna(x) else "-"
        )
    for c in pct_fmt_cols:
        styled[c] = pd.to_numeric(styled[c], errors="coerce").apply(
            lambda x: format_pct(x, show_plus=True) if pd.notna(x) else "-"
        )

    color_cols = [
        c
        for c in ["Gross P&L", "Net Pnl", "Net P&L", "Net PnL", "Net Pnl Pct", "Net chg."]
        if c in styled.columns
    ]
    styler = (
        styled.style
        .map(color_pnl_cell, subset=color_cols)
        .map(style_universe_action_cell, subset=["Action"] if "Action" in styled.columns else [])
        .map(style_price_action_cell, subset=["Outcome"] if "Outcome" in styled.columns else [])
    )

    row_height = 36
    table_height = min(max((len(styled) + 1) * row_height + 12, 220), 760)
    st.dataframe(styler, use_container_width=True, hide_index=True, height=table_height)


def _resolve_universe_remarks_table(group_name: str, group_cfg: dict) -> str:
    tables = group_cfg.get("universe_tables") or []
    if tables:
        return str(tables[0]).strip()

    combined = f"{group_name} {group_cfg.get('key_prefix', '')} {group_cfg.get('universe_label', '')}".lower()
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
    db = globals().get("supabase")
    if db is None or not target_table or "REMARKS" not in edited_df.columns:
        return 0, {}

    orig_sym = sym_col if sym_col and sym_col in original_df.columns else next(
        (c for c in ["Instrument", "Symbol", "symbol"] if c in original_df.columns), None
    )
    edit_sym = sym_col if sym_col and sym_col in edited_df.columns else next(
        (c for c in ["Instrument", "Symbol", "symbol"] if c in edited_df.columns), None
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

    render_page_header_and_kpis(
        pd.DataFrame(),
        pd.DataFrame(),
        f"{group_cfg['universe_label']} — {group_name}",
        f"Screener scores, sectors, and signals strictly for {group_name}",
        show_kpis=False,
    )

    if status_key in st.session_state:
        level, msg = st.session_state.pop(status_key)
        if level == "success":
            st.success(msg)
        elif level == "info":
            st.info(msg)
        else:
            st.error(msg)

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
            sel_act = st.selectbox("Action", act_opts, label_visibility="collapsed", key=f"{prefix}_univ_act")
        else:
            sel_act = "All Actions"
    with f3:
        if sec_col:
            sec_opts = ["All Sectors"] + sorted(
                [s for s in universe_df[sec_col].dropna().astype(str).str.strip().unique() if s and s != "-"]
            )
            sel_sec = st.selectbox("Sector", sec_opts, label_visibility="collapsed", key=f"{prefix}_univ_sec")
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

    readonly_cols = [c for c in editable_df.columns if c != "REMARKS"]
    row_height = 36
    table_height = min(max((len(editable_df) + 1) * row_height + 12, 240), 780)
    editor_key = f"{prefix}_univ_remarks_editor_{sel_act}_{sel_sec}_{q}"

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

def page_sector_momentum(group_name: str, group_cfg: dict) -> None:
    universe_df = load_universe_df(group_cfg)
    allowed_symbols = get_group_symbols(universe_df)

    raw_open_df = fetch_table_data(group_cfg["open_table"], warn_on_error=False)
    raw_closed_df = fetch_table_data(group_cfg["closed_table"], warn_on_error=False)

    open_df = filter_df_to_group_symbols(raw_open_df, allowed_symbols, strict=bool(allowed_symbols))
    closed_df = filter_df_to_group_symbols(raw_closed_df, allowed_symbols, strict=bool(allowed_symbols))

    momentum_table = group_cfg.get(
        "momentum_history_table",
        "hierarchy_momentum_history_751_1000"
        if group_cfg.get("momentum_scope") == "nifty_751_1000"
        else "hierarchy_momentum_history_750",
    )

    sig = inspect.signature(render_sector_momentum_tab)
    call_kwargs = {}
    if "supabase" in sig.parameters:
        call_kwargs["supabase"] = supabase
    if "universe" in sig.parameters:
        call_kwargs["universe"] = group_cfg.get("momentum_scope")
    elif "scope" in sig.parameters:
        call_kwargs["scope"] = group_cfg.get("momentum_scope")
    if "group_name" in sig.parameters:
        call_kwargs["group_name"] = group_name
    if "history_table" in sig.parameters:
        call_kwargs["history_table"] = momentum_table
    if "df_scored_results" in sig.parameters:
        call_kwargs["df_scored_results"] = universe_df
    elif "universe_df" in sig.parameters:
        call_kwargs["universe_df"] = universe_df
    if "open_journal_df" in sig.parameters:
        call_kwargs["open_journal_df"] = open_df
    if "closed_journal_df" in sig.parameters:
        call_kwargs["closed_journal_df"] = closed_df

    render_sector_momentum_tab(**call_kwargs)

# ==========================================
# 5. COMMON PAGE RENDERERS
# ==========================================
def page_pipeline_runs() -> None:
    render_page_header_and_kpis(
        pd.DataFrame(),
        pd.DataFrame(),
        "⚙️ Pipeline Runs",
        "Common workflow dispatcher, local pipeline runner, and data cache controls",
        show_kpis=False,
    )

    col_a, col_b = st.columns([2, 1])
    with col_a:
        workflow_file = st.text_input(
            "GitHub Actions Workflow File",
            value="run_pipeline.yml",
            key="common_wf_file",
        )
    with col_b:
        branch_ref = st.text_input(
            "Branch / Ref",
            value=st.secrets.get("github", {}).get("branch", "main"),
            key="common_wf_branch",
        )

    inputs_raw = st.text_area(
        "Workflow Inputs (JSON)",
        value="{}",
        height=90,
        key="common_wf_inputs",
    )

    c1, c2, c3 = st.columns(3)
    with c1:
        if st.button("Dispatch GitHub Workflow", type="primary", key="common_dispatch_wf"):
            try:
                parsed_inputs = json.loads(inputs_raw) if inputs_raw.strip() else {}
                ok, msg = trigger_github_workflow(workflow_file.strip(), parsed_inputs, branch_ref.strip())
                if ok:
                    st.success(msg)
                else:
                    st.error(msg)
            except json.JSONDecodeError as exc:
                st.error(f"Invalid JSON in workflow inputs: {exc}")

    with c2:
        local_cmd = st.text_input(
            "Local Command (optional)",
            placeholder="e.g. python scripts/run_scores.py",
            key="common_local_cmd",
        )
        if st.button("Run Local Command", key="common_run_local"):
            if not local_cmd.strip():
                st.warning("Enter a command first.")
            else:
                try:
                    proc = subprocess.run(
                        local_cmd.strip().split(),
                        cwd=str(REPO_DIR),
                        capture_output=True,
                        text=True,
                        timeout=120,
                    )
                    st.code(proc.stdout or proc.stderr or f"Exited with code {proc.returncode}")
                except Exception as exc:
                    st.error(f"Command failed: {exc}")

    with c3:
        st.write("")
        st.write("")
        if st.button("Clear Cache & Reload Data", key="common_clear_cache"):
            st.cache_data.clear()
            st.rerun()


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


def _parse_classification_items(raw_text: str) -> list[dict[str, str]]:
    """Parses JSON/Python list of classification blocks into normalized rows."""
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
        if supabase and st.button(f"Upsert to `{CLASSIFICATION_TABLE}`", key="common_cls_upsert"):
            supabase.table(CLASSIFICATION_TABLE).upsert(parsed_rows, on_conflict="Instrument").execute()
            st.session_state.pop("parsed_classification_rows", None)
            st.cache_data.clear()
            st.success(f"Upserted {len(parsed_rows)} rows into `{CLASSIFICATION_TABLE}`.")


# ==========================================
# 6. SIDEBAR NAVIGATION & ROUTER
# ==========================================
def main() -> None:
    with st.sidebar:
        st.markdown("### Stock Universe Group")
        selected_group = st.radio(
            "Select Stock Universe Group",
            list(UNIVERSE_GROUPS.keys()),
            label_visibility="collapsed",
            key="active_universe_group",
        )
        group_cfg = UNIVERSE_GROUPS[selected_group]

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

        st.markdown("---")
        st.markdown("### Common Pages")
        selected_common = st.radio(
            "Common Pages",
            ["(None)", *COMMON_PAGES],
            label_visibility="collapsed",
            key="nav_common_page",
        )

    # Track which section was clicked last so switching between Group Pages and Common Pages works intuitively
    if "last_nav_source" not in st.session_state:
        st.session_state["last_nav_source"] = "group"
    if "prev_group_page" not in st.session_state:
        st.session_state["prev_group_page"] = selected_page
    if "prev_common_page" not in st.session_state:
        st.session_state["prev_common_page"] = selected_common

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