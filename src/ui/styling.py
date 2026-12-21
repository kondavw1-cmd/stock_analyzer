from __future__ import annotations

import math
import numbers
from typing import Any

import pandas as pd
import streamlit as st

NEAR_SL_BUFFER_RATIO = 1.02
TRAIL_TRIM_THRESHOLD_PCT = 20.0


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
        </style>
        """,
        unsafe_allow_html=True,
    )


def format_indian_number(val: float, decimals: int = 2, show_plus: bool = False) -> str:
    if val is None or pd.isna(val):
        return "-"
    num = float(val)
    if not math.isfinite(num):
        return "-"

    rounded = round(num, decimals)
    if rounded == 0.0:
        rounded = 0.0

    sign = ""
    if rounded < 0:
        sign = "-"
    elif show_plus and rounded > 0:
        sign = "+"

    abs_val = abs(rounded)
    formatted = f"{abs_val:,.{decimals}f}"
    parts = formatted.split(".")
    int_part = parts[0].replace(",", "")
    dec_part = f".{parts[1]}" if len(parts) > 1 else ""

    if len(int_part) > 3:
        last3 = int_part[-3:]
        rest = int_part[:-3]
        groups: list[str] = []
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
    num = round(float(val), 2)
    if num == 0.0:
        num = 0.0
    sign = "+" if (show_plus and num > 0) else ""
    return f"{sign}{num:.2f}%"


def _parse_numeric_cell(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, numbers.Real):
        num = float(val)
        return num if math.isfinite(num) else None
    if isinstance(val, str):
        cleaned = (
            val.replace(",", "")
            .replace("%", "")
            .replace("₹", "")
            .replace("−", "-")
            .strip()
        )
        if not cleaned or cleaned in {"-", "Total"}:
            return None
        try:
            num = float(cleaned)
            return num if math.isfinite(num) else None
        except ValueError:
            return None
    return None


def color_pnl_cell(val: Any) -> str:
    num = _parse_numeric_cell(val)
    if num is None or num == 0.0:
        return ""
    return "color: #198754; font-weight: 500;" if num > 0 else "color: #df514c; font-weight: 500;"


def style_universe_action_cell(val: Any) -> str:
    s = str(val or "").strip().upper()
    if not s or s == "-":
        return ""
    if any(k in s for k in ("BUY", "ACCUMULATE", "ADD", "STRONG BUY")):
        return "color: #198754; font-weight: 600;"
    if any(k in s for k in ("SELL", "EXIT", "AVOID", "TRIM", "REDUCE", "REVIEW")):
        return "color: #df514c; font-weight: 600;"
    return "font-weight: 500;"


def classify_open_price_action(row: pd.Series) -> str:
    ltp = _parse_numeric_cell(row.get("LTP"))
    sl = _parse_numeric_cell(row.get("Defined SL [RISK]"))
    net_chg = _parse_numeric_cell(row.get("Net chg."))

    if ltp is not None and sl is not None and sl > 0:
        if ltp <= sl:
            return "🚨 Exit (SL Hit)"
        if ltp <= sl * NEAR_SL_BUFFER_RATIO:
            return "⚠️ Near SL"
    if net_chg is not None and net_chg >= TRAIL_TRIM_THRESHOLD_PCT:
        return "🎯 Trail / Trim"
    return "Hold"


def classify_closed_price_action(row: pd.Series) -> str:
    for col in ("Net Pnl", "Net PnL", "Net P&L", "Net PNL"):
        if col in row.index:
            net_pnl = _parse_numeric_cell(row[col])
            if net_pnl is not None:
                if net_pnl > 0:
                    return "✅ Win"
                if net_pnl < 0:
                    return "❌ Loss"
                return "➖ Flat"
    return "-"


def style_price_action_cell(val: Any) -> str:
    s = str(val or "").strip()
    if not s or s == "-":
        return ""
    if any(k in s for k in ("Exit", "Near SL", "Loss")):
        return "color: #df514c; font-weight: 600;"
    if any(k in s for k in ("Trail", "Win")):
        return "color: #198754; font-weight: 600;"
    return "font-weight: 500;"


def style_ema_breakdown_cell(val: Any) -> str:
    s = str(val or "").strip()
    if not s or s == "-":
        return "color: #9b9b9b;"
    if "Below" in s:
        return "color: #df514c; font-weight: 600;"
    if "Above" in s:
        return "color: #198754; font-weight: 500;"
    return "font-weight: 500;"