from datetime import date
import pandas as pd

# Format:
#   SYMBOL: [
#       (ex_date_iso_str, action_type, multiplier_on_qty),
#   ]
# - For a 5:1 stock split (1 share -> 5 shares): multiplier_on_qty = 5.0
# - For a 1:1 bonus issue (1 extra share per 1 held -> 2x shares): multiplier_on_qty = 2.0
CORPORATE_ACTIONS: dict[str, list[tuple[str, str, float]]] = {
    "KMEW": [
        ("2026-11-06", "SPLIT_5_FOR_1", 5.0),
    ],
}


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