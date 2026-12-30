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

CIRCUIT_BAND_TIERS = (10.0, 12.5, 15.0, 17.5, 20.0)


def classify_circuit_from_day_chg(
    day_chg_pct: Any,
    band_pct: float | None = None,
    tolerance_pct: float = 0.25,
    max_band_gap_pct: float = 1.0,
) -> str:
    val = pd.to_numeric(day_chg_pct, errors="coerce")
    if pd.isna(val):
        return "-"
    chg = float(val)

    if band_pct is not None and band_pct > 0:
        label_band = f"{band_pct:g}"
        if chg >= band_pct - tolerance_pct:
            return f"UC ~{label_band}%"
        if chg <= -(band_pct - tolerance_pct):
            return f"LC ~{label_band}%"
        return "-"

    abs_chg = abs(chg)
    nearest_tier = min(CIRCUIT_BAND_TIERS, key=lambda tier: abs(abs_chg - tier))
    gap = abs(abs_chg - nearest_tier)

    if gap > max_band_gap_pct and abs_chg < nearest_tier - tolerance_pct:
        return "-"

    label_tier = f"{nearest_tier:g}"
    prefix = "UC?" if chg > 0 else "LC?"
    return f"{prefix} {label_tier}%"

LC_TIER_STYLES: dict[str, str] = {
    "10": "color: #6b151a; background-color: rgba(220, 53, 69, 0.24); font-weight: 600;",
    "12.5": "color: #5c1218; background-color: rgba(200, 38, 56, 0.38); font-weight: 700;",
    "15": "color: #ffffff; background-color: rgba(185, 28, 28, 0.62); font-weight: 700;",
    "17.5": "color: #ffffff; background-color: rgba(153, 27, 27, 0.80); font-weight: 700;",
    "20": (
        "color: #ffffff; background-color: rgba(127, 29, 29, 0.94); "
        "font-weight: 700; border: 1px solid rgba(255, 255, 255, 0.35);"
    ),
}

UC_TIER_STYLES: dict[str, str] = {
    "10": "color: #0a3622; background-color: rgba(25, 135, 84, 0.24); font-weight: 600;",
    "12.5": "color: #082c1c; background-color: rgba(22, 163, 74, 0.38); font-weight: 700;",
    "15": "color: #ffffff; background-color: rgba(21, 128, 61, 0.62); font-weight: 700;",
    "17.5": "color: #ffffff; background-color: rgba(22, 101, 52, 0.80); font-weight: 700;",
    "20": "color: #ffffff; background-color: rgba(20, 83, 45, 0.94); font-weight: 700;",
}


def style_circuit_cell(val: Any) -> str:
    text = str(val or "").strip()
    if not text or text == "-":
        return ""

    is_lc = text.startswith("LC")
    is_uc = text.startswith("UC")
    if not (is_lc or is_uc):
        return ""

    palette = LC_TIER_STYLES if is_lc else UC_TIER_STYLES
    for tier in ("20", "17.5", "15", "12.5", "10"):
        if text.endswith(f" {tier}%") or text.endswith(f"~{tier}%"):
            return palette[tier]

    return (
        "color: #842029; background-color: rgba(223, 81, 76, 0.18); font-weight: 600;"
        if is_lc
        else "color: #0f5132; background-color: rgba(25, 135, 84, 0.16); font-weight: 600;"
    )