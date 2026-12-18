from __future__ import annotations

import numpy as np
import pandas as pd
import streamlit as st


def inject_dashboard_styles() -> None:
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


def format_indian_number(val: float, decimals: int = 2, show_plus: bool = False) -> str:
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
    s = str(val or "").strip().upper()
    if not s or s == "-":
        return ""
    if any(k in s for k in ("BUY", "ACCUMULATE", "ADD", "STRONG BUY")):
        return "color: #198754; font-weight: 600;"
    if any(k in s for k in ("SELL", "EXIT", "AVOID", "TRIM", "REDUCE", "REVIEW")):
        return "color: #df514c; font-weight: 600;"
    return "font-weight: 500;"


def classify_open_price_action(row: pd.Series) -> str:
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


def classify_closed_price_action(row: pd.Series) -> str:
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
    s = str(val or "").strip()
    if not s or s == "-":
        return ""
    if any(k in s for k in ("Exit", "Near SL", "Loss")):
        return "color: #df514c; font-weight: 600;"
    if any(k in s for k in ("Trail", "Win")):
        return "color: #198754; font-weight: 600;"
    return "font-weight: 500;"