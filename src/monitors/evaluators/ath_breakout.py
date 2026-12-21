from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from src.monitors.market_adapter import compute_emas


@dataclass(frozen=True)
class PatternMatch:
    tag: str
    score: int
    detail: str


def compute_prior_ath(
    candles: pd.DataFrame | None,
    lookback_years: int = 12,
    exclude_last_bar: bool = True,
) -> float | None:
    if candles is None or candles.empty or "High" not in candles.columns:
        return None

    work = candles.sort_index()
    if exclude_last_bar and len(work) > 1:
        work = work.iloc[:-1]

    if lookback_years > 0 and not work.empty and isinstance(work.index, pd.DatetimeIndex):
        cutoff = work.index.max() - pd.DateOffset(years=lookback_years)
        windowed = work.loc[work.index >= cutoff]
        if not windowed.empty:
            work = windowed

    highs = pd.to_numeric(work["High"], errors="coerce").dropna()
    if highs.empty:
        return None
    ath = float(highs.max())
    return None if math.isnan(ath) else ath


def _compute_expansion_ratio(
    candles: pd.DataFrame,
    curr_open: float,
    curr_close: float,
    body_lookback: int,
) -> float:
    if {"Open", "Close"}.issubset(candles.columns) and len(candles) > 1:
        prior = candles.iloc[:-1].tail(body_lookback)
        opens = pd.to_numeric(prior["Open"], errors="coerce")
        closes = pd.to_numeric(prior["Close"], errors="coerce")
        bodies = (closes - opens).abs().dropna()
        if not bodies.empty:
            med_body = float(bodies.median())
            if med_body > 0:
                return abs(curr_close - curr_open) / med_body
    return 1.0


def _is_ema_stacked(candles: pd.DataFrame, close_val: float, ema_min_bars: int) -> bool:
    close_s = pd.to_numeric(candles["Close"], errors="coerce").dropna()
    if len(close_s) < ema_min_bars:
        return False
    emas = compute_emas(candles, spans=(5, 13, 26))
    if not {5, 13, 26}.issubset(emas.keys()):
        return False
    return close_val > emas[5] > emas[13] > emas[26]


def _pivot_high_indices(highs: np.ndarray, order: int) -> list[int]:
    n = len(highs)
    pivots: list[int] = []
    for i in range(order, n - order):
        window = highs[i - order : i + order + 1]
        if np.isnan(highs[i]) or np.any(np.isnan(window)):
            continue
        if highs[i] == np.max(window):
            pivots.append(i)
    return pivots


def _detect_cup_and_handle(
    candles: pd.DataFrame,
    curr_close: float,
    tf_key: str,
) -> PatternMatch | None:
    if not {"High", "Low", "Close"}.issubset(candles.columns) or len(candles) < 12:
        return None

    profiles = {
        "1D": (25, 140, 10.0, 42.0),
        "1W": (10, 120, 12.0, 45.0),
        "1M": (6, 84, 15.0, 55.0),
    }
    min_cup_bars, max_cup_bars, min_depth_pct, max_depth_pct = profiles.get(
        tf_key, (10, 120, 12.0, 45.0)
    )

    hist = candles.iloc[:-1]
    if len(hist) < min_cup_bars + 3:
        return None

    highs = pd.to_numeric(hist["High"], errors="coerce").to_numpy(dtype=float)
    lows = pd.to_numeric(hist["Low"], errors="coerce").to_numpy(dtype=float)
    closes = pd.to_numeric(hist["Close"], errors="coerce").to_numpy(dtype=float)

    n = len(hist)
    search_start = max(0, n - max_cup_bars)
    handle_window = max(2, min(8, n // 10))
    right_start = max(search_start, n - handle_window - 5)
    right_slice = highs[right_start:n]
    if len(right_slice) < 2 or np.all(np.isnan(right_slice)):
        return None

    right_idx = right_start + int(np.nanargmax(right_slice))
    right_high = float(highs[right_idx])

    left_end = right_idx - min_cup_bars + 1
    if left_end <= search_start:
        return None
    left_slice = highs[search_start:left_end]
    if np.all(np.isnan(left_slice)):
        return None

    left_idx = search_start + int(np.nanargmax(left_slice))
    left_high = float(highs[left_idx])
    if left_high <= 0 or right_high <= 0:
        return None

    lip_ref = max(left_high, right_high)
    lip_diff_pct = abs(right_high - left_high) / lip_ref * 100.0
    if lip_diff_pct > 10.0:
        return None

    cup_lows = lows[left_idx : right_idx + 1]
    if len(cup_lows) == 0 or np.all(np.isnan(cup_lows)):
        return None
    cup_low = float(np.nanmin(cup_lows))
    cup_depth_pct = (lip_ref - cup_low) / lip_ref * 100.0
    if not (min_depth_pct <= cup_depth_pct <= max_depth_pct):
        return None

    handle_lows = lows[right_idx:]
    handle_highs = highs[right_idx:]
    if len(handle_lows) < 2 or np.all(np.isnan(handle_lows)):
        return None
    handle_low = float(np.nanmin(handle_lows))
    handle_high = float(np.nanmax(handle_highs))
    handle_depth_pct = (right_high - handle_low) / right_high * 100.0
    if handle_depth_pct <= 0 or handle_depth_pct > cup_depth_pct * 0.45:
        return None

    # Rounding / U-shape check: majority of cup closes sit above lower quarter of depth.
    cup_closes = closes[left_idx : right_idx + 1]
    valid_closes = cup_closes[~np.isnan(cup_closes)]
    if len(valid_closes) == 0:
        return None
    u_floor = cup_low + 0.25 * (lip_ref - cup_low)
    u_ratio = float(np.mean(valid_closes >= u_floor))
    if u_ratio < 0.55:
        return None

    if curr_close <= handle_high:
        return None

    score = (
        3
        + (1 if lip_diff_pct <= 4.0 else 0)
        + (1 if handle_depth_pct <= cup_depth_pct * 0.3 else 0)
    )
    return PatternMatch(
        tag="C&H",
        score=min(5, score),
        detail=f"cup={cup_depth_pct:.0f}%,hdl={handle_depth_pct:.0f}%",
    )


def _detect_trendline_breakout(
    candles: pd.DataFrame,
    curr_close: float,
    tf_key: str,
) -> PatternMatch | None:
    if not {"High", "Close"}.issubset(candles.columns) or len(candles) < 16:
        return None

    profiles = {
        "1D": (4, 25, 1.5),
        "1W": (3, 14, 1.5),
        "1M": (2, 7, 2.0),
    }
    order, min_span, tol_pct = profiles.get(tf_key, (3, 14, 1.5))

    hist = candles.iloc[:-1]
    if len(hist) < min_span + order * 2:
        return None

    highs = pd.to_numeric(hist["High"], errors="coerce").to_numpy(dtype=float)
    prev_close = float(pd.to_numeric(hist["Close"].iloc[-1], errors="coerce"))
    if math.isnan(prev_close):
        return None

    pivots = _pivot_high_indices(highs, order=order)
    if len(pivots) < 2:
        return None

    curr_idx = len(hist)
    recent = pivots[-6:]
    best: PatternMatch | None = None
    best_touches = 0

    for i in range(len(recent)):
        for j in range(i + 1, len(recent)):
            idx1, idx2 = recent[i], recent[j]
            span = idx2 - idx1
            if span < min_span:
                continue

            y1, y2 = highs[idx1], highs[idx2]
            if y1 <= 0 or math.isnan(y1) or math.isnan(y2):
                continue

            slope = (y2 - y1) / span
            rel_slope_pct = (slope / y1) * 100.0
            if rel_slope_pct > 0.35:
                continue

            line_curr = y2 + slope * (curr_idx - idx2)
            if line_curr <= 0:
                continue

            touches = 0
            for p in pivots:
                proj = y2 + slope * (p - idx2)
                if proj > 0 and abs(highs[p] - proj) / proj * 100.0 <= tol_pct:
                    touches += 1

            if touches >= 2 and prev_close <= line_curr * 1.01 and curr_close > line_curr:
                total_span = curr_idx - idx1
                score = (
                    3
                    + (1 if touches >= 3 else 0)
                    + (1 if total_span >= min_span * 2 else 0)
                )
                cand = PatternMatch(
                    tag="TLB",
                    score=min(5, score),
                    detail=f"t={touches},span={total_span}",
                )
                if best is None or (cand.score, touches) > (best.score, best_touches):
                    best = cand
                    best_touches = touches

    return best


def evaluate_ath_breakouts(
    tf_label: str,
    watchlist: list[str],
    candles_by_ticker: dict[str, pd.DataFrame | None],
    lookback_years: int = 12,
    expansion_mult: float = 2.0,
    min_bars: int = 26,
    ema_min_bars: int = 26,
    body_lookback: int = 20,
    require_expansion: bool = False,
) -> list[dict[str, Any]]:
    tf_key = (tf_label or "1D").upper()
    alerts: list[dict[str, Any]] = []

    for ticker in watchlist:
        candles = candles_by_ticker.get(ticker)
        if candles is None or len(candles) < min_bars:
            continue

        prior_ath = compute_prior_ath(
            candles,
            lookback_years=lookback_years,
            exclude_last_bar=True,
        )
        if prior_ath is None or prior_ath <= 0:
            continue

        curr = candles.iloc[-1]
        close_val = float(pd.to_numeric(curr["Close"], errors="coerce"))
        open_val = (
            float(pd.to_numeric(curr["Open"], errors="coerce"))
            if "Open" in candles.columns
            else close_val
        )
        if math.isnan(close_val) or close_val <= prior_ath:
            continue
        if math.isnan(open_val):
            open_val = close_val

        expansion_ratio = _compute_expansion_ratio(
            candles=candles,
            curr_open=open_val,
            curr_close=close_val,
            body_lookback=body_lookback,
        )
        ema_stacked = _is_ema_stacked(
            candles=candles,
            close_val=close_val,
            ema_min_bars=ema_min_bars,
        )
        is_exp = expansion_ratio >= expansion_mult and ema_stacked

        ch_match = _detect_cup_and_handle(candles, close_val, tf_key)
        tlb_match = _detect_trendline_breakout(candles, close_val, tf_key)

        base_pattern = (
            "C&H"
            if ch_match is not None
            else ("TLB" if tlb_match is not None else None)
        )
        if base_pattern is None:
            # Ignore standalone BRK and EXP alerts.
            continue

        if require_expansion and not is_exp:
            continue

        # Confirmed ATH breakout (BRK); '*' marks EXP-backed confirmation.
        tag = f"{base_pattern}*" if is_exp else base_pattern
        gain_pct = ((close_val - prior_ath) / prior_ath) * 100.0

        alerts.append(
            {
                "Ticker": ticker[:12],
                "Close": f"{close_val:.1f}",
                "ATH": f"{prior_ath:.1f}",
                "+%": f"{gain_pct:.1f}",
                "Tag": tag,
            }
        )

    return alerts