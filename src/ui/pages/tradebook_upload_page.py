from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import date, datetime, timezone
import hashlib
from typing import Any

import pandas as pd
import streamlit as st

from config.settings import TRADEBOOK_DIR, TRADEBOOK_FILENAME
from src.db.supabase_repo import load_supabase
from src.ui.components import render_page_header_and_kpis

try:
    from config.settings import CORPORATE_ACTIONS
except ImportError:  # pragma: no cover
    CORPORATE_ACTIONS = {}

REQUIRED_TRADEBOOK_COLS = {"symbol", "trade_date", "quantity", "price"}

OPEN_POSITIONS_TABLE = "open_partial_journal"
CLOSED_TRADES_TABLE = "closed_journal"
CHUNK_SIZE = 200


@dataclass
class _Lot:
    trade_id: str
    trade_date: pd.Timestamp
    qty_rem: float
    price: float
    fees: float


def _validate_tradebook_columns(df: pd.DataFrame) -> list[str]:
    lower_cols = {str(c).strip().lower() for c in df.columns}
    return sorted(col for col in REQUIRED_TRADEBOOK_COLS if col not in lower_cols)


def _clear_dashboard_session_caches() -> None:
    st.cache_data.clear()
    for key in list(st.session_state.keys()):
        if (
            key.endswith("_univ_remarks_status")
            or key.endswith("_remarks_status")
            or key.endswith("_alloc_status")
            or key == "last_universe_df"
        ):
            st.session_state.pop(key, None)
    st.session_state["last_cache_refresh_at"] = datetime.now().strftime("%H:%M:%S")


def _format_holding_duration(start_dt: pd.Timestamp, end_dt: pd.Timestamp) -> str:
    days = max(0, int((end_dt.normalize() - start_dt.normalize()).days))
    if days < 30:
        return f"{days}d"
    months, rem_days = divmod(days, 30)
    return f"{months}m {rem_days}d" if rem_days else f"{months}m"


def apply_corporate_actions(
    trades_df: pd.DataFrame,
    actions: dict[str, list[tuple[str, str, float]]] = CORPORATE_ACTIONS,
    symbol_col: str = "symbol",
    date_col: str = "trade_date",
    qty_col: str = "quantity",
    price_col: str = "price",
) -> pd.DataFrame:
    """
    Adjusts trade quantities and per-share prices for splits/bonuses
    whose ex-date is strictly after `trade_date` (`trade_date < ex_date`).
    Total trade value (`qty * price`) is preserved.
    """
    if trades_df.empty or not actions:
        return trades_df.copy()

    df = trades_df.copy()
    parsed_dates = pd.to_datetime(df[date_col], errors="coerce").dt.date
    df[qty_col] = pd.to_numeric(df[qty_col], errors="coerce")
    df[price_col] = pd.to_numeric(df[price_col], errors="coerce")

    for symbol, events in actions.items():
        sym_mask = df[symbol_col].astype(str).str.strip().str.upper() == symbol.upper()
        if not sym_mask.any():
            continue

        for ex_date_str, _action_type, mult in events:
            if mult <= 0:
                continue
            ex_dt = date.fromisoformat(ex_date_str)
            mask = sym_mask & parsed_dates.notna() & (parsed_dates < ex_dt)
            if mask.any():
                df.loc[mask, qty_col] = df.loc[mask, qty_col] * mult
                df.loc[mask, price_col] = df.loc[mask, price_col] / mult

    return df


def _normalize_fills_df(df: pd.DataFrame, upload_batch_id: str) -> tuple[pd.DataFrame, int]:
    renamed = {c: str(c).strip().lower().replace(" ", "_") for c in df.columns}
    work = df.rename(columns=renamed).copy()
    initial_rows = len(work)

    if "quantity" not in work.columns and "qty" in work.columns:
        work["quantity"] = work["qty"]

    if "side" not in work.columns:
        for alt in ("trade_type", "type", "transaction_type"):
            if alt in work.columns:
                work["side"] = work[alt]
                break

    work["symbol"] = work["symbol"].astype(str).str.strip().str.upper()
    work["trade_date"] = pd.to_datetime(
        work["trade_date"],
        format="mixed",
        dayfirst=True,
        errors="coerce",
    )
    work["quantity"] = pd.to_numeric(work["quantity"], errors="coerce").abs()
    work["price"] = pd.to_numeric(work["price"], errors="coerce")

    if "side" in work.columns:
        side_norm = work["side"].astype(str).str.strip().str.upper()
        work["side"] = side_norm.map(
            lambda s: "BUY" if s in {"B", "BUY"} else ("SELL" if s in {"S", "SELL"} else s)
        )
    else:
        raw_qty = pd.to_numeric(df.rename(columns=renamed).get("quantity", 0), errors="coerce").fillna(0)
        work["side"] = raw_qty.apply(lambda q: "BUY" if q >= 0 else "SELL")

    fee_cols = [c for c in ("charges", "brokerage", "fees", "taxes") if c in work.columns]
    if fee_cols:
        work["charges"] = (
            work[fee_cols]
            .apply(pd.to_numeric, errors="coerce")
            .fillna(0.0)
            .sum(axis=1)
        )
    else:
        work["charges"] = 0.0

    work = work.dropna(subset=["symbol", "trade_date", "quantity", "price"])
    work = work[work["side"].isin(["BUY", "SELL"]) & (work["quantity"] > 0)]
    dropped_rows = max(0, initial_rows - len(work))

    if "trade_id" not in work.columns:
        work["trade_id"] = [
            hashlib.sha256(
                f"{r.symbol}|{r.trade_date.isoformat()}|{r.side}|{r.quantity}|{r.price}".encode("utf-8")
            ).hexdigest()[:16]
            for r in work.itertuples(index=False)
        ]
    else:
        work["trade_id"] = work["trade_id"].astype(str).str.strip()

    work["upload_batch_id"] = upload_batch_id
    return work.sort_values(["trade_date", "trade_id"]).reset_index(drop=True), dropped_rows


def _compute_fifo_positions(fills_df: pd.DataFrame) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    queues: dict[str, deque[_Lot]] = {}
    had_sell: dict[str, bool] = {}
    first_buy_dt: dict[str, pd.Timestamp] = {}
    last_trade_dt: dict[str, pd.Timestamp] = {}

    buy_qty_closed: dict[str, float] = {}
    buy_val_closed: dict[str, float] = {}
    sell_val_closed: dict[str, float] = {}
    charges_closed: dict[str, float] = {}

    for row in fills_df.itertuples(index=False):
        sym = row.symbol
        dt = row.trade_date
        qty = float(row.quantity)
        price = float(row.price)
        fees = float(row.charges)

        q = queues.setdefault(sym, deque())
        had_sell.setdefault(sym, False)
        buy_qty_closed.setdefault(sym, 0.0)
        buy_val_closed.setdefault(sym, 0.0)
        sell_val_closed.setdefault(sym, 0.0)
        charges_closed.setdefault(sym, 0.0)
        last_trade_dt[sym] = dt

        if row.side == "BUY":
            if sym not in first_buy_dt or dt < first_buy_dt[sym]:
                first_buy_dt[sym] = dt
            q.append(_Lot(trade_id=row.trade_id, trade_date=dt, qty_rem=qty, price=price, fees=fees))
        else:
            had_sell[sym] = True
            rem_to_close = qty
            sell_val_closed[sym] += qty * price
            charges_closed[sym] += fees

            while rem_to_close > 0 and q:
                lot = q[0]
                matched = min(lot.qty_rem, rem_to_close)
                buy_qty_closed[sym] += matched
                buy_val_closed[sym] += matched * lot.price
                lot_fee_share = (lot.fees * (matched / lot.qty_rem)) if lot.qty_rem > 0 else 0.0
                charges_closed[sym] += lot_fee_share
                lot.fees -= lot_fee_share
                lot.qty_rem -= matched
                rem_to_close -= matched
                if lot.qty_rem <= 1e-9:
                    q.popleft()

    today_str = datetime.now().strftime("%Y-%m-%d")
    now_ts = pd.Timestamp.now()
    open_rows: list[dict[str, Any]] = []
    closed_rows: list[dict[str, Any]] = []

    for sym, q in queues.items():
        open_qty = sum(lot.qty_rem for lot in q)
        sold = had_sell.get(sym, False)
        entry_dt = first_buy_dt.get(sym, last_trade_dt[sym])
        exit_dt = last_trade_dt[sym]
        entry_str = entry_dt.strftime("%Y-%m-%d")
        exit_str = exit_dt.strftime("%Y-%m-%d")

        if open_qty > 1e-9:
            invested = sum(lot.qty_rem * lot.price for lot in q)
            avg_cost = invested / open_qty
            status = "PARTIAL_OPEN" if sold else "OPEN"
            open_rows.append(
                {
                    "Instrument": sym,
                    "Status": status,
                    "Entry Date": entry_str,
                    "Holding Duration": _format_holding_duration(entry_dt, now_ts),
                    "Qty.": int(round(open_qty)),
                    "Avg. cost": round(avg_cost, 4),
                    "Invested": round(invested, 2),
                    "Last Updated At": today_str,
                }
            )
        elif sold and buy_qty_closed.get(sym, 0.0) > 0:
            cq = int(round(buy_qty_closed[sym]))
            bv = buy_val_closed[sym]
            sv = sell_val_closed[sym]
            ch = charges_closed[sym]
            gross = sv - bv
            net = gross - ch
            net_pct = (net / bv * 100.0) if bv > 0 else 0.0
            closed_rows.append(
                {
                    "Instrument": sym,
                    "Status": "CLOSED",
                    "Entry Date": entry_str,
                    "Exit Date": exit_str,
                    "Holding Duration": _format_holding_duration(entry_dt, exit_dt),
                    "Qty": cq,
                    "Avg. Buy Cost": round(bv / cq, 4),
                    "Avg. Sell Cost": round(sv / cq, 4),
                    "Buy Value": round(bv, 2),
                    "Sell Value": round(sv, 2),
                    "Gross PnL": round(gross, 2),
                    "Total Charges": round(ch, 2),
                    "Net Pnl": round(net, 2),
                    "Net Pnl Pct": round(net_pct, 2),
                    "Last Updated At": today_str,
                }
            )

    return open_rows, closed_rows


def _delete_in_chunks(supabase: Any, table: str, symbols: list[str]) -> None:
    for i in range(0, len(symbols), CHUNK_SIZE):
        chunk = symbols[i : i + CHUNK_SIZE]
        supabase.table(table).delete().in_("Instrument", chunk).execute()


def _insert_in_chunks(supabase: Any, table: str, rows: list[dict[str, Any]]) -> None:
    for i in range(0, len(rows), CHUNK_SIZE):
        chunk = rows[i : i + CHUNK_SIZE]
        supabase.table(table).insert(chunk).execute()


def _reconcile_positions_in_supabase(df: pd.DataFrame, upload_batch_id: str) -> tuple[bool, str, dict[str, int]]:
    fills_df, dropped_rows = _normalize_fills_df(df, upload_batch_id)
    if fills_df.empty:
        return False, "No valid BUY/SELL rows found for reconciliation.", {"dropped_rows": dropped_rows}

    adjusted_fills_df = apply_corporate_actions(
        fills_df,
        actions=CORPORATE_ACTIONS,
        symbol_col="symbol",
        date_col="trade_date",
        qty_col="quantity",
        price_col="price",
    )

    open_rows, closed_rows = _compute_fifo_positions(adjusted_fills_df)
    counts = {
        "fills_processed": len(adjusted_fills_df),
        "dropped_rows": dropped_rows,
        "open_or_partial": len(open_rows),
        "closed": len(closed_rows),
    }

    fallback_dir = TRADEBOOK_DIR / "reconciled"
    fallback_dir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(open_rows).to_csv(fallback_dir / f"{OPEN_POSITIONS_TABLE}.csv", index=False)
    pd.DataFrame(closed_rows).to_csv(fallback_dir / f"{CLOSED_TRADES_TABLE}.csv", index=False)

    supabase = load_supabase()
    if supabase is None:
        return True, f"CSV saved; wrote local FIFO outputs to `{fallback_dir}`.", counts

    open_symbols = sorted({r["Instrument"] for r in open_rows})
    closed_symbols = sorted({r["Instrument"] for r in closed_rows})
    affected_symbols = sorted(set(open_symbols + closed_symbols))

    try:
        if affected_symbols:
            _delete_in_chunks(supabase, OPEN_POSITIONS_TABLE, affected_symbols)
        if closed_symbols:
            _delete_in_chunks(supabase, CLOSED_TRADES_TABLE, closed_symbols)

        if open_rows:
            _insert_in_chunks(supabase, OPEN_POSITIONS_TABLE, open_rows)
        if closed_rows:
            _insert_in_chunks(supabase, CLOSED_TRADES_TABLE, closed_rows)

        return (
            True,
            f"Reconciled FIFO lots directly from CSV and updated `{OPEN_POSITIONS_TABLE}` & `{CLOSED_TRADES_TABLE}`.",
            counts,
        )
    except Exception as exc:
        return (
            False,
            f"CSV saved (local backup in `{fallback_dir}`), but Supabase sync failed: {exc}",
            counts,
        )


def _render_sync_counts(msg: str, counts: dict[str, int]) -> None:
    st.success(
        f"{msg} (Fills: {counts.get('fills_processed', 0)}, "
        f"Open/Partial: {counts.get('open_or_partial', 0)}, "
        f"Closed: {counts.get('closed', 0)})"
    )
    dropped = counts.get("dropped_rows", 0)
    if dropped:
        st.warning(f"Skipped {dropped} row(s) due to invalid date, side, symbol, quantity, or price.")


def page_tradebook_upload() -> None:
    render_page_header_and_kpis(
        pd.DataFrame(),
        pd.DataFrame(),
        "📁 Tradebook Upload",
        "Common tradebook uploader, FIFO reconciliation, and position sync",
        show_kpis=False,
    )

    TRADEBOOK_DIR.mkdir(parents=True, exist_ok=True)
    target_path = TRADEBOOK_DIR / TRADEBOOK_FILENAME

    auto_sync = st.checkbox(
        "Automatically update Open Positions (FIFO) after saving",
        value=True,
        key="tb_auto_sync_positions",
    )

    uploaded = st.file_uploader("Upload Tradebook CSV", type=["csv"], key="common_tradebook_uploader")

    df_preview: pd.DataFrame | None = None
    if uploaded is not None:
        try:
            df_preview = pd.read_csv(uploaded)
        except Exception as exc:
            st.error(f"Could not parse uploaded CSV: {exc}")
            return

        missing_cols = _validate_tradebook_columns(df_preview)
        if missing_cols:
            st.warning(f"CSV is missing expected columns: {', '.join(missing_cols)}")

        st.success(f"Loaded `{uploaded.name}` ({len(df_preview)} rows).")
        if st.button(f"Save to `{target_path.name}`", type="primary", key="common_save_tb"):
            try:
                df_preview.to_csv(target_path, index=False)
                _clear_dashboard_session_caches()
                st.success(f"Saved tradebook to `{target_path}` and cleared data cache.")

                if auto_sync:
                    batch_id = f"{uploaded.name}_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
                    ok, msg, counts = _reconcile_positions_in_supabase(df_preview, batch_id)
                    if ok:
                        _render_sync_counts(msg, counts)
                    else:
                        st.warning(msg)
            except Exception as exc:
                st.error(f"Failed to save or reconcile tradebook: {exc}")
    elif target_path.exists():
        try:
            df_preview = pd.read_csv(target_path)
            st.info(f"Showing saved tradebook `{target_path.name}` ({len(df_preview)} rows).")
        except Exception as exc:
            st.error(f"Could not read saved tradebook `{target_path}`: {exc}")
    else:
        st.info("No tradebook file uploaded yet.")

    if df_preview is not None and not df_preview.empty:
        if st.button("🔁 Reconcile Saved Tradebook to Open Positions", key="tb_manual_reconcile"):
            try:
                batch_id = f"manual_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
                ok, msg, counts = _reconcile_positions_in_supabase(df_preview, batch_id)
                _clear_dashboard_session_caches()
                if ok:
                    _render_sync_counts(msg, counts)
                else:
                    st.warning(msg)
            except Exception as exc:
                st.error(f"Reconciliation failed: {exc}")

        st.dataframe(df_preview.head(100), width="stretch", hide_index=True)