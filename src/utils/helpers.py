from __future__ import annotations

import datetime as dt_mod
import logging
from datetime import datetime
from typing import Any

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import math
from typing import Any

import pandas as pd

from src.utils.common import is_missing_scalar, normalize_symbol

from config.settings import (
    GROUP_STOCK_RANKING_COLUMNS,
    COLUMN_ALIASES,
    HIERARCHY_COLUMNS,
)

logger = logging.getLogger(__name__)


def parse_upcoming_event(calendar_data: Any) -> tuple[str, str]:
    """Parses yfinance calendar data to find the nearest upcoming corporate event."""
    today = dt_mod.date.today()
    event_date = "TBD"
    event_name = "Board Meeting"

    if calendar_data is None:
        return event_date, event_name

    if isinstance(calendar_data, pd.DataFrame):
        if calendar_data.empty:
            return event_date, event_name
        calendar_data = calendar_data.iloc[:, 0].to_dict()

    if not isinstance(calendar_data, dict):
        return event_date, event_name

    norm_cal = {str(k).lower().strip(): v for k, v in calendar_data.items()}

    for keys, label in (
        (("earnings date", "earnings_date"), "Earnings Call"),
        (("ex-dividend date", "ex_dividend_date"), "Dividend Ex-Date"),
    ):
        val = next((norm_cal.get(k) for k in keys if norm_cal.get(k)), None)
        if not val:
            continue
        target = val[0] if isinstance(val, list) and val else val
        if hasattr(target, "date"):
            target_date = target.date()
        elif isinstance(target, str):
            ts = pd.to_datetime(target, errors="coerce")
            target_date = None if pd.isna(ts) else ts.date()
        else:
            target_date = None

        if isinstance(target_date, dt_mod.date) and target_date >= today:
            return target_date.strftime("%Y-%m-%d"), label

    return event_date, event_name


CRORE_DIVISOR = Decimal("10000000")  # 1e7 INR

def market_cap_inr_to_crores(
    mcap_raw: Any,
    *,
    decimals: int = 2,
) -> float | None:
    """Converts raw market cap in INR (e.g. yfinance `info.get('marketCap')`) to crores.

    Returns `None` for missing, non-numeric, non-finite, or non-positive values.
    """
    if mcap_raw is None or isinstance(mcap_raw, bool):
        return None
    if isinstance(mcap_raw, float) and not math.isfinite(mcap_raw):
        return None

    try:
        raw_dec = mcap_raw if isinstance(mcap_raw, Decimal) else Decimal(str(mcap_raw).strip())
    except (InvalidOperation, ValueError):
        return None

    if not raw_dec.is_finite() or raw_dec <= 0:
        return None

    quantum = Decimal("1") if decimals <= 0 else Decimal(f"1e-{decimals}")
    crores_dec = (raw_dec / CRORE_DIVISOR).quantize(quantum, rounding=ROUND_HALF_UP)
    return float(crores_dec)

def get_market_cap_tier_inr(market_cap: Any) -> str:
    """Categorizes asset size based on SEBI-equivalent INR thresholds."""
    if is_missing_scalar(market_cap):
        return "N/A"
    try:
        cap = float(market_cap)
    except (TypeError, ValueError):
        return "N/A"

    if cap >= 1_000_000_000_000:
        return "Mega Cap"
    if cap >= 850_000_000_000:
        return "Large Cap"
    if cap >= 220_000_000_000:
        return "Mid Cap"
    return "Small Cap"


def calculate_holding_duration_in_weeks(entry_time: Any, exit_time: Any = None) -> str:
    """Computes holding duration in weeks given entry and exit times."""
    if is_missing_scalar(entry_time) or str(entry_time).strip() == "":
        return ""
    try:
        dt_entry = pd.to_datetime(entry_time, dayfirst=True, errors="coerce")
        if pd.isna(dt_entry):
            return ""
        if not is_missing_scalar(exit_time) and str(exit_time).strip() != "":
            dt_exit = pd.to_datetime(exit_time, dayfirst=True, errors="coerce")
            if pd.isna(dt_exit):
                dt_exit = datetime.now()
        else:
            dt_exit = datetime.now()
        delta_days = max((dt_exit - dt_entry).days, 0)
        weeks = delta_days / 7.0
        return f"{int(weeks)} weeks" if weeks == int(weeks) else f"{weeks:.1f} weeks"
    except Exception:
        return ""


def _build_score_lookup(df_scored_results: pd.DataFrame) -> dict[str, dict[str, Any]]:
    lookup: dict[str, dict[str, Any]] = {}
    if "Ticker" not in df_scored_results.columns:
        return lookup
    for _, r in df_scored_results.iterrows():
        key = normalize_symbol(r.get("Ticker"))
        if key:
            lookup[key] = {
                "Market CAP AMT": r.get("Market_Cap_Amount", ""),
                "Market CAP": r.get("Market_Cap_Tier", ""),
                "ATH (P-66%)": r.get("ATH_Price_Grade", ""),
                "ATP (P-75%)": r.get("ATH_Profit_Grade", ""),
                "Nifty 500 [OTP] (P-82%)": r.get("Nifty_Alpha_Grade", ""),
                "Sector Index (P-82%)": r.get("Sector_Alpha_Grade", ""),
                "REVISION SCORE": r.get("Review_Score", ""),
                "ACTION": r.get("ACTION", ""),
            }
    return lookup


def _enrich_journal_df(
    journal_df: pd.DataFrame,
    df_scored_results: pd.DataFrame,
    id_cols: tuple[str, ...],
) -> pd.DataFrame:
    if journal_df is None or journal_df.empty or df_scored_results is None or df_scored_results.empty:
        return journal_df
    scored_map = _build_score_lookup(df_scored_results)
    empty_scores = {
        "Market CAP AMT": "",
        "Market CAP": "",
        "ATH (P-66%)": "",
        "ATP (P-75%)": "",
        "Nifty 500 [OTP] (P-82%)": "",
        "Sector Index (P-82%)": "",
        "REVISION SCORE": "",
        "ACTION": "",
    }
    rows = []
    for _, row in journal_df.iterrows():
        d = row.to_dict()
        raw_id = next((row.get(c) for c in id_cols if c in row.index and not is_missing_scalar(row.get(c))), "")
        d.update(scored_map.get(normalize_symbol(raw_id), empty_scores))
        rows.append(d)
    out = pd.DataFrame(rows)
    sort_col = next((c for c in id_cols if c in out.columns), None)
    return out.sort_values(sort_col) if sort_col else out


def enrich_open_journal_df(
    open_journal_df: pd.DataFrame,
    df_scored_results: pd.DataFrame,
) -> pd.DataFrame:
    return _enrich_journal_df(open_journal_df, df_scored_results, ("Instrument",))


def enrich_closed_journal_df(
    closed_journal_df: pd.DataFrame,
    df_scored_results: pd.DataFrame,
) -> pd.DataFrame:
    return _enrich_journal_df(closed_journal_df, df_scored_results, ("Instrument", "symbol"))


def build_universe_750_scores_df(
    df_scored_results: pd.DataFrame,
    total_capital: float = 150000.0,
    allocation_pct: float = 0.065,
    open_journal_df: pd.DataFrame | None = None,
) -> pd.DataFrame:
    if df_scored_results is None or df_scored_results.empty:
        return pd.DataFrame()

    open_symbols: set[str] = set()
    if open_journal_df is not None and not open_journal_df.empty and "Instrument" in open_journal_df.columns:
        open_symbols = {
            normalize_symbol(s)
            for s in open_journal_df["Instrument"].dropna()
            if normalize_symbol(s)
        }

    assembled_rows: list[dict[str, Any]] = []
    for _, row in df_scored_results.iterrows():
        ticker = row.get("Ticker", "")
        ticker_key = normalize_symbol(ticker)
        stock_price = row.get("Stock_Price", 0.0)
        allowed_inv = (total_capital * allocation_pct) if total_capital > 0 else 0.0
        allowed_shs = int(allowed_inv / stock_price) if stock_price and stock_price > 0 else 0
        remarks_val = "Already In Trade" if ticker_key in open_symbols else ""

        assembled_rows.append(
            {
                "Instrument": ticker,
                "LTP": stock_price,
                "Sector": row.get("Sector", ""),
                "Broad Based Index": row.get("Broad_Based", row.get("Board_Based", "")),
                "Market CAP AMT": row.get("Market_Cap_Amount", ""),
                "Market CAP": row.get("Market_Cap_Tier", ""),
                "Upcoming Event Date": row.get("Upcoming_Event_Date", ""),
                "Upcoming Event Name": row.get("Upcoming_Event_Name", ""),
                "Volatility_%": row.get("Volatility_%", 0.0),
                "Sharpe_Ratio": row.get("Sharpe_Ratio", 0.0),
                "ATH (P-66%)": row.get("ATH_Price_Grade", ""),
                "ATP (P-75%)": row.get("ATH_Profit_Grade", ""),
                "Nifty 500 [OTP] (P-82%)": row.get("Nifty_Alpha_Grade", ""),
                "Sector Index (P-82%)": row.get("Sector_Alpha_Grade", ""),
                "REVISION SCORE": row.get("Review_Score", ""),
                "ACTION": row.get("ACTION", ""),
                "Allowed Investment": allowed_inv,
                "Allowed Shares": allowed_shs,
                "REMARKS": remarks_val,
            }
        )

    universe_df = pd.DataFrame(assembled_rows)
    return universe_df.sort_values("Instrument") if "Instrument" in universe_df.columns else universe_df


def ensure_universe_ranking_columns(
    universe_df: pd.DataFrame,
    source_scored_df: pd.DataFrame | None = None,
) -> pd.DataFrame:
    if universe_df is None or universe_df.empty:
        return pd.DataFrame()

    df = universe_df.copy()
    required_cols = HIERARCHY_COLUMNS + GROUP_STOCK_RANKING_COLUMNS

    lower_map = {str(c).strip().lower(): c for c in df.columns}
    for target_col in required_cols:
        if target_col not in df.columns:
            for alias in COLUMN_ALIASES.get(target_col, [target_col]):
                matched = lower_map.get(alias.strip().lower())
                if matched and matched in df.columns:
                    df[target_col] = df[matched]
                    break

    if source_scored_df is not None and not source_scored_df.empty:
        u_sym_col = next((c for c in ("Instrument", "Ticker", "Symbol") if c in df.columns), None)
        s_sym_col = next((c for c in ("Instrument", "Ticker", "Symbol") if c in source_scored_df.columns), None)
        if u_sym_col and s_sym_col:
            src = source_scored_df.copy()
            src_lower = {str(c).strip().lower(): c for c in src.columns}
            src["_sym_key"] = src[s_sym_col].apply(normalize_symbol)
            src = (
                src[src["_sym_key"] != ""]
                .drop_duplicates(subset=["_sym_key"], keep="first")
                .set_index("_sym_key")
            )
            df["_sym_key"] = df[u_sym_col].apply(normalize_symbol)

            for target_col in required_cols:
                if target_col in df.columns and not df[target_col].isna().all():
                    continue
                src_col_name = target_col if target_col in src.columns else next(
                    (
                        src_lower[a.strip().lower()]
                        for a in COLUMN_ALIASES.get(target_col, [target_col])
                        if a.strip().lower() in src_lower and src_lower[a.strip().lower()] in src.columns
                    ),
                    None,
                )
                if src_col_name:
                    mapped_vals = df["_sym_key"].map(src[src_col_name])
                    df[target_col] = (
                        df[target_col].combine_first(mapped_vals)
                        if target_col in df.columns
                        else mapped_vals
                    )
            df = df.drop(columns=["_sym_key"])

    for target_col in required_cols:
        if target_col not in df.columns:
            df[target_col] = pd.NA
    for num_col in GROUP_STOCK_RANKING_COLUMNS:
        if num_col in df.columns:
            df[num_col] = pd.to_numeric(df[num_col], errors="coerce")
    return df