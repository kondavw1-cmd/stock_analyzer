from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pandas as pd
import streamlit as st

from config.settings import CONSTITUENT_STOCK_COLS
from src.analytics.momentum import (
    TIER_COLUMN_MAP,
    build_weekly_hierarchy_snapshots,
    extract_traded_symbol_sets,
)
from src.ui.auth import has_permission
from src.ui.common import LEGACY_WEEK_COLS, normalize_remark_cell, normalize_symbol
from src.ui.sector_momentum.constants import REQUESTED_UNIVERSE_COLS


def _dedupe_columns(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty or not df.columns.duplicated().any():
        return df
    return df.loc[:, ~df.columns.duplicated(keep="first")].copy()


def _normalize_group_label(val: Any) -> str | None:
    if val is None:
        return None
    s = " ".join(str(val).strip().split())
    return s if s and s != "-" else None


def _is_not_traded_status(val: Any) -> bool:
    return str(val or "").strip().upper() == "NOT_TRADED"


def style_constituent_row(row: pd.Series) -> list[str]:
    status = str(row.get("traded_status", "")).strip().upper()
    if "OPEN" in status:
        return ["background-color: rgba(25, 135, 84, 0.16);"] * len(row)
    if "CLOSED" in status:
        return ["background-color: rgba(13, 110, 253, 0.08);"] * len(row)
    return [""] * len(row)


def _save_constituent_remarks(
    supabase: Any,
    table_name: str,
    original_df: pd.DataFrame,
    edited_df: pd.DataFrame,
) -> tuple[int, dict[str, str | None]]:
    if not has_permission("edit_remarks"):
        raise PermissionError("Your current role does not have permission to edit REMARKS.")

    if supabase is None or not table_name or "REMARKS" not in edited_df.columns:
        return 0, {}

    original_df = _dedupe_columns(original_df)
    edited_df = _dedupe_columns(edited_df)

    inst_col = next(
        (c for c in ("Instrument", "Ticker", "Symbol") if c in original_df.columns and c in edited_df.columns),
        None,
    )
    if not inst_col:
        return 0, {}

    orig_map = {
        normalize_symbol(row.get(inst_col)): normalize_remark_cell(row.get("REMARKS"))
        for _, row in original_df.iterrows()
        if normalize_symbol(row.get(inst_col))
    }

    updates_by_key: dict[str, str | None] = {}
    raw_updates: list[tuple[str, str | None]] = []

    for _, row in edited_df.iterrows():
        if "traded_status" in edited_df.columns and not _is_not_traded_status(row.get("traded_status")):
            continue

        raw_inst = row.get(inst_col)
        key = normalize_symbol(raw_inst)
        if not key or raw_inst is None or str(raw_inst).strip() == "":
            continue

        new_val = normalize_remark_cell(row.get("REMARKS"))
        if new_val != orig_map.get(key):
            updates_by_key[key] = new_val
            raw_updates.append((str(raw_inst).strip(), new_val))

    if not raw_updates:
        return 0, {}

    updated_rows = 0
    for inst_val, new_remark in raw_updates:
        res = (
            supabase.table(table_name)
            .update({"REMARKS": new_remark})
            .eq("Instrument", inst_val)
            .execute()
        )
        rows_hit = res.data or []
        if not rows_hit and not inst_val.upper().endswith(".NS"):
            res_ns = (
                supabase.table(table_name)
                .update({"REMARKS": new_remark})
                .eq("Instrument", f"{inst_val}.NS")
                .execute()
            )
            rows_hit = res_ns.data or []
        updated_rows += len(rows_hit)

    st.cache_data.clear()
    return updated_rows, updates_by_key


def attach_group_traded_counts(
    snapshot_df: pd.DataFrame,
    stocks_df: pd.DataFrame | None,
    tier: str,
    open_journal_df: pd.DataFrame | None = None,
    closed_journal_df: pd.DataFrame | None = None,
) -> pd.DataFrame:
    out = snapshot_df.copy()
    if out.empty:
        return out

    out["open_count"] = 0
    out["closed_count"] = 0
    out["traded_count"] = 0

    src_col = TIER_COLUMN_MAP.get(str(tier).upper())
    if stocks_df is None or stocks_df.empty or not src_col or src_col not in stocks_df.columns:
        return out

    sym_col = next((c for c in ("Ticker", "Instrument", "Symbol") if c in stocks_df.columns), None)
    if not sym_col:
        return out

    open_syms, closed_syms = extract_traded_symbol_sets(open_journal_df, closed_journal_df)
    if not open_syms and not closed_syms:
        return out

    work = stocks_df.copy()
    work["_group_key"] = work[src_col].map(_normalize_group_label)
    work = work[work["_group_key"].notna()]
    if work.empty:
        return out

    norm_syms = work[sym_col].map(normalize_symbol)
    work["_is_open"] = norm_syms.isin(open_syms).astype(int)
    work["_is_closed"] = norm_syms.isin(closed_syms).astype(int)
    work["_is_traded"] = ((work["_is_open"] + work["_is_closed"]) > 0).astype(int)

    agg = (
        work.groupby("_group_key", as_index=True)[["_is_open", "_is_closed", "_is_traded"]]
        .sum()
        .rename(
            columns={
                "_is_open": "open_count",
                "_is_closed": "closed_count",
                "_is_traded": "traded_count",
            }
        )
    )

    group_keys = out["group_name"].map(_normalize_group_label)
    for col_name in ("open_count", "closed_count", "traded_count"):
        out[col_name] = group_keys.map(agg[col_name]).fillna(0).astype(int)

    return out


def _enrich_constituents_with_scores(
    stocks_ranked: pd.DataFrame,
    scores_df: pd.DataFrame | None,
    is_monthly: bool = False,
) -> pd.DataFrame:
    if stocks_ranked is None or stocks_ranked.empty:
        return pd.DataFrame()

    df = _dedupe_columns(stocks_ranked.copy())
    if scores_df is not None and not scores_df.empty:
        clean_scores = _dedupe_columns(scores_df.copy())
        left_sym_col = next((c for c in ("Instrument", "Ticker", "Symbol") if c in df.columns), None)
        right_sym_col = next((c for c in ("Instrument", "Ticker", "Symbol") if c in clean_scores.columns), None)

        if left_sym_col and right_sym_col:
            skip_cols = {right_sym_col, "_sym_key"}
            if is_monthly:
                skip_cols.update(LEGACY_WEEK_COLS)

            cols_to_pull = [c for c in clean_scores.columns if c not in skip_cols]
            if cols_to_pull:
                df["_sym_key"] = df[left_sym_col].map(normalize_symbol)
                score_lookup = clean_scores[[right_sym_col, *cols_to_pull]].copy()
                score_lookup["_sym_key"] = score_lookup[right_sym_col].map(normalize_symbol)
                score_lookup = (
                    score_lookup.drop_duplicates(subset=["_sym_key"], keep="last")
                    .drop(columns=[right_sym_col])
                    .set_index("_sym_key")
                )

                for col in cols_to_pull:
                    mapped = df["_sym_key"].map(score_lookup[col])
                    df[col] = df[col].combine_first(mapped) if col in df.columns else mapped

                df = df.drop(columns=["_sym_key"], errors="ignore")

    if is_monthly:
        stale_weeks = [c for c in LEGACY_WEEK_COLS if c in df.columns]
        if stale_weeks:
            df = df.drop(columns=stale_weeks, errors="ignore")

    for col in (*CONSTITUENT_STOCK_COLS, *REQUESTED_UNIVERSE_COLS):
        if col in LEGACY_WEEK_COLS and is_monthly:
            continue
        if col not in df.columns:
            df[col] = None

    return _dedupe_columns(df)


@st.cache_data(ttl=300)
def load_momentum_history(_supabase: Any, table_name: str, weeks: int = 52) -> pd.DataFrame:
    if _supabase is None or not table_name:
        return pd.DataFrame()

    cutoff_date = (date.today() - timedelta(weeks=weeks)).isoformat()
    try:
        res = (
            _supabase.table(table_name)
            .select("*")
            .gte("week_end_date", cutoff_date)
            .order("week_end_date", desc=False)
            .limit(10000)
            .execute()
        )
    except Exception:
        return pd.DataFrame()

    rows = res.data or []
    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows)
    if "week_end_date" in df.columns:
        df["week_end_date"] = pd.to_datetime(df["week_end_date"], errors="coerce")
    if "tier" in df.columns:
        df["tier"] = df["tier"].astype(str).str.strip().str.upper()
    return df


def _compute_fallback_snapshots(
    df_scored_results: pd.DataFrame | None,
    ranking_mode: str,
    min_leader_score: float = 55.0,
) -> pd.DataFrame:
    if df_scored_results is None or df_scored_results.empty:
        return pd.DataFrame()

    ref_date = date.today().isoformat()
    if "run_date" in df_scored_results.columns and df_scored_results["run_date"].notna().any():
        ref_date = str(df_scored_results["run_date"].dropna().iloc[-1])[:10]

    try:
        snaps = build_weekly_hierarchy_snapshots(
            df_scored=df_scored_results,
            prior_snapshots_df=pd.DataFrame(),
            ref_date=ref_date,
            include_leadership=True,
            ranking_mode=ranking_mode,
            min_leader_score=min_leader_score,
        )
    except TypeError:
        snaps = build_weekly_hierarchy_snapshots(
            df_scored=df_scored_results,
            prior_snapshots_df=pd.DataFrame(),
            ref_date=ref_date,
        )

    if snaps is None or snaps.empty:
        return pd.DataFrame()

    out = snaps.copy()
    dt = pd.to_datetime(ref_date, errors="coerce") or pd.Timestamp.today()
    if "snapshot_week" not in out.columns:
        iso = dt.isocalendar()
        out["snapshot_week"] = f"{iso.year}-W{int(iso.week):02d}"
    if "week_end_date" not in out.columns:
        out["week_end_date"] = dt
    else:
        out["week_end_date"] = pd.to_datetime(out["week_end_date"], errors="coerce").fillna(dt)
    if "tier" in out.columns:
        out["tier"] = out["tier"].astype(str).str.strip().str.upper()
    return out

def format_universe_label(universe_key: str, group_name: str | None = None) -> str:
    if group_name and str(group_name).strip():
        return str(group_name).strip()
    return "Nifty 751–1000" if universe_key == "nifty_1000_ex_750" else "Nifty 750"