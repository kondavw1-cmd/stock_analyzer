from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd

REQUIRED_SNAPSHOT_COLUMNS: list[str] = [
    "snapshot_week",
    "week_end_date",
    "tier",
    "group_name",
    "stock_count",
    "add_action_count",
    "buy_action_pct",
    "avg_review_score",
    "avg_nifty_alpha",
    "qoq_profit_growth_pct",
    "wow_review_score_delta",
    "rank_change",
    "leadership_score",
    "leadership_rank",
    "leadership_status",
]

OUTPUT_COLUMNS: list[str] = REQUIRED_SNAPSHOT_COLUMNS

INT_SNAPSHOT_COLUMNS: list[str] = [
    "stock_count",
    "add_action_count",
    "leadership_rank",
    "rank_change",
]

TIER_COLUMN_MAP: dict[str, str] = {
    "MACRO_ECONOMIC_SECTOR": "Macro Economic Sector",
    "SECTOR": "Sector",
    "INDUSTRY": "Industry",
    "BASIC_INDUSTRY": "Basic Industry",
}


def resolve_friday_snapshot_week(ref_date: date | datetime | str | None = None) -> tuple[str, str]:
    """Anchors a reference date to its Friday week-end date and ISO week string."""
    if ref_date is None:
        d = datetime.now().date()
    elif isinstance(ref_date, datetime):
        d = ref_date.date()
    elif isinstance(ref_date, str):
        d = date.fromisoformat(ref_date[:10])
    else:
        d = ref_date

    days_to_friday = 4 - d.weekday()
    friday = d + timedelta(days=days_to_friday)
    iso_year, iso_week, _ = friday.isocalendar()
    return f"{iso_year}-W{iso_week:02d}", friday.isoformat()


def _normalize_group_label(val: Any) -> str | None:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return None
    text = str(val).strip().upper()
    if not text or text in {"NAN", "NONE", "NULL", "N/A", "NA"}:
        return None
    return text


def _normalize_symbol(val: Any) -> str:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return ""
    s = str(val).strip().upper()
    if s.endswith(".NS") or s.endswith(".BO"):
        s = s[:-3]
    return s.strip()


def _parse_numeric_series(series: pd.Series) -> pd.Series:
    """Safely converts numeric or percentage/currency-formatted strings to float64."""
    if series is None or series.empty:
        return pd.Series(dtype=float)
    if pd.api.types.is_numeric_dtype(series):
        return pd.to_numeric(series, errors="coerce").astype(float)
    cleaned = (
        series.astype(str)
        .str.replace("%", "", regex=False)
        .str.replace(",", "", regex=False)
        .str.replace("₹", "", regex=False)
        .str.strip()
    )
    cleaned = cleaned.replace({"": np.nan, "-": np.nan, "None": np.nan, "nan": np.nan, "NAN": np.nan})
    return pd.to_numeric(cleaned, errors="coerce").astype(float)


def _safe_pct_growth(curr_val: float | None, prev_val: float | None) -> float | None:
    if curr_val is None or prev_val is None:
        return None
    if np.isnan(curr_val) or np.isnan(prev_val) or prev_val == 0:
        return None
    return round(float(((curr_val - prev_val) / abs(prev_val)) * 100.0), 2)


def _minmax_0_100(series: pd.Series, invert: bool = False) -> pd.Series:
    vals = _parse_numeric_series(series)
    min_val = vals.min(skipna=True)
    max_val = vals.max(skipna=True)

    if pd.isna(min_val) or pd.isna(max_val) or max_val == min_val:
        return pd.Series(50.0, index=series.index, dtype=float)

    scaled = ((vals - min_val) / (max_val - min_val)) * 100.0
    if invert:
        scaled = 100.0 - scaled
    return scaled.fillna(50.0)


def _normalize_integer_columns(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for col in INT_SNAPSHOT_COLUMNS:
        if col in out.columns:
            num = pd.to_numeric(out[col], errors="coerce")
            out[col] = num.apply(lambda v: int(v) if pd.notna(v) else None)
    return out


def select_required_snapshot_columns(
    df: pd.DataFrame,
    keep_cols: list[str] | None = None,
) -> pd.DataFrame:
    """Keeps only required snapshot columns and normalizes integer/null values."""
    cols = keep_cols or REQUIRED_SNAPSHOT_COLUMNS
    if df is None or df.empty:
        return pd.DataFrame(columns=cols)

    present_cols = [c for c in cols if c in df.columns]
    trimmed = _normalize_integer_columns(df[present_cols].copy())
    trimmed = trimmed.replace({np.nan: None, np.inf: None, -np.inf: None})
    return trimmed


def fetch_previous_week_snapshots(
    supabase: Any,
    run_date: date | datetime | str | None = None,
    table_name: str = "hierarchy_momentum_history",
) -> pd.DataFrame:
    """Fetches the most recent prior Friday snapshot rows for WoW deltas."""
    if supabase is None:
        return pd.DataFrame()

    _, current_friday = resolve_friday_snapshot_week(run_date)

    res = (
        supabase.table(table_name)
        .select(
            "snapshot_week, week_end_date, tier, group_name, "
            "avg_review_score, leadership_rank"
        )
        .lt("week_end_date", current_friday)
        .order("week_end_date", desc=True)
        .limit(3000)
        .execute()
    )

    rows = res.data or []
    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows)
    if "week_end_date" in df.columns and not df.empty:
        latest_prior_date = df["week_end_date"].max()
        df = df[df["week_end_date"] == latest_prior_date].copy()
    return df


def attach_leadership_ranking(
    snapshots_df: pd.DataFrame,
    min_stocks_by_tier: dict[str, int] | None = None,
    top_leader_rank: int = 3,
    min_leader_score: float = 55.0,
    ranking_mode: str = "weighted_count",
) -> pd.DataFrame:
    """
    Computes `leadership_score` (0..100), `leadership_rank`, and `leadership_status`
    within each `(snapshot_week, tier)` for all groups.
    """
    _ = min_stocks_by_tier

    if snapshots_df is None or snapshots_df.empty:
        return select_required_snapshot_columns(pd.DataFrame(columns=REQUIRED_SNAPSHOT_COLUMNS))

    if ranking_mode == "count_first":
        weighted_metrics: list[tuple[str, float, bool]] = [
            ("avg_review_score", 0.30, False),
            ("buy_action_pct", 0.25, False),
            ("avg_nifty_alpha", 0.20, False),
            ("qoq_profit_growth_pct", 0.15, False),
            ("wow_review_score_delta", 0.10, False),
        ]
        sort_cols = ["add_action_count", "leadership_score", "avg_review_score", "group_name"]
        sort_asc = [False, False, False, True]
    else:
        weighted_metrics = [
            ("add_action_count", 0.20, False),
            ("avg_review_score", 0.25, False),
            ("buy_action_pct", 0.20, False),
            ("avg_nifty_alpha", 0.15, False),
            ("qoq_profit_growth_pct", 0.10, False),
            ("wow_review_score_delta", 0.10, False),
        ]
        sort_cols = ["leadership_score", "avg_review_score", "add_action_count", "group_name"]
        sort_asc = [False, False, False, True]

    result_frames: list[pd.DataFrame] = []

    for (_, _), grp in snapshots_df.groupby(["snapshot_week", "tier"], dropna=False):
        work = grp.copy()

        composite = pd.Series(0.0, index=work.index, dtype=float)
        active_weight = 0.0

        for col, weight, invert in weighted_metrics:
            if col in work.columns:
                parsed = _parse_numeric_series(work[col])
                if parsed.notna().any():
                    composite = composite + (_minmax_0_100(parsed, invert=invert) * weight)
                    active_weight += weight

        if active_weight > 0:
            work["leadership_score"] = np.round(composite / active_weight, 2)
        else:
            work["leadership_score"] = None

        ranked_order = work.sort_values(
            by=sort_cols,
            ascending=sort_asc,
            na_position="last",
        )
        work["leadership_rank"] = pd.Series(
            np.arange(1, len(ranked_order) + 1, dtype=int),
            index=ranked_order.index,
        )

        def _classify(row: pd.Series) -> str:
            rank_val = int(row["leadership_rank"])
            wow_delta = pd.to_numeric(row.get("wow_review_score_delta"), errors="coerce")
            rank_chg = pd.to_numeric(row.get("rank_change"), errors="coerce")
            score_val = pd.to_numeric(row.get("leadership_score"), errors="coerce")

            if rank_val <= top_leader_rank and pd.notna(score_val) and score_val >= min_leader_score:
                return "LEADER"
            if (pd.notna(wow_delta) and wow_delta > 0) or (pd.notna(rank_chg) and rank_chg >= 2):
                return "IMPROVING"
            return "LAGGING"

        work["leadership_status"] = work.apply(_classify, axis=1)
        result_frames.append(work)

    combined = pd.concat(result_frames, ignore_index=True)
    return select_required_snapshot_columns(combined)


def _first_available_numeric_mean(
    grp: pd.DataFrame,
    candidate_cols: list[str],
    decimals: int = 4,
) -> float | None:
    for col in candidate_cols:
        if col in grp.columns:
            vals = _parse_numeric_series(grp[col])
            if vals.notna().any():
                return round(float(vals.mean()), decimals)
    return None


def build_weekly_hierarchy_snapshots(
    df_scored: pd.DataFrame | None = None,
    prior_snapshots_df: pd.DataFrame | None = None,
    ref_date: date | datetime | str | None = None,
    include_leadership: bool = True,
    ranking_mode: str = "weighted_count",
    min_leader_score: float = 55.0,
    *,
    scored_df: pd.DataFrame | None = None,
    prev_week_snapshots_df: pd.DataFrame | None = None,
    run_date: date | datetime | str | None = None,
) -> pd.DataFrame:
    """
    Builds weekly 4-tier hierarchy momentum snapshots containing only
    `REQUIRED_SNAPSHOT_COLUMNS`.
    """
    source_df = df_scored if df_scored is not None else scored_df
    prior_df = prior_snapshots_df if prior_snapshots_df is not None else prev_week_snapshots_df
    effective_date = ref_date if ref_date is not None else run_date

    if source_df is None or source_df.empty:
        return select_required_snapshot_columns(pd.DataFrame(columns=REQUIRED_SNAPSHOT_COLUMNS))

    snapshot_week, week_end_date = resolve_friday_snapshot_week(effective_date)

    prior_map: dict[tuple[str, str], dict[str, Any]] = {}
    if prior_df is not None and not prior_df.empty:
        for _, prow in prior_df.iterrows():
            p_tier = _normalize_group_label(prow.get("tier"))
            p_group = _normalize_group_label(prow.get("group_name"))
            if p_tier and p_group:
                prior_map[(p_tier, p_group)] = {
                    "avg_review_score": pd.to_numeric(prow.get("avg_review_score"), errors="coerce"),
                    "leadership_rank": pd.to_numeric(prow.get("leadership_rank"), errors="coerce"),
                }

    rows: list[dict[str, Any]] = []

    for tier, src_col in TIER_COLUMN_MAP.items():
        if src_col not in source_df.columns:
            continue

        work = source_df.copy()
        work["_group_key"] = work[src_col].apply(_normalize_group_label)
        work = work[work["_group_key"].notna()]

        for group_name, grp in work.groupby("_group_key", sort=True):
            stock_count = int(len(grp))

            action_col = next(
                (c for c in ["ACTION", "Action", "action"] if c in grp.columns),
                None,
            )
            if action_col:
                actions = grp[action_col].dropna().astype(str).str.strip().str.upper()
                add_count = int((actions == "+ADD").sum())
                buy_count = int(actions.isin({"+ADD", "ADD"}).sum())
                buy_action_pct: float | None = (
                    round((buy_count / stock_count) * 100.0, 2) if stock_count > 0 else None
                )
            else:
                add_count = 0
                buy_action_pct = None

            avg_review_score = _first_available_numeric_mean(
                grp,
                ["REVISION SCORE", "Review_Score", "Review Score", "Sharpe_Ratio"],
                decimals=4,
            )

            avg_nifty_alpha = _first_available_numeric_mean(
                grp,
                ["Nifty 500 [OTP] (P-82%)", "Sector Index (P-82%)", "Nifty_Alpha"],
                decimals=2,
            )

            if "Current_Qtr_Profit" in grp.columns and "Prev_Qtr1_Profit" in grp.columns:
                curr_p = _parse_numeric_series(grp["Current_Qtr_Profit"]).mean()
                prev_p = _parse_numeric_series(grp["Prev_Qtr1_Profit"]).mean()
                qoq_profit_growth_pct: float | None = _safe_pct_growth(
                    None if pd.isna(curr_p) else float(curr_p),
                    None if pd.isna(prev_p) else float(prev_p),
                )
            else:
                qoq_profit_growth_pct = None

            prior_info = prior_map.get((tier, group_name))
            if prior_info is not None:
                prev_rev = prior_info.get("avg_review_score")
                wow_delta: float | None = (
                    round(float(avg_review_score - prev_rev), 4)
                    if avg_review_score is not None and pd.notna(prev_rev)
                    else None
                )
            else:
                wow_delta = None

            rows.append(
                {
                    "snapshot_week": snapshot_week,
                    "week_end_date": week_end_date,
                    "tier": tier,
                    "group_name": group_name,
                    "stock_count": stock_count,
                    "add_action_count": add_count,
                    "buy_action_pct": buy_action_pct,
                    "avg_review_score": avg_review_score,
                    "avg_nifty_alpha": avg_nifty_alpha,
                    "qoq_profit_growth_pct": qoq_profit_growth_pct,
                    "wow_review_score_delta": wow_delta,
                    "rank_change": None,
                    "leadership_score": None,
                    "leadership_rank": None,
                    "leadership_status": None,
                }
            )

    snapshots_df = pd.DataFrame(rows, columns=REQUIRED_SNAPSHOT_COLUMNS)
    if snapshots_df.empty:
        return select_required_snapshot_columns(snapshots_df)

    if include_leadership:
        snapshots_df = attach_leadership_ranking(
            snapshots_df,
            min_leader_score=min_leader_score,
            ranking_mode=ranking_mode,
        )

    if prior_map:
        rank_changes: list[int | None] = []
        for _, r in snapshots_df.iterrows():
            p_info = prior_map.get((r["tier"], r["group_name"]))
            prev_rank = p_info.get("leadership_rank") if p_info else None
            curr_rank = r.get("leadership_rank")
            if pd.notna(prev_rank) and curr_rank is not None and pd.notna(curr_rank):
                rank_changes.append(int(prev_rank) - int(curr_rank))
            else:
                rank_changes.append(None)
        snapshots_df["rank_change"] = rank_changes

        if include_leadership:
            snapshots_df = attach_leadership_ranking(
                snapshots_df,
                min_leader_score=min_leader_score,
                ranking_mode=ranking_mode,
            )

    return select_required_snapshot_columns(snapshots_df)


def extract_traded_symbol_sets(
    open_journal_df: pd.DataFrame | None = None,
    closed_journal_df: pd.DataFrame | None = None,
) -> tuple[set[str], set[str]]:
    """Returns `(open_symbols, closed_symbols)` normalized without `.NS` or `.BO`."""
    open_syms: set[str] = set()
    closed_syms: set[str] = set()

    for df, target_set in ((open_journal_df, open_syms), (closed_journal_df, closed_syms)):
        if df is None or df.empty:
            continue
        for col in ("Instrument", "symbol", "Symbol", "Ticker", "tradingsymbol"):
            if col in df.columns:
                for raw in df[col].dropna():
                    norm = _normalize_symbol(raw)
                    if norm:
                        target_set.add(norm)
                break

    return open_syms, closed_syms


def rank_stocks_in_group_composite(
    stocks_df: pd.DataFrame,
    tier: str,
    group_name: str,
    open_journal_df: pd.DataFrame | None = None,
    closed_journal_df: pd.DataFrame | None = None,
    weights: dict[str, tuple[float, bool]] | None = None,
) -> pd.DataFrame:
    """
    Ranks stocks inside a specific `(tier, group_name)` via within-group
    0..100 min-max composite scoring and flags traded status.
    """
    if stocks_df is None or stocks_df.empty or not group_name:
        return pd.DataFrame()

    col = TIER_COLUMN_MAP.get(tier.upper())
    if not col or col not in stocks_df.columns:
        return pd.DataFrame()

    target_group = _normalize_group_label(group_name)
    if not target_group:
        return pd.DataFrame()

    work = stocks_df.copy()
    work["_group_norm"] = work[col].apply(_normalize_group_label)
    grp = work[work["_group_norm"] == target_group].copy()
    if grp.empty:
        return pd.DataFrame()

    open_syms, closed_syms = extract_traded_symbol_sets(open_journal_df, closed_journal_df)
    sym_col = next((c for c in ("Instrument", "Ticker", "Symbol") if c in grp.columns), None)

    if sym_col:
        norm_series = grp[sym_col].apply(_normalize_symbol)
        in_open = norm_series.isin(open_syms)
        in_closed = norm_series.isin(closed_syms)
        grp["is_traded"] = in_open | in_closed

        def _status(has_open: bool, has_closed: bool) -> str:
            if has_open and has_closed:
                return "OPEN + CLOSED"
            if has_open:
                return "OPEN_POSITION"
            if has_closed:
                return "CLOSED_TRADE"
            return "NOT_TRADED"

        grp["traded_status"] = [_status(o, c) for o, c in zip(in_open, in_closed)]
    else:
        grp["is_traded"] = False
        grp["traded_status"] = "NOT_TRADED"

    active_weights = weights or {
        "REVISION SCORE": (0.60, False),
        "Nifty 500 [OTP] (P-82%)": (0.30, False),
        "Sharpe_Ratio": (0.10, False),
    }

    composite = pd.Series(0.0, index=grp.index, dtype=float)
    total_weight = 0.0

    for metric_col, (w, invert) in active_weights.items():
        if metric_col in grp.columns:
            num_series = _parse_numeric_series(grp[metric_col])
            if num_series.notna().any():
                composite = composite + (_minmax_0_100(num_series, invert=invert) * w)
                total_weight += w

    grp["group_composite_score"] = (
        np.round(composite / total_weight, 2) if total_weight > 0 else np.nan
    )

    sort_cols = ["group_composite_score", "REVISION SCORE", "Sharpe_Ratio"]
    sort_asc = [False, False, False]
    if sym_col:
        sort_cols.append(sym_col)
        sort_asc.append(True)

    present_cols = [c for c in sort_cols if c in grp.columns]
    present_asc = [sort_asc[i] for i, c in enumerate(sort_cols) if c in grp.columns]

    grp = grp.sort_values(by=present_cols, ascending=present_asc, na_position="last")
    grp["group_rank"] = np.arange(1, len(grp) + 1, dtype=int)
    return grp.drop(columns=["_group_norm"]).reset_index(drop=True)