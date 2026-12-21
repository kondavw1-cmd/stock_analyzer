from __future__ import annotations

from typing import Any

import pandas as pd

from src.utils.common import to_finite_float


def format_indian_number(val: float | int | None, decimals: int = 2, show_plus: bool = False) -> str:
    num = to_finite_float(val)
    if num is None:
        return "-"

    sign = "-" if num < 0 else ("+" if (show_plus and num > 0) else "")
    formatted = f"{abs(num):,.{decimals}f}"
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


def format_pct(val: float | int | None, show_plus: bool = True) -> str:
    num = to_finite_float(val)
    if num is None:
        return "-"
    sign = "+" if (show_plus and num > 0) else ""
    return f"{sign}{num:.2f}%"


def color_pnl_cell(val: Any) -> str:
    num = to_finite_float(val)
    if num is None or num == 0:
        return ""
    return "color: #198754; font-weight: 500;" if num > 0 else "color: #df514c; font-weight: 500;"


def style_universe_action_cell(val: Any) -> str:
    s = str(val or "").strip().upper()
    if not s or s == "-":
        return ""
    if s in {"+ADD", "ADD", "BUY", "STRONG BUY", "ACCUMULATE"} or s.startswith(("BUY ", "ADD ")):
        return "color: #198754; font-weight: 600;"
    if s in {"EXIT", "SELL", "AVOID", "TRIM", "REDUCE", "REPLACE"}:
        return "color: #df514c; font-weight: 600;"
    if s == "REVIEW":
        return "color: #b58105; font-weight: 600;"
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
            net_pnl = to_finite_float(row[col])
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